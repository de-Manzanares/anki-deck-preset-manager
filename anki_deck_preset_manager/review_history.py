"""Identify graded reviews that affect the card's scheduling."""

# Anki stores ease=0 for manual scheduling changes, and factor=0 on a
# filtered-deck answer that was practice without rescheduling.
SCHEDULING_ANSWER_SQL = "r.ease BETWEEN 1 AND 4 AND r.type BETWEEN 0 AND 3 AND NOT (r.type = 3 AND r.factor = 0)"
