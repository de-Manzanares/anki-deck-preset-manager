"""Desktop checks for session."""

from __future__ import annotations

from typing import TYPE_CHECKING
from pathlib import Path
from threading import Event
from unittest.mock import patch

from anki.collection import OpChanges
from anki.decks import DEFAULT_DECK_CONF_ID, DEFAULT_DECK_ID, UpdateDeckConfigs
from aqt import gui_hooks
from aqt.operations.collection import redo, undo
from aqt.operations.deck import rename_deck, update_deck_configs
from aqt.utils import closeTooltip
from aqt.qt import (
    QCoreApplication, QEvent, QMenuBar,
)
from PyQt6.QtTest import QTest

from tests import desktop_aggregate
from tests.desktop_helpers import basic_note, text_rows, wait_until
from tests.fixtures import add_deck

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def native_tools_menu(desktop: DesktopCheck):
    menu = desktop.action.menu()
    assert menu is not None, "Deck Preset Manager should open an Anki Tools submenu"
    actions = menu.actions()
    assert [None if action.isSeparator() else action.text() for action in actions] == [
        "Pause All New Cards", "Remove Unused Presets", "Rename Presets from Deck Names",
        "Resume All New Cards", None, "Create Aggregate Preset", "New Card Timeline", "New Cards Admitted",
        "Predicted Daily Load", "Preset Browser",
    ]
    assert all(not action.text().rstrip("…").startswith("New Cards Admitted")
               for action in desktop.mw.form.menuTools.actions())
    for action in actions[:-1]:
        if action.isSeparator():
            continue
        if action.text() == "Resume All New Cards":
            assert not action.isEnabled()
            continue
        wait_until(action.isEnabled, f"{action.text()} available")
        action.trigger()
        window = desktop.wait_for_window(action.text())
        assert not desktop.visible_window("Deck Preset Manager")
        window.close()

    desktop.open_inventory()
    assert [action.text() for action in desktop.dialog.findChild(QMenuBar).actions()] == ["View"]
    desktop.settings("Nested")[1].click()
    options = desktop.options_button()
    assert options.isEnabled()
    desktop.removal_action().trigger()
    preview, _, cancel, _ = desktop.removal_preview()
    assert not options.isEnabled() and not desktop.rename_action().isEnabled()
    cancel.click()
    assert options.isEnabled() and not preview.isVisible()
    forecast = desktop.open_forecast()
    timeline = desktop.open_new_card_timeline()
    picker = desktop_aggregate.open_source_picker(desktop)
    desktop.dialog.close()
    assert forecast.isVisible() and timeline.isVisible() and picker.isVisible()
    forecast.showMinimized()
    timeline.showMinimized()
    assert desktop.open_forecast(with_browser=False) is forecast and not forecast.isMinimized()
    assert desktop.open_new_card_timeline() is timeline and not timeline.isMinimized()

    removal = desktop.removal_action()
    removal.trigger()
    preview, _, cancel, _ = desktop.removal_preview()
    assert not desktop.rename_action().isEnabled()
    assert not desktop.tool_action("Pause All New Cards").isEnabled()
    cancel.click()
    assert desktop.rename_action().isEnabled() and not preview.isVisible()

    col = desktop.mw.col
    removal.trigger()
    preview, *_ = desktop.removal_preview()
    closed = []
    for dialog in (preview, forecast, timeline, picker):
        dialog.finished.connect(lambda _result, dialog=dialog: closed.append(dialog))
    gui_hooks.collection_will_temporarily_close(col)
    assert not desktop.action.isEnabled() and len(closed) == 4
    gui_hooks.collection_did_temporarily_close(col)
    assert desktop.action.isEnabled()
    wait_until(lambda: removal.isEnabled() and desktop.rename_action().isEnabled(),
               "eligible commands after reopening the collection")


def native_menu_eligibility(desktop: DesktopCheck):
    from anki_deck_preset_manager import inventory

    col = desktop.mw.col
    decks = col.decks
    configs = {config["name"]: config for config in decks.all_config()}
    french = decks.id_for_name("Languages::French")
    removal, rename = desktop.removal_action(), desktop.rename_action()

    def expect(remove, rename_presets, description):
        wait_until(
            lambda: (removal.isEnabled(), rename.isEnabled()) == (remove, rename_presets),
            description,
        )
        assert not desktop.visible_window("Deck Preset Manager")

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
            assert not desktop.action.isEnabled()
            decks.update_config(configs["Language Review"] | {"name": "Languages::French"})
            decks.update_config(configs["Travel Review"] | {"name": "Trips"})
            gui_hooks.collection_did_temporarily_close(col)
            release.set()
            wait_until(reopened.is_set, "the reopened collection's eligibility snapshot")
            QTest.qWait(100)
            assert desktop.action.isEnabled()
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
    update_deck_configs(parent=desktop.mw, input=UpdateDeckConfigs(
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
    assert desktop.tool_action("Pause All New Cards").isEnabled()

    rename_deck(parent=desktop.mw, deck_id=french, new_name="Languages::French Study").run_in_background()
    expect(False, True, "only a rename eligible after a deck name change")
    undo(parent=desktop.mw)
    expect(False, False, "rename eligibility cleared by Undo")
    redo(parent=desktop.mw)
    expect(False, True, "rename eligibility restored by Redo")

    new = decks.add_config_returning_id("Menu eligibility check")
    gui_hooks.operation_did_execute(OpChanges(deck_config=True), None)
    expect(True, True, "both commands enabled independently")
    removal.trigger()
    _, rows, _, apply = desktop.removal_preview()
    assert set(rows) == {"Menu eligibility check"}
    apply.click()
    expect(False, True, "only rename eligible after removing the last unused preset")
    assert new not in {config["id"] for config in decks.all_config()}
    undo(parent=desktop.mw)
    expect(True, True, "removal eligibility restored by Undo")
    redo(parent=desktop.mw)
    expect(False, True, "removal eligibility cleared by Redo")

    decks.rename(french, "Languages::French")
    decks.remove([unassigned_deck])
    for name in ("Language Review", "Travel Review"):
        decks.update_config(configs[name])
    gui_hooks.operation_did_execute(OpChanges(deck=True, deck_config=True), None)
    expect(True, True, "restored menu eligibility fixture")


def native_tool_feedback(desktop: DesktopCheck):
    from anki_deck_preset_manager import removal_dialog

    col = desktop.mw.col
    before = {config["id"]: config["name"] for config in col.decks.all_config()}
    action = desktop.removal_action()
    wait_until(action.isEnabled, "the initial removal action")
    with patch.object(removal_dialog, "read_removal_preview", side_effect=RuntimeError("test preview error")):
        action.trigger()
        assert not action.isEnabled() and not desktop.rename_action().isEnabled()
        wait_until(lambda: desktop.tool_feedback("test preview error"), "native error feedback")
        assert action.isEnabled()
    assert not desktop.visible_window("Deck Preset Manager")
    assert before == {config["id"]: config["name"] for config in col.decks.all_config()}

    action.trigger()
    _, rows, _, apply = desktop.removal_preview()
    assert set(rows) == {"Unassigned"}
    apply.click()
    wait_until(lambda: desktop.tool_feedback("Removed 1 preset."), "native success feedback")
    wait_until(lambda: not action.isEnabled() and desktop.rename_action().isEnabled(),
               "only the rename command available after removal")
    assert not desktop.visible_window("Deck Preset Manager")
    assert set(before.values()) - {config["name"] for config in col.decks.all_config()} == {"Unassigned"}

    action.trigger()
    assert not desktop.visible_window("Remove Unused Presets")
    gui_hooks.collection_will_temporarily_close(col)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not desktop.tool_feedback("Removed 1 preset.")
    gui_hooks.collection_did_temporarily_close(col)
    undo(parent=desktop.mw)
    wait_until(
        lambda: action.isEnabled()
        and before == {config["id"]: config["name"] for config in col.decks.all_config()},
        "standalone removal undone",
    )
    closeTooltip()


def native_preview_lifecycle(desktop: DesktopCheck):
    from anki_deck_preset_manager import removal_dialog

    col = desktop.mw.col
    action = desktop.removal_action()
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
            assert not desktop.rename_action().isEnabled()
            gui_hooks.collection_will_temporarily_close(col)
            assert not desktop.action.isEnabled()
            extra = col.decks.add_config_returning_id("New collection session")
            gui_hooks.collection_did_temporarily_close(col)
            assert desktop.action.isEnabled() and not action.isEnabled()
        finally:
            release.set()
        wait_until(action.isEnabled, "the reopened session's removal action")
        action.trigger()
        preview, rows, cancel, _ = desktop.removal_preview()

    assert set(rows) == {"Unassigned", "New collection session"}
    assert [
        window for window in desktop.mw.app.topLevelWidgets()
        if window.windowTitle() == "Remove Unused Presets" and window.isVisible()
    ] == [preview]
    assert not desktop.visible_window("Deck Preset Manager")
    cancel.click()
    col.decks.remove_config(extra)
    gui_hooks.operation_did_execute(OpChanges(deck_config=True), None)


def profile(desktop: DesktopCheck):
    from anki_deck_preset_manager import browser

    col = desktop.mw.col
    old_notes = [basic_note(col, f"Outgoing profile card {index}") for index in range(2)]
    for note in old_notes:
        col.add_note(note, DEFAULT_DECK_ID)
    before = {config["id"] for config in col.decks.all_config()}
    desktop.open_inventory(count=len(before))
    desktop.removal_action().trigger()
    preview, _, _, _ = desktop.removal_preview()
    preview_finished = []
    preview.finished.connect(preview_finished.append)
    gui_hooks.collection_will_temporarily_close(col)
    assert preview_finished and not desktop.action.isEnabled()
    gui_hooks.collection_did_temporarily_close(col)
    assert {config["id"] for config in col.decks.all_config()} == before

    desktop.open_inventory(count=len(desktop.mw.col.decks.all_config()))
    assert desktop.preset_card_counts()["Default"] >= 2
    desktop.removal_action().trigger()
    preview, _, _, _ = desktop.removal_preview()
    preview_finished = []
    preview.finished.connect(preview_finished.append)
    finished = []
    desktop.dialog.finished.connect(finished.append)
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
            desktop.mw.unloadProfile(lambda: unloaded.append(True))
        finally:
            release.set()
        wait_until(lambda: unloaded, "profile unload")
        QTest.qWait(100)
        assert reads.call_count == 1
    assert preview_finished and finished and desktop.mw.col is None and not desktop.action.isEnabled()

    desktop.mw.pm.openProfile("Other Profile")
    assert desktop.mw.pm.name == "Other Profile"
    loaded = []
    desktop.mw.loadProfile(lambda: loaded.append(True))
    wait_until(lambda: loaded, "second profile load")
    assert Path(desktop.mw.col.path).is_relative_to(desktop.base / "Other Profile")
    assert not desktop.visible_window("Deck Preset Manager")
    assert not desktop.removal_action().isEnabled() and not desktop.rename_action().isEnabled()
    desktop.open_inventory(count=1, layout="flat")
    assert text_rows(desktop.presets) == ["Default"]
    assert not desktop.removal_action().isEnabled() and not desktop.rename_action().isEnabled()
    assert text_rows(desktop.presets, 1) == ["1"]
    assert desktop.preset_card_counts() == {"Default": 1}
    assert text_rows(desktop.details) == ["Other Profile Deck"]
    native = desktop.open_options("Other Profile Deck")
    assert desktop.web_eval(native, "location.pathname").endswith(f"/{DEFAULT_DECK_ID}")
    native.close()
    wait_until(lambda: desktop.options_button().isEnabled(), "second profile's refresh")
    desktop.dialog.close()
    desktop.switch_profile("Inventory Test")
    desktop.mw.col.remove_notes([note.id for note in old_notes])
    wait_until(lambda: desktop.removal_action().isEnabled() and desktop.rename_action().isEnabled(),
               "the original profile's eligibility restored without the Browser")
    assert not desktop.visible_window("Deck Preset Manager")
