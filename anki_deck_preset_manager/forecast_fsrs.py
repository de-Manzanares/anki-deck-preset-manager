"""Translate between Anki study-day timing and the bundled Py-FSRS scheduler."""

from collections.abc import Sequence
from copy import copy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import ceil, isfinite, log1p
from typing import TYPE_CHECKING

from anki.consts import QUEUE_TYPE_DAY_LEARN_RELEARN, QUEUE_TYPE_LRN, QUEUE_TYPE_REV

from ._fsrs import Card, Rating, Scheduler, State
from ._fsrs.scheduler import DEFAULT_PARAMETERS, LOWER_BOUNDS_PARAMETERS, UPPER_BOUNDS_PARAMETERS

if TYPE_CHECKING:
    from .forecast_snapshot import StudyDayClock


SECONDS_PER_DAY = 86_400


@dataclass(frozen=True)
class FsrsSettings:
    parameters: tuple[float, ...]
    desired_retention: float
    learning_steps: tuple[timedelta, ...]
    relearning_steps: tuple[timedelta, ...]
    maximum_interval: int
    ignore_history_before_ms: int

    def scheduler(self) -> Scheduler:
        return Scheduler(
            parameters=self.parameters,
            desired_retention=self.desired_retention,
            learning_steps=self.learning_steps,
            relearning_steps=self.relearning_steps,
            maximum_interval=self.maximum_interval,
            enable_fuzzing=False,
        )


@dataclass(frozen=True)
class MemoryState:
    stability: float
    difficulty: float
    last_review_at: int

    @classmethod
    def from_values(
        cls, stability: float | None, difficulty: float | None, at: int | None,
    ) -> "MemoryState | None":
        if (stability is None or not isfinite(stability) or stability <= 0
                or difficulty is None or not 1 <= difficulty <= 10 or at is None):
            return None
        return cls(stability, difficulty, at)


def effective_weights(weights: Sequence[float]) -> tuple[float, ...]:
    """Fill and clamp older presets using the pinned native FSRS model's rules."""
    if not weights:
        return DEFAULT_PARAMETERS
    parameters = list(weights)
    if len(parameters) == 17:
        parameters[4] += 2 * parameters[5]
        parameters[5] = log1p(3 * parameters[5]) / 3
        parameters[6] += 0.5
        parameters.extend((0.0, 0.0, 0.0, 0.5))
    elif len(parameters) == 19:
        parameters.extend((0.0, 0.5))
    if len(parameters) != 21 or not all(map(isfinite, parameters)):
        raise ValueError("Invalid FSRS parameters")
    # Anki's Rust model clamps saved f32 weights. This also handles float
    # representations just outside Py-FSRS's bounds, such as 0.8 as an f32.
    return tuple(min(max(weight, lower), upper) for weight, lower, upper in zip(
        parameters, LOWER_BOUNDS_PARAMETERS, UPPER_BOUNDS_PARAMETERS, strict=True,
    ))


def utc(at: int) -> datetime:
    return datetime.fromtimestamp(at, timezone.utc)


def elapsed_days_at(cutoff: int, last_review_at: int) -> int:
    return max(0, (cutoff - last_review_at) // SECONDS_PER_DAY)


def _review(scheduler: Scheduler, card: Card, at: int, rating: Rating, *, elapsed: int) -> Card:
    answered_at = utc(at)
    if card.last_review is not None:
        # The library derives elapsed time from UTC datetimes. Substitute a
        # timestamp for this call only, so it sees Anki's whole-day delta.
        card = copy(card)
        card.last_review = answered_at - timedelta(days=elapsed)
    updated, _ = scheduler.review_card(card, rating, review_datetime=answered_at)
    return updated


def replay_memory(
    settings: FsrsSettings, card_id: int, history: Sequence[tuple[int, int]], cutoff: int,
) -> MemoryState | None:
    """Recover state from grades beginning with actual initial learning."""
    scheduler = Scheduler(
        parameters=settings.parameters, learning_steps=(), relearning_steps=(),
        enable_fuzzing=False,
    )
    first_at = history[0][0]
    previous_days = elapsed_days_at(cutoff, first_at)
    try:
        card = Card(card_id=card_id, due=utc(first_at))
        for answer_at, ease in history:
            days = elapsed_days_at(cutoff, answer_at)
            card = _review(scheduler, card, answer_at, Rating(ease), elapsed=previous_days - days)
            previous_days = days
    except (ArithmeticError, OSError, ValueError):
        return None
    return MemoryState.from_values(card.stability, card.difficulty, history[-1][0])


def next_review(
    scheduler: Scheduler, card: Card, clock: "StudyDayClock", at: int, rating: Rating,
) -> tuple[Card, int, int]:
    """Apply one answer and return its projected due timestamp and queue."""
    day = clock.day_index(at)
    cutoff = clock.answer_cutoff(at)
    elapsed = (
        elapsed_days_at(cutoff, int(card.last_review.timestamp()))
        if card.last_review is not None else 0
    )
    updated = _review(scheduler, card, at, rating, elapsed=elapsed)
    if MemoryState.from_values(updated.stability, updated.difficulty, at) is None:
        raise ValueError("Invalid FSRS memory state")
    due = ceil(updated.due.timestamp())
    if updated.state is State.Review:
        queue = QUEUE_TYPE_REV
        due = clock.start_at(day + (due - at) // SECONDS_PER_DAY)
    elif due >= cutoff:
        queue = QUEUE_TYPE_DAY_LEARN_RELEARN
        days_until_due = (due - cutoff) // SECONDS_PER_DAY + 1
        due = clock.start_at(day + days_until_due)
    else:
        queue = QUEUE_TYPE_LRN
    if due <= at:
        raise ValueError("FSRS due time must advance")
    updated.due = utc(due)
    return updated, due, queue
