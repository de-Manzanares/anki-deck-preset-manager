"""Desktop checks for timeline."""

from __future__ import annotations

from typing import TYPE_CHECKING
from threading import Event
from unittest.mock import patch

from anki.collection import OpChanges
from anki.decks import DEFAULT_DECK_CONF_ID
from aqt import gui_hooks
from aqt.webview import StatsWebView
from aqt.qt import (
    QComboBox, QLabel, QPushButton, QSpinBox, QTableWidget, Qt,
)
from PyQt6.QtTest import QTest

from tests.desktop_helpers import text_rows, wait_until
from tests.fixtures import add_deck

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def forecast_new_card_timeline(desktop: DesktopCheck):
    col = desktop.mw.col
    original_fsrs = col.get_config("fsrs")
    col.set_config("fsrs", False)
    desktop.open_inventory(count=len(col.decks.all_config()))
    roots = []
    try:
        timeline = desktop.open_new_card_timeline()
        labels = timeline.findChildren(QLabel)

        def status_is(message):
            return any(label.isVisible() and label.text() == message for label in labels)

        wait_until(lambda: status_is("Enable FSRS in Anki’s Deck Options to see New Card Timeline."),
                   "the timeline-specific FSRS requirement")
        assert not any(window.isVisible() and window.windowTitle() == "Predicted Daily Load"
                       for window in desktop.mw.app.topLevelWidgets())
        assert desktop.open_new_card_timeline() is timeline
        assert sum(window.isVisible() and window.windowTitle() == "New Card Timeline"
                   for window in desktop.mw.app.topLevelWidgets()) == 1

        col.set_config("fsrs", True)
        gui_hooks.operation_did_execute(OpChanges(config=True), None)
        wait_until(lambda: status_is("No new cards to introduce"), "the empty timeline")
        caveat = next(label.text().lower() for label in labels if "burying" in label.text())
        assert all(phrase in caveat for phrase in
                   ("daily study", "parent limits", "review limits", "sibling burying"))
        table = timeline.findChild(QTableWidget)
        assert table.editTriggers() == QTableWidget.EditTrigger.NoEditTriggers
        assert [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())] == [
            "Deck", "New cards remaining", "New cards per day", "Days to introduce",
        ]

        # A superseded read can fail while a newer request is queued.
        from anki_deck_preset_manager import new_card_timeline_dialog

        read = new_card_timeline_dialog.capture_forecast_snapshot
        entered, release = Event(), Event()
        calls = []

        def hold_first_read(active_col):
            calls.append(active_col)
            if len(calls) == 1:
                entered.set()
                assert release.wait(6)
                raise RuntimeError("obsolete timeline failure")
            return read(active_col)

        with patch.object(new_card_timeline_dialog, "capture_forecast_snapshot", hold_first_read):
            try:
                timeline.refresh()
                wait_until(entered.is_set, "the held timeline read")
                timeline.refresh()
                timeline.refresh()
            finally:
                release.set()
            wait_until(lambda: status_is("No new cards to introduce"), "the latest timeline result")
        assert calls == [col, col]

        alpha = "timeline alpha"
        child = f"{alpha}::Child"
        beta = "Timeline Beta"
        zeta = "Timeline Zeta"
        for path, count, rate in ((alpha, 10, 2), (child, 2, 0), (beta, 2, 10), (zeta, 19, 2)):
            limits = {"newLimit": rate}
            if path == alpha:
                limits["newLimitToday"] = {"limit": 1, "today": col.sched.today}
            did = add_deck(col, path, DEFAULT_DECK_CONF_ID, **limits)
            if path != child:
                roots.append(did)
            for _ in range(count):
                note = col.new_note(col.models.by_name("Basic"))
                note["Front"] = f"Timeline card {col.note_count()}"
                note["Back"] = "Answer"
                col.add_note(note, did)
        gui_hooks.operation_did_execute(OpChanges(deck=True, card=True), None)
        wait_until(table.isVisible, "the refreshed timeline")

        def rows():
            return list(zip(*(text_rows(table, i) for i in range(table.columnCount())), strict=True))

        expected = [
            (alpha, "10", "2", "6 days"),
            (child, "2", "0", "Paused"),
            (beta, "2", "10", "1 day"),
            (zeta, "19", "2", "10 days"),
        ]
        assert rows() == expected, rows()
        assert table.item(0, 2).toolTip() == "Today’s remaining allowance: 1"
        assert not table.item(1, 2).toolTip()

        chart = desktop.open_forecast()
        assert all(button.text().removesuffix("…") != "New Card Timeline"
                   for button in chart.findChildren(QPushButton))
        web = chart.findChild(StatsWebView)
        sources = desktop.forecast_control(chart, QComboBox, "Top-level deck")
        wait_until(sources.isEnabled, "chart and timeline open independently")
        desktop.forecast_control(chart, QComboBox, "New-card policy").setCurrentText("Custom rate for a deck")
        sources.setCurrentText(alpha)
        desktop.forecast_control(chart, QSpinBox, "Introductions per day").setValue(8)
        desktop.forecast_ranges(chart)["3 months"].click()
        status = desktop.forecast_control(chart, QLabel, "Predicted Daily Load status")
        wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the timeline what-if chart")
        assert timeline.isVisible() and rows() == expected
        chart.close()
        assert timeline.isVisible()

        header = table.horizontalHeader()

        def click_header(column):
            point = header.rect().center()
            point.setX(header.sectionViewportPosition(column) + header.sectionSize(column) // 2)
            QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=point)

        assert header.sortIndicatorSection() == 0
        assert header.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
        click_header(0)
        assert text_rows(table) == [zeta, beta, child, alpha]
        click_header(0)
        assert rows() == expected

        for column, values in ((1, ["2", "2", "10", "19"]), (2, ["0", "2", "2", "10"])):
            click_header(column)
            assert text_rows(table, column) == values
            click_header(column)
            assert text_rows(table, column) == values[::-1]

        click_header(3)
        assert text_rows(table) == [beta, alpha, zeta, child]
        click_header(3)
        assert text_rows(table) == [zeta, alpha, beta, child]

        # No operation hook here. Reopening the menu must read current stock.
        card = col.get_card(col.find_cards(f'deck:"{zeta}"')[0])
        card.start_timer()
        col.sched.answerCard(card, 4)
        assert desktop.open_new_card_timeline() is timeline
        wait_until(lambda: text_rows(table, 1) == ["18", "10", "2", "2"],
                   "the studied card leaving the timeline")
        col.sched.schedule_cards_as_new([card.id], reset_counts=True)
        assert desktop.open_new_card_timeline() is timeline
        wait_until(lambda: text_rows(table, 1) == ["19", "10", "2", "2"],
                   "the reset card returning to the timeline")
        assert header.sortIndicatorSection() == 3
        assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
        assert text_rows(table) == [zeta, alpha, beta, child]

        col.undo()  # Reset
        col.undo()  # Answer and today’s study count
        zeta_deck = col.decks.get_legacy(roots[-1])
        zeta_deck["newLimitToday"] = {"limit": 9, "today": col.sched.today}
        col.decks.update_dict(zeta_deck)
        gui_hooks.operation_did_execute(OpChanges(deck=True), None)
        wait_until(lambda: table.isVisible() and text_rows(table) == [zeta, alpha, beta, child],
                   "the refreshed timeline with tied days in remaining-card order")
        assert text_rows(table, 3) == ["6 days", "6 days", "1 day", "Paused"]
        assert header.sortIndicatorSection() == 3
        assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
        assert table.item(0, 2).toolTip() == "Today’s remaining allowance: 9"

        zeta_deck["newLimitToday"]["today"] = col.sched.today - 1
        col.decks.update_dict(zeta_deck)
        gui_hooks.day_did_change()
        wait_until(lambda: table.isVisible() and text_rows(table) == [zeta, alpha, beta, child],
                   "the expired override in descending days order")
        assert header.sortIndicatorSection() == 3
        assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
        assert table.item(0, 3).text() == "10 days"
        assert not table.item(0, 2).toolTip()

        gui_hooks.collection_will_temporarily_close(col)
        assert not timeline.isVisible() and not desktop.dialog.isVisible()
        gui_hooks.collection_did_temporarily_close(col)
    finally:
        desktop.dialog.close()
        if roots:
            col.decks.remove(roots)
        col.set_config("fsrs", original_fsrs)


def new_card_timeline_window_controls(desktop: DesktopCheck):
    desktop.open_inventory(count=len(desktop.mw.col.decks.all_config()))
    timeline = desktop.open_new_card_timeline()
    try:
        assert timeline.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
        size = timeline.size()
        timeline.resize(size.width() + 80, size.height() + 55)
        assert timeline.width() == size.width() + 80
        assert timeline.height() == size.height() + 55

        assert all(button.text() != "Full Screen" for button in timeline.findChildren(QPushButton))
        normal_size = timeline.size()
        timeline.showMaximized()
        assert timeline.isMaximized() and not timeline.isFullScreen()
        timeline.showNormal()
        assert not timeline.isMaximized() and timeline.size() == normal_size

        desktop.mw.app.setActiveWindow(timeline)
        # Isolate the timeline's own shortcuts from Anki's application-wide F11.
        action = desktop.mw.form.actionFullScreen
        action.setEnabled(False)
        try:
            QTest.keyClick(timeline.focusWidget() or timeline, Qt.Key.Key_F11)
            assert timeline.isVisible() and not timeline.isFullScreen()
        finally:
            action.setEnabled(True)
        closed = []
        timeline.finished.connect(closed.append)
        QTest.keyClick(timeline.focusWidget() or timeline, Qt.Key.Key_Escape)
        assert closed

        reopened = desktop.open_new_card_timeline()
        assert reopened is not timeline
        reopened_finished = []
        reopened.finished.connect(reopened_finished.append)
        desktop.dialog.close()
        assert reopened.isVisible() and not reopened_finished
        reopened.close()
        assert reopened_finished
    finally:
        browser = desktop.visible_window("Deck Preset Manager")
        if browser is not None:
            browser.close()
