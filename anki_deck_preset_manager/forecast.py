"""Simulate Anki study workload from a captured collection snapshot."""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from heapq import heapify, heappop, heappush
from math import inf
from random import Random
from types import MappingProxyType

from anki.cards import CardId
from anki.consts import QUEUE_TYPE_DAY_LEARN_RELEARN, QUEUE_TYPE_LRN, QUEUE_TYPE_NEW, QUEUE_TYPE_REV
from anki.decks import DeckConfigId, DeckId

from ._fsrs import Card, Rating, Scheduler
from .forecast_fsrs import SECONDS_PER_DAY, next_review, utc
from .forecast_snapshot import (
    DeckForecastSnapshot as DeckForecastSnapshot,
    ForecastSnapshot as ForecastSnapshot,
    ReviewPriorityState,
    ScheduledCard as ScheduledCard,
    StudyCard as StudyCard,
    StudyDayClock as StudyDayClock,
    capture_forecast_snapshot as capture_forecast_snapshot,
    read_study_day_clock as read_study_day_clock,
)
from .inventory import Limit


FSRS_REQUIRED = "Enable FSRS in Anki’s Deck Options to see Predicted Daily Load."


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


@dataclass
class _RootQueues:
    pending: list[_DueAnswer] = field(default_factory=list)
    backlog: defaultdict[int, list[_DueAnswer]] = field(default_factory=lambda: defaultdict(list))
    stock: dict[tuple[DeckId, CardId], None] = field(default_factory=dict)


@dataclass
class _DailyLimits:
    new_left: dict[DeckId, int | float]
    review_left: dict[DeckId, int]
    coupled: Mapping[DeckId, bool]

    def new_space(self, deck_id: DeckId) -> bool:
        return self.new_left[deck_id] > 0 and (not self.coupled[deck_id] or self.review_left[deck_id] > 0)


@dataclass
class _StudyDay:
    index: int
    start: int
    end: int
    limits: _DailyLimits
    cards: Counter[tuple[DeckId, str]] = field(default_factory=Counter)
    answers: Counter[tuple[DeckId, str]] = field(default_factory=Counter)
    seen: set[CardId] = field(default_factory=set)
    buried: defaultdict[int, set[int]] = field(default_factory=lambda: defaultdict(set))


@dataclass(frozen=True)
class _DeckTree:
    paths: dict[DeckId, tuple[DeckId, ...]]
    ranks: dict[DeckId, int]


@dataclass(frozen=True)
class _AnswerModel:
    forecast_end: int
    schedulers: Mapping[DeckId, Scheduler]
    existing_rng: Random
    introduced_rng: Random


def _remaining(limit: Limit, day: int, studied: int) -> int:
    return limit.effective_today - studied if day == 0 else limit.recurring


def _daily_limits(
    snapshot: ForecastSnapshot,
    paths: Mapping[DeckId, tuple[DeckId, ...]],
    overrides: Mapping[DeckId, int],
    saved_rates: bool,
    day: int,
    coupled: Mapping[DeckId, bool],
) -> _DailyLimits:
    new: dict[DeckId, int | float] = {}
    reviews: dict[DeckId, int] = {}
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
    return _DailyLimits(new, reviews, coupled)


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


def _deck_tree(decks: Mapping[DeckId, DeckForecastSnapshot]) -> _DeckTree:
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
    return _DeckTree(paths, ranks)


# Answer-time burying never crosses back into an earlier gather phase.
_ALL_BURY_QUEUES = (QUEUE_TYPE_DAY_LEARN_RELEARN, QUEUE_TYPE_REV, QUEUE_TYPE_NEW)
_ANSWER_BURY_QUEUES = {
    QUEUE_TYPE_LRN: _ALL_BURY_QUEUES,
    QUEUE_TYPE_DAY_LEARN_RELEARN: _ALL_BURY_QUEUES,
    QUEUE_TYPE_REV: (QUEUE_TYPE_REV, QUEUE_TYPE_NEW),
    QUEUE_TYPE_NEW: (QUEUE_TYPE_NEW,),
}


def _gather_root(
    snapshot: ForecastSnapshot,
    root: DeckId,
    queues: _RootQueues,
    day: _StudyDay,
    tree: _DeckTree,
    cancelled: Callable[[], bool] | None,
) -> list[_DueAnswer]:
    deck = snapshot.decks[root]
    due = queues.pending
    candidates = queues.backlog
    admitted: list[_DueAnswer] = []
    gather_bury = defaultdict(set)
    while due and due[0].at < day.end:
        event = heappop(due)
        if event.queue == QUEUE_TYPE_LRN:
            admitted.append(event)
            note = snapshot.cards[event.card_id].note_id
            gather_bury[note].update(snapshot.decks[event.deck_id].bury_queues)
        else:
            candidates[event.queue].append(event)

    def can_gather(card_id: CardId, deck_id: DeckId, queue: int) -> bool:
        note = snapshot.cards[card_id].note_id
        if queue in day.buried[note]:
            return False
        modes = gather_bury[note]
        allowed = queue not in modes
        modes.update(snapshot.decks[deck_id].bury_queues)
        return allowed

    review_left = day.limits.review_left
    for queue in (QUEUE_TYPE_DAY_LEARN_RELEARN, QUEUE_TYPE_REV):
        if review_left[root] <= 0:
            break
        ordered = sorted(candidates[queue], key=lambda event: _review_order(
            deck.review_order, tree.ranks, snapshot.cards, event, snapshot.clock, day.start,
            snapshot.decks[event.deck_id].settings,
        ))
        deferred = candidates[queue] = []
        for index, event in enumerate(ordered):
            if index % 4096 == 0 and cancelled is not None and cancelled():
                raise CancelledError
            if review_left[root] <= 0:
                deferred.extend(ordered[index:])
                break
            ancestry = tree.paths[event.deck_id]
            if (all(review_left[deck_id] > 0 for deck_id in ancestry)
                    and can_gather(event.card_id, event.deck_id, queue)):
                for deck_id in ancestry:
                    review_left[deck_id] -= 1
                admitted.append(event)
            else:
                deferred.append(event)

    _gather_new_cards(snapshot, root, queues.stock, day, tree, can_gather, admitted, cancelled)
    return admitted


def _gather_new_cards(
    snapshot: ForecastSnapshot,
    root: DeckId,
    stock: dict[tuple[DeckId, CardId], None],
    day: _StudyDay,
    tree: _DeckTree,
    can_gather: Callable[[CardId, DeckId, int], bool],
    admitted: list[_DueAnswer],
    cancelled: Callable[[], bool] | None,
) -> None:
    space = day.limits.new_space
    if not stock or not space(root):
        return

    priority = snapshot.decks[root].new_gather
    candidates_new: Iterable[tuple[DeckId, CardId]] = stock
    if priority in (3, 4, 5):
        salt = ((snapshot.clock.today + day.index) * 2654435761) & 0xffffffff
        candidates_new = sorted(stock, key=lambda entry: _new_card_order(
            priority, tree.ranks, snapshot.cards, entry, salt,
        ))
    introduced = []
    for index, (deck_id, card_id) in enumerate(candidates_new):
        if not space(root):
            break
        if index % 4096 == 0 and cancelled is not None and cancelled():
            raise CancelledError
        ancestry = tree.paths[deck_id]
        if (all(map(space, ancestry)) and day.index >= snapshot.buried_new_until.get(card_id, 0)
                and can_gather(card_id, deck_id, QUEUE_TYPE_NEW)):
            for ancestor in ancestry:
                day.limits.new_left[ancestor] -= 1
                if day.limits.coupled[ancestor]:
                    day.limits.review_left[ancestor] -= 1
            introduced.append((deck_id, card_id))
            admitted.append(_DueAnswer(
                day.start, card_id, deck_id, Card(card_id=card_id, due=utc(day.start)),
                QUEUE_TYPE_NEW, day.start, 0, day.index,
            ))
    for entry in introduced:
        del stock[entry]


def _answer_root(
    snapshot: ForecastSnapshot,
    due: list[_DueAnswer],
    admitted: list[_DueAnswer],
    day: _StudyDay,
    model: _AnswerModel,
    gaps: list[ProjectionGap],
    cancelled: Callable[[], bool] | None,
) -> None:
    clock = snapshot.clock
    heapify(admitted)
    processed = 0
    while admitted:
        if processed % 4096 == 0 and cancelled is not None and cancelled():
            raise CancelledError
        processed += 1
        event = heappop(admitted)
        at = max(day.start, event.at)
        # A native answer can bury siblings still waiting in other
        # roots, limited to its own queue and later gather phases.
        note = snapshot.cards[event.card_id].note_id
        day.buried[note].update(
            snapshot.decks[event.deck_id].bury_queues.intersection(_ANSWER_BURY_QUEUES[event.queue])
        )
        if event.introduced_day is None:
            category = "existing"
            generator = model.existing_rng
        elif event.introduced_day == day.index:
            category = "introductions"
            generator = model.introduced_rng
        else:
            category = "follow_ups"
            generator = model.introduced_rng
        key = (event.deck_id, category)
        day.answers[key] += 1
        if event.card_id not in day.seen:
            day.cards[key] += 1
            day.seen.add(event.card_id)

        scheduler = model.schedulers.get(event.deck_id)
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
                if next_at < model.forecast_end:
                    heappush(admitted if next_at < day.end else due, _DueAnswer(
                        next_at, event.card_id, event.deck_id, updated, queue,
                        next_at, max(1, clock.day_index(next_at) - day.index), event.introduced_day,
                        projected=True,
                    ))
                continue
        gaps.append(ProjectionGap(
            event.deck_id, event.card_id, snapshot.decks[event.deck_id].preset_id, day.index, reason,
        ))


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
    tree = _deck_tree(snapshot.decks)
    roots = sorted({path[-1] for path in tree.paths.values()}, key=tree.ranks.__getitem__)
    schedulers = {
        deck_id: deck.settings.scheduler()
        for deck_id, deck in snapshot.decks.items() if deck.settings is not None
    }
    model = _AnswerModel(forecast_end, schedulers, existing_rng, introduced_rng)
    queues_by_root = {root: _RootQueues() for root in roots}
    for deck_id, deck in snapshot.decks.items():
        root = tree.paths[deck_id][-1]
        queues = queues_by_root[root]
        for card in deck.scheduled_cards:
            if card.eligible_at < forecast_end:
                queues.pending.append(_DueAnswer(
                    card.eligible_at, card.card_id, deck_id, card.model_card(card.eligible_at),
                    card.queue, card.due_at, card.interval,
                ))
        if daily_introductions.get(root, int(saved_rates)):
            for cohort in (deck.unseen_card_ids, deck.reset_card_ids):
                queues.stock.update(dict.fromkeys((deck_id, card_id) for card_id in cohort))
    for root, queues in queues_by_root.items():
        heapify(queues.pending)
        priority = snapshot.decks[root].new_gather
        if queues.stock and priority in (0, 1, 2):
            queues.stock = dict.fromkeys(sorted(
                queues.stock, key=lambda entry: _new_card_order(priority, tree.ranks, snapshot.cards, entry),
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
        limits = _daily_limits(snapshot, tree.paths, daily_introductions, saved_rates, day, coupled)
        study_day = _StudyDay(day, start, end, limits)
        # A root finishes answering before the next root gathers. Answered
        # cards can bury siblings in another root for the rest of this day.
        for root, queues in queues_by_root.items():
            admitted = _gather_root(snapshot, root, queues, study_day, tree, cancelled)
            _answer_root(snapshot, queues.pending, admitted, study_day, model, gaps, cancelled)

        for deck_id, days in workloads.items():
            days.append(DailyWorkload(*(
                WorkloadCount(study_day.cards[deck_id, category], study_day.answers[deck_id, category])
                for category in ("existing", "introductions", "follow_ups")
            )))

    return ForecastResult(
        MappingProxyType({deck_id: tuple(days) for deck_id, days in workloads.items()}),
        tuple(gaps),
    )
