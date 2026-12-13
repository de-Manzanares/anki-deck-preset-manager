"""Desktop checks for forecast selection."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import patch
from pathlib import Path

from anki.decks import DEFAULT_DECK_CONF_ID
from aqt.webview import StatsWebView
from aqt.qt import (
    QCheckBox, QComboBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QSplitter, Qt,
)
from PyQt6.QtTest import QTest

from tests import desktop_aggregate
from tests.desktop_helpers import basic_note, wait_until
from tests.fixtures import add_deck

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def forecast_preset_search(desktop: DesktopCheck):
    original = desktop.mw.pm.name
    profile = "Forecast Preset Search Test"
    desktop.mw.pm.create(profile)
    desktop.switch_profile(profile)
    col = desktop.mw.col
    col.set_config("fsrs", True)
    language = col.decks.add_config_returning_id("Language Alpha")
    travel = col.decks.add_config_returning_id("Travel Alpha")
    for preset, count in ((language, 1), (travel, 2), (DEFAULT_DECK_CONF_ID, 4)):
        deck = add_deck(col, f"Deck {preset}", preset)
        for index in range(count):
            col.add_note(basic_note(col, f"Card {preset} {index}"), deck)

    dialog = desktop.open_forecast(with_browser=False)
    presets, all_presets, summary = desktop.forecast_preset_controls(dialog)
    status = desktop.forecast_control(dialog, QLabel, "Predicted Daily Load status")
    web = dialog.findChild(StatsWebView)

    def expect_count(count):
        wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the filtered forecast")
        assert desktop.first_day_introductions(web, selected=True) == count

    expect_count(7)
    search = desktop.forecast_control(dialog, QLineEdit, "Search presets")
    select = desktop.forecast_control(dialog, QPushButton, "Select all")
    deselect = desktop.forecast_control(dialog, QPushButton, "Deselect all")
    splitter = dialog.findChild(QSplitter)
    assert splitter.orientation() == Qt.Orientation.Horizontal
    assert splitter.widget(0).isAncestorOf(presets) and splitter.widget(1) is web
    start = splitter.sizes()
    splitter.moveSplitter(start[0] + 45, 1)
    assert splitter.sizes()[0] > start[0] and splitter.sizes()[1] < start[1]
    splitter.moveSplitter(splitter.width(), 1)
    assert web.width() >= 360
    splitter.setSizes(start)

    entries = desktop.forecast_preset_entries(presets)
    search.setText("  aLpHa  ")
    search.setFocus()
    QTest.keyClick(search, Qt.Key.Key_Return)
    assert dialog.isVisible(), "Enter in the search field must keep the forecast open"
    assert {key for key, item in entries.items() if not item.isHidden()} == {language, travel}
    from anki_deck_preset_manager import forecast_view

    with patch.object(forecast_view, "simulate_forecast", wraps=forecast_view.simulate_forecast) as simulate:
        deselect.click()
        expect_count(4)
        simulate.assert_not_called()
    desktop.toggle_forecast_preset(presets, entries[language])
    expect_count(5)
    search.setText("Default")
    deselect.click()
    expect_count(1)
    search.setText("travel")
    select.click()
    expect_count(3)
    assert entries[DEFAULT_DECK_CONF_ID].checkState() == Qt.CheckState.Unchecked
    search.setText("Nothing matches this")
    assert all(item.isHidden() for item in entries.values())
    assert not select.isEnabled() and not deselect.isEnabled()
    expect_count(3)
    all_presets.click()
    assert summary.text() == "All presets selected"
    expect_count(7)
    dialog.close()
    desktop.switch_profile(original)


def forecast_saved_groups(desktop: DesktopCheck):
    from anki_deck_preset_manager.source_groups import GROUPS_FILENAME, write_groups

    original = desktop.mw.pm.name
    profile = "Forecast Saved Groups Test"
    desktop.mw.pm.create(profile)
    desktop.switch_profile(profile)
    col = desktop.mw.col
    col.set_config("fsrs", True)
    member = col.decks.add_config_returning_id("Original group member")
    elsewhere = col.decks.add_config_returning_id("Other preset")
    missing_name = ("AdvancedMedicalTerminology" * 5)[:128]
    missing = col.decks.add_config_returning_id(missing_name)
    old_deck = add_deck(col, "Old group deck", member)
    current_deck = add_deck(col, "Current " + "very long deck name " * 8, elsewhere)
    orphan = add_deck(col, "Deck using a missing preset", 9_999_999)
    for deck, count in ((old_deck, 3), (current_deck, 5), (orphan, 2)):
        for index in range(count):
            col.add_note(basic_note(col, f"Card {deck} {index}"), deck)

    group_path = Path(desktop.mw.pm.profileFolder()) / GROUPS_FILENAME
    write_groups(group_path, {
        "All current presets": {
            DEFAULT_DECK_CONF_ID: "Default", elsewhere: "Other preset", member: "Original group member",
        },
        "Empty group": {},
        "Missing group": {missing: missing_name},
        "Study group": {member: "Original group member", missing: missing_name},
    })
    saved = group_path.read_bytes()
    config = col.decks.get_config(member)
    col.decks.update_config(config | {"name": "Renamed group member"})
    col.decks.remove_config(missing)

    dialog = desktop.open_forecast(with_browser=False)
    presets, all_presets, summary = desktop.forecast_preset_controls(dialog)
    groups = desktop.forecast_control(dialog, QComboBox, "Saved groups")
    search = desktop.forecast_control(dialog, QLineEdit, "Search presets")
    missing_notice = desktop.forecast_control(dialog, QPlainTextEdit, "Missing presets")
    status = desktop.forecast_control(dialog, QLabel, "Predicted Daily Load status")
    source = desktop.forecast_control(dialog, QComboBox, "Top-level deck")
    rate = desktop.forecast_control(dialog, QSpinBox, "Introductions per day")
    saved_rates = desktop.forecast_control(dialog, QCheckBox, "Use saved rates outside this deck tree")
    web = dialog.findChild(StatsWebView)

    def expect_count(count):
        wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the saved-group forecast")
        assert desktop.first_day_introductions(web, selected=True) == count

    def checked():
        return {key for key, item in desktop.forecast_preset_entries(presets).items()
                if item.checkState() == Qt.CheckState.Checked}

    expect_count(10)
    assert dialog.width() <= 900 and web.width() >= 525, (dialog.width(), web.width())
    policy = desktop.forecast_control(dialog, QComboBox, "New-card policy")
    assert policy.currentText() == "Saved rates across the collection" and not source.isVisible()
    search.setText("Other")
    desktop.forecast_control(dialog, QPushButton, "Deselect all").click()
    col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(old_deck), elsewhere)
    col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(current_deck), member)
    desktop_aggregate._apply_saved_group(groups, "Study group")
    assert search.text() == "" and checked() == {member}
    assert desktop.forecast_preset_entries(presets)[member].text() == "Renamed group member"
    assert missing_notice.toPlainText() == f"Missing presets: {missing_name}" and missing_notice.isVisible()
    expect_count(5)
    assert dialog.width() <= 900 and web.width() >= 525, (dialog.width(), web.width())

    desktop.toggle_forecast_preset(presets, desktop.forecast_preset_entries(presets)[elsewhere])
    expect_count(8)
    desktop_aggregate._apply_saved_group(groups, "Study group")
    assert checked() == {member}
    expect_count(5)
    assert group_path.read_bytes() == saved

    desktop_aggregate._apply_saved_group(groups, "All current presets")
    assert checked() == {member, elsewhere, DEFAULT_DECK_CONF_ID}
    assert summary.text() != "All presets selected"
    expect_count(8)
    added = col.decks.add_config_returning_id("Added after loading a group")
    added_deck = add_deck(col, "Added deck", added)
    col.add_note(basic_note(col, "New preset card"), added_deck)
    dialog.refresh()
    expect_count(8)
    assert added not in checked()
    search.setText("Added after loading")
    desktop.forecast_control(dialog, QPushButton, "Select all").click()
    assert added in checked() and summary.text() != "All presets selected"
    expect_count(9)
    all_presets.click()
    expect_count(11)
    assert added in checked()

    policy.setCurrentText("Custom rate for a deck")
    source.setCurrentIndex(source.findData(current_deck))
    rate.setValue(2)
    saved_rates.setChecked(False)
    desktop.forecast_ranges(dialog)["3 months"].click()
    desktop_aggregate._apply_saved_group(groups, "Study group")
    expect_count(2)
    assert source.currentData() == current_deck and rate.value() == 2 and not saved_rates.isChecked()
    assert desktop.forecast_ranges(dialog)["3 months"].isChecked()

    for name in ("Empty group", "Missing group"):
        desktop_aggregate._apply_saved_group(groups, name)
        expect_count(0)
        assert desktop.first_day_introductions(web) == 2
        assert not checked() and missing_notice.isVisible() == (name == "Missing group")

    closed = []
    dialog.finished.connect(closed.append)
    desktop.switch_profile(original)
    assert closed
    other = desktop.open_forecast(with_browser=False)
    assert desktop.forecast_control(other, QComboBox, "Saved groups").count() == 0
    other.close()
    desktop.switch_profile(profile)
    dialog = desktop.open_forecast(with_browser=False)
    assert desktop.forecast_preset_controls(dialog)[2].text() == "All presets selected"
    assert desktop.forecast_control(dialog, QComboBox, "Saved groups").findText("Study group") >= 0
    dialog.close()
    assert group_path.read_bytes() == saved

    group_path.write_text("invalid", encoding="utf-8")
    dialog = desktop.open_forecast(with_browser=False)
    groups = desktop.forecast_control(dialog, QComboBox, "Saved groups")
    error = desktop.forecast_control(dialog, QLabel, "Saved groups status")
    assert error.isVisible() and "Unable to load saved groups" in error.text()
    assert not groups.isEnabled()
    search = desktop.forecast_control(dialog, QLineEdit, "Search presets")
    wait_until(search.isEnabled, "manual selection with unreadable saved groups")
    search.setText("Renamed group member")
    desktop.forecast_control(dialog, QPushButton, "Deselect all").click()
    presets = desktop.forecast_preset_controls(dialog)[0]
    assert desktop.forecast_preset_entries(presets)[member].checkState() == Qt.CheckState.Unchecked
    dialog.close()
    desktop.switch_profile(original)
