from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from anki.collection import Collection
from anki.decks import DEFAULT_DECK_CONF_ID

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

    def test_limits_distinguish_inherited_zero_and_expired_values(self):
        assigned = {
            deck.id: deck
            for preset in read_inventory(self.col).presets
            for deck in preset.decks
        }
        french = assigned[self.example.french]
        self.assertEqual((french.new.this_deck, french.new.today), (15, 5))
        self.assertEqual((french.reviews.this_deck, french.reviews.today), (None, None))
        vocabulary = assigned[self.example.vocabulary]
        self.assertEqual((vocabulary.new.this_deck, vocabulary.new.today), (None, None))
        self.assertEqual((vocabulary.reviews.this_deck, vocabulary.reviews.today), (None, None))
        trips = assigned[self.example.trips]
        self.assertEqual((trips.reviews.this_deck, trips.reviews.today), (0, None))
        phrases = assigned[self.example.phrases]
        self.assertEqual((phrases.reviews.this_deck, phrases.reviews.today), (None, 7))

        # Make the next study day current without clearing the saved temporary limit.
        today = self.col.sched.today
        self.col.crt -= 86_400
        self.col.close()
        self.col.reopen()
        self.assertEqual(self.col.sched.today, today + 1)
        self.assertEqual(self.col.decks.get_legacy(french.id)["newLimitToday"]["limit"], 5)
        french = next(
            deck
            for preset in read_inventory(self.col).presets
            for deck in preset.decks
            if deck.id == french.id
        )
        self.assertEqual((french.new.this_deck, french.new.today), (15, None))


if __name__ == "__main__":
    unittest.main()
