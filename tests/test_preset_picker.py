"""Check selection boundaries in the report picker without launching Anki."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from aqt.qt import QApplication, Qt

from anki_deck_preset_manager.forecast_dialog import _PresetPicker
from anki_deck_preset_manager.inventory import Inventory, Preset


class PickerTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch.dict("os.environ", {"QT_QPA_PLATFORM": "offscreen"}))
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "groups.json"
        self.picker = _PresetPicker(path)
        self.addCleanup(self.picker.close)

    def populate(self, *entries):
        presets = tuple(Preset(pid, name, (), 20) for pid, name in entries)
        self.picker.populate(Inventory(presets, 0, 0, ()))

    def test_visible_bulk_changes_keep_hidden_ids_and_explicit_all(self):
        picker = self.picker
        self.populate((1, "One"), (2, "Two"))
        self.assertIsNone(picker.preset_ids)
        picker._search.setText("  TWO ")
        picker._deselect_visible.click()
        self.assertEqual(picker.preset_ids, {1})
        picker._select_visible.click()
        self.assertEqual(picker.preset_ids, {1, 2})
        self.populate((1, "One"), (2, "Changed"), (3, "Added"))
        self.assertEqual(picker.preset_ids, {1, 2})
        self.assertFalse(picker._select_visible.isEnabled())
        picker._search.clear()
        self.populate((2, "Changed"), (3, "Added"))
        self.assertEqual(picker.preset_ids, {2})
        self.assertEqual(picker._entries.item(1).checkState(), Qt.CheckState.Checked)
        picker._deselect_visible.click()
        self.assertEqual(picker.preset_ids, set())
        picker._all.click()
        self.populate((3, "Added"), (4, "New"))
        self.assertIsNone(picker.preset_ids)
        self.assertTrue(all(picker._entries.item(i).checkState() == Qt.CheckState.Checked for i in range(2)))

    def test_existing_target_uses_first_available_suffix(self):
        from anki_deck_preset_manager.source_fit import preset_name_key
        from anki_deck_preset_manager.source_preview import existing_deck_preset_name

        names = frozenset(map(preset_name_key, ("Course", "Course (new)", "Course (new 3)")))
        self.assertEqual(existing_deck_preset_name("Course", names), "Course (new 2)")
        self.assertEqual(existing_deck_preset_name("Other", names), "Other")
