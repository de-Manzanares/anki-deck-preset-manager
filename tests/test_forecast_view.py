from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from anki.collection import Collection
from anki.consts import QUEUE_TYPE_REV
from anki.decks import DEFAULT_DECK_CONF_ID

from tests.fixtures import add_deck


class ForecastViewTest(TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.col = Collection(str(directory / "collection.anki2"))
        self.addCleanup(self.col.close)
        self.shared = self.col.decks.add_config_returning_id("Shared")
        self.parent = add_deck(self.col, "French", self.shared)
        self.child = add_deck(self.col, "French::Travel", DEFAULT_DECK_CONF_ID)
        self.sibling = add_deck(
            self.col, "Spanish", self.shared, newLimit=0,
            newLimitToday={"limit": 1, "today": self.col.sched.today},
        )
        for deck in (self.parent, self.child, self.sibling):
            for _ in range(3):
                note = self.col.new_note(self.col.models.by_name("Basic"))
                note["Front"] = str(self.col.note_count())
                note["Back"] = "Answer"
                self.col.add_note(note, deck)

    def test_collection_projection_uses_only_the_direct_scenario_source(self):
        from anki_deck_preset_manager.forecast_view import project_view, read_forecast_inputs

        for deck in (self.parent, self.child, self.sibling):
            note = self.col.new_note(self.col.models.by_name("Basic"))
            note["Front"] = f"Review in {deck}"
            self.col.add_note(note, deck)
            card = note.cards()[0]
            card.queue = QUEUE_TYPE_REV
            card.due = self.col.sched.today
            self.col.update_card(card)

        inputs = read_forecast_inputs(self.col)
        before_decks = {deck["id"]: deck for deck in self.col.decks.all()}
        before_configs = {config["id"]: config for config in self.col.decks.all_config()}
        before_undo = self.col.undo_status()
        baseline = ((3, 0, 0), (0, 0, 0), (0, 0, 0))
        self.assertEqual(project_view(inputs, 3, None, 2), baseline)
        self.assertEqual(project_view(inputs, 3, self.parent, 0), baseline)
        # The Spanish deck's saved Today only limit is 1 and ongoing override is 0.
        expected = ((3, 2, 0), (0, 1, 0), (0, 0, 0))
        self.assertEqual(project_view(inputs, 3, self.sibling, 2), expected)
        self.assertEqual(project_view(inputs, 3, self.parent, 2), expected)
        self.assertEqual({deck["id"]: deck for deck in self.col.decks.all()}, before_decks)
        self.assertEqual({config["id"]: config for config in self.col.decks.all_config()}, before_configs)
        self.assertEqual(self.col.undo_status(), before_undo)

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
