"""Exercise the installed add-on in isolated Anki Desktop profiles."""

from dataclasses import replace
from math import ceil
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Event
import time
import traceback
from unittest.mock import patch

import anki.lang
from anki.collection import Collection, OpChanges
from anki.decks import DEFAULT_DECK_CONF_ID, DEFAULT_DECK_ID, UpdateDeckConfigs
from anki.utils import point_version
import aqt
from aqt import gui_hooks
from aqt.deckoptions import DeckOptionsDialog
from aqt.operations.card import set_card_deck
from aqt.operations.collection import redo, set_preferences, undo
from aqt.operations.deck import rename_deck, update_deck_configs
from aqt.operations.note import add_note, remove_notes
from aqt.profiles import ProfileManager
from aqt.utils import closeTooltip, tr
from aqt.webview import StatsWebView
from aqt.qt import (
    QApplication, QCheckBox, QComboBox, QContextMenuEvent, QCoreApplication, QDialog,
    QDialogButtonBox, QEvent, QItemSelectionModel, QLabel, QLineEdit, QListWidget, QMenu, QMenuBar,
    QPalette, QPlainTextEdit, QPushButton, QRadioButton, QSpinBox, QSplitter, QTableWidget, QTimer, QTreeWidget, Qt,
)
from PyQt6.QtTest import QTest

from tests import desktop_aggregate
from tests import desktop_forecast_rendering
from tests import desktop_timeline
from tests import desktop_admissions
from tests.desktop_helpers import ADDON, basic_note, text_rows, wait_until
from tests.fixtures import add_deck, add_example, add_move_history
from tests.fsrs_fixture import (
    CLASS_PRESET, ELIGIBLE_SEARCH, add_optimization_example, fit_fsrs,
)


class DesktopCheck:
    def __init__(self, base):
        self.base = base
        self.mw = aqt.mw
        wait_until(lambda: self.mw.col, "the test collection")
        assert Path(self.mw.col.path).is_relative_to(base)
        self.action = next(
            action for action in self.mw.form.menuTools.actions()
            if action.text() == "Deck Preset Manager"
        )

    def native_tools_menu(self):
        menu = self.action.menu()
        assert menu is not None, "Deck Preset Manager should open an Anki Tools submenu"
        actions = menu.actions()
        assert [None if action.isSeparator() else action.text() for action in actions] == [
            "Pause All New Cards", "Remove Unused Presets", "Rename Presets from Deck Names",
            "Resume All New Cards", None, "Create Aggregate Preset", "New Card Timeline", "New Cards Admitted",
            "Predicted Daily Load", "Preset Browser",
        ]
        assert all(not action.text().rstrip("…").startswith("New Cards Admitted")
                   for action in self.mw.form.menuTools.actions())
        for action in actions[:-1]:
            if action.isSeparator():
                continue
            if action.text() == "Resume All New Cards":
                assert not action.isEnabled()
                continue
            wait_until(action.isEnabled, f"{action.text()} available")
            action.trigger()
            window = self.wait_for_window(action.text())
            assert not self.visible_window("Deck Preset Manager")
            window.close()

        self.open_inventory()
        assert [action.text() for action in self.dialog.findChild(QMenuBar).actions()] == ["View"]
        self.settings("Nested")[1].click()
        options = self.options_button()
        assert options.isEnabled()
        self.removal_action().trigger()
        preview, _, cancel, _ = self.removal_preview()
        assert not options.isEnabled() and not self.rename_action().isEnabled()
        cancel.click()
        assert options.isEnabled() and not preview.isVisible()
        forecast = self.open_forecast()
        timeline = self.open_new_card_timeline()
        picker = desktop_aggregate.open_source_picker(self)
        self.dialog.close()
        assert forecast.isVisible() and timeline.isVisible() and picker.isVisible()
        forecast.showMinimized()
        timeline.showMinimized()
        assert self.open_forecast(with_browser=False) is forecast and not forecast.isMinimized()
        assert self.open_new_card_timeline() is timeline and not timeline.isMinimized()

        removal = self.removal_action()
        removal.trigger()
        preview, _, cancel, _ = self.removal_preview()
        assert not self.rename_action().isEnabled()
        assert not self.tool_action("Pause All New Cards").isEnabled()
        cancel.click()
        assert self.rename_action().isEnabled() and not preview.isVisible()

        col = self.mw.col
        removal.trigger()
        preview, *_ = self.removal_preview()
        closed = []
        for dialog in (preview, forecast, timeline, picker):
            dialog.finished.connect(lambda _result, dialog=dialog: closed.append(dialog))
        gui_hooks.collection_will_temporarily_close(col)
        assert not self.action.isEnabled() and len(closed) == 4
        gui_hooks.collection_did_temporarily_close(col)
        assert self.action.isEnabled()
        wait_until(lambda: removal.isEnabled() and self.rename_action().isEnabled(),
                   "eligible commands after reopening the collection")

    def native_menu_eligibility(self):
        from anki_deck_preset_manager import inventory

        col = self.mw.col
        decks = col.decks
        configs = {config["name"]: config for config in decks.all_config()}
        french = decks.id_for_name("Languages::French")
        removal, rename = self.removal_action(), self.rename_action()

        def expect(remove, rename_presets, description):
            wait_until(
                lambda: (removal.isEnabled(), rename.isEnabled()) == (remove, rename_presets),
                description,
            )
            assert not self.visible_window("Deck Preset Manager")

        expect(True, True, "initial removal and rename eligibility")
        captured, release = Event(), Event()
        reopened, release_reopened = Event(), Event()
        read_inventory = inventory.read_inventory

        def hold_menu_snapshots(collection):
            snapshot = read_inventory(collection)
            if not captured.is_set():
                captured.set()
                assert release.wait(8)
            else:
                reopened.set()
                assert release_reopened.wait(8)
            return snapshot

        with patch.object(inventory, "read_inventory", hold_menu_snapshots):
            try:
                gui_hooks.operation_did_execute(OpChanges(deck_config=True), None)
                wait_until(captured.is_set, "the original menu eligibility snapshot")
                gui_hooks.collection_will_temporarily_close(col)
                assert not self.action.isEnabled()
                decks.update_config(configs["Language Review"] | {"name": "Languages::French"})
                decks.update_config(configs["Travel Review"] | {"name": "Trips"})
                gui_hooks.collection_did_temporarily_close(col)
                release.set()
                wait_until(reopened.is_set, "the reopened collection's eligibility snapshot")
                QTest.qWait(100)
                assert self.action.isEnabled()
                assert not removal.isEnabled() and not rename.isEnabled()
            finally:
                release.set()
                release_reopened.set()
        expect(True, False, "only unused presets eligible")

        unassigned_deck = add_deck(col, "Unassigned", DEFAULT_DECK_CONF_ID)
        options = decks.get_deck_configs_for_update(unassigned_deck)
        unassigned_config = next(
            entry.config for entry in options.all_config if entry.config.id == configs["Unassigned"]["id"]
        )
        update_deck_configs(parent=self.mw, input=UpdateDeckConfigs(
            target_deck_id=unassigned_deck,
            configs=[unassigned_config],
            limits=options.current_deck.limits,
            card_state_customizer=options.card_state_customizer,
            new_cards_ignore_review_limit=options.new_cards_ignore_review_limit,
            apply_all_parent_limits=options.apply_all_parent_limits,
            fsrs=options.fsrs,
            fsrs_health_check=options.fsrs_health_check,
        )).run_in_background()
        expect(False, False, "all custom presets assigned and matching")
        assert self.tool_action("Pause All New Cards").isEnabled()

        rename_deck(parent=self.mw, deck_id=french, new_name="Languages::French Study").run_in_background()
        expect(False, True, "only a rename eligible after a deck name change")
        undo(parent=self.mw)
        expect(False, False, "rename eligibility cleared by Undo")
        redo(parent=self.mw)
        expect(False, True, "rename eligibility restored by Redo")

        new = decks.add_config_returning_id("Menu eligibility check")
        gui_hooks.operation_did_execute(OpChanges(deck_config=True), None)
        expect(True, True, "both commands enabled independently")
        removal.trigger()
        _, rows, _, apply = self.removal_preview()
        assert set(rows) == {"Menu eligibility check"}
        apply.click()
        expect(False, True, "only rename eligible after removing the last unused preset")
        assert new not in {config["id"] for config in decks.all_config()}
        undo(parent=self.mw)
        expect(True, True, "removal eligibility restored by Undo")
        redo(parent=self.mw)
        expect(False, True, "removal eligibility cleared by Redo")

        decks.rename(french, "Languages::French")
        decks.remove([unassigned_deck])
        for name in ("Language Review", "Travel Review"):
            decks.update_config(configs[name])
        gui_hooks.operation_did_execute(OpChanges(deck=True, deck_config=True), None)
        expect(True, True, "restored menu eligibility fixture")

    def tool_feedback(self, message):
        return any(
            isinstance(window, QLabel) and window.isVisible() and message in window.text()
            for window in self.mw.app.topLevelWidgets()
        )

    def native_tool_feedback(self):
        from anki_deck_preset_manager import removal_dialog

        col = self.mw.col
        before = {config["id"]: config["name"] for config in col.decks.all_config()}
        action = self.removal_action()
        wait_until(action.isEnabled, "the initial removal action")
        with patch.object(removal_dialog, "read_removal_preview", side_effect=RuntimeError("test preview error")):
            action.trigger()
            assert not action.isEnabled() and not self.rename_action().isEnabled()
            wait_until(lambda: self.tool_feedback("test preview error"), "native error feedback")
            assert action.isEnabled()
        assert not self.visible_window("Deck Preset Manager")
        assert before == {config["id"]: config["name"] for config in col.decks.all_config()}

        action.trigger()
        _, rows, _, apply = self.removal_preview()
        assert set(rows) == {"Unassigned"}
        apply.click()
        wait_until(lambda: self.tool_feedback("Removed 1 preset."), "native success feedback")
        wait_until(lambda: not action.isEnabled() and self.rename_action().isEnabled(),
                   "only the rename command available after removal")
        assert not self.visible_window("Deck Preset Manager")
        assert set(before.values()) - {config["name"] for config in col.decks.all_config()} == {"Unassigned"}

        action.trigger()
        assert not self.visible_window("Remove Unused Presets")
        gui_hooks.collection_will_temporarily_close(col)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not self.tool_feedback("Removed 1 preset.")
        gui_hooks.collection_did_temporarily_close(col)
        undo(parent=self.mw)
        wait_until(
            lambda: action.isEnabled()
            and before == {config["id"]: config["name"] for config in col.decks.all_config()},
            "standalone removal undone",
        )
        closeTooltip()

    def native_preview_lifecycle(self):
        from anki_deck_preset_manager import removal_dialog

        col = self.mw.col
        action = self.removal_action()
        read_removal_preview = removal_dialog.read_removal_preview
        captured = Event()
        release = Event()

        def hold_first_snapshot(collection):
            snapshot = read_removal_preview(collection)
            if not captured.is_set():
                captured.set()
                assert release.wait(8)
            return snapshot

        with patch.object(removal_dialog, "read_removal_preview", hold_first_snapshot):
            wait_until(action.isEnabled, "the initial removal action")
            action.trigger()
            try:
                wait_until(captured.is_set, "the old collection session's removal snapshot")
                assert not self.rename_action().isEnabled()
                gui_hooks.collection_will_temporarily_close(col)
                assert not self.action.isEnabled()
                extra = col.decks.add_config_returning_id("New collection session")
                gui_hooks.collection_did_temporarily_close(col)
                assert self.action.isEnabled() and not action.isEnabled()
            finally:
                release.set()
            wait_until(action.isEnabled, "the reopened session's removal action")
            action.trigger()
            preview, rows, cancel, _ = self.removal_preview()

        assert set(rows) == {"Unassigned", "New collection session"}
        assert [
            window for window in self.mw.app.topLevelWidgets()
            if window.windowTitle() == "Remove Unused Presets" and window.isVisible()
        ] == [preview]
        assert not self.visible_window("Deck Preset Manager")
        cancel.click()
        col.decks.remove_config(extra)
        gui_hooks.operation_did_execute(OpChanges(deck_config=True), None)

    def visible_window(self, title, *, after=None):
        return next(
            (window for window in self.mw.app.topLevelWidgets()
             if window is not after and window.windowTitle() == title and window.isVisible()),
            None,
        )

    def wait_for_window(self, title, *, after=None):
        return wait_until(lambda: self.visible_window(title, after=after), title)

    def tool_action(self, text):
        return next(action for action in self.action.menu().actions() if action.text() == text)

    def open_inventory(self, count=4, *, layout=None):
        if layout is not None:
            self.mw.addonManager.writeConfig(ADDON, {"deck_layout": layout})
        assert self.action.isEnabled()
        self.tool_action("Preset Browser").trigger()
        self.dialog = wait_until(
            lambda: next(
                (window for window in self.mw.app.topLevelWidgets()
                 if window.windowTitle() == "Deck Preset Manager" and window.isVisible()),
                None,
            ),
            "the inventory",
        )
        tables = {
            table.accessibleName(): table for table in self.dialog.findChildren(QTableWidget)
        }
        self.presets = tables["Presets"]
        self.details = tables["Assigned decks"]
        wait_until(lambda: self.presets.rowCount() == count, "the preset snapshot")

    def choose_preset(self, name):
        self.presets.selectRow(text_rows(self.presets).index(name))

    def preset_card_counts(self):
        return dict(zip(text_rows(self.presets), map(int, text_rows(self.presets, 2))))

    def new_limit(self, path):
        return dict(zip(text_rows(self.details), text_rows(self.details, 1))).get(path)

    def snapshot(self):
        self.open_inventory(layout="flat")
        assert self.dialog.findChild(QComboBox) is None
        assert not any("Usage" in label.text() for label in self.dialog.findChildren(QLabel))
        assert not any(
            button.text() == "Remove All Unused…" for button in self.dialog.findChildren(QPushButton)
        )
        menu = self.dialog.findChild(QMenuBar)
        assert [action.text() for action in menu.actions()] == ["View"]
        assert self.dialog.findChild(QLineEdit).text() == ""
        assert text_rows(self.presets) == ["Default", "Language Review", "Travel Review", "Unassigned"]
        assert text_rows(self.presets, 1) == ["1", "2", "2", "0"]
        assert self.presets.currentRow() == 0
        assert text_rows(self.details) == ["Languages"]
        assert text_rows(self.details, 1) == ["20 · Preset"]
        self.choose_preset("Language Review")
        assert text_rows(self.details) == ["Languages::French", "Languages::French::Vocabulary"]
        assert text_rows(self.details, 1) == [
            "5 · Today only\n15 · This deck (resumes next study day)", "23 · Preset",
        ]
        self.choose_preset("Travel Review")
        assert text_rows(self.details, 1) == ["0 · This deck", "0 · Today only"]
        self.dialog.close()

    def window_controls(self):
        self.open_inventory()
        self.check_window_transitions(self.dialog)
        initial = self.dialog.size()
        self.dialog.resize(initial.width() + 50, initial.height() + 40)
        assert self.dialog.size() != initial
        self.dialog.close()

    @staticmethod
    def check_window_transitions(window, assert_preserved=lambda: None):
        flags = window.windowFlags()
        assert flags & Qt.WindowType.WindowMinimizeButtonHint
        assert flags & Qt.WindowType.WindowMaximizeButtonHint
        assert flags & Qt.WindowType.WindowCloseButtonHint
        assert not window.isModal()
        window.showMinimized()
        wait_until(window.isMinimized, "window to minimize")
        assert_preserved()
        window.showNormal()
        wait_until(lambda: not window.isMinimized(), "window to restore after minimize")
        window.showMaximized()
        wait_until(window.isMaximized, "window to maximize")
        assert_preserved()
        window.showNormal()
        wait_until(lambda: not window.isMaximized(), "window to restore after maximize")
        assert_preserved()

    def review_limits(self):
        self.open_inventory(layout="flat")
        assert not any(
            checkbox.isVisible() for checkbox in self.dialog.findChildren(QCheckBox)
            if checkbox.text() == "Show maximum reviews per day"
        )
        assert self.details.isColumnHidden(2)
        self.choose_preset("Travel Review")
        assert self.details.isColumnHidden(2)
        assert text_rows(self.details, 2) == ["0 · This deck", "7 · Today only"]
        self.choose_preset("Language Review")
        assert self.details.isColumnHidden(2)
        assert text_rows(self.details, 2) == ["190 · Preset", "190 · Preset"]
        self.dialog.close()

    def list(self):
        col = self.mw.col
        configs = col.decks
        many = configs.add_config_returning_id("Bulk")
        # Add names that compare equal, with IDs in the opposite order of case-sensitive names.
        first_case = configs.add_config_returning_id("paired.+")
        second_case = configs.add_config_returning_id("Paired.+")
        assert first_case < second_case
        note_ids = []
        for index in range(10):
            did = add_deck(col, f"Bulk {index}", many)
            note = basic_note(col, f"Bulk count {index}")
            col.add_note(note, did)
            note_ids.append(note.id)
        for path in ("Languages::French", "Languages::French::Vocabulary", "Trips", "Trips::Phrases"):
            note = basic_note(col, f"Preset count for {path}")
            col.add_note(note, configs.id_for_name(path))
            note_ids.append(note.id)

        self.open_inventory(count=7, layout="flat")
        assert [
            self.presets.horizontalHeaderItem(column).text()
            for column in range(self.presets.columnCount())
        ] == ["Preset", "Decks", "Cards"]
        assert all(
            self.presets.item(row, 2).textAlignment() & Qt.AlignmentFlag.AlignRight
            for row in range(self.presets.rowCount())
        )
        assert text_rows(self.presets) == [
            "Bulk", "Default", "Language Review", "paired.+", "Paired.+", "Travel Review", "Unassigned",
        ]
        search = self.dialog.findChild(QLineEdit)
        header = self.presets.horizontalHeader()
        self.choose_preset("Travel Review")

        def click_header(column):
            point = header.rect().center()
            point.setX(header.sectionViewportPosition(column) + header.sectionSize(column) // 2)
            QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=point)

        click_header(1)
        assert text_rows(self.presets, 1) == ["0", "0", "0", "1", "2", "2", "10"]
        assert text_rows(self.presets)[4:6] == ["Language Review", "Travel Review"]
        assert text_rows(self.presets)[self.presets.currentRow()] == "Travel Review"
        click_header(1)
        assert text_rows(self.presets, 1) == ["10", "2", "2", "1", "0", "0", "0"]
        assert text_rows(self.presets)[1:3] == ["Language Review", "Travel Review"]
        assert text_rows(self.presets)[self.presets.currentRow()] == "Travel Review"

        click_header(2)
        assert header.sortIndicatorSection() == 2
        assert header.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
        assert text_rows(self.presets, 2) == ["0", "0", "0", "0", "2", "2", "10"]
        assert text_rows(self.presets) == [
            "Default", "paired.+", "Paired.+", "Unassigned", "Language Review", "Travel Review", "Bulk",
        ]
        assert text_rows(self.presets)[self.presets.currentRow()] == "Travel Review"

        click_header(2)
        assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
        assert text_rows(self.presets, 2) == ["10", "2", "2", "0", "0", "0", "0"]
        assert text_rows(self.presets) == [
            "Bulk", "Language Review", "Travel Review", "Default", "paired.+", "Paired.+", "Unassigned",
        ]
        assert text_rows(self.presets)[self.presets.currentRow()] == "Travel Review"

        search_query = "  FRENCH::VOCAB  "
        search.setText(search_query)
        click_header(2)
        assert header.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
        assert search.text() == search_query
        assert text_rows(self.presets) == ["Language Review"]
        assert text_rows(self.presets, 1) == ["2"]
        assert text_rows(self.presets, 2) == ["2"]
        assert self.presets.currentRow() == 0
        assert text_rows(self.details) == ["Languages::French", "Languages::French::Vocabulary"]
        search.setText("no matching preset")
        assert not self.presets.selectedItems()
        assert self.details.rowCount() == 0
        labels = self.dialog.findChildren(QLabel)
        assert any("No presets match" in label.text() for label in labels)
        search.setText("ASSIGNED")
        assert text_rows(self.presets) == ["Unassigned"]
        assert text_rows(self.presets, 1) == ["0"]
        assert any("No decks use this preset" in label.text() for label in labels)
        assert not self.options_button().isVisible()

        search.setText(".+")
        assert text_rows(self.presets) == ["paired.+", "Paired.+"]
        search.clear()
        click_header(0)
        click_header(0)
        assert text_rows(self.presets) == [
            "Unassigned", "Travel Review", "paired.+", "Paired.+", "Language Review", "Default", "Bulk",
        ]
        self.dialog.close()
        col.remove_notes(note_ids)

    def options_button(self):
        return next(
            button for button in self.dialog.findChildren(QPushButton)
            if button.text() == "Open Deck Options"
        )

    def open_options(self, path, move_focus=False):
        loaded = []
        gui_hooks.deck_options_did_load.append(loaded.append)
        try:
            self.details.selectRow(text_rows(self.details).index(path))
            if move_focus:
                self.details.selectionModel().setCurrentIndex(
                    self.details.model().index(0, 0), QItemSelectionModel.SelectionFlag.NoUpdate
                )
            self.options_button().click()
            native = wait_until(lambda: loaded and loaded[-1], "native Deck Options")
        finally:
            gui_hooks.deck_options_did_load.remove(loaded.append)
        assert isinstance(native, DeckOptionsDialog)
        assert path in native.windowTitle()
        return native

    @staticmethod
    def web_eval(dialog, script):
        result = []
        dialog.web.evalWithCallback(script, result.append)
        wait_until(lambda: result, "Deck Options JavaScript")
        return result[0]

    def double_click(self):
        self.open_inventory(count=len(self.mw.col.decks.all_config()), layout="flat")
        self.choose_preset("Language Review")
        path = "Languages::French::Vocabulary"
        did = self.mw.col.decks.id_for_name(path)
        opened = []
        gui_hooks.deck_options_did_load.append(opened.append)
        try:
            self.details.cellDoubleClicked.emit(1, 2)
            assert not self.visible_options()
            for column in (0, None):
                self.details.selectRow(0)
                if column is None:
                    # The signal carries the target independently of the current selection.
                    self.details.cellDoubleClicked.emit(1, 0)
                else:
                    point = self.details.visualItemRect(self.details.item(1, column)).center()
                    QTest.mouseClick(self.details.viewport(), Qt.MouseButton.LeftButton, pos=point)
                    QTest.mouseDClick(self.details.viewport(), Qt.MouseButton.LeftButton, pos=point)
                native = wait_until(lambda: opened and opened[-1], f"Deck Options from column {column}")
                assert len(opened) == 1
                assert isinstance(native, DeckOptionsDialog)
                assert self.web_eval(native, "location.pathname").endswith(f"/{did}")
                self.details.cellDoubleClicked.emit(0, 0)
                self.options_button().clicked.emit(False)
                assert self.visible_options() == [native]
                native.close()
                wait_until(lambda: self.options_button().isEnabled(), "inventory refresh after cancel")
                opened.clear()
        finally:
            gui_hooks.deck_options_did_load.remove(opened.append)
        self.dialog.close()

    def edit_deck_rates(self):
        from anki_deck_preset_manager.inventory import Limit
        from anki_deck_preset_manager.new_card_rates import RateScope
        from anki_deck_preset_manager.rate_widgets import DeckRateEditor

        imported = DeckRateEditor(Limit(20, 15_000, None))
        submitted = []
        imported.submitted.connect(lambda scope, rate: submitted.append((scope, rate)))
        assert imported.field.text() == "15000"
        save = next(button for button in imported.findChildren(QPushButton) if button.text() == "Save")
        assert not save.isEnabled()
        QTest.keyClick(imported.field, Qt.Key.Key_Return)
        assert not submitted
        imported.field.clear()
        assert save.isEnabled()
        QTest.keyClick(imported.field, Qt.Key.Key_Return)
        assert submitted == [(RateScope.THIS_DECK, None)]

        col = self.mw.col
        previous_fsrs = col.get_config("fsrs")
        col.set_config("fsrs", True)
        path = "Languages::French"
        did = col.decks.id_for_name(path)
        original_deck = col.decks.get_legacy(did)
        old_limit = original_deck["newLimit"]
        preset_id = original_deck["conf"]
        preset_rate = col.decks.get_config(preset_id)["new"]["perDay"]
        peer_name = f"{path}::Rate Preview Peer"
        peer_id = add_deck(col, peer_name, preset_id)
        peer = col.decks.get_legacy(peer_id)
        shared_paths = {
            deck["name"] for deck in col.decks.all() if not deck["dyn"] and deck["conf"] == preset_id
        }
        assert {path, peer_name} <= shared_paths
        # Isolate the persistent limit in the chart by expiring the fixture's Today-only rate.
        col.decks.update_dict({**original_deck, "newLimitToday": None})
        cards = []
        for index in range(4):
            note = col.new_note(col.models.by_name("Basic"))
            note["Front"] = f"Inline rate fixture {index}"
            col.add_note(note, did)
            cards.append(note.id)
        self.open_inventory(count=len(col.decks.all_config()), layout="flat")
        self.choose_preset("Language Review")

        def editor():
            return next(
                (field for field in self.dialog.findChildren(QLineEdit)
                 if field.isVisible() and field.accessibleName().endswith("new cards per day")),
                None,
            )

        def click_cell(view, point):
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
            QTest.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)

        def open_flat():
            wait_until(self.options_button().isEnabled, "the updated inventory before opening the rate editor")
            row = text_rows(self.details).index(path)
            item = self.details.item(row, 1)
            self.details.scrollToItem(item)
            click_cell(self.details, self.details.visualItemRect(item).center())
            return wait_until(editor, "the inline Flat editor")

        def apply(field, value):
            field.setText(value)
            QTest.keyClick(field, Qt.Key.Key_Return)

        self.details.setCurrentCell(text_rows(self.details).index(path), 1)
        self.mw.app.setActiveWindow(self.dialog)
        self.details.setFocus()
        QTest.keyClick(self.details, Qt.Key.Key_F2)
        field = wait_until(editor, "the editor opened by F2")
        scope = self.forecast_control(field.parentWidget(), QComboBox, "New-card limit scope")
        assert [scope.itemText(i) for i in range(scope.count())] == ["Preset", "This deck", "Today only"]
        assert field.text() == str(old_limit)
        scope.setCurrentText("Preset")
        assert field.text() == str(preset_rate)
        affected = self.forecast_control(self.dialog, QListWidget, "Decks using this preset")
        assert affected.isVisible()
        shown_paths = [affected.item(index).text() for index in range(affected.count())]
        assert shown_paths == sorted(shared_paths, key=str.casefold), shown_paths
        apply(field, "")
        assert editor() is field
        scope.setCurrentText("Today only")
        assert not field.text()
        apply(field, "0")
        wait_until(lambda: not editor() and col.decks.get_legacy(did)["newLimitToday"] ==
                   {"limit": 0, "today": col.sched.today}, "the saved current-day override")
        assert col.decks.get_legacy(did)["newLimit"] == old_limit
        assert col.decks.get_config(preset_id)["new"]["perDay"] == preset_rate
        assert col.decks.get_legacy(peer["id"]) == peer

        field = open_flat()
        scope = self.forecast_control(field.parentWidget(), QComboBox, "New-card limit scope")
        scope.setCurrentText("Today only")
        assert field.text() == "0"
        scope.setCurrentText("Preset")
        apply(field, str(preset_rate + 1))
        wait_until(lambda: not editor() and col.decks.get_config(preset_id)["new"]["perDay"] == preset_rate + 1,
                   "the saved shared preset")
        assert col.decks.get_legacy(did)["newLimit"] == old_limit
        assert col.decks.get_legacy(did)["newLimitToday"]["limit"] == 0
        assert col.decks.get_legacy(peer["id"]) == peer
        undo(parent=self.mw)
        wait_until(lambda: col.decks.get_config(preset_id)["new"]["perDay"] == preset_rate,
                   "the undone shared preset")

        field = open_flat()
        scope = self.forecast_control(field.parentWidget(), QComboBox, "New-card limit scope")
        scope.setCurrentText("Today only")
        assert field.text() == "0"
        apply(field, "")
        wait_until(lambda: not editor() and col.decks.get_legacy(did)["newLimitToday"] is None,
                   "the cleared current-day override")
        assert col.decks.get_legacy(did)["newLimit"] == old_limit

        field = open_flat()
        assert field.text() == str(old_limit)
        undo_before = col.undo_status()
        apply(field, "-1")
        assert editor() is field
        QTest.keyClick(field, Qt.Key.Key_Escape)
        wait_until(lambda: not editor(), "the canceled editor")
        assert col.undo_status() == undo_before
        apply(open_flat(), str(old_limit))
        wait_until(lambda: not editor(), "the unchanged editor closed")
        assert col.undo_status() == undo_before
        apply(open_flat(), "2")
        wait_until(lambda: "2 · This deck" in self.new_limit(path), "the updated Flat row")
        assert col.decks.get_legacy(did)["newLimit"] == 2

        chart = self.open_forecast()
        policy = self.forecast_control(chart, QComboBox, "New-card policy")
        saved = self.forecast_control(chart, QCheckBox, "Use saved rates outside this deck tree")
        sources = self.forecast_control(chart, QComboBox, "Top-level deck")
        wait_until(sources.isEnabled, "the saved-rate source choices")
        assert policy.currentText() == "Saved rates across the collection" and not sources.isVisible()
        status = self.forecast_control(chart, QLabel, "Predicted Daily Load status")
        web = chart.findChild(StatsWebView)

        def wait_for_introductions(expected):
            wait_until(lambda: not status.text() and self.forecast_presented(web), "the inline edit chart")
            assert self.first_day_introductions(web) == expected

        wait_for_introductions(2)
        self.forecast_ranges(chart)["3 months"].click()
        policy.setCurrentText("Custom rate for a deck")
        sources.setCurrentText("Languages")
        saved.setChecked(False)
        rate = self.forecast_control(chart, QSpinBox, "Introductions per day")
        rate.setValue(1)
        wait_for_introductions(1)

        menu = self.dialog.findChild(QMenuBar)
        menu.actions()[0].menu().actions()[0].trigger()
        settings = wait_until(lambda: next(
            (window for window in self.dialog.findChildren(QDialog)
             if window.windowTitle() == "Settings" and window.isVisible()), None,
        ), "layout settings")
        settings.findChild(QComboBox).setCurrentText("Nested")
        settings.close()
        tree = self.dialog.findChild(QTreeWidget)
        context = next(
            tree.topLevelItem(index) for index in range(tree.topLevelItemCount())
            if tree.topLevelItem(index).text(0) == "Languages"
        )

        def click_tree_rate(item):
            point = tree.visualItemRect(item).center()
            point.setX(tree.header().sectionViewportPosition(1) + tree.columnWidth(1) // 2)
            click_cell(tree, point)

        click_tree_rate(context)
        assert not editor()
        tree.expandAll()
        french = next(context.child(index) for index in range(context.childCount())
                      if context.child(index).text(0) == "French")
        tree.scrollToItem(french)
        click_tree_rate(french)
        apply(wait_until(editor, "the inline Nested editor"), "")
        wait_until(
            lambda: col.decks.get_legacy(did)["newLimit"] is None and not editor()
            and policy.currentText() == "Saved rates across the collection" and policy.isEnabled(),
            "the cleared override and refreshed saved rates",
        )
        assert self.forecast_ranges(chart)["3 months"].isChecked()
        wait_for_introductions(4)
        undo(parent=self.mw)
        wait_until(lambda: col.decks.get_legacy(did)["newLimit"] == 2, "native Undo of clear")
        undo(parent=self.mw)
        wait_until(
            lambda: col.decks.get_legacy(did)["newLimit"] == old_limit, "native Undo of save",
        )
        chart.close()
        self.dialog.close()
        col.remove_notes(cards)
        col.decks.remove([peer_id])
        col.decks.update_dict(original_deck)
        col.set_config("fsrs", previous_fsrs)

    def zero_new_card_rates(self):
        col = self.mw.col
        previous_fsrs = col.get_config("fsrs")
        col.set_config("fsrs", True)
        preset = col.decks.add_config("Zero Rate Test")
        unused = col.decks.add_config("Zero Rate Unused")
        did = add_deck(col, "Zero Rate Deck", preset["id"], newLimit=2,
                       newLimitToday={"limit": 1, "today": col.sched.today})
        notes = []
        for index in range(4):
            note = col.new_note(col.models.by_name("Basic"))
            note["Front"] = f"Zero rate fixture {index}"
            col.add_note(note, did)
            notes.append(note.id)
        self.open_inventory(count=len(col.decks.all_config()), layout="flat")
        self.choose_preset(preset["name"])
        chart = self.open_forecast()
        timeline = self.open_new_card_timeline()
        timeline_table = timeline.findChild(QTableWidget)

        def timeline_rate():
            if "Zero Rate Deck" in text_rows(timeline_table):
                return timeline_table.item(text_rows(timeline_table).index("Zero Rate Deck"), 2).text()

        policy = self.forecast_control(chart, QComboBox, "New-card policy")
        saved = self.forecast_control(chart, QCheckBox, "Use saved rates outside this deck tree")
        sources = self.forecast_control(chart, QComboBox, "Top-level deck")
        status = self.forecast_control(chart, QLabel, "Predicted Daily Load status")
        rate = self.forecast_control(chart, QSpinBox, "Introductions per day")
        web = chart.findChild(StatsWebView)
        wait_until(sources.isEnabled, "the zero-rate forecast fixture")
        wait_until(lambda: not status.text() and self.forecast_presented(web), "the saved-rate chart")
        assert policy.currentText() == "Saved rates across the collection" and not sources.isVisible()
        assert self.first_day_introductions(web) == 1
        policy.setCurrentText("Custom rate for a deck")
        saved.setChecked(False)
        self.forecast_ranges(chart)["3 months"].click()
        sources.setCurrentText("Zero Rate Deck")
        rate.setValue(2)
        wait_until(lambda: not status.text() and self.forecast_presented(web), "the what-if chart")
        assert self.first_day_introductions(web) > 0

        title = "Pause All New Cards"
        action = self.tool_action(title)

        resume_title = "Resume All New Cards"
        resume_action = self.tool_action(resume_title)
        assert not resume_action.isEnabled()
        wait_until(lambda: timeline_rate() == "2", "the initial timeline rate")

        def preview():
            return self.visible_window(title)

        def tables(window):
            return {table.accessibleName(): table for table in window.findChildren(QTableWidget)}

        def confirm(window):
            button = next(button for button in window.findChildren(QPushButton)
                          if button.text() == window.windowTitle())
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)

        def preset_rate(window, name):
            table = tables(window)["Shared new-card rates"]
            return table.item(text_rows(table).index(name), 1).text()

        action.trigger()
        shown = wait_until(preview, "the zero-rate preview")
        assert preset_rate(shown, "Default") == str(col.decks.get_config(1)["new"]["perDay"])
        assert preset_rate(shown, unused["name"]) == "20"
        overrides = tables(shown)["New-card overrides to clear"]
        row = text_rows(overrides).index("Zero Rate Deck")
        assert [overrides.item(row, column).text() for column in (1, 2)] == ["2", "1"]
        before = col.undo_status()
        QTest.keyClick(shown, Qt.Key.Key_Escape)
        wait_until(lambda: not preview() and action.isEnabled(), "canceling the zero-rate preview")
        assert col.undo_status() == before
        assert not resume_action.isEnabled() and policy.currentText() == "Custom rate for a deck" and not saved.isChecked()
        assert sources.currentText() == "Zero Rate Deck" and rate.value() == 2
        assert col.decks.get_legacy(did)["newLimit"] == 2

        action.trigger()
        shown = wait_until(preview, "the confirmation preview before a concurrent change")
        unused["new"]["perDay"] = 33
        col.decks.update_config(unused)
        before = col.undo_status()
        confirm(shown)
        fresh = wait_until(lambda: (window := preview()) and window is not shown and window,
                           "the updated preview after refusing a stale confirmation")
        assert policy.currentText() == "Custom rate for a deck" and not saved.isChecked()
        assert preset_rate(fresh, unused["name"]) == "33"
        assert col.undo_status() == before
        assert col.decks.get_legacy(did)["newLimit"] == 2

        confirm(fresh)
        wait_until(lambda: self.new_limit("Zero Rate Deck") == "0 · Preset", "the refreshed inventory")
        assert title in self.mw.form.actionUndo.text()
        wait_until(lambda: not status.text() and self.forecast_presented(web), "the zero-rate chart")
        assert policy.currentText() == "Saved rates across the collection" and not sources.isVisible()
        assert self.forecast_ranges(chart)["3 months"].isChecked()
        assert self.first_day_introductions(web) == 0
        assert self.eval_web(web, "Boolean(document.querySelector('[data-forecast-trend]'))")
        policy.setCurrentText("Custom rate for a deck")
        saved.setChecked(False)
        sources.setCurrentText("Zero Rate Deck")
        rate.setValue(3)
        wait_until(lambda: not status.text() and self.forecast_presented(web), "the positive what-if chart")
        assert self.first_day_introductions(web) == 3

        wait_until(resume_action.isEnabled, "Resume availability after Pause")
        wait_until(lambda: timeline_rate() == "0", "the paused timeline")
        assert not action.isEnabled() and col.undo_status().undo == title
        undo(parent=self.mw)
        wait_until(action.isEnabled, "Pause availability after undoing Pause")
        assert not resume_action.isEnabled() and col.decks.get_legacy(did)["newLimit"] == 2
        redo(parent=self.mw)
        wait_until(resume_action.isEnabled, "Resume availability after redoing Pause")
        assert not action.isEnabled()

        def resume_value(window, name, scope):
            table = tables(window)["Saved new-card rates"]
            row = next(row for row in range(table.rowCount())
                       if table.item(row, 0).text() == name and table.item(row, 1).text() == scope)
            return tuple(table.item(row, column).text() for column in (2, 3, 4))

        removal = self.removal_action()
        wait_until(removal.isEnabled, "removal eligible during the pause")
        resume_action.trigger()
        shown = self.wait_for_window(resume_title)
        assert not removal.isEnabled() and not resume_action.isEnabled()
        assert resume_value(shown, "Zero Rate Deck", "This deck") == ("—", "2", "")
        assert resume_value(shown, "Zero Rate Deck", "Today only") == ("—", "1", "")
        assert policy.currentText() == "Custom rate for a deck" and not saved.isChecked()
        assert sources.currentText() == "Zero Rate Deck" and rate.value() == 3
        QTest.keyClick(shown, Qt.Key.Key_Escape)
        wait_until(lambda: resume_action.isEnabled() and removal.isEnabled(), "canceling the Resume preview")
        assert policy.currentText() == "Custom rate for a deck" and not saved.isChecked()
        assert sources.currentText() == "Zero Rate Deck" and rate.value() == 3

        resume_action.trigger()
        shown = self.wait_for_window(resume_title)
        deck = col._backend.get_deck(did)
        deck.normal.new_limit = 11
        col._backend.update_deck(deck)
        before = col.undo_status()
        confirm(shown)
        fresh = self.wait_for_window(resume_title, after=shown)
        assert resume_value(fresh, "Zero Rate Deck", "This deck") == ("11", "2", "")
        assert any("confirm again" in label.text() for label in fresh.findChildren(QLabel))
        assert col.undo_status() == before
        assert policy.currentText() == "Custom rate for a deck" and not saved.isChecked()
        assert sources.currentText() == "Zero Rate Deck" and rate.value() == 3
        confirm(fresh)
        wait_until(action.isEnabled, "Pause availability after Resume")
        assert not resume_action.isEnabled() and col.undo_status().undo == resume_title
        assert col.decks.get_legacy(did)["newLimit"] == 2
        wait_until(lambda: timeline_rate() == "2", "the resumed timeline")
        wait_until(lambda: not status.text() and self.forecast_presented(web), "the resumed forecast")
        assert policy.currentText() == "Saved rates across the collection" and not sources.isVisible()
        assert self.forecast_ranges(chart)["3 months"].isChecked()
        assert self.first_day_introductions(web) == 1
        chart.close()
        reopened_chart = self.open_forecast()
        assert self.forecast_control(
            reopened_chart, QComboBox, "New-card policy",
        ).currentText() == "Saved rates across the collection"

        undo(parent=self.mw)
        wait_until(resume_action.isEnabled, "Resume availability after undoing Resume")
        assert col.decks.get_legacy(did)["newLimit"] == 11
        redo(parent=self.mw)
        wait_until(action.isEnabled, "Pause availability after redoing Resume")
        assert col.decks.get_legacy(did)["newLimit"] == 2
        undo(parent=self.mw)
        wait_until(resume_action.isEnabled, "active record before profile switch")

        resume_action.trigger()
        shown = self.wait_for_window(resume_title)
        closed = []
        shown.finished.connect(closed.append)
        self.switch_profile("Other Profile")
        assert closed and not self.visible_window(resume_title)
        assert action.isEnabled() and not resume_action.isEnabled()
        self.switch_profile("Inventory Test")
        assert not action.isEnabled() and resume_action.isEnabled()
        col = self.mw.col
        col.decks.remove_config(unused["id"])
        self.open_inventory(count=len(col.decks.all_config()), layout="flat")
        resume_action.trigger()
        shown = self.wait_for_window(resume_title)
        assert resume_value(shown, "Zero Rate Deck", "This deck") == ("11", "2", "")
        assert resume_value(shown, f"Preset #{unused['id']}", "Preset") == (
            "—", "33", "Preset was removed",
        )
        confirm(shown)
        wait_until(action.isEnabled, "the original profile's successful Resume")
        self.dialog.close()
        col.remove_notes(notes)
        col.decks.remove([did])
        col.decks.remove_config(preset["id"])
        col.set_config("fsrs", previous_fsrs)

    def visible_options(self):
        return [
            widget for widget in self.mw.app.topLevelWidgets()
            if isinstance(widget, DeckOptionsDialog) and widget.isVisible()
        ]

    def guarded_options(self):
        col = self.mw.col
        did = add_deck(col, "Temporary stale deck", DEFAULT_DECK_ID)
        self.open_inventory(count=len(col.decks.all_config()), layout="flat")
        self.choose_preset("Default")
        row = text_rows(self.details).index("Temporary stale deck")
        self.details.selectRow(row)
        button = self.options_button()

        blank = self.details.viewport().rect().bottomLeft()
        assert self.details.itemAt(blank) is None
        QTest.mouseDClick(self.details.viewport(), Qt.MouseButton.LeftButton, pos=blank)
        assert not self.visible_options()
        self.details.cellDoubleClicked.emit(-1, 0)
        assert not self.visible_options()
        self.details.selectRow(row)

        gui_hooks.day_did_change()
        assert not button.isEnabled()
        self.details.cellDoubleClicked.emit(row, 0)
        button.clicked.emit(False)
        assert not self.visible_options()
        wait_until(button.isEnabled, "inventory refresh after day change")

        self.mw.col = None
        try:
            self.details.cellDoubleClicked.emit(row, 0)
            button.click()
            assert not self.visible_options()
        finally:
            self.mw.col = col

        col.decks.remove([did])
        self.details.cellDoubleClicked.emit(row, 0)
        assert not button.isEnabled()
        assert not self.visible_options()
        wait_until(button.isEnabled, "inventory refresh after stale deck activation")
        assert "Temporary stale deck" not in text_rows(self.details)
        self.dialog.close()

    def native(self):
        from anki_deck_preset_manager import browser

        with patch.object(browser, "read_browser_snapshot", wraps=browser.read_browser_snapshot) as reads:
            self._check_native_options(reads)

    def optimize_current_preset(self):
        profile = "FSRS Optimization Test"
        self.mw.pm.create(profile)
        self.switch_profile(profile)
        col = self.mw.col
        example = add_optimization_example(col)
        saved = col._backend.get_deck_config(example.preset_id).config
        expected = fit_fsrs(col, ELIGIBLE_SEARCH, saved).params
        unrelated = col._backend.get_deck_config(DEFAULT_DECK_CONF_ID).config
        assert saved.param_search == "" and expected != saved.fsrs_params_6

        self.open_inventory(count=2, layout="flat")
        self.choose_preset(CLASS_PRESET)
        native = self.open_options("Physics")
        button = """Array.from(document.querySelectorAll('button')).find(
            button => button.textContent.trim() === "Optimize Current Preset"
        )"""
        wait_until(
            lambda: self.web_eval(native, f"Boolean(({button}) && !({button}).disabled)"),
            "Anki's Optimize Current Preset button",
        )
        self.web_eval(native, f"({button}).click()")
        wait_until(
            lambda: self.web_eval(native, f"Boolean(({button}) && !({button}).disabled)"),
            "single-preset optimization to finish",
        )
        finished = []
        native.finished.connect(finished.append)
        native.web.eval("document.querySelector('.save').closest('button').click()")
        wait_until(lambda: finished, "Deck Options to finish saving")

        optimized = col._backend.get_deck_config(example.preset_id).config
        assert optimized.fsrs_params_6 == expected
        assert optimized.param_search == ""
        assert col._backend.get_deck_config(DEFAULT_DECK_CONF_ID).config == unrelated
        self.dialog.close()
        self.switch_profile("Inventory Test")

    def _check_native_options(self, reads):
        col = self.mw.col
        path = "Languages::French::Vocabulary"
        did = col.decks.id_for_name(path)
        note = basic_note(col, "Native reassignment count")
        col.add_note(note, did)
        self.open_inventory(count=len(col.decks.all_config()), layout="flat")
        self.choose_preset("Language Review")
        counts_before = self.preset_card_counts()
        before = {deck["id"]: deck for deck in col.decks.all()}
        reads.reset_mock()
        native = self.open_options(path, move_focus=True)
        assert self.web_eval(native, "location.pathname").endswith(f"/{did}")
        choice = "document.querySelector('.button-bar [role=combobox]')"
        assert "Language Review" in self.web_eval(native, f"{choice}.textContent")
        gui_hooks.operation_did_execute(OpChanges(deck=True), None)
        QTest.qWait(100)
        assert reads.call_count == 0
        native.close()
        wait_until(lambda: self.options_button().isEnabled(), "inventory refresh after cancel")
        QTest.qWait(100)
        assert reads.call_count == 1
        assert {deck["id"]: deck for deck in self.mw.col.decks.all()} == before

        reads.reset_mock()
        native = self.open_options(path)
        self.web_eval(native, f"{choice}.click()")
        wait_until(
            lambda: self.web_eval(
                native,
                """Array.from(document.querySelectorAll('button')).some(
                    button => button.textContent.trim().startsWith('Travel Review (')
                )""",
            ),
            "the preset picker options",
        )
        self.web_eval(
            native,
            """Array.from(document.querySelectorAll('button')).find(
                button => button.textContent.trim().startsWith('Travel Review (')
            ).click()""",
        )
        native.web.eval("document.querySelector('.save').closest('button').click()")
        wait_until(
            lambda: dict(zip(text_rows(self.presets), text_rows(self.presets, 1)))["Language Review"] == "1",
            "inventory refresh after native save",
        )
        QTest.qWait(100)
        assert reads.call_count == 1
        assert text_rows(self.details) == ["Languages::French"]
        assert self.preset_card_counts() == counts_before | {
            "Language Review": counts_before["Language Review"] - 1,
            "Travel Review": counts_before["Travel Review"] + 1,
        }
        self.choose_preset("Travel Review")
        assert text_rows(self.presets, 1)[self.presets.currentRow()] == "3"
        assert text_rows(self.details) == [path, "Trips", "Trips::Phrases"]

        after = {deck["id"]: deck for deck in self.mw.col.decks.all()}
        assert before.keys() == after.keys()
        assert all(after[key] == value for key, value in before.items() if key != did)
        # Anki writes modification metadata and the chosen preset on the updated deck.
        stable_fields = before[did].keys() - {"conf", "mod", "usn"}
        assert all(before[did][field] == after[did][field] for field in stable_fields)
        assert before[did]["conf"] != after[did]["conf"]
        self.dialog.close()
        col.remove_notes([note.id])

    def external_operations(self):
        col = self.mw.col
        primary = col.decks.add_config_returning_id("Active Preset")
        alternate = col.decks.add_config_returning_id("Zebra Preset")
        target = add_deck(col, "Refresh Parent::Before", primary)
        sibling = add_deck(col, "Refresh Parent::Middle", primary)
        other = add_deck(col, "Refresh Parent::Other", alternate)
        parent = col.decks.id_for_name("Refresh Parent")
        self.open_inventory(count=len(col.decks.all_config()), layout="flat")
        search = self.dialog.findChild(QLineEdit)
        search.setText("  REFRESH  ")
        self.presets.horizontalHeader().sectionClicked.emit(0)
        self.choose_preset("Active Preset")
        self.details.selectRow(0)

        def assert_selection(preset, path):
            assert self.presets.item(self.presets.selectedRanges()[0].topRow(), 0).text() == preset
            assert self.details.item(self.details.selectedRanges()[0].topRow(), 0).text() == path

        def set_preset(deck_id, preset_id, name=None, new_per_day=None):
            data = col.decks.get_deck_configs_for_update(deck_id)
            config = next(entry.config for entry in data.all_config if entry.config.id == preset_id)
            if name is not None:
                config.name = name
            if new_per_day is not None:
                config.config.new_per_day = new_per_day
            request = UpdateDeckConfigs(
                target_deck_id=deck_id, configs=[config], limits=data.current_deck.limits
            )
            update_deck_configs(parent=self.mw, input=request).run_in_background()

        rename_deck(
            parent=self.mw, deck_id=target, new_name="Refresh Parent::Zed"
        ).run_in_background()
        wait_until(
            lambda: text_rows(self.details) == ["Refresh Parent::Middle", "Refresh Parent::Zed"],
            "renamed deck in the open inventory",
        )
        assert_selection("Active Preset", "Refresh Parent::Zed")

        rename_deck(
            parent=self.mw, deck_id=parent, new_name="Renamed Refresh Parent"
        ).run_in_background()
        path = "Renamed Refresh Parent::Zed"
        wait_until(
            lambda: text_rows(self.details) == ["Renamed Refresh Parent::Middle", path],
            "descendant paths following the ancestor rename",
        )
        assert_selection("Active Preset", path)

        set_preset(sibling, primary, "Zulu Preset")
        wait_until(
            lambda: text_rows(self.presets) == ["Zulu Preset", "Zebra Preset", "Default"],
            "renamed preset in descending name order",
        )
        assert search.text() == "  REFRESH  "
        assert_selection("Zulu Preset", path)
        search.setText("  ZED  ")
        assert text_rows(self.presets) == ["Zulu Preset"]

        set_preset(target, alternate)
        wait_until(lambda: text_rows(self.presets) == ["Zebra Preset"], "new assignment in search")
        assert text_rows(self.presets, 1) == ["2"]
        assert path in text_rows(self.details)
        undo(parent=self.mw)
        wait_until(lambda: text_rows(self.presets) == ["Zulu Preset"], "undone assignment in search")
        assert text_rows(self.presets, 1) == ["2"]
        assert path in text_rows(self.details)
        redo(parent=self.mw)
        wait_until(lambda: text_rows(self.presets) == ["Zebra Preset"], "redone assignment in search")
        assert text_rows(self.presets, 1) == ["2"]
        assert path in text_rows(self.details)
        assert search.text() == "  ZED  "
        self.details.selectRow(text_rows(self.details).index(path))

        layout, close = self.settings("Flat")
        layout.setCurrentText("Nested")
        close.click()
        tree = self.dialog.findChild(QTreeWidget)
        assert tree.selectedItems()[0].toolTip(0) == path
        ancestor = "Nested Refresh Parent"
        rename_deck(parent=self.mw, deck_id=parent, new_name=ancestor).run_in_background()
        path = f"{ancestor}::Zed"
        root = wait_until(
            lambda: (item := tree.topLevelItem(0)) and item.text(0) == ancestor and item,
            "the renamed ancestor in Nested",
        )
        assert root.isExpanded() and root.text(1) == ""
        assert [root.child(index).toolTip(0) for index in range(root.childCount())] == [
            f"{ancestor}::Other", path,
        ]
        assert tree.selectedItems() == [root.child(1)]
        search.setText("  NESTED REFRESH PARENT::ZED  ")
        assert text_rows(self.presets) == ["Zebra Preset"]

        set_preset(other, alternate, new_per_day=41)
        wait_until(
            lambda: tree.selectedItems()[0].text(1) == "41 · Preset",
            "the edited preset's new-card limit in Nested",
        )
        assert tree.selectedItems()[0].toolTip(0) == path
        assert text_rows(self.presets) == ["Zebra Preset"]
        assert search.text() == "  NESTED REFRESH PARENT::ZED  "

        opened = []
        gui_hooks.deck_options_did_load.append(opened.append)
        try:
            self.options_button().click()
            native = wait_until(lambda: opened and opened[-1], "refreshed nested Deck Options")
            assert self.web_eval(native, "location.pathname").endswith(f"/{target}")
            native.close()
            wait_until(self.options_button().isEnabled, "nested inventory after Deck Options")
        finally:
            gui_hooks.deck_options_did_load.remove(opened.append)

        layout, close = self.settings("Nested")
        layout.setCurrentText("Flat")
        close.click()
        assert_selection("Zebra Preset", path)
        assert self.new_limit(path) == "41 · Preset"
        self.dialog.close()

    def card_count_operations(self):
        from anki_deck_preset_manager import browser

        col = self.mw.col
        source = col.decks.id_for_name("Languages::French")
        destination = col.decks.id_for_name("Trips")
        self.open_inventory(count=len(col.decks.all_config()), layout="flat")
        self.choose_preset("Language Review")
        baseline = self.preset_card_counts()
        assigned_paths = text_rows(self.details)

        def wait_for_totals(language, travel, description):
            expected = baseline | {
                "Language Review": baseline["Language Review"] + language,
                "Travel Review": baseline["Travel Review"] + travel,
            }
            wait_until(lambda: self.preset_card_counts() == expected, description)
            assert text_rows(self.presets)[self.presets.currentRow()] == "Language Review"

        note = basic_note(col, "Browser live card count")
        add_note(parent=self.mw, note=note, target_deck_id=source).run_in_background()
        wait_for_totals(1, 0, "counts after native card addition")

        with patch.object(
            browser, "read_browser_snapshot", side_effect=RuntimeError("test read failure")
        ):
            gui_hooks.operation_did_execute(OpChanges(card=True), None)
            wait_until(
                lambda: any(label.text() == "Unable to load deck presets."
                            for label in self.dialog.findChildren(QLabel)),
                "the Browser read error",
            )
            assert not self.preset_card_counts() and self.details.rowCount() == 0

        gui_hooks.operation_did_execute(OpChanges(card=True), None)
        expected = baseline | {"Language Review": baseline["Language Review"] + 1}
        wait_until(lambda: self.preset_card_counts() == expected, "the Browser recovers its card counts")
        self.choose_preset("Language Review")
        assert text_rows(self.details) == assigned_paths

        set_card_deck(
            parent=self.mw, card_ids=note.card_ids(), deck_id=destination
        ).run_in_background()
        wait_for_totals(0, 1, "counts after native card move")
        remove_notes(parent=self.mw, note_ids=[note.id]).run_in_background()
        wait_for_totals(0, 0, "counts after native card deletion")
        undo(parent=self.mw)
        wait_for_totals(0, 1, "counts after native deletion Undo")
        undo(parent=self.mw)
        wait_for_totals(1, 0, "counts after native move Undo")
        undo(parent=self.mw)
        wait_for_totals(0, 0, "counts after native addition Undo")
        self.dialog.close()

    def operation_bursts(self):
        from anki_deck_preset_manager import browser

        col = self.mw.col
        deck = add_deck(col, "Burst Before", DEFAULT_DECK_CONF_ID)
        self.open_inventory(count=len(col.decks.all_config()), layout="flat")
        self.choose_preset("Default")
        cards_before = self.preset_card_counts()["Default"]
        captured = Event()
        release = Event()
        read_browser_snapshot = browser.read_browser_snapshot
        snapshots = []

        def record_snapshot(collection):
            snapshot = read_browser_snapshot(collection)
            snapshots.append(snapshot)
            if len(snapshots) == 2:
                captured.set()
                assert release.wait(8)
            return snapshot

        with patch.object(browser, "read_browser_snapshot", record_snapshot):
            gui_hooks.operation_did_execute(OpChanges(note=True), None)
            QTest.qWait(100)
            assert not snapshots
            for changes in (OpChanges(card=True), OpChanges(deck_config=True), OpChanges(deck=True)):
                gui_hooks.operation_did_execute(changes, None)
            wait_until(lambda: snapshots and self.options_button().isEnabled(), "first burst read")
            QTest.qWait(100)
            assert len(snapshots) == 1

            try:
                gui_hooks.operation_did_execute(OpChanges(deck=True), None)
                wait_until(captured.is_set, "held background snapshot")
                # Its database read has finished. Apply both changes while the
                # captured snapshot is held so it cannot include either one.
                changes = col.decks.rename(deck, "Burst After")
                gui_hooks.operation_did_execute(changes, None)
                note = basic_note(col, "Card from burst refresh")
                changes = col.add_note(note, deck).changes
                assert changes.card
                gui_hooks.operation_did_execute(changes, None)
            finally:
                release.set()
            wait_until(lambda: "Burst After" in text_rows(self.details), "newest deck name")
            QTest.qWait(100)
            assert len(snapshots) == 3
            assert "Burst Before" not in text_rows(self.details)
            assert self.preset_card_counts()["Default"] == cards_before + 1
        self.dialog.close()
        col.decks.remove([deck])

    def rollover(self):
        self.open_inventory(count=len(self.mw.col.decks.all_config()), layout="flat")
        phrases = "Trips::Phrases"
        french = "Languages::French"
        self.choose_preset("Travel Review")
        assert self.new_limit(phrases) == "0 · Today only"
        self.choose_preset("Language Review")
        assert self.new_limit(french) == "5 · Today only\n15 · This deck (resumes next study day)"
        col = self.mw.col
        # The data tests advance Anki's day. Here make the saved value stale
        # directly to exercise the Desktop rollover notification and refresh.
        for path in (french, phrases):
            deck = col.decks.get_legacy(col.decks.id_for_name(path))
            deck["newLimitToday"]["today"] = col.sched.today - 1
            col.decks.update_dict(deck)
        gui_hooks.day_did_change()
        wait_until(
            lambda: self.new_limit(french) == "15 · This deck",
            "the opened inventory to restore the persistent limit",
        )
        self.choose_preset("Travel Review")
        assert self.new_limit(phrases) == "29 · Preset"
        self.dialog.close()

    def rollover_timer(self):
        from anki_deck_preset_manager import browser

        col = self.mw.col
        path = "Fallback Timer Deck"
        did = add_deck(
            col, path, DEFAULT_DECK_CONF_ID, newLimit=15,
            newLimitToday={"limit": 5, "today": col.sched.today},
        )
        read_browser_snapshot = browser.read_browser_snapshot
        first_read = True

        def short_first_cutoff(collection):
            nonlocal first_read
            snapshot = read_browser_snapshot(collection)
            if first_read:
                first_read = False
                # Allow time to inspect the first snapshot and age the saved override.
                return replace(
                    snapshot, inventory=replace(snapshot.inventory, day_cutoff=ceil(time.time()) + 2)
                )
            return snapshot

        with (
            patch.object(browser, "read_browser_snapshot", short_first_cutoff),
            patch.object(gui_hooks, "day_did_change", lambda: None),
        ):
            self.open_inventory(count=len(col.decks.all_config()), layout="flat")
            self.choose_preset("Default")
            assert self.new_limit(path) == "5 · Today only\n15 · This deck (resumes next study day)"

            # Make the saved day differ from Anki's current day without clearing its value.
            deck = col.decks.get_legacy(did)
            deck["newLimitToday"]["today"] = col.sched.today - 1
            col.decks.update_dict(deck)
            assert self.new_limit(path) == "5 · Today only\n15 · This deck (resumes next study day)"

            wait_until(
                lambda: self.new_limit(path) == "15 · This deck",
                "the fallback timer to clear today's limit and keep the deck limit",
            )
            assert self.dialog.isVisible()
            self.dialog.close()
        col.decks.remove([did])

    # Bind the feature scenarios to the same context as the other CLI checks.
    source_picker_layout = desktop_aggregate.source_picker_layout
    source_picker = desktop_aggregate.source_picker
    source_fit = desktop_aggregate.source_fit
    source_new_deck = desktop_aggregate.source_new_deck
    saved_source_groups = desktop_aggregate.saved_source_groups
    source_groups_after_restart = desktop_aggregate.source_groups_after_restart

    def removal_action(self):
        return self.tool_action("Remove Unused Presets")

    def click_removal_menu(self):
        tools = self.mw.form.menuTools
        tools.popup(self.mw.mapToGlobal(self.mw.rect().center()))
        wait_until(tools.isVisible, "Anki Tools menu")
        QTest.mouseMove(tools, tools.actionGeometry(self.action).center())
        submenu = self.action.menu()
        wait_until(submenu.isVisible, "Deck Preset Manager submenu")
        action = self.removal_action()
        QTest.mouseClick(submenu, Qt.MouseButton.LeftButton, pos=submenu.actionGeometry(action).center())

    def removal_preview(self, *, after=None):
        preview = self.wait_for_window("Remove Unused Presets", after=after)
        items = preview.findChild(QListWidget)
        assert items is not None
        rows = {items.item(i).text(): items.item(i) for i in range(items.count())}
        box = preview.findChild(QDialogButtonBox)
        cancel = box.button(QDialogButtonBox.StandardButton.Cancel)
        remove = next(button for button in box.buttons() if button is not cancel)
        return preview, rows, cancel, remove

    def bulk_remove(self):
        from anki_deck_preset_manager import browser

        col = self.mw.col
        decks = col.decks
        first = decks.add_config_returning_id("alpha Removal")
        second = decks.add_config_returning_id("Zulu Removal")
        before = {config["id"] for config in decks.all_config()}
        self.open_inventory(count=len(before))
        search = self.dialog.findChild(QLineEdit)
        action = self.removal_action()
        search.setText("missing search result")
        assert text_rows(self.presets) == []
        assert action.isVisible() and action.isEnabled()
        search.setText("FRENCH::VOCAB")
        self.choose_preset("Language Review")
        assert action.isVisible() and action.isEnabled()
        release = Event()
        read_browser_snapshot = browser.read_browser_snapshot

        def hold_snapshot(collection):
            assert release.wait(8)
            return read_browser_snapshot(collection)

        with patch.object(browser, "read_browser_snapshot", hold_snapshot):
            try:
                gui_hooks.operation_did_execute(OpChanges(deck_config=True), None)
                wait_until(lambda: not action.isEnabled(), "removal disabled during refresh")
            finally:
                release.set()
            wait_until(action.isEnabled, "removal enabled after refresh")

        self.click_removal_menu()
        preview, rows, cancel, remove = self.removal_preview()
        assert not action.isEnabled()
        assert list(rows) == ["alpha Removal", "Unassigned", "Zulu Removal"]
        assert all(item.checkState() == Qt.CheckState.Checked for item in rows.values())
        assert cancel.isDefault()
        labels = " ".join(label.text().lower() for label in preview.findChildren(QLabel))
        assert "full sync" in labels and "profile" in labels
        assert remove.isEnabled() and remove.text() == "Remove 3 Presets"
        for name in ("alpha Removal", "Unassigned"):
            rows[name].setCheckState(Qt.CheckState.Unchecked)
        assert remove.isEnabled() and remove.text() == "Remove 1 Preset"
        rows["Zulu Removal"].setCheckState(Qt.CheckState.Unchecked)
        assert not remove.isEnabled()
        cancel.click()
        assert not preview.isVisible()
        assert action.isEnabled()
        assert {config["id"] for config in decks.all_config()} == before

        action.trigger()
        preview, *_ = self.removal_preview()
        QTest.keyClick(preview, Qt.Key.Key_Return)
        assert not preview.isVisible()
        assert action.isEnabled()
        assert {config["id"] for config in decks.all_config()} == before

        action.trigger()
        preview, *_ = self.removal_preview()
        preview.close()
        assert {config["id"] for config in decks.all_config()} == before

        action.trigger()
        _, rows, _, remove = self.removal_preview()
        rows["Unassigned"].setCheckState(Qt.CheckState.Unchecked)
        remove.click()
        assert not action.isEnabled()
        wait_until(
            lambda: any(label.text() == "Removed 2 presets."
                        for label in self.dialog.findChildren(QLabel)) and action.isEnabled(),
            "removal feedback and refresh",
        )
        assert search.text() == "FRENCH::VOCAB"
        assert text_rows(self.presets) == ["Language Review"]
        assert self.presets.selectedItems()[0].text() == "Language Review"
        assert {config["id"] for config in decks.all_config()} == before - {first, second}

        search.clear()
        undo(parent=self.mw)
        wait_until(
            lambda: text_rows(self.presets) == [
                "alpha Removal", "Default", "Language Review", "Travel Review", "Unassigned", "Zulu Removal",
            ],
            "both presets restored by one Undo",
        )
        redo(parent=self.mw)
        wait_until(
            lambda: text_rows(self.presets) == ["Default", "Language Review", "Travel Review", "Unassigned"],
            "both presets removed by one Redo",
        )
        self.dialog.close()

    def bulk_remove_stale(self):
        from anki_deck_preset_manager import removal_dialog

        col = self.mw.col
        decks = col.decks
        kept = decks.add_config_returning_id("Stale Keep")
        renamed = decks.add_config_returning_id("Stale Original")
        unchanged = decks.add_config_returning_id("Stale Unchanged")
        self.open_inventory(count=len(decks.all_config()))
        action = self.removal_action()
        action.trigger()
        preview, rows, _, remove = self.removal_preview()
        for name in ("Unassigned", "Stale Keep"):
            rows[name].setCheckState(Qt.CheckState.Unchecked)
        config = decks.get_config(renamed)
        config["name"] = "Stale Renamed"
        decks.update_config(config)
        new = decks.add_config_returning_id("Stale New")
        before = {config["id"] for config in decks.all_config()}

        remove.click()
        preview, rows, cancel, remove = self.removal_preview(after=preview)
        assert any("review" in label.text().lower() for label in preview.findChildren(QLabel))
        assert list(rows) == ["Stale Keep", "Stale New", "Stale Renamed", "Stale Unchanged", "Unassigned"]
        assert [name for name, item in rows.items() if item.checkState() == Qt.CheckState.Checked] == [
            "Stale Unchanged",
        ]
        assert cancel.isDefault() and remove.text() == "Remove 1 Preset"
        assert {config["id"] for config in decks.all_config()} == before

        remove.click()
        wait_until(
            lambda: "Stale Unchanged" not in text_rows(self.presets) and action.isEnabled(),
            "removal after confirming the refreshed preview",
        )
        assert {config["id"] for config in decks.all_config()} == before - {unchanged}
        undo(parent=self.mw)
        wait_until(lambda: "Stale Unchanged" in text_rows(self.presets), "undo refreshed removal")

        action.trigger()
        _, _, _, remove = self.removal_preview()
        with patch.object(removal_dialog, "remove_unused_presets", side_effect=RuntimeError("Injected removal error")):
            remove.click()
            wait_until(
                lambda: any("Unable to remove" in label.text() for label in self.dialog.findChildren(QLabel))
                and action.isEnabled(),
                "removal error and refreshed inventory",
            )
        assert {config["id"] for config in decks.all_config()} == before

        search = self.dialog.findChild(QLineEdit)
        search.setText("Stale Keep")
        action.trigger()
        _, _, _, remove = self.removal_preview()
        remove.click()
        wait_until(
            lambda: not action.isEnabled() and text_rows(self.presets) == [],
            "no remaining eligible presets",
        )
        assert action.isVisible()
        assert not {kept, renamed, unchanged, new}.intersection(config["id"] for config in decks.all_config())
        # Restore the fixture and remove this check's extra presets.
        undo(parent=self.mw)
        wait_until(
            lambda: action.isEnabled() and text_rows(self.presets) == ["Stale Keep"],
            "restore the fixture temporarily after Undo",
        )
        redo(parent=self.mw)
        wait_until(
            lambda: not action.isEnabled() and text_rows(self.presets) == [],
            "remove the restored presets again after Redo",
        )
        assert action.isVisible() and search.text() == "Stale Keep"
        undo(parent=self.mw)
        wait_until(action.isEnabled, "restore the fixture")
        self.dialog.close()
        for preset_id in (kept, renamed, unchanged, new):
            decks.remove_config(preset_id)

    def bulk_remove_legacy(self):
        col = self.mw.col
        decks = col.decks
        original = decks.all_config()
        for config in decks.all_config():
            if config["name"] != "Unassigned":
                config["fsrsParams5"] = [1.0] * 19
                if config["id"] == DEFAULT_DECK_CONF_ID:
                    config["name"] = "<b>Built-in</b>"
                decks.update_config(config)
        clean = decks.add_config_returning_id("Clean retained candidate")

        def configs():
            return {config["id"]: config for config in decks.all_config()}

        before = configs()
        self.open_inventory(count=len(before))
        action = self.removal_action()
        action.trigger()
        preview, rows, cancel, remove = self.removal_preview()

        def check_notice(window):
            notice = next(label for label in window.findChildren(QLabel) if "<b>Built-in</b>" in label.text())
            assert notice.isVisible() and notice.textFormat() == Qt.TextFormat.PlainText
            assert "same weights" in notice.text() and "review scheduling" in notice.text().lower()
            assert "Undo also reverses this format update" in notice.text()
            return notice

        notice = check_notice(preview)
        assert any("Undo" in label.text() for label in preview.findChildren(QLabel))
        rows["Clean retained candidate"].setCheckState(Qt.CheckState.Unchecked)
        assert not notice.isVisible()
        rows["Clean retained candidate"].setCheckState(Qt.CheckState.Checked)
        assert notice.isVisible() and cancel.isDefault()
        cancel.click()
        assert configs() == before

        action.trigger()
        preview, _, _, remove = self.removal_preview()
        changed = decks.get_config(DEFAULT_DECK_CONF_ID)
        changed["fsrsParams5"] = [2.0] * 19
        decks.update_config(changed)
        before = configs()
        remove.click()
        refreshed, _, cancel, remove = self.removal_preview(after=preview)
        check_notice(refreshed)
        assert cancel.isDefault() and configs() == before
        remove.click()
        wait_until(lambda: clean not in configs(), "legacy removal confirmation")
        wait_until(lambda: not action.isEnabled(), "legacy removal inventory refresh")
        assert decks.get_config(DEFAULT_DECK_CONF_ID)["fsrsParams6"] == [2.0] * 19
        undo(parent=self.mw)
        wait_until(lambda: clean in configs(), "legacy removal undo")
        wait_until(action.isEnabled, "legacy inventory restored")
        assert configs() == before
        self.dialog.close()
        decks.remove_config(clean)
        for config in original:
            decks.update_config(config)

    def rename_action(self):
        return self.tool_action("Rename Presets from Deck Names")

    def rename_preview(self, after=None):
        preview = self.wait_for_window("Rename Presets from Deck Names", after=after)
        table = preview.findChild(QTableWidget)
        box = preview.findChild(QDialogButtonBox)
        cancel = box.button(QDialogButtonBox.StandardButton.Cancel)
        apply = next(button for button in box.buttons() if button is not cancel)
        rows = {
            table.item(row, 0).text(): tuple(table.cellWidget(row, col) for col in (1, 2, 3))
            for row in range(table.rowCount())
        }
        return preview, rows, cancel, apply

    def bulk_rename(self):
        col = self.mw.col
        decks = col.decks
        names = lambda: {config["id"]: config["name"] for config in decks.all_config()}
        by_name = {name: preset for preset, name in names().items()}
        language = by_name["Language Review"]
        travel = by_name["Travel Review"]
        recent = add_deck(col, "Recent::Trips", travel)
        skip_preset = decks.add_config_returning_id("Skip preset")
        skip_deck = add_deck(col, "Skip deck", skip_preset)
        unchanged = decks.add_config_returning_id("Unchanged")
        unchanged_deck = add_deck(col, "Unchanged", unchanged)
        unresolved = decks.add_config_returning_id("Unresolved")
        unresolved_decks = [
            add_deck(col, path, unresolved) for path in ("Unresolved One", "Unresolved Two")
        ]
        before = names()
        self.open_inventory(count=len(before))
        search = self.dialog.findChild(QLineEdit)
        search.setText("Unassigned")
        assert text_rows(self.presets) == ["Unassigned"]
        wait_until(self.rename_action().isEnabled, "the rename action")
        self.rename_action().trigger()
        _, rows, cancel, apply = self.rename_preview()
        assert set(rows) == {"Language Review", "Travel Review", "Skip preset", "Unresolved"}
        assert rows["Language Review"][1].text() == "Languages::French"
        source, proposed, _ = rows["Travel Review"]
        assert [source.itemText(index) for index in range(1, source.count())] == ["Recent::Trips", "Trips"]
        assert not proposed.isEnabled()
        cancel.click()
        assert names() == before

        wait_until(self.rename_action().isEnabled, "the rename action")
        self.rename_action().trigger()
        _, rows, _, apply = self.rename_preview()
        source, proposed, _ = rows["Travel Review"]
        source.setCurrentText("Recent::Trips")
        assert proposed.isEnabled() and proposed.text() == "Recent::Trips"
        proposed.setText("unassigned")
        assert not apply.isEnabled()
        proposed.setText("Trip Study")
        rows["Language Review"][1].setText(" ")
        assert not apply.isEnabled()
        rows["Language Review"][1].setText("French Study")
        rows["Skip preset"][2].setChecked(False)
        assert apply.isEnabled() and apply.text() == "Rename 2 Presets"
        apply.click()
        after = before | {language: "French Study", travel: "Trip Study"}
        wait_until(lambda: names() == after, "the two renamed presets")
        search.clear()
        wait_until(lambda: "French Study" in text_rows(self.presets), "the refreshed inventory")
        undo(parent=self.mw)
        wait_until(lambda: names() == before and "Language Review" in text_rows(self.presets), "rename Undo")
        redo(parent=self.mw)
        wait_until(lambda: names() == after and "Trip Study" in text_rows(self.presets), "rename Redo")
        undo(parent=self.mw)
        wait_until(lambda: names() == before and "Language Review" in text_rows(self.presets), "fixture restoration")

        wait_until(self.rename_action().isEnabled, "the rename action")
        self.rename_action().trigger()
        preview, rows, _, apply = self.rename_preview()
        rows["Skip preset"][2].setChecked(False)
        rows["Travel Review"][0].setCurrentText("Trips")
        decks.rename(recent, "Recent::Updated Trips")
        apply.click()
        _, rows, _, apply = self.rename_preview(after=preview)
        assert names() == before
        assert rows["Travel Review"][0].findText("Recent::Updated Trips") >= 0
        assert not rows["Travel Review"][2].isChecked()
        assert not rows["Skip preset"][2].isChecked()
        assert apply.isEnabled() and apply.text() == "Rename 1 Preset"
        apply.click()
        wait_until(lambda: names().get(language) == "Languages::French", "rename after renewed confirmation")
        assert names().get(travel) == before[travel]
        undo(parent=self.mw)
        wait_until(lambda: names() == before and "Language Review" in text_rows(self.presets), "stale fixture restoration")

        wait_until(self.rename_action().isEnabled, "the rename action")
        self.rename_action().trigger()
        preview, _, _, _ = self.rename_preview()
        closed = []
        preview.finished.connect(closed.append)
        gui_hooks.collection_will_temporarily_close(col)
        assert closed and names() == before
        gui_hooks.collection_did_temporarily_close(col)
        recent_parent = decks.id_for_name("Recent")
        decks.remove([recent_parent, skip_deck, unchanged_deck, *unresolved_decks])
        for preset in (skip_preset, unchanged, unresolved):
            decks.remove_config(preset)

    def rename_matching_names(self):
        decks = self.mw.col.decks
        language = decks.config_dict_for_deck_id(decks.id_for_name("Languages::French"))
        travel = decks.config_dict_for_deck_id(decks.id_for_name("Trips"))
        self.open_inventory()
        action = self.rename_action()
        action.trigger()
        preview, rows, _, apply = self.rename_preview()
        rows["Language Review"][1].setText("French Study")
        assert apply.isEnabled() and apply.text() == "Rename 2 Presets"
        decks.update_config(travel | {"name": "Trips"})
        apply.click()

        refreshed, rows, _, apply = self.rename_preview(after=preview)
        assert set(rows) == {"Language Review"}
        assert rows["Language Review"][1].text() == "French Study"
        assert apply.isEnabled() and apply.text() == "Rename 1 Preset"
        assert any("Review the updated preview" in label.text() for label in refreshed.findChildren(QLabel))
        assert decks.get_config(language["id"])["name"] == "Language Review"
        assert decks.get_config(travel["id"])["name"] == "Trips"

        decks.update_config(language | {"name": "Languages::French"})
        apply.click()

        def no_eligible_presets():
            return not action.isEnabled() and any(
                label.isVisible() and label.text() == "No presets are eligible to rename."
                for label in self.dialog.findChildren(QLabel)
            )

        wait_until(no_eligible_presets, "the manager's no-eligible message after stale confirmation")
        assert decks.get_config(language["id"])["name"] == "Languages::French"
        assert decks.get_config(travel["id"])["name"] == "Trips"

        decks.update_config(language)
        decks.update_config(travel)
        gui_hooks.operation_did_execute(OpChanges(deck_config=True), None)
        self.dialog.close()

    @staticmethod
    def eval_web(web, script):
        values = []
        web.page().runJavaScript(script, values.append)
        wait_until(lambda: values, "webview JavaScript")
        return values[0]

    @staticmethod
    def forecast_control(dialog, cls, name):
        return next(widget for widget in dialog.findChildren(cls)
                    if widget.accessibleName() == name)

    def forecast_preset_controls(self, dialog):
        return (
            self.forecast_control(dialog, QListWidget, "Presets"),
            self.forecast_control(dialog, QPushButton, "All presets"),
            self.forecast_control(dialog, QLabel, "Preset selection summary"),
        )

    @staticmethod
    def forecast_preset_entries(presets):
        return {presets.item(row).data(Qt.ItemDataRole.UserRole): presets.item(row)
                for row in range(presets.count())}

    @staticmethod
    def toggle_forecast_preset(presets, item):
        presets.setCurrentItem(item)
        presets.setFocus()
        QTest.keyClick(presets, Qt.Key.Key_Space)

    def open_forecast(self, *, with_browser=True):
        if with_browser:
            self.open_inventory(count=len(self.mw.col.decks.all_config()))
        self.tool_action("Predicted Daily Load").trigger()
        return self.wait_for_window("Predicted Daily Load")

    @staticmethod
    def forecast_ranges(dialog):
        return {button.text(): button for button in dialog.findChildren(QRadioButton)}

    def forecast_presented(self, web):
        return self.eval_web(web, 'document.documentElement.hasAttribute("data-forecast-presented")')

    def first_day_introductions(self, web, *, selected=False):
        self.eval_web(web, """(() => {
            const first = document.querySelector("[data-forecast-chart] g.hover-columns rect");
            first.dispatchEvent(new PointerEvent("pointerleave", {bubbles: true}));
            first.dispatchEvent(new PointerEvent("pointermove", {bubbles: true}));
        })()""")
        return int(self.forecast_detail(web).splitlines()[2 if selected else 1].split(" · ")[1].split()[0])

    def forecast_detail(self, web):
        return self.eval_web(web, """(() => {
            const detail = document.querySelector("[data-forecast-chart] .forecast-detail");
            return detail && !detail.hidden && getComputedStyle(detail).visibility === "visible"
                ? detail.textContent : "";
        })()""")

    def open_new_card_timeline(self):
        self.tool_action("New Card Timeline").trigger()
        return self.wait_for_window("New Card Timeline")

    new_cards_admitted = desktop_admissions.new_cards_admitted

    forecast_new_card_timeline = desktop_timeline.forecast_new_card_timeline

    new_card_timeline_window_controls = desktop_timeline.new_card_timeline_window_controls

    forecast_chart = desktop_forecast_rendering.forecast_chart

    forecast_trends = desktop_forecast_rendering.forecast_trends

    def forecast_loading(self):
        from anki_deck_preset_manager import forecast_dialog

        self.mw.col.set_config("fsrs", True)
        from anki_deck_preset_manager.forecast_chart import ForecastChart

        col = self.mw.col
        first = col.decks.add_config_returning_id("Pending preset A")
        second = col.decks.add_config_returning_id("Pending preset B")
        selections = []
        note = col.new_note(col.models.by_name("Basic"))
        note["Front"] = "A card outside the two pending presets"
        col.add_note(note, DEFAULT_DECK_ID)

        read_started, release_read = Event(), Event()
        project_started, release_project = Event(), Event()
        read_inputs = forecast_dialog.read_forecast_inputs
        project_view = forecast_dialog.project_view
        deliver_command = ForecastChart._chart_command
        acks = []
        paint_acks = []
        hold_paint = Event()
        failure = Event()
        read_failure = Event()

        def hold_read(col):
            read_started.set()
            assert release_read.wait(8), "release the collection read"
            if read_failure.is_set():
                raise RuntimeError("test capture failure")
            return read_inputs(col)

        def hold_projection(*args, **kwargs):
            should_fail = failure.is_set()
            selections.append(kwargs.get("preset_ids"))
            project_started.set()
            assert release_project.wait(8), "release the projection"
            if should_fail:
                raise RuntimeError("test projection failure")
            _, horizon, _, rate = args
            if rate >= 3:
                days = ((1, rate, 0),) * rate + ((1, 0, 0),) * (horizon - rate)
                return forecast_dialog.ForecastSeries(days, (1,) * horizon)
            return project_view(*args, **kwargs)

        def hold_ack(chart, command):
            if command.startswith("forecast-ready:"):
                acks.append((chart, command))
            elif hold_paint.is_set() and command.startswith("forecast-presented:"):
                paint_acks.append((chart, command))
            else:
                deliver_command(chart, command)

        try:
            with (patch.object(forecast_dialog, "read_forecast_inputs", hold_read),
                  patch.object(forecast_dialog, "project_view", hold_projection),
                  patch.object(ForecastChart, "_chart_command", hold_ack)):
                dialog = self.open_forecast()
                status = self.forecast_control(dialog, QLabel, "Predicted Daily Load status")
                ranges = self.forecast_ranges(dialog)
                web = dialog.findChild(StatsWebView)
                rate = self.forecast_control(dialog, QSpinBox, "Introductions per day")

                def present():
                    return not status.text() and self.forecast_presented(web)

                def loading():
                    assert status.isVisible() and status.text().startswith("Loading")
                    assert not self.forecast_detail(web)

                def pixels():
                    bounds = web.geometry()
                    return dialog.screen().grabWindow(
                        int(dialog.winId()), bounds.x(), bounds.y(), bounds.width(), bounds.height(),
                    ).toImage()

                def settled_pixels(previous=None):
                    reference = None
                    stable_since = 0.0

                    def painted():
                        nonlocal reference, stable_since
                        image = pixels()
                        now = time.monotonic()
                        if image != reference:
                            reference, stable_since = image, now
                        elif image != previous and now - stable_since >= .15:
                            return image

                    return wait_until(painted, "a settled reference image after publication")

                def inspect():
                    self.eval_web(web, """(() => {
                        const svg = document.querySelector("[data-forecast-chart] svg");
                        svg.dispatchEvent(new KeyboardEvent("keydown", {key: "Home", bubbles: true}));
                        svg.querySelector("g.hover-columns rect")
                            .dispatchEvent(new PointerEvent("pointermove", {bubbles: true}));
                    })()""")

                loading()
                wait_until(read_started.is_set, "the held collection read")
                loading()
                release_read.set()
                wait_until(project_started.is_set, "the held projection")
                loading()
                release_project.set()
                old_chart, old_ack = wait_until(lambda: acks and acks.pop(0), "the initial native ACK")
                loading()
                assert not self.eval_web(
                    old_chart, 'document.documentElement.hasAttribute("data-forecast-presented")',
                )

                ranges["3 months"].click()
                deliver_command(old_chart, old_ack)
                loading()
                chart, ack = wait_until(lambda: acks and acks.pop(0), "the latest native ACK")
                loading()
                deliver_command(chart, ack)
                wait_until(present, "a current native render")

                dialog.refresh()  # The new snapshot produces the same chart.
                loading()
                wait_until(present, "identical results")
                assert not acks

                presets, all_presets, _ = self.forecast_preset_controls(dialog)
                entries = self.forecast_preset_entries(presets)
                for pid, item in entries.items():
                    if pid not in (first, second):
                        self.toggle_forecast_preset(presets, item)
                def unused_presented():
                    if acks:
                        deliver_command(*acks.pop(0))
                    return present()

                wait_until(unused_presented, "the unused presets' zero-load series")
                project_started.clear()
                release_project.clear()
                self.toggle_forecast_preset(presets, entries[second])
                wait_until(project_started.is_set, "the held single-preset projection")
                assert selections[-1] == frozenset((first,))
                self.toggle_forecast_preset(presets, entries[second])
                self.toggle_forecast_preset(presets, entries[first])
                self.toggle_forecast_preset(presets, entries[second])
                assert status.text().startswith("Loading")
                wait_until(lambda: not self.forecast_presented(web), "cleared chart during the held projection")
                release_project.set()
                all_presets.click()
                chart, stale_selection_ack = wait_until(lambda: acks and acks.pop(0), "the all-preset native ACK")
                for item in entries.values():
                    self.toggle_forecast_preset(presets, item)
                deliver_command(chart, stale_selection_ack)
                assert status.text().startswith("Loading")
                assert not self.forecast_presented(web) and not self.forecast_detail(web)
                all_presets.click()
                wait_until(present, "the latest all-preset result after a superseded render")
                assert selections[-1] is None

                self.forecast_control(dialog, QComboBox, "New-card policy").setCurrentText("Custom rate for a deck")
                rate.setValue(3)
                chart, ack = wait_until(lambda: acks and acks.pop(0), "the initial rate fixture")
                deliver_command(chart, ack)
                wait_until(present, "the complete initial rate fixture")
                old_pixels = settled_pixels()
                inspect()
                assert "3 introductions" in self.forecast_detail(web)
                wait_until(lambda: pixels() != old_pixels, "the painted old tooltip")

                project_started.clear()
                release_project.clear()
                rate.setValue(4)
                wait_until(project_started.is_set, "the held rate-only projection")
                loading()
                inspect()
                loading()
                assert pixels() == old_pixels, "The old chart should still be painted during projection."
                release_project.set()
                chart, superseded_ack = wait_until(lambda: acks and acks.pop(0), "the superseded rate ACK")
                loading()
                assert pixels() == old_pixels, "A drawn result must wait for its current acknowledgment."

                rate.setFocus()
                rate.lineEdit().selectAll()
                QTest.keyClicks(rate.lineEdit(), "5")
                deliver_command(chart, superseded_ack)
                QTest.qWait(250)
                loading()
                assert not acks and pixels() == old_pixels, "Typing must keep the old chart while the rate settles."
                chart, ack = wait_until(lambda: acks and acks.pop(0), "the final rate ACK")
                loading()
                assert pixels() == old_pixels, "The superseded ACK must leave the complete preview in place."
                deliver_command(chart, ack)
                wait_until(present, "only the final rate should be presented")
                final_pixels = settled_pixels(old_pixels)
                inspect()
                assert "5 introductions" in self.forecast_detail(web)

                rate.setValue(6)
                chart, almost_presented = wait_until(lambda: acks and acks.pop(0), "the next drawn rate")
                deliver_command(chart, almost_presented)
                rate.setValue(7)
                chart, ack = wait_until(lambda: acks and acks.pop(0), "a rate requested before the preceding paint")
                loading()
                assert pixels() == final_pixels, "A drawn chart superseded before paint must never be presented."
                deliver_command(chart, ack)
                wait_until(present, "the rate requested before the preceding paint")
                final_pixels = settled_pixels(final_pixels)

                rate.setValue(8)
                chart, expired_ack = wait_until(lambda: acks and acks.pop(0), "the superseded render to expire")
                rate.setValue(9)
                chart._not_ready()
                deliver_command(chart, expired_ack)
                chart, ack = wait_until(lambda: acks and acks.pop(0), "the latest rate ACK after reload")
                loading()
                assert pixels() == final_pixels, "A renderer restart must keep the complete preview."
                deliver_command(chart, ack)
                wait_until(present, "the latest rate after renderer reload")
                final_pixels = settled_pixels(final_pixels)
                inspect()
                assert "9 introductions" in self.forecast_detail(web)

                rate.setValue(10)
                chart, ack = wait_until(lambda: acks and acks.pop(0), "the render whose paint confirmation will time out")
                hold_paint.set()
                deliver_command(chart, ack)
                chart, expired_paint = wait_until(lambda: paint_acks and paint_acks.pop(0),
                                                  "the held paint confirmation")
                loading()
                assert pixels() == final_pixels
                chart._not_ready()
                deliver_command(chart, expired_paint)
                assert "Unable to draw" in status.text() and pixels() == final_pixels
                hold_paint.clear()

                error_message = status.text()
                project_started.clear()
                rate.setFocus()
                rate.lineEdit().selectAll()
                QTest.keyClick(rate.lineEdit(), Qt.Key.Key_Backspace)
                QTest.keyClick(rate.lineEdit(), Qt.Key.Key_Return)
                QTest.qWait(180)
                assert status.text() == error_message and not project_started.is_set()

                rate.setValue(11)
                chart, ack = wait_until(lambda: acks and acks.pop(0), "the render after a paint timeout")
                deliver_command(chart, ack)
                wait_until(present, "successful retry after a paint timeout")
                final_pixels = settled_pixels(final_pixels)

                rate.setValue(12)
                chart, interrupted_ack = wait_until(lambda: acks and acks.pop(0), "the interrupted rate ACK")
                assert pixels() == final_pixels
                ranges["1 month"].click()
                deliver_command(chart, interrupted_ack)
                chart, ack = wait_until(lambda: acks and acks.pop(0), "the changed range ACK")
                loading()
                assert not self.forecast_presented(web)
                wait_until(lambda: pixels() != final_pixels, "a changed range must clear the rate-only preview")
                deliver_command(chart, ack)
                wait_until(present, "the changed range and final rate")
                inspect()
                assert "12 introductions" in self.forecast_detail(web)

                ranges["3 months"].click()
                chart, ack = wait_until(lambda: acks and acks.pop(0), "the restored test range ACK")
                deliver_command(chart, ack)
                wait_until(present, "the restored test range")

                ranges["1 month"].click()
                chart, expired_ack = wait_until(lambda: acks and acks.pop(0), "a render to expire")
                release_project.clear()
                project_started.clear()
                ranges["3 months"].click()
                wait_until(project_started.is_set, "the newer held projection")
                chart._not_ready()
                deliver_command(chart, expired_ack)
                loading()
                release_project.set()
                chart, ack = wait_until(lambda: acks and acks.pop(0), "post-timeout native ACK")
                loading()
                deliver_command(chart, ack)
                wait_until(present, "a current native render")

                release_project.clear()
                project_started.clear()
                failure.set()
                ranges["1 month"].click()
                wait_until(project_started.is_set, "the stale projection that will fail")
                ranges["3 months"].click()
                failure.clear()
                release_project.set()
                wait_until(present, "the identical result after a stale error")
                assert not acks

                ranges["1 month"].click()
                chart, expired_ack = wait_until(lambda: acks and acks.pop(0), "the current render timeout")
                chart._not_ready()
                deliver_command(chart, expired_ack)
                assert "Unable to draw" in status.text() and not self.forecast_detail(web)

                failure.set()
                ranges["3 months"].click()
                wait_until(lambda: "test projection failure" in status.text(), "current projection error")
                failure.clear()
                ranges["1 month"].click()
                chart, ack = wait_until(lambda: acks and acks.pop(0), "the retried native ACK")
                loading()
                deliver_command(chart, ack)
                wait_until(present, "a current native render")

                ranges["3 months"].click()
                chart, old_ack = wait_until(lambda: acks and acks.pop(0), "an ACK to deliver after close")
                dialog.close()
                deliver_command(chart, old_ack)
                read_failure.set()
                reopened = self.open_forecast()
                reopened_status = self.forecast_control(reopened, QLabel, "Predicted Daily Load status")
                reopened_web = reopened.findChild(StatsWebView)
                wait_until(lambda: "test capture failure" in reopened_status.text(), "the current capture error")
                assert not self.forecast_presented(reopened_web)
                read_failure.clear()
                reopened.refresh()
                chart, ack = wait_until(lambda: acks and acks.pop(0), "the reopened native ACK")
                assert reopened_status.text().startswith("Loading")
                deliver_command(chart, ack)
                wait_until(lambda: not reopened_status.text() and self.forecast_presented(reopened_web),
                           "the reopened forecast to present")
                reopened.close()
        finally:
            release_read.set()
            release_project.set()
        col.remove_notes([note.id])
        col.decks.remove_config(first)
        col.decks.remove_config(second)

    def forecast_preset_search(self):
        original = self.mw.pm.name
        profile = "Forecast Preset Search Test"
        self.mw.pm.create(profile)
        self.switch_profile(profile)
        col = self.mw.col
        col.set_config("fsrs", True)
        language = col.decks.add_config_returning_id("Language Alpha")
        travel = col.decks.add_config_returning_id("Travel Alpha")
        for preset, count in ((language, 1), (travel, 2), (DEFAULT_DECK_CONF_ID, 4)):
            deck = add_deck(col, f"Deck {preset}", preset)
            for index in range(count):
                col.add_note(basic_note(col, f"Card {preset} {index}"), deck)

        dialog = self.open_forecast(with_browser=False)
        presets, all_presets, summary = self.forecast_preset_controls(dialog)
        status = self.forecast_control(dialog, QLabel, "Predicted Daily Load status")
        web = dialog.findChild(StatsWebView)

        def expect_count(count):
            wait_until(lambda: not status.text() and self.forecast_presented(web), "the filtered forecast")
            assert self.first_day_introductions(web, selected=True) == count

        expect_count(7)
        search = self.forecast_control(dialog, QLineEdit, "Search presets")
        select = self.forecast_control(dialog, QPushButton, "Select all")
        deselect = self.forecast_control(dialog, QPushButton, "Deselect all")
        splitter = dialog.findChild(QSplitter)
        assert splitter.orientation() == Qt.Orientation.Horizontal
        assert splitter.widget(0).isAncestorOf(presets) and splitter.widget(1) is web
        start = splitter.sizes()
        splitter.moveSplitter(start[0] + 45, 1)
        assert splitter.sizes()[0] > start[0] and splitter.sizes()[1] < start[1]
        splitter.moveSplitter(splitter.width(), 1)
        assert web.width() >= 360
        splitter.setSizes(start)

        entries = self.forecast_preset_entries(presets)
        search.setText("  aLpHa  ")
        search.setFocus()
        QTest.keyClick(search, Qt.Key.Key_Return)
        assert dialog.isVisible(), "Enter in the search field must keep the forecast open"
        assert {key for key, item in entries.items() if not item.isHidden()} == {language, travel}
        deselect.click()
        expect_count(4)
        self.toggle_forecast_preset(presets, entries[language])
        expect_count(5)
        search.setText("Default")
        deselect.click()
        expect_count(1)
        search.setText("travel")
        select.click()
        expect_count(3)
        assert entries[DEFAULT_DECK_CONF_ID].checkState() == Qt.CheckState.Unchecked
        search.setText("Nothing matches this")
        assert all(item.isHidden() for item in entries.values())
        assert not select.isEnabled() and not deselect.isEnabled()
        expect_count(3)
        all_presets.click()
        assert summary.text() == "All presets selected"
        expect_count(7)
        dialog.close()
        self.switch_profile(original)

    def forecast_saved_groups(self):
        from anki_deck_preset_manager.source_groups import GROUPS_FILENAME, write_groups

        original = self.mw.pm.name
        profile = "Forecast Saved Groups Test"
        self.mw.pm.create(profile)
        self.switch_profile(profile)
        col = self.mw.col
        col.set_config("fsrs", True)
        member = col.decks.add_config_returning_id("Original group member")
        elsewhere = col.decks.add_config_returning_id("Other preset")
        missing_name = ("AdvancedMedicalTerminology" * 5)[:128]
        missing = col.decks.add_config_returning_id(missing_name)
        old_deck = add_deck(col, "Old group deck", member)
        current_deck = add_deck(col, "Current " + "very long deck name " * 8, elsewhere)
        orphan = add_deck(col, "Deck using a missing preset", 9_999_999)
        for deck, count in ((old_deck, 3), (current_deck, 5), (orphan, 2)):
            for index in range(count):
                col.add_note(basic_note(col, f"Card {deck} {index}"), deck)

        group_path = Path(self.mw.pm.profileFolder()) / GROUPS_FILENAME
        write_groups(group_path, {
            "All current presets": {
                DEFAULT_DECK_CONF_ID: "Default", elsewhere: "Other preset", member: "Original group member",
            },
            "Empty group": {},
            "Missing group": {missing: missing_name},
            "Study group": {member: "Original group member", missing: missing_name},
        })
        saved = group_path.read_bytes()
        config = col.decks.get_config(member)
        col.decks.update_config(config | {"name": "Renamed group member"})
        col.decks.remove_config(missing)

        dialog = self.open_forecast(with_browser=False)
        presets, all_presets, summary = self.forecast_preset_controls(dialog)
        groups = self.forecast_control(dialog, QComboBox, "Saved groups")
        search = self.forecast_control(dialog, QLineEdit, "Search presets")
        missing_notice = self.forecast_control(dialog, QPlainTextEdit, "Missing presets")
        status = self.forecast_control(dialog, QLabel, "Predicted Daily Load status")
        source = self.forecast_control(dialog, QComboBox, "Top-level deck")
        rate = self.forecast_control(dialog, QSpinBox, "Introductions per day")
        saved_rates = self.forecast_control(dialog, QCheckBox, "Use saved rates outside this deck tree")
        web = dialog.findChild(StatsWebView)

        def expect_count(count):
            wait_until(lambda: not status.text() and self.forecast_presented(web), "the saved-group forecast")
            assert self.first_day_introductions(web, selected=True) == count

        def checked():
            return {key for key, item in self.forecast_preset_entries(presets).items()
                    if item.checkState() == Qt.CheckState.Checked}

        expect_count(10)
        assert dialog.width() <= 900 and web.width() >= 525, (dialog.width(), web.width())
        policy = self.forecast_control(dialog, QComboBox, "New-card policy")
        assert policy.currentText() == "Saved rates across the collection" and not source.isVisible()
        search.setText("Other")
        self.forecast_control(dialog, QPushButton, "Deselect all").click()
        col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(old_deck), elsewhere)
        col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(current_deck), member)
        desktop_aggregate._apply_saved_group(groups, "Study group")
        assert search.text() == "" and checked() == {member}
        assert self.forecast_preset_entries(presets)[member].text() == "Renamed group member"
        assert missing_notice.toPlainText() == f"Missing presets: {missing_name}" and missing_notice.isVisible()
        expect_count(5)
        assert dialog.width() <= 900 and web.width() >= 525, (dialog.width(), web.width())

        self.toggle_forecast_preset(presets, self.forecast_preset_entries(presets)[elsewhere])
        expect_count(8)
        desktop_aggregate._apply_saved_group(groups, "Study group")
        assert checked() == {member}
        expect_count(5)
        assert group_path.read_bytes() == saved

        desktop_aggregate._apply_saved_group(groups, "All current presets")
        assert checked() == {member, elsewhere, DEFAULT_DECK_CONF_ID}
        assert summary.text() != "All presets selected"
        expect_count(8)
        added = col.decks.add_config_returning_id("Added after loading a group")
        added_deck = add_deck(col, "Added deck", added)
        col.add_note(basic_note(col, "New preset card"), added_deck)
        dialog.refresh()
        expect_count(8)
        assert added not in checked()
        search.setText("Added after loading")
        self.forecast_control(dialog, QPushButton, "Select all").click()
        assert added in checked() and summary.text() != "All presets selected"
        expect_count(9)
        all_presets.click()
        expect_count(11)
        assert added in checked()

        policy.setCurrentText("Custom rate for a deck")
        source.setCurrentIndex(source.findData(current_deck))
        rate.setValue(2)
        saved_rates.setChecked(False)
        self.forecast_ranges(dialog)["3 months"].click()
        desktop_aggregate._apply_saved_group(groups, "Study group")
        expect_count(2)
        assert source.currentData() == current_deck and rate.value() == 2 and not saved_rates.isChecked()
        assert self.forecast_ranges(dialog)["3 months"].isChecked()

        for name in ("Empty group", "Missing group"):
            desktop_aggregate._apply_saved_group(groups, name)
            expect_count(0)
            assert self.first_day_introductions(web) == 2
            assert not checked() and missing_notice.isVisible() == (name == "Missing group")

        closed = []
        dialog.finished.connect(closed.append)
        self.switch_profile(original)
        assert closed
        other = self.open_forecast(with_browser=False)
        assert self.forecast_control(other, QComboBox, "Saved groups").count() == 0
        other.close()
        self.switch_profile(profile)
        dialog = self.open_forecast(with_browser=False)
        assert self.forecast_preset_controls(dialog)[2].text() == "All presets selected"
        assert self.forecast_control(dialog, QComboBox, "Saved groups").findText("Study group") >= 0
        dialog.close()
        assert group_path.read_bytes() == saved

        group_path.write_text("invalid", encoding="utf-8")
        dialog = self.open_forecast(with_browser=False)
        groups = self.forecast_control(dialog, QComboBox, "Saved groups")
        error = self.forecast_control(dialog, QLabel, "Saved groups status")
        assert error.isVisible() and "Unable to load saved groups" in error.text()
        assert not groups.isEnabled()
        search = self.forecast_control(dialog, QLineEdit, "Search presets")
        wait_until(search.isEnabled, "manual selection with unreadable saved groups")
        search.setText("Renamed group member")
        self.forecast_control(dialog, QPushButton, "Deselect all").click()
        presets = self.forecast_preset_controls(dialog)[0]
        assert self.forecast_preset_entries(presets)[member].checkState() == Qt.CheckState.Unchecked
        dialog.close()
        self.switch_profile(original)

    def forecast_refresh(self):
        from anki_deck_preset_manager import forecast_dialog

        self.mw.col.set_config("fsrs", True)

        col = self.mw.col
        preset = col.decks.add_config("Forecast Refresh Test")
        preset["new"]["perDay"] = 1
        col.decks.update_config(preset)
        deck_name = "Forecast Refresh"
        did = add_deck(col, deck_name, preset["id"])
        for index in range(4):
            note = col.new_note(col.models.by_name("Basic"))
            note["Front"] = f"Refresh fixture {index}"
            col.add_note(note, did)

        prefs = col.get_preferences()
        original_rollover = prefs.scheduling.rollover
        reads = []
        read_inputs = forecast_dialog.read_forecast_inputs

        def record_inputs(collection):
            inputs = read_inputs(collection)
            reads.append(inputs.inventory.day_cutoff)
            return inputs

        with patch.object(forecast_dialog, "read_forecast_inputs", record_inputs):
            dialog = self.open_forecast()
            status = self.forecast_control(dialog, QLabel, "Predicted Daily Load status")
            web = dialog.findChild(StatsWebView)
            tools = self.action.menu()
            assert all(action.text() != "Edit New-Card Rates…" for action in tools.actions())
            wait_until(lambda: not status.text() and self.forecast_presented(web), "the first forecast")
            assert len(reads) == 1
            saved_rates = self.forecast_control(dialog, QCheckBox, "Use saved rates outside this deck tree")
            assert saved_rates.isChecked()

            def first_day_introductions():
                self.eval_web(web, """(() => {
                    const first = document.querySelector("[data-forecast-chart] g.hover-columns rect");
                    first.dispatchEvent(new PointerEvent("pointerleave", {bubbles: true}));
                    first.dispatchEvent(new PointerEvent("pointermove", {bubbles: true}));
                })()""")
                return int(self.forecast_detail(web).splitlines()[1].split(" · ")[1].split()[0])

            old_introductions = first_day_introductions()
            data = col.decks.get_deck_configs_for_update(did)
            config = next(entry.config for entry in data.all_config if entry.config.id == preset["id"])
            config.config.new_per_day = 3
            request = UpdateDeckConfigs(
                target_deck_id=did, configs=[config], limits=data.current_deck.limits,
                fsrs=data.fsrs, fsrs_health_check=data.fsrs_health_check,
                card_state_customizer=data.card_state_customizer,
                new_cards_ignore_review_limit=data.new_cards_ignore_review_limit,
                apply_all_parent_limits=data.apply_all_parent_limits,
            )
            update_deck_configs(parent=self.mw, input=request).run_in_background()
            wait_until(lambda: len(reads) > 1 and not status.text() and self.forecast_presented(web),
                       "the forecast after a native new-card rate edit")
            assert saved_rates.isChecked() and first_day_introductions() == old_introductions + 2
            presets, _, summary = self.forecast_preset_controls(dialog)
            excluded = col.decks.add_config_returning_id("Excluded by the forecast filter")
            dialog.refresh()

            def entries_after_refresh():
                wait_until(lambda: not status.text() and self.forecast_presented(web), "the refreshed preset list")
                return self.forecast_preset_entries(presets)

            entries = entries_after_refresh()
            self.toggle_forecast_preset(presets, entries[excluded])
            entries_after_refresh()

            renamed = "Renamed forecast preset"
            request.configs[0].name = renamed
            update_deck_configs(parent=self.mw, input=request).run_in_background()
            wait_until(lambda: self.forecast_preset_entries(presets)[preset["id"]].text() == renamed
                       and not status.text(), "the selected preset renamed by a native operation")
            entries = self.forecast_preset_entries(presets)
            assert entries[preset["id"]].checkState() == Qt.CheckState.Checked

            # Legacy/imported collections can contain equally named presets.
            duplicate = col.decks.get_config(excluded)
            duplicate["name"] = renamed
            col.decks.update_config(duplicate)
            dialog.refresh()
            entries = entries_after_refresh()
            assert all(entries[pid].text().startswith(renamed) for pid in (excluded, preset["id"]))
            assert entries[excluded].text() != entries[preset["id"]].text()
            assert entries[excluded].checkState() == Qt.CheckState.Unchecked
            assert entries[preset["id"]].checkState() == Qt.CheckState.Checked

            col.decks.remove_config(excluded)
            dialog.refresh()
            entries = entries_after_refresh()
            assert excluded not in entries
            assert all(item.checkState() == Qt.CheckState.Checked for item in entries.values())
            assert summary.text() != "All presets selected"

            added = col.decks.add_config_returning_id("New preset while selection is custom")
            dialog.refresh()
            entries = entries_after_refresh()
            assert entries[added].checkState() == Qt.CheckState.Unchecked
            self.toggle_forecast_preset(presets, entries[added])
            entries_after_refresh()
            assert summary.text() == "All presets selected"

            later = col.decks.add_config_returning_id("New preset while selection is full")
            dialog.refresh()
            entries = entries_after_refresh()
            assert entries[later].checkState() == Qt.CheckState.Checked

            previous_reads = len(reads)
            prefs.scheduling.rollover = (original_rollover + 1) % 24
            set_preferences(parent=self.mw, preferences=prefs).run_in_background()
            wait_until(lambda: len(reads) > previous_reads and not status.text() and self.forecast_presented(web),
                       "the forecast after the study cutoff changes")
            assert reads[-1] != reads[0] and reads[-1] == col.sched.day_cutoff, reads
            entries = self.forecast_preset_entries(presets)
            for pid, item in entries.items():
                if pid != added:
                    self.toggle_forecast_preset(presets, item)
            entries_after_refresh()
            col.decks.remove_config(added)
            dialog.refresh()
            entries_after_refresh()
            assert self.first_day_introductions(web, selected=True) == 0
            assert self.first_day_introductions(web) > 0
            assert added not in self.forecast_preset_entries(presets)
            self.dialog.close()
            assert dialog.isVisible()
            dialog.close()

        prefs.scheduling.rollover = original_rollover
        restored = []
        set_preferences(parent=self.mw, preferences=prefs).success(restored.append).run_in_background()
        wait_until(lambda: restored, "restored study-day preferences")
        col.decks.remove_config(later)

    def forecast_rate_input(self):
        from anki_deck_preset_manager import forecast_dialog

        self.mw.col.set_config("fsrs", True)
        col = self.mw.col
        preset = col.decks.add_config("Forecast Keyboard Test")
        did = add_deck(col, "Forecast Keyboard", preset["id"])
        for index in range(20):
            note = col.new_note(col.models.by_name("Basic"))
            note["Front"] = f"Keyboard fixture {index}"
            col.add_note(note, did)

        dialog = self.open_forecast()
        web = dialog.findChild(StatsWebView)
        status = self.forecast_control(dialog, QLabel, "Predicted Daily Load status")
        rate = self.forecast_control(dialog, QSpinBox, "Introductions per day")
        sources = self.forecast_control(dialog, QComboBox, "Top-level deck")
        wait_until(sources.isEnabled, "the keyboard fixture's introduction sources")
        self.forecast_control(dialog, QComboBox, "New-card policy").setCurrentText("Custom rate for a deck")
        self.forecast_control(dialog, QCheckBox, "Use saved rates outside this deck tree").setChecked(False)
        sources.setCurrentText("Forecast Keyboard")
        wait_until(lambda: not status.text() and self.forecast_presented(web), "the zero-rate result")
        finished = []
        dialog.finished.connect(finished.append)

        self.mw.app.setActiveWindow(dialog)
        rate.setFocus()
        editor = rate.lineEdit()
        starts = []
        project_view = forecast_dialog.project_view

        def record_rate(inputs, horizon, source, value, **kwargs):
            starts.append((time.monotonic(), value))
            return project_view(inputs, horizon, source, value, **kwargs)

        def check_projected_introductions(number):
            wait_until(lambda: not status.text() and self.forecast_presented(web), "the typed rate result")
            self.eval_web(web, """
                document.querySelector("[data-forecast-chart] g.hover-columns rect")
                    .dispatchEvent(new PointerEvent("pointermove", {bubbles: true}))
            """)
            assert f"{number} introductions" in self.forecast_detail(web)

        with patch.object(forecast_dialog, "project_view", record_rate):
            editor.selectAll()
            QTest.keyClick(editor, Qt.Key.Key_Backspace)
            QTest.qWait(1100)
            assert not starts and status.text() == "Enter a valid number of introductions."
            QTest.keyClicks(editor, "1")
            assert status.isVisible() and status.text().startswith("Loading")
            QTest.qWait(650)
            assert not starts and dialog.focusWidget() in (rate, editor), (starts, dialog.focusWidget())
            QTest.keyClicks(editor, "5")
            last_edit = time.monotonic()
            QTest.qWait(600)
            assert not starts and dialog.focusWidget() in (rate, editor), (starts, dialog.focusWidget())
            assert status.isVisible() and status.text().startswith("Loading")
            wait_until(lambda: starts, "a rate projection after the last keystroke")
            assert len(starts) == 1 and starts[0][1] == 15 and starts[0][0] >= last_edit + 0.95, starts
            check_projected_introductions(15)

            for key, number in ((Qt.Key.Key_Return, 2), (Qt.Key.Key_Enter, 4)):
                starts.clear()
                editor.selectAll()
                QTest.keyClicks(editor, str(number))
                QTest.qWait(120)
                assert not starts
                pressed = time.monotonic()
                QTest.keyClick(editor, key)
                assert not finished and dialog.isVisible(), "Enter must keep the forecast open."
                assert status.text().startswith("Loading") and rate.value() == number
                wait_until(lambda: starts, "an immediate rate projection after Enter")
                assert starts[0][1] == number and starts[0][0] < pressed + .8, starts
                check_projected_introductions(number)
                QTest.qWait(1050)
                assert len(starts) == 1, "Enter must consume the pending typed edit."

            starts.clear()
            for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
                rate.setFocus()
                editor.selectAll()
                QTest.keyClick(editor, Qt.Key.Key_Backspace)
                QTest.keyClick(editor, key)
                assert not finished and not status.text().startswith("Loading")
                assert not status.text(), (key, editor.text(), status.text())
                check_projected_introductions(4)
                assert not starts, "Reverting an empty edit cannot start a new projection."

            rate.setFocus()
            step_started = time.monotonic()
            QTest.keyClick(editor, Qt.Key.Key_Up)
            wait_until(lambda: starts, "a projection from the spin increment")
            assert starts[0][0] < step_started + .8, starts
            check_projected_introductions(5)

        QTest.keyClick(editor, Qt.Key.Key_Escape)
        assert finished
        reopened = self.open_forecast()
        assert self.forecast_control(reopened, QSpinBox, "Introductions per day").value() == 0
        close = reopened.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Close)
        close.click()
        assert not reopened.isVisible()
        self.dialog.close()

    def forecast_fsrs_disabled(self):
        from anki_deck_preset_manager import forecast_dialog

        col = self.mw.col
        col.set_config("fsrs", False)
        read_started, release_read = Event(), Event()
        read_inputs = forecast_dialog.read_forecast_inputs

        def hold_read(collection):
            read_started.set()
            assert release_read.wait(8), "release the FSRS-disabled collection read"
            return read_inputs(collection)

        try:
            with patch.object(forecast_dialog, "read_forecast_inputs", hold_read):
                chart = self.open_forecast()
                wait_until(read_started.is_set, "the held FSRS-disabled inventory capture")
                rate = self.forecast_control(chart, QSpinBox, "Introductions per day")
                rate.setFocus()
                rate.lineEdit().selectAll()
                QTest.keyClicks(rate.lineEdit(), "17")
                release_read.set()
                status = self.forecast_control(chart, QLabel, "Predicted Daily Load status")
                message = "Enable FSRS in Anki’s Deck Options to see Predicted Daily Load."
                wait_until(lambda: status.text() == message, "the FSRS-disabled forecast explanation")
                QTest.qWait(1100)  # Let the typed-rate debounce expire.
                assert status.text() == message
                assert not self.forecast_control(chart, QComboBox, "New-card policy").isEnabled()
                assert not self.forecast_control(chart, QComboBox, "Top-level deck").isEnabled()
                assert not self.forecast_control(chart, QCheckBox, "Use saved rates outside this deck tree").isEnabled()
                assert not rate.isEnabled()
                presets, all_presets, _ = self.forecast_preset_controls(chart)
                assert not presets.isEnabled() and not all_presets.isEnabled()
                assert not self.forecast_presented(chart.findChild(StatsWebView))
                chart.close()
                self.dialog.close()
        finally:
            release_read.set()
            col.set_config("fsrs", True)

    def branch_move(self):
        from anki_deck_preset_manager.preset_updates import save_presets

        col = self.mw.col
        decks = col.decks
        presets = {preset["name"]: preset["id"] for preset in decks.all_config()}
        settings = col.get_config("fsrs")
        parent_path = "Move QA Parent"
        left_path = f"{parent_path}::Branch A"
        right_path = f"{parent_path}::Travel Review"
        parent = add_deck(col, parent_path, DEFAULT_DECK_CONF_ID)
        add_deck(col, left_path, presets["Language Review"])
        root = add_deck(col, right_path, presets["Language Review"])
        child = add_deck(col, f"{right_path}::Child", presets["Travel Review"], newLimit=7)
        collision = add_deck(col, "Travel Review", DEFAULT_DECK_CONF_ID)
        col.set_config("fsrs", True, undoable=True)
        original_source = col._backend.get_deck_config(presets["Language Review"])
        edited_source = col._backend.get_deck_config(original_source.id)
        edited_source.config.param_search = f'deck:"{left_path}" -is:suspended'
        defaults = decks.get_deck_configs_for_update(root).defaults.config.fsrs_params_6
        edited_source.config.fsrs_params_6[:] = [*defaults[:-1], 0.5]
        save_presets(col, [edited_source])
        edited_source = col._backend.get_deck_config(original_source.id)
        add_move_history(col, {root: 8, child: 8})
        for deck_id in (root, child):
            note = col.new_note(col.models.by_name("Basic"))
            note["Front"] = f"Unseen card in {decks.name(deck_id)}"
            col.add_note(note, deck_id)
        before = {deck["id"]: deck["name"] for deck in decks.all()}
        prior = col.undo_status()

        def open_preview(*, after=None):
            preview = wait_until(
                lambda: next(
                    (window for window in self.dialog.findChildren(QDialog)
                     if window is not after and window.windowTitle() == "Move to Top Level"
                     and window.isVisible()), None
                ),
                "the branch move preview",
            )
            table = preview.findChild(QTableWidget)
            buttons = preview.findChild(QDialogButtonBox)
            submit = next(button for button in buttons.buttons() if button.text() == "Move to Top Level")
            cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
            return preview, table, submit, cancel

        for layout in ("nested", "flat"):
            self.open_inventory(count=len(presets), layout=layout)
            move = next(
                button for button in self.dialog.findChildren(QPushButton)
                if button.text() == "Move to Top Level…"
            )
            self.choose_preset("Default")
            assert self.options_button().isEnabled() and not move.isEnabled()
            self.choose_preset("Language Review")
            assert move.isVisible() and move.isEnabled()
            assert move.parentWidget() is self.options_button().parentWidget()
            if layout == "nested":
                view = self.dialog.findChild(QTreeWidget)
                branch = next(
                    view.topLevelItem(i) for i in range(view.topLevelItemCount())
                    if view.topLevelItem(i).text(0) == parent_path
                )
                left, right = branch.child(0), branch.child(1)
                view.clearSelection()
                assert not move.isEnabled()
                view.setCurrentItem(left)
                view.scrollToItem(right)
                point = view.visualItemRect(right).center()
            else:
                view = self.details
                paths = text_rows(view)
                view.clearSelection()
                assert not move.isEnabled()
                view.selectRow(paths.index(left_path))
                item = view.item(paths.index(right_path), 0)
                view.scrollToItem(item)
                point = view.visualItemRect(item).center()

            move.click()
            _, table, _, cancel = open_preview()
            assert text_rows(table) == [left_path]
            cancel.click()

            global_point = view.viewport().mapToGlobal(point)
            QApplication.sendEvent(
                view.viewport(),
                QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, global_point),
            )
            menu = wait_until(
                lambda: next((menu for menu in view.findChildren(QMenu) if menu.isVisible()), None),
                "the clicked deck’s context menu",
            )
            action = next(action for action in menu.actions() if action.text() == move.text())
            assert action.isEnabled()
            QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
            preview, table, submit, cancel = open_preview()
            assert text_rows(table) == [right_path, f"{right_path}::Child"]
            assert text_rows(table, 1) == ["Travel Review", "Travel Review::Child"]
            assert "Travel Review" in text_rows(table, 2)[1]
            assert not submit.isEnabled()
            cancel.click()
            assert col.undo_status() == prior
            assert {deck["id"]: deck["name"] for deck in decks.all()} == before

            if layout == "nested":
                self.choose_preset("Travel Review")
                muted = next(
                    view.topLevelItem(i).child(0) for i in range(view.topLevelItemCount())
                    if view.topLevelItem(i).text(0) == parent_path
                )
                view.setCurrentItem(muted)
                assert not self.options_button().isEnabled() and move.isEnabled()
                move.click()
                _, table, _, cancel = open_preview()
                assert text_rows(table) == [right_path, f"{right_path}::Child"]
                cancel.click()
                self.dialog.close()

        row = text_rows(self.details).index(right_path)
        self.details.selectRow(row)
        self.details.cellDoubleClicked.emit(row, 1)
        field = self.details.cellWidget(row, 1).findChild(QLineEdit)
        assert not move.isEnabled(), "Move must be disabled while editing a saved rate"
        assert not self.options_button().isEnabled()
        QTest.keyClick(field, Qt.Key.Key_Escape)
        assert self.details.cellWidget(row, 1) is None and move.isEnabled()

        timeline = self.open_new_card_timeline()
        timeline_table = timeline.findChild(QTableWidget)
        chart = self.open_forecast()
        sources = self.forecast_control(chart, QComboBox, "Top-level deck")

        renamed_child = f"{right_path}::Renamed child"
        moved_child = "Moved Branch::Renamed child"
        branch_children = {f"{right_path}::Child", renamed_child, moved_child}

        def study_paths(branch, child_path):
            rows = dict(zip(text_rows(timeline_table), text_rows(timeline_table, 2), strict=True))
            choices = [sources.itemText(index) for index in range(sources.count())]
            return (
                timeline.isVisible() and chart.isVisible() and sources.isEnabled()
                and rows.get(child_path) == "7"
                and branch_children.intersection(rows) == {child_path}
                and (right_path in rows) == (branch == right_path)
                and ("Moved Branch" in rows) == (branch == "Moved Branch")
                and ("Moved Branch" in choices) == (branch == "Moved Branch")
            )

        wait_until(lambda: study_paths(right_path, f"{right_path}::Child"),
                   "the original deck paths in both study windows")
        search = self.dialog.findChild(QLineEdit)
        search.setText(right_path)
        self.choose_preset("Language Review")
        row = text_rows(self.details).index(right_path)
        self.details.selectRow(row)
        wait_until(move.isEnabled, "the branch move button after opening both study windows")
        move.click()
        self.details.cellDoubleClicked.emit(row, 1)
        assert self.details.cellWidget(row, 1) is None, "Move must block starting a saved-rate edit"
        assert not self.options_button().isEnabled()
        preview, table, submit, _ = open_preview()
        assert any("default optimizer search" in label.text() for label in preview.findChildren(QLabel))
        fields = {field.accessibleName(): field for field in preview.findChildren(QLineEdit)}
        fields["New top-level deck name"].setText("Moved Branch")
        assert text_rows(table, 1) == ["Moved Branch", "Moved Branch::Child"]
        assert not submit.isEnabled()
        for incompatible in ('Preset "with quotes"', r"Preset with a \ slash"):
            fields["New preset name"].setText(incompatible)
            assert not submit.isEnabled()
            assert any("default optimizer" in label.text() and "backslash" in label.text()
                       for label in preview.findChildren(QLabel))
        fields["New preset name"].setText("Fitted Branch")
        assert submit.isEnabled()
        decks.rename(child, renamed_child)
        submit.click()
        refreshed, table, submit, _ = open_preview(after=preview)
        assert text_rows(table) == [right_path, renamed_child]
        assert text_rows(table, 1) == ["Moved Branch", "Moved Branch::Renamed child"]
        assert any("confirm again" in label.text() for label in refreshed.findChildren(QLabel))
        assert decks.name(root) == right_path and decks.get_legacy(child)["conf"] == presets["Travel Review"]
        assert all(config["name"] != "Fitted Branch" for config in decks.all_config())
        submit.click()

        def selected_clone():
            row = self.presets.currentRow()
            return row >= 0 and self.presets.item(row, 0).text() == "Fitted Branch"

        wait_until(selected_clone, "the newly fitted preset selected after the move")
        assert decks.name(root) == "Moved Branch"
        assert decks.name(child) == "Moved Branch::Renamed child"
        clone_id = decks.get_legacy(root)["conf"]
        assert decks.get_legacy(child)["conf"] == clone_id
        saved = col._backend.get_deck_config(clone_id)
        assert len(saved.config.fsrs_params_6) == 21
        assert saved.config.fsrs_params_6 != edited_source.config.fsrs_params_6
        assert not saved.config.param_search
        assert col._backend.get_deck_config(original_source.id) == edited_source
        assert any("FSRS saved new weights" in label.text() for label in self.dialog.findChildren(QLabel))

        native = self.open_options("Moved Branch")
        optimize = (
            "[...document.querySelectorAll('button')].find(button => button.textContent.trim() === "
            + repr(tr.deck_config_optimize_button()) + ")"
        )
        wait_until(lambda: self.web_eval(native, f"Boolean({optimize})"), "native Optimize Current Preset")
        assert self.web_eval(native, """
            [...document.querySelectorAll('input')].some(input =>
                input.placeholder === 'preset:"Fitted Branch" -is:suspended' && !input.value
            )
        """)
        self.web_eval(native, f"""
            window.optimizeMessage = "";
            window.alert = message => {{ window.optimizeMessage = message; }};
            ({optimize}).click();
        """)
        message = wait_until(lambda: self.web_eval(native, "window.optimizeMessage"),
                             "the native optimizer retaining the saved weights")
        assert tr.deck_config_fsrs_params_optimal() in message, message
        native.close()
        assert col._backend.get_deck_config(clone_id) == saved
        wait_until(lambda: study_paths("Moved Branch", moved_child),
                   "the moved paths and preserved rate in both study windows")
        undo(parent=self.mw)
        wait_until(lambda: decks.name(root) == right_path, "one-step branch Undo")
        assert decks.name(child) == renamed_child
        assert all(config["id"] != clone_id for config in decks.all_config())
        wait_until(lambda: study_paths(right_path, renamed_child),
                   "the restored paths and preserved rate in both study windows after Undo")
        redo(parent=self.mw)
        wait_until(lambda: decks.name(root) == "Moved Branch", "one-step branch Redo")
        assert decks.get_legacy(child)["conf"] == clone_id
        wait_until(lambda: study_paths("Moved Branch", moved_child),
                   "the moved paths and preserved rate in both study windows after Redo")
        undo(parent=self.mw)
        wait_until(lambda: decks.name(root) == right_path, "cleanup Undo")

        chart.close()
        timeline.close()
        self.dialog.close()
        decks.remove([parent, collision])
        save_presets(col, [original_source])
        if settings is None:
            col.remove_config("fsrs")
        else:
            col.set_config("fsrs", settings, undoable=True)

    def profile(self):
        from anki_deck_preset_manager import browser

        col = self.mw.col
        old_notes = [basic_note(col, f"Outgoing profile card {index}") for index in range(2)]
        for note in old_notes:
            col.add_note(note, DEFAULT_DECK_ID)
        before = {config["id"] for config in col.decks.all_config()}
        self.open_inventory(count=len(before))
        self.removal_action().trigger()
        preview, _, _, _ = self.removal_preview()
        preview_finished = []
        preview.finished.connect(preview_finished.append)
        gui_hooks.collection_will_temporarily_close(col)
        assert preview_finished and not self.action.isEnabled()
        gui_hooks.collection_did_temporarily_close(col)
        assert {config["id"] for config in col.decks.all_config()} == before

        self.open_inventory(count=len(self.mw.col.decks.all_config()))
        assert self.preset_card_counts()["Default"] >= 2
        self.removal_action().trigger()
        preview, _, _, _ = self.removal_preview()
        preview_finished = []
        preview.finished.connect(preview_finished.append)
        finished = []
        self.dialog.finished.connect(finished.append)
        unloaded = []
        captured = Event()
        release = Event()
        read_browser_snapshot = browser.read_browser_snapshot

        def hold_snapshot(collection):
            snapshot = read_browser_snapshot(collection)
            captured.set()
            assert release.wait(8)
            return snapshot

        with patch.object(browser, "read_browser_snapshot", side_effect=hold_snapshot) as reads:
            try:
                gui_hooks.operation_did_execute(OpChanges(card=True), None)
                wait_until(captured.is_set, "old profile's background snapshot")
                gui_hooks.operation_did_execute(OpChanges(deck=True), None)
                self.mw.unloadProfile(lambda: unloaded.append(True))
            finally:
                release.set()
            wait_until(lambda: unloaded, "profile unload")
            QTest.qWait(100)
            assert reads.call_count == 1
        assert preview_finished and finished and self.mw.col is None and not self.action.isEnabled()

        self.mw.pm.openProfile("Other Profile")
        assert self.mw.pm.name == "Other Profile"
        loaded = []
        self.mw.loadProfile(lambda: loaded.append(True))
        wait_until(lambda: loaded, "second profile load")
        assert Path(self.mw.col.path).is_relative_to(self.base / "Other Profile")
        assert not self.visible_window("Deck Preset Manager")
        assert not self.removal_action().isEnabled() and not self.rename_action().isEnabled()
        self.open_inventory(count=1, layout="flat")
        assert text_rows(self.presets) == ["Default"]
        assert not self.removal_action().isEnabled() and not self.rename_action().isEnabled()
        assert text_rows(self.presets, 1) == ["1"]
        assert self.preset_card_counts() == {"Default": 1}
        assert text_rows(self.details) == ["Other Profile Deck"]
        native = self.open_options("Other Profile Deck")
        assert self.web_eval(native, "location.pathname").endswith(f"/{DEFAULT_DECK_ID}")
        native.close()
        wait_until(lambda: self.options_button().isEnabled(), "second profile's refresh")
        self.dialog.close()
        self.switch_profile("Inventory Test")
        self.mw.col.remove_notes([note.id for note in old_notes])
        wait_until(lambda: self.removal_action().isEnabled() and self.rename_action().isEnabled(),
                   "the original profile's eligibility restored without the Browser")
        assert not self.visible_window("Deck Preset Manager")

    def settings(self, current):
        menu = self.dialog.findChild(QMenuBar)
        assert menu is not None, "The inventory needs a View menu"
        view = next(action.menu() for action in menu.actions() if action.text() == "View")
        next(action for action in view.actions() if action.text() == "Settings…").trigger()
        settings = wait_until(
            lambda: next(
                (child for child in self.dialog.findChildren(QDialog)
                 if child.windowTitle() == "Settings" and child.isVisible()),
                None,
            ),
            "View Settings",
        )
        layout = settings.findChild(QComboBox)
        assert layout.currentText() == current
        close = settings.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Close)
        return layout, close

    def default_layout(self):
        assert "deck_layout" not in self.mw.addonManager.addonMeta(ADDON).get("config", {})
        self.open_inventory()
        self.choose_preset("Language Review")
        self.settings("Nested")[1].click()
        tree = self.dialog.findChild(QTreeWidget)
        assert tree.isVisible() and not self.details.isVisible()
        root = tree.topLevelItem(0)
        assert root.text(0) == "Languages" and root.isExpanded()
        assert root.child(0).text(0) == "French"
        self.dialog.close()

    def deck_layout(self):
        col = self.mw.col
        count = len(col.decks.all_config())
        self.mw.addonManager.writeConfig(ADDON, {"deck_layout": ["invalid"], "other": 1})
        preset_name = "Layout Test"
        preset = col.decks.add_config(preset_name)
        preset["new"]["perDay"] = 37
        col.decks.update_config(preset)
        preset_id = preset["id"]
        french_path = "Paths::French"
        french_id = add_deck(
            col, french_path, preset_id, newLimit=15,
            newLimitToday={"limit": 5, "today": col.sched.today},
        )
        first_path = "Paths::French::Vocabulary"
        first_id = add_deck(col, first_path, preset_id)
        duplicate_path = "Paths::Spanish::Vocabulary"
        duplicate_id = add_deck(
            col, duplicate_path, preset_id, newLimitToday={"limit": 0, "today": col.sched.today},
        )
        standalone_path = "Standalone"
        standalone_id = add_deck(col, standalone_path, preset_id)
        self.open_inventory(count=count + 1)
        self.choose_preset(preset_name)
        layout, close = self.settings("Nested")
        tree = self.dialog.findChild(QTreeWidget)
        assert tree.isVisible() and not self.details.isVisible()
        root = tree.topLevelItem(0)
        assert root.text(0) == "Paths" and root.isExpanded()
        layout.setCurrentText("Flat")
        assert self.details.isVisible() and not tree.isVisible()
        assert self.details.item(2, 0).toolTip() == duplicate_path
        expected_limits = [
            "5 · Today only\n15 · This deck (resumes next study day)",
            "37 · Preset",
            "0 · Today only",
            "37 · Preset",
        ]
        assert text_rows(self.details, 1) == expected_limits
        assert self.details.isColumnHidden(2)
        hidden_reviews = text_rows(self.details, 2)
        close.click()
        flat_heights = {
            path: self.details.rowHeight(row) for row, path in enumerate(text_rows(self.details))
        }
        self.details.selectRow(2)

        layout, close = self.settings("Flat")
        layout.setCurrentText("Nested")
        assert tree.isVisible() and not self.details.isVisible()
        close.click()
        assert self.mw.addonManager.getConfig(ADDON)["other"] == 1
        assert text_rows(self.presets)[self.presets.currentRow()] == preset_name
        assert text_rows(self.presets, 1)[self.presets.currentRow()] == "4"
        assert tree.topLevelItemCount() == 2
        root = tree.topLevelItem(0)
        standalone = tree.topLevelItem(1)
        assert root.text(0) == "Paths" and root.isExpanded() and root.childCount() == 2
        assert standalone.text(0) == standalone_path
        french, spanish = root.child(0), root.child(1)
        assert (french.text(0), spanish.text(0)) == ("French", "Spanish")
        assert french.isExpanded() and spanish.isExpanded()
        first_leaf, second_leaf = french.child(0), spanish.child(0)
        assert first_leaf.text(0) == second_leaf.text(0) == "Vocabulary"
        assert first_leaf.toolTip(0) == first_path
        assert second_leaf.toolTip(0) == duplicate_path
        assert tree.selectedItems() == [second_leaf]
        assigned = (french, first_leaf, second_leaf, standalone)
        assert [item.text(1) for item in assigned] == expected_limits
        assert tree.isColumnHidden(2)
        assert [item.text(2) for item in assigned] == hidden_reviews
        assert not any(
            checkbox.isVisible() for checkbox in self.dialog.findChildren(QCheckBox)
            if checkbox.text() == "Show maximum reviews per day"
        )
        single_line_rows = (
            (root, first_path), (spanish, first_path), (first_leaf, first_path),
            (second_leaf, duplicate_path), (standalone, standalone_path),
        )
        for item, flat_path in single_line_rows:
            height = tree.visualItemRect(item).height()
            expected = flat_heights[flat_path]
            assert height == expected, (item.toolTip(0), height, expected)
        multiline_height = tree.visualItemRect(french).height()
        assert multiline_height >= flat_heights[french_path]
        assert multiline_height > flat_heights[first_path]
        assert tree.visualItemRect(second_leaf).x() > tree.visualItemRect(root).x()
        search = self.dialog.findChild(QLineEdit)
        for query, expected in [
            ("SPANISH::VOCAB", [preset_name]), ("nonexistent deck", []),
        ]:
            search.setText(query)
            assert text_rows(self.presets) == expected
        search.clear()
        self.choose_preset(preset_name)
        root = tree.topLevelItem(0)
        french, spanish = root.child(0), root.child(1)
        second_leaf = spanish.child(0)

        opened = []
        gui_hooks.deck_options_did_load.append(opened.append)
        try:
            for context in (root, spanish):
                assert context.text(1) == context.text(2) == ""
                muted = tree.palette().brush(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text)
                assert context.foreground(0) == muted
                tree.setCurrentItem(context)
                assert not self.options_button().isEnabled()
                self.options_button().clicked.emit(False)
                self.double_click_tree_item(tree, context)
                assert not self.visible_options()

            def assert_target(did):
                native = wait_until(lambda: opened and opened[-1], "nested Deck Options")
                assert self.web_eval(native, "location.pathname").endswith(f"/{did}")
                native.close()
                wait_until(self.options_button().isEnabled, "nested inventory refresh")
                opened.clear()

            french = tree.topLevelItem(0).child(0)
            tree.setCurrentItem(french)
            assert tree.selectedItems() == [french]
            assert self.options_button().isEnabled()
            self.options_button().click()
            assert self.visible_options(), "The assigned ancestor should open Deck Options"
            assert_target(french_id)
            second_leaf = tree.topLevelItem(0).child(1).child(0)
            self.double_click_tree_item(tree, second_leaf)
            assert_target(duplicate_id)
        finally:
            gui_hooks.deck_options_did_load.remove(opened.append)

        # Age both temporary limits while the duplicate leaf remains selected.
        for did in (french_id, duplicate_id):
            deck = col.decks.get_legacy(did)
            deck["newLimitToday"]["today"] = col.sched.today - 1
            col.decks.update_dict(deck)
        gui_hooks.day_did_change()
        wait_until(
            lambda: tree.topLevelItem(0).child(0).text(1) == "15 · This deck",
            "the nested inventory's persistent limit after rollover",
        )
        selected = tree.selectedItems()[0]
        assert selected.toolTip(0) == duplicate_path
        assert selected.text(1) == "37 · Preset"
        french = tree.topLevelItem(0).child(0)
        assert tree.visualItemRect(french).height() == flat_heights[first_path]

        layout, close = self.settings("Nested")
        layout.setCurrentText("Flat")
        close.click()
        assert self.details.isVisible() and not tree.isVisible()
        assert self.details.item(self.details.currentRow(), 0).text() == duplicate_path
        assert text_rows(self.details, 1) == [
            "15 · This deck", "37 · Preset", "37 · Preset", "37 · Preset",
        ]
        for row, path in enumerate(text_rows(self.details)):
            expected = flat_heights[first_path if path == french_path else path]
            assert self.details.rowHeight(row) == expected
        assert self.details.isColumnHidden(2)
        assert text_rows(self.presets)[self.presets.currentRow()] == preset_name
        search.setText("SPANISH::VOCAB")
        assert text_rows(self.presets) == [preset_name]
        self.dialog.close()
        col.decks.remove([
            first_id, duplicate_id, french_id, standalone_id,
            col.decks.id_for_name("Paths::Spanish"), col.decks.id_for_name("Paths"),
        ])
        col.decks.remove_config(preset_id)

    @staticmethod
    def double_click_tree_item(tree, item):
        point = tree.visualItemRect(item).center()
        assert tree.itemAt(point) is item
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)

    def layout_persistence(self):
        original = self.mw.pm.name
        target = "Inventory Test" if original == "Other Profile" else "Other Profile"
        self.open_inventory(count=len(self.mw.col.decks.all_config()), layout="flat")
        layout, close = self.settings("Flat")
        layout.setCurrentText("Nested")
        close.click()
        self.dialog.close()

        self.open_saved_layout("Nested")[1].click()
        self.dialog.close()
        self.switch_profile(target)
        layout, close = self.open_saved_layout("Nested")
        layout.setCurrentText("Flat")
        close.click()
        self.dialog.close()

        self.open_saved_layout("Flat")[1].click()
        self.dialog.close()
        self.switch_profile(original)
        self.open_saved_layout("Flat")[1].click()
        self.dialog.close()

    def switch_profile(self, target):
        unloaded = []
        self.mw.unloadProfile(lambda: unloaded.append(True))
        wait_until(lambda: unloaded, "profile unload")
        self.mw.pm.openProfile(target)
        loaded = []
        self.mw.loadProfile(lambda: loaded.append(True))
        wait_until(lambda: loaded, "the other profile to load")
        assert Path(self.mw.col.path).is_relative_to(self.base / target)

    def open_saved_layout(self, expected):
        assert self.mw.addonManager.addonMeta(ADDON)["config"]["deck_layout"] == expected.lower()
        self.open_inventory(count=len(self.mw.col.decks.all_config()))
        if self.mw.pm.name == "Inventory Test":
            self.choose_preset("Language Review")
        tree = self.dialog.findChild(QTreeWidget)
        assert tree.isVisible() == (expected == "Nested")
        assert self.details.isVisible() == (expected == "Flat")
        if self.mw.pm.name == "Other Profile" and expected == "Nested":
            assert tree.topLevelItem(0).text(0) == "Other Profile Deck"
        return self.settings(expected)

    def flat_after_restart(self):
        assert self.mw.pm.name == "Inventory Test"
        layout, close = self.open_saved_layout("Flat")
        assert "Languages::French" in text_rows(self.details)
        layout.setCurrentText("Nested")
        close.click()
        self.dialog.close()

    def nested_after_restart(self):
        assert self.mw.pm.name == "Inventory Test"
        layout, close = self.open_saved_layout("Nested")
        tree = self.dialog.findChild(QTreeWidget)
        french = tree.topLevelItem(0).child(0)
        assert french.text(0) == "French"
        nested_height = tree.visualItemRect(french).height()
        layout.setCurrentText("Flat")
        french_row = text_rows(self.details).index("Languages::French")
        flat_height = self.details.rowHeight(french_row)
        assert nested_height == flat_height > 0, (nested_height, flat_height)
        layout.setCurrentText("Nested")
        close.click()
        self.dialog.close()


def run_desktop(base: Path, checks: list[str], *, restart=False) -> int:
    assert point_version() in (260904, 260905), f"Unexpected Anki version: {aqt.appVersion}"
    if not restart:
        prepare_base(base)

    app = aqt._run(["anki", "-b", str(base), "-p", "Inventory Test", "-l", "en"], exec=False)
    assert app is not None
    status = 1

    def check():
        nonlocal status
        try:
            desktop = DesktopCheck(base)
            for name in checks or [
                "native_tools_menu", "native_menu_eligibility", "native_tool_feedback", "native_preview_lifecycle",
                "forecast_new_card_timeline", "new_card_timeline_window_controls", "new_cards_admitted",
                "source_picker_layout", "source_picker", "source_fit", "source_new_deck",
                "saved_source_groups",
                "bulk_remove", "bulk_remove_stale", "bulk_remove_legacy", "bulk_rename", "rename_matching_names",
                "default_layout", "branch_move", "snapshot", "window_controls", "review_limits", "list", "double_click",
                "guarded_options", "native", "optimize_current_preset", "rollover", "rollover_timer", "deck_layout",
                "external_operations", "card_count_operations", "operation_bursts",
                "edit_deck_rates", "zero_new_card_rates",
                "forecast_chart", "forecast_trends", "forecast_loading", "forecast_preset_search",
                "forecast_saved_groups", "forecast_refresh",
                "forecast_rate_input", "forecast_fsrs_disabled",
                "profile", "layout_persistence",
            ]:
                getattr(desktop, name)()
                closeTooltip()
                # The individual checks spin a nested event loop. Deliver deferred
                # deletes before the next check can unload the profile.
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                print(f"Anki {aqt.appVersion} {name} check passed", flush=True)
            status = 0
        except Exception:
            traceback.print_exc()
        finally:
            QTimer.singleShot(100, app.quit)

    QTimer.singleShot(100, check)
    app.exec()
    return status


def run_checks(base: Path, checks: list[str]) -> int:
    persistent_layout = not checks or "layout_persistence" in checks
    persistent_groups = not checks or "saved_source_groups" in checks
    if not (persistent_layout or persistent_groups):
        return run_desktop(base, checks)

    # Wait for the first process to release Anki's single-instance server.
    command = [sys.executable, "-m", "tests._desktop_check", str(base)]
    status = subprocess.call([*command, "--desktop", *checks])
    first_restart = []
    if persistent_layout:
        first_restart.append("flat_after_restart")
    if persistent_groups:
        first_restart.append("source_groups_after_restart")
    for restart_checks in (first_restart, ["nested_after_restart"] if persistent_layout else []):
        if status:
            return status
        if restart_checks:
            status = subprocess.call([*command, "--restart", *restart_checks])
    return status


def prepare_base(base):
    base.mkdir(parents=True)
    anki.lang.set_lang(anki.lang.get_def_lang("en")[1])
    pm = ProfileManager(base)
    pm.setupMeta()
    pm.set_update_check(False)
    pm.set_check_for_addon_updates(False)
    for name in ("Other Profile", "Inventory Test"):
        pm.create(name)
        pm.openProfile(name)
        col = Collection(pm.collectionPath())
        if name == "Other Profile":
            col.decks.rename(DEFAULT_DECK_ID, "Other Profile Deck")
            col.add_note(basic_note(col, "Replacement profile card"), DEFAULT_DECK_ID)
        else:
            add_example(col)
        col.close()
    pm.save()
    shutil.copytree(
        Path(__file__).resolve().parents[1] / ADDON,
        Path(pm.addonFolder()) / ADDON,
    )


if __name__ == "__main__":
    base = Path(sys.argv[1]).resolve()
    mode, *checks = sys.argv[2:]
    assert mode in ("--desktop", "--restart")
    sys.exit(run_desktop(base, checks, restart=mode == "--restart"))
