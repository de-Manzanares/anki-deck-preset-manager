"""Summarize the next intervals assigned in a preset's review history."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from json import dumps
from types import MappingProxyType
from typing import Literal

from anki.collection import Collection
from anki.decks import DeckConfigId


@dataclass(frozen=True)
class IntervalFrequency:
    amount: int
    unit: Literal["days", "seconds"]
    frequency: int
    probability: Fraction


@dataclass(frozen=True)
class AnswerDistribution:
    sample_size: int
    intervals: tuple[IntervalFrequency, ...]


def read_interval_distributions(
    col: Collection, preset_id: DeckConfigId,
) -> Mapping[int, AnswerDistribution]:
    """Return an immutable snapshot keyed by observed one-based answer counts.

    Counts use available scheduling answers in each card's history. Temporary
    filtered decks borrow cards from the ordinary decks that own their histories.
    An unobserved answer count is absent.
    """
    deck_ids = [
        int(deck["id"]) for deck in col.decks.all()
        if not deck["dyn"] and int(deck["conf"]) == preset_id
    ]
    if not deck_ids:
        return MappingProxyType({})

    # Card Info converts both stored interval units to seconds. Aggregate raw
    # revlog intervals in SQLite so the original units and frequencies survive.
    # Match RevlogEntry::has_rating_and_affects_scheduling in Anki. A zero
    # factor in a filtered entry (type 3) means practice without rescheduling.
    # Keep the home-deck checks separate so SQLite can use both deck indexes.
    rows = col.db.all(
        """
        WITH selected_decks AS (
            SELECT value FROM json_each(?)
        ), numbered_answers AS (
            SELECT row_number() OVER (PARTITION BY r.cid ORDER BY r.id) AS answer_count,
                   r.ivl
            FROM cards AS c
            JOIN revlog AS r ON r.cid = c.id
            WHERE ((c.odid = 0 AND c.did IN selected_decks)
                OR (c.odid != 0 AND c.odid IN selected_decks))
              AND r.ease > 0 AND NOT (r.type = 3 AND r.factor = 0)
        )
        SELECT answer_count, ivl, count(*)
        FROM numbered_answers
        GROUP BY answer_count, ivl
        ORDER BY answer_count, ivl
        """,
        dumps(deck_ids),
    )
    counts: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for answer_count, interval, frequency in rows:
        counts[answer_count].append((interval, frequency))

    distributions = {}
    for answer_count, intervals in counts.items():
        sample_size = sum(frequency for _, frequency in intervals)
        distributions[answer_count] = AnswerDistribution(
            sample_size,
            tuple(
                IntervalFrequency(
                    abs(interval), "days" if interval > 0 else "seconds",
                    frequency, Fraction(frequency, sample_size),
                )
                for interval, frequency in intervals
            ),
        )
    return MappingProxyType(distributions)
