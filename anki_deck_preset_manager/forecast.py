"""Capture and simulate a read-only projection of Anki study workload."""

from collections import Counter, defaultdict, deque
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from heapq import heapify, heappop, heappush
from json import dumps
from random import Random
from time import time
from types import MappingProxyType

from anki.cards import Card as AnkiCard, CardId
from anki.collection import Collection
from anki.consts import (
    CARD_TYPE_LRN,
    CARD_TYPE_NEW,
    CARD_TYPE_RELEARNING,
    CARD_TYPE_REV,
    QUEUE_TYPE_DAY_LEARN_RELEARN,
    QUEUE_TYPE_LRN,
    QUEUE_TYPE_NEW,
    QUEUE_TYPE_REV,
    REVLOG_LRN,
)
from anki.decks import DeckConfigDict, DeckConfigId, DeckId
from anki.utils import from_json_bytes

from ._fsrs import Card, Rating, State
from .forecast_fsrs import (
    SECONDS_PER_DAY, FsrsSettings, MemoryState, effective_weights, next_review, replay_memory, utc,
)
from .review_history import SCHEDULING_ANSWER_SQL


FSRS_REQUIRED = "Enable FSRS in Anki’s Deck Options to see Predicted Daily Load."


@dataclass(frozen=True)
class StudyDayClock:
    today: int
    captured_at: int
    next_rollover: int
    local_day_start: datetime | None = None

    def day_index(self, at: int) -> int:
        """Map a timestamp to a day relative to the capture's study day."""
        if self.local_day_start is None:
            return (at - self.next_rollover) // SECONDS_PER_DAY + 1
        local = datetime.fromtimestamp(at)
        return (local.date() - self.local_day_start.date()).days - (
            local.hour < self.local_day_start.hour
        )

    def start_at(self, day: int) -> int:
        if self.local_day_start is not None:
            try:
                # A naive local datetime consults the OS offset for that date,
                # while astimezone() would keep one fixed offset across dates.
                return int((self.local_day_start + timedelta(days=day)).timestamp())
            except (OverflowError, OSError, ValueError):
                # Out-of-range imported due dates still sort outside the forecast.
                pass
        return self.next_rollover + (day - 1) * SECONDS_PER_DAY

    def answer_cutoff(self, at: int) -> int:
        if self.local_day_start is None:
            return self.start_at(self.day_index(at) + 1)
        # Anki calculates the answering cutoff with the UTC offset at the
        # event. Across a DST change this can differ from the civil rollover
        # when cards with day-number due dates become available.
        local = datetime.fromtimestamp(at).astimezone()
        rollover = local.replace(hour=self.local_day_start.hour, minute=0, second=0)
        return int(rollover.timestamp()) + (SECONDS_PER_DAY if local >= rollover else 0)


@dataclass(frozen=True)
class ScheduledCard:
    card_id: CardId
    due_at: int
    queue: int
    state: State | None
    step: int | None
    memory: MemoryState | None

    def model_card(self, at: int) -> Card | None:
        if self.memory is None or self.state is None:
            return None
        return Card(
            card_id=self.card_id, state=self.state, step=self.step, due=utc(at),
            stability=self.memory.stability, difficulty=self.memory.difficulty,
            last_review=utc(self.memory.last_review_at),
        )


@dataclass(frozen=True)
class DeckForecastSnapshot:
    preset_id: DeckConfigId
    settings: FsrsSettings | None
    scheduled_cards: tuple[ScheduledCard, ...]
    unseen_card_ids: tuple[CardId, ...]
    path: str


@dataclass(frozen=True)
class ForecastSnapshot:
    clock: StudyDayClock
    decks: Mapping[DeckId, DeckForecastSnapshot]
    fsrs_enabled: bool


@dataclass(frozen=True)
class WorkloadCount:
    cards: int
    answers: int


@dataclass(frozen=True)
class DailyWorkload:
    existing: WorkloadCount
    introductions: WorkloadCount
    follow_ups: WorkloadCount

    @property
    def answers(self) -> int:
        return self.existing.answers + self.introductions.answers + self.follow_ups.answers


@dataclass(frozen=True)
class ProjectionGap:
    deck_id: DeckId
    card_id: CardId
    preset_id: DeckConfigId
    day: int
    reason: str


@dataclass(frozen=True)
class ForecastResult:
    by_deck: Mapping[DeckId, tuple[DailyWorkload, ...]]
    gaps: tuple[ProjectionGap, ...]


@dataclass(order=True, frozen=True)
class _DueAnswer:
    at: int
    card_id: CardId
    deck_id: DeckId = field(compare=False)
    card: Card | None = field(compare=False)
    introduced_day: int | None = field(default=None, compare=False)


def _configured_timezone(col: Collection, key: str) -> timezone | None:
    minutes_west = col.get_config(key)
    if type(minutes_west) is int and -1_440 < minutes_west < 1_440:
        return timezone(timedelta(minutes=-minutes_west))
    return None


def read_study_day_clock(col: Collection, *, now: int | None = None) -> StudyDayClock:
    # The native scheduler timing call may initialize rollover or write the
    # local offset. Read its inputs instead, following Anki 26.09.5 timing.rs.
    now = int(time()) if now is None else now
    local_now = datetime.fromtimestamp(now).astimezone()
    if col.server:
        local_now = local_now.astimezone(_configured_timezone(col, "localOffset") or timezone.utc)
    rollover_hour = col.get_preferences().scheduling.rollover
    rollover = local_now.replace(hour=rollover_hour, minute=0, second=0)
    rollover_at = int(rollover.timestamp())
    passed = now >= rollover_at
    creation_timezone = _configured_timezone(col, "creationOffset")
    if creation_timezone is None:
        created = datetime.fromtimestamp(col.crt, local_now.tzinfo)
        creation_rollover = created.replace(hour=rollover.hour, minute=0, second=0)
        today = (now - int(creation_rollover.timestamp())) // SECONDS_PER_DAY
    else:
        created = datetime.fromtimestamp(col.crt, creation_timezone)
        today = (local_now.date() - created.date()).days - (not passed)
    return StudyDayClock(
        today=max(0, today),
        captured_at=now,
        next_rollover=rollover_at + SECONDS_PER_DAY if passed else rollover_at,
        local_day_start=None if col.server else (
            rollover.replace(tzinfo=None) - timedelta(days=not passed)
        ),
    )


def _deck_settings(col: Collection, deck_id: DeckId, config: DeckConfigDict) -> FsrsSettings | None:
    normal = col._backend.get_deck(deck_id).normal
    retention = (
        normal.desired_retention if normal.HasField("desired_retention")
        else config["desiredRetention"]
    )
    weights = config["fsrsParams6"] or config["fsrsParams5"] or config["fsrsWeights"]
    ignored_date = config["ignoreRevlogsBeforeDate"]
    try:
        if not 0 < retention < 1:
            return None
        ignored_before = 0
        if ignored_date:
            date = datetime.strptime(ignored_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            ignored_before = int(date.timestamp()) * 1000
        return FsrsSettings(
            parameters=effective_weights(weights),
            desired_retention=retention,
            learning_steps=tuple(timedelta(minutes=m) for m in config["new"]["delays"]),
            relearning_steps=tuple(timedelta(minutes=m) for m in config["lapse"]["delays"]),
            maximum_interval=max(1, config["rev"]["maxIvl"]),
            ignore_history_before_ms=ignored_before,
        )
    except (ArithmeticError, ValueError):
        return None


def _card_history(
    col: Collection, card_id: CardId, cutoff_ms: int,
) -> list[tuple[int, int, int]]:
    return col.db.all(
        f"""
        SELECT r.id, r.ease, r.type
        FROM revlog AS r
        WHERE r.cid = ? AND r.id < ?
          AND r.id > coalesce((
              SELECT max(id) FROM revlog
              WHERE cid = ? AND id < ? AND type = 4 AND factor = 0
          ), 0)
          AND {SCHEDULING_ANSWER_SQL}
        ORDER BY r.id
        """,
        card_id, cutoff_ms, card_id, cutoff_ms,
    )


def _starting_memory(
    col: Collection, card: AnkiCard, settings: FsrsSettings, clock: StudyDayClock,
) -> MemoryState | None:
    cutoff_ms = (clock.captured_at + 1) * 1000
    last = card.last_review_time
    if last is not None and not 0 < last <= clock.captured_at:
        last = None
    stored = card.memory_state
    if stored is not None and (last is not None or not card.last_review_time):
        if last is None:
            history = _card_history(col, card.id, cutoff_ms)
            if history:
                last = history[-1][0] // 1000
        valid = MemoryState.from_values(stored.stability, stored.difficulty, last)
        if valid is not None:
            return valid

    history = _card_history(col, card.id, cutoff_ms)
    # The most recent run of initial learning marks a new history even for
    # older resets that did not record a reset entry. A review-only tail
    # cannot establish a defensible initial memory state. Find the beginning
    # before considering the preset cutoff, which can bisect a learning run.
    learning_start = None
    for index in range(len(history) - 1, -1, -1):
        if history[index][2] == REVLOG_LRN:
            learning_start = index
        elif learning_start is not None:
            break
    if (learning_start is None
            or history[learning_start][0] < settings.ignore_history_before_ms
            or (last is not None and last > history[-1][0] // 1000)):
        return None
    return replay_memory(
        settings, card.id,
        [(stamp // 1000, ease) for stamp, ease, _ in history[learning_start:]],
        clock.next_rollover,
    )


def capture_forecast_snapshot(col: Collection, *, now: int | None = None) -> ForecastSnapshot:
    """Freeze ordinary-deck settings and eligible cards using only collection reads."""
    clock = read_study_day_clock(col, now=now)
    if col.get_config("fsrs") is not True:
        return ForecastSnapshot(clock, MappingProxyType({}), False)

    assignments = {
        DeckId(deck["id"]): (deck["name"], DeckConfigId(int(deck["conf"])))
        for deck in col.decks.all() if not deck["dyn"]
    }
    configs = {config["id"]: config for config in col.decks.all_config()}
    default_config = None
    settings = {}
    for deck_id, (_, preset_id) in assignments.items():
        config = configs.get(preset_id)
        if config is None:
            if default_config is None:
                default_config = from_json_bytes(col._backend.new_deck_config_legacy())
            config = default_config
        settings[deck_id] = _deck_settings(col, deck_id, config)

    rows = col.db.all(
        f"""
        SELECT c.id, c.did, c.queue, c.due
        FROM cards AS c
        WHERE c.odid = 0 AND c.did IN (SELECT value FROM json_each(?))
          AND (
              c.queue IN (?, ?, ?)
              OR (c.queue = ? AND c.type = ? AND NOT EXISTS (
                  SELECT 1 FROM revlog AS r WHERE r.cid = c.id AND r.id < ?
                  AND {SCHEDULING_ANSWER_SQL}
              ))
          )
        ORDER BY c.due, c.id
        """,
        dumps(list(assignments)), QUEUE_TYPE_LRN, QUEUE_TYPE_REV,
        QUEUE_TYPE_DAY_LEARN_RELEARN, QUEUE_TYPE_NEW, CARD_TYPE_NEW,
        (clock.captured_at + 1) * 1000,
    )
    scheduled = defaultdict(list)
    unseen = defaultdict(list)
    states = {
        CARD_TYPE_LRN: State.Learning,
        CARD_TYPE_REV: State.Review,
        CARD_TYPE_RELEARNING: State.Relearning,
    }

    for card_id, deck_id, queue, due in rows:
        if queue == QUEUE_TYPE_NEW:
            unseen[deck_id].append(card_id)
            continue
        due_at = due if queue == QUEUE_TYPE_LRN else clock.start_at(due - clock.today)
        card = col.get_card(card_id)
        state = states.get(card.type)
        schedule = settings[deck_id]
        step = None
        memory = None
        if schedule is not None and state is not None:
            if state is not State.Review:
                steps = schedule.relearning_steps if state is State.Relearning else schedule.learning_steps
                remaining = card.left % 1000
                step = max(0, len(steps) - remaining)
            memory = _starting_memory(col, card, schedule, clock)
        scheduled[deck_id].append(ScheduledCard(card_id, due_at, queue, state, step, memory))

    decks = {
        deck_id: DeckForecastSnapshot(
            preset_id, settings[deck_id], tuple(scheduled[deck_id]), tuple(unseen[deck_id]), path,
        )
        for deck_id, (path, preset_id) in assignments.items()
    }
    return ForecastSnapshot(clock, MappingProxyType(decks), True)


def _round_robin_stock(
    snapshot: ForecastSnapshot, pools: tuple[tuple[DeckId, ...], ...],
) -> Iterator[tuple[DeckId, CardId]]:
    stocks = deque(
        ((deck_id, card_id) for deck_id in pool for card_id in snapshot.decks[deck_id].unseen_card_ids)
        for pool in pools
    )
    # The deque persists between daily draws. Drop exhausted pools as they are reached.
    while stocks:
        stock = stocks.popleft()
        if (card := next(stock, None)) is not None:
            stocks.append(stock)
            yield card


def simulate_forecast(
    snapshot: ForecastSnapshot,
    horizon: int,
    daily_introductions: Mapping[DeckId, int],
    *,
    seed: int = 0,
    first_day_rates: Mapping[DeckId, int] | None = None,
    pooled_decks: tuple[DeckId, ...] = (),
    round_robin_pools: tuple[tuple[DeckId, ...], ...] = (),
    cancelled: Callable[[], bool] | None = None,
) -> ForecastResult:
    """Project one seeded realization for horizon study days, starting today.

    An ordered pool uses a single daily rate keyed by its first deck ID.
    Round-robin pools share a single daily rate keyed by the first deck of the first pool.
    """
    if not snapshot.fsrs_enabled:
        raise ValueError(FSRS_REQUIRED)
    if type(horizon) is not int or horizon <= 0:
        raise ValueError("Forecast horizon must be a positive integer")
    today_rates = first_day_rates or {}
    for deck_id, rate in (*daily_introductions.items(), *today_rates.items()):
        if deck_id not in snapshot.decks:
            raise ValueError(f"Unknown introduction deck {deck_id}")
        if type(rate) is not int or rate < 0:
            raise ValueError(f"Introduction rate for deck {deck_id} must be a non-negative integer")

    pools = (pooled_decks,) if pooled_decks else round_robin_pools
    if pools:
        members = tuple(deck_id for pool in pools for deck_id in pool)
        if ((pooled_decks and round_robin_pools) or not all(pools) or today_rates
                or daily_introductions.keys() != {members[0]}
                or len(set(members)) != len(members)
                or any(deck_id not in snapshot.decks for deck_id in members)):
            raise ValueError("Introduction pools require distinct known decks and one daily rate.")

    clock = snapshot.clock
    existing_rng = Random(seed)
    introduced_rng = Random(seed ^ 1)
    forecast_end = clock.start_at(horizon)
    schedulers = {
        deck_id: deck.settings.scheduler()
        for deck_id, deck in snapshot.decks.items() if deck.settings is not None
    }
    due = []
    for deck_id, deck in snapshot.decks.items():
        for card in deck.scheduled_cards:
            if card.due_at < forecast_end:
                at = max(card.due_at, clock.captured_at)
                due.append(_DueAnswer(at, card.card_id, deck_id, card.model_card(at)))
    heapify(due)
    stocks = {
        source: _round_robin_stock(snapshot, pools or ((source,),))
        for source in daily_introductions.keys() | today_rates.keys()
        if daily_introductions.get(source) or today_rates.get(source)
    }
    workloads = {deck_id: [] for deck_id in snapshot.decks}
    gaps = []
    for day in range(horizon):
        if cancelled is not None and cancelled():
            raise CancelledError
        start = clock.captured_at if day == 0 else clock.start_at(day)
        end = clock.start_at(day + 1)
        for source, stock in stocks.items():
            rate = daily_introductions.get(source, 0)
            if day == 0:
                rate = today_rates.get(source, rate)
            for _ in range(rate):
                drawn = next(stock, None)
                if drawn is None:
                    break
                deck_id, card_id = drawn
                card = Card(card_id=card_id, due=utc(start))
                heappush(due, _DueAnswer(start, card_id, deck_id, card, day))

        cards = Counter()
        answers = Counter()
        seen = set()
        processed = 0
        while due and due[0].at < end:
            if cancelled is not None and processed % 4096 == 0 and cancelled():
                raise CancelledError
            processed += 1
            event = heappop(due)
            if event.introduced_day is None:
                category = "existing"
                generator = existing_rng
            elif event.introduced_day == day:
                category = "introductions"
                generator = introduced_rng
            else:
                category = "follow_ups"
                generator = introduced_rng
            key = (event.deck_id, category)
            answers[key] += 1
            if event.card_id not in seen:
                cards[key] += 1
                seen.add(event.card_id)

            scheduler = schedulers.get(event.deck_id)
            if scheduler is None:
                reason = "invalid FSRS settings"
            elif event.card is None:
                reason = "missing usable FSRS state"
            else:
                rating = (
                    Rating.Good if generator.random() < scheduler.desired_retention else Rating.Again
                )
                try:
                    updated, next_at = next_review(scheduler, event.card, clock, event.at, rating)
                except (ArithmeticError, OSError, ValueError) as error:
                    reason = str(error)
                else:
                    if next_at < forecast_end:
                        heappush(due, _DueAnswer(
                            next_at, event.card_id, event.deck_id, updated, event.introduced_day,
                        ))
                    continue
            gaps.append(ProjectionGap(
                event.deck_id, event.card_id, snapshot.decks[event.deck_id].preset_id, day, reason,
            ))

        for deck_id, days in workloads.items():
            days.append(DailyWorkload(*(
                WorkloadCount(cards[deck_id, category], answers[deck_id, category])
                for category in ("existing", "introductions", "follow_ups")
            )))

    return ForecastResult(
        MappingProxyType({deck_id: tuple(days) for deck_id, days in workloads.items()}),
        tuple(gaps),
    )
