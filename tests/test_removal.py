from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from anki.collection import Collection
from anki.decks import DEFAULT_DECK_CONF_ID, DEFAULT_DECK_ID

from anki_deck_preset_manager.inventory import read_inventory
from anki_deck_preset_manager.removal import StaleRemoval, remove_unused_presets, unused_presets
from tests.fixtures import add_deck, add_example


class PresetRemovalTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.col = Collection(str(Path(folder) / "collection.anki2"))
        self.addCleanup(self.col.close)
        self.example = add_example(self.col)
        self.decks = self.col.decks

    def eligible(self):
        return {preset.id: preset.name for preset in unused_presets(read_inventory(self.col).presets)}

    def test_unused_excludes_renamed_default_and_preset_on_empty_deck(self):
        self.rename(DEFAULT_DECK_CONF_ID, "Built-in")
        self.assign(DEFAULT_DECK_ID, self.example.language)
        same_name = self.decks.add_config_returning_id("Built-in")
        used = self.decks.add_config_returning_id("Only used by an empty deck")
        empty = add_deck(self.col, "Empty deck", used)

        self.assertEqual(self.decks.card_count(empty, False), 0)
        self.assertTrue(self.decks.get_legacy(self.example.filtered)["dyn"])
        self.assertEqual(self.eligible(), {same_name: "Built-in", self.example.unassigned: "Unassigned"})

    def test_removal_is_one_native_undo_step_and_preserves_other_data(self):
        second = self.decks.add_config_returning_id("Second")
        kept = self.decks.add_config("Keep me")
        kept["new"]["perDay"] = 42
        self.decks.update_config(kept)
        self.col.set_config("cardStateCustomizer", "// retained")
        self.col.set_config("newCardsIgnoreReviewLimit", True)
        self.col.set_config("applyAllParentLimits", True)
        self.col.set_config("fsrsHealthCheck", False)
        before_decks = self.decks_by_id()
        before_configs = self.configs()
        before_conf = self.col.all_config()
        self.col.db.execute("update col set ls = scm")  # Simulate a collection that has already synced.
        self.assertFalse(self.col.schema_changed())

        remove_unused_presets(self.col, {self.example.unassigned: "Unassigned", second: "Second"})

        after_configs = {key: val for key, val in before_configs.items()
                         if key not in (self.example.unassigned, second)}
        self.assertEqual(self.configs(), after_configs)
        self.assertEqual(self.decks_by_id(), before_decks)
        self.assertEqual(self.col.all_config(), before_conf)
        self.assertTrue(self.col.schema_changed())

        self.col.undo()
        self.assertEqual(self.configs(), before_configs)
        self.assertEqual(self.decks_by_id(), before_decks)
        self.assertFalse(self.col.schema_changed())
        self.col.redo()
        self.assertEqual(self.configs(), after_configs)
        self.assertTrue(self.col.schema_changed())

    def test_removal_leaves_legacy_fsrs_settings_on_retained_presets(self):
        config = self.decks.get_config(DEFAULT_DECK_CONF_ID)
        config["fsrsParams5"] = [1.0] * 19
        self.decks.update_config(config)
        before = self.decks.get_config(DEFAULT_DECK_CONF_ID)

        remove_unused_presets(self.col, {self.example.unassigned: "Unassigned"})

        self.assertEqual(self.decks.get_config(DEFAULT_DECK_CONF_ID), before)
        self.assertNotIn(self.example.unassigned, self.configs())

    def test_unsafe_native_rewrite_is_refused_without_writing(self):
        for config in self.decks.all_config():
            if config["id"] != self.example.unassigned:
                config["ignoreRevlogsBeforeDate"] = "2100-01-01"
                self.decks.update_config(config)
        before = self.configs()
        before_undo = self.col.undo_status()

        with self.assertRaisesRegex(RuntimeError, "preset settings"):
            remove_unused_presets(self.col, {self.example.unassigned: "Unassigned"})

        self.assertEqual(self.configs(), before)
        self.assertEqual(self.col.undo_status(), before_undo)

    def test_missing_deck_assignment_is_not_repaired_as_a_side_effect(self):
        self.assign(DEFAULT_DECK_ID, 99999999)
        before_decks = self.decks_by_id()
        before_configs = self.configs()

        with self.assertRaisesRegex(RuntimeError, "missing preset"):
            remove_unused_presets(self.col, {self.example.unassigned: "Unassigned"})

        self.assertEqual(self.decks_by_id(), before_decks)
        self.assertEqual(self.configs(), before_configs)

    def test_checked_rename_withholds_even_unchanged_checked_presets(self):
        self.assert_stale(lambda: self.rename(self.example.unassigned, "Renamed"), "Renamed")

    def test_checked_removal_withholds_even_unchanged_checked_presets(self):
        self.assert_stale(lambda: self.decks.remove_config(self.example.unassigned), None)

    def test_checked_assignment_withholds_even_unchanged_checked_presets(self):
        self.assert_stale(lambda: add_deck(self.col, "New empty deck", self.example.unassigned), None)

    def test_new_unused_preset_remains_when_confirmed_entries_are_unchanged(self):
        checked = self.eligible()
        new = self.decks.add_config_returning_id("New since preview")

        remove_unused_presets(self.col, checked)

        self.assertNotIn(self.example.unassigned, self.configs())
        self.assertIn(new, self.configs())

    def assert_stale(self, change, fresh_name):
        second = self.decks.add_config_returning_id("Second")
        checked = self.eligible()
        change()
        before = self.configs()
        with self.assertRaises(StaleRemoval) as caught:
            remove_unused_presets(self.col, checked)
        self.assertEqual(self.configs(), before)
        refreshed = {preset.id: preset.name for preset in caught.exception.presets}
        self.assertEqual(refreshed.get(self.example.unassigned), fresh_name)
        self.assertEqual(refreshed[second], "Second")

    def rename(self, preset_id, name):
        config = self.decks.get_config(preset_id)
        config["name"] = name
        self.decks.update_config(config)

    def assign(self, deck_id, preset_id):
        deck = self.decks.get_legacy(deck_id)
        deck["conf"] = preset_id
        self.decks.update_dict(deck)

    def decks_by_id(self):
        return {deck["id"]: deck for deck in self.decks.all()}

    def configs(self):
        return {config["id"]: config for config in self.decks.all_config()}


if __name__ == "__main__":
    unittest.main()
