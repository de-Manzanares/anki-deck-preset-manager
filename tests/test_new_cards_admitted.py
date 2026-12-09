from datetime import date, datetime, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from anki.collection import Collection

from anki_deck_preset_manager.new_cards_admitted import read_new_cards_admitted


class NewCardsAdmittedTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.col = Collection(str(Path(directory.name) / "collection.anki2"))
        self.addCleanup(self.col.close)
        prefs = self.col.get_preferences()
        prefs.scheduling.rollover = 4
        self.col.set_preferences(prefs)
        self.now = datetime(2024, 3, 31, 12).timestamp()
        self.recent = datetime(2024, 3, 30, 8).timestamp()
        self.older = datetime(2024, 2, 15, 8).timestamp()
        self.model = self.col.models.by_name("Basic")

    def deck(self, name):
        return self.col.decks.add_normal_deck_with_name(name).id

    def card(self, deck=1):
        note = self.col.new_note(self.model)
        note["Front"] = f"Card {self.col.note_count()}"
        self.col.add_note(note, deck)
        return note.cards()[0]

    def answer(self, card, ease):
        card.start_timer()
        self.col.sched.answerCard(card, ease)

    def place_history(self, card, at):
        rows = self.col.db.list("SELECT id FROM revlog WHERE cid = ? ORDER BY id", card.id)
        for index, review_id in enumerate(rows):
            self.col.db.execute(
                "UPDATE revlog SET id = ? WHERE id = ?",
                int(at * 1000) + (card.id % 10000) * 100 + index, review_id,
            )

    def filtered(self, name, home, reschedule):
        deck = self.col.decks.new_deck_legacy(filtered=True)
        deck.update(name=name, resched=reschedule, terms=[[f"deck:{home} is:new", 100, 0]])
        deck_id = self.col.decks.add_deck_legacy(deck).id
        self.col.sched.rebuild_filtered_deck(deck_id)
        return deck_id

    def counts(self, months=1, now=None):
        report = read_new_cards_admitted(self.col, months, now=self.now if now is None else now)
        rows = dict(report.rows)
        self.assertEqual(report.total, sum(rows.values()))
        self.assertEqual(report.total, sum(report.daily))
        self.assertEqual(len(report.daily), (report.end - report.start).days + 1)
        return rows

    def test_counts_first_study_transitions_and_uses_current_direct_home_paths(self):
        parent = self.deck("Parent")
        child = self.deck("Parent::Same")
        other = self.deck("Other::Same")
        learning = self.card(parent)
        for ease in (1, 3, 4, 1, 3):
            self.answer(learning, ease)
        self.place_history(learning, self.recent)

        direct = self.card(parent)
        self.answer(direct, 4)
        self.place_history(direct, self.recent)
        self.col.set_deck([direct.id], other)

        filtered = self.card(child)
        preview = self.filtered("Preview", "Parent::Same", False)
        filtered.load()
        self.assertEqual(filtered.did, preview)
        self.answer(filtered, 3)
        self.place_history(filtered, self.older)
        self.assertEqual(self.counts(), {"Parent": 1, "Other::Same": 1})

        rescheduling = self.filtered("Rescheduling", "Parent::Same", True)
        filtered.load()
        self.answer(filtered, 1)
        self.assertEqual((filtered.did, filtered.odid), (rescheduling, child))
        recent_answer = self.col.db.scalar("SELECT max(id) FROM revlog WHERE cid = ?", filtered.id)
        self.col.db.execute(
            "UPDATE revlog SET id = ? WHERE id = ?", int(self.recent * 1000), recent_answer,
        )
        self.assertEqual(self.counts(), {"Parent": 1, "Parent::Same": 1, "Other::Same": 1})

    def test_earlier_history_prevents_restart_and_manual_placement_is_not_study(self):
        reset = self.card()
        self.answer(reset, 4)
        self.col.sched.schedule_cards_as_new([reset.id], reset_counts=True)
        reset.load()
        self.answer(reset, 4)
        self.place_history(reset, self.older)
        last_id = self.col.db.scalar("SELECT max(id) FROM revlog WHERE cid = ?", reset.id)
        self.col.db.execute(
            "UPDATE revlog SET id = ? WHERE id = ?", int(self.recent * 1000), last_id,
        )

        manual = self.card()
        self.col.sched.set_due_date([manual.id], "1")
        manual.load()
        self.answer(manual, 3)
        self.col.sched.schedule_cards_as_new([manual.id])
        manual.load()
        self.answer(manual, 4)
        self.place_history(manual, self.recent)

        incomplete = self.card()
        self.answer(incomplete, 1)
        self.answer(incomplete, 3)
        self.col.db.execute(
            "DELETE FROM revlog WHERE id = (SELECT min(id) FROM revlog WHERE cid = ?)", incomplete.id,
        )
        self.place_history(incomplete, self.recent)

        prior_review = self.card()
        self.answer(prior_review, 4)
        self.answer(prior_review, 3)
        self.col.db.execute(
            "DELETE FROM revlog WHERE cid = ? AND type = 0", prior_review.id,
        )
        self.col.sched.schedule_cards_as_new([prior_review.id])
        prior_review.load()
        self.answer(prior_review, 4)
        self.place_history(prior_review, self.recent)

        self.assertEqual(self.counts(), {})
        self.assertEqual(self.counts(3), {"Default": 1})

    def test_no_learning_steps_deletion_and_native_undo(self):
        deck = self.deck("No steps")
        config = self.col.decks.config_dict_for_deck_id(deck)
        config["new"]["delays"] = []
        self.col.decks.update_config(config)
        keep = self.card(deck)
        self.answer(keep, 3)
        self.assertEqual(keep.type, 2)
        self.place_history(keep, self.recent)
        removed = self.card(deck)
        self.answer(removed, 4)
        self.place_history(removed, self.recent)
        self.col.remove_notes([removed.nid])
        undone = self.card(deck)
        self.answer(undone, 4)
        self.col.undo()
        self.assertFalse(self.col.db.scalar("SELECT 1 FROM revlog WHERE cid = ?", undone.id))
        self.assertEqual(self.counts(), {"No steps": 1})

    def test_zero_duration_first_learning_step_counts(self):
        deck = self.deck("Zero steps")
        config = self.col.decks.config_dict_for_deck_id(deck)
        config["new"]["delays"] = [0]
        self.col.decks.update_config(config)
        card = self.card(deck)
        self.answer(card, 1)
        self.assertEqual(card.type, 1)
        self.assertEqual(self.col.db.first(
            "SELECT ivl, lastIvl FROM revlog WHERE cid = ?", card.id,
        ), [0, 0])
        self.place_history(card, self.recent)
        self.assertEqual(self.counts(), {"Zero steps": 1})

    def test_daily_counts_follow_study_cutoffs_and_current_home_deck(self):
        moved_to = self.deck("Current home")
        boundary = int(datetime(2024, 3, 15, 4).timestamp() * 1000)
        for timestamp in (boundary - 1, boundary, boundary + 1):
            card = self.card()
            self.answer(card, 4)
            self.col.set_deck([card.id], moved_to)
            self.col.db.execute("UPDATE revlog SET id = ? WHERE cid = ?", timestamp, card.id)
        report = read_new_cards_admitted(self.col, 1, now=self.now)
        days = {report.start + timedelta(days=index): count
                for index, count in enumerate(report.daily) if count}
        self.assertEqual(days, {date(2024, 3, 14): 1, date(2024, 3, 15): 2})
        self.assertEqual(report.rows, (("Current home", 3),))

    @unittest.skipUnless(hasattr(time, "tzset"), "requires a controllable local timezone")
    def test_calendar_windows_and_cutoff_across_daylight_saving(self):
        with patch.dict(os.environ, {"TZ": "EST5EDT,M3.2.0,M11.1.0"}):
            time.tzset()
            try:
                self.check_calendar_windows()
            finally:
                # Restore the process timezone after patch.dict restores TZ.
                self.addCleanup(time.tzset)

    def check_calendar_windows(self):
        now = datetime(2024, 3, 31, 3, 59).timestamp()
        for months, month, year in ((1, 2, 2024), (3, 12, 2023), (6, 9, 2023),
                                    (9, 6, 2023), (12, 3, 2023)):
            with self.subTest(months=months):
                report = read_new_cards_admitted(self.col, months, now=now)
                self.assertEqual(report.start, date(year, month, 29 if months == 1 else 30))
                self.assertEqual(report.end, date(2024, 3, 30))
        cutoff = datetime(2024, 3, 31, 4).timestamp()
        report = read_new_cards_admitted(self.col, 1, now=cutoff)
        self.assertEqual((report.start, report.end), (date(2024, 2, 29), date(2024, 3, 31)))

        # Use literal millisecond offsets so the two excluded events cannot be
        # accidentally moved across either boundary by fixture ID generation.
        start = int(datetime(2024, 2, 29, 4).timestamp() * 1000)
        stop = int(datetime(2024, 4, 1, 4).timestamp() * 1000)
        for timestamp, name in ((start - 1, "Before"), (start, "First"),
                                (stop - 1, "Last"), (stop, "After")):
            card = self.card(self.deck(name))
            self.answer(card, 4)
            self.col.db.execute("UPDATE revlog SET id = ? WHERE cid = ?", timestamp, card.id)
        self.assertEqual(self.counts(now=cutoff), {"First": 1})
        self.assertEqual(self.counts(now=(stop - 1) / 1000), {"First": 1, "Last": 1})
