from datetime import date, datetime, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from anki.collection import Collection

from anki_deck_preset_manager.new_cards_admitted import read_new_cards_admitted
from tests.fixtures import add_deck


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
        self.assertEqual(report.total, sum(count for _, count in report.preset_rows))
        self.assertTrue(all(count > 0 for _, count in report.preset_rows))
        self.assertEqual(len(report.daily), (report.end - report.start).days + 1)
        return rows

    def test_counts_first_study_transitions_and_uses_current_direct_home_paths(self):
        names = ("Parent preset", "Child preset", "Other preset")
        parent, child, other = (
            add_deck(self.col, path, self.col.decks.add_config_returning_id(name))
            for path, name in zip(("Parent", "Parent::Same", "Other::Same"), names, strict=True)
        )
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
        self.assertEqual(dict(read_new_cards_admitted(self.col, 1, now=self.now).preset_rows),
                         {"Parent preset": 1, "Other preset": 1})

        rescheduling = self.filtered("Rescheduling", "Parent::Same", True)
        filtered.load()
        self.answer(filtered, 1)
        self.assertEqual((filtered.did, filtered.odid), (rescheduling, child))
        recent_answer = self.col.db.scalar("SELECT max(id) FROM revlog WHERE cid = ?", filtered.id)
        self.col.db.execute(
            "UPDATE revlog SET id = ? WHERE id = ?", int(self.recent * 1000), recent_answer,
        )
        self.assertEqual(self.counts(), {"Parent": 1, "Parent::Same": 1, "Other::Same": 1})
        self.assertEqual(dict(read_new_cards_admitted(self.col, 1, now=self.now).preset_rows),
                         dict.fromkeys(names, 1))

    def test_preset_rows_follow_current_direct_assignments_without_changing_admission_days(self):
        col = self.col
        shared = col.decks.add_config_returning_id("Shared")
        child_config = col.decks.add_config("Child preset")
        col.decks.add_config_returning_id("Unused")
        parent = add_deck(col, "Parent", shared)
        sibling = add_deck(col, "Other", shared)
        child = add_deck(col, "Parent::Child", child_config["id"])
        moved = self.card(parent)
        self.answer(moved, 4)
        self.place_history(moved, datetime(2024, 3, 10, 8).timestamp())
        for deck, count in ((sibling, 2), (child, 3)):
            for _ in range(count):
                card = self.card(deck)
                self.answer(card, 4)
                self.place_history(card, self.recent)
        expected_daily = {date(2024, 3, 10): 1, date(2024, 3, 30): 5}

        def assert_report(decks, presets):
            report = read_new_cards_admitted(col, 1, now=self.now)
            self.assertEqual(dict(report.rows), decks)
            self.assertEqual(dict(report.preset_rows), presets)
            self.assertEqual(sum(count for _, count in report.preset_rows), report.total)
            self.assertEqual(sum(report.daily), report.total)
            self.assertEqual({
                report.start + timedelta(days=index): count
                for index, count in enumerate(report.daily) if count
            }, expected_daily)

        assert_report({"Parent": 1, "Other": 2, "Parent::Child": 3},
                      {"Shared": 3, "Child preset": 3})
        col.set_deck([moved.id], child)
        decks = {"Other": 2, "Parent::Child": 4}
        assert_report(decks, {"Shared": 2, "Child preset": 4})
        col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(sibling), child_config["id"])
        assert_report(decks, {"Child preset": 6})
        child_config["name"] = "Renamed child preset"
        col.decks.update_config(child_config)
        assert_report(decks, {"Renamed child preset": 6})

    def test_separate_duplicate_and_missing_presets_have_distinct_labels(self):
        col = self.col
        first = col.decks.add_config_returning_id("Twin")
        second = col.decks.add_config_returning_id("Twin")
        generated_name = col.decks.add_config_returning_id(f"Twin (ID {first})")
        reserved_name = col.decks.add_config_returning_id("Missing preset")
        for index, (preset, count) in enumerate(
            ((first, 1), (second, 2), (generated_name, 3),
             (reserved_name, 4), (9998, 2), (9999, 3))
        ):
            deck = self.deck(f"Deck {index}")
            for _ in range(count):
                card = self.card(deck)
                self.answer(card, 4)
                self.place_history(card, self.recent)
            col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(deck), preset)
            self.assertEqual(col.decks.get_legacy(deck)["conf"], preset)

        report = read_new_cards_admitted(col, 1, now=self.now)
        self.assertEqual(sorted(count for _, count in report.preset_rows), [1, 2, 3, 4, 5])
        labels = {count: label for label, count in report.preset_rows}
        self.assertEqual(len(set(labels.values())), 5)
        self.assertTrue(labels[1].startswith("Twin"))
        self.assertTrue(labels[2].startswith("Twin"))
        self.assertEqual(labels[3], f"Twin (ID {first})")
        self.assertTrue(labels[4].startswith("Missing preset"))
        self.assertEqual(labels[5], "Missing preset")
        self.assertEqual(sum(report.daily), report.total)
        self.assertEqual(report.total, 15)

    def test_each_restart_counts_on_its_study_day_in_the_current_deck_and_preset(self):
        col = self.col
        destination = add_deck(col, "Destination", col.decks.add_config_returning_id("Moved"))
        boundary = int(datetime(2024, 3, 15, 4).timestamp() * 1000)
        card = self.card()
        self.answer(card, 4)
        for index, fsrs in enumerate((False, True)):
            col.set_config("fsrs", fsrs)
            col.sched.schedule_cards_as_new([card.id], reset_counts=fsrs)
            card.load()
            self.assertEqual(self.counts(now=time.time() + 1), {"Default": index + 1})
            self.answer(card, 1)
            self.assertEqual(card.type, 1)
            self.answer(card, 3)
        # Place the initial admission just before rollover and both restarts after.
        ids = col.db.list("SELECT id FROM revlog WHERE cid = ? ORDER BY id", card.id)
        for offset, row_id in enumerate(ids, start=-1):
            col.db.execute("UPDATE revlog SET id = ? WHERE id = ?", boundary + offset, row_id)
        col.set_deck([card.id], destination)
        report = read_new_cards_admitted(col, 1, now=self.now)
        self.assertEqual(report.rows, (("Destination", 3),))
        self.assertEqual(report.preset_rows, (("Moved", 3),))
        self.assertEqual(report.total, 3)
        self.assertEqual({report.start + timedelta(days=i): count
                          for i, count in enumerate(report.daily) if count},
                         {date(2024, 3, 14): 1, date(2024, 3, 15): 2})
        col.remove_notes([card.nid])
        self.assertEqual(self.counts(), {})

    def test_undo_reanswer_leaves_only_original_admission(self):
        card = self.card()
        self.answer(card, 4)
        self.col.sched.schedule_cards_as_new([card.id], reset_counts=False)
        card.load()
        self.answer(card, 4)
        now = time.time() + 1
        self.assertEqual(self.counts(now=now), {"Default": 2})
        self.col.undo()
        self.assertEqual(self.counts(now=now), {"Default": 1})

    def test_restart_after_earlier_history_outside_period(self):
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

        self.assertEqual(self.counts(), {"Default": 1})
        self.assertEqual(self.counts(3), {"Default": 2})

    def test_only_grading_from_new_counts_after_manual_placement(self):
        manual = self.card()
        self.col.sched.set_due_date([manual.id], "1")
        manual.load()
        self.answer(manual, 3)
        self.assertEqual(self.counts(now=time.time() + 1), {})
        self.col.sched.schedule_cards_as_new([manual.id])
        manual.load()
        self.answer(manual, 4)
        self.place_history(manual, self.recent)

        self.assertEqual(self.counts(), {"Default": 1})

    def test_missing_first_answer_does_not_turn_learning_into_admission(self):
        incomplete = self.card()
        self.answer(incomplete, 1)
        self.answer(incomplete, 3)
        self.col.db.execute(
            "DELETE FROM revlog WHERE id = (SELECT min(id) FROM revlog WHERE cid = ?)", incomplete.id,
        )
        self.place_history(incomplete, self.recent)

        self.assertEqual(self.counts(), {})

    def test_restart_counts_despite_missing_first_answer(self):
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

        self.assertEqual(self.counts(), {"Default": 1})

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
        self.answer(card, 1)
        self.answer(card, 3)
        self.assertEqual(self.counts(now=time.time() + 1), {"Zero steps": 1})
        self.col.sched.schedule_cards_as_new([card.id], reset_counts=False)
        card.load()
        self.answer(card, 1)
        self.place_history(card, self.recent)
        self.assertEqual(self.counts(), {"Zero steps": 2})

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
