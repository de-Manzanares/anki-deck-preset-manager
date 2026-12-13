"""Desktop checks for browser."""

from __future__ import annotations

from typing import TYPE_CHECKING
from dataclasses import replace
from math import ceil
from threading import Event
import time
from unittest.mock import patch

from anki.collection import OpChanges
from anki.decks import DEFAULT_DECK_CONF_ID, UpdateDeckConfigs
from aqt import gui_hooks
from aqt.deckoptions import DeckOptionsDialog
from aqt.operations.card import set_card_deck
from aqt.operations.collection import redo, undo
from aqt.operations.deck import rename_deck, update_deck_configs
from aqt.operations.note import add_note, remove_notes
from aqt.qt import (
    QCheckBox, QComboBox, QLabel, QLineEdit, QMenuBar,
    QPushButton, QTreeWidget, Qt,
)
from PyQt6.QtTest import QTest

from tests.desktop_helpers import basic_note, text_rows, wait_until
from tests.fixtures import add_deck

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def snapshot(desktop: DesktopCheck):
    desktop.open_inventory(layout="flat")
    assert desktop.dialog.findChild(QComboBox) is None
    assert not any("Usage" in label.text() for label in desktop.dialog.findChildren(QLabel))
    assert not any(
        button.text() == "Remove All Unused…" for button in desktop.dialog.findChildren(QPushButton)
    )
    menu = desktop.dialog.findChild(QMenuBar)
    assert [action.text() for action in menu.actions()] == ["View"]
    assert desktop.dialog.findChild(QLineEdit).text() == ""
    assert text_rows(desktop.presets) == ["Default", "Language Review", "Travel Review", "Unassigned"]
    assert text_rows(desktop.presets, 1) == ["1", "2", "2", "0"]
    assert desktop.presets.currentRow() == 0
    assert text_rows(desktop.details) == ["Languages"]
    assert text_rows(desktop.details, 1) == ["20 · Preset"]
    desktop.choose_preset("Language Review")
    assert text_rows(desktop.details) == ["Languages::French", "Languages::French::Vocabulary"]
    assert text_rows(desktop.details, 1) == [
        "5 · Today only\n15 · This deck (resumes next study day)", "23 · Preset",
    ]
    desktop.choose_preset("Travel Review")
    assert text_rows(desktop.details, 1) == ["0 · This deck", "0 · Today only"]
    desktop.dialog.close()


def window_controls(desktop: DesktopCheck):
    desktop.open_inventory()
    desktop.check_window_transitions(desktop.dialog)
    initial = desktop.dialog.size()
    desktop.dialog.resize(initial.width() + 50, initial.height() + 40)
    assert desktop.dialog.size() != initial
    desktop.dialog.close()


def review_limits(desktop: DesktopCheck):
    desktop.open_inventory(layout="flat")
    assert not any(
        checkbox.isVisible() for checkbox in desktop.dialog.findChildren(QCheckBox)
        if checkbox.text() == "Show maximum reviews per day"
    )
    assert desktop.details.isColumnHidden(2)
    desktop.choose_preset("Travel Review")
    assert desktop.details.isColumnHidden(2)
    assert text_rows(desktop.details, 2) == ["0 · This deck", "7 · Today only"]
    desktop.choose_preset("Language Review")
    assert desktop.details.isColumnHidden(2)
    assert text_rows(desktop.details, 2) == ["190 · Preset", "190 · Preset"]
    desktop.dialog.close()


def preset_list(desktop: DesktopCheck):
    col = desktop.mw.col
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

    desktop.open_inventory(count=7, layout="flat")
    assert [
        desktop.presets.horizontalHeaderItem(column).text()
        for column in range(desktop.presets.columnCount())
    ] == ["Preset", "Decks", "Cards"]
    assert all(
        desktop.presets.item(row, 2).textAlignment() & Qt.AlignmentFlag.AlignRight
        for row in range(desktop.presets.rowCount())
    )
    assert text_rows(desktop.presets) == [
        "Bulk", "Default", "Language Review", "paired.+", "Paired.+", "Travel Review", "Unassigned",
    ]
    search = desktop.dialog.findChild(QLineEdit)
    header = desktop.presets.horizontalHeader()
    desktop.choose_preset("Travel Review")

    def click_header(column):
        point = header.rect().center()
        point.setX(header.sectionViewportPosition(column) + header.sectionSize(column) // 2)
        QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=point)

    click_header(1)
    assert text_rows(desktop.presets, 1) == ["0", "0", "0", "1", "2", "2", "10"]
    assert text_rows(desktop.presets)[4:6] == ["Language Review", "Travel Review"]
    assert text_rows(desktop.presets)[desktop.presets.currentRow()] == "Travel Review"
    click_header(1)
    assert text_rows(desktop.presets, 1) == ["10", "2", "2", "1", "0", "0", "0"]
    assert text_rows(desktop.presets)[1:3] == ["Language Review", "Travel Review"]
    assert text_rows(desktop.presets)[desktop.presets.currentRow()] == "Travel Review"

    click_header(2)
    assert header.sortIndicatorSection() == 2
    assert header.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
    assert text_rows(desktop.presets, 2) == ["0", "0", "0", "0", "2", "2", "10"]
    assert text_rows(desktop.presets) == [
        "Default", "paired.+", "Paired.+", "Unassigned", "Language Review", "Travel Review", "Bulk",
    ]
    assert text_rows(desktop.presets)[desktop.presets.currentRow()] == "Travel Review"

    click_header(2)
    assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
    assert text_rows(desktop.presets, 2) == ["10", "2", "2", "0", "0", "0", "0"]
    assert text_rows(desktop.presets) == [
        "Bulk", "Language Review", "Travel Review", "Default", "paired.+", "Paired.+", "Unassigned",
    ]
    assert text_rows(desktop.presets)[desktop.presets.currentRow()] == "Travel Review"

    search_query = "  FRENCH::VOCAB  "
    search.setText(search_query)
    click_header(2)
    assert header.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
    assert search.text() == search_query
    assert text_rows(desktop.presets) == ["Language Review"]
    assert text_rows(desktop.presets, 1) == ["2"]
    assert text_rows(desktop.presets, 2) == ["2"]
    assert desktop.presets.currentRow() == 0
    assert text_rows(desktop.details) == ["Languages::French", "Languages::French::Vocabulary"]
    search.setText("no matching preset")
    assert not desktop.presets.selectedItems()
    assert desktop.details.rowCount() == 0
    labels = desktop.dialog.findChildren(QLabel)
    assert any("No presets match" in label.text() for label in labels)
    search.setText("ASSIGNED")
    assert text_rows(desktop.presets) == ["Unassigned"]
    assert text_rows(desktop.presets, 1) == ["0"]
    assert any("No decks use this preset" in label.text() for label in labels)
    assert not desktop.options_button().isVisible()

    search.setText(".+")
    assert text_rows(desktop.presets) == ["paired.+", "Paired.+"]
    search.clear()
    click_header(0)
    click_header(0)
    assert text_rows(desktop.presets) == [
        "Unassigned", "Travel Review", "paired.+", "Paired.+", "Language Review", "Default", "Bulk",
    ]
    desktop.dialog.close()
    col.remove_notes(note_ids)


def double_click(desktop: DesktopCheck):
    desktop.open_inventory(count=len(desktop.mw.col.decks.all_config()), layout="flat")
    desktop.choose_preset("Language Review")
    path = "Languages::French::Vocabulary"
    did = desktop.mw.col.decks.id_for_name(path)
    opened = []
    gui_hooks.deck_options_did_load.append(opened.append)
    try:
        desktop.details.cellDoubleClicked.emit(1, 2)
        assert not desktop.visible_options()
        for column in (0, None):
            desktop.details.selectRow(0)
            if column is None:
                # The signal carries the target independently of the current selection.
                desktop.details.cellDoubleClicked.emit(1, 0)
            else:
                point = desktop.details.visualItemRect(desktop.details.item(1, column)).center()
                QTest.mouseClick(desktop.details.viewport(), Qt.MouseButton.LeftButton, pos=point)
                QTest.mouseDClick(desktop.details.viewport(), Qt.MouseButton.LeftButton, pos=point)
            native = wait_until(lambda: opened and opened[-1], f"Deck Options from column {column}")
            assert len(opened) == 1
            assert isinstance(native, DeckOptionsDialog)
            assert desktop.web_eval(native, "location.pathname").endswith(f"/{did}")
            desktop.details.cellDoubleClicked.emit(0, 0)
            desktop.options_button().clicked.emit(False)
            assert desktop.visible_options() == [native]
            native.close()
            wait_until(lambda: desktop.options_button().isEnabled(), "inventory refresh after cancel")
            opened.clear()
    finally:
        gui_hooks.deck_options_did_load.remove(opened.append)
    desktop.dialog.close()


def external_operations(desktop: DesktopCheck):
    col = desktop.mw.col
    primary = col.decks.add_config_returning_id("Active Preset")
    alternate = col.decks.add_config_returning_id("Zebra Preset")
    target = add_deck(col, "Refresh Parent::Before", primary)
    sibling = add_deck(col, "Refresh Parent::Middle", primary)
    other = add_deck(col, "Refresh Parent::Other", alternate)
    parent = col.decks.id_for_name("Refresh Parent")
    desktop.open_inventory(count=len(col.decks.all_config()), layout="flat")
    search = desktop.dialog.findChild(QLineEdit)
    search.setText("  REFRESH  ")
    desktop.presets.horizontalHeader().sectionClicked.emit(0)
    desktop.choose_preset("Active Preset")
    desktop.details.selectRow(0)

    def assert_selection(preset, path):
        assert desktop.presets.item(desktop.presets.selectedRanges()[0].topRow(), 0).text() == preset
        assert desktop.details.item(desktop.details.selectedRanges()[0].topRow(), 0).text() == path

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
        update_deck_configs(parent=desktop.mw, input=request).run_in_background()

    rename_deck(
        parent=desktop.mw, deck_id=target, new_name="Refresh Parent::Zed"
    ).run_in_background()
    wait_until(
        lambda: text_rows(desktop.details) == ["Refresh Parent::Middle", "Refresh Parent::Zed"],
        "renamed deck in the open inventory",
    )
    assert_selection("Active Preset", "Refresh Parent::Zed")

    rename_deck(
        parent=desktop.mw, deck_id=parent, new_name="Renamed Refresh Parent"
    ).run_in_background()
    path = "Renamed Refresh Parent::Zed"
    wait_until(
        lambda: text_rows(desktop.details) == ["Renamed Refresh Parent::Middle", path],
        "descendant paths following the ancestor rename",
    )
    assert_selection("Active Preset", path)

    set_preset(sibling, primary, "Zulu Preset")
    wait_until(
        lambda: text_rows(desktop.presets) == ["Zulu Preset", "Zebra Preset", "Default"],
        "renamed preset in descending name order",
    )
    assert search.text() == "  REFRESH  "
    assert_selection("Zulu Preset", path)
    search.setText("  ZED  ")
    assert text_rows(desktop.presets) == ["Zulu Preset"]

    set_preset(target, alternate)
    wait_until(lambda: text_rows(desktop.presets) == ["Zebra Preset"], "new assignment in search")
    assert text_rows(desktop.presets, 1) == ["2"]
    assert path in text_rows(desktop.details)
    undo(parent=desktop.mw)
    wait_until(lambda: text_rows(desktop.presets) == ["Zulu Preset"], "undone assignment in search")
    assert text_rows(desktop.presets, 1) == ["2"]
    assert path in text_rows(desktop.details)
    redo(parent=desktop.mw)
    wait_until(lambda: text_rows(desktop.presets) == ["Zebra Preset"], "redone assignment in search")
    assert text_rows(desktop.presets, 1) == ["2"]
    assert path in text_rows(desktop.details)
    assert search.text() == "  ZED  "
    desktop.details.selectRow(text_rows(desktop.details).index(path))

    layout, close = desktop.settings("Flat")
    layout.setCurrentText("Nested")
    close.click()
    tree = desktop.dialog.findChild(QTreeWidget)
    assert tree.selectedItems()[0].toolTip(0) == path
    ancestor = "Nested Refresh Parent"
    rename_deck(parent=desktop.mw, deck_id=parent, new_name=ancestor).run_in_background()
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
    assert text_rows(desktop.presets) == ["Zebra Preset"]

    set_preset(other, alternate, new_per_day=41)
    wait_until(
        lambda: tree.selectedItems()[0].text(1) == "41 · Preset",
        "the edited preset's new-card limit in Nested",
    )
    assert tree.selectedItems()[0].toolTip(0) == path
    assert text_rows(desktop.presets) == ["Zebra Preset"]
    assert search.text() == "  NESTED REFRESH PARENT::ZED  "

    opened = []
    gui_hooks.deck_options_did_load.append(opened.append)
    try:
        desktop.options_button().click()
        native = wait_until(lambda: opened and opened[-1], "refreshed nested Deck Options")
        assert desktop.web_eval(native, "location.pathname").endswith(f"/{target}")
        native.close()
        wait_until(desktop.options_button().isEnabled, "nested inventory after Deck Options")
    finally:
        gui_hooks.deck_options_did_load.remove(opened.append)

    layout, close = desktop.settings("Nested")
    layout.setCurrentText("Flat")
    close.click()
    assert_selection("Zebra Preset", path)
    assert desktop.new_limit(path) == "41 · Preset"
    desktop.dialog.close()


def card_count_operations(desktop: DesktopCheck):
    from anki_deck_preset_manager import browser

    col = desktop.mw.col
    source = col.decks.id_for_name("Languages::French")
    destination = col.decks.id_for_name("Trips")
    desktop.open_inventory(count=len(col.decks.all_config()), layout="flat")
    desktop.choose_preset("Language Review")
    baseline = desktop.preset_card_counts()
    assigned_paths = text_rows(desktop.details)

    def wait_for_totals(language, travel, description):
        expected = baseline | {
            "Language Review": baseline["Language Review"] + language,
            "Travel Review": baseline["Travel Review"] + travel,
        }
        wait_until(lambda: desktop.preset_card_counts() == expected, description)
        assert text_rows(desktop.presets)[desktop.presets.currentRow()] == "Language Review"

    note = basic_note(col, "Browser live card count")
    add_note(parent=desktop.mw, note=note, target_deck_id=source).run_in_background()
    wait_for_totals(1, 0, "counts after native card addition")

    with patch.object(
        browser, "read_browser_snapshot", side_effect=RuntimeError("test read failure")
    ):
        gui_hooks.operation_did_execute(OpChanges(card=True), None)
        wait_until(
            lambda: any(label.text() == "Unable to load deck presets."
                        for label in desktop.dialog.findChildren(QLabel)),
            "the Browser read error",
        )
        assert not desktop.preset_card_counts() and desktop.details.rowCount() == 0

    gui_hooks.operation_did_execute(OpChanges(card=True), None)
    expected = baseline | {"Language Review": baseline["Language Review"] + 1}
    wait_until(lambda: desktop.preset_card_counts() == expected, "the Browser recovers its card counts")
    desktop.choose_preset("Language Review")
    assert text_rows(desktop.details) == assigned_paths

    set_card_deck(
        parent=desktop.mw, card_ids=note.card_ids(), deck_id=destination
    ).run_in_background()
    wait_for_totals(0, 1, "counts after native card move")
    remove_notes(parent=desktop.mw, note_ids=[note.id]).run_in_background()
    wait_for_totals(0, 0, "counts after native card deletion")
    undo(parent=desktop.mw)
    wait_for_totals(0, 1, "counts after native deletion Undo")
    undo(parent=desktop.mw)
    wait_for_totals(1, 0, "counts after native move Undo")
    undo(parent=desktop.mw)
    wait_for_totals(0, 0, "counts after native addition Undo")
    desktop.dialog.close()


def operation_bursts(desktop: DesktopCheck):
    from anki_deck_preset_manager import browser

    col = desktop.mw.col
    deck = add_deck(col, "Burst Before", DEFAULT_DECK_CONF_ID)
    desktop.open_inventory(count=len(col.decks.all_config()), layout="flat")
    desktop.choose_preset("Default")
    cards_before = desktop.preset_card_counts()["Default"]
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
        wait_until(lambda: snapshots and desktop.options_button().isEnabled(), "first burst read")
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
        wait_until(lambda: "Burst After" in text_rows(desktop.details), "newest deck name")
        QTest.qWait(100)
        assert len(snapshots) == 3
        assert "Burst Before" not in text_rows(desktop.details)
        assert desktop.preset_card_counts()["Default"] == cards_before + 1
    desktop.dialog.close()
    col.decks.remove([deck])


def rollover(desktop: DesktopCheck):
    desktop.open_inventory(count=len(desktop.mw.col.decks.all_config()), layout="flat")
    phrases = "Trips::Phrases"
    french = "Languages::French"
    desktop.choose_preset("Travel Review")
    assert desktop.new_limit(phrases) == "0 · Today only"
    desktop.choose_preset("Language Review")
    assert desktop.new_limit(french) == "5 · Today only\n15 · This deck (resumes next study day)"
    col = desktop.mw.col
    # The data tests advance Anki's day. Here make the saved value stale
    # directly to exercise the Desktop rollover notification and refresh.
    for path in (french, phrases):
        deck = col.decks.get_legacy(col.decks.id_for_name(path))
        deck["newLimitToday"]["today"] = col.sched.today - 1
        col.decks.update_dict(deck)
    gui_hooks.day_did_change()
    wait_until(
        lambda: desktop.new_limit(french) == "15 · This deck",
        "the opened inventory to restore the persistent limit",
    )
    desktop.choose_preset("Travel Review")
    assert desktop.new_limit(phrases) == "29 · Preset"
    desktop.dialog.close()


def rollover_timer(desktop: DesktopCheck):
    from anki_deck_preset_manager import browser

    col = desktop.mw.col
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
        desktop.open_inventory(count=len(col.decks.all_config()), layout="flat")
        desktop.choose_preset("Default")
        assert desktop.new_limit(path) == "5 · Today only\n15 · This deck (resumes next study day)"

        # Make the saved day differ from Anki's current day without clearing its value.
        deck = col.decks.get_legacy(did)
        deck["newLimitToday"]["today"] = col.sched.today - 1
        col.decks.update_dict(deck)
        assert desktop.new_limit(path) == "5 · Today only\n15 · This deck (resumes next study day)"

        wait_until(
            lambda: desktop.new_limit(path) == "15 · This deck",
            "the fallback timer to clear today's limit and keep the deck limit",
        )
        assert desktop.dialog.isVisible()
        desktop.dialog.close()
    col.decks.remove([did])
