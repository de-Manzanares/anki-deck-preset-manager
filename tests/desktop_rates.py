"""Desktop checks for rates."""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqt.operations.collection import redo, undo
from aqt.webview import StatsWebView
from aqt.qt import (
    QCheckBox, QComboBox, QDialog,
    QLabel, QLineEdit, QListWidget, QMenuBar,
    QPushButton, QSpinBox, QTableWidget, QTreeWidget, Qt,
)
from PyQt6.QtTest import QTest

from tests.desktop_helpers import text_rows, wait_until
from tests.fixtures import add_deck

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def edit_deck_rates(desktop: DesktopCheck):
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

    col = desktop.mw.col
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
    desktop.open_inventory(count=len(col.decks.all_config()), layout="flat")
    desktop.choose_preset("Language Review")

    def editor():
        return next(
            (field for field in desktop.dialog.findChildren(QLineEdit)
             if field.isVisible() and field.accessibleName().endswith("new cards per day")),
            None,
        )

    def click_cell(view, point):
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseDClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)

    def open_flat():
        wait_until(desktop.options_button().isEnabled, "the updated inventory before opening the rate editor")
        row = text_rows(desktop.details).index(path)
        item = desktop.details.item(row, 1)
        desktop.details.scrollToItem(item)
        click_cell(desktop.details, desktop.details.visualItemRect(item).center())
        return wait_until(editor, "the inline Flat editor")

    def apply(field, value):
        field.setText(value)
        QTest.keyClick(field, Qt.Key.Key_Return)

    desktop.details.setCurrentCell(text_rows(desktop.details).index(path), 1)
    desktop.mw.app.setActiveWindow(desktop.dialog)
    desktop.details.setFocus()
    QTest.keyClick(desktop.details, Qt.Key.Key_F2)
    field = wait_until(editor, "the editor opened by F2")
    scope = desktop.forecast_control(field.parentWidget(), QComboBox, "New-card limit scope")
    assert [scope.itemText(i) for i in range(scope.count())] == ["Preset", "This deck", "Today only"]
    assert field.text() == str(old_limit)
    scope.setCurrentText("Preset")
    assert field.text() == str(preset_rate)
    affected = desktop.forecast_control(desktop.dialog, QListWidget, "Decks using this preset")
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
    scope = desktop.forecast_control(field.parentWidget(), QComboBox, "New-card limit scope")
    scope.setCurrentText("Today only")
    assert field.text() == "0"
    scope.setCurrentText("Preset")
    apply(field, str(preset_rate + 1))
    wait_until(lambda: not editor() and col.decks.get_config(preset_id)["new"]["perDay"] == preset_rate + 1,
               "the saved shared preset")
    assert col.decks.get_legacy(did)["newLimit"] == old_limit
    assert col.decks.get_legacy(did)["newLimitToday"]["limit"] == 0
    assert col.decks.get_legacy(peer["id"]) == peer
    undo(parent=desktop.mw)
    wait_until(lambda: col.decks.get_config(preset_id)["new"]["perDay"] == preset_rate,
               "the undone shared preset")

    field = open_flat()
    scope = desktop.forecast_control(field.parentWidget(), QComboBox, "New-card limit scope")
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
    wait_until(lambda: "2 · This deck" in desktop.new_limit(path), "the updated Flat row")
    assert col.decks.get_legacy(did)["newLimit"] == 2

    chart = desktop.open_forecast()
    policy = desktop.forecast_control(chart, QComboBox, "New-card policy")
    saved = desktop.forecast_control(chart, QCheckBox, "Use saved rates outside this deck tree")
    sources = desktop.forecast_control(chart, QComboBox, "Top-level deck")
    wait_until(sources.isEnabled, "the saved-rate source choices")
    assert policy.currentText() == "Saved rates across the collection" and not sources.isVisible()
    status = desktop.forecast_control(chart, QLabel, "Predicted Daily Load status")
    web = chart.findChild(StatsWebView)

    def wait_for_introductions(expected):
        wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the inline edit chart")
        assert desktop.first_day_introductions(web) == expected

    wait_for_introductions(2)
    desktop.forecast_ranges(chart)["3 months"].click()
    policy.setCurrentText("Custom rate for a deck")
    sources.setCurrentText("Languages")
    saved.setChecked(False)
    rate = desktop.forecast_control(chart, QSpinBox, "Introductions per day")
    rate.setValue(1)
    wait_for_introductions(1)

    menu = desktop.dialog.findChild(QMenuBar)
    menu.actions()[0].menu().actions()[0].trigger()
    settings = wait_until(lambda: next(
        (window for window in desktop.dialog.findChildren(QDialog)
         if window.windowTitle() == "Settings" and window.isVisible()), None,
    ), "layout settings")
    settings.findChild(QComboBox).setCurrentText("Nested")
    settings.close()
    tree = desktop.dialog.findChild(QTreeWidget)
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
    assert desktop.forecast_ranges(chart)["3 months"].isChecked()
    wait_for_introductions(4)
    undo(parent=desktop.mw)
    wait_until(lambda: col.decks.get_legacy(did)["newLimit"] == 2, "native Undo of clear")
    undo(parent=desktop.mw)
    wait_until(
        lambda: col.decks.get_legacy(did)["newLimit"] == old_limit, "native Undo of save",
    )
    chart.close()
    desktop.dialog.close()
    col.remove_notes(cards)
    col.decks.remove([peer_id])
    col.decks.update_dict(original_deck)
    col.set_config("fsrs", previous_fsrs)


def zero_new_card_rates(desktop: DesktopCheck):
    col = desktop.mw.col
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
    desktop.open_inventory(count=len(col.decks.all_config()), layout="flat")
    desktop.choose_preset(preset["name"])
    chart = desktop.open_forecast()
    timeline = desktop.open_new_card_timeline()
    timeline_table = timeline.findChild(QTableWidget)

    def timeline_rate():
        if "Zero Rate Deck" in text_rows(timeline_table):
            return timeline_table.item(text_rows(timeline_table).index("Zero Rate Deck"), 2).text()

    policy = desktop.forecast_control(chart, QComboBox, "New-card policy")
    saved = desktop.forecast_control(chart, QCheckBox, "Use saved rates outside this deck tree")
    sources = desktop.forecast_control(chart, QComboBox, "Top-level deck")
    status = desktop.forecast_control(chart, QLabel, "Predicted Daily Load status")
    rate = desktop.forecast_control(chart, QSpinBox, "Introductions per day")
    web = chart.findChild(StatsWebView)
    wait_until(sources.isEnabled, "the zero-rate forecast fixture")
    wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the saved-rate chart")
    assert policy.currentText() == "Saved rates across the collection" and not sources.isVisible()
    assert desktop.first_day_introductions(web) == 1
    policy.setCurrentText("Custom rate for a deck")
    saved.setChecked(False)
    desktop.forecast_ranges(chart)["3 months"].click()
    sources.setCurrentText("Zero Rate Deck")
    rate.setValue(2)
    wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the what-if chart")
    assert desktop.first_day_introductions(web) > 0

    title = "Pause All New Cards"
    action = desktop.tool_action(title)

    resume_title = "Resume All New Cards"
    resume_action = desktop.tool_action(resume_title)
    assert not resume_action.isEnabled()
    wait_until(lambda: timeline_rate() == "2", "the initial timeline rate")

    def preview():
        return desktop.visible_window(title)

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
    wait_until(lambda: desktop.new_limit("Zero Rate Deck") == "0 · Preset", "the refreshed inventory")
    assert title in desktop.mw.form.actionUndo.text()
    wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the zero-rate chart")
    assert policy.currentText() == "Saved rates across the collection" and not sources.isVisible()
    assert desktop.forecast_ranges(chart)["3 months"].isChecked()
    assert desktop.first_day_introductions(web) == 0
    assert desktop.eval_web(web, "Boolean(document.querySelector('[data-forecast-trend]'))")
    policy.setCurrentText("Custom rate for a deck")
    saved.setChecked(False)
    sources.setCurrentText("Zero Rate Deck")
    rate.setValue(3)
    wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the positive what-if chart")
    assert desktop.first_day_introductions(web) == 3

    wait_until(resume_action.isEnabled, "Resume availability after Pause")
    wait_until(lambda: timeline_rate() == "0", "the paused timeline")
    assert not action.isEnabled() and col.undo_status().undo == title
    undo(parent=desktop.mw)
    wait_until(action.isEnabled, "Pause availability after undoing Pause")
    assert not resume_action.isEnabled() and col.decks.get_legacy(did)["newLimit"] == 2
    redo(parent=desktop.mw)
    wait_until(resume_action.isEnabled, "Resume availability after redoing Pause")
    assert not action.isEnabled()

    def resume_value(window, name, scope):
        table = tables(window)["Saved new-card rates"]
        row = next(row for row in range(table.rowCount())
                   if table.item(row, 0).text() == name and table.item(row, 1).text() == scope)
        return tuple(table.item(row, column).text() for column in (2, 3, 4))

    removal = desktop.removal_action()
    wait_until(removal.isEnabled, "removal eligible during the pause")
    resume_action.trigger()
    shown = desktop.wait_for_window(resume_title)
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
    shown = desktop.wait_for_window(resume_title)
    deck = col._backend.get_deck(did)
    deck.normal.new_limit = 11
    col._backend.update_deck(deck)
    before = col.undo_status()
    confirm(shown)
    fresh = desktop.wait_for_window(resume_title, after=shown)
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
    wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the resumed forecast")
    assert policy.currentText() == "Saved rates across the collection" and not sources.isVisible()
    assert desktop.forecast_ranges(chart)["3 months"].isChecked()
    assert desktop.first_day_introductions(web) == 1
    chart.close()
    reopened_chart = desktop.open_forecast()
    assert desktop.forecast_control(
        reopened_chart, QComboBox, "New-card policy",
    ).currentText() == "Saved rates across the collection"

    undo(parent=desktop.mw)
    wait_until(resume_action.isEnabled, "Resume availability after undoing Resume")
    assert col.decks.get_legacy(did)["newLimit"] == 11
    redo(parent=desktop.mw)
    wait_until(action.isEnabled, "Pause availability after redoing Resume")
    assert col.decks.get_legacy(did)["newLimit"] == 2
    undo(parent=desktop.mw)
    wait_until(resume_action.isEnabled, "active record before profile switch")

    resume_action.trigger()
    shown = desktop.wait_for_window(resume_title)
    closed = []
    shown.finished.connect(closed.append)
    desktop.switch_profile("Other Profile")
    assert closed and not desktop.visible_window(resume_title)
    assert action.isEnabled() and not resume_action.isEnabled()
    desktop.switch_profile("Inventory Test")
    assert not action.isEnabled() and resume_action.isEnabled()
    col = desktop.mw.col
    col.decks.remove_config(unused["id"])
    desktop.open_inventory(count=len(col.decks.all_config()), layout="flat")
    resume_action.trigger()
    shown = desktop.wait_for_window(resume_title)
    assert resume_value(shown, "Zero Rate Deck", "This deck") == ("11", "2", "")
    assert resume_value(shown, f"Preset #{unused['id']}", "Preset") == (
        "—", "33", "Preset was removed",
    )
    confirm(shown)
    wait_until(action.isEnabled, "the original profile's successful Resume")
    desktop.dialog.close()
    col.remove_notes(notes)
    col.decks.remove([did])
    col.decks.remove_config(preset["id"])
    col.set_config("fsrs", previous_fsrs)
