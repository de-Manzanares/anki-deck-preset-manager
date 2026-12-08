from datetime import datetime
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from anki.collection import Collection
from anki.scheduler.v3 import CardAnswer

from anki_deck_preset_manager.review_history import read_interval_distributions
from tests.fixtures import add_deck


class ReviewHistoryTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.col = Collection(str(Path(folder) / "collection.anki2"))
        self.addCleanup(self.col.close)
        self.shared = self.col.decks.add_config_returning_id("Shared")
        self.other = self.col.decks.add_config_returning_id("Other")
        self.first = add_deck(self.col, "First", self.shared)
        self.second = add_deck(self.col, "Second", self.shared)
        self.other_deck = add_deck(self.col, "First::Other", self.other)

    def _add_card(self, deck_id):
        note = self.col.new_note(self.col.models.by_name("Basic"))
        note["Front"] = f"Question {self.col.note_count() + 1}"
        note["Back"] = "Answer"
        self.col.add_note(note, deck_id)
        return note.cards()[0]

    def _add_log(self, card, offset, interval, *, ease=3, factor=2500, kind=1):
        # Test histories use explicit same-day timestamps and raw Anki interval units.
        self.col.db.execute(
            "INSERT INTO revlog (id, cid, usn, ease, ivl, lastIvl, factor, time, type)"
            " VALUES (?, ?, -1, ?, ?, 0, ?, 1000, ?)",
            1_700_000_000_000 + offset, card.id, ease, interval, factor, kind,
        )

    def _buckets(self, distribution):
        return {
            (entry.amount, entry.unit): (entry.frequency, entry.probability)
            for entry in distribution.intervals
        }

    def test_combines_decks_and_reports_exact_relative_frequencies(self):
        first = self._add_card(self.first)
        second = self._add_card(self.first)
        third = self._add_card(self.second)
        outsider = self._add_card(self.other_deck)
        self._add_card(self.second)
        self._add_log(first, 1000, 1)
        self._add_log(second, 2000, 1)
        self._add_log(third, 3000, 2)
        self._add_log(outsider, 4000, 99)

        history = read_interval_distributions(self.col, self.shared)

        self.assertEqual(set(history), {1})
        self.assertEqual(history[1].sample_size, 3)
        self.assertEqual(self._buckets(history[1]), {
            (1, "days"): (2, Fraction(2, 3)),
            (2, "days"): (1, Fraction(1, 3)),
        })
        self.assertIsNone(history.get(2))

    def test_numbers_scheduling_answers_in_order_and_preserves_units(self):
        first = self._add_card(self.first)
        second = self._add_card(self.second)
        # Insert some rows out of order. Every timestamp is on the same day.
        self._add_log(first, 8000, 11, kind=2)
        self._add_log(first, 1000, -86_400, factor=0, kind=0)
        self._add_log(first, 3000, 96, ease=0, kind=4)  # Set Due Date
        self._add_log(first, 4000, -600, ease=1, factor=0, kind=3)  # Preview
        self._add_log(first, 5000, 0, ease=0, factor=0, kind=4)  # Reset
        self._add_log(first, 6000, 98, ease=0, kind=5)  # Reschedule on change
        self._add_log(first, 7000, 7, kind=3)  # Filtered, with rescheduling
        self._add_log(second, 2000, 1)
        self._add_log(second, 7500, 8)

        history = read_interval_distributions(self.col, self.shared)

        self.assertEqual(set(history), {1, 2, 3})
        self.assertEqual([history[count].sample_size for count in (1, 2, 3)], [2, 2, 1])
        self.assertEqual(self._buckets(history[1]), {
            (1, "days"): (1, Fraction(1, 2)),
            (86_400, "seconds"): (1, Fraction(1, 2)),
        })
        self.assertEqual(self._buckets(history[2]), {
            (7, "days"): (1, Fraction(1, 2)),
            (8, "days"): (1, Fraction(1, 2)),
        })
        self.assertEqual(self._buckets(history[3]), {(11, "days"): (1, Fraction(1))})

    def test_uses_original_ordinary_deck_during_filtered_study(self):
        inside = self._add_card(self.first)
        outside = self._add_card(self.other_deck)
        self._add_log(inside, 1000, 4)
        self._add_log(outside, 2000, 99)
        filtered = self.col.decks.new_deck_legacy(filtered=True)
        filtered["name"] = "Temporary study"
        filtered_id = self.col.decks.add_deck_legacy(filtered).id
        self.assertEqual(self.col.sched.rebuild_filtered_deck(filtered_id).count, 2)
        for card, home in ((inside, self.first), (outside, self.other_deck)):
            card.load()
            self.assertEqual((card.did, card.odid), (filtered_id, home))

        during_study = read_interval_distributions(self.col, self.shared)
        self.col.sched.empty_filtered_deck(filtered_id)
        after_study = read_interval_distributions(self.col, self.shared)

        self.assertEqual(during_study, after_study)
        self.assertEqual(during_study[1].sample_size, 1)
        self.assertEqual(self._buckets(during_study[1]), {(4, "days"): (1, Fraction(1))})

    def test_matches_ordered_intervals_shown_in_card_info(self):
        # Keep Again's learning step on the current study day and in the queue.
        preferences = self.col.get_preferences()
        preferences.scheduling.rollover = (datetime.now().hour + 12) % 24
        preferences.scheduling.learn_ahead_secs = 20 * 60
        self.col.set_preferences(preferences)
        card_id = self._add_card(self.first).id
        self.col.decks.set_current(self.first)
        for rating in (CardAnswer.AGAIN, CardAnswer.EASY):
            queued = self.col.sched.get_queued_cards().cards
            self.assertEqual([entry.card.id for entry in queued], [card_id])
            card = self.col.get_card(card_id)
            card.start_timer()
            self.col.sched.answer_card(self.col.sched.build_answer(
                card=card, states=queued[0].states, rating=rating,
            ))
        self.col.sched.set_due_date([card_id], "7")
        info = self.col.card_stats_data(card_id)
        self.assertEqual([entry.button_chosen for entry in info.revlog], [0, 4, 1])

        history = read_interval_distributions(self.col, self.shared)

        graded = [entry for entry in reversed(info.revlog) if entry.button_chosen]
        self.assertEqual(set(history), {1, 2})
        for count, (entry, unit) in enumerate(zip(graded, ("seconds", "days"), strict=True), start=1):
            distribution = history[count]
            seconds_per_unit = 86_400 if unit == "days" else 1
            self.assertEqual(distribution.sample_size, 1)
            self.assertEqual(self._buckets(distribution), {
                (entry.interval // seconds_per_unit, unit): (1, Fraction(1)),
            })

    def test_missing_when_no_scheduling_answers_are_available(self):
        card = self._add_card(self.first)
        self._add_log(card, 1000, 5, ease=0, kind=4)
        self.assertEqual(read_interval_distributions(self.col, self.shared), {})
        self.assertEqual(read_interval_distributions(self.col, self.other), {})
        unassigned = self.col.decks.add_config_returning_id("Unassigned")
        self.assertEqual(read_interval_distributions(self.col, unassigned), {})

    def test_read_only_snapshot_survives_reassignment_and_collection_close(self):
        card = self._add_card(self.first)
        self._add_log(card, 1000, 4)
        self.col.add_custom_undo_entry("Before reading history")
        before = self._collection_state()

        history = read_interval_distributions(self.col, self.shared)

        self.assertEqual(self._collection_state(), before)
        deck = self.col.decks.get_legacy(self.first)
        deck["conf"] = self.other
        self.col.decks.update_dict(deck)
        self._add_log(card, 2000, 6)
        self.assertEqual(read_interval_distributions(self.col, self.shared), {})
        current = read_interval_distributions(self.col, self.other)
        self.assertEqual(set(current), {1, 2})
        self.assertEqual(self._buckets(current[2]), {(6, "days"): (1, Fraction(1))})
        self.col.close()

        self.assertEqual(set(history), {1})
        self.assertEqual(self._buckets(history[1]), {(4, "days"): (1, Fraction(1))})
        with self.assertRaises(TypeError):
            history[2] = history[1]

    def _collection_state(self):
        return (
            self.col.db.all("SELECT * FROM col"),
            self.col.db.all("SELECT * FROM cards ORDER BY id"),
            self.col.db.all("SELECT * FROM revlog ORDER BY id"),
            sorted(self.col.decks.all(), key=lambda deck: deck["id"]),
            sorted(self.col.decks.all_config(), key=lambda config: config["id"]),
            self.col.undo_status(),
        )
