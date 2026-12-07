"""Exercise the installed add-on in isolated Anki Desktop profiles."""

from dataclasses import replace
from math import ceil
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback
from unittest.mock import patch

import anki.lang
from anki.collection import Collection
from anki.decks import DEFAULT_DECK_CONF_ID, DEFAULT_DECK_ID
from anki.utils import point_version
import aqt
from aqt import gui_hooks
from aqt.deckoptions import DeckOptionsDialog
from aqt.profiles import ProfileManager
from aqt.qt import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QItemSelectionModel, QLabel, QLineEdit,
    QMenuBar, QPalette, QPushButton, QTableWidget, QTimer, QTreeWidget, Qt,
)
from PyQt6.QtTest import QTest

from tests.fixtures import add_deck, add_example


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

    def open_inventory(self, count=4):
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
        self.open_inventory()
        assert self.dialog.findChild(QComboBox).currentText() == "All"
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
        flags = self.dialog.windowFlags()
        assert flags & Qt.WindowType.WindowMinimizeButtonHint
        assert flags & Qt.WindowType.WindowMaximizeButtonHint
        assert flags & Qt.WindowType.WindowCloseButtonHint
        assert not self.dialog.isModal()
        initial = self.dialog.size()
        self.dialog.resize(initial.width() + 50, initial.height() + 40)
        assert self.dialog.size() != initial
        self.dialog.close()

    def review_limits(self):
        self.open_inventory()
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

        self.open_inventory(count=7)
        assert text_rows(self.presets) == [
            "Bulk", "Default", "Language Review", "paired.+", "Paired.+", "Travel Review", "Unassigned",
        ]
        search = self.dialog.findChild(QLineEdit)
        usage = self.dialog.findChild(QComboBox)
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

        usage.setCurrentText("Used")
        search.setText("  FRENCH::VOCAB  ")
        assert text_rows(self.presets) == ["Language Review"]
        assert text_rows(self.presets, 1) == ["2"]
        assert self.presets.currentRow() == 0
        assert text_rows(self.details) == ["Languages::French", "Languages::French::Vocabulary"]
        usage.setCurrentText("Unused")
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
        usage.setCurrentText("All")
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
        self.open_inventory(count=len(self.mw.col.decks.all_config()))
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
        self.open_inventory(count=len(col.decks.all_config()))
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
        self.open_inventory(count=len(self.mw.col.decks.all_config()))
        self.choose_preset("Language Review")
        path = "Languages::French::Vocabulary"
        did = self.mw.col.decks.id_for_name(path)
        before = {deck["id"]: deck for deck in self.mw.col.decks.all()}
        native = self.open_options(path, move_focus=True)
        assert self.web_eval(native, "location.pathname").endswith(f"/{did}")
        choice = "document.querySelector('.button-bar [role=combobox]')"
        assert "Language Review" in self.web_eval(native, f"{choice}.textContent")
        native.close()
        wait_until(lambda: self.options_button().isEnabled(), "inventory refresh after cancel")
        assert {deck["id"]: deck for deck in self.mw.col.decks.all()} == before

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

    def rollover(self):
        self.open_inventory(count=len(self.mw.col.decks.all_config()))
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
            self.open_inventory(count=len(col.decks.all_config()))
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

    def profile(self):
        self.open_inventory(count=len(self.mw.col.decks.all_config()))
        finished = []
        self.dialog.finished.connect(finished.append)
        unloaded = []
        self.mw.unloadProfile(lambda: unloaded.append(True))
        wait_until(lambda: unloaded, "profile unload")
        assert finished and self.mw.col is None and not self.action.isEnabled()

        self.mw.pm.openProfile("Other Profile")
        assert self.mw.pm.name == "Other Profile"
        loaded = []
        self.mw.loadProfile(lambda: loaded.append(True))
        wait_until(lambda: loaded, "second profile load")
        assert Path(self.mw.col.path).is_relative_to(self.base / "Other Profile")
        self.open_inventory(count=1)
        assert text_rows(self.presets) == ["Default"]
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

    def deck_layout(self):
        col = self.mw.col
        count = len(col.decks.all_config())
        self.open_inventory(count=count)
        self.choose_preset("Language Review")
        self.settings("Flat")[1].click()
        assert self.details.isVisible()
        self.dialog.close()

        addon = "anki_deck_preset_manager"
        self.mw.addonManager.writeConfig(addon, {"deck_layout": ["invalid"], "other": 1})
        preset_name = "Layout Test"
        preset = col.decks.add_config(preset_name)
        preset["new"]["perDay"] = 37
        col.decks.update_config(preset)
        preset_id = preset["id"]
        french_id = add_deck(
            col, "Paths::French", preset_id, newLimit=15,
            newLimitToday={"limit": 5, "today": col.sched.today},
        )
        first_path = "Paths::French::Vocabulary"
        first_id = add_deck(col, first_path, preset_id)
        duplicate_path = "Paths::Spanish::Vocabulary"
        duplicate_id = add_deck(
            col, duplicate_path, preset_id, newLimitToday={"limit": 0, "today": col.sched.today},
        )
        self.open_inventory(count=count + 1)
        self.choose_preset(preset_name)
        layout, close = self.settings("Flat")
        assert self.details.isVisible()
        assert self.details.item(2, 0).toolTip() == duplicate_path
        expected_limits = [
            "5 · Today only\n15 · This deck (resumes next study day)",
            "37 · Preset",
            "0 · Today only",
        ]
        assert text_rows(self.details, 1) == expected_limits
        assert self.details.isColumnHidden(2)
        hidden_reviews = text_rows(self.details, 2)
        close.click()
        self.details.selectRow(2)

        layout, close = self.settings("Flat")
        layout.setCurrentText("Nested")
        tree = self.dialog.findChild(QTreeWidget)
        assert tree.isVisible() and not self.details.isVisible()
        close.click()
        assert self.mw.addonManager.getConfig(addon)["other"] == 1
        assert text_rows(self.presets)[self.presets.currentRow()] == preset_name
        assert text_rows(self.presets, 1)[self.presets.currentRow()] == "3"
        assert tree.topLevelItemCount() == 1
        root = tree.topLevelItem(0)
        assert root.text(0) == "Paths" and root.isExpanded() and root.childCount() == 2
        french, spanish = root.child(0), root.child(1)
        assert (french.text(0), spanish.text(0)) == ("French", "Spanish")
        assert french.isExpanded() and spanish.isExpanded()
        first_leaf, second_leaf = french.child(0), spanish.child(0)
        assert first_leaf.text(0) == second_leaf.text(0) == "Vocabulary"
        assert first_leaf.toolTip(0) == first_path
        assert second_leaf.toolTip(0) == duplicate_path
        assert tree.selectedItems() == [second_leaf]
        assigned = (french, first_leaf, second_leaf)
        assert [item.text(1) for item in assigned] == expected_limits
        assert tree.isColumnHidden(2)
        assert [item.text(2) for item in assigned] == hidden_reviews
        assert not any(
            checkbox.isVisible() for checkbox in self.dialog.findChildren(QCheckBox)
            if checkbox.text() == "Show maximum reviews per day"
        )
        assert tree.visualItemRect(french).height() > tree.visualItemRect(first_leaf).height()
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

        layout, close = self.settings("Nested")
        layout.setCurrentText("Flat")
        close.click()
        assert self.details.isVisible() and not tree.isVisible()
        assert self.details.item(self.details.currentRow(), 0).text() == duplicate_path
        assert text_rows(self.details, 1) == ["15 · This deck", "37 · Preset", "37 · Preset"]
        assert self.details.isColumnHidden(2)
        assert text_rows(self.presets)[self.presets.currentRow()] == preset_name
        search.setText("SPANISH::VOCAB")
        assert text_rows(self.presets) == [preset_name]
        self.dialog.close()
        col.decks.remove([
            first_id, duplicate_id, french_id,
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
        current_profile = self.mw.pm.name
        target = "Inventory Test" if current_profile == "Other Profile" else "Other Profile"
        count = len(self.mw.col.decks.all_config())
        self.open_inventory(count=count)
        layout, close = self.settings("Flat")
        layout.setCurrentText("Nested")
        close.click()
        self.dialog.close()
        self.open_inventory(count=count)
        self.settings("Nested")[1].click()
        self.dialog.close()
        unloaded = []
        self.mw.unloadProfile(lambda: unloaded.append(True))
        wait_until(lambda: unloaded, "profile unload")
        self.mw.pm.openProfile(target)
        loaded = []
        self.mw.loadProfile(lambda: loaded.append(True))
        wait_until(lambda: loaded, "the other profile to load")
        if target == "Inventory Test":
            self.check_saved_nested_layout()
        else:
            self.open_inventory(count=1)
            self.settings("Nested")[1].click()
            assert self.dialog.findChild(QTreeWidget).topLevelItem(0).text(0) == "Other Profile Deck"
            self.dialog.close()

    def layout_after_restart(self):
        assert self.mw.pm.name == "Inventory Test"
        self.check_saved_nested_layout()

    def check_saved_nested_layout(self):
        self.open_inventory(count=len(self.mw.col.decks.all_config()))
        self.choose_preset("Language Review")
        self.settings("Nested")[1].click()
        tree = self.dialog.findChild(QTreeWidget)
        assert tree.isVisible() and not self.details.isVisible()
        assert tree.topLevelItem(0).child(0).text(0) == "French"
        self.dialog.close()


def run_desktop(base: Path, checks: list[str]) -> int:
    assert point_version() in (260904, 260905), f"Unexpected Anki version: {aqt.appVersion}"
    if checks != ["layout_after_restart"]:
        prepare_base(base)

    app = aqt._run(["anki", "-b", str(base), "-p", "Inventory Test", "-l", "en"], exec=False)
    assert app is not None
    status = 1

    def check():
        nonlocal status
        try:
            desktop = DesktopCheck(base)
            for name in checks or [
                "snapshot", "window_controls", "review_limits", "list", "double_click",
                "guarded_options", "native", "rollover", "rollover_timer", "deck_layout",
                "profile", "layout_persistence",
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


def main() -> int:
    base = Path(sys.argv[1]).resolve()
    checks = sys.argv[2:]
    if checks[:1] == ["--desktop"]:
        return run_desktop(base, checks[1:])
    if checks and "layout_persistence" not in checks:
        return run_desktop(base, checks)

    # Wait for the first process to release Anki's single-instance server.
    command = [sys.executable, "-m", "tests.desktop_check", str(base), "--desktop"]
    status = subprocess.call([*command, *checks])
    return status or subprocess.call([*command, "layout_after_restart"])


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
        Path(__file__).resolve().parents[1] / "anki_deck_preset_manager",
        Path(pm.addonFolder()) / "anki_deck_preset_manager",
    )


if __name__ == "__main__":
    sys.exit(main())
