"""Desktop checks for layout."""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqt import gui_hooks
from aqt.qt import (
    QCheckBox, QLineEdit, QPalette, QTreeWidget,
)

from tests.desktop_helpers import ADDON, text_rows, wait_until
from tests.fixtures import add_deck

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def default_layout(desktop: DesktopCheck):
    assert "deck_layout" not in desktop.mw.addonManager.addonMeta(ADDON).get("config", {})
    desktop.open_inventory()
    desktop.choose_preset("Language Review")
    desktop.settings("Nested")[1].click()
    tree = desktop.dialog.findChild(QTreeWidget)
    assert tree.isVisible() and not desktop.details.isVisible()
    root = tree.topLevelItem(0)
    assert root.text(0) == "Languages" and root.isExpanded()
    assert root.child(0).text(0) == "French"
    desktop.dialog.close()


def deck_layout(desktop: DesktopCheck):
    col = desktop.mw.col
    count = len(col.decks.all_config())
    desktop.mw.addonManager.writeConfig(ADDON, {"deck_layout": ["invalid"], "other": 1})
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
    desktop.open_inventory(count=count + 1)
    desktop.choose_preset(preset_name)
    layout, close = desktop.settings("Nested")
    tree = desktop.dialog.findChild(QTreeWidget)
    assert tree.isVisible() and not desktop.details.isVisible()
    root = tree.topLevelItem(0)
    assert root.text(0) == "Paths" and root.isExpanded()
    layout.setCurrentText("Flat")
    assert desktop.details.isVisible() and not tree.isVisible()
    assert desktop.details.item(2, 0).toolTip() == duplicate_path
    expected_limits = [
        "5 · Today only\n15 · This deck (resumes next study day)",
        "37 · Preset",
        "0 · Today only",
        "37 · Preset",
    ]
    assert text_rows(desktop.details, 1) == expected_limits
    assert desktop.details.isColumnHidden(2)
    hidden_reviews = text_rows(desktop.details, 2)
    close.click()
    flat_heights = {
        path: desktop.details.rowHeight(row) for row, path in enumerate(text_rows(desktop.details))
    }
    desktop.details.selectRow(2)

    layout, close = desktop.settings("Flat")
    layout.setCurrentText("Nested")
    assert tree.isVisible() and not desktop.details.isVisible()
    close.click()
    assert desktop.mw.addonManager.getConfig(ADDON)["other"] == 1
    assert text_rows(desktop.presets)[desktop.presets.currentRow()] == preset_name
    assert text_rows(desktop.presets, 1)[desktop.presets.currentRow()] == "4"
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
        checkbox.isVisible() for checkbox in desktop.dialog.findChildren(QCheckBox)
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
    search = desktop.dialog.findChild(QLineEdit)
    for query, expected in [
        ("SPANISH::VOCAB", [preset_name]), ("nonexistent deck", []),
    ]:
        search.setText(query)
        assert text_rows(desktop.presets) == expected
    search.clear()
    desktop.choose_preset(preset_name)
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
            assert not desktop.options_button().isEnabled()
            desktop.options_button().clicked.emit(False)
            desktop.double_click_tree_item(tree, context)
            assert not desktop.visible_options()

        def assert_target(did):
            native = wait_until(lambda: opened and opened[-1], "nested Deck Options")
            assert desktop.web_eval(native, "location.pathname").endswith(f"/{did}")
            native.close()
            wait_until(desktop.options_button().isEnabled, "nested inventory refresh")
            opened.clear()

        french = tree.topLevelItem(0).child(0)
        tree.setCurrentItem(french)
        assert tree.selectedItems() == [french]
        assert desktop.options_button().isEnabled()
        desktop.options_button().click()
        assert desktop.visible_options(), "The assigned ancestor should open Deck Options"
        assert_target(french_id)
        second_leaf = tree.topLevelItem(0).child(1).child(0)
        desktop.double_click_tree_item(tree, second_leaf)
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

    layout, close = desktop.settings("Nested")
    layout.setCurrentText("Flat")
    close.click()
    assert desktop.details.isVisible() and not tree.isVisible()
    assert desktop.details.item(desktop.details.currentRow(), 0).text() == duplicate_path
    assert text_rows(desktop.details, 1) == [
        "15 · This deck", "37 · Preset", "37 · Preset", "37 · Preset",
    ]
    for row, path in enumerate(text_rows(desktop.details)):
        expected = flat_heights[first_path if path == french_path else path]
        assert desktop.details.rowHeight(row) == expected
    assert desktop.details.isColumnHidden(2)
    assert text_rows(desktop.presets)[desktop.presets.currentRow()] == preset_name
    search.setText("SPANISH::VOCAB")
    assert text_rows(desktop.presets) == [preset_name]
    desktop.dialog.close()
    col.decks.remove([
        first_id, duplicate_id, french_id, standalone_id,
        col.decks.id_for_name("Paths::Spanish"), col.decks.id_for_name("Paths"),
    ])
    col.decks.remove_config(preset_id)


def layout_persistence(desktop: DesktopCheck):
    original = desktop.mw.pm.name
    target = "Inventory Test" if original == "Other Profile" else "Other Profile"
    desktop.open_inventory(count=len(desktop.mw.col.decks.all_config()), layout="flat")
    layout, close = desktop.settings("Flat")
    layout.setCurrentText("Nested")
    close.click()
    desktop.dialog.close()

    desktop.open_saved_layout("Nested")[1].click()
    desktop.dialog.close()
    desktop.switch_profile(target)
    layout, close = desktop.open_saved_layout("Nested")
    layout.setCurrentText("Flat")
    close.click()
    desktop.dialog.close()

    desktop.open_saved_layout("Flat")[1].click()
    desktop.dialog.close()
    desktop.switch_profile(original)
    desktop.open_saved_layout("Flat")[1].click()
    desktop.dialog.close()


def flat_after_restart(desktop: DesktopCheck):
    assert desktop.mw.pm.name == "Inventory Test"
    layout, close = desktop.open_saved_layout("Flat")
    assert "Languages::French" in text_rows(desktop.details)
    layout.setCurrentText("Nested")
    close.click()
    desktop.dialog.close()


def nested_after_restart(desktop: DesktopCheck):
    assert desktop.mw.pm.name == "Inventory Test"
    layout, close = desktop.open_saved_layout("Nested")
    tree = desktop.dialog.findChild(QTreeWidget)
    french = tree.topLevelItem(0).child(0)
    assert french.text(0) == "French"
    nested_height = tree.visualItemRect(french).height()
    layout.setCurrentText("Flat")
    french_row = text_rows(desktop.details).index("Languages::French")
    flat_height = desktop.details.rowHeight(french_row)
    assert nested_height == flat_height > 0, (nested_height, flat_height)
    layout.setCurrentText("Nested")
    close.click()
    desktop.dialog.close()
