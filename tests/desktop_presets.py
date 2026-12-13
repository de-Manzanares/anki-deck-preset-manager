"""Desktop checks for presets."""

from __future__ import annotations

from typing import TYPE_CHECKING
from threading import Event
from unittest.mock import patch

from anki.collection import OpChanges
from anki.decks import DEFAULT_DECK_CONF_ID
from aqt import gui_hooks
from aqt.operations.collection import redo, undo
from aqt.qt import (
    QLabel, QLineEdit, Qt,
)
from PyQt6.QtTest import QTest

from tests.desktop_helpers import text_rows, wait_until
from tests.fixtures import add_deck

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def bulk_remove(desktop: DesktopCheck):
    from anki_deck_preset_manager import browser

    col = desktop.mw.col
    decks = col.decks
    first = decks.add_config_returning_id("alpha Removal")
    second = decks.add_config_returning_id("Zulu Removal")
    before = {config["id"] for config in decks.all_config()}
    desktop.open_inventory(count=len(before))
    search = desktop.dialog.findChild(QLineEdit)
    action = desktop.removal_action()
    search.setText("missing search result")
    assert text_rows(desktop.presets) == []
    assert action.isVisible() and action.isEnabled()
    search.setText("FRENCH::VOCAB")
    desktop.choose_preset("Language Review")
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

    desktop.click_removal_menu()
    preview, rows, cancel, remove = desktop.removal_preview()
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
    preview, *_ = desktop.removal_preview()
    QTest.keyClick(preview, Qt.Key.Key_Return)
    assert not preview.isVisible()
    assert action.isEnabled()
    assert {config["id"] for config in decks.all_config()} == before

    action.trigger()
    preview, *_ = desktop.removal_preview()
    preview.close()
    assert {config["id"] for config in decks.all_config()} == before

    action.trigger()
    _, rows, _, remove = desktop.removal_preview()
    rows["Unassigned"].setCheckState(Qt.CheckState.Unchecked)
    remove.click()
    assert not action.isEnabled()
    wait_until(
        lambda: any(label.text() == "Removed 2 presets."
                    for label in desktop.dialog.findChildren(QLabel)) and action.isEnabled(),
        "removal feedback and refresh",
    )
    assert search.text() == "FRENCH::VOCAB"
    assert text_rows(desktop.presets) == ["Language Review"]
    assert desktop.presets.selectedItems()[0].text() == "Language Review"
    assert {config["id"] for config in decks.all_config()} == before - {first, second}

    search.clear()
    undo(parent=desktop.mw)
    wait_until(
        lambda: text_rows(desktop.presets) == [
            "alpha Removal", "Default", "Language Review", "Travel Review", "Unassigned", "Zulu Removal",
        ],
        "both presets restored by one Undo",
    )
    redo(parent=desktop.mw)
    wait_until(
        lambda: text_rows(desktop.presets) == ["Default", "Language Review", "Travel Review", "Unassigned"],
        "both presets removed by one Redo",
    )
    desktop.dialog.close()


def bulk_remove_stale(desktop: DesktopCheck):
    from anki_deck_preset_manager import removal_dialog

    col = desktop.mw.col
    decks = col.decks
    kept = decks.add_config_returning_id("Stale Keep")
    renamed = decks.add_config_returning_id("Stale Original")
    unchanged = decks.add_config_returning_id("Stale Unchanged")
    desktop.open_inventory(count=len(decks.all_config()))
    action = desktop.removal_action()
    action.trigger()
    preview, rows, _, remove = desktop.removal_preview()
    for name in ("Unassigned", "Stale Keep"):
        rows[name].setCheckState(Qt.CheckState.Unchecked)
    config = decks.get_config(renamed)
    config["name"] = "Stale Renamed"
    decks.update_config(config)
    new = decks.add_config_returning_id("Stale New")
    before = {config["id"] for config in decks.all_config()}

    remove.click()
    preview, rows, cancel, remove = desktop.removal_preview(after=preview)
    assert any("review" in label.text().lower() for label in preview.findChildren(QLabel))
    assert list(rows) == ["Stale Keep", "Stale New", "Stale Renamed", "Stale Unchanged", "Unassigned"]
    assert [name for name, item in rows.items() if item.checkState() == Qt.CheckState.Checked] == [
        "Stale Unchanged",
    ]
    assert cancel.isDefault() and remove.text() == "Remove 1 Preset"
    assert {config["id"] for config in decks.all_config()} == before

    remove.click()
    wait_until(
        lambda: "Stale Unchanged" not in text_rows(desktop.presets) and action.isEnabled(),
        "removal after confirming the refreshed preview",
    )
    assert {config["id"] for config in decks.all_config()} == before - {unchanged}
    undo(parent=desktop.mw)
    wait_until(lambda: "Stale Unchanged" in text_rows(desktop.presets), "undo refreshed removal")

    action.trigger()
    _, _, _, remove = desktop.removal_preview()
    with patch.object(removal_dialog, "remove_unused_presets", side_effect=RuntimeError("Injected removal error")):
        remove.click()
        wait_until(
            lambda: any("Unable to remove" in label.text() for label in desktop.dialog.findChildren(QLabel))
            and action.isEnabled(),
            "removal error and refreshed inventory",
        )
    assert {config["id"] for config in decks.all_config()} == before

    search = desktop.dialog.findChild(QLineEdit)
    search.setText("Stale Keep")
    action.trigger()
    _, _, _, remove = desktop.removal_preview()
    remove.click()
    wait_until(
        lambda: not action.isEnabled() and text_rows(desktop.presets) == [],
        "no remaining eligible presets",
    )
    assert action.isVisible()
    assert not {kept, renamed, unchanged, new}.intersection(config["id"] for config in decks.all_config())
    # Restore the fixture and remove this check's extra presets.
    undo(parent=desktop.mw)
    wait_until(
        lambda: action.isEnabled() and text_rows(desktop.presets) == ["Stale Keep"],
        "restore the fixture temporarily after Undo",
    )
    redo(parent=desktop.mw)
    wait_until(
        lambda: not action.isEnabled() and text_rows(desktop.presets) == [],
        "remove the restored presets again after Redo",
    )
    assert action.isVisible() and search.text() == "Stale Keep"
    undo(parent=desktop.mw)
    wait_until(action.isEnabled, "restore the fixture")
    desktop.dialog.close()
    for preset_id in (kept, renamed, unchanged, new):
        decks.remove_config(preset_id)


def bulk_remove_legacy(desktop: DesktopCheck):
    col = desktop.mw.col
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
    desktop.open_inventory(count=len(before))
    action = desktop.removal_action()
    action.trigger()
    preview, rows, cancel, remove = desktop.removal_preview()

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
    preview, _, _, remove = desktop.removal_preview()
    changed = decks.get_config(DEFAULT_DECK_CONF_ID)
    changed["fsrsParams5"] = [2.0] * 19
    decks.update_config(changed)
    before = configs()
    remove.click()
    refreshed, _, cancel, remove = desktop.removal_preview(after=preview)
    check_notice(refreshed)
    assert cancel.isDefault() and configs() == before
    remove.click()
    wait_until(lambda: clean not in configs(), "legacy removal confirmation")
    wait_until(lambda: not action.isEnabled(), "legacy removal inventory refresh")
    assert decks.get_config(DEFAULT_DECK_CONF_ID)["fsrsParams6"] == [2.0] * 19
    undo(parent=desktop.mw)
    wait_until(lambda: clean in configs(), "legacy removal undo")
    wait_until(action.isEnabled, "legacy inventory restored")
    assert configs() == before
    desktop.dialog.close()
    decks.remove_config(clean)
    for config in original:
        decks.update_config(config)


def bulk_rename(desktop: DesktopCheck):
    col = desktop.mw.col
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
    desktop.open_inventory(count=len(before))
    search = desktop.dialog.findChild(QLineEdit)
    search.setText("Unassigned")
    assert text_rows(desktop.presets) == ["Unassigned"]
    wait_until(desktop.rename_action().isEnabled, "the rename action")
    desktop.rename_action().trigger()
    _, rows, cancel, apply = desktop.rename_preview()
    assert set(rows) == {"Language Review", "Travel Review", "Skip preset", "Unresolved"}
    assert rows["Language Review"][1].text() == "Languages::French"
    source, proposed, _ = rows["Travel Review"]
    assert [source.itemText(index) for index in range(1, source.count())] == ["Recent::Trips", "Trips"]
    assert not proposed.isEnabled()
    cancel.click()
    assert names() == before

    wait_until(desktop.rename_action().isEnabled, "the rename action")
    desktop.rename_action().trigger()
    _, rows, _, apply = desktop.rename_preview()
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
    wait_until(lambda: "French Study" in text_rows(desktop.presets), "the refreshed inventory")
    undo(parent=desktop.mw)
    wait_until(lambda: names() == before and "Language Review" in text_rows(desktop.presets), "rename Undo")
    redo(parent=desktop.mw)
    wait_until(lambda: names() == after and "Trip Study" in text_rows(desktop.presets), "rename Redo")
    undo(parent=desktop.mw)
    wait_until(lambda: names() == before and "Language Review" in text_rows(desktop.presets), "fixture restoration")

    wait_until(desktop.rename_action().isEnabled, "the rename action")
    desktop.rename_action().trigger()
    preview, rows, _, apply = desktop.rename_preview()
    rows["Skip preset"][2].setChecked(False)
    rows["Travel Review"][0].setCurrentText("Trips")
    decks.rename(recent, "Recent::Updated Trips")
    apply.click()
    _, rows, _, apply = desktop.rename_preview(after=preview)
    assert names() == before
    assert rows["Travel Review"][0].findText("Recent::Updated Trips") >= 0
    assert not rows["Travel Review"][2].isChecked()
    assert not rows["Skip preset"][2].isChecked()
    assert apply.isEnabled() and apply.text() == "Rename 1 Preset"
    apply.click()
    wait_until(lambda: names().get(language) == "Languages::French", "rename after renewed confirmation")
    assert names().get(travel) == before[travel]
    undo(parent=desktop.mw)
    wait_until(lambda: names() == before and "Language Review" in text_rows(desktop.presets), "stale fixture restoration")

    wait_until(desktop.rename_action().isEnabled, "the rename action")
    desktop.rename_action().trigger()
    preview, _, _, _ = desktop.rename_preview()
    closed = []
    preview.finished.connect(closed.append)
    gui_hooks.collection_will_temporarily_close(col)
    assert closed and names() == before
    gui_hooks.collection_did_temporarily_close(col)
    recent_parent = decks.id_for_name("Recent")
    decks.remove([recent_parent, skip_deck, unchanged_deck, *unresolved_decks])
    for preset in (skip_preset, unchanged, unresolved):
        decks.remove_config(preset)


def rename_matching_names(desktop: DesktopCheck):
    decks = desktop.mw.col.decks
    language = decks.config_dict_for_deck_id(decks.id_for_name("Languages::French"))
    travel = decks.config_dict_for_deck_id(decks.id_for_name("Trips"))
    desktop.open_inventory()
    action = desktop.rename_action()
    action.trigger()
    preview, rows, _, apply = desktop.rename_preview()
    rows["Language Review"][1].setText("French Study")
    assert apply.isEnabled() and apply.text() == "Rename 2 Presets"
    decks.update_config(travel | {"name": "Trips"})
    apply.click()

    refreshed, rows, _, apply = desktop.rename_preview(after=preview)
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
            for label in desktop.dialog.findChildren(QLabel)
        )

    wait_until(no_eligible_presets, "the manager's no-eligible message after stale confirmation")
    assert decks.get_config(language["id"])["name"] == "Languages::French"
    assert decks.get_config(travel["id"])["name"] == "Trips"

    decks.update_config(language)
    decks.update_config(travel)
    gui_hooks.operation_did_execute(OpChanges(deck_config=True), None)
    desktop.dialog.close()
