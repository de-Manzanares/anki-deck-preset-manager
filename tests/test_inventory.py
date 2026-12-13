from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from anki.collection import Collection
from anki.consts import QUEUE_TYPE_MANUALLY_BURIED, QUEUE_TYPE_SUSPENDED
from anki.decks import DEFAULT_DECK_CONF_ID, DEFAULT_DECK_ID

from anki_deck_preset_manager.inventory import read_browser_snapshot, read_inventory
from tests.fixtures import add_deck, add_example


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

    def test_browser_counts_cards_of_each_ordinary_home_with_a_saved_preset(self):
        self._add_cards(DEFAULT_DECK_ID)
        sibling_ids = self._add_cards(self.example.french, "Basic (and reversed card)")
        vocabulary = self._add_cards(self.example.vocabulary)[0]
        empty = self.col.decks.add_config_returning_id("Empty assignment")
        add_deck(self.col, "Empty", empty)

        self.col.sched.suspend_cards(sibling_ids[:1])
        self.col.sched.bury_cards([vocabulary])
        self.assertEqual(self.col.get_card(sibling_ids[0]).queue, QUEUE_TYPE_SUSPENDED)
        self.assertEqual(self.col.get_card(vocabulary).queue, QUEUE_TYPE_MANUALLY_BURIED)
        self.assertEqual(len(sibling_ids), 2)

        missing_preset = add_deck(self.col, "Missing preset", 99999999)
        self._add_cards(missing_preset)
        # Legacy card records can name a missing or a filtered deck as their home.
        for invalid_home in (99999999, self.example.filtered):
            card_id = self._add_cards(DEFAULT_DECK_ID)[0]
            self.col.db.execute(
                "update cards set odid = ? where id = ?", invalid_home, card_id
            )
        expected = self._expected_counts(default=1, language=3) | {empty: 0}
        self.assertEqual(self._browser_counts(), expected)

    def test_browser_counts_filtered_cards_at_home_before_rebuild_and_after_empty(self):
        card_id = self._add_cards(self.example.french)[0]
        expected = self._expected_counts(language=1)
        self.assertEqual(self._browser_counts(), expected)
        filtered = self.col.decks.get_legacy(self.example.filtered)
        filtered["terms"] = [["deck:Languages::French is:new", 100, 0]]
        self.col.decks.update_dict(filtered)
        self.col.sched.rebuild_filtered_deck(self.example.filtered)
        card = self.col.get_card(card_id)
        self.assertEqual((card.did, card.odid), (self.example.filtered, self.example.french))
        self.assertEqual(self._browser_counts(), expected)
        self.col.sched.empty_filtered_deck(self.example.filtered)
        card.load()
        self.assertEqual((card.did, card.odid), (self.example.french, 0))
        self.assertEqual(self._browser_counts(), expected)

    def test_browser_recounts_after_card_move_and_home_deck_reassignment(self):
        first = self._add_cards(self.example.french)[0]
        self._add_cards(self.example.french)
        self.assertEqual(self._browser_counts(), self._expected_counts(language=2))
        self.col.set_deck([first], self.example.trips)
        self.assertEqual(self._browser_counts(), self._expected_counts(language=1, travel=1))
        french = self.col.decks.get_legacy(self.example.french)
        self.col.decks.update_dict(french | {"conf": self.example.travel})
        self.assertEqual(self._browser_counts(), self._expected_counts(travel=2))

    def _add_cards(self, deck_id, notetype="Basic"):
        note = self.col.new_note(self.col.models.by_name(notetype))
        note["Front"] = f"Inventory fixture {self.col.note_count()}"
        note["Back"] = "Back"
        self.col.add_note(note, deck_id)
        return note.card_ids()

    def _expected_counts(self, *, default=0, language=0, travel=0):
        return {
            DEFAULT_DECK_CONF_ID: default,
            self.example.language: language,
            self.example.travel: travel,
            self.example.unassigned: 0,
        }

    def _browser_counts(self):
        return read_browser_snapshot(self.col).card_counts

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
