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
        self.assertEqual(project_view(inputs, 3, None, 2), baseline)
        self.assertEqual(project_view(inputs, 3, self.parent, 0), baseline)
        # The French Club deck's saved Today only limit is 1 and ongoing override is 0.
        expected = ((3, 2, 0), (0, 1, 0), (0, 0, 0))
        self.assertEqual(project_view(inputs, 3, self.sibling, 2), expected)
        self.assertEqual(project_view(inputs, 3, self.parent, 2), expected)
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

        bars = project_view(inputs, 8, self.parent, 1)
        self.assertEqual([introduced for _, introduced, _ in bars], [1, 1, 1, 1, 0, 0, 0, 0])
        self.assertEqual(bars[:3], ((0, 1, 0), (0, 1, 1), (0, 1, 0)))
        self.assertEqual(bars[5][2], 1)
        self.assertGreaterEqual(bars[7][2], 1)
        self.assertEqual(project_view(inputs, 1, empty, 3), ((0, 1, 0),))

    def test_all_roots_share_one_rate_and_take_turns_across_study_days(self):
        from anki_deck_preset_manager.forecast_fsrs import next_review
        from anki_deck_preset_manager.forecast_view import project_view, read_forecast_inputs

        def add_card(deck):
            note = self.col.new_note(self.col.models.by_name("Basic"))
            note["Front"] = str(self.col.note_count())
            self.col.add_note(note, deck)
            return note.cards()[0]

        add_card(DEFAULT_DECK_ID)
        add_deck(self.col, "A Empty", DEFAULT_DECK_CONF_ID)
        filtered = self.col.decks.new_filtered("A Filtered")
        filtered_card = add_card(self.child)
        filtered_card.did = filtered
        filtered_card.odid = self.child
        self.col.update_card(filtered_card)
        suspended = add_card(self.sibling)
        suspended.queue = QUEUE_TYPE_SUSPENDED
        self.col.update_card(suspended)
        for deck, interval in ((self.parent, 20), (self.child, 21), (self.deep, 22)):
            self._initial_interval(self.col.decks.get_legacy(deck)["conf"], interval)

        def contents():
            return (self.col.db.all("SELECT * FROM cards ORDER BY id"),
                    self.col.db.all("SELECT * FROM revlog ORDER BY id"),
                    {deck["id"]: deck for deck in self.col.decks.all()},
                    {preset["id"]: preset for preset in self.col.decks.all_config()},
                    self.col.undo_status())

        before = contents()
        inputs = read_forecast_inputs(self.col)
        baseline = project_view(inputs, 9, None, 2)
        self.assertEqual(project_view(inputs, 9, self.parent, 0, all_top_level=True), baseline)
        self.assertEqual(project_view(inputs, 9, self.parent, 1), (
            (0, 1, 0), (0, 1, 0), (0, 1, 0), *((0, 0, 0),) * 6,
        ))
        # Observe first answers while still using each card's actual Py-FSRS scheduler.
        first_answers = {}

        def record_first_answer(scheduler, card, clock, at, rating):
            if card.last_review is None:
                self.assertNotIn(card.card_id, first_answers)
                first_answers[card.card_id] = (clock.day_index(at), scheduler.parameters[0])
            return next_review(scheduler, card, clock, at, rating)

        with patch("anki_deck_preset_manager.forecast.next_review", side_effect=record_first_answer):
            bars = project_view(inputs, 9, self.parent, 1, all_top_level=True)
        decks = inputs.snapshot.decks
        ordered_decks = (DEFAULT_DECK_ID, self.parent, self.sibling, self.child,
                         self.sibling, self.deep, self.sibling)
        stocks = {deck: iter(decks[deck].unseen_card_ids) for deck in set(ordered_decks)}
        self.assertEqual(first_answers, {
            next(stocks[deck]): (day, decks[deck].settings.parameters[0])
            for day, deck in enumerate(ordered_decks)
        })
        self.assertEqual([intro for _, intro, _ in bars], [1, 1, 1, 1, 1, 1, 1, 0, 0])
        shared = project_view(inputs, 4, None, 4, all_top_level=True)
        self.assertEqual([intro for _, intro, _ in shared], [4, 3, 0, 0])
        self.assertEqual(contents(), before)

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
        self.assertEqual(project_view(inputs, 1, None, 20, all_top_level=True), ((0, 12, 0),))
        for index, root in enumerate(roots):
            bars = project_view(inputs, 1, self.col.decks.id(root), 20)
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
        self.assertEqual(project_view(inputs, 1, None, 20, all_top_level=True), ((0, 8, 0),))

    def test_rate_preview_preserves_effective_today_and_ongoing_rates(self):
        from anki_deck_preset_manager.forecast_view import RateEdit, preview_rates
        from anki_deck_preset_manager.inventory import read_inventory

        inventory = read_inventory(self.col)
        edit = RateEdit("preset", frozenset({self.shared}), 1)
        preview = preview_rates(inventory, edit)
        self.assertEqual([row.deck.id for row in preview.rows], [self.parent, self.sibling])
        self.assertEqual(
            [(row.proposed.preset, row.current.today, row.proposed.today, row.proposed.this_deck)
             for row in preview.rows],
            [(1, None, None, None), (1, 1, 1, 0)],
        )
        clear = preview_rates(inventory, RateEdit("clear", frozenset({self.sibling})))
        self.assertIsNone(clear.rows[0].proposed.this_deck)
        zero = preview_rates(inventory, RateEdit("deck", frozenset({self.parent}), 0))
        self.assertEqual(zero.rows[0].proposed.this_deck, 0)
