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
from aqt.operations.collection import redo, undo
from aqt.operations.deck import remove_decks, rename_deck, update_deck_configs
from aqt.profiles import ProfileManager
from aqt.qt import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QItemSelectionModel,
    QLabel, QLineEdit, QListWidget, QMenuBar, QPalette, QPlainTextEdit, QPushButton, QTableWidget,
    QTimer, QTreeWidget, Qt,
)
from PyQt6.QtTest import QTest

from tests.fixtures import add_deck, add_example
from tests.fsrs_fixture import (
    CLASS_PRESET, ELIGIBLE_SEARCH, add_optimization_example, add_review_history, fit_fsrs,
)


ADDON = "anki_deck_preset_manager"


def wait_until(condition, description):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        aqt.mw.app.processEvents()
        if value := condition():
            return value
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for {description}")


def text_rows(table, column=0):
    return [table.item(row, column).text() for row in range(table.rowCount())]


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

    def open_inventory(self, count=4, *, layout=None):
        if layout is not None:
            self.mw.addonManager.writeConfig(ADDON, {"deck_layout": layout})
        assert self.action.isEnabled()
        self.action.trigger()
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
        assert [action.text() for action in menu.actions()] == ["View", "Tools"]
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
        configs = self.mw.col.decks
        many = configs.add_config_returning_id("Bulk")
        # Add names that compare equal, with IDs in the opposite order of case-sensitive names.
        first_case = configs.add_config_returning_id("paired.+")
        second_case = configs.add_config_returning_id("Paired.+")
        assert first_case < second_case
        for index in range(10):
            add_deck(self.mw.col, f"Bulk {index}", many)

        self.open_inventory(count=7, layout="flat")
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

        search.setText("  FRENCH::VOCAB  ")
        assert text_rows(self.presets) == ["Language Review"]
        assert text_rows(self.presets, 1) == ["2"]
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
            for column in (0, 1, None):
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
        from anki_deck_preset_manager import dialog

        with patch.object(dialog, "read_inventory", wraps=dialog.read_inventory) as reads:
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
        self.open_inventory(count=len(self.mw.col.decks.all_config()), layout="flat")
        self.choose_preset("Language Review")
        path = "Languages::French::Vocabulary"
        did = self.mw.col.decks.id_for_name(path)
        before = {deck["id"]: deck for deck in self.mw.col.decks.all()}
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

    def operation_bursts(self):
        from anki_deck_preset_manager import dialog

        col = self.mw.col
        deck = add_deck(col, "Burst Before", DEFAULT_DECK_CONF_ID)
        self.open_inventory(count=len(col.decks.all_config()), layout="flat")
        self.choose_preset("Default")
        captured = Event()
        release = Event()
        read_inventory = dialog.read_inventory
        snapshots = []

        def record_snapshot(collection):
            snapshot = read_inventory(collection)
            snapshots.append(snapshot)
            if len(snapshots) == 2:
                captured.set()
                assert release.wait(8)
            return snapshot

        with patch.object(dialog, "read_inventory", record_snapshot):
            gui_hooks.operation_did_execute(OpChanges(note=True), None)
            QTest.qWait(100)
            assert not snapshots
            for changes in (OpChanges(deck=True), OpChanges(deck_config=True), OpChanges(deck=True)):
                gui_hooks.operation_did_execute(changes, None)
            wait_until(lambda: snapshots and self.options_button().isEnabled(), "first burst read")
            QTest.qWait(100)
            assert len(snapshots) == 1

            try:
                gui_hooks.operation_did_execute(OpChanges(deck=True), None)
                wait_until(captured.is_set, "held background snapshot")
                # Its database read has finished. Apply two edits while the captured
                # snapshot is still held so the first read cannot include either edit.
                for path in ("Burst Interim", "Burst After"):
                    changes = col.decks.rename(deck, path)
                    gui_hooks.operation_did_execute(changes, None)
            finally:
                release.set()
            wait_until(lambda: "Burst After" in text_rows(self.details), "newest deck name")
            QTest.qWait(100)
            assert len(snapshots) == 3
            assert "Burst Before" not in text_rows(self.details)
            assert "Burst Interim" not in text_rows(self.details)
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
        from anki_deck_preset_manager import dialog

        col = self.mw.col
        path = "Fallback Timer Deck"
        did = add_deck(
            col, path, DEFAULT_DECK_CONF_ID, newLimit=15,
            newLimitToday={"limit": 5, "today": col.sched.today},
        )
        read_inventory = dialog.read_inventory
        first_read = True

        def short_first_cutoff(collection):
            nonlocal first_read
            inventory = read_inventory(collection)
            if first_read:
                first_read = False
                # Allow time to inspect the first snapshot and age the saved override.
                return replace(inventory, day_cutoff=ceil(time.time()) + 2)
            return inventory

        with (
            patch.object(dialog, "read_inventory", short_first_cutoff),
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

    def open_source_picker(self):
        menu = self.dialog.findChild(QMenuBar)
        tools = next(action.menu() for action in menu.actions() if action.text() == "Tools")
        action = next(
            (action for action in tools.actions() if action.text() == "Preview Preset Sources…"),
            None,
        )
        assert action is not None and action.isEnabled(), "The Tools menu needs the source preview"
        QTest.mouseClick(
            menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(tools.menuAction()).center(),
        )
        wait_until(tools.isVisible, "manager Tools menu")
        QTest.mouseClick(
            tools, Qt.MouseButton.LeftButton, pos=tools.actionGeometry(action).center(),
        )
        return wait_until(
            lambda: next(
                (child for child in self.dialog.findChildren(QDialog)
                 if child.windowTitle() == "Preview Preset Sources" and child.isVisible()),
                None,
            ),
            "the source picker",
        )

    def source_picker(self):
        def rows(picker, name):
            return next(
                view for view in picker.findChildren(QListWidget)
                if view.accessibleName() == name
            )

        def by_name(view):
            return {view.item(i).text(): view.item(i) for i in range(view.count())}

        def check(view, name, checked=True):
            state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            by_name(view)[name].setCheckState(state)

        profile = "Source Picker Test"
        self.mw.pm.create(profile)
        self.switch_profile(profile)
        col = self.mw.col
        add_example(col)

        extra_path = "Trips::Vocabulary"
        extra = add_deck(col, extra_path, DEFAULT_DECK_CONF_ID)
        art = col.decks.add_config_returning_id("Shared Classes")
        math = col.decks.add_config_returning_id("Shared Classes")
        literal_name = col.decks.add_config_returning_id("Shared Classes — Math")
        for path, preset in (("Art", art), ("Math", math), ("Science", literal_name)):
            add_deck(col, path, preset)
        unused_duplicates = [
            col.decks.add_config_returning_id("Unused Classes") for _ in range(2)
        ]
        before_decks = {deck["id"]: deck for deck in col.decks.all()}
        before_configs = {config["id"]: config for config in col.decks.all_config()}
        self.open_inventory(count=len(before_configs))
        picker = self.open_source_picker()
        assert {view.accessibleName() for view in picker.findChildren(QListWidget)} == {
            "Source presets", "Contributing decks",
        }
        assert not picker.findChildren(QCheckBox)
        presets = rows(picker, "Source presets")
        contributions = rows(picker, "Contributing decks")
        assert contributions.selectionMode() == QAbstractItemView.SelectionMode.NoSelection
        search = next(edit for edit in picker.findChildren(QLineEdit)
                      if edit.accessibleName() == "Search presets")
        select_all = next(button for button in picker.findChildren(QPushButton)
                          if button.text() == "Select all")

        def visible_presets():
            return [name for name, item in by_name(presets).items() if not item.isHidden()]
        empty = next(
            label for label in picker.findChildren(QLabel)
            if label.text() == "No contributing decks."
        )
        assert empty.isVisible() and contributions.count() == 0

        check(presets, "Unassigned")
        assert empty.isVisible() and contributions.count() == 0
        check(presets, "Unassigned", False)
        for label, path in (
            ("Shared Classes — Art", "Art"),
            (f"Shared Classes — Math (ID {math})", "Math"),
            (f"Shared Classes — Math (ID {literal_name})", "Science"),
        ):
            assert label in by_name(presets), "Same-named presets need visible deck context"
            check(presets, label)
            assert list(by_name(contributions)) == [path]
            check(presets, label, False)
        for preset_id in unused_duplicates:
            label = f"Unused Classes — No assigned decks (ID {preset_id})"
            check(presets, label)
            assert empty.isVisible() and contributions.count() == 0
            check(presets, label, False)

        search.setText("aRt")
        assert visible_presets() == [], "Search should ignore generated deck context"
        search.setText("sHaReD cLaSsEs")
        assert visible_presets() == [
            "Shared Classes — Art",
            f"Shared Classes — Math (ID {math})",
            f"Shared Classes — Math (ID {literal_name})",
        ]
        search.clear()
        check(presets, "Default")
        assert list(by_name(contributions)) == ["Languages", extra_path]
        for item in by_name(contributions).values():
            assert not item.flags() & (Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsUserCheckable)
        search.setText("  rEvIeW  ")
        assert visible_presets() == ["Language Review", "Travel Review"]
        select_all.click()
        all_contributions = [
            "Languages", "Languages::French", "Languages::French::Vocabulary",
            "Trips", "Trips::Phrases", extra_path,
        ]
        assert list(by_name(contributions)) == all_contributions
        search.setText("no matching preset")
        assert visible_presets() == [] and not select_all.isEnabled()
        assert list(by_name(contributions)) == all_contributions
        search.clear()
        actual_checks = {
            name for name, item in by_name(presets).items()
            if item.checkState() == Qt.CheckState.Checked
        }
        assert actual_checks == {"Default", "Language Review", "Travel Review"}
        self.check_window_transitions(
            picker, lambda: self.assert_source_paths(contributions, all_contributions),
        )
        picker.showMaximized()
        assert self.open_source_picker() is picker and picker.isMaximized()
        picker.showMinimized()
        wait_until(picker.isMinimized, "picker to minimize before reopening")
        assert self.open_source_picker() is picker
        wait_until(lambda: not picker.isMinimized(), "Tools to restore the existing picker")
        picker.showNormal()

        assert {deck["id"]: deck for deck in col.decks.all()} == before_decks
        assert {config["id"]: config for config in col.decks.all_config()} == before_configs

        check(presets, "Language Review", False)
        check(presets, "Travel Review", False)
        search.setText("Review")
        renamed = "Trips::Review Vocabulary"
        rename_deck(parent=self.mw, deck_id=extra, new_name=renamed).run_in_background()
        wait_until(lambda: renamed in by_name(contributions), "renamed source in the open picker")
        assert by_name(presets)["Default"].isHidden()
        assert by_name(presets)["Default"].checkState() == Qt.CheckState.Checked
        assert visible_presets() == ["Language Review", "Travel Review"]
        remove_decks(parent=self.mw, deck_ids=[extra], deck_name=renamed).run_in_background()
        wait_until(lambda: renamed not in by_name(contributions), "deleted source removed from picker")
        assert list(by_name(contributions)) == ["Languages"]

        search.clear()
        check(presets, "Default", False)
        previous_count = presets.count()
        nested_name = f"Shared Classes — Math (ID {math})"
        nested = col.decks.add_config_returning_id(nested_name)
        add_deck(col, "Geometry", nested)
        gui_hooks.operation_did_execute(OpChanges(deck=True, deck_config=True), None)
        wait_until(lambda: presets.count() == previous_count + 1, "new preset in the open picker")
        assert len(by_name(presets)) == presets.count(), "Generated ID labels must stay distinct"
        for label, path in (
            (f"Shared Classes — Math (ID {math})", "Math"),
            (f"{nested_name} (ID {nested})", "Geometry"),
        ):
            check(presets, label)
            assert list(by_name(contributions)) == [path]
            check(presets, label, False)

        finished = []
        picker.finished.connect(finished.append)
        self.switch_profile("Other Profile")
        assert finished

        self.open_inventory(count=1)
        picker = self.open_source_picker()
        assert list(by_name(rows(picker, "Source presets"))) == ["Default"]
        assert rows(picker, "Contributing decks").count() == 0
        check(rows(picker, "Source presets"), "Default")
        assert list(by_name(rows(picker, "Contributing decks"))) == ["Other Profile Deck"]
        finished = []
        picker.finished.connect(finished.append)
        self.dialog.close()
        assert finished

        self.switch_profile("Inventory Test")

    @staticmethod
    def assert_source_paths(view, paths):
        assert [view.item(index).text() for index in range(view.count())] == paths

    def source_fit(self):
        from anki_deck_preset_manager import source_fit, source_preview

        profile = "Source Fit Test"
        self.mw.pm.create(profile)
        self.switch_profile(profile)
        col = self.mw.col
        biology_preset = col.decks.add_config_returning_id("Biology source")
        biology = add_deck(col, "Biology", biology_preset)
        chemistry_preset = col.decks.add_config_returning_id("Chemistry source")
        chemistry = add_deck(col, "Chemistry", chemistry_preset)
        biology_child = add_deck(col, "Biology::Spring", DEFAULT_DECK_CONF_ID)
        chemistry_child = add_deck(col, "Chemistry::Spring", DEFAULT_DECK_CONF_ID)
        filtered = col.decks.new_deck_legacy(filtered=True)
        filtered["name"] = "Filtered"
        col.decks.add_deck_legacy(filtered)
        add_review_history(col, biology, long_interval_recall=0.30)
        add_review_history(col, chemistry, long_interval_recall=0.35)
        defaults = col.decks.get_deck_configs_for_update(biology).defaults.config
        expected = fit_fsrs(col, "deck:Biology OR deck:Chemistry", defaults).params

        def preset_ids():
            return {config["id"] for config in col.decks.all_config()}

        def assignments():
            return {deck["id"]: deck["conf"] for deck in col.decks.all() if not deck["dyn"]}

        before = preset_ids()
        old_assignments = assignments()
        self.open_inventory(count=len(before))
        picker = self.open_source_picker()
        buttons = {button.text(): button for button in picker.findChildren(QPushButton)}
        fit = buttons["Fit FSRS"]
        cancel = buttons["Cancel Fit"]
        save = buttons["Save Preset"]
        name = next(edit for edit in picker.findChildren(QLineEdit)
                    if edit.accessibleName() == "Preset name")
        search = next(edit for edit in picker.findChildren(QLineEdit)
                      if edit.accessibleName() == "Search presets")
        select_all = buttons["Select all"]
        params = picker.findChild(QPlainTextEdit)
        targets = next(
            (combo for combo in picker.findChildren(QComboBox) if combo.accessibleName() == "Target deck"),
            None,
        )
        assert targets is not None, "A fitted preset needs an optional target deck picker"
        assert not fit.isEnabled() and not save.isVisible()
        presets = next(
            view for view in picker.findChildren(QListWidget)
            if view.accessibleName() == "Source presets"
        )
        search.setText("sOuRcE")
        select_all.click()
        assert fit.isEnabled()
        search.clear()
        scope = next(
            view for view in picker.findChildren(QListWidget)
            if view.accessibleName() == "Contributing decks"
        )
        assert [scope.item(row).text() for row in range(scope.count())] == ["Biology", "Chemistry"]

        entered = Event()
        release = Event()

        def held_fit(collection, selection, shown):
            entered.set()
            assert release.wait(8)
            return source_fit.fit_sources(collection, selection, shown)

        with patch.object(source_preview, "fit_sources", side_effect=held_fit):
            fit.click()
            try:
                wait_until(entered.is_set, "fit to start in the background")
                assert cancel.isVisible() and not save.isVisible()
                cancel.click()
            finally:
                release.set()
            wait_until(fit.isEnabled, "cancelled fit to finish")
        assert not params.isVisible() and preset_ids() == before

        fit.click()
        wait_until(params.isVisible, "fit result to display")
        weights_text = ", ".join(f"{weight:.9g}" for weight in expected)
        assert params.toPlainText() == weights_text
        assert preset_ids() == before
        assert not save.isEnabled()
        assert targets.currentText() == "Leave unassigned"
        assert [targets.itemText(row) for row in range(targets.count())] == [
            "Leave unassigned", "Create new deck…", "Biology::Spring", "Chemistry::Spring", "Default",
        ]
        name.setText("Name retained while choosing")
        for label in ("Biology::Spring", "Chemistry::Spring"):
            targets.setCurrentText(label)
            assert targets.currentText() == label
            assert params.toPlainText() == weights_text and name.text() == "Name retained while choosing"

        def check_fit_preserved():
            self.assert_source_paths(scope, ["Biology", "Chemistry"])
            assert params.toPlainText() == weights_text
            assert name.text() == "Name retained while choosing"
            assert targets.currentText() == "Chemistry::Spring"
            assert save.isEnabled()

        search.setText("cHeMiStRy")
        select_all.click()
        check_fit_preserved()
        search.setText("not a preset")
        assert not select_all.isEnabled()
        check_fit_preserved()
        self.check_window_transitions(picker, check_fit_preserved)
        assert params.isVisible()

        search.setText("Default")
        select_all.click()
        assert not params.isVisible() and not save.isEnabled()
        search.clear()
        next(presets.item(row) for row in range(presets.count())
             if presets.item(row).text() == "Default").setCheckState(Qt.CheckState.Unchecked)
        fit.click()
        wait_until(params.isVisible, "fit after restoring source checks")
        name.setText("Default")
        save.click()
        wait_until(save.isEnabled, "rejected duplicate name to allow editing")
        assert preset_ids() == before and params.isVisible()

        name.setText("Science classes")
        save.click()
        save.click()
        created = wait_until(lambda: preset_ids() - before, "one named preset saved")
        new_id, = created
        wait_until(fit.isEnabled, "picker to finish saving")
        preset = col._backend.get_deck_config(new_id)
        assert preset.name == "Science classes"
        assert preset.config.fsrs_params_6 == expected and preset.config.param_search == ""
        assert assignments() == old_assignments
        assert not col.decks.get_deck_configs_for_update(biology).fsrs

        fit.click()
        wait_until(params.isVisible, "second fit result")
        assert targets.currentText() == "Leave unassigned"
        name.setText("Spring term")
        targets.setCurrentText("Biology::Spring")
        # Edit without a UI refresh to exercise the queued save's own stale check.
        col.decks.rename(biology_child, "Biology::Updated Spring")
        save.click()
        wait_until(
            lambda: targets.currentIndex() == -1 and targets.isEnabled()
            and targets.findText("Biology::Updated Spring") >= 0,
            "the stale target to clear and refresh",
        )
        assert params.isVisible() and params.toPlainText() == weights_text
        assert name.text() == "Spring term" and not save.isEnabled()
        assert any(label.isVisible() and "Choose a target again" in label.text()
                   for label in picker.findChildren(QLabel))
        assert preset_ids() == before | {new_id}
        targets.setCurrentText("Biology::Updated Spring")
        save.click()
        assigned_id, = wait_until(
            lambda: preset_ids() - before - {new_id}, "the refreshed target to be assigned",
        )
        wait_until(fit.isEnabled, "targeted save to finish")
        assert assignments() == {**old_assignments, biology_child: assigned_id}
        assert self.mw.col.decks.get_legacy(chemistry_child)["conf"] == DEFAULT_DECK_CONF_ID
        assert col._backend.get_deck_config(assigned_id).config.param_search == ""

        fit.click()
        wait_until(params.isVisible, "fit result before profile closes")
        name.setText("Another spring term")
        targets.setCurrentText("Chemistry::Spring")
        rename_deck(
            parent=self.mw, deck_id=chemistry_child, new_name="Chemistry::Summer",
        ).run_in_background()
        wait_until(
            lambda: targets.currentIndex() == -1 and targets.findText("Chemistry::Summer") >= 0,
            "the selected target invalidated by a live rename",
        )
        assert params.isVisible() and not save.isEnabled()
        assert name.text() == "Another spring term"
        finished = []
        picker.finished.connect(finished.append)
        self.switch_profile("Other Profile")
        assert finished
        self.switch_profile(profile)
        col = self.mw.col
        assert preset_ids() == before | {new_id, assigned_id}

        small_preset = col.decks.add_config_returning_id("Small source")
        small = add_deck(col, "Small class", small_preset)
        add_deck(col, "Leave unassigned", DEFAULT_DECK_CONF_ID)
        add_review_history(col, small, long_interval_recall=0.20, cards=1, reviews=2)
        self.open_inventory(count=len(before) + 3)
        picker = self.open_source_picker()
        presets = next(
            view for view in picker.findChildren(QListWidget) if view.accessibleName() == "Source presets"
        )
        next(presets.item(row) for row in range(presets.count())
             if presets.item(row).text() == "Small source").setCheckState(Qt.CheckState.Checked)
        next(button for button in picker.findChildren(QPushButton)
             if button.text() == "Fit FSRS").click()
        wait_until(
            lambda: any(label.isVisible() and label.text() == "Anki retained its default FSRS parameters."
                        for label in picker.findChildren(QLabel)),
            "the retained-default disclosure",
        )
        assert preset_ids() == before | {new_id, assigned_id, small_preset}
        targets = next(
            combo for combo in picker.findChildren(QComboBox) if combo.accessibleName() == "Target deck"
        )
        assert targets.currentText() == "Leave unassigned"
        assert targets.findText("Deck — Leave unassigned") > 0
        picker.close()
        self.dialog.close()
        self.switch_profile("Inventory Test")

    def source_new_deck(self):
        profile = "New Deck Fit Test"
        self.mw.pm.create(profile)
        self.switch_profile(profile)
        col = self.mw.col
        source_preset = col.decks.add_config_returning_id("Fit source")
        source = add_deck(col, "Fit source deck", source_preset)
        add_review_history(col, source, long_interval_recall=0.20, cards=1, reviews=2)
        study = add_deck(col, "Study", DEFAULT_DECK_CONF_ID)
        add_deck(col, "Create new deck…", DEFAULT_DECK_CONF_ID)

        def decks():
            return {deck["id"]: deck for deck in col.decks.all()}

        def presets():
            return {config["id"] for config in col.decks.all_config()}

        original_decks = decks()
        original_presets = presets()
        self.open_inventory(count=len(original_presets))
        picker = self.open_source_picker()
        sources = next(
            view for view in picker.findChildren(QListWidget) if view.accessibleName() == "Source presets"
        )
        next(sources.item(row) for row in range(sources.count())
             if sources.item(row).text() == "Fit source").setCheckState(Qt.CheckState.Checked)
        buttons = {button.text(): button for button in picker.findChildren(QPushButton)}
        buttons["Fit FSRS"].click()
        weights = picker.findChild(QPlainTextEdit)
        wait_until(weights.isVisible, "fitted result for a new target")
        original_weights = weights.toPlainText()
        targets = next(
            combo for combo in picker.findChildren(QComboBox) if combo.accessibleName() == "Target deck"
        )
        assert targets.currentText() == "Leave unassigned"
        assert targets.findText("Create new deck…") == 1, "The picker needs a create-new-deck option"
        assert targets.findText("Deck — Create new deck…") > 1
        fields = {field.accessibleName(): field for field in picker.findChildren(QLineEdit)}
        deck_name = fields["New deck name"]
        preset_name = fields["Preset name"]
        save = buttons["Save Preset"]

        assert not deck_name.isVisible()
        targets.setCurrentText("Create new deck…")
        assert deck_name.isVisible() and not save.isEnabled()
        preset_name.setText("Fit for Physics")
        assert not save.isEnabled()
        deck_name.setText("Study::Collision")
        assert save.isEnabled()
        targets.setCurrentText("Deck — Study")
        assert not deck_name.isVisible()
        targets.setCurrentText("Leave unassigned")
        assert not deck_name.isVisible()
        targets.setCurrentText("Create new deck…")
        assert deck_name.isVisible() and deck_name.text() == "Study::Collision"
        assert weights.toPlainText() == original_weights
        assert decks() == original_decks and presets() == original_presets

        # The deck appeared while the picker was open, before Save reached Anki.
        add_deck(col, "Study::Collision", DEFAULT_DECK_CONF_ID)
        original_decks = decks()
        save.click()
        wait_until(
            lambda: any("already exists" in label.text() for label in picker.findChildren(QLabel)),
            "the deck collision to be reported",
        )
        assert weights.isVisible() and weights.toPlainText() == original_weights
        assert decks() == original_decks and presets() == original_presets

        deck_name.setText("::".join(["Study", *(f"Level {index}" for index in range(1, 13))]))
        save.click()
        wait_until(
            lambda: any("at most 11 new deck levels" in label.text()
                        for label in picker.findChildren(QLabel)),
            "the deck nesting limit to be reported",
        )
        assert weights.isVisible() and weights.toPlainText() == original_weights
        assert decks() == original_decks and presets() == original_presets

        deck_name.setText("Study::New parent::Physics")
        save.click()
        save.click()
        leaf = wait_until(lambda: col.decks.id_for_name("Study::New parent::Physics"), "nested deck creation")
        parent = col.decks.id_for_name("Study::New parent")
        wait_until(buttons["Fit FSRS"].isEnabled, "the save operation to finish")
        new_preset, = presets() - original_presets
        assert decks().keys() - original_decks.keys() == {parent, leaf}
        assert decks()[study] == original_decks[study]
        assert decks()[parent]["conf"] == DEFAULT_DECK_CONF_ID
        assert decks()[leaf]["conf"] == new_preset
        saved = col._backend.get_deck_config(new_preset)
        assert saved.name == "Fit for Physics" and saved.config.param_search == ""
        assert ", ".join(f"{weight:.9g}" for weight in saved.config.fsrs_params_6) == original_weights

        picker.close()
        self.dialog.close()
        changes = []

        def record_creation_operation(change, _initiator):
            if change.deck and change.deck_config:
                changes.append(change)

        gui_hooks.operation_did_execute.append(record_creation_operation)
        try:
            undo(parent=self.mw)
            wait_until(lambda: len(changes) == 1, "creation undone")
            assert decks() == original_decks and presets() == original_presets
            redo(parent=self.mw)
            wait_until(lambda: len(changes) == 2, "creation redone")
            assert col.decks.id_for_name("Study::New parent") == parent
            assert col.decks.id_for_name("Study::New parent::Physics") == leaf
            assert decks()[leaf]["conf"] == new_preset and presets() == original_presets | {new_preset}
        finally:
            gui_hooks.operation_did_execute.remove(record_creation_operation)
        self.switch_profile("Inventory Test")

    def removal_action(self):
        menu = self.dialog.findChild(QMenuBar)
        tools = next(action.menu() for action in menu.actions() if action.text() == "Tools")
        return next(action for action in tools.actions() if action.text() == "Remove Unused Presets…")

    def click_removal_menu(self):
        menu = self.dialog.findChild(QMenuBar)
        action = self.removal_action()
        tools = action.parent()
        QTest.mouseClick(
            menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(tools.menuAction()).center(),
        )
        wait_until(tools.isVisible, "manager Tools menu")
        QTest.mouseClick(
            tools, Qt.MouseButton.LeftButton, pos=tools.actionGeometry(action).center(),
        )

    def removal_preview(self, *, after=None):
        preview = wait_until(
            lambda: next(
                (child for child in self.dialog.findChildren(QDialog)
                 if child is not after and child.isVisible()
                 and child.windowTitle() == "Remove Unused Presets"),
                None,
            ),
            "the remove-unused preview",
        )
        items = preview.findChild(QListWidget)
        assert items is not None
        rows = {items.item(i).text(): items.item(i) for i in range(items.count())}
        box = preview.findChild(QDialogButtonBox)
        cancel = box.button(QDialogButtonBox.StandardButton.Cancel)
        remove = next(button for button in box.buttons() if button is not cancel)
        return preview, rows, cancel, remove

    def bulk_remove(self):
        from anki_deck_preset_manager import dialog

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
        read_inventory = dialog.read_inventory

        def hold_snapshot(collection):
            assert release.wait(8)
            return read_inventory(collection)

        with patch.object(dialog, "read_inventory", hold_snapshot):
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
        from anki_deck_preset_manager import dialog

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
        with patch.object(dialog, "remove_unused_presets", side_effect=RuntimeError("Injected removal error")):
            remove.click()
            wait_until(
                lambda: any("Unable to remove" in label.text() for label in self.dialog.findChildren(QLabel))
                and action.isEnabled(),
                "removal error and refreshed inventory",
            )
        assert {config["id"] for config in decks.all_config()} == before

        # Remove all eligible entries so the action remains visible but disabled.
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
            "restore the fixture temporarily and re-enable removal",
        )
        redo(parent=self.mw)
        wait_until(
            lambda: not action.isEnabled() and text_rows(self.presets) == [],
            "disable removal again after Redo",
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
        menu = self.dialog.findChild(QMenuBar)
        tools = next(action.menu() for action in menu.actions() if action.text() == "Tools")
        return next(action for action in tools.actions() if action.text() == "Rename Presets from Deck Names…")

    def rename_preview(self, after=None):
        preview = wait_until(
            lambda: next(
                (window for window in self.dialog.findChildren(QDialog)
                 if window is not after and window.windowTitle() == "Rename Presets from Deck Names"
                 and window.isVisible()),
                None,
            ),
            "the rename preview",
        )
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
            return action.isEnabled() and any(
                label.isVisible() and label.text() == "No presets are eligible to rename."
                for label in self.dialog.findChildren(QLabel)
            )

        wait_until(no_eligible_presets, "the manager's no-eligible message after stale confirmation")
        assert decks.get_config(language["id"])["name"] == "Languages::French"
        assert decks.get_config(travel["id"])["name"] == "Trips"

        action.trigger()
        wait_until(no_eligible_presets, "the manager's no-eligible message on opening the action")
        decks.update_config(language)
        decks.update_config(travel)
        self.dialog.close()

    def profile(self):
        from anki_deck_preset_manager import dialog

        col = self.mw.col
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
        self.removal_action().trigger()
        preview, _, _, _ = self.removal_preview()
        preview_finished = []
        preview.finished.connect(preview_finished.append)
        finished = []
        self.dialog.finished.connect(finished.append)
        unloaded = []
        captured = Event()
        release = Event()
        read_inventory = dialog.read_inventory

        def hold_snapshot(collection):
            snapshot = read_inventory(collection)
            captured.set()
            assert release.wait(8)
            return snapshot

        with patch.object(dialog, "read_inventory", side_effect=hold_snapshot) as reads:
            try:
                gui_hooks.operation_did_execute(OpChanges(deck=True), None)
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
        self.open_inventory(count=1, layout="flat")
        assert text_rows(self.presets) == ["Default"]
        assert self.removal_action().isVisible() and not self.removal_action().isEnabled()
        assert self.rename_action().isVisible() and not self.rename_action().isEnabled()
        assert text_rows(self.presets, 1) == ["1"]
        assert text_rows(self.details) == ["Other Profile Deck"]
        native = self.open_options("Other Profile Deck")
        assert self.web_eval(native, "location.pathname").endswith(f"/{DEFAULT_DECK_ID}")
        native.close()
        wait_until(lambda: self.options_button().isEnabled(), "second profile's refresh")
        self.dialog.close()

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
                "source_picker", "source_fit", "source_new_deck", "bulk_remove", "bulk_remove_stale", "bulk_remove_legacy", "bulk_rename", "rename_matching_names",
                "default_layout", "snapshot", "window_controls", "review_limits", "list", "double_click",
                "guarded_options", "native", "optimize_current_preset", "rollover", "rollover_timer", "deck_layout",
                "external_operations", "operation_bursts", "profile", "layout_persistence",
            ]:
                getattr(desktop, name)()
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
    if checks and "layout_persistence" not in checks:
        return run_desktop(base, checks)

    # Wait for the first process to release Anki's single-instance server.
    command = [sys.executable, "-m", "tests._desktop_check", str(base)]
    status = subprocess.call([*command, "--desktop", *checks])
    for name in ("flat_after_restart", "nested_after_restart"):
        if status:
            return status
        status = subprocess.call([*command, "--restart", name])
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
