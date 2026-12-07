"""Exercise the installed add-on in isolated Anki Desktop profiles."""

from dataclasses import replace
from math import ceil
from pathlib import Path
import shutil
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
from aqt.operations.deck import rename_deck, update_deck_configs
from aqt.profiles import ProfileManager
from aqt.qt import (
    QCheckBox, QComboBox, QItemSelectionModel, QLabel, QLineEdit, QPushButton, QTableWidget,
    QTimer, Qt,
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

    def snapshot(self):
        self.open_inventory()
        assert self.dialog.findChild(QComboBox).currentText() == "All"
        assert self.dialog.findChild(QLineEdit).text() == ""
        assert text_rows(self.presets) == ["Default", "Language Review", "Travel Review", "Unassigned"]
        assert text_rows(self.presets, 1) == ["1", "2", "2", "0"]
        assert self.presets.currentRow() == 0
        assert text_rows(self.details) == ["Languages"]
        self.choose_preset("Language Review")
        assert text_rows(self.details) == ["Languages::French", "Languages::French::Vocabulary"]
        assert text_rows(self.details, 1) == ["This deck: 15\nToday only: 5", "Uses preset"]
        self.choose_preset("Travel Review")
        assert text_rows(self.details, 2) == ["This deck: 0", "Today only: 7"]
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
        toggle = next(
            checkbox for checkbox in self.dialog.findChildren(QCheckBox)
            if checkbox.text() == "Show maximum reviews per day"
        )
        assert toggle.isVisible() and not toggle.isChecked()
        assert self.details.isColumnHidden(2)
        self.choose_preset("Travel Review")
        self.details.selectRow(1)
        path = self.details.item(1, 0)
        assert path.toolTip() == "Trips::Phrases"
        for expected in (True, False, True):
            toggle.click()
            assert toggle.isChecked() == expected
            assert self.details.isColumnHidden(2) != expected
            assert self.details.selectedRanges()[0].topRow() == 1
            assert self.details.item(1, 0).toolTip() == "Trips::Phrases"
            assert text_rows(self.details, 1) == ["Uses preset", "Uses preset"]
            if expected:
                assert text_rows(self.details, 2) == ["This deck: 0", "Today only: 7"]
        self.choose_preset("Language Review")
        assert not self.details.isColumnHidden(2)
        assert text_rows(self.details, 2) == ["Uses preset", "Uses preset"]
        self.dialog.close()
        self.open_inventory()
        assert self.details.isColumnHidden(2)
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
            for column in (0, 1, 2, None):
                self.details.selectRow(0)
                if column == 2:
                    self.dialog.findChild(QCheckBox).click()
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
        from anki_deck_preset_manager import dialog

        with patch.object(dialog, "read_inventory", wraps=dialog.read_inventory) as reads:
            self._check_native_options(reads)

    def _check_native_options(self, reads):
        self.open_inventory(count=len(self.mw.col.decks.all_config()))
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
        add_deck(col, "Refresh Parent::Other", alternate)
        parent = col.decks.id_for_name("Refresh Parent")
        self.open_inventory(count=len(col.decks.all_config()))
        search = self.dialog.findChild(QLineEdit)
        usage = self.dialog.findChild(QComboBox)
        usage.setCurrentText("Used")
        search.setText("  REFRESH  ")
        self.presets.horizontalHeader().sectionClicked.emit(0)
        self.choose_preset("Active Preset")
        self.details.selectRow(0)

        def assert_selection(preset, path):
            assert self.presets.item(self.presets.selectedRanges()[0].topRow(), 0).text() == preset
            assert self.details.item(self.details.selectedRanges()[0].topRow(), 0).text() == path

        def set_preset(deck_id, preset_id, name=None):
            data = col.decks.get_deck_configs_for_update(deck_id)
            config = next(entry.config for entry in data.all_config if entry.config.id == preset_id)
            if name is not None:
                config.name = name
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
        assert search.text() == "  REFRESH  " and usage.currentText() == "Used"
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
        assert search.text() == "  ZED  " and usage.currentText() == "Used"
        self.dialog.close()

    def operation_bursts(self):
        from anki_deck_preset_manager import dialog

        col = self.mw.col
        deck = add_deck(col, "Burst Before", DEFAULT_DECK_CONF_ID)
        self.open_inventory(count=len(col.decks.all_config()))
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
        self.open_inventory(count=len(self.mw.col.decks.all_config()))
        self.choose_preset("Language Review")
        assert text_rows(self.details, 1)[0] == "This deck: 15\nToday only: 5"
        col = self.mw.col
        did = col.decks.id_for_name("Languages::French")
        deck = col.decks.get_legacy(did)
        # The data tests advance Anki's day. Here make the saved value stale
        # directly to exercise the Desktop rollover notification and refresh.
        deck["newLimitToday"]["today"] = col.sched.today + 1
        col.decks.update_dict(deck)
        gui_hooks.day_did_change()
        wait_until(
            lambda: text_rows(self.details, 1)[0] == "This deck: 15",
            "the opened inventory to expire today's limit",
        )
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

        def displayed_limit():
            row = text_rows(self.details).index(path)
            return self.details.item(row, 1).text()

        with (
            patch.object(dialog, "read_inventory", short_first_cutoff),
            patch.object(gui_hooks, "day_did_change", lambda: None),
        ):
            self.open_inventory(count=len(col.decks.all_config()))
            self.choose_preset("Default")
            assert displayed_limit() == "This deck: 15\nToday only: 5"

            # Make the saved day differ from Anki's current day without clearing its value.
            deck = col.decks.get_legacy(did)
            deck["newLimitToday"]["today"] = col.sched.today + 1
            col.decks.update_dict(deck)
            assert displayed_limit() == "This deck: 15\nToday only: 5"

            wait_until(
                lambda: displayed_limit() == "This deck: 15",
                "the fallback timer to clear today's limit and keep the deck limit",
            )
            assert self.dialog.isVisible()
            self.dialog.close()
        col.decks.remove([did])

    def profile(self):
        from anki_deck_preset_manager import dialog

        self.open_inventory(count=len(self.mw.col.decks.all_config()))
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


def main() -> int:
    assert point_version() in (260904, 260905), f"Unexpected Anki version: {aqt.appVersion}"
    base = Path(sys.argv[1]).resolve()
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

    app = aqt._run(["anki", "-b", str(base), "-p", "Inventory Test", "-l", "en"], exec=False)
    assert app is not None
    status = 1

    def check():
        nonlocal status
        try:
            desktop = DesktopCheck(base)
            for name in sys.argv[2:] or [
                "snapshot", "window_controls", "review_limits", "list", "double_click",
                "guarded_options", "native", "rollover", "rollover_timer",
                "external_operations", "operation_bursts", "profile",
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


if __name__ == "__main__":
    sys.exit(main())
