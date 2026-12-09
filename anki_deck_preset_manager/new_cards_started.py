"""Count Anki cards whose first recorded study started in a calendar window."""

from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from time import time as now_timestamp
from typing import TYPE_CHECKING

from .review_history import SCHEDULING_ANSWER_SQL

if TYPE_CHECKING:
    from anki.collection import Collection


STARTED_COUNTS_SQL = f"""
SELECT coalesce(nullif(c.odid, 0), c.did), count(*)
FROM revlog AS start
JOIN cards AS c ON c.id = start.cid
WHERE start.id >= ? AND start.id < ?
    AND start.type = 0 AND start.ease BETWEEN 1 AND 4
    AND start.lastIvl = 0
    AND NOT EXISTS (
        SELECT 1 FROM revlog AS r
        WHERE r.cid = start.cid AND r.id < start.id AND {SCHEDULING_ANSWER_SQL}
    )
GROUP BY coalesce(nullif(c.odid, 0), c.did)
"""


@dataclass(frozen=True)
class NewCardsStartedReport:
    start: date
    end: date
    next_rollover: float
    rows: tuple[tuple[str, int], ...]

    @property
    def total(self) -> int:
        return sum(count for _, count in self.rows)


def read_new_cards_started(
    col: Collection, months: int, *, now: float | None = None,
) -> NewCardsStartedReport:
    """Read one report from the open collection in a serialized collection operation."""
    now = now_timestamp() if now is None else now
    rollover = time(hour=col.get_preferences().scheduling.rollover)
    end = datetime.fromtimestamp(now).date()
    if now < datetime.combine(end, rollover).timestamp():
        end -= timedelta(days=1)

    year, month_index = divmod(end.year * 12 + end.month - 1 - months, 12)
    month = month_index + 1
    start = date(year, month, min(end.day, monthrange(year, month)[1]))
    # Resolve each date in local time so the boundaries use their own UTC offsets.
    lower = datetime.combine(start, rollover).timestamp()
    upper = datetime.combine(end + timedelta(days=1), rollover).timestamp()

    # A native answer from New has Learning type and a zero previous interval,
    # even when the answer graduates the card. Earlier real answers of any
    # type rule out a second start, including when the first start was lost.
    stop_ms = min(int(upper * 1000), int(now * 1000) + 1)
    counts = dict(col.db.all(STARTED_COUNTS_SQL, int(lower * 1000), stop_ms))
    rows = tuple(
        (deck.name, counts[deck.id])
        for deck in col.decks.all_names_and_ids(include_filtered=False)
        if deck.id in counts
    )
    return NewCardsStartedReport(start, end, upper, rows)
