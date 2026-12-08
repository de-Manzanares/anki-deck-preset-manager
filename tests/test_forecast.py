from collections import defaultdict
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import unittest

from anki.collection import Collection
from anki.consts import (
    QUEUE_TYPE_DAY_LEARN_RELEARN,
    QUEUE_TYPE_LRN,
    QUEUE_TYPE_NEW,
    QUEUE_TYPE_REV,
    QUEUE_TYPE_SIBLING_BURIED,
    QUEUE_TYPE_SUSPENDED,
)

from anki_deck_preset_manager.forecast import capture_forecast_snapshot, simulate_forecast
from tests.fixtures import add_deck


MONDAY = datetime(2026, 8, 10, 20)
NOW = int(MONDAY.timestamp())
DAY = 86_400


class ForecastTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.path = directory / "collection.anki2"
        self.col = Collection(str(self.path))
        self.addCleanup(lambda: self.col.close())
        created = (MONDAY - timedelta(days=10)).astimezone()
        self.col.crt = int(created.timestamp())
        self.col.set_config("creationOffset", int(-created.utcoffset().total_seconds() / 60))
        self.col.set_config("rollover", 4)
        self.shared = self.col.decks.add_config_returning_id("Shared")
        self.other = self.col.decks.add_config_returning_id("Other")
        self.first = add_deck(self.col, "French", self.shared)
        self.second = add_deck(self.col, "Spanish", self.shared)
        self.child = add_deck(self.col, "French::Travel", self.other)
        self.today = 10
        self.rollover = int(datetime(2026, 8, 11, 4).timestamp())
        self.log_id = (NOW - DAY) * 1000

    def _card(self, deck, *, queue=None, due=None):
        note = self.col.new_note(self.col.models.by_name("Basic"))
        note["Front"] = f"Question {self.col.note_count() + 1}"
        note["Back"] = "Answer"
        self.col.add_note(note, deck)
        card = note.cards()[0]
        if queue is not None:
            card.queue = queue
            card.due = due
            self.col.update_card(card)
        return card.id

    def _log(self, card, *intervals, at=None, ease=3, kind=1, factor=2500):
        for interval in intervals:
            self.log_id += 1
            self.col.db.execute(
                "INSERT INTO revlog (id, cid, usn, ease, ivl, lastIvl, factor, time, type)"
                " VALUES (?, ?, -1, ?, ?, 0, ?, 1000, ?)",
                self.log_id if at is None else at * 1000, card, ease, interval, factor, kind,
            )

    def _training(self, deck, *intervals):
        card = self._card(deck, queue=QUEUE_TYPE_SUSPENDED, due=0)
        self._log(card, *intervals)

    def _capture(self):
        return capture_forecast_snapshot(self.col, now=NOW)

    def _counts(self, result, deck):
        return [
            (day.existing.cards, day.introductions.cards, day.follow_ups.cards, day.answers)
            for day in result.by_deck[deck]
        ]

    def test_pooled_stock_keeps_deck_and_due_order(self):
        later = self._card(self.first, queue=QUEUE_TYPE_NEW, due=20)
        earlier = self._card(self.first, queue=QUEUE_TYPE_NEW, due=10)
        child = self._card(self.child)
        self.assertLess(later, earlier)

        result = simulate_forecast(self._capture(), 3, {self.first: 1}, pooled_decks=(self.first, self.child))
        self.assertEqual(
            [(gap.day, gap.deck_id, gap.card_id) for gap in result.gaps],
            [(0, self.first, earlier), (1, self.first, later), (2, self.child, child)],
        )

    def test_introduction_follows_monday_tuesday_friday_and_stops_at_horizon(self):
        self._training(self.second, 1, 3, 90)
        self._card(self.first)
        snapshot = self._capture()

        forecast = simulate_forecast(snapshot, 5, {self.first: 1})
        short = simulate_forecast(snapshot, 4, {self.first: 1})

        self.assertEqual(self._counts(forecast, self.first), [
            (0, 1, 0, 1), (0, 0, 1, 1), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 1, 1),
        ])
        self.assertEqual(short.by_deck[self.first], forecast.by_deck[self.first][:4])
        self.assertEqual(forecast.gaps, ())
        self.assertEqual(self._counts(forecast, self.second), [(0, 0, 0, 0)] * 5)

    def test_same_day_repeats_and_exact_rollover_from_intraday_due_times(self):
        self._training(self.first, -10, 18, 18)
        self._training(self.child, -10, 18)
        before = self._card(self.first, queue=QUEUE_TYPE_LRN, due=self.rollover - 11)
        at = self._card(self.child, queue=QUEUE_TYPE_LRN, due=self.rollover - 10)
        self._log(before, 6, ease=0, kind=4)
        self._log(at, 6, kind=3, factor=0)
        self._card(self.first)

        forecast = simulate_forecast(self._capture(), 2, {self.first: 1})

        self.assertEqual(self._counts(forecast, self.first), [(1, 1, 0, 4), (0, 0, 0, 0)])
        self.assertEqual(self._counts(forecast, self.child), [(1, 0, 0, 1), (1, 0, 0, 1)])
        self.assertEqual(forecast.by_deck[self.first][0].introductions.answers, 2)
        self.assertEqual(forecast.gaps, ())

    def test_stock_is_bounded_by_rate_and_direct_deck_assignment(self):
        self._training(self.first, 1, 90)
        self._training(self.child, 2, 90)
        self._card(self.first)
        self._card(self.first)
        for _ in range(3):
            self._card(self.second)
        self._card(self.child)
        reset = self._card(self.first)
        self._log(reset, 1)
        self._card(self.first, queue=QUEUE_TYPE_SIBLING_BURIED, due=0)

        snapshot = self._capture()
        forecast = simulate_forecast(snapshot, 4, {self.first: 5, self.second: 1, self.child: 0})

        self.assertEqual(self._counts(forecast, self.first), [
            (0, 2, 0, 2), (0, 0, 2, 2), (0, 0, 0, 0), (0, 0, 0, 0),
        ])
        self.assertEqual(self._counts(forecast, self.second), [
            (0, 1, 0, 1), (0, 1, 1, 2), (0, 1, 1, 2), (0, 0, 1, 1),
        ])
        self.assertEqual(self._counts(forecast, self.child), [(0, 0, 0, 0)] * 4)
        self.assertEqual(snapshot.distributions[self.shared][1].sample_size, 2)

    def test_existing_workload_retains_seeded_draws_across_intro_selection(self):
        self._training(self.first, 1, 0, 1, 90)
        self._training(self.second, 3, 0, 3, 90)
        for index in range(12):
            card = self._card(self.second, queue=QUEUE_TYPE_REV, due=self.today)
            self._log(card, 1 if index % 2 else 3)
            self._card(self.first)
        snapshot = self._capture()

        baseline = simulate_forecast(snapshot, 5, {}, seed=37)
        forecast = simulate_forecast(snapshot, 5, {self.first: 3, self.second: 1}, seed=37)

        self.assertEqual(forecast, simulate_forecast(
            snapshot, 5, {self.second: 1, self.first: 3}, seed=37,
        ))
        for deck_id, days in baseline.by_deck.items():
            self.assertEqual([day.existing for day in days], [
                day.existing for day in forecast.by_deck[deck_id]
            ])
            self.assertTrue(all(day.answers == day.existing.answers for day in days))
        self.assertGreater(baseline.by_deck[self.second][1].existing.cards, 0)
        self.assertGreater(baseline.by_deck[self.second][3].existing.cards, 0)

    def test_native_review_and_interday_use_day_numbers_and_actual_answer_counts(self):
        self._training(self.first, 99, 3, 99, 90)
        self._training(self.child, 99, 1, 90)
        overdue = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today - 1)
        interday = self._card(self.child, queue=QUEUE_TYPE_DAY_LEARN_RELEARN, due=self.today + 1)
        outside = self._card(self.child, queue=QUEUE_TYPE_REV, due=self.today + 5)
        self._log(overdue, 99)
        self._log(interday, 99)
        self._log(outside, 99)
        self._log(overdue, 700, ease=0, kind=5)

        forecast = simulate_forecast(self._capture(), 5, {})

        self.assertEqual([day.existing.cards for day in forecast.by_deck[self.first]], [1, 0, 0, 1, 0])
        self.assertEqual([day.existing.cards for day in forecast.by_deck[self.child]], [0, 1, 1, 0, 0])
        self.assertEqual(forecast.gaps, ())

    def test_exact_usable_bucket_takes_precedence_over_neighbors(self):
        self._training(self.first, 1, 0, 3)
        self._training(self.second, 1, 2, 3)
        card = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today)
        self._log(card, 1)

        snapshot = self._capture()
        forecast = simulate_forecast(snapshot, 4, {}, seed=1)

        self.assertEqual(
            [day.existing.cards for day in forecast.by_deck[self.first]],
            [1, 0, 1, 0],
        )
        self.assertEqual(
            [(entry.amount, entry.frequency) for entry in snapshot.distributions[self.shared][2].intervals],
            [(0, 1), (2, 1)],
        )
        self.assertEqual(forecast.gaps, ())

    def test_nearest_usable_count_selects_delay_without_changing_answer_ordinal(self):
        cases = (
            ("Closer lower", (2, 0, 0, 11), 2, [0, 2]),
            ("Closer upper", (12, 0, 0, 3, 17), 3, [0, 3, 6]),
            ("Only upper", (0, 3, 17), 1, [0, 3, 6]),
            ("Tie picks lower", (2, 0, 11), 2, [0, 2]),
        )
        for name, intervals, first_answer, expected_days in cases:
            with self.subTest(name=name):
                preset = self.col.decks.add_config_returning_id(name)
                deck = add_deck(self.col, name, preset)
                self._training(deck, *intervals)
                card = self._card(deck, queue=QUEUE_TYPE_REV, due=self.today)
                self._log(card, *intervals[:first_answer - 1])

                forecast = simulate_forecast(self._capture(), 8, {})

                self.assertEqual(
                    [index for index, day in enumerate(forecast.by_deck[deck]) if day.existing.cards],
                    expected_days,
                )
                self.assertEqual(forecast.gaps, ())

    def test_tail_fallback_repeats_inside_horizon_without_recording_gaps(self):
        self._training(self.second, 2)
        self._card(self.first)

        forecast = simulate_forecast(self._capture(), 5, {self.first: 1})

        self.assertEqual(self._counts(forecast, self.first), [
            (0, 1, 0, 1), (0, 0, 0, 0), (0, 0, 1, 1), (0, 0, 0, 0), (0, 0, 1, 1),
        ])
        self.assertEqual(forecast.gaps, ())

    def test_preset_without_usable_history_counts_only_current_answer(self):
        self._training(self.second, 1)
        self._training(self.child, 0)
        self._card(self.first)
        zero_only = self._card(self.child)
        no_history_intro = self._card(1)
        no_history_review = self._card(1, queue=QUEUE_TYPE_REV, due=self.today)

        forecast = simulate_forecast(self._capture(), 3, {self.first: 1, self.child: 1, 1: 1})

        self.assertEqual(self._counts(forecast, self.first), [
            (0, 1, 0, 1), (0, 0, 1, 1), (0, 0, 1, 1),
        ])
        self.assertEqual(self._counts(forecast, self.child), [(0, 1, 0, 1), (0, 0, 0, 0), (0, 0, 0, 0)])
        self.assertEqual(self._counts(forecast, 1), [(1, 1, 0, 2), (0, 0, 0, 0), (0, 0, 0, 0)])
        self.assertEqual({
            (gap.card_id, gap.deck_id, gap.preset_id, gap.day, gap.answer_count)
            for gap in forecast.gaps
        }, {
            (zero_only, self.child, self.other, 0, 1),
            (no_history_intro, 1, 1, 0, 1),
            (no_history_review, 1, 1, 0, 1),
        })

    def test_capture_freezes_training_and_card_state_without_writes(self):
        borrowed = self._card(self.second, queue=QUEUE_TYPE_REV, due=self.today)
        unseen = self._card(self.first)
        self._log(borrowed, 1)
        filtered = self.col.decks.new_deck_legacy(filtered=True)
        filtered["name"] = "Temporary study"
        filtered["terms"][0][0] = "deck:Spanish"
        filtered_id = self.col.decks.add_deck_legacy(filtered).id
        self.col.sched.rebuild_filtered_deck(filtered_id)
        self.assertEqual(self.col.get_card(borrowed).odid, self.second)
        self.assertEqual(self.col.get_card(unseen).odid, 0)
        before = self._collection_state()

        snapshot = self._capture()
        self.assertEqual(self._collection_state(), before)
        self.assertEqual(snapshot.distributions[self.shared][1].intervals[0].probability, Fraction(1))
        self.assertNotIn(filtered_id, snapshot.decks)
        self.assertEqual(snapshot.decks[self.second].scheduled_cards, ())
        with self.assertRaises(TypeError):
            snapshot.distributions[self.shared][2] = snapshot.distributions[self.shared][1]
        self._log(unseen, 90)
        self.col.close()

        forecast = simulate_forecast(snapshot, 2, {self.first: 1})
        self.assertEqual(self._counts(forecast, self.first), [(0, 1, 0, 1), (0, 0, 1, 1)])

    def test_default_clock_matches_anki_without_initializing_missing_rollover(self):
        self.col.remove_config("rollover")
        before = self._collection_state()

        snapshot = capture_forecast_snapshot(self.col)

        self.assertEqual(self._collection_state(), before)
        self.assertEqual(snapshot.clock.today, self.col.sched.today)
        self.assertEqual(snapshot.clock.next_rollover, self.col.sched.day_cutoff)

    def test_persisted_clock_settings_follow_native_normalization(self):
        for rollover, creation_offset in ((24, 0), (-1, 0), ("4", 0), (0, 1440)):
            with self.subTest(rollover=rollover, creation_offset=creation_offset):
                self.col.close()
                self.col.reopen()
                self.col.set_config("rollover", rollover)
                self.col.set_config("creationOffset", creation_offset)
                self.col.add_custom_undo_entry("Before reading clock")
                before = self._collection_state()

                snapshot = capture_forecast_snapshot(self.col)

                self.assertEqual(self._collection_state(), before)
                self.assertEqual(snapshot.clock.today, self.col.sched.today)
                self.assertEqual(snapshot.clock.next_rollover, self.col.sched.day_cutoff)

    def test_backtest_scores_held_out_answers_after_reopening_cutoff(self):
        self._training(self.second, 1, 1, 90)
        existing = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today)
        unseen = self._card(self.first)
        preview = self._card(self.first, queue=QUEUE_TYPE_SUSPENDED, due=0)
        self._log(existing, 1)
        cutoff_decks = dict(self.col.db.all("SELECT id, did FROM cards"))

        # Persist the cutoff independently before generating any held-out answers.
        cutoff_path = self.path.with_name("cutoff.anki2")
        self.col.close()
        copyfile(self.path, cutoff_path)
        self.col.reopen()
        cutoff = Collection(str(cutoff_path))
        self.addCleanup(cutoff.close)
        at_cutoff = capture_forecast_snapshot(cutoff, now=NOW)

        # A synthetic study session with a repeated answer, an off-schedule
        # answer, a preview, and a deck move after the cutoff.
        self._log(existing, 90, at=NOW + 60)
        self._log(unseen, -600, at=NOW + 120)
        self._log(unseen, 2, at=NOW + 720)
        self._log(existing, 90, at=self.rollover + 60)
        self._log(unseen, 90, at=self.rollover + DAY + 60)
        self._log(preview, 90, at=self.rollover + 2 * DAY + 60, kind=3, factor=0)
        self._log(preview, 90, at=self.rollover + 2 * DAY + 120, ease=0, kind=4)
        self.col.set_deck([unseen], self.child)

        reopened_cutoff = capture_forecast_snapshot(cutoff, now=NOW)
        self.assertEqual(reopened_cutoff, at_cutoff)
        result = simulate_forecast(reopened_cutoff, 4, {self.first: 1})
        observed = defaultdict(set)
        for answer_at, card_id in self.col.db.all(
            "SELECT id, cid FROM revlog WHERE id >= ? AND id < ? AND ease > 0"
            " AND (type != 3 OR factor != 0)",
            NOW * 1000, at_cutoff.clock.start_at(4) * 1000,
        ):
            day = at_cutoff.clock.day_index(answer_at // 1000)
            observed[cutoff_decks[card_id], day].add(card_id)

        first_actual = [len(observed[self.first, day]) for day in range(4)]
        first_projected = [
            day.existing.cards + day.introductions.cards + day.follow_ups.cards
            for day in result.by_deck[self.first]
        ]
        self.assertEqual(first_actual, [2, 1, 1, 0])
        self.assertEqual(first_projected, [2, 2, 1, 0])
        errors = [abs(projected - actual) for projected, actual in zip(
            first_projected, first_actual, strict=True,
        )]
        self.assertEqual(errors, [0, 1, 0, 0])
        self.assertTrue(all(not observed[self.child, day] for day in range(4)))

    def test_invalid_horizon_and_rates_fail_clearly(self):
        snapshot = self._capture()
        for horizon in (0, -1, 1.5):
            with self.subTest(horizon=horizon), self.assertRaisesRegex(ValueError, "horizon"):
                simulate_forecast(snapshot, horizon, {})
        for rates in ({self.first: -1}, {self.first: 1.5}, {999: 1}):
            with self.subTest(rates=rates), self.assertRaisesRegex(ValueError, "rate|deck"):
                simulate_forecast(snapshot, 1, rates)

    def _collection_state(self):
        return (
            self.col.db.all("SELECT * FROM col"),
            self.col.db.all("SELECT * FROM config ORDER BY key"),
            self.col.db.all("SELECT * FROM cards ORDER BY id"),
            self.col.db.all("SELECT * FROM revlog ORDER BY id"),
            self.col.undo_status(),
        )
