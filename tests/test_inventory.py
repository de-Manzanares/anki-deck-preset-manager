from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from anki.collection import Collection
from anki.decks import DEFAULT_DECK_CONF_ID, DEFAULT_DECK_ID

from anki_deck_preset_manager.inventory import read_inventory
from tests.fixtures import add_example


class InventoryTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.col = Collection(str(Path(folder) / "collection.anki2"))
        self.addCleanup(self.col.close)
        self.example = add_example(self.col)

    def test_snapshot_counts_only_direct_ordinary_decks_including_empty_children(self):
        presets = {preset.id: preset for preset in read_inventory(self.col).presets}
        self.assertEqual(
            {preset.name: len(preset.decks) for preset in presets.values()},
            {"Default": 1, "Language Review": 2, "Travel Review": 2, "Unassigned": 0},
        )
        self.assertEqual(
            [deck.path for deck in presets[DEFAULT_DECK_CONF_ID].decks],
            ["Languages"],
        )
        self.assertEqual(
            [(deck.id, deck.path) for deck in presets[self.example.language].decks],
            [
                (self.example.french, "Languages::French"),
                (self.example.vocabulary, "Languages::French::Vocabulary"),
            ],
        )
        self.assertEqual(self.col.decks.card_count(self.example.vocabulary, False), 0)
        self.assertTrue(self.col.decks.get_legacy(self.example.filtered)["dyn"])

    def test_limits_keep_preset_and_overrides_for_initial_snapshot(self):
        assigned = self._assigned_decks()
        parent = assigned[DEFAULT_DECK_ID]
        self.assertEqual(self.col.decks.get_legacy(parent.id)["newLimitToday"]["limit"], 3)
        self.assertEqual((parent.new.preset, parent.new.this_deck, parent.new.today), (20, None, None))
        french = assigned[self.example.french]
        self.assertEqual((french.new.preset, french.new.this_deck, french.new.today), (23, 15, 5))
        self.assertEqual(french.reviews.preset, 190)
        self.assertIsNone(french.reviews.this_deck)
        self.assertIsNone(french.reviews.today)
        vocabulary = assigned[self.example.vocabulary]
        self.assertEqual(vocabulary.new.preset, 23)
        self.assertEqual((vocabulary.new.this_deck, vocabulary.new.today), (None, None))
        trips = assigned[self.example.trips]
        self.assertEqual((trips.new.preset, trips.new.this_deck, trips.new.today), (29, 0, None))
        self.assertEqual((trips.reviews.this_deck, trips.reviews.today), (0, None))
        phrases = assigned[self.example.phrases]
        self.assertEqual((phrases.new.preset, phrases.new.this_deck, phrases.new.today), (29, None, 0))
        self.assertEqual((phrases.reviews.this_deck, phrases.reviews.today), (None, 7))

    def test_rollover_restores_persistent_or_preset_limit_without_deleting_saved_override(self):
        today = self.col.sched.today
        self.col.crt -= 86_400
        self.col.close()
        self.col.reopen()
        self.assertEqual(self.col.sched.today, today + 1)

        assigned = self._assigned_decks()
        french = assigned[self.example.french]
        self.assertEqual((french.new.preset, french.new.this_deck, french.new.today), (23, 15, None))
        self.assertEqual(self.col.decks.get_legacy(french.id)["newLimitToday"]["limit"], 5)
        phrases = assigned[self.example.phrases]
        self.assertEqual((phrases.new.preset, phrases.new.this_deck, phrases.new.today), (29, None, None))
        self.assertEqual(self.col.decks.get_legacy(phrases.id)["newLimitToday"]["limit"], 0)

    def _assigned_decks(self):
        return {
            deck.id: deck
            for preset in read_inventory(self.col).presets
            for deck in preset.decks
        }


if __name__ == "__main__":
    unittest.main()
