"""Desktop checks for move."""

from __future__ import annotations

from typing import TYPE_CHECKING

from anki.decks import DEFAULT_DECK_CONF_ID
from aqt.operations.collection import redo, undo
from aqt.utils import tr
from aqt.qt import (
    QApplication, QComboBox, QContextMenuEvent, QDialog,
    QDialogButtonBox, QLabel, QLineEdit, QMenu, QPushButton, QTableWidget, QTreeWidget, Qt,
)
from PyQt6.QtTest import QTest

from tests.desktop_helpers import text_rows, wait_until
from tests.fixtures import add_deck, add_move_history

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def branch_move(desktop: DesktopCheck):
    from anki_deck_preset_manager.preset_updates import save_presets

    col = desktop.mw.col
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
                (window for window in desktop.dialog.findChildren(QDialog)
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
        desktop.open_inventory(count=len(presets), layout=layout)
        move = next(
            button for button in desktop.dialog.findChildren(QPushButton)
            if button.text() == "Move to Top Level…"
        )
        desktop.choose_preset("Default")
        assert desktop.options_button().isEnabled() and not move.isEnabled()
        desktop.choose_preset("Language Review")
        assert move.isVisible() and move.isEnabled()
        assert move.parentWidget() is desktop.options_button().parentWidget()
        if layout == "nested":
            view = desktop.dialog.findChild(QTreeWidget)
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
            view = desktop.details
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
            desktop.choose_preset("Travel Review")
            muted = next(
                view.topLevelItem(i).child(0) for i in range(view.topLevelItemCount())
                if view.topLevelItem(i).text(0) == parent_path
            )
            view.setCurrentItem(muted)
            assert not desktop.options_button().isEnabled() and move.isEnabled()
            move.click()
            _, table, _, cancel = open_preview()
            assert text_rows(table) == [right_path, f"{right_path}::Child"]
            cancel.click()
            desktop.dialog.close()

    row = text_rows(desktop.details).index(right_path)
    desktop.details.selectRow(row)
    desktop.details.cellDoubleClicked.emit(row, 1)
    field = desktop.details.cellWidget(row, 1).findChild(QLineEdit)
    assert not move.isEnabled(), "Move must be disabled while editing a saved rate"
    assert not desktop.options_button().isEnabled()
    QTest.keyClick(field, Qt.Key.Key_Escape)
    assert desktop.details.cellWidget(row, 1) is None and move.isEnabled()

    timeline = desktop.open_new_card_timeline()
    timeline_table = timeline.findChild(QTableWidget)
    chart = desktop.open_forecast()
    sources = desktop.forecast_control(chart, QComboBox, "Top-level deck")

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
    search = desktop.dialog.findChild(QLineEdit)
    search.setText(right_path)
    desktop.choose_preset("Language Review")
    row = text_rows(desktop.details).index(right_path)
    desktop.details.selectRow(row)
    wait_until(move.isEnabled, "the branch move button after opening both study windows")
    move.click()
    desktop.details.cellDoubleClicked.emit(row, 1)
    assert desktop.details.cellWidget(row, 1) is None, "Move must block starting a saved-rate edit"
    assert not desktop.options_button().isEnabled()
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
        row = desktop.presets.currentRow()
        return row >= 0 and desktop.presets.item(row, 0).text() == "Fitted Branch"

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
    assert any("FSRS saved new weights" in label.text() for label in desktop.dialog.findChildren(QLabel))

    native = desktop.open_options("Moved Branch")
    optimize = (
        "[...document.querySelectorAll('button')].find(button => button.textContent.trim() === "
        + repr(tr.deck_config_optimize_button()) + ")"
    )
    wait_until(lambda: desktop.web_eval(native, f"Boolean({optimize})"), "native Optimize Current Preset")
    assert desktop.web_eval(native, """
        [...document.querySelectorAll('input')].some(input =>
            input.placeholder === 'preset:"Fitted Branch" -is:suspended' && !input.value
        )
    """)
    desktop.web_eval(native, f"""
        window.optimizeMessage = "";
        window.alert = message => {{ window.optimizeMessage = message; }};
        ({optimize}).click();
    """)
    message = wait_until(lambda: desktop.web_eval(native, "window.optimizeMessage"),
                         "the native optimizer retaining the saved weights")
    assert tr.deck_config_fsrs_params_optimal() in message, message
    native.close()
    assert col._backend.get_deck_config(clone_id) == saved
    wait_until(lambda: study_paths("Moved Branch", moved_child),
               "the moved paths and preserved rate in both study windows")
    undo(parent=desktop.mw)
    wait_until(lambda: decks.name(root) == right_path, "one-step branch Undo")
    assert decks.name(child) == renamed_child
    assert all(config["id"] != clone_id for config in decks.all_config())
    wait_until(lambda: study_paths(right_path, renamed_child),
               "the restored paths and preserved rate in both study windows after Undo")
    redo(parent=desktop.mw)
    wait_until(lambda: decks.name(root) == "Moved Branch", "one-step branch Redo")
    assert decks.get_legacy(child)["conf"] == clone_id
    wait_until(lambda: study_paths("Moved Branch", moved_child),
               "the moved paths and preserved rate in both study windows after Redo")
    undo(parent=desktop.mw)
    wait_until(lambda: decks.name(root) == right_path, "cleanup Undo")

    chart.close()
    timeline.close()
    desktop.dialog.close()
    decks.remove([parent, collision])
    save_presets(col, [original_source])
    if settings is None:
        col.remove_config("fsrs")
    else:
        col.set_config("fsrs", settings, undoable=True)
