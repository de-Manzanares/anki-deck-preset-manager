from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from anki.collection import Collection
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

    def test_direct_view_and_independent_source_with_today_rate_and_no_new(self):
        from anki_deck_preset_manager.forecast_view import Scope, project_view, read_forecast_inputs

        source = Scope("decks", frozenset({self.parent, self.child, self.sibling}))
        parent = Scope("decks", frozenset({self.parent}))
        shared = Scope("presets", frozenset({self.shared}))
        collection = Scope("collection")
        inputs = read_forecast_inputs(self.col)
        self.assertEqual(project_view(inputs, 2, parent, source), ((0, 3, 0), (0, 0, 0)))
        self.assertEqual(project_view(inputs, 2, shared, source), ((0, 4, 0), (0, 0, 0)))
        self.assertEqual(project_view(inputs, 2, collection, shared), ((0, 4, 0), (0, 0, 0)))
        self.assertEqual(project_view(inputs, 2, collection, source), ((0, 7, 0), (0, 0, 0)))
        self.assertEqual(project_view(inputs, 2, collection, Scope("none")), ((0, 0, 0),) * 2)
        self.assertEqual(project_view(inputs, 2, Scope("decks"), source), ((0, 0, 0),) * 2)

    def test_draft_rates_preview_effective_today_and_ongoing_rates(self):
        from anki_deck_preset_manager.forecast_view import (
            RateEdit, Scope, preview_rates, project_view, read_forecast_inputs,
        )

        inputs = read_forecast_inputs(self.col)
        collection = Scope("collection")
        edit = RateEdit("preset", frozenset({self.shared}), 1)
        preview = preview_rates(inputs.inventory, edit)
        self.assertEqual([row.deck.id for row in preview.rows], [self.parent, self.sibling])
        self.assertEqual(
            [(row.current.today, row.proposed.today, row.proposed.this_deck)
             for row in preview.rows],
            [(None, None, None), (1, 1, 0)],
        )
        self.assertEqual(project_view(inputs, 2, collection, collection, preview),
                         ((0, 5, 0), (0, 1, 0)))
        clear = preview_rates(inputs.inventory, RateEdit("clear", frozenset({self.sibling})))
        self.assertEqual(clear.rows[0].proposed.this_deck, None)
        self.assertEqual(project_view(inputs, 2, collection, collection, clear),
                         ((0, 7, 0), (0, 2, 0)))
        zero = preview_rates(inputs.inventory, RateEdit("deck", frozenset({self.parent}), 0))
        self.assertEqual(zero.rows[0].proposed.this_deck, 0)
        self.assertEqual(project_view(inputs, 2, collection, collection, zero),
                         ((0, 4, 0), (0, 0, 0)))
