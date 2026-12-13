"""Desktop checks for forecast refresh."""

from __future__ import annotations

from typing import TYPE_CHECKING
from threading import Event
import time
from unittest.mock import patch

from anki.decks import DEFAULT_DECK_ID, UpdateDeckConfigs
from aqt.operations.collection import set_preferences
from aqt.operations.deck import update_deck_configs
from aqt.webview import StatsWebView
from aqt.qt import (
    QCheckBox, QComboBox, QDialogButtonBox, QLabel, QSpinBox, Qt,
)
from PyQt6.QtTest import QTest

from tests.desktop_helpers import wait_until
from tests.fixtures import add_deck

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def forecast_loading(desktop: DesktopCheck):
    from anki_deck_preset_manager.forecast_view import ForecastSeries, ProjectedView
    from anki_deck_preset_manager import forecast_dialog

    desktop.mw.col.set_config("fsrs", True)
    from anki_deck_preset_manager.forecast_chart import ForecastChart

    col = desktop.mw.col
    first = col.decks.add_config_returning_id("Pending preset A")
    second = col.decks.add_config_returning_id("Pending preset B")
    selections = []
    note = col.new_note(col.models.by_name("Basic"))
    note["Front"] = "A card outside the two pending presets"
    col.add_note(note, DEFAULT_DECK_ID)

    read_started, release_read = Event(), Event()
    project_started, release_project = Event(), Event()
    read_inputs = forecast_dialog.read_forecast_inputs
    project_view = forecast_dialog.project_view
    deliver_command = ForecastChart._chart_command
    acks = []
    paint_acks = []
    hold_paint = Event()
    failure = Event()
    read_failure = Event()

    def hold_read(col):
        read_started.set()
        assert release_read.wait(8), "release the collection read"
        if read_failure.is_set():
            raise RuntimeError("test capture failure")
        return read_inputs(col)

    def hold_projection(*args, **kwargs):
        should_fail = failure.is_set()
        selections.append(kwargs.get("preset_ids"))
        project_started.set()
        assert release_project.wait(8), "release the projection"
        if should_fail:
            raise RuntimeError("test projection failure")
        _, horizon, _, rate = args
        if rate >= 3:
            days = ((1, rate, 0),) * rate + ((1, 0, 0),) * (horizon - rate)
            return ProjectedView(ForecastSeries(days, (1,) * horizon), None)
        return project_view(*args, **kwargs)

    def hold_ack(chart, command):
        if command.startswith("forecast-ready:"):
            acks.append((chart, command))
        elif hold_paint.is_set() and command.startswith("forecast-presented:"):
            paint_acks.append((chart, command))
        else:
            deliver_command(chart, command)

    try:
        with (patch.object(forecast_dialog, "read_forecast_inputs", hold_read),
              patch.object(forecast_dialog, "project_view", hold_projection),
              patch.object(ForecastChart, "_chart_command", hold_ack)):
            dialog = desktop.open_forecast()
            status = desktop.forecast_control(dialog, QLabel, "Predicted Daily Load status")
            ranges = desktop.forecast_ranges(dialog)
            web = dialog.findChild(StatsWebView)
            rate = desktop.forecast_control(dialog, QSpinBox, "Introductions per day")

            def present():
                return not status.text() and desktop.forecast_presented(web)

            def loading():
                assert status.isVisible() and status.text().startswith("Loading")
                assert not desktop.forecast_detail(web)

            def pixels():
                bounds = web.geometry()
                return dialog.screen().grabWindow(
                    int(dialog.winId()), bounds.x(), bounds.y(), bounds.width(), bounds.height(),
                ).toImage()

            def settled_pixels(previous=None):
                reference = None
                stable_since = 0.0

                def painted():
                    nonlocal reference, stable_since
                    image = pixels()
                    now = time.monotonic()
                    if image != reference:
                        reference, stable_since = image, now
                    elif image != previous and now - stable_since >= .15:
                        return image

                return wait_until(painted, "a settled reference image after publication")

            def inspect():
                desktop.eval_web(web, """(() => {
                    const svg = document.querySelector("[data-forecast-chart] svg");
                    svg.dispatchEvent(new KeyboardEvent("keydown", {key: "Home", bubbles: true}));
                    svg.querySelector("g.hover-columns rect")
                        .dispatchEvent(new PointerEvent("pointermove", {bubbles: true}));
                })()""")

            loading()
            wait_until(read_started.is_set, "the held collection read")
            loading()
            release_read.set()
            wait_until(project_started.is_set, "the held projection")
            loading()
            release_project.set()
            old_chart, old_ack = wait_until(lambda: acks and acks.pop(0), "the initial native ACK")
            loading()
            assert not desktop.eval_web(
                old_chart, 'document.documentElement.hasAttribute("data-forecast-presented")',
            )

            ranges["3 months"].click()
            deliver_command(old_chart, old_ack)
            loading()
            chart, ack = wait_until(lambda: acks and acks.pop(0), "the latest native ACK")
            loading()
            deliver_command(chart, ack)
            wait_until(present, "a current native render")

            dialog.refresh()  # The new snapshot produces the same chart.
            loading()
            wait_until(present, "identical results")
            assert not acks

            presets, all_presets, _ = desktop.forecast_preset_controls(dialog)
            entries = desktop.forecast_preset_entries(presets)
            for pid, item in entries.items():
                if pid not in (first, second):
                    desktop.toggle_forecast_preset(presets, item)
            def unused_presented():
                if acks:
                    deliver_command(*acks.pop(0))
                return present()

            wait_until(unused_presented, "the unused presets' zero-load series")
            project_started.clear()
            release_project.clear()
            desktop.toggle_forecast_preset(presets, entries[second])
            wait_until(project_started.is_set, "the held single-preset projection")
            assert selections[-1] == frozenset((first,))
            desktop.toggle_forecast_preset(presets, entries[second])
            desktop.toggle_forecast_preset(presets, entries[first])
            desktop.toggle_forecast_preset(presets, entries[second])
            assert status.text().startswith("Loading")
            wait_until(lambda: not desktop.forecast_presented(web), "cleared chart during the held projection")
            release_project.set()
            all_presets.click()
            chart, stale_selection_ack = wait_until(lambda: acks and acks.pop(0), "the all-preset native ACK")
            for item in entries.values():
                desktop.toggle_forecast_preset(presets, item)
            deliver_command(chart, stale_selection_ack)
            assert status.text().startswith("Loading")
            assert not desktop.forecast_presented(web) and not desktop.forecast_detail(web)
            all_presets.click()
            wait_until(present, "the latest all-preset result after a superseded render")
            assert selections[-1] is None

            desktop.forecast_control(dialog, QComboBox, "New-card policy").setCurrentText("Custom rate for a deck")
            rate.setValue(3)
            chart, ack = wait_until(lambda: acks and acks.pop(0), "the initial rate fixture")
            deliver_command(chart, ack)
            wait_until(present, "the complete initial rate fixture")
            old_pixels = settled_pixels()
            inspect()
            assert "3 introductions" in desktop.forecast_detail(web)
            wait_until(lambda: pixels() != old_pixels, "the painted old tooltip")

            project_started.clear()
            release_project.clear()
            rate.setValue(4)
            wait_until(project_started.is_set, "the held rate-only projection")
            loading()
            inspect()
            loading()
            assert pixels() == old_pixels, "The old chart should still be painted during projection."
            release_project.set()
            chart, superseded_ack = wait_until(lambda: acks and acks.pop(0), "the superseded rate ACK")
            loading()
            assert pixels() == old_pixels, "A drawn result must wait for its current acknowledgment."

            rate.setFocus()
            rate.lineEdit().selectAll()
            QTest.keyClicks(rate.lineEdit(), "5")
            deliver_command(chart, superseded_ack)
            QTest.qWait(250)
            loading()
            assert not acks and pixels() == old_pixels, "Typing must keep the old chart while the rate settles."
            chart, ack = wait_until(lambda: acks and acks.pop(0), "the final rate ACK")
            loading()
            assert pixels() == old_pixels, "The superseded ACK must leave the complete preview in place."
            deliver_command(chart, ack)
            wait_until(present, "only the final rate should be presented")
            final_pixels = settled_pixels(old_pixels)
            inspect()
            assert "5 introductions" in desktop.forecast_detail(web)

            rate.setValue(6)
            chart, almost_presented = wait_until(lambda: acks and acks.pop(0), "the next drawn rate")
            deliver_command(chart, almost_presented)
            rate.setValue(7)
            chart, ack = wait_until(lambda: acks and acks.pop(0), "a rate requested before the preceding paint")
            loading()
            assert pixels() == final_pixels, "A drawn chart superseded before paint must never be presented."
            deliver_command(chart, ack)
            wait_until(present, "the rate requested before the preceding paint")
            final_pixels = settled_pixels(final_pixels)

            rate.setValue(8)
            chart, expired_ack = wait_until(lambda: acks and acks.pop(0), "the superseded render to expire")
            rate.setValue(9)
            chart._not_ready()
            deliver_command(chart, expired_ack)
            chart, ack = wait_until(lambda: acks and acks.pop(0), "the latest rate ACK after reload")
            loading()
            assert pixels() == final_pixels, "A renderer restart must keep the complete preview."
            deliver_command(chart, ack)
            wait_until(present, "the latest rate after renderer reload")
            final_pixels = settled_pixels(final_pixels)
            inspect()
            assert "9 introductions" in desktop.forecast_detail(web)

            rate.setValue(10)
            chart, ack = wait_until(lambda: acks and acks.pop(0), "the render whose paint confirmation will time out")
            hold_paint.set()
            deliver_command(chart, ack)
            chart, expired_paint = wait_until(lambda: paint_acks and paint_acks.pop(0),
                                              "the held paint confirmation")
            loading()
            assert pixels() == final_pixels
            chart._not_ready()
            deliver_command(chart, expired_paint)
            assert "Unable to draw" in status.text() and pixels() == final_pixels
            hold_paint.clear()

            error_message = status.text()
            project_started.clear()
            rate.setFocus()
            rate.lineEdit().selectAll()
            QTest.keyClick(rate.lineEdit(), Qt.Key.Key_Backspace)
            QTest.keyClick(rate.lineEdit(), Qt.Key.Key_Return)
            QTest.qWait(180)
            assert status.text() == error_message and not project_started.is_set()

            rate.setValue(11)
            chart, ack = wait_until(lambda: acks and acks.pop(0), "the render after a paint timeout")
            deliver_command(chart, ack)
            wait_until(present, "successful retry after a paint timeout")
            final_pixels = settled_pixels(final_pixels)

            rate.setValue(12)
            chart, interrupted_ack = wait_until(lambda: acks and acks.pop(0), "the interrupted rate ACK")
            assert pixels() == final_pixels
            ranges["1 month"].click()
            deliver_command(chart, interrupted_ack)
            chart, ack = wait_until(lambda: acks and acks.pop(0), "the changed range ACK")
            loading()
            assert not desktop.forecast_presented(web)
            wait_until(lambda: pixels() != final_pixels, "a changed range must clear the rate-only preview")
            deliver_command(chart, ack)
            wait_until(present, "the changed range and final rate")
            inspect()
            assert "12 introductions" in desktop.forecast_detail(web)

            ranges["3 months"].click()
            chart, ack = wait_until(lambda: acks and acks.pop(0), "the restored test range ACK")
            deliver_command(chart, ack)
            wait_until(present, "the restored test range")

            ranges["1 month"].click()
            chart, expired_ack = wait_until(lambda: acks and acks.pop(0), "a render to expire")
            release_project.clear()
            project_started.clear()
            ranges["3 months"].click()
            wait_until(project_started.is_set, "the newer held projection")
            chart._not_ready()
            deliver_command(chart, expired_ack)
            loading()
            release_project.set()
            chart, ack = wait_until(lambda: acks and acks.pop(0), "post-timeout native ACK")
            loading()
            deliver_command(chart, ack)
            wait_until(present, "a current native render")

            release_project.clear()
            project_started.clear()
            failure.set()
            ranges["1 month"].click()
            wait_until(project_started.is_set, "the stale projection that will fail")
            ranges["3 months"].click()
            failure.clear()
            release_project.set()
            wait_until(present, "the identical result after a stale error")
            assert not acks

            ranges["1 month"].click()
            chart, expired_ack = wait_until(lambda: acks and acks.pop(0), "the current render timeout")
            chart._not_ready()
            deliver_command(chart, expired_ack)
            assert "Unable to draw" in status.text() and not desktop.forecast_detail(web)

            failure.set()
            ranges["3 months"].click()
            wait_until(lambda: "test projection failure" in status.text(), "current projection error")
            failure.clear()
            ranges["1 month"].click()
            chart, ack = wait_until(lambda: acks and acks.pop(0), "the retried native ACK")
            loading()
            deliver_command(chart, ack)
            wait_until(present, "a current native render")

            ranges["3 months"].click()
            chart, old_ack = wait_until(lambda: acks and acks.pop(0), "an ACK to deliver after close")
            dialog.close()
            deliver_command(chart, old_ack)
            read_failure.set()
            reopened = desktop.open_forecast()
            reopened_status = desktop.forecast_control(reopened, QLabel, "Predicted Daily Load status")
            reopened_web = reopened.findChild(StatsWebView)
            wait_until(lambda: "test capture failure" in reopened_status.text(), "the current capture error")
            assert not desktop.forecast_presented(reopened_web)
            read_failure.clear()
            reopened.refresh()
            chart, ack = wait_until(lambda: acks and acks.pop(0), "the reopened native ACK")
            assert reopened_status.text().startswith("Loading")
            deliver_command(chart, ack)
            wait_until(lambda: not reopened_status.text() and desktop.forecast_presented(reopened_web),
                       "the reopened forecast to present")
            reopened.close()
    finally:
        release_read.set()
        release_project.set()
    col.remove_notes([note.id])
    col.decks.remove_config(first)
    col.decks.remove_config(second)


def forecast_refresh(desktop: DesktopCheck):
    from anki_deck_preset_manager import forecast_dialog

    desktop.mw.col.set_config("fsrs", True)

    col = desktop.mw.col
    preset = col.decks.add_config("Forecast Refresh Test")
    preset["new"]["perDay"] = 1
    col.decks.update_config(preset)
    deck_name = "Forecast Refresh"
    did = add_deck(col, deck_name, preset["id"])
    for index in range(4):
        note = col.new_note(col.models.by_name("Basic"))
        note["Front"] = f"Refresh fixture {index}"
        col.add_note(note, did)

    prefs = col.get_preferences()
    original_rollover = prefs.scheduling.rollover
    reads = []
    read_inputs = forecast_dialog.read_forecast_inputs

    def record_inputs(collection):
        inputs = read_inputs(collection)
        reads.append(inputs.inventory.day_cutoff)
        return inputs

    with patch.object(forecast_dialog, "read_forecast_inputs", record_inputs):
        dialog = desktop.open_forecast()
        status = desktop.forecast_control(dialog, QLabel, "Predicted Daily Load status")
        web = dialog.findChild(StatsWebView)
        tools = desktop.action.menu()
        assert all(action.text() != "Edit New-Card Rates…" for action in tools.actions())
        wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the first forecast")
        assert len(reads) == 1
        saved_rates = desktop.forecast_control(dialog, QCheckBox, "Use saved rates outside this deck tree")
        assert saved_rates.isChecked()

        def first_day_introductions():
            desktop.eval_web(web, """(() => {
                const first = document.querySelector("[data-forecast-chart] g.hover-columns rect");
                first.dispatchEvent(new PointerEvent("pointerleave", {bubbles: true}));
                first.dispatchEvent(new PointerEvent("pointermove", {bubbles: true}));
            })()""")
            return int(desktop.forecast_detail(web).splitlines()[1].split(" · ")[1].split()[0])

        old_introductions = first_day_introductions()
        data = col.decks.get_deck_configs_for_update(did)
        config = next(entry.config for entry in data.all_config if entry.config.id == preset["id"])
        config.config.new_per_day = 3
        request = UpdateDeckConfigs(
            target_deck_id=did, configs=[config], limits=data.current_deck.limits,
            fsrs=data.fsrs, fsrs_health_check=data.fsrs_health_check,
            card_state_customizer=data.card_state_customizer,
            new_cards_ignore_review_limit=data.new_cards_ignore_review_limit,
            apply_all_parent_limits=data.apply_all_parent_limits,
        )
        update_deck_configs(parent=desktop.mw, input=request).run_in_background()
        wait_until(lambda: len(reads) > 1 and not status.text() and desktop.forecast_presented(web),
                   "the forecast after a native new-card rate edit")
        assert saved_rates.isChecked() and first_day_introductions() == old_introductions + 2
        presets, _, summary = desktop.forecast_preset_controls(dialog)
        excluded = col.decks.add_config_returning_id("Excluded by the forecast filter")
        dialog.refresh()

        def entries_after_refresh():
            wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the refreshed preset list")
            return desktop.forecast_preset_entries(presets)

        entries = entries_after_refresh()
        desktop.toggle_forecast_preset(presets, entries[excluded])
        entries_after_refresh()

        renamed = "Renamed forecast preset"
        request.configs[0].name = renamed
        update_deck_configs(parent=desktop.mw, input=request).run_in_background()
        wait_until(lambda: desktop.forecast_preset_entries(presets)[preset["id"]].text() == renamed
                   and not status.text(), "the selected preset renamed by a native operation")
        entries = desktop.forecast_preset_entries(presets)
        assert entries[preset["id"]].checkState() == Qt.CheckState.Checked

        # Legacy/imported collections can contain equally named presets.
        duplicate = col.decks.get_config(excluded)
        duplicate["name"] = renamed
        col.decks.update_config(duplicate)
        dialog.refresh()
        entries = entries_after_refresh()
        assert all(entries[pid].text().startswith(renamed) for pid in (excluded, preset["id"]))
        assert entries[excluded].text() != entries[preset["id"]].text()
        assert entries[excluded].checkState() == Qt.CheckState.Unchecked
        assert entries[preset["id"]].checkState() == Qt.CheckState.Checked

        col.decks.remove_config(excluded)
        dialog.refresh()
        entries = entries_after_refresh()
        assert excluded not in entries
        assert all(item.checkState() == Qt.CheckState.Checked for item in entries.values())
        assert summary.text() != "All presets selected"

        added = col.decks.add_config_returning_id("New preset while selection is custom")
        dialog.refresh()
        entries = entries_after_refresh()
        assert entries[added].checkState() == Qt.CheckState.Unchecked
        desktop.toggle_forecast_preset(presets, entries[added])
        entries_after_refresh()
        assert summary.text() == "All presets selected"

        later = col.decks.add_config_returning_id("New preset while selection is full")
        dialog.refresh()
        entries = entries_after_refresh()
        assert entries[later].checkState() == Qt.CheckState.Checked

        previous_reads = len(reads)
        prefs.scheduling.rollover = (original_rollover + 1) % 24
        set_preferences(parent=desktop.mw, preferences=prefs).run_in_background()
        wait_until(lambda: len(reads) > previous_reads and not status.text() and desktop.forecast_presented(web),
                   "the forecast after the study cutoff changes")
        assert reads[-1] != reads[0] and reads[-1] == col.sched.day_cutoff, reads
        entries = desktop.forecast_preset_entries(presets)
        for pid, item in entries.items():
            if pid != added:
                desktop.toggle_forecast_preset(presets, item)
        entries_after_refresh()
        col.decks.remove_config(added)
        dialog.refresh()
        entries_after_refresh()
        assert desktop.first_day_introductions(web, selected=True) == 0
        assert desktop.first_day_introductions(web) > 0
        assert added not in desktop.forecast_preset_entries(presets)
        desktop.dialog.close()
        assert dialog.isVisible()
        dialog.close()

    prefs.scheduling.rollover = original_rollover
    restored = []
    set_preferences(parent=desktop.mw, preferences=prefs).success(restored.append).run_in_background()
    wait_until(lambda: restored, "restored study-day preferences")
    col.decks.remove_config(later)


def forecast_rate_input(desktop: DesktopCheck):
    from anki_deck_preset_manager import forecast_dialog

    desktop.mw.col.set_config("fsrs", True)
    col = desktop.mw.col
    preset = col.decks.add_config("Forecast Keyboard Test")
    did = add_deck(col, "Forecast Keyboard", preset["id"])
    for index in range(20):
        note = col.new_note(col.models.by_name("Basic"))
        note["Front"] = f"Keyboard fixture {index}"
        col.add_note(note, did)

    dialog = desktop.open_forecast()
    web = dialog.findChild(StatsWebView)
    status = desktop.forecast_control(dialog, QLabel, "Predicted Daily Load status")
    rate = desktop.forecast_control(dialog, QSpinBox, "Introductions per day")
    sources = desktop.forecast_control(dialog, QComboBox, "Top-level deck")
    wait_until(sources.isEnabled, "the keyboard fixture's introduction sources")
    desktop.forecast_control(dialog, QComboBox, "New-card policy").setCurrentText("Custom rate for a deck")
    desktop.forecast_control(dialog, QCheckBox, "Use saved rates outside this deck tree").setChecked(False)
    sources.setCurrentText("Forecast Keyboard")
    wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the zero-rate result")
    finished = []
    dialog.finished.connect(finished.append)

    desktop.mw.app.setActiveWindow(dialog)
    rate.setFocus()
    editor = rate.lineEdit()
    starts = []
    project_view = forecast_dialog.project_view

    def record_rate(inputs, horizon, source, value, **kwargs):
        starts.append((time.monotonic(), value))
        return project_view(inputs, horizon, source, value, **kwargs)

    def check_projected_introductions(number):
        wait_until(lambda: not status.text() and desktop.forecast_presented(web), "the typed rate result")
        desktop.eval_web(web, """
            document.querySelector("[data-forecast-chart] g.hover-columns rect")
                .dispatchEvent(new PointerEvent("pointermove", {bubbles: true}))
        """)
        assert f"{number} introductions" in desktop.forecast_detail(web)

    with patch.object(forecast_dialog, "project_view", record_rate):
        editor.selectAll()
        QTest.keyClick(editor, Qt.Key.Key_Backspace)
        QTest.qWait(1100)
        assert not starts and status.text() == "Enter a valid number of introductions."
        QTest.keyClicks(editor, "1")
        assert status.isVisible() and status.text().startswith("Loading")
        QTest.qWait(650)
        assert not starts and dialog.focusWidget() in (rate, editor), (starts, dialog.focusWidget())
        QTest.keyClicks(editor, "5")
        last_edit = time.monotonic()
        QTest.qWait(600)
        assert not starts and dialog.focusWidget() in (rate, editor), (starts, dialog.focusWidget())
        assert status.isVisible() and status.text().startswith("Loading")
        wait_until(lambda: starts, "a rate projection after the last keystroke")
        assert len(starts) == 1 and starts[0][1] == 15 and starts[0][0] >= last_edit + 0.95, starts
        check_projected_introductions(15)

        for key, number in ((Qt.Key.Key_Return, 2), (Qt.Key.Key_Enter, 4)):
            starts.clear()
            editor.selectAll()
            QTest.keyClicks(editor, str(number))
            QTest.qWait(120)
            assert not starts
            pressed = time.monotonic()
            QTest.keyClick(editor, key)
            assert not finished and dialog.isVisible(), "Enter must keep the forecast open."
            assert status.text().startswith("Loading") and rate.value() == number
            wait_until(lambda: starts, "an immediate rate projection after Enter")
            assert starts[0][1] == number and starts[0][0] < pressed + .8, starts
            check_projected_introductions(number)
            QTest.qWait(1050)
            assert len(starts) == 1, "Enter must consume the pending typed edit."

        starts.clear()
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
            rate.setFocus()
            editor.selectAll()
            QTest.keyClick(editor, Qt.Key.Key_Backspace)
            QTest.keyClick(editor, key)
            assert not finished and not status.text().startswith("Loading")
            assert not status.text(), (key, editor.text(), status.text())
            check_projected_introductions(4)
            assert not starts, "Reverting an empty edit cannot start a new projection."

        rate.setFocus()
        step_started = time.monotonic()
        QTest.keyClick(editor, Qt.Key.Key_Up)
        wait_until(lambda: starts, "a projection from the spin increment")
        assert starts[0][0] < step_started + .8, starts
        check_projected_introductions(5)

    QTest.keyClick(editor, Qt.Key.Key_Escape)
    assert finished
    reopened = desktop.open_forecast()
    assert desktop.forecast_control(reopened, QSpinBox, "Introductions per day").value() == 0
    close = reopened.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Close)
    close.click()
    assert not reopened.isVisible()
    desktop.dialog.close()


def forecast_fsrs_disabled(desktop: DesktopCheck):
    from anki_deck_preset_manager import forecast_dialog

    col = desktop.mw.col
    col.set_config("fsrs", False)
    read_started, release_read = Event(), Event()
    read_inputs = forecast_dialog.read_forecast_inputs

    def hold_read(collection):
        read_started.set()
        assert release_read.wait(8), "release the FSRS-disabled collection read"
        return read_inputs(collection)

    try:
        with patch.object(forecast_dialog, "read_forecast_inputs", hold_read):
            chart = desktop.open_forecast()
            wait_until(read_started.is_set, "the held FSRS-disabled inventory capture")
            rate = desktop.forecast_control(chart, QSpinBox, "Introductions per day")
            rate.setFocus()
            rate.lineEdit().selectAll()
            QTest.keyClicks(rate.lineEdit(), "17")
            release_read.set()
            status = desktop.forecast_control(chart, QLabel, "Predicted Daily Load status")
            message = "Enable FSRS in Anki’s Deck Options to see Predicted Daily Load."
            wait_until(lambda: status.text() == message, "the FSRS-disabled forecast explanation")
            QTest.qWait(1100)  # Let the typed-rate debounce expire.
            assert status.text() == message
            assert not desktop.forecast_control(chart, QComboBox, "New-card policy").isEnabled()
            assert not desktop.forecast_control(chart, QComboBox, "Top-level deck").isEnabled()
            assert not desktop.forecast_control(chart, QCheckBox, "Use saved rates outside this deck tree").isEnabled()
            assert not rate.isEnabled()
            presets, all_presets, _ = desktop.forecast_preset_controls(chart)
            assert not presets.isEnabled() and not all_presets.isEnabled()
            assert not desktop.forecast_presented(chart.findChild(StatsWebView))
            chart.close()
            desktop.dialog.close()
    finally:
        release_read.set()
        col.set_config("fsrs", True)
