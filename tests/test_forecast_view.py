from pathlib import Path
from time import time
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from anki.collection import Collection
from anki.consts import CARD_TYPE_REV, QUEUE_TYPE_REV, QUEUE_TYPE_SUSPENDED
from anki.decks import DEFAULT_DECK_CONF_ID, DEFAULT_DECK_ID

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
        self.assertEqual(project_view(inputs, 3, None, 2).days, baseline)
        self.assertEqual(project_view(inputs, 3, self.parent, 0).days, baseline)
        # The French Club deck's saved Today only limit is 1 and ongoing override is 0.
        expected = ((3, 2, 0), (0, 1, 0), (0, 0, 0))
        self.assertEqual(project_view(inputs, 3, self.sibling, 2).days, ((3, 1, 0), (0, 2, 0), (0, 0, 0)))
        self.assertEqual(project_view(inputs, 3, self.parent, 2).days, expected)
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

        # A filtered card and a reviewed card in the new queue are ineligible.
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

        bars = project_view(inputs, 8, self.parent, 1).days
        self.assertEqual([introduced for _, introduced, _ in bars], [1, 1, 1, 1, 0, 0, 0, 0])
        self.assertEqual(bars[:3], ((0, 1, 0), (0, 1, 1), (0, 1, 0)))
        self.assertEqual(bars[5][2], 1)
        self.assertGreaterEqual(bars[7][2], 1)
        self.assertEqual(project_view(inputs, 1, empty, 3).days, ((0, 1, 0),))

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
            ).days]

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
        days = project_view(inputs, 3, root, 20).days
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
        days = project_view(inputs, 2, root, 20).days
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
            return project_view(inputs, 1, source, rate, all_top_level=saved).days[0][1]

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
        self.assertEqual(project_view(inputs, 1, None, 20, all_top_level=True).days, ((0, 10, 0),))
        for index, root in enumerate(roots):
            bars = project_view(inputs, 1, self.col.decks.id(root), 20).days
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
        self.assertEqual(project_view(inputs, 1, None, 20, all_top_level=True).days, ((0, 6, 0),))
