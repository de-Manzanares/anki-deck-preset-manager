"""Capture the read-only collection state used to project study workload."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from json import dumps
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
    QUEUE_TYPE_NEW,
    QUEUE_TYPE_REV,
    QUEUE_TYPE_SIBLING_BURIED,
    REVLOG_LRN,
)
from anki.decks import DeckConfigDict, DeckConfigId, DeckId
from anki.decks_pb2 import Deck
from anki.utils import from_json_bytes

from ._fsrs import Card, State
from .forecast_fsrs import (
    SECONDS_PER_DAY, FsrsSettings, MemoryState, effective_weights, replay_memory, utc,
)
from .inventory import Limit, deck_limit
from .review_history import SCHEDULING_ANSWER_SQL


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
    reset_card_ids: tuple[CardId, ...]
    path: str
    new: Limit
    reviews: Limit
    new_studied: int
    review_studied: int
    bury_queues: frozenset[int]
    new_gather: int
    review_order: int
    has_preset: bool

    @property
    def remaining_new(self) -> int:
        return len(self.unseen_card_ids) + len(self.reset_card_ids)


@dataclass(frozen=True)
class TimelineDeck:
    path: str
    remaining_new: int
    new: Limit
    new_studied: int


@dataclass(frozen=True)
class TimelineSnapshot:
    clock: StudyDayClock
    decks: Mapping[DeckId, TimelineDeck]
    fsrs_enabled: bool


@dataclass(frozen=True)
class ForecastSnapshot:
    clock: StudyDayClock
    decks: Mapping[DeckId, DeckForecastSnapshot]
    fsrs_enabled: bool
    cards: Mapping[CardId, StudyCard] = field(default_factory=dict)
    new_cards_ignore_review_limit: bool = False
    buried_new_until: Mapping[CardId, int] = field(default_factory=dict)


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


def read_timeline(col: Collection, *, now: int | None = None) -> TimelineSnapshot:
    """Count eligible new stock without loading reviews or replaying memory."""
    clock = read_study_day_clock(col, now=now)
    if col.get_config("fsrs") is not True:
        return TimelineSnapshot(clock, MappingProxyType({}), False)

    # Both unseen and reset cards count. Buried new cards remain in stock,
    # while suspended cards and cards on loan to filtered decks do not.
    counts = col.db.all(
        """
        SELECT d.id, count(*)
        FROM cards AS c JOIN decks AS d ON d.id = c.did
        WHERE c.odid = 0 AND c.type = ? AND c.queue IN (?, ?, ?)
        GROUP BY d.id
        ORDER BY d.name COLLATE unicase, d.id
        """,
        CARD_TYPE_NEW, QUEUE_TYPE_NEW, QUEUE_TYPE_SIBLING_BURIED, QUEUE_TYPE_MANUALLY_BURIED,
    )
    configs = {config["id"]: config for config in col.decks.all_config()}
    assignments = {deck["id"]: deck for deck in col.decks.all() if not deck["dyn"]}
    decks = {}
    for deck_id, count in counts:
        if (deck := assignments.get(deck_id)) is None:
            continue
        config = configs.get(deck["conf"])
        studied = 0
        if config is None:
            # Missing assignments ignore overrides and study counters, as in Forecast.
            limit = Limit(9999, None, None)
        else:
            limit = deck_limit(deck, "newLimit", config["new"]["perDay"], clock.today)
            stats = col._backend.get_deck(deck_id).common
            if stats.last_day_studied == clock.today:
                studied = stats.new_studied
        decks[deck_id] = TimelineDeck(deck["name"], count, limit, studied)
    return TimelineSnapshot(clock, MappingProxyType(decks), True)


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
        SELECT c.id, c.did, c.nid, c.ord, c.queue, c.type, c.due, c.ivl, fnvhash(c.id, c.mod),
               CASE WHEN c.type = ? THEN EXISTS (
                   SELECT 1 FROM revlog AS r WHERE r.cid = c.id AND r.id < ?
                   AND {SCHEDULING_ANSWER_SQL}
               ) END
        FROM cards AS c
        WHERE c.odid = 0 AND c.did IN (SELECT value FROM json_each(?))
          AND (
              c.queue IN (?, ?, ?, ?, ?)
              OR (c.queue = ? AND c.type = ?)
          )
        ORDER BY c.due, c.ord, c.id
        """,
        CARD_TYPE_NEW, (clock.captured_at + 1) * 1000, dumps(list(assignments)),
        QUEUE_TYPE_LRN, QUEUE_TYPE_REV, QUEUE_TYPE_DAY_LEARN_RELEARN,
        *buried_queues, QUEUE_TYPE_NEW, CARD_TYPE_NEW,
    )
    cards = {}
    buried_new = {}
    scheduled = defaultdict(list)
    unseen = defaultdict(list)
    reset = defaultdict(list)
    states = {
        CARD_TYPE_LRN: State.Learning,
        CARD_TYPE_REV: State.Review,
        CARD_TYPE_RELEARNING: State.Relearning,
    }

    for card_id, deck_id, note_id, ordinal, queue, kind, due, interval, tie_break, answered in rows:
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
            cohort = reset if answered else unseen
            cohort[deck_id].append(card_id)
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
            tuple(unseen[deck_id]), tuple(reset[deck_id]), deck["name"], new, reviews,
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
