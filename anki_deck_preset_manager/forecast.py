"""Capture and simulate a read-only projection of Anki study workload."""

from bisect import bisect_left
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from heapq import heapify, heappop, heappush
from json import dumps
from random import Random
from time import time
from types import MappingProxyType

from anki.cards import CardId
from anki.collection import Collection
from anki.consts import (
    QUEUE_TYPE_DAY_LEARN_RELEARN,
    QUEUE_TYPE_LRN,
    QUEUE_TYPE_NEW,
    QUEUE_TYPE_REV,
)
from anki.decks import DeckConfigId, DeckId

from .review_history import (
    AnswerDistribution,
    IntervalFrequency,
    SCHEDULING_ANSWER_SQL,
    read_interval_distributions,
)


_SECONDS_PER_DAY = 86_400


@dataclass(frozen=True)
class StudyDayClock:
    today: int
    captured_at: int
    next_rollover: int

    def day_index(self, at: int) -> int:
        """Map a timestamp to a day relative to the capture's study day."""
        return (at - self.next_rollover) // _SECONDS_PER_DAY + 1

    def start_at(self, day: int) -> int:
        return self.next_rollover + (day - 1) * _SECONDS_PER_DAY


@dataclass(frozen=True)
class ScheduledCard:
    card_id: CardId
    due_at: int
    completed_answers: int


@dataclass(frozen=True)
class DeckForecastSnapshot:
    preset_id: DeckConfigId
    scheduled_cards: tuple[ScheduledCard, ...]
    unseen_card_ids: tuple[CardId, ...]


@dataclass(frozen=True)
class ForecastSnapshot:
    clock: StudyDayClock
    decks: Mapping[DeckId, DeckForecastSnapshot]
    distributions: Mapping[DeckConfigId, Mapping[int, AnswerDistribution]]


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
    answer_count: int


@dataclass(frozen=True)
class ForecastResult:
    by_deck: Mapping[DeckId, tuple[DailyWorkload, ...]]
    gaps: tuple[ProjectionGap, ...]


@dataclass(order=True, frozen=True)
class _DueAnswer:
    at: int
    card_id: CardId
    deck_id: DeckId = field(compare=False)
    answer_count: int = field(compare=False)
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
        today = (now - int(creation_rollover.timestamp())) // _SECONDS_PER_DAY
    else:
        created = datetime.fromtimestamp(col.crt, creation_timezone)
        today = (local_now.date() - created.date()).days - (not passed)
    return StudyDayClock(
        today=max(0, today),
        captured_at=now,
        next_rollover=rollover_at + _SECONDS_PER_DAY if passed else rollover_at,
    )


def capture_forecast_snapshot(col: Collection, *, now: int | None = None) -> ForecastSnapshot:
    """Read ordinary decks, eligible cards and training data from an open collection.

    Call as one serialized collection operation. When reopening a historical
    backup for a backtest, pass the Unix timestamp of its actual cutoff as now.
    """
    clock = read_study_day_clock(col, now=now)
    assignments = {
        DeckId(deck["id"]): DeckConfigId(deck["conf"])
        for deck in col.decks.all() if not deck["dyn"]
    }
    distributions = {
        preset_id: read_interval_distributions(col, preset_id)
        for preset_id in sorted(set(assignments.values()))
    }
    rows = col.db.all(
        f"""
        SELECT c.id, c.did, c.queue, c.due, count(r.id)
        FROM cards AS c
        LEFT JOIN revlog AS r ON r.cid = c.id AND {SCHEDULING_ANSWER_SQL}
        WHERE c.odid = 0 AND c.did IN (SELECT value FROM json_each(?))
          AND c.queue IN (?, ?, ?, ?)
        GROUP BY c.id
        ORDER BY c.due, c.id
        """,
        dumps(list(assignments)), QUEUE_TYPE_NEW, QUEUE_TYPE_LRN, QUEUE_TYPE_REV,
        QUEUE_TYPE_DAY_LEARN_RELEARN,
    )
    scheduled = defaultdict(list)
    unseen = defaultdict(list)
    for card_id, deck_id, queue, due, completed_answers in rows:
        if queue == QUEUE_TYPE_NEW:
            if completed_answers == 0:
                unseen[deck_id].append(card_id)
            continue
        # Learning may already have a precise time. Review and interday
        # learning store a collection day and are available at its rollover.
        due_at = due if queue == QUEUE_TYPE_LRN else clock.start_at(due - clock.today)
        scheduled[deck_id].append(ScheduledCard(card_id, due_at, completed_answers))

    decks = {
        deck_id: DeckForecastSnapshot(
            preset_id, tuple(scheduled[deck_id]), tuple(unseen[deck_id]),
        )
        for deck_id, preset_id in assignments.items()
    }
    return ForecastSnapshot(clock, MappingProxyType(decks), MappingProxyType(distributions))


@dataclass(frozen=True)
class _UsableDelays:
    by_count: Mapping[int, tuple[IntervalFrequency, ...]]
    counts: tuple[int, ...]

    @classmethod
    def from_history(cls, history: Mapping[int, AnswerDistribution]) -> "_UsableDelays":
        by_count = {}
        for count, distribution in history.items():
            usable = tuple(
                interval for interval in distribution.intervals
                if interval.amount > 0 and interval.frequency > 0
            )
            if usable:
                by_count[count] = usable
        return cls(by_count, tuple(sorted(by_count)))

    def for_answer(self, answer_count: int) -> tuple[IntervalFrequency, ...]:
        if not self.counts:
            return ()
        index = bisect_left(self.counts, answer_count)
        # Exact matches have zero distance. Otherwise, favor the lower
        # neighbor when both sides are equally close.
        if index == len(self.counts) or (
            index > 0
            and answer_count - self.counts[index - 1] <= self.counts[index] - answer_count
        ):
            index -= 1
        return self.by_count[self.counts[index]]


def _draw_next_time(
    intervals: tuple[IntervalFrequency, ...],
    generator: Random,
    clock: StudyDayClock,
    answered_at: int,
    day: int,
) -> int | None:
    if not intervals:
        return None
    # Integer frequencies represent the probability ratios exactly, including
    # when zero-length buckets have been removed.
    draw = generator.randrange(sum(interval.frequency for interval in intervals))
    for interval in intervals:
        if draw < interval.frequency:
            if interval.unit == "days":
                return clock.start_at(day + interval.amount)
            return answered_at + interval.amount
        draw -= interval.frequency
    raise AssertionError("An interval draw must select a positive-frequency bucket")


def simulate_forecast(
    snapshot: ForecastSnapshot,
    horizon: int,
    daily_introductions: Mapping[DeckId, int],
    *,
    seed: int = 0,
    first_day_rates: Mapping[DeckId, int] | None = None,
    pooled_decks: tuple[DeckId, ...] = (),
    cancelled: Callable[[], bool] | None = None,
) -> ForecastResult:
    """Project one seeded realization for horizon study days, starting today.

    An ordered pool uses a single daily rate keyed by its first deck ID.
    """
    if type(horizon) is not int or horizon <= 0:
        raise ValueError("Forecast horizon must be a positive integer")
    today_rates = first_day_rates or {}
    for deck_id, rate in (*daily_introductions.items(), *today_rates.items()):
        if deck_id not in snapshot.decks:
            raise ValueError(f"Unknown introduction deck {deck_id}")
        if type(rate) is not int or rate < 0:
            raise ValueError(f"Introduction rate for deck {deck_id} must be a non-negative integer")

    if pooled_decks and (
        daily_introductions.keys() != {pooled_decks[0]} or today_rates
        or len(set(pooled_decks)) != len(pooled_decks)
        or any(deck_id not in snapshot.decks for deck_id in pooled_decks)
    ):
        raise ValueError("An introduction pool requires distinct known decks and one daily rate.")

    clock = snapshot.clock
    existing_rng = Random(seed)
    introduced_rng = Random(seed ^ 1)
    forecast_end = clock.start_at(horizon)
    usable_delays = {
        preset_id: _UsableDelays.from_history(history)
        for preset_id, history in snapshot.distributions.items()
    }
    due = [
        _DueAnswer(
            max(card.due_at, clock.captured_at), card.card_id, deck_id, card.completed_answers + 1,
        )
        for deck_id, deck in snapshot.decks.items()
        for card in deck.scheduled_cards
        if card.due_at < forecast_end
    ]
    heapify(due)
    stocks = {
        source: (
            (deck_id, card_id)
            for deck_id in pooled_decks or (source,)
            for card_id in snapshot.decks[deck_id].unseen_card_ids
        )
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
                heappush(due, _DueAnswer(start, card_id, deck_id, 1, day))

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

            preset_id = snapshot.decks[event.deck_id].preset_id
            intervals = usable_delays[preset_id].for_answer(event.answer_count)
            next_at = _draw_next_time(intervals, generator, clock, event.at, day)
            if next_at is None:
                gaps.append(ProjectionGap(
                    event.deck_id, event.card_id, preset_id, day, event.answer_count,
                ))
            elif next_at < forecast_end:
                heappush(due, _DueAnswer(
                    next_at, event.card_id, event.deck_id, event.answer_count + 1, event.introduced_day,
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
