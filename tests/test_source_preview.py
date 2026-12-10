from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from anki.collection import Collection
from anki.decks import DEFAULT_DECK_CONF_ID
from aqt.qt import (
    QApplication, QComboBox, QCoreApplication, QEvent, QInputDialog, QLabel, QLineEdit,
    QListWidget, QMessageBox, QPlainTextEdit, QPushButton, Qt, QWidget,
)
from PyQt6.QtTest import QTest

from anki_deck_preset_manager import source_preview
from tests.fixtures import add_deck
from tests.fsrs_fixture import add_review_history, fit_fsrs


class PendingOperation:
    """Let the test choose when an Anki operation finishes."""

    def __init__(self, to_run, parent, op, success=None):
        self.to_run = to_run
        self.col = parent.parentWidget().col
        self.op = op
        self.on_success = success

    def success(self, callback):
        self.on_success = callback
        return self

    def failure(self, callback):
        self.on_failure = callback
        return self

    def run_in_background(self, *, initiator=None):
        self.to_run.append(self.finish)

    def finish(self):
        try:
            result = self.op(self.col)
        except Exception as error:
            self.on_failure(error)
        else:
            self.on_success(result)


class SourcePreviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch.dict("os.environ", {"QT_QPA_PLATFORM": "offscreen"}))
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.col = Collection(str(Path(folder) / "collection.anki2"))
        self.addCleanup(self.col.close)
        self.source_preset = self.col.decks.add_config_returning_id("Source preset")
        self.source = add_deck(self.col, "Source deck", self.source_preset)
        add_review_history(self.col, self.source, long_interval_recall=0.20, cards=1, reviews=2)
        add_deck(self.col, "Study", DEFAULT_DECK_CONF_ID)
        self.to_run = []
        for name in ("QueryOp", "CollectionOp"):
            self.enterContext(patch.object(source_preview, name, side_effect=self.queue_operation))
        self.owner = QWidget()
        self.owner.col = self.col
        self.owner.pm = SimpleNamespace(profileFolder=lambda: folder)
        self.addCleanup(self.owner.close)
        self.open_preview()
        self.check_source(Qt.CheckState.Checked)
        self.addCleanup(lambda: self.close_preview())

    def open_preview(self):
        self.preview = source_preview.SourcePreview(self.owner, self.col)
        self.preview.show()
        self.preview.activateWindow()
        self.app.processEvents()
        self.preview.refresh()
        self.finish_operation()
        self.source_list = next(
            view for view in self.preview.findChildren(QListWidget)
            if view.accessibleName() == "Source presets"
        )
        fields = {field.accessibleName(): field for field in self.preview.findChildren(QLineEdit)}
        self.search = fields["Search presets"]
        self.name = fields["Preset name"]
        self.deck = fields["New deck name"]
        choices = {combo.accessibleName(): combo for combo in self.preview.findChildren(QComboBox)}
        self.target = choices["Target deck"]
        self.groups = choices.get("Saved groups")
        self.weights = self.preview.findChild(QPlainTextEdit)
        self.buttons = {button.text(): button for button in self.preview.findChildren(QPushButton)}

    def close_preview(self):
        self.preview.close()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def queue_operation(self, **kwargs):
        return PendingOperation(self.to_run, **kwargs)

    def finish_operation(self):
        self.to_run.pop(0)()

    def fit(self):
        self.buttons["Fit FSRS"].click()
        self.finish_operation()
        self.assertTrue(self.weights.isVisible())

    def check_source(self, state):
        self.check_preset("Source preset", state)

    def check_preset(self, name, state=Qt.CheckState.Checked):
        self.source_list.findItems(name, Qt.MatchFlag.MatchExactly)[0].setCheckState(state)

    def checked_presets(self):
        return {
            self.source_list.item(row).text() for row in range(self.source_list.count())
            if self.source_list.item(row).checkState() == Qt.CheckState.Checked
        }

    def missing_labels(self):
        return [label.text() for label in self.preview.findChildren(QLabel)
                if label.isVisible() and label.text().startswith("Missing presets:")]

    def contributing_decks(self):
        view = next(view for view in self.preview.findChildren(QListWidget)
                    if view.accessibleName() == "Contributing decks")
        return [view.item(row).text() for row in range(view.count())]

    def group_action(self, name):
        menu = self.buttons["Manage saved groups"].menu()
        return next(action for action in menu.actions() if action.text() == name)

    def name_group(self, action, name, *, accept=True):
        with patch.object(QInputDialog, "getText", return_value=(name, accept)):
            self.group_action(action).trigger()

    def activate_group(self, name):
        self.assertIsNotNone(self.groups, "Create Aggregate Preset needs a Saved groups picker")
        self.groups.setFocus()
        index = self.groups.findText(name)
        self.assertGreaterEqual(index, 0)
        self.groups.setCurrentIndex(index)
        self.groups.activated.emit(index)
        self.finish_operation()

    def click_save(self):
        self.assertTrue(self.buttons["Save Preset"].isEnabled())
        self.buttons["Save Preset"].click()
        self.finish_operation()

    def collection_contents(self):
        return (
            {deck["id"]: deck for deck in self.col.decks.all()},
            {config["id"]: config for config in self.col.decks.all_config()},
        )

    @staticmethod
    def enter_text(field, text):
        field.setFocus()
        field.selectAll()
        if text:
            QTest.keyClicks(field, text)
        else:
            QTest.keyClick(field, Qt.Key.Key_Backspace)

    def test_saved_group_actions_restore_exact_checks_and_keep_edits_transient(self):
        self.assertIsNotNone(self.groups, "Create Aggregate Preset needs a Saved groups picker")
        self.assertFalse(self.group_action("Update group").isEnabled())
        before = self.collection_contents()
        self.check_preset("Default")
        self.search.setText("Source")
        self.assertTrue(self.source_list.findItems("Default", Qt.MatchFlag.MatchExactly)[0].isHidden())
        self.name_group("Save as new group…", "Pooled")
        self.assertEqual(self.groups.currentText(), "Pooled")
        self.name_group("Save as new group…", " pooled ")
        self.assertEqual(self.groups.count(), 1)
        self.assertTrue(any("already uses that name" in label.text()
                            for label in self.preview.findChildren(QLabel)))
        self.check_source(Qt.CheckState.Unchecked)
        self.activate_group("Pooled")
        self.assertEqual(self.search.text(), "")
        self.assertEqual(self.checked_presets(), {"Default", "Source preset"})
        self.assertEqual(self.contributing_decks(), ["Default", "Source deck", "Study"])

        self.check_preset("Default", Qt.CheckState.Unchecked)
        self.name_group("Save as new group…", "Solo")
        self.name_group("Rename group…", "Discarded name", accept=False)
        self.assertEqual(self.groups.currentText(), "Solo")
        self.name_group("Rename group…", "One source")
        self.activate_group("Pooled")
        self.assertEqual(self.checked_presets(), {"Default", "Source preset"})
        self.activate_group("One source")
        self.assertEqual(self.checked_presets(), {"Source preset"})

        self.check_preset("Default")
        self.search.setText("Source")
        self.group_action("Update group").trigger()
        self.check_source(Qt.CheckState.Unchecked)
        self.activate_group("One source")
        self.assertEqual(self.checked_presets(), {"Default", "Source preset"})
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.No):
            self.group_action("Delete group…").trigger()
        self.assertEqual(self.groups.currentText(), "One source")
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Yes):
            self.group_action("Delete group…").trigger()
        self.assertEqual(self.groups.findText("One source"), -1)
        self.assertEqual(self.groups.count(), 1)
        self.assertEqual(self.checked_presets(), {"Default", "Source preset"})
        self.assertEqual(self.collection_contents(), before)

    def test_group_members_follow_ids_and_report_last_observed_names(self):
        extra = self.col.decks.add_config_returning_id("Unassigned source")
        self.preview.refresh()
        self.finish_operation()
        self.check_preset("Unassigned source")
        self.name_group("Save as new group…", "Original sources")
        self.close_preview()
        self.open_preview()

        for preset_id, new_name in (
            (self.source_preset, "Renamed source"),
            (extra, "Final observed name"),
        ):
            preset = self.col.decks.get_config(preset_id)
            preset["name"] = new_name
            self.col.decks.update_config(preset)
        self.activate_group("Original sources")
        self.assertEqual(self.checked_presets(), {"Renamed source", "Final observed name"})

        self.col.decks.remove_config(extra)
        replacement = self.col.decks.add_config_returning_id("Final observed name")
        self.assertNotEqual(extra, replacement)
        self.col.decks.add_config_returning_id("Another later preset")
        self.close_preview()
        self.open_preview()
        self.activate_group("Original sources")
        self.assertEqual(self.checked_presets(), {"Renamed source"})

        self.assertEqual(self.missing_labels(), ["Missing presets: Final observed name"])
        self.check_preset("Final observed name")
        self.group_action("Update group").trigger()
        self.close_preview()
        self.open_preview()
        self.activate_group("Original sources")
        self.assertEqual(self.checked_presets(), {"Renamed source", "Final observed name"})
        self.assertEqual(self.missing_labels(), [])

    def test_group_uses_current_fit_scope_and_only_keeps_a_matching_draft(self):
        self.assertIsNotNone(self.groups, "Create Aggregate Preset needs a Saved groups picker")
        self.col.decks.add_config_returning_id("No decks")
        self.preview.refresh()
        self.finish_operation()
        self.name_group("Save as new group…", "Primary")
        self.check_preset("No decks")
        self.name_group("Save as new group…", "Same decks plus unused preset")
        self.activate_group("Primary")
        self.fit()
        self.enter_text(self.name, "One-off output name")
        self.target.setCurrentText("Study")
        weights = self.weights.toPlainText()
        self.search.setText("No decks")
        self.activate_group("Primary")
        self.assertEqual(self.search.text(), "")
        self.assertTrue(self.weights.isVisible())
        self.assertEqual(self.weights.toPlainText(), weights)
        self.assertEqual(self.target.currentText(), "Study")
        self.assertEqual(self.name.text(), "One-off output name")
        self.assertTrue(self.buttons["Save Preset"].isEnabled())
        self.assertTrue(self.buttons["Visualize FSRS Schedule"].isEnabled())

        self.activate_group("Same decks plus unused preset")
        self.assertEqual(self.checked_presets(), {"Source preset", "No decks"})
        self.assertEqual(self.contributing_decks(), ["Source deck"])
        self.assertFalse(self.weights.isVisible())
        self.assertFalse(self.buttons["Save Preset"].isEnabled())
        self.assertFalse(self.buttons["Visualize FSRS Schedule"].isEnabled())

        self.activate_group("Primary")
        self.fit()
        col = self.col
        new_deck = add_deck(col, "Newly assigned", DEFAULT_DECK_CONF_ID)
        col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(new_deck), self.source_preset)
        col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(self.source), DEFAULT_DECK_CONF_ID)
        add_review_history(col, new_deck, long_interval_recall=0.25)
        add_review_history(col, self.source, long_interval_recall=0.65)
        self.activate_group("Primary")
        self.assertEqual(self.checked_presets(), {"Source preset"})
        self.assertEqual(self.contributing_decks(), ["Newly assigned"])
        self.assertFalse(self.weights.isVisible())
        self.assertFalse(self.buttons["Save Preset"].isEnabled())
        self.assertFalse(self.buttons["Visualize FSRS Schedule"].isEnabled())

        self.close_preview()
        self.open_preview()
        self.activate_group("Primary")
        self.assertEqual(self.contributing_decks(), ["Newly assigned"])
        self.fit()
        defaults = col.decks.get_deck_configs_for_update(new_deck).defaults.config
        expected = fit_fsrs(col, f"did:{new_deck} -is:suspended", defaults).params
        wider = fit_fsrs(col, f"did:{new_deck},{self.source} -is:suspended", defaults).params
        self.assertNotEqual(expected, wider)
        self.assertEqual(self.weights.toPlainText(), ", ".join(f"{weight:.9g}" for weight in expected))
        self.assertEqual(self.target.currentText(), "Leave unassigned")
        self.assertEqual(self.name.text(), "")

    def test_an_empty_update_removes_every_missing_member(self):
        extra = self.col.decks.add_config_returning_id("Unassigned source")
        self.preview.refresh()
        self.finish_operation()
        self.check_preset("Unassigned source")
        self.name_group("Save as new group…", "Original sources")

        self.col.decks.remove_config(extra)
        self.col.decks.remove_config(self.source_preset)
        self.activate_group("Original sources")

        self.assertEqual(self.checked_presets(), set())
        self.assertEqual(self.contributing_decks(), [])
        self.assertFalse(self.buttons["Fit FSRS"].isEnabled())
        self.assertEqual(self.missing_labels(), ["Missing presets: Source preset, Unassigned source"])
        self.group_action("Update group").trigger()
        self.assertEqual(self.missing_labels(), [])
        self.close_preview()
        self.open_preview()
        self.activate_group("Original sources")
        self.assertEqual(self.checked_presets(), set())
        self.assertEqual(self.missing_labels(), [])

    def test_auto_name_follows_full_deck_path_until_manual_override(self):
        self.fit()
        search = self.preview.findChild(QLineEdit)
        search.setFocus()
        QTest.keyClick(search, Qt.Key.Key_T, Qt.KeyboardModifier.AltModifier)
        self.assertTrue(self.target.hasFocus())
        QTest.keyClick(self.target, Qt.Key.Key_N, Qt.KeyboardModifier.AltModifier)
        self.assertFalse(self.deck.hasFocus())
        self.target.setCurrentText("Create new deck…")
        QTest.keyClick(self.target, Qt.Key.Key_N, Qt.KeyboardModifier.AltModifier)
        self.assertTrue(self.deck.hasFocus())
        QTest.keyClick(self.deck, Qt.Key.Key_P, Qt.KeyboardModifier.AltModifier)
        self.assertTrue(self.name.hasFocus())
        self.assertEqual(self.name.text(), "")
        self.enter_text(self.deck, "Study::New parent::Physics")
        self.assertEqual(self.name.text(), "Study::New parent::Physics")
        self.enter_text(self.deck, "")
        self.assertEqual(self.name.text(), "")
        self.enter_text(self.deck, "Study::Chemistry")
        for target, suggested in (("Study", "Study"), ("Leave unassigned", "")):
            self.target.setCurrentText(target)
            self.assertEqual(self.name.text(), suggested)
            self.target.setCurrentText("Create new deck…")
            self.assertEqual(self.name.text(), "Study::Chemistry")

        self.enter_text(self.name, "My preset")
        self.enter_text(self.deck, "Study::Math")
        self.assertEqual(self.name.text(), "My preset")
        self.enter_text(self.deck, "")
        for target in ("Study", "Leave unassigned", "Create new deck…"):
            self.target.setCurrentText(target)
            self.assertEqual(self.name.text(), "My preset")
        self.target.setCurrentText("Study")
        self.enter_text(self.name, "")
        self.assertEqual(self.name.text(), "Study")
        self.target.setCurrentText("Leave unassigned")
        self.assertEqual(self.name.text(), "")
        self.target.setCurrentText("Create new deck…")
        self.enter_text(self.name, "My preset")
        self.enter_text(self.deck, "Study::History")
        self.enter_text(self.name, "")
        self.assertEqual(self.name.text(), "Study::History")
        self.enter_text(self.deck, "Study::Music")
        self.assertEqual(self.name.text(), "Study::Music")
        self.enter_text(self.name, "Study::Music")
        self.enter_text(self.deck, "Study::Art")
        self.assertEqual(self.name.text(), "Study::Music")

    def test_saves_full_existing_deck_path_with_first_available_suffix(self):
        path = "Study::Café"
        target_id = add_deck(self.col, path, DEFAULT_DECK_CONF_ID)
        for existing in ("study::CAFE\u0301", "STUDY::CAFÉ (NEW)", f"{path} (new 3)"):
            self.col.decks.add_config_returning_id(existing)
        self.preview.refresh()
        self.finish_operation()
        self.fit()
        self.assertEqual(self.name.text(), "")
        self.assertFalse(self.buttons["Save Preset"].isEnabled())
        self.target.setCurrentText("Study")
        self.assertEqual(self.name.text(), "Study")
        self.target.setCurrentText(path)
        suggested = self.name.text()
        self.assertEqual(suggested, f"{path} (new 2)")

        before_decks, before_presets = self.collection_contents()
        self.click_save()
        after_decks, after_presets = self.collection_contents()
        new_id, = after_presets.keys() - before_presets.keys()
        self.assertEqual(after_presets[new_id]["name"], suggested)
        self.assertEqual({key: after_presets[key] for key in before_presets}, before_presets)
        self.assertEqual(
            {key: deck["conf"] for key, deck in after_decks.items()},
            {**{key: deck["conf"] for key, deck in before_decks.items()}, target_id: new_id},
        )

    def test_saves_existing_deck_suggestion_beyond_default_field_length(self):
        # Qt counts the emoji as two UTF-16 units. The path fits in the
        # default 32,767 units, but adding the required suffix does not.
        path = "Study::" + "😀" * 16_380
        target_id = add_deck(self.col, path, DEFAULT_DECK_CONF_ID)
        self.col.decks.add_config_returning_id(path)
        self.preview.refresh()
        self.finish_operation()
        self.fit()
        self.target.setCurrentText(path)
        expected = f"{path} (new)"
        self.assertEqual(len(self.name.text()), len(expected))
        self.assertEqual(self.name.text(), expected)
        self.name.end(False)
        QTest.keyClicks(self.name, "!")
        self.assertEqual(len(self.name.text()), len(expected) + 1)
        self.assertEqual(self.name.text(), expected + "!")
        self.name.clear()
        self.assertEqual(self.name.text(), expected)

        self.click_save()
        target = self.col.decks.get_legacy(target_id)
        self.assertEqual(self.col._backend.get_deck_config(target["conf"]).name, expected)

    def test_saves_native_existing_path_that_manual_validation_rejects(self):
        path = "Study::Home\x85Lab"
        target_id = self.col.decks.add_normal_deck_with_name(path).id
        self.preview.refresh()
        self.finish_operation()
        self.fit()
        self.target.setCurrentText(path)
        self.assertEqual(self.name.text(), path)

        self.enter_text(self.name, "Custom preset")
        self.name.setText(path)
        before = self.collection_contents()
        self.click_save()
        self.assertEqual(self.collection_contents(), before)
        self.assertTrue(any(
            "without control characters" in label.text()
            for label in self.preview.findChildren(QLabel)
        ))

        self.name.clear()
        self.assertEqual(self.name.text(), path)
        self.click_save()
        target = self.col.decks.get_legacy(target_id)
        self.assertEqual(self.col._backend.get_deck_config(target["conf"]).name, path)

    def test_stale_existing_deck_suggestion_requires_a_second_save(self):
        self.fit()
        self.target.setCurrentText("Study")
        self.assertEqual(self.name.text(), "Study")
        # Take both names after the preview reads the preset inventory.
        self.col.decks.add_config_returning_id("STUDY")
        self.col.decks.add_config_returning_id("study (NEW)")
        before = self.collection_contents()
        undo = self.col.undo_status()

        self.click_save()

        self.assertTrue(any(
            "“Study” is already in use" in label.text()
            for label in self.preview.findChildren(QLabel)
        ))
        self.assertTrue(self.weights.isVisible())
        self.assertEqual(self.target.currentText(), "Study")
        self.assertEqual(self.name.text(), "Study (new 2)")
        self.assertEqual(self.collection_contents(), before)
        self.assertEqual(self.col.undo_status(), undo)

        self.click_save()
        deck = self.col.decks.by_name("Study")
        self.assertEqual(self.col._backend.get_deck_config(deck["conf"]).name, "Study (new 2)")

    def test_retyped_existing_deck_suggestion_stays_for_correction(self):
        self.fit()
        self.target.setCurrentText("Study")
        self.enter_text(self.name, "Study")
        self.col.decks.add_config_returning_id("STUDY")
        before = self.collection_contents()
        undo = self.col.undo_status()

        self.click_save()

        self.assertTrue(any(
            "“Study” is already in use" in label.text()
            for label in self.preview.findChildren(QLabel)
        ))
        self.assertTrue(self.weights.isVisible())
        self.assertEqual(self.name.text(), "Study")
        self.assertEqual(self.collection_contents(), before)
        self.assertEqual(self.col.undo_status(), undo)

        self.enter_text(self.name, "My study preset")
        self.click_save()
        deck = self.col.decks.by_name("Study")
        self.assertEqual(self.col._backend.get_deck_config(deck["conf"]).name, "My study preset")

    def test_corrects_automatic_name_after_deck_and_preset_collisions(self):
        self.fit()
        self.target.setCurrentText("Create new deck…")
        self.col.decks.add_config_returning_id("Study::Taken preset")
        before = self.collection_contents()
        weights = self.weights.toPlainText()
        for entered, path, error in (
            (" sTUDY ", "sTUDY", "already exists"),
            ("  sTUDY :: Taken preset  ", "Study::Taken preset", "already in use"),
        ):
            with self.subTest(path=path):
                self.enter_text(self.deck, entered)
                self.click_save()
                self.assertTrue(any(error in label.text() for label in self.preview.findChildren(QLabel)))
                self.assertEqual(self.weights.toPlainText(), weights)
                self.assertEqual(self.name.text(), path)
                self.assertEqual(self.collection_contents(), before)

        self.enter_text(self.deck, "Study::")
        self.assertEqual(self.deck.text(), "Study::")
        entered = "  sTUDY :: New term :: Physics  "
        path = "Study::New term::Physics"
        self.enter_text(self.deck, entered)
        self.assertEqual(self.deck.text(), entered)
        self.assertEqual(self.name.text(), path)
        self.click_save()
        self.assertFalse(self.weights.isVisible())
        new_deck = self.col.decks.by_name(path)
        saved = self.col._backend.get_deck_config(new_deck["conf"])
        self.assertEqual(saved.name, path)
        self.assertEqual(", ".join(f"{weight:.9g}" for weight in saved.config.fsrs_params_6), weights)

    def test_saves_manual_name_when_deck_path_is_canonicalized(self):
        self.fit()
        self.target.setCurrentText("Create new deck…")
        self.enter_text(self.deck, "  sTUDY :: New term :: Physics  ")
        self.enter_text(self.name, "Separate  Physics preset")
        self.click_save()
        deck = self.col.decks.by_name("Study::New term::Physics")
        self.assertEqual(
            self.col._backend.get_deck_config(deck["conf"]).name, "Separate  Physics preset",
        )

    def test_resolves_a_new_parent_again_when_saving_automatic_name(self):
        self.fit()
        self.target.setCurrentText("Create new deck…")
        self.enter_text(self.deck, "semester::Exam")
        self.assertEqual(self.name.text(), "semester::Exam")
        # The newly available parent has not reached the preview's inventory.
        add_deck(self.col, "Semester", DEFAULT_DECK_CONF_ID)
        self.click_save()
        deck = self.col.decks.by_name("Semester::Exam")
        self.assertEqual(self.col._backend.get_deck_config(deck["conf"]).name, "Semester::Exam")
        self.assertTrue(any(
            "Created preset “Semester::Exam”" in label.text()
            for label in self.preview.findChildren(QLabel)
        ))

    def test_suggestion_uses_native_matching_for_unicode_parents(self):
        add_deck(self.col, "Straße", DEFAULT_DECK_CONF_ID)
        add_deck(self.col, "ﬃ", DEFAULT_DECK_CONF_ID)
        self.preview.refresh()
        self.finish_operation()
        self.fit()
        self.target.setCurrentText("Create new deck…")
        self.enter_text(self.deck, "STRASSE::Exam")
        self.assertEqual(self.name.text(), "Straße::Exam")
        self.enter_text(self.deck, "FFI::Exam")
        self.assertEqual(self.name.text(), "FFI::Exam")

    def test_visualizer_opens_exact_active_draft_without_writing(self):
        visualize = self.buttons["Visualize FSRS Schedule"]
        fit = self.buttons["Fit FSRS"]
        self.assertTrue(visualize.isVisible())
        self.assertIs(visualize.parentWidget(), fit.parentWidget())
        self.assertEqual(visualize.geometry().center().y(), fit.geometry().center().y())
        self.assertFalse(visualize.isEnabled())
        defaults = self.col.decks.get_deck_configs_for_update(self.source).defaults.config

        def check_link(expected):
            self.assertTrue(visualize.isEnabled())
            before = self.collection_contents()
            draft = self.weights.toPlainText(), self.target.currentText(), self.name.text()
            with patch.object(source_preview, "openLink") as browser:
                QTest.mouseClick(visualize, Qt.MouseButton.LeftButton)
                browser.assert_called_once()
            url = urlsplit(browser.call_args.args[0])
            self.assertEqual(
                (url.scheme, url.netloc, url.path),
                ("https", "open-spaced-repetition.github.io", "/anki_fsrs_visualizer/"),
            )
            query = parse_qs(url.query)
            self.assertEqual(set(query), {"a", "w", "m"})
            self.assertEqual(query["a"], ["fsrs-6"])
            weights, = query["w"]
            self.assertEqual(tuple(map(float, weights.split(","))), tuple(expected))
            retention, = query["m"]
            self.assertEqual(float(retention), defaults.desired_retention)
            self.assertEqual(self.collection_contents(), before)
            self.assertEqual(
                (self.weights.toPlainText(), self.target.currentText(), self.name.text()), draft,
            )

        self.fit()
        check_link(defaults.fsrs_params_6)
        self.assertFalse(self.buttons["Save Preset"].isEnabled())
        self.assertEqual(self.name.text(), "")

        add_review_history(self.col, self.source, long_interval_recall=0.30)
        expected = fit_fsrs(self.col, f"did:{self.source} -is:suspended", defaults).params
        self.assertNotEqual(expected, defaults.fsrs_params_6)
        self.fit()
        self.target.setCurrentText("Study")
        self.enter_text(self.name, "Targeted preset")
        self.col.decks.rename(self.col.decks.id_for_name("Study"), "New study target")
        self.click_save()
        self.assertEqual(self.target.currentIndex(), -1)
        self.finish_operation()
        self.assertEqual(self.target.currentIndex(), -1)
        self.assertFalse(self.buttons["Save Preset"].isEnabled())
        check_link(expected)

    def test_visualizer_disables_during_refit_and_after_invalid_drafts(self):
        visualize = self.buttons["Visualize FSRS Schedule"]
        fit = self.buttons["Fit FSRS"]
        save = self.buttons["Save Preset"]
        self.fit()
        self.assertTrue(visualize.isEnabled())
        fit.click()
        self.assertFalse(visualize.isEnabled())
        self.buttons["Cancel Fit"].click()
        self.finish_operation()
        self.assertFalse(visualize.isEnabled())
        self.assertFalse(self.weights.isVisible())

        self.fit()
        with patch.object(source_preview, "fit_sources", side_effect=RuntimeError("Fit failure")):
            fit.click()
            self.finish_operation()
        self.assertFalse(visualize.isEnabled())
        self.assertFalse(self.weights.isVisible())

        self.fit()
        self.check_source(Qt.CheckState.Unchecked)
        self.assertFalse(visualize.isEnabled())
        self.assertFalse(self.weights.isVisible())
        self.check_source(Qt.CheckState.Checked)
        self.fit()
        add_deck(self.col, "Another source deck", self.source_preset)
        self.preview.refresh()
        self.assertFalse(visualize.isEnabled())
        self.finish_operation()
        self.assertFalse(visualize.isEnabled())
        self.assertFalse(self.weights.isVisible())

        self.fit()
        self.enter_text(self.name, "A fitted preset")
        save.click()
        self.assertFalse(visualize.isEnabled())
        self.finish_operation()
        self.assertFalse(visualize.isEnabled())
        self.assertFalse(self.weights.isVisible())
