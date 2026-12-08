"""Capture and simulate a read-only projection of Anki study workload."""

from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from concurrent.futures import CancelledError
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from heapq import heapify, heappop, heappush
from json import dumps
from math import inf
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
    QUEUE_TYPE_MANUALLY_BURIED,
    QUEUE_TYPE_SIBLING_BURIED,
    QUEUE_TYPE_NEW,
    QUEUE_TYPE_REV,
    REVLOG_LRN,
)
from anki.decks import DeckConfigDict, DeckConfigId, DeckId
from anki.decks_pb2 import Deck
from anki.utils import from_json_bytes

from ._fsrs import Card, Rating, State
from .forecast_fsrs import (
    SECONDS_PER_DAY, FsrsSettings, MemoryState, effective_weights, next_review, replay_memory, utc,
)
from .inventory import Limit, deck_limit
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
    eligible_at: int
    interval: int

    def model_card(self, at: int) -> Card | None:
        if self.memory is None or self.state is None:
            return None
        return Card(
            card_id=self.card_id, state=self.state, step=self.step, due=utc(at),
            stability=self.memory.stability, difficulty=self.memory.difficulty,
            last_review=utc(self.memory.last_review_at),
        )


@dataclass(frozen=True)
class ReviewPriorityState:
    stability: float | None
    difficulty: float | None
    last_review_at: int | None
    retention: float | None
    decay: float


@dataclass(frozen=True)
class StudyCard:
    card_id: CardId
    note_id: int
    ordinal: int
    position: int
    tie_break: int
    review_state: ReviewPriorityState | None = None


@dataclass(frozen=True)
class DeckForecastSnapshot:
    preset_id: DeckConfigId
    settings: FsrsSettings | None
    scheduled_cards: tuple[ScheduledCard, ...]
    unseen_card_ids: tuple[CardId, ...]
    path: str
    new: Limit
    reviews: Limit
    new_studied: int
    review_studied: int
    bury_queues: frozenset[int]
    new_gather: int
    review_order: int
    has_preset: bool


@dataclass(frozen=True)
class ForecastSnapshot:
    clock: StudyDayClock
    decks: Mapping[DeckId, DeckForecastSnapshot]
    fsrs_enabled: bool
    cards: Mapping[CardId, StudyCard] = field(default_factory=dict)
    new_cards_ignore_review_limit: bool = False
    buried_new_until: Mapping[CardId, int] = field(default_factory=dict)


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
    queue: int = field(compare=False)
    original_due: int = field(compare=False)
    interval: int = field(compare=False)
    introduced_day: int | None = field(default=None, compare=False)
    projected: bool = field(default=False, compare=False)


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


def _deck_settings(normal: Deck.Normal, config: DeckConfigDict) -> FsrsSettings | None:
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

    assignments = {DeckId(deck["id"]): deck for deck in col.decks.all() if not deck["dyn"]}
    configs = {config["id"]: config for config in col.decks.all_config()}
    deck_configs = {}
    default_config = None
    settings = {}
    stats = {}
    for deck_id, deck in assignments.items():
        preset_id = DeckConfigId(int(deck["conf"]))
        config = configs.get(preset_id)
        if config is None:
            if default_config is None:
                default_config = from_json_bytes(col._backend.new_deck_config_legacy())
            config = default_config
        native = col._backend.get_deck(deck_id)
        deck_configs[deck_id] = config
        settings[deck_id] = _deck_settings(native.normal, config)
        stats[deck_id] = (
            (native.common.new_studied, native.common.review_studied)
            if native.common.last_day_studied == clock.today else (0, 0)
        )

    last_unburied = col.get_config("lastUnburied")
    if type(last_unburied) is not int:
        last_unburied = 0
    unbury_day = last_unburied - clock.today + 1
    if not 1 <= unbury_day <= 8:
        unbury_day = 0
    unbury_at = clock.start_at(unbury_day) if unbury_day else clock.captured_at
    buried_queues = (QUEUE_TYPE_SIBLING_BURIED, QUEUE_TYPE_MANUALLY_BURIED)
    rows = col.db.all(
        f"""
        SELECT c.id, c.did, c.nid, c.ord, c.queue, c.type, c.due, c.ivl, fnvhash(c.id, c.mod)
        FROM cards AS c
        WHERE c.odid = 0 AND c.did IN (SELECT value FROM json_each(?))
          AND (
              c.queue IN (?, ?, ?)
              OR (c.queue IN (?, ?) AND c.type != ?)
              OR (c.queue IN (?, ?, ?) AND c.type = ? AND NOT EXISTS (
                  SELECT 1 FROM revlog AS r WHERE r.cid = c.id AND r.id < ?
                  AND {SCHEDULING_ANSWER_SQL}
              ))
          )
        ORDER BY c.due, c.ord, c.id
        """,
        dumps(list(assignments)), QUEUE_TYPE_LRN, QUEUE_TYPE_REV, QUEUE_TYPE_DAY_LEARN_RELEARN,
        *buried_queues, CARD_TYPE_NEW, QUEUE_TYPE_NEW, *buried_queues, CARD_TYPE_NEW,
        (clock.captured_at + 1) * 1000,
    )
    cards = {}
    buried_new = {}
    scheduled = defaultdict(list)
    unseen = defaultdict(list)
    states = {
        CARD_TYPE_LRN: State.Learning,
        CARD_TYPE_REV: State.Review,
        CARD_TYPE_RELEARNING: State.Relearning,
    }

    for card_id, deck_id, note_id, ordinal, queue, kind, due, interval, tie_break in rows:
        cards[card_id] = StudyCard(card_id, note_id, ordinal, due, tie_break)
        buried = queue in buried_queues
        if buried:
            if kind == CARD_TYPE_NEW:
                queue = QUEUE_TYPE_NEW
            elif kind == CARD_TYPE_REV:
                queue = QUEUE_TYPE_REV
            else:
                queue = QUEUE_TYPE_LRN if due > 1_000_000_000 else QUEUE_TYPE_DAY_LEARN_RELEARN
        if queue == QUEUE_TYPE_NEW:
            unseen[deck_id].append(card_id)
            if buried and unbury_day:
                buried_new[card_id] = unbury_day
            continue
        due_at = due if queue == QUEUE_TYPE_LRN else clock.start_at(due - clock.today)
        card = col.get_card(card_id)
        stored = card.memory_state
        cards[card_id] = replace(cards[card_id], review_state=ReviewPriorityState(
            stored.stability if stored is not None else None,
            stored.difficulty if stored is not None else None,
            card.last_review_time, card.desired_retention,
            card.decay if card.decay is not None else .5,
        ))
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
        scheduled[deck_id].append(ScheduledCard(
            card_id, due_at, queue, state, step, memory,
            max(due_at, unbury_at if buried else clock.captured_at), interval,
        ))

    decks = {}
    for deck_id in col.db.list("SELECT id FROM decks ORDER BY name COLLATE unicase, id"):
        if deck_id not in assignments:
            continue
        deck = assignments[deck_id]
        config = deck_configs[deck_id]
        has_preset = deck["conf"] in configs
        # Anki uses independent fallback limits without configured overrides
        # for missing presets. FSRS still has a separate default model.
        new = deck_limit(deck, "newLimit", config["new"]["perDay"], clock.today) if has_preset else Limit(9999, None, None)
        reviews = deck_limit(deck, "reviewLimit", config["rev"]["perDay"], clock.today) if has_preset else Limit(9999, None, None)
        decks[deck_id] = DeckForecastSnapshot(
            DeckConfigId(int(deck["conf"])), settings[deck_id], tuple(scheduled[deck_id]),
            tuple(unseen[deck_id]), deck["name"], new, reviews,
            *(stats[deck_id] if has_preset else (0, 0)),
            frozenset(queue for queue, enabled in (
                (QUEUE_TYPE_NEW, config["new"]["bury"]),
                (QUEUE_TYPE_REV, config["rev"]["bury"]),
                (QUEUE_TYPE_DAY_LEARN_RELEARN, config["buryInterdayLearning"]),
            ) if enabled),
            config["newGatherPriority"], config["reviewOrder"], has_preset,
        )
    return ForecastSnapshot(
        clock, MappingProxyType(decks), True, MappingProxyType(cards),
        col.get_config("newCardsIgnoreReviewLimit") is True, MappingProxyType(buried_new),
    )

def _remaining(limit: Limit, day: int, studied: int) -> int:
    if day == 0 and limit.today is not None:
        return limit.today - studied
    regular = limit.this_deck if limit.this_deck is not None else limit.preset
    return regular - (studied if day == 0 else 0)


def _daily_limits(snapshot, paths, overrides, saved_rates, day):
    new = {}
    reviews = {}
    for deck_id, deck in snapshot.decks.items():
        root = paths[deck_id][-1]
        if deck_id in overrides:
            rate = overrides[deck_id]
            today_limit = rate if deck.new.today is None else min(rate, deck.new.today)
            new[deck_id] = min(rate, today_limit - deck.new_studied) if day == 0 else rate
        elif root in overrides:
            # The root carries the shared allowance. Descendants only add
            # a local new-card constraint when a Today only limit is active.
            today_limit = deck.new.today if day == 0 else None
            new[deck_id] = today_limit - deck.new_studied if today_limit is not None else inf
        elif saved_rates:
            new[deck_id] = _remaining(deck.new, day, deck.new_studied)
        else:
            new[deck_id] = 0
        reviews[deck_id] = _remaining(deck.reviews, day, deck.review_studied)
        if deck.has_preset and not snapshot.new_cards_ignore_review_limit and day == 0:
            reviews[deck_id] -= deck.new_studied
    return new, reviews


def _fnvhash(first: int, second: int) -> int:
    value = 0xcbf29ce484222325
    for byte in first.to_bytes(8, "little", signed=True) + second.to_bytes(8, "little", signed=True):
        value = ((value ^ byte) * 0x100000001b3) & 0xffffffffffffffff
    return value - (1 << 64) if value >= 1 << 63 else value


def _new_card_order(priority, ranks, cards, entry, salt=0):
    deck_id, card_id = entry
    card = cards[card_id]
    if priority == 5:  # deck, random notes
        return ranks[deck_id], _fnvhash(card.note_id, salt), card.ordinal, card_id
    if priority == 4:  # random cards
        return _fnvhash(card_id, salt), card_id
    if priority == 3:  # random notes
        return _fnvhash(card.note_id, salt), card.ordinal, card_id
    if priority == 2:  # highest position
        return -card.position, card.ordinal, card_id
    if priority == 1:  # lowest position
        return card.position, card.ordinal, card_id
    return ranks[deck_id], card.position, card.ordinal, card_id


def _review_order(priority, ranks, cards, event, clock, at, settings):
    info = cards[event.card_id]
    state = info.review_state
    if event.projected:
        model = event.card
        state = ReviewPriorityState(
            model.stability, model.difficulty,
            int(model.last_review.timestamp()) if model.last_review is not None else None,
            settings.desired_retention, settings.parameters[20],
        )
    difficulty = state.difficulty if state is not None else None
    order = {
        0: (event.original_due,),
        1: (event.original_due, ranks[event.deck_id]),
        2: (ranks[event.deck_id], event.original_due),
        3: (event.interval,),
        4: (-event.interval,),
        5: (-(difficulty or 0),),
        6: (difficulty or 0,),
        8: (),
        9: (info.note_id, info.ordinal),
        10: (-info.note_id, info.ordinal),
    }.get(priority)
    if order is None:
        # Native FSRS ordering uses saved card state, even when a separate
        # memory replay is available for projecting the next answer.
        today = clock.today + clock.day_index(at)
        due = clock.today + clock.day_index(event.original_due)
        review_day = due - event.interval
        fallback_age = max(0, today - (review_day & 0xffffffff))
        usable = (
            state is not None and state.stability is not None and state.stability > 0
            and .1 <= state.decay <= .8
        )
        if priority == 12 and (not usable or state.retention is None or state.retention >= 1):
            order = (-(fallback_age + .001) / max(1, event.interval),)
        elif usable:
            age = fallback_age if priority == 12 else max(0, today - max(0, review_day))
            if state.last_review_at is not None:
                age = max(0, at - state.last_review_at) / SECONDS_PER_DAY
            factor = 0.9 ** (-1 / state.decay) - 1
            recall = (1 + factor * age / state.stability) ** -state.decay
            if priority == 12:
                retention = max(.0001, state.retention)
                order = (-(max(recall, .0001) ** (-1 / state.decay) - 1)
                         / (retention ** (-1 / state.decay) - 1),)
            else:
                order = (-recall if priority == 11 else recall,)
        else:
            order = (-2 if priority == 7 else 1,)
    return *order, info.tie_break, event.card_id


def _deck_paths(decks):
    ranks = {deck_id: rank for rank, deck_id in enumerate(decks)}
    by_name = {deck.path: deck_id for deck_id, deck in decks.items()}
    paths = {}
    for deck_id, deck in decks.items():
        ancestors = [deck_id]
        name = deck.path
        while "::" in name:
            name = name.rpartition("::")[0]
            if name in by_name:
                ancestors.append(by_name[name])
        paths[deck_id] = tuple(ancestors)
    return paths, ranks


# Answer-time burying never crosses back into an earlier gather phase.
_ALL_BURY_QUEUES = (QUEUE_TYPE_DAY_LEARN_RELEARN, QUEUE_TYPE_REV, QUEUE_TYPE_NEW)
_ANSWER_BURY_QUEUES = {
    QUEUE_TYPE_LRN: _ALL_BURY_QUEUES,
    QUEUE_TYPE_DAY_LEARN_RELEARN: _ALL_BURY_QUEUES,
    QUEUE_TYPE_REV: (QUEUE_TYPE_REV, QUEUE_TYPE_NEW),
    QUEUE_TYPE_NEW: (QUEUE_TYPE_NEW,),
}


def simulate_forecast(
    snapshot: ForecastSnapshot,
    horizon: int,
    daily_introductions: Mapping[DeckId, int],
    *,
    seed: int = 0,
    saved_rates: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> ForecastResult:
    """Project seeded study sessions from today's remaining time and limits."""
    if not snapshot.fsrs_enabled:
        raise ValueError(FSRS_REQUIRED)
    if type(horizon) is not int or horizon <= 0:
        raise ValueError("Forecast horizon must be a positive integer")
    for deck_id, rate in daily_introductions.items():
        if deck_id not in snapshot.decks or "::" in snapshot.decks[deck_id].path:
            raise ValueError(f"Unknown introduction deck {deck_id}")
        if type(rate) is not int or rate < 0:
            raise ValueError(f"Introduction rate for deck {deck_id} must be a non-negative integer")

    clock = snapshot.clock
    existing_rng = Random(seed)
    introduced_rng = Random(seed ^ 1)
    forecast_end = clock.start_at(horizon)
    paths, ranks = _deck_paths(snapshot.decks)
    roots = sorted({path[-1] for path in paths.values()}, key=ranks.__getitem__)
    schedulers = {
        deck_id: deck.settings.scheduler()
        for deck_id, deck in snapshot.decks.items() if deck.settings is not None
    }
    pending = {root: [] for root in roots}
    backlog = {root: defaultdict(list) for root in roots}
    stock = {root: {} for root in roots}
    for deck_id, deck in snapshot.decks.items():
        root = paths[deck_id][-1]
        for card in deck.scheduled_cards:
            if card.eligible_at < forecast_end:
                pending[root].append(_DueAnswer(
                    card.eligible_at, card.card_id, deck_id, card.model_card(card.eligible_at),
                    card.queue, card.due_at, card.interval,
                ))
        if daily_introductions.get(root, int(saved_rates)):
            stock[root].update(dict.fromkeys((deck_id, card_id) for card_id in deck.unseen_card_ids))
    for root in roots:
        heapify(pending[root])
        priority = snapshot.decks[root].new_gather
        if stock[root] and priority in (0, 1, 2):
            stock[root] = dict.fromkeys(sorted(
                stock[root], key=lambda entry: _new_card_order(priority, ranks, snapshot.cards, entry),
            ))

    coupled = {
        deck_id: deck.has_preset and not snapshot.new_cards_ignore_review_limit
        for deck_id, deck in snapshot.decks.items()
    }
    workloads = {deck_id: [] for deck_id in snapshot.decks}
    gaps = []
    for day in range(horizon):
        if cancelled is not None and cancelled():
            raise CancelledError
        start = clock.captured_at if day == 0 else clock.start_at(day)
        end = clock.start_at(day + 1)
        new_left, review_left = _daily_limits(
            snapshot, paths, daily_introductions, saved_rates, day,
        )
        cards = Counter()
        answers = Counter()
        seen = set()
        buried = defaultdict(set)
        for root in roots:
            deck = snapshot.decks[root]
            due = pending[root]
            candidates = backlog[root]
            admitted = []
            gather_bury = defaultdict(set)
            while due and due[0].at < end:
                event = heappop(due)
                if event.queue == QUEUE_TYPE_LRN:
                    admitted.append(event)
                    note = snapshot.cards[event.card_id].note_id
                    gather_bury[note].update(snapshot.decks[event.deck_id].bury_queues)
                else:
                    candidates[event.queue].append(event)

            def can_gather(card_id, deck_id, queue):
                note = snapshot.cards[card_id].note_id
                if queue in buried[note]:
                    return False
                modes = gather_bury[note]
                allowed = queue not in modes
                modes.update(snapshot.decks[deck_id].bury_queues)
                return allowed

            for queue in (QUEUE_TYPE_DAY_LEARN_RELEARN, QUEUE_TYPE_REV):
                if review_left[root] <= 0:
                    break
                ordered = sorted(candidates[queue], key=lambda event: _review_order(
                    deck.review_order, ranks, snapshot.cards, event, clock, start,
                    snapshot.decks[event.deck_id].settings,
                ))
                deferred = candidates[queue] = []
                for index, event in enumerate(ordered):
                    if index % 4096 == 0 and cancelled is not None and cancelled():
                        raise CancelledError
                    if review_left[root] <= 0:
                        deferred.extend(ordered[index:])
                        break
                    ancestry = paths[event.deck_id]
                    if (all(review_left[deck_id] > 0 for deck_id in ancestry)
                            and can_gather(event.card_id, event.deck_id, queue)):
                        for deck_id in ancestry:
                            review_left[deck_id] -= 1
                        admitted.append(event)
                    else:
                        deferred.append(event)

            def space(deck_id):
                return new_left[deck_id] > 0 and (not coupled[deck_id] or review_left[deck_id] > 0)

            unseen = stock[root]
            if unseen and space(root):
                candidates_new = unseen
                if deck.new_gather in (3, 4, 5):
                    salt = ((clock.today + day) * 2654435761) & 0xffffffff
                    candidates_new = sorted(unseen, key=lambda entry: _new_card_order(
                        deck.new_gather, ranks, snapshot.cards, entry, salt,
                    ))
                introduced = []
                for index, (deck_id, card_id) in enumerate(candidates_new):
                    if not space(root):
                        break
                    if index % 4096 == 0 and cancelled is not None and cancelled():
                        raise CancelledError
                    ancestry = paths[deck_id]
                    if (all(map(space, ancestry)) and day >= snapshot.buried_new_until.get(card_id, 0)
                            and can_gather(card_id, deck_id, QUEUE_TYPE_NEW)):
                        for ancestor in ancestry:
                            new_left[ancestor] -= 1
                            if coupled[ancestor]:
                                review_left[ancestor] -= 1
                        introduced.append((deck_id, card_id))
                        admitted.append(_DueAnswer(
                            start, card_id, deck_id, Card(card_id=card_id, due=utc(start)),
                            QUEUE_TYPE_NEW, start, 0, day,
                        ))
                for entry in introduced:
                    del unseen[entry]

            heapify(admitted)
            processed = 0
            while admitted:
                if processed % 4096 == 0 and cancelled is not None and cancelled():
                    raise CancelledError
                processed += 1
                event = heappop(admitted)
                at = max(start, event.at)
                # A native answer can bury siblings still waiting in other
                # roots, limited to its own queue and later gather phases.
                note = snapshot.cards[event.card_id].note_id
                buried[note].update(
                    snapshot.decks[event.deck_id].bury_queues.intersection(_ANSWER_BURY_QUEUES[event.queue])
                )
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
                    rating = Rating.Good if generator.random() < scheduler.desired_retention else Rating.Again
                    try:
                        updated, next_at, queue = next_review(scheduler, event.card, clock, at, rating)
                    except (ArithmeticError, OSError, ValueError) as error:
                        reason = str(error)
                    else:
                        if next_at < forecast_end:
                            heappush(admitted if next_at < end else due, _DueAnswer(
                                next_at, event.card_id, event.deck_id, updated, queue,
                                next_at, max(1, clock.day_index(next_at) - day), event.introduced_day,
                                projected=True,
                            ))
                        continue
                gaps.append(ProjectionGap(event.deck_id, event.card_id, snapshot.decks[event.deck_id].preset_id, day, reason))

        for deck_id, days in workloads.items():
            days.append(DailyWorkload(*(
                WorkloadCount(cards[deck_id, category], answers[deck_id, category])
                for category in ("existing", "introductions", "follow_ups")
            )))

    return ForecastResult(
        MappingProxyType({deck_id: tuple(days) for deck_id, days in workloads.items()}),
        tuple(gaps),
    )
