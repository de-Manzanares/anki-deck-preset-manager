"""Desktop checks for options."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch

from anki.collection import OpChanges
from anki.decks import DEFAULT_DECK_CONF_ID, DEFAULT_DECK_ID
from aqt import gui_hooks
from aqt.qt import (
    Qt,
)
from PyQt6.QtTest import QTest

from tests.desktop_helpers import basic_note, text_rows, wait_until
from tests.fixtures import add_deck
from tests.fsrs_fixture import (
    CLASS_PRESET, ELIGIBLE_SEARCH, add_optimization_example, fit_fsrs,
)

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def guarded_options(desktop: DesktopCheck):
    col = desktop.mw.col
    did = add_deck(col, "Temporary stale deck", DEFAULT_DECK_ID)
    desktop.open_inventory(count=len(col.decks.all_config()), layout="flat")
    desktop.choose_preset("Default")
    row = text_rows(desktop.details).index("Temporary stale deck")
    desktop.details.selectRow(row)
    button = desktop.options_button()

    blank = desktop.details.viewport().rect().bottomLeft()
    assert desktop.details.itemAt(blank) is None
    QTest.mouseDClick(desktop.details.viewport(), Qt.MouseButton.LeftButton, pos=blank)
    assert not desktop.visible_options()
    desktop.details.cellDoubleClicked.emit(-1, 0)
    assert not desktop.visible_options()
    desktop.details.selectRow(row)

    gui_hooks.day_did_change()
    assert not button.isEnabled()
    desktop.details.cellDoubleClicked.emit(row, 0)
    button.clicked.emit(False)
    assert not desktop.visible_options()
    wait_until(button.isEnabled, "inventory refresh after day change")

    desktop.mw.col = None
    try:
        desktop.details.cellDoubleClicked.emit(row, 0)
        button.click()
        assert not desktop.visible_options()
    finally:
        desktop.mw.col = col

    col.decks.remove([did])
    desktop.details.cellDoubleClicked.emit(row, 0)
    assert not button.isEnabled()
    assert not desktop.visible_options()
    wait_until(button.isEnabled, "inventory refresh after stale deck activation")
    assert "Temporary stale deck" not in text_rows(desktop.details)
    desktop.dialog.close()


def native(desktop: DesktopCheck):
    from anki_deck_preset_manager import browser

    with patch.object(browser, "read_browser_snapshot", wraps=browser.read_browser_snapshot) as reads:
        desktop._check_native_options(reads)


def optimize_current_preset(desktop: DesktopCheck):
    profile = "FSRS Optimization Test"
    desktop.mw.pm.create(profile)
    desktop.switch_profile(profile)
    col = desktop.mw.col
    example = add_optimization_example(col)
    saved = col._backend.get_deck_config(example.preset_id).config
    expected = fit_fsrs(col, ELIGIBLE_SEARCH, saved).params
    unrelated = col._backend.get_deck_config(DEFAULT_DECK_CONF_ID).config
    assert saved.param_search == "" and expected != saved.fsrs_params_6

    desktop.open_inventory(count=2, layout="flat")
    desktop.choose_preset(CLASS_PRESET)
    native = desktop.open_options("Physics")
    button = """Array.from(document.querySelectorAll('button')).find(
        button => button.textContent.trim() === "Optimize Current Preset"
    )"""
    wait_until(
        lambda: desktop.web_eval(native, f"Boolean(({button}) && !({button}).disabled)"),
        "Anki's Optimize Current Preset button",
    )
    desktop.web_eval(native, f"({button}).click()")
    wait_until(
        lambda: desktop.web_eval(native, f"Boolean(({button}) && !({button}).disabled)"),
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
    desktop.dialog.close()
    desktop.switch_profile("Inventory Test")


def _check_native_options(desktop: DesktopCheck, reads):
    col = desktop.mw.col
    path = "Languages::French::Vocabulary"
    did = col.decks.id_for_name(path)
    note = basic_note(col, "Native reassignment count")
    col.add_note(note, did)
    desktop.open_inventory(count=len(col.decks.all_config()), layout="flat")
    desktop.choose_preset("Language Review")
    counts_before = desktop.preset_card_counts()
    before = {deck["id"]: deck for deck in col.decks.all()}
    reads.reset_mock()
    native = desktop.open_options(path, move_focus=True)
    assert desktop.web_eval(native, "location.pathname").endswith(f"/{did}")
    choice = "document.querySelector('.button-bar [role=combobox]')"
    assert "Language Review" in desktop.web_eval(native, f"{choice}.textContent")
    gui_hooks.operation_did_execute(OpChanges(deck=True), None)
    QTest.qWait(100)
    assert reads.call_count == 0
    native.close()
    wait_until(lambda: desktop.options_button().isEnabled(), "inventory refresh after cancel")
    QTest.qWait(100)
    assert reads.call_count == 1
    assert {deck["id"]: deck for deck in desktop.mw.col.decks.all()} == before

    reads.reset_mock()
    native = desktop.open_options(path)
    desktop.web_eval(native, f"{choice}.click()")
    wait_until(
        lambda: desktop.web_eval(
            native,
            """Array.from(document.querySelectorAll('button')).some(
                button => button.textContent.trim().startsWith('Travel Review (')
            )""",
        ),
        "the preset picker options",
    )
    desktop.web_eval(
        native,
        """Array.from(document.querySelectorAll('button')).find(
            button => button.textContent.trim().startsWith('Travel Review (')
        ).click()""",
    )
    native.web.eval("document.querySelector('.save').closest('button').click()")
    wait_until(
        lambda: dict(zip(text_rows(desktop.presets), text_rows(desktop.presets, 1)))["Language Review"] == "1",
        "inventory refresh after native save",
    )
    QTest.qWait(100)
    assert reads.call_count == 1
    assert text_rows(desktop.details) == ["Languages::French"]
    assert desktop.preset_card_counts() == counts_before | {
        "Language Review": counts_before["Language Review"] - 1,
        "Travel Review": counts_before["Travel Review"] + 1,
    }
    desktop.choose_preset("Travel Review")
    assert text_rows(desktop.presets, 1)[desktop.presets.currentRow()] == "3"
    assert text_rows(desktop.details) == [path, "Trips", "Trips::Phrases"]

    after = {deck["id"]: deck for deck in desktop.mw.col.decks.all()}
    assert before.keys() == after.keys()
    assert all(after[key] == value for key, value in before.items() if key != did)
    # Anki writes modification metadata and the chosen preset on the updated deck.
    stable_fields = before[did].keys() - {"conf", "mod", "usn"}
    assert all(before[did][field] == after[did][field] for field in stable_fields)
    assert before[did]["conf"] != after[did]["conf"]
    desktop.dialog.close()
    col.remove_notes([note.id])
