from dataclasses import replace
from pathlib import Path
from time import time
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from anki.collection import Collection
from anki.consts import CARD_TYPE_REV, QUEUE_TYPE_REV
from anki.decks import DEFAULT_DECK_CONF_ID

from anki_deck_preset_manager._fsrs import Scheduler
from tests.fixtures import add_deck


class ForecastViewTest(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.col = Collection(str(directory / "collection.anki2"))
        self.addCleanup(self.col.close)
        self.col.set_config("fsrs", True)
        self.shared = self.col.decks.add_config_returning_id("Shared")
        self.parent = add_deck(self.col, "French", self.shared)
        self.later = add_deck(self.col, "French::Z", self.col.decks.add_config_returning_id("Later"))
        self.child = add_deck(self.col, "French::Travel", DEFAULT_DECK_CONF_ID)
        self.deep = add_deck(
            self.col, "French::Travel::Rome", self.col.decks.add_config_returning_id("Deep"),
        )
        self.sibling = add_deck(
            self.col, "French Club", self.shared, newLimit=0,
            newLimitToday={"limit": 1, "today": self.col.sched.today},
        )
        for deck, count in ((self.parent, 1), (self.child, 1), (self.deep, 1), (self.sibling, 3)):
            for _ in range(count):
                note = self.col.new_note(self.col.models.by_name("Basic"))
                note["Front"] = str(self.col.note_count())
                note["Back"] = "Answer"
                self.col.add_note(note, deck)

    def _initial_interval(self, preset_id, days):
        config = self.col.decks.get_config(preset_id)
        parameters = list(Scheduler().parameters)
        parameters[0] = parameters[2] = days
        config["fsrsParams6"] = parameters
        config["new"]["delays"] = []
        self.col.decks.update_config(config)

    def _zero_new_preset(self):
        preset_id = self.col.decks.add_config_returning_id("Zero new cards")
        config = self.col.decks.get_config(preset_id)
        config["new"]["perDay"] = 0
        config["rev"]["perDay"] = 9999
        self.col.decks.update_config(config)
        return preset_id

    def test_collection_projection_applies_one_rate_to_root_and_descendants(self):
        from anki_deck_preset_manager.forecast_view import project_view, read_forecast_inputs

        for preset_id in (self.shared, DEFAULT_DECK_CONF_ID, self.col.decks.get_legacy(self.deep)["conf"]):
            self._initial_interval(preset_id, 20)
        for deck in (self.parent, self.child, self.sibling):
            note = self.col.new_note(self.col.models.by_name("Basic"))
            note["Front"] = f"Review in {deck}"
            self.col.add_note(note, deck)
            card = note.cards()[0]
            card.queue = QUEUE_TYPE_REV
            card.type = CARD_TYPE_REV
            card.due = self.col.sched.today
            self.col.update_card(card)

        inputs = read_forecast_inputs(self.col)
        before_decks = {deck["id"]: deck for deck in self.col.decks.all()}
        before_configs = {config["id"]: config for config in self.col.decks.all_config()}
        before_undo = self.col.undo_status()
        baseline = ((3, 0, 0), (0, 0, 0), (0, 0, 0))
        self.assertEqual(project_view(inputs, 3, None, 2).series.days, baseline)
        self.assertEqual(project_view(inputs, 3, self.parent, 0).series.days, baseline)
        # The French Club deck's saved Today only limit is 1 and ongoing override is 0.
        expected = ((3, 2, 0), (0, 1, 0), (0, 0, 0))
        self.assertEqual(project_view(inputs, 3, self.sibling, 2).series.days, ((3, 1, 0), (0, 2, 0), (0, 0, 0)))
        self.assertEqual(project_view(inputs, 3, self.parent, 2).series.days, expected)
        self.assertEqual({deck["id"]: deck for deck in self.col.decks.all()}, before_decks)
        self.assertEqual({config["id"]: config for config in self.col.decks.all_config()}, before_configs)
        self.assertEqual(self.col.undo_status(), before_undo)

    def test_pooled_cards_keep_their_owning_preset_and_empty_roots_use_descendants(self):
        from anki_deck_preset_manager.forecast_view import project_view, read_forecast_inputs

        def add_card(deck):
            note = self.col.new_note(self.col.models.by_name("Basic"))
            note["Front"] = str(self.col.note_count())
            self.col.add_note(note, deck)
            return note.cards()[0]

        # Empty learning steps and distinct initial stability per owning preset.
        for deck, interval in ((self.parent, 1), (self.child, 2), (self.deep, 3), (self.later, 4)):
            self._initial_interval(self.col.decks.get_legacy(deck)["conf"], interval)

        # The filtered card stays out. A reset card adds a fifth introduction.
        filtered = self.col.decks.new_filtered("Filtered forecast")
        add_card(filtered)
        reviewed = add_card(self.deep)
        self.col.db.execute(
            "INSERT INTO revlog VALUES (?, ?, -1, 3, 3, 0, 2500, 500, 1)",
            int(time() * 1000) - 86_400_000, reviewed.id,
        )

        add_card(self.later)
        empty = add_deck(self.col, "Empty Root", DEFAULT_DECK_CONF_ID)
        leaf = add_deck(self.col, "Empty Root::Middle::Leaf", DEFAULT_DECK_CONF_ID)
        add_card(leaf)
        inputs = read_forecast_inputs(self.col)

        bars = project_view(inputs, 8, self.parent, 1).series.days
        self.assertEqual([introduced for _, introduced, _ in bars], [1, 1, 1, 1, 1, 0, 0, 0])
        self.assertEqual(bars[:3], ((0, 1, 0), (0, 1, 1), (0, 1, 0)))
        self.assertEqual(bars[5][2], 1)
        self.assertGreaterEqual(bars[7][2], 1)
        self.assertEqual(project_view(inputs, 1, empty, 3).series.days, ((0, 1, 0),))

    def test_saved_rates_add_other_roots_without_overriding_selected_root(self):
        from anki_deck_preset_manager.forecast_view import project_view, read_forecast_inputs

        today = self.col.sched.today
        root = self.col._backend.get_deck(self.parent)
        root.normal.new_limit = 1
        root.common.last_day_studied = today
        root.common.new_studied = 1
        self.col._backend.update_deck(root)
        child = self.col._backend.get_deck(self.child)
        child.normal.new_limit = 1
        self.col._backend.update_deck(child)
        other = self.col._backend.get_deck(self.sibling)
        other.normal.new_limit = 2
        other.common.last_day_studied = today
        other.common.new_studied = 1
        self.col._backend.update_deck(other)

        for deck in (self.parent, self.child, self.sibling):
            for _ in range(5):
                note = self.col.new_note(self.col.models.by_name("Basic"))
                note["Front"] = str(self.col.note_count())
                self.col.add_note(note, deck)

        def contents():
            return (self.col.db.all("SELECT * FROM cards ORDER BY id"),
                    self.col.db.all("SELECT * FROM revlog ORDER BY id"),
                    {deck["id"]: deck for deck in self.col.decks.all()},
                    {config["id"]: config for config in self.col.decks.all_config()}, self.col.undo_status())

        def introductions(source, rate, saved=False):
            return [new for _, new, _ in project_view(
                inputs, 2, source, rate, all_top_level=saved,
            ).series.days]

        before = contents()
        inputs = read_forecast_inputs(self.col)
        self.assertEqual(introductions(self.parent, 3), [2, 3])
        self.assertEqual(introductions(self.parent, 3, True), [2, 5])
        self.assertEqual(introductions(self.parent, 0, True), [0, 2])
        self.assertEqual(introductions(None, 20, True), [0, 3])
        self.assertEqual(introductions(None, 20), [0, 0])
        self.assertEqual(contents(), before)

    def test_empty_root_shares_rate_across_subdecks_with_zero_saved_limits(self):
        from anki_deck_preset_manager.forecast_view import project_view, read_forecast_inputs

        zero = self._zero_new_preset()
        root = add_deck(self.col, "Zero Root", zero)
        first = add_deck(self.col, "Zero Root::First", zero)
        second = add_deck(self.col, "Zero Root::Second", zero, newLimit=0)
        for deck in (first, second):
            for _ in range(32):
                note = self.col.new_note(self.col.models.by_name("Basic"))
                note["Front"] = str(self.col.note_count())
                self.col.add_note(note, deck)

        inputs = read_forecast_inputs(self.col)
        days = project_view(inputs, 3, root, 20).series.days
        self.assertEqual([introduced for _, introduced, _ in days], [20, 20, 20])

    def test_subdeck_today_only_limit_caps_its_descendants_until_rollover(self):
        from anki_deck_preset_manager.forecast_view import project_view, read_forecast_inputs

        zero = self._zero_new_preset()
        today = self.col.sched.today
        root = add_deck(self.col, "Limited Root", zero)
        parent = add_deck(self.col, "Limited Root::Parent", zero, newLimitToday={"limit": 3, "today": today})
        leaf = add_deck(self.col, "Limited Root::Parent::Leaf", zero)
        for deck_id in (root, parent, leaf):
            deck = self.col._backend.get_deck(deck_id)
            deck.common.last_day_studied = today
            deck.common.new_studied = 1
            self.col._backend.update_deck(deck)
        for _ in range(24):
            note = self.col.new_note(self.col.models.by_name("Basic"))
            note["Front"] = str(self.col.note_count())
            self.col.add_note(note, leaf)

        inputs = read_forecast_inputs(self.col)
        days = project_view(inputs, 2, root, 20).series.days
        self.assertEqual([introduced for _, introduced, _ in days], [2, 20])

    def test_today_custom_study_extends_saved_rates_and_selected_rate_stays_a_maximum(self):
        from anki_deck_preset_manager.forecast_view import project_view, read_forecast_inputs

        today = self.col.sched.today
        for deck_id in (self.parent, self.sibling):
            deck = self.col._backend.get_deck(deck_id)
            deck.normal.new_limit = 1
            deck.normal.new_limit_today.today = today + 1
            deck.normal.new_limit_today.limit = 0
            deck.common.last_day_studied = today
            deck.common.new_studied = -1
            self.col._backend.update_deck(deck)
        inputs = read_forecast_inputs(self.col)

        def count(source, rate, saved):
            return project_view(inputs, 1, source, rate, all_top_level=saved).series.days[0][1]

        self.assertEqual(count(None, 0, True), 4)
        self.assertEqual(count(self.parent, 1, True), 3)
        self.assertEqual(count(self.parent, 0, True), 2)

    def test_an_anki_hierarchy_can_distinguish_root_names_with_the_same_casefold(self):
        from anki_deck_preset_manager.forecast_view import project_view, read_forecast_inputs

        roots = ("ffi", "ﬃ")
        for index, root in enumerate(roots):
            for path in (root, f"{root}::Child"):
                deck = add_deck(self.col, path, DEFAULT_DECK_CONF_ID)
                for _ in range(index + 1):
                    note = self.col.new_note(self.col.models.by_name("Basic"))
                    note["Front"] = str(self.col.note_count())
                    self.col.add_note(note, deck)

        inputs = read_forecast_inputs(self.col)
        self.assertEqual(project_view(inputs, 1, None, 20, all_top_level=True).series.days, ((0, 10, 0),))
        for index, root in enumerate(roots):
            bars = project_view(inputs, 1, self.col.decks.id(root), 20).series.days
            self.assertEqual(bars, ((0, 2 * (index + 1), 0),))

    def test_all_roots_include_ordinary_stock_when_a_root_preset_is_missing(self):
        from anki_deck_preset_manager.forecast_view import project_view, read_forecast_inputs

        root = add_deck(self.col, "Unassigned", 9_999_999)
        child = add_deck(self.col, "Unassigned::Child", DEFAULT_DECK_CONF_ID)
        for deck in (root, child):
            note = self.col.new_note(self.col.models.by_name("Basic"))
            note["Front"] = str(deck)
            self.col.add_note(note, deck)
        inputs = read_forecast_inputs(self.col)
        self.assertEqual(project_view(inputs, 1, None, 20, all_top_level=True).series.days, ((0, 6, 0),))

    def test_preset_selection_shades_owning_deck_workload_after_full_simulations(self):
        from anki_deck_preset_manager.forecast import simulate_forecast
        from anki_deck_preset_manager.forecast_view import project_view, read_forecast_inputs

        unused = self.col.decks.add_config_returning_id("Unused")
        orphan = add_deck(self.col, "Missing preset", 9_999_999)
        selected_decks = (self.parent, self.sibling, self.child)
        self._initial_interval(self.shared, 1)
        self._initial_interval(DEFAULT_DECK_CONF_ID, 1)
        for deck in (*selected_decks, self.deep, orphan):
            note = self.col.new_note(self.col.models.by_name("Basic"))
            note["Front"] = f"Review in {deck}"
            self.col.add_note(note, deck)
            card = note.cards()[0]
            card.queue = QUEUE_TYPE_REV
            card.type = CARD_TYPE_REV
            card.due = self.col.sched.today
            self.col.update_card(card)

        horizon = 5
        inputs = read_forecast_inputs(self.col)
        selected = frozenset((self.shared, DEFAULT_DECK_CONF_ID))
        baseline = simulate_forecast(inputs.snapshot, horizon, {})

        def totals(result, deck_ids, day):
            workloads = [result.by_deck[deck_id][day] for deck_id in deck_ids]
            return tuple(sum(getattr(workload, kind).cards for workload in workloads)
                         for kind in ("existing", "introductions", "follow_ups"))

        for source, rate, saved in ((None, 0, True), (self.parent, 2, True),
                                    (self.parent, 2, False), (self.parent, 0, True), (None, 0, False)):
            with self.subTest(source=source, rate=rate, saved=saved):
                rates = {} if source is None else {source: rate}
                scenario = simulate_forecast(inputs.snapshot, horizon, rates, saved_rates=saved)
                full = project_view(inputs, horizon, source, rate, all_top_level=saved).series
                self.assertEqual(full.days, tuple(totals(scenario, scenario.by_deck, day)
                                                  for day in range(horizon)))
                self.assertEqual(full.zero_new, tuple(totals(baseline, baseline.by_deck, day)[0]
                                                      for day in range(horizon)))
                self.assertEqual(full.zero_new[0] - sum(
                    baseline.by_deck[did][0].existing.cards
                    for did in baseline.by_deck if did != orphan
                ), 1)
                subset = project_view(inputs, horizon, source, rate, all_top_level=saved,
                                      preset_ids=selected).series
                self.assertEqual(subset.days, full.days)
                self.assertEqual(subset.zero_new, full.zero_new)
                self.assertEqual(subset.highlighted, tuple(totals(scenario, selected_decks, day)
                                                           for day in range(horizon)))
                self.assertIsNone(full.highlighted)
                self.assertGreater(sum(day[0] for day in subset.highlighted), 0)
                if saved or rate:
                    self.assertGreater(sum(day[1] for day in subset.highlighted), 0)
                    self.assertGreater(sum(day[2] for day in subset.highlighted), 0)

        saved_projection = project_view(inputs, horizon, None, 0, all_top_level=True).series
        for selected in (frozenset(), frozenset((unused,)), frozenset((9_999_999,))):
            with self.subTest(selected=selected):
                subset = project_view(inputs, horizon, None, 0, all_top_level=True, preset_ids=selected).series
                self.assertEqual(subset.days, saved_projection.days)
                self.assertEqual(subset.zero_new, saved_projection.zero_new)
                self.assertEqual(subset.highlighted, ((0, 0, 0),) * horizon)

    def test_highlight_reuses_only_the_completed_scenario_for_this_capture(self):
        from concurrent.futures import CancelledError
        from anki_deck_preset_manager import forecast_view as view

        # A sibling in an unselected deck can bury a selected card.
        preset = self.col.decks.get_config(self.shared)
        preset["new"]["bury"] = True
        self.col.decks.update_config(preset)
        note = self.col.new_note(self.col.models.by_name("Basic (and reversed card)"))
        note["Front"], note["Back"] = "one", "two"
        self.col.add_note(note, self.parent)
        self.col.set_deck([note.cards()[1].id], self.child)
        inputs = view.read_forecast_inputs(self.col)
        for horizon in (31, 365):
            started = view.project_view(inputs, horizon, self.parent, 3, all_top_level=True)
            for ids in (None, frozenset(), frozenset({self.shared}), frozenset({DEFAULT_DECK_CONF_ID})):
                with self.subTest(horizon=horizon, ids=ids):
                    fresh = view.project_view(inputs, horizon, self.parent, 3, all_top_level=True,
                                              preset_ids=ids)
                    with patch.object(view, "simulate_forecast", side_effect=AssertionError("resimulated")):
                        reused = view.project_view(inputs, horizon, self.parent, 3, all_top_level=True,
                                                   preset_ids=ids, previous=started.scenario)
                        self.assertEqual(reused.series, fresh.series)
                        self.assertIs(reused.scenario, started.scenario)
                        with self.assertRaises(CancelledError):
                            view.project_view(inputs, horizon, self.parent, 3, all_top_level=True,
                                              previous=started.scenario, cancelled=lambda: True)

    def test_rate_reuses_only_compatible_no_new_totals(self):
        from anki_deck_preset_manager import forecast_view as view

        inputs = view.read_forecast_inputs(self.col)
        recaptured = view.read_forecast_inputs(self.col)
        for horizon in (31, 365):
            other_horizon = 365 if horizon == 31 else 31
            previous = view.project_view(inputs, horizon, self.parent, 1).scenario
            for capture, days, source, rate, saved, seed, expected_calls in (
                (inputs, horizon, self.parent, 3, False, 0, [(False, {self.parent: 3})]),
                (inputs, horizon, self.sibling, 1, True, 0, [(True, {self.sibling: 1})]),
                # Totals alone cannot shade a newly selected no-introductions scenario.
                (inputs, horizon, None, 0, False, 0, [(False, {})]),
                (inputs, horizon, None, 0, True, 0, [(True, {})]),
                (recaptured, horizon, self.parent, 1, False, 0, [(False, {}), (False, {self.parent: 1})]),
                (inputs, other_horizon, self.parent, 1, False, 0, [(False, {}), (False, {self.parent: 1})]),
                (inputs, horizon, self.parent, 1, False, 1, [(False, {}), (False, {self.parent: 1})]),
            ):
                with self.subTest(horizon=horizon, days=days, source=source, rate=rate, seed=seed, saved=saved):
                    settings = dict(all_top_level=saved, seed=seed, preset_ids=frozenset({self.shared}))
                    expected = view.project_view(capture, days, source, rate, **settings).series
                    with patch.object(view, "simulate_forecast", wraps=view.simulate_forecast) as simulate:
                        result = view.project_view(capture, days, source, rate, previous=previous, **settings)
                    self.assertEqual(result.series, expected)
                    self.assertEqual(
                        [(call.kwargs.get("saved_rates", False), call.args[2]) for call in simulate.call_args_list],
                        expected_calls,
                    )

    def test_unselected_parent_review_still_uses_shared_review_capacity(self):
        from anki_deck_preset_manager.forecast import simulate_forecast
        from anki_deck_preset_manager.forecast_view import project_view, read_forecast_inputs

        root = self.col.decks.get_legacy(self.parent)
        root["reviewLimit"] = 1
        self.col.decks.update(root)
        for deck in (self.parent, self.child):
            note = self.col.new_note(self.col.models.by_name("Basic"))
            note["Front"] = f"Competing review in {deck}"
            self.col.add_note(note, deck)
            card = note.cards()[0]
            card.queue = QUEUE_TYPE_REV
            card.type = CARD_TYPE_REV
            card.due = self.col.sched.today - int(deck == self.parent)
            self.col.update_card(card)

        inputs = read_forecast_inputs(self.col)
        decks = inputs.snapshot.decks
        without_competitor = replace(inputs.snapshot, decks={
            **decks, self.parent: replace(decks[self.parent], scheduled_cards=()),
        })
        full = simulate_forecast(inputs.snapshot, 1, {}).by_deck[self.child][0]
        changed = simulate_forecast(without_competitor, 1, {}).by_deck[self.child][0]
        self.assertEqual((full.existing.cards, changed.existing.cards), (0, 1))
        subset = project_view(inputs, 1, None, 0, preset_ids=frozenset((DEFAULT_DECK_CONF_ID,))).series
        self.assertEqual(subset.days, ((1, 0, 0),))
        self.assertEqual(subset.zero_new, (1,))
        self.assertEqual(subset.highlighted, ((0, 0, 0),))
