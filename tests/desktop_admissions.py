"""Desktop checks for admissions."""

from __future__ import annotations

from typing import TYPE_CHECKING
from dataclasses import replace
from itertools import accumulate
from datetime import datetime, timedelta
from threading import Event
import time
from unittest.mock import patch

from anki.decks import UpdateDeckConfigs
from aqt import gui_hooks
from aqt.operations.deck import update_deck_configs
from aqt.webview import StatsWebView
from aqt.qt import (
    QApplication, QComboBox, QLabel, QPoint, QPushButton, QRadioButton, QSplitter, QStyle,
    QStyleOptionButton, QTableWidget, Qt,
)
from PyQt6.QtTest import QTest

from tests.desktop_helpers import text_rows, wait_until
from tests.fixtures import add_deck

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def new_cards_admitted(desktop: DesktopCheck):
    original_profile = desktop.mw.pm.name
    profile = "New Cards Admitted Test"
    desktop.mw.pm.create(profile)
    desktop.switch_profile(profile)
    col = desktop.mw.col
    model = col.models.by_name("Basic")
    col.set_config("fsrs", False)
    try:
        rollover_hour = col.get_preferences().scheduling.rollover
        today = (datetime.now() - timedelta(hours=rollover_hour)).date()

        def renamed_preset_request(deck, preset, name):
            update = col.decks.get_deck_configs_for_update(deck)
            config = next(entry.config for entry in update.all_config if entry.config.id == preset)
            config.name = name
            return UpdateDeckConfigs(
                target_deck_id=deck, configs=[config], limits=update.current_deck.limits,
                card_state_customizer=update.card_state_customizer,
                new_cards_ignore_review_limit=update.new_cards_ignore_review_limit,
                fsrs=update.fsrs, apply_all_parent_limits=update.apply_all_parent_limits,
                fsrs_health_check=update.fsrs_health_check,
            )

        for name, preset_name, count in (
            ("Admitted A", "Preset A", 2),
            ("Admitted B", "Preset B", 10),
            ("Admitted C::Nested", "Preset C", 1),
        ):
            preset = col.decks.add_config_returning_id(preset_name)
            deck = add_deck(col, name, preset)
            if name == "Admitted A":
                # Initialize native Deck Options defaults so the rename only changes the preset.
                col.decks.update_deck_configs(renamed_preset_request(deck, preset, preset_name))
                rename_request = renamed_preset_request(deck, preset, "Renamed preset A")
            for i in range(count):
                note = col.new_note(model)
                note["Front"] = f"{name} {i}"
                col.add_note(note, deck)
                card = note.cards()[0]
                card.start_timer()
                col.sched.answerCard(card, 4)
                if name == "Admitted B" and i == 0:
                    # Ten surviving cards contribute eleven admissions today.
                    col.sched.schedule_cards_as_new([card.id], reset_counts=False)
                    card.load()
                    card.start_timer()
                    col.sched.answerCard(card, 4)
                days_ago = 60 if name.endswith("Nested") else 2 if name.endswith(" A") else 0
                if days_ago:
                    previous_day = datetime.combine(
                        today - timedelta(days=days_ago), datetime.min.time(),
                    ) + timedelta(hours=rollover_hour + 1)
                    col.db.execute(
                        "UPDATE revlog SET id = ? WHERE cid = ?",
                        int(previous_day.timestamp() * 1000) + i, card.id,
                    )
        action = desktop.tool_action("New Cards Admitted")
        assert action.isEnabled()
        action.trigger()
        report = desktop.wait_for_window("New Cards Admitted")
        assert not desktop.visible_window("Deck Preset Manager")
        table = report.findChild(QTableWidget)
        group = report.findChild(QComboBox)
        assert group is not None, "a Group by selector is available"
        assert [group.itemText(index) for index in range(group.count())] == ["Deck", "Preset"]
        assert group.currentText() == "Deck"

        def assert_headings(first):
            assert [table.horizontalHeaderItem(index).text() for index in range(2)] == [
                first, "Cards admitted",
            ]

        def select_group(name):
            group.setCurrentText(name)
            assert group.currentText() == name
            assert_headings("Preset" if name == "Preset" else "Current home deck")

        assert_headings("Current home deck")

        def label_contains(message):
            return any(label.isVisible() and message in label.text()
                       for label in report.findChildren(QLabel))

        period_buttons = sorted(report.findChildren(QRadioButton), key=lambda button: button.x())
        assert [button.text() for button in period_buttons] == [
            "1 month", "3 months", "6 months", "9 months", "12 months",
        ]
        assert all(button.isVisible() and button.isEnabled() for button in period_buttons)
        periods = dict(zip((1, 3, 6, 9, 12), period_buttons, strict=True))

        def assert_period(months):
            assert [period for period, button in periods.items() if button.isChecked()] == [months]

        def select_period(months):
            QTest.mouseClick(periods[months], Qt.MouseButton.LeftButton)
            assert_period(months)

        assert_period(1)
        wait_until(lambda: label_contains("13 cards admitted"), "the default collection total")
        assert text_rows(table) == ["Admitted B", "Admitted A"]
        assert text_rows(table, 1) == ["11", "2"]
        assert label_contains(today.isoformat())
        web = report.findChild(StatsWebView)

        def assert_period_indicator():
            def has_blue_indicator(button):
                option = QStyleOptionButton()
                button.initStyleOption(option)
                indicator = button.style().subElementRect(QStyle.SubElement.SE_RadioButtonIndicator,
                                                           option, button)
                image = button.grab().toImage()
                center = indicator.center() * image.devicePixelRatio()
                color = image.pixelColor(center)
                return color.blue() >= 170 and color.blue() > color.red() + 50

            assert [button for button in period_buttons if has_blue_indicator(button)] == [
                button for button in period_buttons if button.isChecked()
            ], "the checked radio indicator is blue"

        def drag(widget, start, offset):
            # Map the destination before moving a handle that is itself repositioned.
            destination = widget.mapToGlobal(start) + QPoint(offset, 0)
            QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=start)
            QTest.mouseMove(widget, widget.mapFromGlobal(destination))
            QTest.mouseRelease(widget, Qt.MouseButton.LeftButton,
                               pos=widget.mapFromGlobal(destination))
            QApplication.processEvents()

        def column_widths():
            return [table.columnWidth(column) for column in range(2)]

        assert_period_indicator()
        header = table.horizontalHeader()
        splitter = report.findChild(QSplitter)
        assert splitter is not None, "a draggable divider separates the table and chart"
        divider = splitter.handle(1)

        def assert_columns_fill():
            widths = column_widths()
            assert sum(widths) == table.viewport().width(), "both columns fill the table"
            assert all(width >= header.sectionSizeHint(column)
                       for column, width in enumerate(widths)), "both headings fit"
            assert not table.horizontalScrollBar().isVisible()
            return widths

        def assert_ratio(widths):
            deck, count = assert_columns_fill()
            assert abs(deck - sum((deck, count)) * widths[0] / sum(widths)) <= 1

        def drag_divider(delta):
            before = splitter.sizes()
            drag(divider, divider.rect().center(), delta)
            left, right = splitter.sizes()
            assert (left > before[0]) == (delta > 0) and left != before[0], (before, left, right, delta)
            assert (right > before[1]) == (delta < 0) and right != before[1]
            assert table.isVisible()
            assert web.isVisible() and right >= sum(button.width() for button in period_buttons)
            return assert_columns_fill()

        initial = assert_columns_fill()
        wider = drag_divider(90)
        assert all(after > before for after, before in zip(wider, initial))
        assert_ratio(initial)
        narrower = drag_divider(-40)
        assert all(after < before for after, before in zip(narrower, wider))
        assert_ratio(initial)

        for delta in (24, -48):
            before = assert_columns_fill()
            edge = header.sectionViewportPosition(0) + before[0] - 1
            drag(header.viewport(), QPoint(edge, header.height() // 2), delta)
            after = assert_columns_fill()
            assert after == [before[0] + delta, before[1] - delta], "the header split is adjustable"
        custom = assert_columns_fill()
        drag_divider(40)
        assert_ratio(custom)

        drag_divider(splitter.width())
        assert_ratio(custom)
        narrowest = drag_divider(-splitter.width())
        assert abs(narrowest[0] - sum(narrowest) * custom[0] / sum(custom)) > 1
        drag_divider(100)
        assert_ratio(custom)
        pane_widths = splitter.sizes()
        widths = column_widths()

        def bins(first, last):
            def ready_bars():
                bars = desktop.eval_web(web, """
                    Array.from(document.querySelectorAll(
                        "[data-admitted-ready] g.bars rect[data-admitted-start]"
                    ), bar => ({
                        start: bar.dataset.admittedStart, end: bar.dataset.admittedEnd,
                        count: bar.__data__.reduce((sum, [, count]) => sum + count, 0),
                        nativeFill: bar.getAttribute("fill")
                    }))
                """)
                if (web.isVisible() and bars and bars[0]["start"] == first.isoformat()
                        and bars[-1]["end"] == last.isoformat()):
                    return bars
            bars = wait_until(ready_bars, "the admitted report's native histogram")
            cursor = first
            for bar in bars:
                assert bar["nativeFill"]
                assert cursor.isoformat() == bar["start"]
                cursor = datetime.fromisoformat(bar["end"]).date() + timedelta(days=1)
            assert cursor == last + timedelta(days=1)
            assert sum(bar["count"] for bar in bars) == sum(map(int, text_rows(table, 1)))
            chart_state = desktop.eval_web(web, """
                (() => {
                    const chart = document.querySelector("#admitted-chart");
                    const line = chart.querySelector("path.cumulative-overlay");
                    const left = chart.querySelector(".y-ticks");
                    const right = chart.querySelector(".y2-ticks");
                    return {
                        isolated: !chart.innerText.includes("Future Due")
                            && !document.querySelector(".forecast-trends"),
                        dateAxis: chart.querySelectorAll(".x-ticks .tick").length > 0,
                        bucketAxis: left.querySelectorAll(".tick").length > 0
                            && getComputedStyle(left).display !== "none",
                        cumulativeAxis: right.querySelectorAll(".tick").length > 0
                            && getComputedStyle(right).display !== "none",
                        cumulativeVisible: Boolean(line.getAttribute("d"))
                            && getComputedStyle(line).display !== "none",
                        cumulative: Array.from(line.__data__),
                    };
                })()
            """)
            assert chart_state["isolated"] and chart_state["dateAxis"]
            assert chart_state["bucketAxis"], "native left axis shows per-bucket counts"
            assert chart_state["cumulativeVisible"] and chart_state["cumulativeAxis"], (
                "the native cumulative overlay and right axis are visible"
            )
            # The native overlay starts at zero and includes the final zero-width bin.
            expected = list(accumulate([0, *(bar["count"] for bar in bars), 0]))
            assert chart_state["cumulative"] == expected, chart_state["cumulative"]
            return bars

        def hover(start):
            return desktop.eval_web(web, f"""
                (() => {{
                    const target = document.querySelector('g.hover-columns rect[data-admitted-start="{start}"]');
                    target.dispatchEvent(new PointerEvent("pointermove", {{bubbles: true}}));
                    return document.querySelector(".admitted-detail").textContent;
                }})()
            """)

        assert label_contains("The first answer after each reset counts again.")
        first_day = datetime.fromisoformat(next(
            label.text().splitlines()[0].split(" to ")[0]
            for label in report.findChildren(QLabel) if "13 cards admitted" in label.text()
        )).date()
        daily = bins(first_day, today)
        assert all(bar["start"] == bar["end"] for bar in daily)
        assert [(bar["start"], bar["count"]) for bar in daily if bar["count"]] == [
            ((today - timedelta(days=2)).isoformat(), 2), (today.isoformat(), 11),
        ]
        assert hover(first_day) == f"{first_day}\n0 cards admitted"
        assert hover(today) == f"{today}\n11 cards admitted"

        table.sortItems(1, Qt.SortOrder.AscendingOrder)
        assert text_rows(table, 1) == ["2", "11"]
        table.sortItems(0, Qt.SortOrder.AscendingOrder)
        assert text_rows(table) == ["Admitted A", "Admitted B"]
        report.activateWindow()
        periods[1].setFocus()
        wait_until(periods[1].hasFocus, "keyboard focus on the selected report period")
        QTest.keyClick(periods[1], Qt.Key.Key_Right)
        assert_period(3)
        assert_period_indicator()
        wait_until(lambda: label_contains("14 cards admitted"), "the three-month total")
        assert splitter.sizes() == pane_widths and column_widths() == widths
        assert text_rows(table) == ["Admitted A", "Admitted B", "Admitted C::Nested"]

        from anki_deck_preset_manager import new_cards_admitted_dialog

        read = new_cards_admitted_dialog.read_new_cards_admitted
        three_months = read(col, 3)
        grouped = bins(three_months.start, today)
        assert any(bar["start"] != bar["end"] for bar in grouped)
        assert any(bar["count"] == 0 for bar in grouped)
        older = next(bar for bar in grouped if bar["count"] == 1)
        assert hover(older["start"]) == f"{older['start']} to {older['end']}\n1 card admitted"
        last = grouped[-1]
        last_label = last["start"] if last["start"] == last["end"] else f"{last['start']} to {last['end']}"
        assert hover(last["start"]) == f"{last_label}\n{last['count']} cards admitted"

        desktop.eval_web(web, """
            window.admittedGroupingProbe = document.querySelector("path.cumulative-overlay");
        """)
        deck_minimum = table.minimumWidth()
        select_group("Preset")
        assert_period(3)
        assert label_contains("14 cards admitted")
        assert text_rows(table) == ["Preset A", "Preset B", "Preset C"]
        table.sortItems(1, Qt.SortOrder.AscendingOrder)
        assert text_rows(table, 1) == ["1", "2", "11"]
        assert table.minimumWidth() < deck_minimum
        assert_columns_fill()
        assert bins(three_months.start, today) == grouped
        assert desktop.eval_web(web, """
            Boolean(window.admittedGroupingProbe)
            && window.admittedGroupingProbe === document.querySelector("path.cumulative-overlay")
        """), "switching grouping leaves the chart mounted"

        changes = []

        def record_config_change(change, _initiator):
            if change.deck_config:
                changes.append(change)

        gui_hooks.operation_did_execute.append(record_config_change)
        try:
            update_deck_configs(parent=desktop.mw, input=rename_request).run_in_background()
            wait_until(lambda: "Renamed preset A" in text_rows(table),
                       "the renamed preset in the open admissions table")
        finally:
            gui_hooks.operation_did_execute.remove(record_config_change)
        assert len(changes) == 1 and not (changes[0].deck or changes[0].card or changes[0].config)
        assert_period(3)
        assert group.currentText() == "Preset"
        select_period(1)
        wait_until(lambda: label_contains("13 cards admitted"), "the one-month preset total")
        assert group.currentText() == "Preset"
        assert text_rows(table) == ["Renamed preset A", "Preset B"]
        select_period(3)
        wait_until(lambda: label_contains("14 cards admitted"), "the restored three-month total")
        table.sortItems(0, Qt.SortOrder.AscendingOrder)
        select_group("Deck")

        def assert_layout(*, min_gap=0):
            summary = next(label for label in report.findChildren(QLabel)
                           if label.isVisible() and "14 cards admitted" in label.text())

            def centered_plot():
                bounds = desktop.eval_web(web, '''
                    (() => {
                        const heading = document.querySelector("#admitted-chart h1");
                        const plot = document.querySelector("#admitted-chart svg");
                        if (!heading || !plot) return null;
                        return {
                            top: heading.getBoundingClientRect().top,
                            bottom: plot.getBoundingClientRect().bottom,
                            viewportHeight: window.innerHeight,
                            title: heading.textContent,
                        };
                    })()
                ''')
                if bounds and bounds["viewportHeight"] == web.height():
                    table_pane = splitter.widget(0)
                    table_origin = table_pane.mapTo(report, table_pane.rect().topLeft())
                    table_bounds = table_pane.rect().translated(table_origin)
                    origin = web.mapTo(report, web.rect().topLeft())
                    assert table_bounds.right() < origin.x()
                    radio_bounds = [button.rect().translated(button.mapTo(report, button.rect().topLeft()))
                                    for button in period_buttons]
                    row_left = radio_bounds[0].left()
                    row_right = radio_bounds[-1].right()
                    assert len({bounds.top() for bounds in radio_bounds}) == 1
                    assert all(bounds.right() < next_bounds.left()
                               for bounds, next_bounds in zip(radio_bounds, radio_bounds[1:]))
                    assert abs((row_left + row_right) / 2 - origin.x() - web.rect().center().x()) <= 2
                    row_bottom = max(bounds.bottom() for bounds in radio_bounds)
                    assert 0 <= origin.y() - row_bottom <= 12
                    assert summary.geometry().bottom() < min(table_bounds.top(), radio_bounds[0].top())
                    top = origin.y() + bounds["top"]
                    bottom = origin.y() + bounds["bottom"]
                    center = (top + bottom) / 2
                    if (abs(center - table_bounds.center().y()) <= 12
                            and top - table_bounds.top() >= min_gap
                            and table_bounds.bottom() - bottom >= min_gap):
                        return bounds

            plot = wait_until(centered_plot, "the visible chart centered next to the deck table")
            assert plot["title"] == "New Cards Admitted Over Time"

        assert_layout()
        flags = report.windowFlags()
        assert flags & Qt.WindowType.WindowMinimizeButtonHint
        assert flags & Qt.WindowType.WindowMaximizeButtonHint
        assert flags & Qt.WindowType.WindowCloseButtonHint
        report.showMinimized()
        assert report.isMinimized()
        action.trigger()
        wait_until(lambda: report.isVisible() and not report.isMinimized(),
                   "the report to return from the Tools menu")
        assert desktop.wait_for_window("New Cards Admitted") is report
        assert_period(3)
        assert label_contains("14 cards admitted")

        normal_size = report.size()
        report.showMaximized()
        wait_until(report.isMaximized, "the report to maximize")
        assert not report.isFullScreen()
        assert_period(3)
        assert label_contains("14 cards admitted")
        assert_layout()
        report.showNormal()
        wait_until(lambda: not report.isMaximized() and report.size() == normal_size,
                   "the report to return to its normal size")
        assert_period(3)

        # A private Xvfb display can report the maximized state without resizing.
        report.resize(normal_size.width(), normal_size.height() + 180)
        wait_until(lambda: report.height() == normal_size.height() + 180, "the resized report")
        assert_layout(min_gap=30)

        select_period(1)
        wait_until(lambda: label_contains("13 cards admitted"), "the reselected one-month total")
        assert text_rows(table) == ["Admitted A", "Admitted B"]
        bins(first_day, today)

        def check_failure_and_retry():
            chart = new_cards_admitted_dialog.AdmittedChart
            with patch.object(chart, "show_report", side_effect=OSError("test chart asset unavailable")):
                select_period(6)
                wait_until(lambda: label_contains("14 cards admitted")
                           and label_contains("Unable to draw the chart."), "the report without a chart")
                assert not web.isVisible()
                assert text_rows(table, 1) == ["2", "11", "1"]

            original = read(col, 3)
            with patch.object(new_cards_admitted_dialog, "read_new_cards_admitted",
                              return_value=replace(original, rows=(("Admitted A", 1),),
                                                   preset_rows=(("Renamed preset A", 1),),
                                                   daily=(1,) + (0,) * (len(original.daily) - 1))):
                select_period(3)
                wait_until(lambda: label_contains("1 card admitted"), "a singular report total")
            with patch.object(new_cards_admitted_dialog, "read_new_cards_admitted",
                              return_value=replace(original, rows=(("Admitted A", 1234),),
                                                   preset_rows=(("Renamed preset A", 1234),),
                                                   daily=(1234,) + (0,) * (len(original.daily) - 1))):
                select_period(6)
                wait_until(lambda: label_contains("1,234 cards admitted"), "a formatted report total")

            with patch.object(new_cards_admitted_dialog, "read_new_cards_admitted",
                              side_effect=RuntimeError("test load error")):
                select_period(3)
                wait_until(lambda: label_contains("Unable to load"), "retryable report failure")
            retry = next(button for button in report.findChildren(QPushButton)
                         if button.text() == "Retry")
            assert retry.isVisible() and not web.isVisible() and table.rowCount() == 0
            select_group("Preset")
            assert not table.isVisible() and table.rowCount() == 0
            retry.click()
            wait_until(lambda: label_contains("14 cards admitted"), "the successful retry")
            assert text_rows(table) == ["Preset B", "Preset C", "Renamed preset A"]
            select_group("Deck")

        check_failure_and_retry()

        def check_rollover():
            cutoff = read(col, 1).next_rollover
            rollover_reads = []

            def near_rollover(active_col, months):
                if not rollover_reads:
                    snapshot = read(active_col, months, now=cutoff - 1)
                    rollover_reads.append(snapshot)
                    return replace(snapshot, next_rollover=time.time() + 0.25)
                snapshot = read(active_col, months, now=cutoff)
                rollover_reads.append(snapshot)
                return snapshot

            with patch.object(new_cards_admitted_dialog, "read_new_cards_admitted", near_rollover):
                select_period(1)
                wait_until(lambda: len(rollover_reads) == 2
                           and label_contains(rollover_reads[1].end.isoformat()),
                           "the report to refresh at the next study-day cutoff")
            assert rollover_reads[1].end == rollover_reads[0].end + timedelta(days=1)
            bins(rollover_reads[1].start, rollover_reads[1].end)

        check_rollover()

        def check_coalescing_and_profile_switch():
            entered, release = Event(), Event()
            latest_entered, release_latest = Event(), Event()
            called = []
            shown_names = []

            def record_table_name(item):
                if item.column() == 0:
                    shown_names.append(item.text())

            def controlled_read(active_col, months):
                called.append(months)
                snapshot = read(active_col, months)
                if months == 9:
                    entered.set()
                    if not release.wait(6):
                        raise AssertionError("test did not release the report query")
                if months == 1:
                    latest_entered.set()
                    if not release_latest.wait(6):
                        raise AssertionError("test did not release the latest report query")
                return snapshot

            with patch.object(new_cards_admitted_dialog, "read_new_cards_admitted", controlled_read):
                select_period(9)
                table.itemChanged.connect(record_table_name)
                try:
                    wait_until(entered.is_set, "the pending nine-month query")
                    select_period(12)
                    select_period(1)
                    select_group("Preset")
                    assert not table.isVisible()
                    release.set()
                    wait_until(latest_entered.is_set, "the coalesced one-month query")
                    assert not table.isVisible() and table.rowCount() == 0
                    assert not shown_names
                    assert label_contains("Loading new cards admitted")
                finally:
                    table.itemChanged.disconnect(record_table_name)
                    release.set()
                    release_latest.set()
                wait_until(lambda: label_contains("13 cards admitted"), "the latest period only")
            assert called == [9, 1]
            assert text_rows(table) == ["Preset B", "Renamed preset A"]

            entered.clear()
            release.clear()
            unloaded = []
            closed = []
            report.finished.connect(closed.append)
            with patch.object(new_cards_admitted_dialog, "read_new_cards_admitted", controlled_read):
                select_period(9)
                try:
                    wait_until(entered.is_set, "the pending old-profile query")
                    desktop.mw.unloadProfile(lambda: unloaded.append(True))
                finally:
                    release.set()
                wait_until(lambda: unloaded, "the old profile to unload")
                assert closed and desktop.mw.col is None and not desktop.action.isEnabled()
                desktop.mw.pm.openProfile("Other Profile")
                loaded = []
                desktop.mw.loadProfile(lambda: loaded.append(True))
                wait_until(lambda: loaded, "the other profile to load")
                assert action.isEnabled()
                action.trigger()
                other = desktop.wait_for_window("New Cards Admitted")
                wait_until(lambda: any("0 cards admitted" in label.text()
                                       for label in other.findChildren(QLabel)),
                           "an empty report for the other profile")
                assert other.findChild(QTableWidget).rowCount() == 0
                assert other.findChild(QComboBox).currentText() == "Deck"
                assert [button.text() for button in other.findChildren(QRadioButton)
                        if button.isChecked()] == ["1 month"]
                other_web = other.findChild(StatsWebView)
                wait_until(lambda: other_web.isVisible() and desktop.eval_web(other_web, """
                    (() => {
                        const chart = document.querySelector("[data-admitted-ready]");
                        if (!chart) return false;
                        const bars = [...chart.querySelectorAll("g.bars rect[data-admitted-start]")];
                        return bars.length > 0 && bars.every(bar => bar.getAttribute("height") === "0")
                            && !chart.querySelector("path.cumulative-overlay").hasAttribute("d");
                    })()
                """), "the empty native admissions chart")
                other.close()

        check_coalescing_and_profile_switch()

    finally:
        if desktop.mw.col is not None:
            desktop.switch_profile(original_profile)
