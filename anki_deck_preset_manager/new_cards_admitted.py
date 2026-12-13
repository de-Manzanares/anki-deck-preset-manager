"""Count graded transitions out of New in a calendar window."""

from __future__ import annotations

from bisect import bisect_right
from calendar import monthrange
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from time import time as now_timestamp
from typing import TYPE_CHECKING

from .review_history import SCHEDULING_ANSWER_SQL

if TYPE_CHECKING:
    from anki.collection import Collection


MISSING_PRESET = "Missing preset"

ADMISSIONS_SQL = f"""
SELECT coalesce(nullif(c.odid, 0), c.did), start.id
FROM revlog AS start
JOIN cards AS c ON c.id = start.cid
WHERE start.id >= ? AND start.id < ?
    AND start.type = 0 AND start.ease BETWEEN 1 AND 4
    AND start.lastIvl = 0
    AND coalesce((
        SELECT r.type = 4 FROM revlog AS r
        WHERE r.cid = start.cid AND r.id < start.id
          AND ((r.type = 4 AND r.factor = 0) OR ({SCHEDULING_ANSWER_SQL}))
        ORDER BY r.id DESC LIMIT 1
    ), 1)
"""


@dataclass(frozen=True)
class NewCardsAdmittedReport:
    start: date
    end: date
    next_rollover: float
    rows: tuple[tuple[str, int], ...]
    daily: tuple[int, ...]
    preset_rows: tuple[tuple[str, int], ...]

    @property
    def total(self) -> int:
        return sum(count for _, count in self.rows)


def read_new_cards_admitted(
    col: Collection, months: int, *, now: float | None = None,
) -> NewCardsAdmittedReport:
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
    day_count = (end - start).days + 1
    cutoffs = [int(datetime.combine(start + timedelta(days=day), rollover).timestamp() * 1000)
               for day in range(day_count + 1)]
    upper = cutoffs[-1] / 1000

    # A native answer from New has Learning type and a zero previous interval,
    # even when the answer graduates the card. Zero-minute steps can repeat
    # that signature, so require the first scheduling answer since the last
    # native reset (manual entry with zero factor), or in the entire history.
    stop_ms = min(cutoffs[-1], int(now * 1000) + 1)
    deck_names = {deck.id: deck.name for deck in col.decks.all_names_and_ids(include_filtered=False)}
    deck_counts: Counter[int] = Counter()
    daily = [0] * day_count
    for deck_id, review_ms in col.db.all(ADMISSIONS_SQL, cutoffs[0], stop_ms):
        if deck_id in deck_names:
            deck_counts[deck_id] += 1
            daily[bisect_right(cutoffs, review_ms) - 1] += 1
    rows = tuple((name, deck_counts[deck_id]) for deck_id, name in deck_names.items()
                 if deck_counts[deck_id])
    preset_rows = _preset_rows(col, deck_counts)
    return NewCardsAdmittedReport(start, end, upper, rows, tuple(daily), preset_rows)


def _preset_rows(col: Collection, deck_counts: Counter[int]) -> tuple[tuple[str, int], ...]:
    if not deck_counts:
        return ()
    assignments = {int(deck["id"]): int(deck["conf"])
                   for deck in col.decks.all() if not deck["dyn"]}
    names = {int(config["id"]): config["name"] for config in col.decks.all_config()}
    counts: Counter[int | None] = Counter()
    for deck_id, count in deck_counts.items():
        preset_id = assignments.get(deck_id)
        counts[preset_id if preset_id in names else None] += count

    active_names = Counter(names[preset_id] for preset_id in counts if preset_id is not None)
    if None in counts:
        active_names[MISSING_PRESET] += 1
    rows = []
    for preset_id, count in counts.items():
        label = MISSING_PRESET if preset_id is None else names[preset_id]
        if preset_id is not None and active_names[label] > 1:
            # A user-provided name can have the same text as an ID-qualified label.
            while label in active_names:
                label += f" (ID {preset_id})"
        rows.append((label, count))
    return tuple(rows)
