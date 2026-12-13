from collections import defaultdict
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
import time

from anki.cards_pb2 import FsrsMemoryState
from anki.collection import Collection
from anki.consts import (
    CARD_TYPE_LRN,
    CARD_TYPE_RELEARNING,
    CARD_TYPE_REV,
    QUEUE_TYPE_DAY_LEARN_RELEARN,
    QUEUE_TYPE_LRN,
    QUEUE_TYPE_MANUALLY_BURIED,
    QUEUE_TYPE_NEW,
    QUEUE_TYPE_REV,
    QUEUE_TYPE_SIBLING_BURIED,
    QUEUE_TYPE_SUSPENDED,
)

from anki_deck_preset_manager._fsrs import Card, Rating, Scheduler, State
from anki_deck_preset_manager.forecast_fsrs import elapsed_days_at, next_review, utc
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
        self.col.set_config("fsrs", True)
        self.shared = self.col.decks.add_config_returning_id("Shared")
        self.other = self.col.decks.add_config_returning_id("Other")
        self.first = add_deck(self.col, "French", self.shared)
        self.second = add_deck(self.col, "Spanish", self.shared)
        self.child = add_deck(self.col, "French::Travel", self.other)
        self.today = 10
        self.rollover = int(datetime(2026, 8, 11, 4).timestamp())
        self.log_id = (NOW - DAY) * 1000

    def _card(self, deck, *, queue=None, due=None, kind=None, remaining=0, memory=None, last=None):
        note = self.col.new_note(self.col.models.by_name("Basic"))
        note["Front"] = f"Question {self.col.note_count() + 1}"
        note["Back"] = "Answer"
        self.col.add_note(note, deck)
        card = note.cards()[0]
        if queue is not None:
            card.queue = queue
            card.due = due
            if kind is None:
                kind = {
                    QUEUE_TYPE_REV: CARD_TYPE_REV,
                    QUEUE_TYPE_DAY_LEARN_RELEARN: CARD_TYPE_LRN,
                    QUEUE_TYPE_LRN: CARD_TYPE_LRN,
                }.get(queue, card.type)
            card.type = kind
            card.left = remaining
            if memory is not None:
                card.memory_state = FsrsMemoryState(stability=memory[0], difficulty=memory[1])
            card.last_review_time = last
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

    def _capture(self):
        return capture_forecast_snapshot(self.col, now=NOW)

    def _counts(self, result, deck):
        return [
            (day.existing.cards, day.introductions.cards, day.follow_ups.cards, day.answers)
            for day in result.by_deck[deck]
        ]

    def test_review_backlog_stays_due_until_a_limited_answer(self):
        root = self.col._backend.get_deck(self.first)
        root.normal.review_limit = 1
        root.common.last_day_studied = self.today
        root.common.review_studied = 1
        self.col._backend.update_deck(root)
        first = self._card(self.child, queue=QUEUE_TYPE_REV, due=self.today - 2,
                           memory=(4, 5), last=NOW - DAY)
        second = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today - 1,
                            memory=(4, 5), last=NOW - DAY)
        snapshot = self._capture()
        seen = []

        def answer(_scheduler, card, clock, at, _rating):
            seen.append((card.card_id, clock.day_index(at)))
            return card, clock.start_at(3), QUEUE_TYPE_REV

        with patch("anki_deck_preset_manager.forecast.next_review", side_effect=answer):
            result = simulate_forecast(snapshot, 3, {})
        self.assertEqual(seen, [(first, 1), (second, 2)])
        self.assertEqual([day.existing.cards for day in result.by_deck[self.child]], [0, 1, 0])

    def test_interday_uses_the_review_ceiling_and_intraday_bypasses_it(self):
        root = self.col._backend.get_deck(self.first)
        root.normal.review_limit = 1
        self.col._backend.update_deck(root)
        review = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today,
                            memory=(4, 5), last=NOW - DAY)
        interday = self._card(self.child, queue=QUEUE_TYPE_DAY_LEARN_RELEARN, due=self.today,
                              memory=(4, 5), last=NOW - DAY, remaining=1)
        intraday = self._card(self.first, queue=QUEUE_TYPE_LRN, due=NOW + 60,
                              memory=(4, 5), last=NOW - DAY, remaining=1)
        unseen = self._card(self.first)
        for ignore_review_limit in (False, True):
            self.col.set_config("newCardsIgnoreReviewLimit", ignore_review_limit)
            seen = {}

            def answer(_scheduler, card, clock, at, _rating):
                seen[card.card_id] = clock.day_index(at)
                return card, clock.start_at(3), QUEUE_TYPE_REV

            with patch("anki_deck_preset_manager.forecast.next_review", side_effect=answer):
                simulate_forecast(self._capture(), 3, {self.first: 1})
            self.assertEqual(seen, {interday: 0, intraday: 0, review: 1,
                                    unseen: 0 if ignore_review_limit else 2})

    def test_root_gather_priority_and_owning_bury_setting_across_roots(self):
        from anki.consts import QUEUE_TYPE_MANUALLY_BURIED

        config = self.col.decks.get_config(self.shared)
        config["newGatherPriority"] = 1  # Lowest position across the selected hierarchy.
        self.col.decks.update_config(config)
        child_config = self.col.decks.get_config(self.other)
        child_config["new"]["bury"] = True
        self.col.decks.update_config(child_config)
        sibling_note = self.col.new_note(self.col.models.by_name("Basic (and reversed card)"))
        sibling_note.fields = ["A note with siblings", "Answer"]
        self.col.add_note(sibling_note, self.child)
        first, sibling = sibling_note.cards()
        first.due = 1
        sibling.due = 1
        sibling.did = self.second
        self.col.update_cards([first, sibling])
        direct = self._card(self.first, queue=QUEUE_TYPE_NEW, due=20)
        unrelated = self._card(self.second, queue=QUEUE_TYPE_NEW, due=5)
        buried = self._card(self.second, queue=QUEUE_TYPE_MANUALLY_BURIED, due=0)
        self.col.set_config("lastUnburied", self.today)
        seen = {}

        def answer(_scheduler, card, clock, at, _rating):
            seen[card.card_id] = clock.day_index(at)
            return card, clock.start_at(3), QUEUE_TYPE_REV

        with patch("anki_deck_preset_manager.forecast.next_review", side_effect=answer):
            simulate_forecast(self._capture(), 3, {self.first: 1, self.second: 2})
        self.assertEqual(seen, {first.id: 0, unrelated: 0, direct: 1, buried: 1, sibling.id: 1})

    def test_relative_overdueness_uses_native_saved_state_and_missing_retention_fallback(self):
        now = int(time.time())
        self.col.crt = now - 30 * DAY
        config = self.col.decks.get_config(self.shared)
        config["reviewOrder"] = 12
        self.col.decks.update_config(config)
        deck = self.col._backend.get_deck(self.first)
        deck.normal.review_limit = 1
        self.col._backend.update_deck(deck)
        today = capture_forecast_snapshot(self.col, now=now).clock.today
        candidates = []
        for overdue, interval, stability in ((5, 1, 50), (1, 10, 1)):
            card_id = self._card(self.first, queue=QUEUE_TYPE_REV, due=today - overdue,
                                 memory=(stability, 5), last=now - (overdue + interval) * DAY)
            card = self.col.get_card(card_id)
            card.ivl = interval
            self.col.update_card(card)
            candidates.append(card_id)
        for retention, expected in ((None, candidates[0]), (.9, candidates[1])):
            with self.subTest(retention=retention):
                for card_id in candidates:
                    card = self.col.get_card(card_id)
                    card.desired_retention = retention
                    self.col.update_card(card)
                self.col.decks.select(self.first)
                native = self.col.sched.get_queued_cards().cards[0].card.id
                snapshot = capture_forecast_snapshot(self.col, now=now)
                seen = []

                def answer(_scheduler, card, clock, _at, _rating):
                    seen.append(card.card_id)
                    return card, clock.start_at(1), QUEUE_TYPE_REV

                with patch("anki_deck_preset_manager.forecast.next_review", side_effect=answer):
                    simulate_forecast(snapshot, 1, {})
                self.assertEqual(native, expected)
                self.assertEqual(seen, [native])

    def test_projected_interday_introduction_displaces_existing_study(self):
        from anki_deck_preset_manager.forecast_view import ForecastInputs, project_view
        from anki_deck_preset_manager.inventory import read_inventory

        root = self.col._backend.get_deck(self.first)
        root.normal.review_limit = 1
        self.col._backend.update_deck(root)
        self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today + 1,
                   memory=(4, 5), last=NOW - DAY)
        unseen = self._card(self.first)
        snapshot = self._capture()
        inputs = ForecastInputs(read_inventory(self.col), snapshot)

        def answer(_scheduler, card, clock, at, _rating):
            if card.card_id == unseen and clock.day_index(at) == 0:
                return card, clock.start_at(1), QUEUE_TYPE_DAY_LEARN_RELEARN
            return card, clock.start_at(3), QUEUE_TYPE_REV

        with patch("anki_deck_preset_manager.forecast.next_review", side_effect=answer):
            series = project_view(inputs, 3, self.first, 1)
        self.assertEqual(series.days, ((0, 1, 0), (0, 0, 1), (1, 0, 0)))
        self.assertEqual(series.zero_new, (0, 1, 0))

    def test_first_answers_preserve_queue_and_due_time_with_hard_horizon(self):
        overdue = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today - 2, memory=(4, 5), last=NOW - DAY)
        timed = self._card(self.first, queue=QUEUE_TYPE_LRN, due=NOW + 123, remaining=1, memory=(2, 3), last=NOW - DAY)
        before = self._card(self.first, queue=QUEUE_TYPE_LRN, due=self.rollover - 1, remaining=1, memory=(2, 3), last=NOW)
        exact = self._card(self.first, queue=QUEUE_TYPE_LRN, due=self.rollover, remaining=1, memory=(2, 3), last=NOW)
        interday = self._card(
            self.child, queue=QUEUE_TYPE_DAY_LEARN_RELEARN, due=self.today + 1,
            kind=CARD_TYPE_RELEARNING, remaining=1, memory=(2, 3), last=NOW,
        )
        review = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today + 2, memory=(4, 5), last=NOW)
        outside = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today + 3, memory=(4, 5), last=NOW)
        snapshot = self._capture()
        self.assertEqual(
            {card.card_id: card.queue for card in snapshot.decks[self.first].scheduled_cards},
            {overdue: QUEUE_TYPE_REV, timed: QUEUE_TYPE_LRN, before: QUEUE_TYPE_LRN,
             exact: QUEUE_TYPE_LRN, review: QUEUE_TYPE_REV, outside: QUEUE_TYPE_REV},
        )
        seen = []

        def past_horizon(_scheduler, card, _clock, at, _rating):
            seen.append((card.card_id, card.state, at))
            return card, snapshot.clock.start_at(3), QUEUE_TYPE_REV

        with patch("anki_deck_preset_manager.forecast.next_review", side_effect=past_horizon):
            result = simulate_forecast(snapshot, 3, {})

        self.assertEqual(seen[:3], [
            (overdue, State.Review, NOW), (timed, State.Learning, NOW + 123),
            (before, State.Learning, self.rollover - 1),
        ])
        self.assertCountEqual(seen[3:5], [
            (exact, State.Learning, self.rollover), (interday, State.Relearning, self.rollover),
        ])
        self.assertEqual(seen[5:], [(review, State.Review, self.rollover + DAY)])
        self.assertEqual(self._counts(result, self.first), [(3, 0, 0, 3), (1, 0, 0, 1), (1, 0, 0, 1)])
        self.assertFalse(result.gaps)

    def test_stored_and_replayed_native_memory_match_without_reading_pre_reset_or_future_grades(self):
        last = NOW - DAY
        # The first two Good answers from the pinned native comparison fixture.
        stored = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today, memory=(2.3065, 2.111), last=last)
        replayed = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today)
        invalid = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today, memory=(0, 3), last=last)
        for offset, card in enumerate((stored, replayed, invalid)):
            # SQLite revlog IDs are global. Use distinct milliseconds within each second.
            for at, ease, kind, factor in (
                (last - 602, 1, 0, 2500), (last - 601, 0, 4, 0),
                (last - 600, 3, 0, 0), (last, 3, 0, 200),
                (last + 60, 1, 3, 0), (last + 61, 0, 5, 2500),
                (NOW + 1, 1, 2, 200),
            ):
                self.col.db.execute(
                    "INSERT INTO revlog VALUES (?, ?, -1, ?, 2, 0, ?, 1000, ?)",
                    at * 1000 + offset, card, ease, factor, kind,
                )

        before = self._collection_state()
        snapshot = self._capture()
        self.assertEqual(self._collection_state(), before)
        self.col.close()
        self.addCleanup(self.col.reopen)
        cards = {card.card_id: card for card in snapshot.decks[self.first].scheduled_cards}
        traces = []
        for card in (stored, replayed, invalid):
            memory = cards[card].memory
            self.assertAlmostEqual(memory.stability, 2.3065, delta=.002)
            self.assertAlmostEqual(memory.difficulty, 2.111, delta=.002)
            self.assertEqual(memory.last_review_at, last)
            scheduler = snapshot.decks[self.first].settings.scheduler()
            model = cards[card].model_card(NOW)
            at = NOW
            trace = []
            for rating in (Rating.Again, Rating.Again, Rating.Good, Rating.Good):
                model, at, _ = next_review(scheduler, model, snapshot.clock, at, rating)
                trace.append((model.state, model.stability, model.difficulty, at))
            traces.append(trace)
        self.assertEqual(traces[0][0][0], State.Relearning)
        self.assertEqual(traces[0][1][0], State.Relearning)
        self.assertEqual(traces[0][2][0], State.Review)
        for other in traces[1:]:
            for baseline, recovered in zip(traces[0], other, strict=True):
                self.assertEqual((baseline[0], baseline[3]), (recovered[0], recovered[3]))
                self.assertAlmostEqual(baseline[1], recovered[1], delta=.002)
                self.assertAlmostEqual(baseline[2], recovered[2], delta=.002)

    def test_rollover_reference_preserves_real_timestamp_and_uses_cutoff_elapsed_days(self):
        clock = self._capture().clock
        engine = self._capture().decks[self.first].settings.scheduler()
        about_to_roll = self.rollover - 60
        starter = Card(
            card_id=1, step=1, due=utc(about_to_roll), last_review=utc(self.rollover - 900),
            stability=2.3065, difficulty=2.118,
        )
        again, due, _ = next_review(engine, starter, clock, about_to_roll, Rating.Again)
        self.assertEqual(due, self.rollover)
        self.assertEqual(again.last_review, utc(about_to_roll))
        self.assertEqual(starter.last_review, utc(self.rollover - 900))
        self.assertAlmostEqual(again.stability, .77510, delta=.002)
        good, due, _ = next_review(engine, again, clock, self.rollover, Rating.Good)
        self.assertEqual(good.state, State.Learning)
        self.assertEqual(due, self.rollover + 600)
        self.assertAlmostEqual(good.stability, 2.64980, delta=.002)
        self.assertAlmostEqual(good.difficulty, 7.382, delta=.002)
        self.assertEqual(elapsed_days_at(self.rollover, self.rollover - DAY), 1)
        self.assertEqual(elapsed_days_at(self.rollover, self.rollover - DAY + 1), 0)
        # One second before rollover keeps the exact same learning step intraday.
        _, due, _ = next_review(engine, starter, clock, about_to_roll - 1, Rating.Again)
        self.assertEqual(due, self.rollover - 1)

    def test_invalid_fsrs_output_counts_current_event_and_stops_one_card(self):
        self._card(self.first)
        self._card(self.second)
        original = Scheduler.review_card

        snapshot = self._capture()
        bad = snapshot.decks[self.first].unseen_card_ids[0]
        for stability, valid_delay in ((float("nan"), True), (1, False)):
            def invalid(scheduler, card, rating, *, review_datetime):
                updated, log = original(scheduler, card, rating, review_datetime=review_datetime)
                if card.card_id == bad:
                    updated.stability = stability
                    if not valid_delay:
                        updated.due = review_datetime
                return updated, log

            with self.subTest(stability=stability, valid_delay=valid_delay), patch.object(
                Scheduler, "review_card", new=invalid,
            ):
                result = simulate_forecast(snapshot, 3, {self.first: 1, self.second: 1}, seed=1)
                self.assertEqual(self._counts(result, self.first), [(0, 1, 0, 1), (0, 0, 0, 0), (0, 0, 0, 0)])
                self.assertGreater(sum(day.answers for day in result.by_deck[self.second]), 1)
                self.assertEqual([(gap.deck_id, gap.card_id) for gap in result.gaps], [(self.first, bad)])

    def test_effective_retention_sets_good_threshold_and_review_interval(self):
        self._card(self.first)
        self._card(self.second)
        deck = self.col._backend.get_deck(self.second)
        deck.normal.desired_retention = .8
        self.col._backend.update_deck(deck)
        snapshot = self._capture()

        high = simulate_forecast(snapshot, 1, {self.first: 1}, seed=1)
        low = simulate_forecast(snapshot, 1, {self.second: 1}, seed=1)
        # Introduction draws for this seed begin .844, .758, .421. At .80
        # the first answer is Again, then two Goods graduate the same card.
        self.assertEqual(self._counts(high, self.first), [(0, 1, 0, 2)])
        self.assertEqual(self._counts(low, self.second), [(0, 1, 0, 3)])

        native = Card(
            card_id=1, state=State.Review, due=utc(NOW), stability=5, difficulty=4,
            last_review=utc(NOW - 5 * DAY),
        )
        high_engine = snapshot.decks[self.first].settings.scheduler()
        low_engine = snapshot.decks[self.second].settings.scheduler()
        _, high_due, _ = next_review(high_engine, native, snapshot.clock, NOW, Rating.Good)
        _, low_due, _ = next_review(low_engine, native, snapshot.clock, NOW, Rating.Good)
        self.assertGreater(low_due, high_due)

    def test_rate_pool_keeps_owning_weights_and_does_not_change_seeded_baseline(self):
        for preset_id, initial_good in ((self.shared, 2.3065), (self.other, 7)):
            config = self.col.decks.get_config(preset_id)
            weights = list(Scheduler().parameters)
            weights[2] = initial_good
            config["fsrsParams6"] = weights
            config["new"]["delays"] = []
            self.col.decks.update_config(config)

        later = self._card(self.first, queue=QUEUE_TYPE_NEW, due=20)
        earlier = self._card(self.first, queue=QUEUE_TYPE_NEW, due=10)
        descendant = self._card(self.child)
        self._card(self.second)
        self._card(self.second, queue=QUEUE_TYPE_REV, due=self.today, memory=(3, 3), last=NOW - DAY)
        snapshot = self._capture()
        self.assertEqual(snapshot.decks[self.first].unseen_card_ids, (earlier, later))
        self.assertEqual(snapshot.decks[self.child].unseen_card_ids, (descendant,))

        baseline = simulate_forecast(snapshot, 12, {}, seed=1)
        forecast = simulate_forecast(snapshot, 12, {self.first: 3}, seed=1)
        short = simulate_forecast(snapshot, 7, {self.first: 3}, seed=1)
        self.assertEqual(forecast, simulate_forecast(snapshot, 12, {self.first: 3}, seed=1))
        for deck_id, days in baseline.by_deck.items():
            self.assertEqual([day.existing for day in days], [day.existing for day in forecast.by_deck[deck_id]])
            self.assertEqual(short.by_deck[deck_id], forecast.by_deck[deck_id][:7])
        self.assertEqual(forecast.by_deck[self.first][0].introductions.cards, 2)
        self.assertEqual(forecast.by_deck[self.first][2].follow_ups.cards, 2)
        self.assertEqual(forecast.by_deck[self.child][0].introductions.cards, 1)
        self.assertEqual(forecast.by_deck[self.child][7].follow_ups.cards, 1)
        self.assertEqual(sum(day.introductions.cards for day in forecast.by_deck[self.second]), 0)
        self.assertEqual(sum(day.introductions.cards for day in forecast.by_deck[self.first]), 2)

    def test_native_reset_returns_studied_card_to_timeline_until_undo(self):
        from anki_deck_preset_manager.forecast_view import new_card_timeline
        from anki_deck_preset_manager.new_cards_admitted import read_new_cards_admitted

        card = self.col.get_card(self._card(self.child))
        card.start_timer()
        self.col.sched.answerCard(card, 4)
        admitted = read_new_cards_admitted(self.col, 1)
        self.assertEqual(admitted.total, 1)
        for clear in (True, False):
            with self.subTest(reset_counts=clear):
                self.col.sched.schedule_cards_as_new([card.id], reset_counts=clear)
                self.assertEqual(self.col.get_card(card.id).reps, 0 if clear else 1)
                snapshot = capture_forecast_snapshot(self.col)
                self.assertEqual(read_new_cards_admitted(self.col, 1), admitted)
                self.assertEqual(self._check_timeline(snapshot.clock.captured_at), new_card_timeline(snapshot))
                self.col.undo()
                self.assertFalse(new_card_timeline(capture_forecast_snapshot(self.col)))
                rows = new_card_timeline(snapshot)
                self.assertEqual([(r.deck, r.remaining, r.days) for r in rows],
                                 [("French::Travel", 1, 1)])
                deck = snapshot.decks[self.child]
                self.assertEqual(deck.reset_card_ids, (card.id,))
                self.assertEqual(deck.unseen_card_ids, ())
                self.assertEqual(deck.scheduled_cards, ())

    def test_reset_and_unseen_cards_share_gather_order_and_limits(self):
        first, middle, last = [
            self._card(self.first, queue=QUEUE_TYPE_NEW, due=due) for due in (1, 2, 3)
        ]
        for card in (first, last):
            self._log(card, 1, 3)
        buried = self._card(self.second, queue=QUEUE_TYPE_SIBLING_BURIED, due=1)
        self._log(buried, 1)
        self.col.set_config("lastUnburied", self.today)
        snapshot = self._capture()
        seen = {}

        def answer(_scheduler, card, clock, at, _rating):
            seen[card.card_id] = clock.day_index(at)
            return card, clock.start_at(3), QUEUE_TYPE_REV

        with patch("anki_deck_preset_manager.forecast.next_review", side_effect=answer):
            simulate_forecast(snapshot, 3, {})
            self.assertFalse(seen)
            result = simulate_forecast(snapshot, 3, {self.first: 1, self.second: 1})
        self.assertEqual(seen, {first: 0, middle: 1, last: 2, buried: 1})
        self.assertEqual([day.introductions.cards for day in result.by_deck[self.first]], [1, 1, 1])
        self.assertEqual([day.introductions.cards for day in result.by_deck[self.second]], [0, 1, 0])

    def test_new_stock_defers_buried_and_excludes_filtered_and_suspended_cards(self):
        borrowed = self._card(self.second, queue=QUEUE_TYPE_REV, due=self.today)
        self._log(borrowed, 1, kind=0)
        filtered = self.col.decks.new_deck_legacy(filtered=True)
        filtered["name"] = "Temporary study"
        filtered["terms"][0][0] = "deck:Spanish"
        filtered_id = self.col.decks.add_deck_legacy(filtered).id
        self.col.sched.rebuild_filtered_deck(filtered_id)
        self.assertEqual(self.col.get_card(borrowed).odid, self.second)
        self._card(self.first, queue=QUEUE_TYPE_SUSPENDED, due=0)
        buried = self._card(self.first, queue=QUEUE_TYPE_SIBLING_BURIED, due=0)
        self.col.set_config("lastUnburied", self.today)
        reset = self._card(self.first)
        self._log(reset, 1)
        self._log(reset, 0, ease=0, kind=4, factor=0)
        unseen = self._card(self.first)
        self._log(unseen, -60, kind=3, factor=0)
        self._log(unseen, 10, kind=4, ease=0)
        before = self._collection_state()

        snapshot = self._capture()

        self.assertEqual(self._collection_state(), before)
        self.assertNotIn(filtered_id, snapshot.decks)
        self.assertEqual(snapshot.decks[self.second].scheduled_cards, ())
        self.assertEqual(snapshot.decks[self.first].unseen_card_ids, (buried, unseen))
        self.assertEqual(snapshot.decks[self.first].reset_card_ids, (reset,))
        self.assertEqual(snapshot.buried_new_until, {buried: 1})
        result = simulate_forecast(snapshot, 2, {self.first: 2})
        self.assertEqual([day.introductions.cards for day in result.by_deck[self.first]], [2, 1])
        self.col.set_config("lastUnburied", self.today - 1)
        self.assertFalse(self._capture().buried_new_until)
        self.col.set_config("lastUnburied", self.today + 1)
        snapshot = self._capture()
        self.assertEqual(snapshot.buried_new_until, {buried: 2})
        result = simulate_forecast(snapshot, 3, {self.first: 2})
        self.assertEqual([day.introductions.cards for day in result.by_deck[self.first]], [2, 0, 1])
        self.assertEqual(snapshot.decks[self.first].scheduled_cards, ())

    def _check_timeline(self, now=NOW):
        from anki_deck_preset_manager import forecast_snapshot
        from anki_deck_preset_manager.forecast_view import new_card_timeline

        full = capture_forecast_snapshot(self.col, now=now)
        with (
            patch.object(self.col, "get_card", side_effect=AssertionError("hydrated a card")),
            patch.object(forecast_snapshot, "_card_history", side_effect=AssertionError("read history")),
            patch.object(forecast_snapshot, "replay_memory", side_effect=AssertionError("replayed history")),
        ):
            focused = forecast_snapshot.read_timeline(self.col, now=now)
        self.assertEqual(focused.clock, full.clock)
        self.assertEqual(focused.fsrs_enabled, full.fsrs_enabled)
        self.assertEqual(new_card_timeline(focused), new_card_timeline(full))
        return new_card_timeline(focused)

    def test_timeline_ignores_missing_preset_overrides_and_resets_at_rollover(self):
        missing = add_deck(self.col, "Orphan", 9_999_999, newLimit=0)
        self._card(missing)
        self._card(self.first, queue=QUEUE_TYPE_MANUALLY_BURIED, due=0)
        self._card(self.first, queue=QUEUE_TYPE_MANUALLY_BURIED, due=0, kind=CARD_TYPE_REV)
        deck = self.col._backend.get_deck(self.first)
        deck.normal.new_limit = 0
        deck.normal.new_limit_today.limit = 2
        deck.normal.new_limit_today.today = self.today
        deck.common.new_studied = 1
        deck.common.last_day_studied = self.today
        self.col._backend.update_deck(deck)
        french, orphan = self._check_timeline()
        self.assertEqual((french.remaining, french.remaining_today, french.days), (1, 1, 1))
        self.assertEqual((orphan.per_day, orphan.remaining_today), (9999, 9999))
        self.assertIsNone(self._check_timeline(self.rollover)[0].days)
        self.col.set_config("fsrs", False)
        self.assertEqual(self._check_timeline(), ())

    def test_new_card_timeline_lists_eligible_owning_decks_in_collection_order(self):

        close_name = add_deck(self.col, "French Club", self.shared)
        self._card(close_name)
        self._card(self.first)
        self._card(self.first, queue=QUEUE_TYPE_SIBLING_BURIED, due=0)
        self._log(self._card(self.first, queue=QUEUE_TYPE_SUSPENDED, due=0), 1)
        self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today)
        reset = self._card(self.first)
        self._log(reset, 1, 2)
        self._card(self.child)
        borrowed = self._card(self.second)
        self._log(borrowed, 1)
        filtered = self.col.decks.new_deck_legacy(filtered=True)
        filtered["name"] = "Timeline temporary study"
        filtered["terms"][0][0] = "deck:Spanish"
        filtered_id = self.col.decks.add_deck_legacy(filtered).id
        self.col.sched.rebuild_filtered_deck(filtered_id)
        self.assertEqual(self.col.get_card(borrowed).odid, self.second)
        before = self._collection_state()

        rows = self._check_timeline()

        expected = {self.first: 3, self.child: 1, close_name: 1}
        self.assertEqual(
            [(row.deck, row.remaining) for row in rows],
            [(deck.name, expected[deck.id]) for deck in self.col.decks.all_names_and_ids()
             if deck.id in expected],
        )
        self.assertEqual(self._collection_state(), before)

    def test_new_card_timeline_estimates_introduction_days_at_saved_rates(self):

        preset = self.col.decks.get_config(self.shared)
        preset["new"]["perDay"] = 20
        self.col.decks.update_config(preset)
        for _ in range(53):
            self._card(self.first)

        cases = (
            # Deck limit, Today only, override active, studied, studied today, expected row.
            (None, None, False, 0, True, (20, 20, 3)),
            (20, None, False, 15, True, (20, 5, 4)),
            (10, 8, True, 3, True, (10, 5, 6)),
            (10, 8, True, 12, True, (10, 0, 7)),
            (None, 1, False, 19, False, (20, 20, 3)),
            (None, None, False, -5, True, (20, 25, 3)),
            (None, 60, True, 7, True, (20, 53, 1)),
            (0, None, False, 0, True, (0, 0, None)),
            (0, 53, True, 0, True, (0, 53, 1)),
            (0, 53, True, 1, True, (0, 52, None)),
        )
        for deck_limit, temporary, active, studied, today, expected in cases:
            with self.subTest(deck_limit=deck_limit, temporary=temporary, studied=studied):
                deck = self.col._backend.get_deck(self.first)
                deck.normal.ClearField("new_limit")
                deck.normal.ClearField("new_limit_today")
                if deck_limit is not None:
                    deck.normal.new_limit = deck_limit
                if temporary is not None:
                    deck.normal.new_limit_today.limit = temporary
                    deck.normal.new_limit_today.today = self.today if active else self.today - 1
                deck.common.new_studied = studied
                deck.common.last_day_studied = self.today if today else self.today - 1
                self.col._backend.update_deck(deck)

                row, = self._check_timeline()

                self.assertEqual(row.remaining, 53)
                self.assertEqual((row.per_day, row.remaining_today, row.days), expected)

    def test_older_saved_weights_are_converted_and_latest_preset_model_takes_precedence(self):
        config = self.col.decks.get_config(self.shared)
        parts = Scheduler().parameters
        config["fsrsWeights"] = list(parts[:17])
        self.col.decks.update_config(config)
        converted = self._capture().decks[self.first].settings.parameters
        self.assertAlmostEqual(converted[4], parts[4] + 2 * parts[5], places=5)
        self.assertEqual(converted[17:], (0, 0, 0, .5))
        config["fsrsParams5"] = list(parts[:19])
        self.col.decks.update_config(config)
        converted = self._capture().decks[self.first].settings.parameters
        self.assertAlmostEqual(converted[4], parts[4], places=5)
        self.assertEqual(converted[19:], (0, .5))
        config["fsrsParams6"] = list(parts)
        self.col.decks.update_config(config)
        converted = self._capture().decks[self.first].settings.parameters
        self.assertAlmostEqual(converted[20], parts[20], places=5)

    @unittest.skipUnless(hasattr(time, "tzset"), "requires a controllable local time zone")
    def test_dst_by_civil_study_day_and_native_answer_cutoff(self):
        self.addCleanup(time.tzset)
        with patch.dict(os.environ, {"TZ": "America/Los_Angeles"}):
            time.tzset()

            def stamp(month, day, hour, minute=0):
                return int(datetime(2026, month, day, hour, minute).timestamp())

            capture = stamp(10, 30, 10)
            timed = self._card(
                self.first, queue=QUEUE_TYPE_LRN, due=stamp(11, 1, 3, 30),
                remaining=1, memory=(2, 3), last=stamp(10, 31, 4),
            )
            fall = capture_forecast_snapshot(self.col, now=capture)
            self.assertEqual(fall.clock.start_at(1), stamp(10, 31, 4))
            self.assertEqual(fall.clock.start_at(2), stamp(11, 1, 4))
            self.assertEqual(fall.clock.day_index(stamp(11, 1, 3, 30)), 1)
            self.assertEqual(fall.clock.day_index(stamp(11, 1, 4)), 2)
            self.assertEqual(fall.clock.answer_cutoff(stamp(10, 31, 4)), stamp(11, 1, 3))
            self.assertEqual(fall.clock.answer_cutoff(stamp(11, 1, 3, 30)), stamp(11, 1, 4))
            result = simulate_forecast(fall, 2, {}, seed=1)
            self.assertGreater(result.by_deck[self.first][1].existing.cards, 0)
            self.assertEqual(fall.decks[self.first].scheduled_cards[0].card_id, timed)

            # Native promotes a learning step reaching its fixed-offset cutoff;
            # its new day-number due becomes available at the civil rollover.
            at = stamp(10, 31, 10)
            engine = Scheduler(learning_steps=(timedelta(hours=18),), enable_fuzzing=False)
            _, due, _ = next_review(engine, Card(card_id=1, due=utc(at)), fall.clock, at, Rating.Again)
            self.assertEqual(due, stamp(11, 1, 4))

            at = stamp(3, 7, 10)
            spring = capture_forecast_snapshot(self.col, now=at)
            self.assertEqual(spring.clock.next_rollover, stamp(3, 8, 5))
            self.assertEqual(spring.clock.start_at(1), stamp(3, 8, 4))
            self.assertEqual(spring.clock.day_index(stamp(3, 8, 3, 59)), 0)
            self.assertEqual(spring.clock.day_index(stamp(3, 8, 4)), 1)
            self.assertEqual(spring.clock.answer_cutoff(at), stamp(3, 8, 5))
            engine = Scheduler(learning_steps=(timedelta(hours=17, minutes=30),), enable_fuzzing=False)
            _, due, _ = next_review(engine, Card(card_id=1, due=utc(at)), spring.clock, at, Rating.Again)
            self.assertEqual(due, stamp(3, 8, 4, 30))

            self.col.set_config("newCardsIgnoreReviewLimit", True)
            deck = self.col._backend.get_deck(self.first)
            deck.normal.review_limit = 0
            self.col._backend.update_deck(deck)
            config = self.col.decks.get_config(self.shared)
            config["new"]["delays"] = [17 * 60 + 30]
            self.col.decks.update_config(config)
            self._card(self.first)
            spring = capture_forecast_snapshot(self.col, now=at)
            with patch("anki_deck_preset_manager.forecast.Random") as rng:
                rng.return_value.random.side_effect = (1.0, 0.0)
                # Again crosses the civil rollover while remaining intraday;
                # the zero review capacity must let the repeat through.
                result = simulate_forecast(spring, 2, {self.first: 1})
            self.assertEqual([day.follow_ups.cards for day in result.by_deck[self.first]], [0, 1])

            self.col.server = True
            self.col.set_config("localOffset", 480)
            server = capture_forecast_snapshot(self.col, now=at)
            self.assertEqual(server.clock.start_at(1), stamp(3, 8, 5))
            self.assertEqual(server.clock.answer_cutoff(at), stamp(3, 8, 5))

    def test_history_cutoff_cannot_turn_late_learning_steps_into_initial_history(self):
        config = self.col.decks.get_config(self.shared)
        config["ignoreRevlogsBeforeDate"] = "2026-08-10"
        self.col.decks.update_config(config)
        cutoff = int(datetime(2026, 8, 10, tzinfo=timezone.utc).timestamp())
        partial = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today)
        complete = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today)
        self._log(partial, -60, at=cutoff - 60, ease=1, kind=0)
        self._log(partial, -600, at=cutoff + 1, kind=0)
        self._log(partial, 2, at=cutoff + 601, kind=0)
        self._log(complete, -600, at=cutoff, kind=0)
        self._log(complete, 2, at=cutoff + 602, kind=0)

        snapshot = self._capture()
        cards = {card.card_id: card for card in snapshot.decks[self.first].scheduled_cards}
        self.assertIsNone(cards[partial].memory)
        self.assertAlmostEqual(cards[complete].memory.stability, 2.3065, delta=.002)
        result = simulate_forecast(snapshot, 12, {}, seed=1)
        self.assertEqual([gap.card_id for gap in result.gaps], [partial])

    def test_learning_with_no_remaining_steps_graduates_on_good_and_restarts_on_again(self):
        zero = self._card(self.first, queue=QUEUE_TYPE_LRN, due=NOW, remaining=0, memory=(2, 3), last=NOW)
        legacy_zero = self._card(
            self.first, queue=QUEUE_TYPE_LRN, due=NOW, remaining=1000, memory=(2, 3), last=NOW,
        )
        snapshot = self._capture()
        engine = snapshot.decks[self.first].settings.scheduler()
        for scheduled in snapshot.decks[self.first].scheduled_cards:
            with self.subTest(card=scheduled.card_id):
                self.assertIn(scheduled.card_id, (zero, legacy_zero))
                model = scheduled.model_card(NOW)
                good, _, _ = next_review(engine, model, snapshot.clock, NOW, Rating.Good)
                again, due, _ = next_review(engine, model, snapshot.clock, NOW, Rating.Again)
                self.assertEqual(good.state, State.Review)
                self.assertEqual((again.state, again.step, due), (State.Learning, 0, NOW + 60))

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
        existing = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today)
        unseen = self._card(self.first)
        preview = self._card(self.first, queue=QUEUE_TYPE_SUSPENDED, due=0)
        self._log(existing, 1, kind=0)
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
        self.assertEqual(first_projected, [2, 0, 1, 0])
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

    def test_unseen_cohort_uses_fsrs_without_prior_preset_history(self):
        self._card(self.first)
        snapshot = self._capture()
        forecast = simulate_forecast(snapshot, 3, {self.first: 1}, seed=1)
        self.assertEqual(self._counts(forecast, self.first), [
            (0, 1, 0, 2), (0, 0, 0, 0), (0, 0, 1, 1),
        ])
        self.assertFalse(forecast.gaps)

    def test_snapshot_recovers_complete_history_but_omits_unrecoverable_returns(self):
        recoverable = self._card(self.first, queue=QUEUE_TYPE_REV, due=self.today)
        self._log(recoverable, -600, at=NOW - DAY - 600, kind=0)
        self._log(recoverable, 2, at=NOW - DAY, kind=0)
        unrecoverable = self._card(self.second, queue=QUEUE_TYPE_REV, due=self.today)
        self._log(unrecoverable, 2, kind=1)
        snapshot = self._capture()
        forecast = simulate_forecast(snapshot, 12, {}, seed=1)
        self.assertGreater(sum(day.existing.cards for day in forecast.by_deck[self.first]), 1)
        self.assertEqual(sum(day.existing.answers for day in forecast.by_deck[self.second]), 1)
        self.assertEqual([(gap.card_id, gap.deck_id) for gap in forecast.gaps], [(unrecoverable, self.second)])

    def test_fsrs_disabled_is_unavailable(self):
        self.col.set_config("fsrs", False)
        with self.assertRaisesRegex(ValueError, "Enable FSRS"):
            simulate_forecast(self._capture(), 3, {})

    def _collection_state(self):
        return (
            self.col.db.all("SELECT * FROM col"),
            self.col.db.all("SELECT * FROM config ORDER BY key"),
            self.col.db.all("SELECT * FROM cards ORDER BY id"),
            self.col.db.all("SELECT * FROM revlog ORDER BY id"),
            self.col.undo_status(),
        )
