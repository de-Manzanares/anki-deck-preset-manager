"""Preset table behavior independent of the widget layout."""

from unittest import TestCase

from anki_deck_preset_manager.browser_view import preset_rows
from anki_deck_preset_manager.inventory import AssignedDeck, Limit, Preset


class BrowserViewTest(TestCase):
    def setUp(self):
        limit = Limit(10, None, None)
        deck = AssignedDeck(1, "Languages::French", limit, limit)
        self.presets = (
            Preset(3, "BETA", (), 10),
            Preset(2, "Beta", (), 10),
            Preset(1, "Alpha", (deck,), 10),
        )
        self.counts = {1: 10, 2: 2, 3: 2}

    def rows(self, query="", column=0, ascending=True, selected=2, moved=None):
        return preset_rows(self.presets, self.counts, query, column, ascending, selected, moved)

    def test_stable_name_ties_and_numeric_counts_in_both_directions(self):
        for column, order in enumerate(((1, 2, 3), (2, 3, 1), (2, 3, 1))):
            for ascending in (True, False):
                expected = order if ascending else ((2, 3, 1) if column == 0 else (1, 2, 3))
                result = self.rows(column=column, ascending=ascending)
                self.assertEqual(tuple(row.id for row in result.visible), expected)
                self.assertEqual(result.selected, expected.index(2))

    def test_filter_handles_path_hidden_selection_and_no_match(self):
        rows = self.rows("  FRENCH ")
        self.assertEqual([row.id for row in rows.visible], [1])
        self.assertEqual(rows.selected, 0)
        self.assertFalse(rows.clear_search)
        self.assertIsNone(self.rows("unknown").selected)

    def test_select_moved_preset_and_clear_only_a_conflicting_search(self):
        rows = self.rows("beta", moved=1)
        self.assertTrue(rows.clear_search)
        self.assertEqual(rows.visible[rows.selected].id, 1)
        self.assertFalse(self.rows("alpha", moved=1).clear_search)
        self.assertFalse(self.rows("beta", moved=4).clear_search)
