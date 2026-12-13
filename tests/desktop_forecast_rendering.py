"""Desktop checks for forecast rendering."""

from __future__ import annotations

from typing import TYPE_CHECKING
from datetime import datetime
from math import floor, log10
import re
from statistics import linear_regression
import time
from unittest.mock import patch

from anki.consts import QUEUE_TYPE_REV
from anki.decks import DEFAULT_DECK_CONF_ID
import aqt
from aqt.webview import StatsWebView
from aqt.qt import (
    QCheckBox, QComboBox, QLabel, QSpinBox, Qt,
)
from PyQt6.QtTest import QTest

from tests.desktop_helpers import wait_until
from tests.fixtures import add_deck

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def forecast_chart(desktop: DesktopCheck):
    from anki_deck_preset_manager.forecast import read_study_day_clock, simulate_forecast
    from anki_deck_preset_manager.forecast_view import read_forecast_inputs
    from anki.cards_pb2 import FsrsMemoryState
    from anki.consts import CARD_TYPE_REV

    col = desktop.mw.col
    col.set_config("fsrs", True)
    shared = col.decks.add_config("Forecast Chart Test")
    shared["new"]["perDay"] = 1
    # Give the chart fixture a predictable daily FSRS return regardless of
    # the seeded grades. Other review cards have only a first due event.
    shared["new"]["delays"] = []
    shared["lapse"]["delays"] = []
    shared["rev"]["maxIvl"] = 1
    col.decks.update_config(shared)
    outside = col.decks.add_config_returning_id("Outside the forecast selection")
    french = "Forecast French"
    vocabulary = "Forecast French::Vocabulary"
    advanced = "Forecast French::Vocabulary::Advanced"
    unrelated = "Forecast French Club"
    empty = "Forecast Empty"
    leaf = "Forecast Empty::Middle::Leaf"
    decks = {
        french: add_deck(
            col, french, shared["id"], newLimit=0,
            newLimitToday={"limit": 2, "today": col.sched.today},
        ),
        vocabulary: add_deck(col, vocabulary, shared["id"]),
        advanced: add_deck(col, advanced, shared["id"]),
        unrelated: add_deck(col, unrelated, outside),
        empty: add_deck(col, empty, DEFAULT_DECK_CONF_ID),
        leaf: add_deck(col, leaf, DEFAULT_DECK_CONF_ID),
    }
    selected = col.decks.selected()
    col.decks.new_filtered("Filtered forecast source")
    col.decks.select(selected)

    def card(path, queue=None, day=0):
        note = col.new_note(col.models.by_name("Basic"))
        note["Front"] = f"Forecast card {col.note_count()}"
        note["Back"] = "Answer"
        col.add_note(note, decks[path])
        added = note.cards()[0]
        if queue is not None:
            added.queue = queue
            added.due = col.sched.today + day
            added.type = CARD_TYPE_REV
            if path in (french, vocabulary):
                added.memory_state = FsrsMemoryState(stability=3, difficulty=5)
                added.last_review_time = int(time.time()) - 86_400
            col.update_card(added)
        return added.id

    for source in (french, vocabulary, advanced, unrelated, leaf):
        card(source)
    card(french, QUEUE_TYPE_REV)
    card(vocabulary, QUEUE_TYPE_REV)
    for offset in (0, 30, 31, 89, 90, 178, 269):
        card(unrelated, QUEUE_TYPE_REV, offset)
    before_cards = col.db.all("select * from cards order by id")
    before_answers = col.db.all("select * from revlog order by id")
    before_configs = {cfg["id"]: cfg for cfg in col.decks.all_config()}
    before_limits = col.decks.get_legacy(decks[french])
    before_undo = col.undo_status()
    graph_prefs_before_forecast = col._backend.get_graph_preferences()
    dialog = desktop.open_forecast()
    web = dialog.findChild(StatsWebView)
    assert web is not None, "The forecast should use the installed Stats webview."
    ranges = desktop.forecast_ranges(dialog)
    assert list(ranges) == ["1 month", "3 months", "6 months", "9 months", "12 months"]
    assert len({button.y() for button in ranges.values()}) == 1
    assert ranges["1 month"].isChecked() and not ranges["3 months"].isChecked()
    assert not any(widget.accessibleName() == "Forecast study day"
                   for widget in dialog.findChildren(QSpinBox))
    policy = desktop.forecast_control(dialog, QComboBox, "New-card policy")
    assert [policy.itemText(i) for i in range(policy.count())] == [
        "Saved rates across the collection", "No introductions anywhere", "Custom rate for a deck",
    ]
    sources = desktop.forecast_control(dialog, QComboBox, "Top-level deck")
    all_top_level = desktop.forecast_control(dialog, QCheckBox, "Use saved rates outside this deck tree")
    rate = desktop.forecast_control(dialog, QSpinBox, "Introductions per day")
    status = desktop.forecast_control(dialog, QLabel, "Predicted Daily Load status")

    def hover(day, expected=None):
        desktop.eval_web(web, f"""(() => {{
            const columns = document.querySelectorAll("[data-forecast-chart] g.hover-columns rect");
            const column = [...columns].find(rect => rect.__data__[0].x0 === {day - 1});
            column.dispatchEvent(new PointerEvent("pointermove", {{bubbles: true}}));
            const rect = column.getBoundingClientRect();
            column.dispatchEvent(new MouseEvent("mousemove", {{
                bubbles: true, clientX: rect.x + rect.width / 2, clientY: rect.y + rect.height / 2,
            }}));
        }})()""")
        detail = desktop.forecast_detail(web)
        assert detail and (expected is None or detail.splitlines()[1] == f"Collection: {expected}"), (day, detail)
        return detail

    def graph():
        return desktop.eval_web(web, """(() => {
            const svg = document.querySelector('[data-forecast-chart] svg');
            if (!svg || !document.documentElement.hasAttribute("data-forecast-presented")) return null;
            return {
                path: location.pathname,
                title: document.querySelector('[data-forecast-chart] h1').textContent.trim(),
                documentStart: performance.timeOrigin,
                legend: [...document.querySelector(".forecast-legend").children]
                    .filter(entry => entry.getClientRects().length).map(entry => entry.textContent),
                legendVisible: [...document.querySelector(".forecast-legend").children]
                    .filter(entry => entry.getClientRects().length).every(entry => {
                        const bounds = entry.getBoundingClientRect();
                        return bounds.width > 0 && bounds.height > 0 && bounds.left >= 0 && bounds.top >= 0
                            && bounds.right <= window.innerWidth && bounds.bottom <= window.innerHeight;
                    }),
                accessibleName: svg.getAttribute("aria-label"),
                xTicks: [...svg.querySelectorAll('.x-ticks .tick')].map(tick => [
                    tick.__data__, Number(tick.textContent),
                ]),
                lastTickVisible: [...svg.querySelectorAll(".x-ticks .tick text")]
                    .every(label => label.getBoundingClientRect().bottom <= window.innerHeight),
                settled: ![svg, ...svg.querySelectorAll("*")].some(node => node.__transition),
                nativeRanges: [...svg.querySelectorAll("g.hover-columns rect")].map(hover => [
                    hover.__data__[0].x0, hover.__data__[0].x1,
                ]),
                ticks: [...svg.querySelectorAll('.y-ticks .tick')].map(tick => [
                    tick.__data__, Number(tick.textContent),
                ]),
                anchor: [...svg.querySelectorAll('g.bars rect')].find(bar => bar.__data__.x0
                    === bar.__data__.x1).getAttribute('x'),
                trends: [...svg.querySelectorAll('line[data-forecast-trend]')].map(line => [
                    Number(line.getAttribute('x1')), Number(line.getAttribute('x2')),
                    Number(line.getAttribute('y1')), Number(line.getAttribute('y2')),
                ]),
                bars: [...svg.querySelectorAll('g.bars rect[data-forecast-day]')].map(bar => {
                    const binding = bar.__data__;
                    const key = bar.dataset.forecastGradient;
                    const gradient = key && document.getElementById(key);
                    return {
                        range: [binding.x0, binding.x1],
                        total: binding.reduce((sum, datum) => sum + datum[1], 0),
                        x: Number(bar.getAttribute('x')),
                        width: Number(bar.getAttribute('width')),
                        screenWidth: bar.getBoundingClientRect().width,
                        height: Number(bar.getAttribute('height')),
                        native: bar.getAttribute('fill'),
                        stops: gradient ? [...gradient.children].map(stop => [
                            Number(stop.getAttribute('offset')),
                            stop.getAttribute('stop-color'),
                            Number(stop.getAttribute('stop-opacity')),
                        ]) : [],
                    };
                }),
            };
        })()""")

    def native_days(length, expected=None, *, bucket_width=1, resizing=False):
        ranges_expected = [[i, i + bucket_width] for i in range(0, length, bucket_width)]

        def ready():
            current = graph()
            if (current and [bar["range"] for bar in current["bars"]] == ranges_expected
                    and current["ticks"] and current["trends"]
                    and (not resizing or current["settled"])
                    and (expected is None or expected(current["bars"]))):
                return current

        data = wait_until(ready, "native Future Due buckets")
        assert (data["path"], data["title"]) == ("/graphs", "Predicted Daily Load")
        assert all(bar["width"] > 0 for bar in data["bars"])
        assert data["settled"], "Loading cleared before the native bar and axis transitions ended."
        assert data["nativeRanges"] == ranges_expected + [[length, length]]
        assert data["xTicks"][0] == [0, 0], data["xTicks"]
        assert all(raw == label for raw, label in data["xTicks"]), data["xTicks"]
        assert all(raw / bucket_width == label for raw, label in data["ticks"]), data["ticks"]
        span = f"{bucket_width} study days" if bucket_width > 1 else "1 study day"
        workload = "Daily averages in cards per study day" if bucket_width > 1 else "Cards per study day"
        assert not any("Each x step spans" in entry for entry in data["legend"]), data["legend"]
        assert data["legendVisible"] and data["lastTickVisible"]
        if bucket_width > 1:
            assert "Horizontal axis: elapsed study days from today." in data["accessibleName"], data["accessibleName"]
            assert f"Each bar spans {span}." in data["accessibleName"], data["accessibleName"]
        assert f"Vertical axis: {workload.lower()}." in data["accessibleName"], data["accessibleName"]
        left, right = data["bars"][0]["x"], float(data["anchor"])
        half_bucket = (right - left) * bucket_width / (2 * length)
        assert all(abs(x1 - left - half_bucket) < .01 and abs(x2 - right + half_bucket) < .01
                   for x1, x2, _, _ in data["trends"]), data["trends"]
        return data

    presets, all_presets, summary = desktop.forecast_preset_controls(dialog)
    initial = native_days(31)
    hover(1, "3 previously studied · 4 introductions · 0 follow-ups · 7 total")
    saved_policy, no_introductions, custom_policy = [policy.itemText(i) for i in range(policy.count())]
    assert policy.currentText() == saved_policy and rate.value() == 0
    assert all(not control.isVisible() for control in (sources, rate, all_top_level))
    assert all_top_level.isChecked()
    choices = [sources.itemText(i) for i in range(sources.count())]
    assert french in choices and unrelated in choices and empty in choices
    assert "Filtered forecast source" not in choices
    assert all("::" not in choice for choice in choices)

    checked = Qt.CheckState.Checked
    selected_ids = {shared["id"], DEFAULT_DECK_CONF_ID}
    entries = desktop.forecast_preset_entries(presets)
    assert set(entries) == set(before_configs)
    assert all(item.checkState() == checked for item in entries.values())
    assert summary.text() == "All presets selected"
    presets.setFocus()
    QTest.keyClick(presets, Qt.Key.Key_Home)
    QTest.keyClick(presets, Qt.Key.Key_Down)
    assert presets.currentRow() == 1
    for preset_id, item in entries.items():
        if preset_id not in selected_ids:
            desktop.toggle_forecast_preset(presets, item)
    assert {pid for pid, item in entries.items() if item.checkState() == checked} == selected_ids
    assert summary.text() == "2 of {} presets selected".format(len(entries))

    inputs = read_forecast_inputs(col)
    own_decks = [did for did, deck in inputs.snapshot.decks.items() if deck.preset_id in selected_ids]
    scenario = simulate_forecast(inputs.snapshot, 180, {}, saved_rates=True)
    zero_new = simulate_forecast(inputs.snapshot, 180, {})

    categories = ("existing", "introductions", "follow_ups")

    def daily_counts(result, day, deck_ids):
        return tuple(sum(getattr(result.by_deck[did][day], category).cards for did in deck_ids)
                     for category in categories)

    highlighted = [daily_counts(scenario, day, own_decks) for day in range(180)]
    collection = [daily_counts(scenario, day, scenario.by_deck) for day in range(180)]
    baseline_daily = [daily_counts(zero_new, day, zero_new.by_deck)[0] for day in range(180)]
    subset = native_days(31)
    assert [bar["total"] for bar in subset["bars"]] == list(map(sum, collection[:31]))
    assert subset["ticks"] == initial["ticks"] and subset["trends"] == initial["trends"]
    assert [bar["height"] for bar in subset["bars"]] == [bar["height"] for bar in initial["bars"]]
    assert "Stronger: selected · Muted: other decks" in subset["legend"]
    first_stops = subset["bars"][0]["stops"]
    assert [(offset, opacity) for offset, _, opacity in first_stops] == [
        (0, 1), (2 / 7, 1), (2 / 7, .38), (3 / 7, .38),
        (3 / 7, 1), (6 / 7, 1), (6 / 7, .38), (1, .38),
    ]
    assert first_stops[0][1] == first_stops[2][1] == subset["bars"][0]["native"]
    assert first_stops[4][1] == first_stops[6][1] != first_stops[0][1]

    labels = ("previously studied", "introductions", "follow-ups", "total")

    def breakdown(counts):
        return " · ".join(f"{value:g} {label}" for value, label in zip((*counts, sum(counts)), labels))

    def check_highlighted_hover(all_counts, selected_counts, zero, running, unit=""):
        detail = hover(1, breakdown(all_counts) + unit)
        assert detail.splitlines()[2] == f"Selected: {breakdown(selected_counts)}{unit}"
        assert detail.splitlines()[-1] == f"Without new cards: {zero:g}{unit} · Running total: {running}"
        return detail

    check_highlighted_hover(collection[0], highlighted[0], baseline_daily[0], sum(collection[0]))
    ranges["6 months"].click()
    subset = native_days(180, bucket_width=2)
    assert [bar["total"] for bar in subset["bars"]] == [
        sum(collection[day]) + sum(collection[day + 1]) for day in range(0, 180, 2)
    ]
    first_group = tuple((first + next_day) / 2 for first, next_day in zip(*collection[:2]))
    selected_group = tuple((first + next_day) / 2 for first, next_day in zip(*highlighted[:2]))
    grouped_detail = check_highlighted_hover(first_group, selected_group, sum(baseline_daily[:2]) / 2,
                                             sum(map(sum, collection[:2])), " per study day")
    assert desktop.eval_web(web, """(() => {
        const svg = document.querySelector("[data-forecast-chart] svg");
        svg.dispatchEvent(new PointerEvent("pointerleave"));
        svg.focus();
        svg.dispatchEvent(new KeyboardEvent("keydown", {key: "Home", bubbles: true}));
        return document.activeElement === svg;
    })()""")
    assert desktop.forecast_detail(web) == grouped_detail
    for label, series in (("No introductions anywhere · N(x)", baseline_daily),
                          ("Scenario total trend · T(x)", list(map(sum, collection)))):
        averages = [(series[d] + series[d + 1]) / 2 for d in range(0, 180, 2)]
        slope, intercept = linear_regression(range(1, 180, 2), averages)
        sign = "-" if intercept < 0 else "+"
        assert f"{label} = {slope:.3g}x {sign} {abs(intercept):.3g}" in subset["legend"]

    for preset_id in selected_ids:
        desktop.toggle_forecast_preset(presets, entries[preset_id])
    muted = native_days(180, bucket_width=2)
    assert muted["ticks"] == subset["ticks"] and muted["trends"] == subset["trends"]
    assert [bar["height"] for bar in muted["bars"]] == [bar["height"] for bar in subset["bars"]]
    assert muted["bars"][0]["stops"] and all(stop[2] == .38 for stop in muted["bars"][0]["stops"])
    check_highlighted_hover(first_group, (0, 0, 0), sum(baseline_daily[:2]) / 2,
                           sum(map(sum, collection[:2])), " per study day")
    policy.setCurrentText(custom_policy)
    assert all(control.isVisible() for control in (sources, rate, all_top_level))
    assert [sources.itemText(i) for i in range(sources.count())] == choices
    sources.setCurrentText(empty)
    rate.setValue(2)
    all_top_level.click()
    all_presets.setFocus()
    QTest.keyClick(all_presets, Qt.Key.Key_Space)
    native_days(180, bucket_width=2, expected=lambda bars: bars[0]["total"] == 6)
    assert ranges["6 months"].isChecked() and sources.currentText() == empty
    assert not all_top_level.isChecked() and rate.value() == 2
    assert summary.text() == "All presets selected"
    policy.setCurrentText(saved_policy)
    rate.setValue(0)
    all_top_level.setChecked(True)
    ranges["1 month"].click()
    native_days(31, lambda bars: bars[0]["total"] == 7)

    policy.setCurrentText(custom_policy)
    sources.setCurrentText(empty)
    native_days(31, lambda bars: bars[0]["total"] == 6)
    hover(1, "3 previously studied · 3 introductions · 0 follow-ups · 6 total")
    rate.setValue(2)
    native_days(31, lambda bars: bars[0]["total"] == 7)
    hover(1, "3 previously studied · 4 introductions · 0 follow-ups · 7 total")

    all_top_level.click()
    assert sources.isEnabled() and rate.isEnabled() and sources.currentText() == empty
    native_days(31, lambda bars: bars[0]["total"] == 4)
    hover(1, "3 previously studied · 1 introductions · 0 follow-ups · 4 total")
    hover(2, "2 previously studied · 0 introductions · 0 follow-ups · 2 total")
    assert desktop.open_forecast(with_browser=False) is dialog
    dialog.refresh()
    native_days(31, lambda bars: bars[0]["total"] == 4)
    assert not all_top_level.isChecked()
    assert (sources.currentText(), rate.value()) == (empty, 2)
    assert ranges["1 month"].isChecked()

    policy.setCurrentText(no_introductions)
    assert all(not control.isVisible() for control in (sources, rate, all_top_level))
    baseline = native_days(31, lambda bars: bars[0]["total"] == 3)
    assert baseline["bars"][30]["total"] == 3 and not any(bar["stops"] for bar in baseline["bars"])
    today = hover(1, "3 previously studied · 0 introductions · 0 follow-ups · 3 total")
    assert today.startswith("Today · ") and "\n" in today

    policy.setCurrentText(custom_policy)
    sources.setCurrentText(french)
    projected = native_days(31, lambda bars: bars[0]["total"] == 5)
    hover(1, "3 previously studied · 2 introductions · 0 follow-ups · 5 total")
    peak = projected["bars"][1]
    assert peak["total"] == 5 and max(label for _, label in projected["ticks"]) >= 5
    last = projected["bars"][-1]
    assert last["total"] == 6 and abs(peak["height"] / last["height"] - 5 / 6) < 0.015
    assert len(peak["stops"]) == 6 and peak["native"] == peak["stops"][0][1]
    assert [stop[0] for stop in peak["stops"]] == [0, .4, .4, .6, .6, 1]
    assert all(stop[2] == 1 for stop in peak["stops"])
    assert len({stop[1] for stop in peak["stops"]}) == 3
    mixed = hover(2, "2 previously studied · 1 introductions · 2 follow-ups · 5 total")
    assert mixed.splitlines()[-1] == "Without new cards: 2 · Running total: 10"
    assert desktop.eval_web(web, """[...document.querySelectorAll(".tooltip")]
        .every(tooltip => getComputedStyle(tooltip).display === "none")""")
    hover(3, "2 previously studied · 0 introductions · 3 follow-ups · 5 total")
    first_tail = hover(31, "3 previously studied · 0 introductions · 3 follow-ups · 6 total")
    assert first_tail.splitlines()[0] != today.splitlines()[0]

    assert desktop.eval_web(web, """(() => {
        const svg = document.querySelector("[data-forecast-chart] svg");
        svg.dispatchEvent(new PointerEvent("pointerleave"));
        svg.focus();
        svg.dispatchEvent(new KeyboardEvent("keydown", {key: "ArrowRight", bubbles: true}));
        return document.activeElement === svg;
    })()""")
    assert desktop.forecast_detail(web) == mixed

    def keypress(key):
        desktop.eval_web(web, f"""(() => {{
            const svg = document.querySelector("[data-forecast-chart] svg");
            svg.focus();
            svg.dispatchEvent(new KeyboardEvent("keydown", {{key: "{key}", bubbles: true}}));
        }})()""")
        return desktop.forecast_detail(web)

    ranges["3 months"].click()
    long = native_days(90)
    assert ranges["3 months"].isChecked() and not ranges["1 month"].isChecked()
    assert long["bars"][31]["total"] == long["bars"][89]["total"] == 6
    assert long["documentStart"] == initial["documentStart"]
    long_tail = hover(90, "3 previously studied · 0 introductions · 3 follow-ups · 6 total")
    assert long_tail.splitlines()[0] != first_tail.splitlines()[0]
    width = web.width()
    dialog.resize(dialog.width() + 100, dialog.height() + 100)
    wait_until(lambda: web.width() > width, "native forecast resized")
    resized = native_days(
        90, lambda bars: bars[0]["screenWidth"] > long["bars"][0]["screenWidth"] + .1, resizing=True,
    )
    assert resized["legend"] == long["legend"]

    for label, horizon, bucket_width, first_counts, last_counts, group_totals in (
        ("6 months", 180, 2, "2.5 previously studied · 1.5 introductions · 1 follow-ups · 5 total",
         "2.5 previously studied · 0 introductions · 3 follow-ups · 5.5 total", (10, 11)),
        ("9 months", 270, 5, "2.2 previously studied · 0.6 introductions · 2.2 follow-ups · 5 total",
         "2.2 previously studied · 0 introductions · 3 follow-ups · 5.2 total", (25, 26)),
    ):
        start = time.monotonic()
        ranges[label].click()
        grouped = native_days(horizon, bucket_width=bucket_width)
        if horizon == 270:
            print(f"270-day forecast presented in {time.monotonic() - start:.2f}s", flush=True)
        assert [label for label, button in ranges.items() if button.isChecked()] == [label]
        assert grouped["documentStart"] == initial["documentStart"]
        assert grouped["bars"][0]["total"] == group_totals[0]
        assert grouped["bars"][-1]["total"] == group_totals[1]
        if bucket_width == 2:
            width = web.width()
            dialog.resize(dialog.width() - 70, dialog.height() - 35)
            wait_until(lambda: web.width() < width, "two-day forecast resized")
            resized = native_days(
                horizon, lambda bars: bars[0]["screenWidth"] < grouped["bars"][0]["screenWidth"] - .1,
                bucket_width=bucket_width, resizing=True,
            )
            assert resized["legend"] == grouped["legend"]
        first_group = hover(1, f"{first_counts} per study day")
        last_group = hover(horizon - bucket_width + 1, f"{last_counts} per study day")
        assert first_group.startswith("Today · ") and "–" in last_group.splitlines()[0]
        assert first_group.splitlines()[0] != last_group.splitlines()[0]
        for key, detail in (("Home", first_group), ("End", last_group)):
            assert keypress(key) == detail
        previous = keypress("ArrowLeft")
        assert previous and previous not in (last_group, first_group)
        assert keypress("ArrowRight") == last_group

    ranges["12 months"].click()
    year = native_days(365, bucket_width=5)
    assert len(year["bars"]) == 73
    study_start = datetime.fromtimestamp(read_study_day_clock(col).start_at(0)).date().isoformat()
    first_dates, last_dates = desktop.eval_web(web, f"""(() => {{
        const date = day => {{
            const value = new Date("{study_start}T00:00:00Z");
            value.setUTCDate(value.getUTCDate() + day);
            return value;
        }};
        const format = new Intl.DateTimeFormat(undefined, {{
            weekday: "short", month: "short", day: "numeric", timeZone: "UTC",
        }});
        return [[0, 4], [360, 364]].map(([first, last]) => format.formatRange(date(first), date(last)));
    }})()""")
    assert hover(1).splitlines()[0] == f"Today · {first_dates}"
    year_end = hover(361)
    assert year_end == keypress("End") and year_end.splitlines()[0] == last_dates
    assert year_end.splitlines()[1].endswith("total per study day")
    assert year_end.splitlines()[0] != last_group.splitlines()[0]

    width = web.width()
    dialog.resize(dialog.width() - 80, dialog.height() - 25)
    wait_until(lambda: web.width() < width, "grouped forecast resized")
    resized = native_days(
        365, lambda bars: bars[0]["screenWidth"] < year["bars"][0]["screenWidth"] - .1,
        bucket_width=5, resizing=True,
    )
    assert resized["legend"] == year["legend"]

    ranges["3 months"].click()
    rate.setValue(0)
    empty_tips = native_days(90, lambda bars: not any(bar["stops"] for bar in bars))
    assert empty_tips["bars"][30]["total"] == empty_tips["bars"][31]["total"] == 3
    assert empty_tips["bars"][89]["total"] == 3
    # The first 31 totals are identical. Old 90-day bins must not satisfy readiness.
    desktop.eval_web(web, """(() => {
        const fetchForecast = window.fetch;
        const held = window.forecastFetches = [];
        window.fetch = (input, options) => {
            const url = new URL(input instanceof Request ? input.url : input, location.href);
            if (url.pathname !== "/_anki/graphs") return fetchForecast(input, options);
            return new Promise(resolve => held.push(() => resolve(fetchForecast(input, options))));
        };
        window.finishForecastFetch = () => {
            window.fetch = fetchForecast;
            held.forEach(release => release());
        };
    })()""")
    hover(90, "3 previously studied · 0 introductions · 0 follow-ups · 3 total")
    ranges["6 months"].click()
    wait_until(lambda: desktop.eval_web(web, 'Boolean(window.forecastFetches.length)'),
               "the held native graph fetch")
    all_top_level.click()
    ranges["9 months"].click()
    rate.setValue(1)
    all_top_level.click()
    ranges["1 month"].click()
    QTest.qWait(350)
    assert not desktop.eval_web(
        web, 'document.documentElement.hasAttribute("data-forecast-presented")',
    ), "The previous range cannot satisfy the current render."
    assert not desktop.forecast_detail(web)
    desktop.eval_web(web, "window.finishForecastFetch()")
    short = native_days(31, lambda bars: bars[0]["total"] == 4)
    assert short["documentStart"] == initial["documentStart"]
    assert short["bars"][-1]["total"] == 6
    assert short["bars"][-1]["width"] > resized["bars"][-1]["width"]
    last_detail = hover(31, "3 previously studied · 0 introductions · 3 follow-ups · 6 total")
    assert last_detail.splitlines()[0] == first_tail.splitlines()[0]
    ranges["6 months"].click()
    native_days(180, bucket_width=2)

    def check_ordinary_stats():
        active_col = desktop.mw.col
        assert active_col._backend.get_graph_preferences() == graph_prefs_before_forecast
        stats = aqt.dialogs.open("NewDeckStats", desktop.mw)
        wait_until(lambda: desktop.eval_web(stats.form.web, """
            Array.from(document.querySelectorAll(".graphs-container h1"))
                .some(heading => heading.textContent === "Future Due")
        """), "ordinary native Future Due")
        assert desktop.eval_web(stats.form.web, """(() => {
            const card = Array.from(document.querySelectorAll(".graphs-container h1"))
                .find(h => h.textContent === "Future Due").closest(".graphs-container > *");
            const range = card.querySelector('input[type="radio"][value="3"]');
            return !card.hasAttribute("data-forecast-chart") && range && range.labels.length
                && Boolean(range.labels[0].getClientRects().length);
        })()""")
        assert active_col._backend.get_graph_preferences() == graph_prefs_before_forecast
        stats.close()

    check_ordinary_stats()
    assert col.db.all("select * from cards order by id") == before_cards
    assert col.db.all("select * from revlog order by id") == before_answers

    assert {cfg["id"]: cfg for cfg in col.decks.all_config()} == before_configs
    assert col.decks.get_legacy(decks[french]) == before_limits
    assert col.undo_status() == before_undo
    removed_name = "Temporary forecast source"
    removed_source = add_deck(col, removed_name, DEFAULT_DECK_CONF_ID)
    dialog.refresh()
    wait_until(lambda: policy.isEnabled() and sources.findData(removed_source) >= 0,
               "the new choice for a custom deck")
    sources.setCurrentText(removed_name)
    all_top_level.setChecked(False)
    col.decks.remove([removed_source])
    dialog.refresh()
    wait_until(lambda: policy.isEnabled() and policy.currentText() == no_introductions,
               "no introductions after deleting the custom deck with outside rates off")
    native_days(180, lambda bars: bars[0]["total"] == 5, bucket_width=2)
    assert all(not control.isVisible() for control in (sources, rate, all_top_level))

    policy.setCurrentText(custom_policy)
    sources.setCurrentText(empty)
    all_top_level.setChecked(True)
    col.decks.remove([decks[empty]])
    dialog.refresh()
    wait_until(lambda: policy.isEnabled() and policy.currentText() == saved_policy,
               "saved policy after deleting the custom deck")
    assert not sources.isVisible()
    dialog.close()
    reopened = desktop.open_forecast(with_browser=False)
    assert desktop.forecast_control(reopened, QSpinBox, "Introductions per day").value() == 0
    assert desktop.forecast_control(reopened, QComboBox, "New-card policy").currentText() == saved_policy
    assert not desktop.forecast_control(reopened, QComboBox, "Top-level deck").isVisible()
    assert desktop.forecast_ranges(reopened)["1 month"].isChecked()
    web = reopened.findChild(StatsWebView)
    native_days(31)
    hover(1, "3 previously studied · 3 introductions · 0 follow-ups · 6 total")

    reopened_presets, _, reopened_summary = desktop.forecast_preset_controls(reopened)
    assert reopened_summary.text() == "All presets selected"
    original_entries = desktop.forecast_preset_entries(reopened_presets)
    for pid, item in original_entries.items():
        if pid != shared["id"]:
            desktop.toggle_forecast_preset(reopened_presets, item)
    original = desktop.mw.pm.name
    desktop.switch_profile("Other Profile")
    assert not any(window.isVisible() and window.windowTitle() == "Predicted Daily Load"
                   for window in desktop.mw.app.topLevelWidgets())
    desktop.mw.col.set_config("fsrs", True)
    other = desktop.open_forecast()
    other_sources = desktop.forecast_control(other, QComboBox, "Top-level deck")
    wait_until(other_sources.isEnabled, "the other profile's forecast")
    assert [other_sources.itemText(i) for i in range(other_sources.count())] == [
        "Other Profile Deck",
    ]
    other_presets, _, other_summary = desktop.forecast_preset_controls(other)
    other_entries = desktop.forecast_preset_entries(other_presets)
    assert shared["id"] not in other_entries
    assert set(other_entries) == {config["id"] for config in desktop.mw.col.decks.all_config()}
    assert all(item.checkState() == checked for item in other_entries.values())
    assert other_summary.text() == "All presets selected"
    desktop.dialog.close()
    desktop.switch_profile(original)
    check_ordinary_stats()
    desktop.mw.col.decks.remove_config(outside)


def forecast_trends(desktop: DesktopCheck):
    from anki_deck_preset_manager.forecast_view import ForecastSeries, ProjectedView
    from anki_deck_preset_manager import forecast_dialog

    desktop.mw.col.set_config("fsrs", True)
    sparse = {0: (4, 0, 0), 8: (8, 0, 0), 15: (0, 5, 0),
              29: (0, 0, 10), 30: (3, 0, 0)}

    def bars(horizon, rate):
        if rate == 1:
            return tuple(sparse.get(day, (0, 0, 0)) for day in range(horizon))
        if rate in (3, 4):
            # Both spikes fall within the same five-day bucket.
            return tuple((10_000 if day == 4 * (rate - 3) else 0, 0, 0) for day in range(horizon))
        if rate == 5:
            return tuple((day, 10, 0) for day in range(horizon))
        if rate == 6:
            return tuple((2 * int(day == 0), 0, 0) for day in range(horizon))
        if rate == 7:
            return tuple((day % 9, int(day % 2 == 0), int(day % 5 == 0))
                         for day in range(horizon))
        return tuple((8 if rate == 2 and day >= 15 else 0, 0, 0) for day in range(horizon))

    def project_series(horizon, rate):
        days = bars(horizon, rate)
        zero_new = tuple(day[0] for day in days)
        if rate == 1:
            # Same fit as the sparse baseline fixture, but on different
            # days from the scenario's previously studied series.
            zero_new = tuple({0: 3, 8: 8, 15: 2, 30: 2}.get(i, 0) for i in range(horizon))
        if rate == 7:
            zero_new = tuple((day + 5) % 13 for day in range(horizon))
        return ForecastSeries(days, zero_new)

    def project(_inputs, horizon, _source, rate, **_kwargs):
        return ProjectedView(project_series(horizon, rate), None)

    with patch.object(forecast_dialog, "project_view", project):
        dialog = desktop.open_forecast()
        rate = desktop.forecast_control(dialog, QSpinBox, "Introductions per day")
        status = desktop.forecast_control(dialog, QLabel, "Predicted Daily Load status")
        web = dialog.findChild(StatsWebView)

        def trends(bucket_width=1):
            wait_until(lambda: not status.text() and desktop.forecast_presented(web),
                       "the current trend lines")
            return desktop.eval_web(web, """((bucketWidth) => {
                const svg = document.querySelector("[data-forecast-chart] svg");
                const firstBar = svg.querySelector('g.bars rect[data-forecast-day="1"]');
                const xTicks = [...svg.querySelectorAll(".x-ticks .tick")];
                const translation = tick => tick.getAttribute("transform")
                    .slice("translate(".length, -1).split(",").map(Number);
                const tickX = tick => translation(tick)[0] - 0.5;
                const xZero = tickX(xTicks[0]);
                const xUnit = (tickX(xTicks[1]) - xZero) / xTicks[1].__data__;
                const yTicks = [...svg.querySelectorAll(".y-ticks .tick")];
                const [zero, positive] = yTicks;
                const y = tick => translation(tick)[1];
                // D3 puts axis ticks half a pixel away from the scale values.
                const baseline = y(zero) - 0.5;
                const unit = (y(zero) - y(positive)) * bucketWidth / positive.__data__;
                return {
                    fits: [...svg.querySelectorAll("line[data-forecast-trend]")].map(line => ({
                        name: line.dataset.forecastTrend,
                        color: getComputedStyle(line).stroke,
                        dash: getComputedStyle(line).strokeDasharray,
                        x: ["x1", "x2"].map(attr => (Number(line.getAttribute(attr)) - xZero) / xUnit),
                        y: ["y1", "y2"].map(attr => (baseline - Number(line.getAttribute(attr))) / unit),
                    })),
                    days: xTicks.map(tick => Number(tick.textContent)),
                    settled: ![svg, ...svg.querySelectorAll("*")].some(node => node.__transition),
                    barScreenWidth: firstBar.getBoundingClientRect().width,
                    barHeight: Number(firstBar.getAttribute("height")),
                    highest: yTicks.at(-1).__data__ / bucketWidth,
                    legend: [...document.querySelector(".forecast-legend").children]
                        .filter(entry => entry.getClientRects().length).map(entry => entry.textContent),
                    hidden: ["path.cumulative-overlay", ".y2-ticks"].every(selector =>
                        !svg.querySelector(selector)?.getClientRects().length),
                };
            })(""" + str(bucket_width) + ")")

        combined = "No introductions anywhere and scenario total · N(x) = T(x)"
        no_new = "No introductions anywhere · N(x)"
        total = "Scenario total trend · T(x)"

        def coefficient_tolerance(value):
            return 0.5 * 10 ** (floor(log10(abs(value))) - 2) if value else 0

        def check_fit(state, label, fit, series, bucket_width=1):
            starts = range(0, len(series), bucket_width)
            centers = [start + bucket_width / 2 for start in starts]
            averages = [sum(series[start:start + bucket_width]) / bucket_width for start in starts]
            slope, intercept = linear_regression(centers, averages)
            entry = next((item for item in state["legend"] if item.startswith(label + " = ")), None)
            assert entry is not None, state["legend"]
            match = re.fullmatch(r"(-?[0-9.]+)x ([+-]) ([0-9.]+)", entry[len(label) + 3:])
            assert match is not None, entry
            for coefficient, reference in ((match[1], slope), (match[3], abs(intercept))):
                digits = coefficient.lstrip("-").replace(".", "").lstrip("0")
                if "." in coefficient:
                    assert not coefficient.endswith("0"), entry
                else:
                    digits = digits.rstrip("0")
                assert len(digits) <= 3, entry
                assert abs(float(coefficient) - reference) <= coefficient_tolerance(reference) + 1e-12, entry
            printed_slope = float(match[1])
            printed_intercept = float(match[2] + match[3])
            assert abs(printed_intercept - intercept) <= coefficient_tolerance(intercept) + 1e-12, entry

            first, last = centers[0], centers[-1]
            if slope > 0:
                first = max(first, -intercept / slope)
            elif slope < 0:
                last = min(last, -intercept / slope)
            expected_y = [max(0, slope * day + intercept) for day in (first, last)]
            # Native SVG coordinates can lose precision when converted back to axis units.
            geometry_tolerance = 1e-4
            for actual, expected in zip(fit["x"], (first, last)):
                assert abs(actual - expected) < geometry_tolerance, fit
            for actual, expected in zip(fit["y"], expected_y):
                assert abs(actual - expected) < geometry_tolerance, fit

            x1, x2 = fit["x"]
            y1, y2 = fit["y"]
            ticks = [day for day in state["days"] if x1 < day < x2]
            assert ticks, fit
            for day in ticks:
                drawn = y1 + (y2 - y1) * (day - x1) / (x2 - x1)
                rounding = coefficient_tolerance(slope) * day + coefficient_tolerance(intercept)
                assert abs(drawn - (printed_slope * day + printed_intercept)) <= rounding + geometry_tolerance, entry
            return entry

        def check_distinct_fits(state, series, bucket_width=1):
            def check_visible_fits(current):
                fits = {fit["name"]: fit for fit in current["fits"]}
                assert set(fits) == {"baseline", "total"}
                check_fit(current, no_new, fits["baseline"], series.zero_new, bucket_width)
                check_fit(current, total, fits["total"], list(map(sum, series.days)), bucket_width)

            check_visible_fits(state)
            dialog.resize(dialog.width() + 80, dialog.height() + 25)

            def resized_fits():
                resized = trends(bucket_width)
                if resized["settled"] and resized["barScreenWidth"] > state["barScreenWidth"] + .1:
                    return resized

            resized = wait_until(resized_fits, "the resized trend chart")
            assert resized["legend"] == state["legend"]
            check_visible_fits(resized)

        state = trends()
        assert not any(label.accessibleName() == "Daily workload comparison"
                       for label in dialog.findChildren(QLabel))
        assert state["hidden"] and len(state["fits"]) == 1
        check_fit(state, combined, state["fits"][0], [0] * 31)
        assert not any(re.match(r"[xy] is|[xy] *=", entry, re.IGNORECASE) for entry in state["legend"])
        desktop.forecast_control(dialog, QComboBox, "New-card policy").setCurrentText("Custom rate for a deck")
        rate.setValue(1)
        state = trends()
        fits = {fit["name"]: fit for fit in state["fits"]}
        assert set(fits) == {"baseline", "total"}
        assert (fits["baseline"]["color"], fits["baseline"]["dash"]) != (
            fits["total"]["color"], fits["total"]["dash"],
        )
        series = project_series(31, 1)
        check_distinct_fits(state, series)

        rate.setValue(2)
        state = trends()
        assert len(state["fits"]) == 1 and state["highest"] >= 308 / 31
        check_fit(state, combined, state["fits"][0], [0] * 15 + [8] * 16)

        rate.setValue(5)
        state = trends()
        fits = {fit["name"]: fit for fit in state["fits"]}
        assert check_fit(state, no_new, fits["baseline"], range(31)).endswith(" = 1x - 0.5")
        assert check_fit(state, total, fits["total"], range(10, 41)).endswith(" = 1x + 9.5")

        desktop.forecast_ranges(dialog)["6 months"].click()
        rate.setValue(7)
        state = trends(2)
        series = project_series(180, 7)
        check_distinct_fits(state, series, 2)
        desktop.eval_web(web, """document.querySelector("[data-forecast-chart] svg")
            .dispatchEvent(new KeyboardEvent("keydown", { key: "Home" }))""")
        detail = desktop.forecast_detail(web)
        assert "1.5 total per study day" in detail, detail
        assert "Without new cards: 5.5 per study day" in detail, detail

        desktop.forecast_ranges(dialog)["9 months"].click()
        check_distinct_fits(trends(5), project_series(270, 7), 5)
        rate.setValue(3)
        first_day = trends(5)
        rate.setValue(4)
        fifth_day = trends(5)
        assert first_day["barHeight"] == fifth_day["barHeight"] > 0
        assert first_day["fits"] == fifth_day["fits"]
        assert first_day["legend"] == fifth_day["legend"]
        fit, = first_day["fits"]
        series = project_series(270, 3)
        check_fit(first_day, combined, fit, series.zero_new, 5)

        rate.setValue(6)
        state = trends(5)
        fit, = state["fits"]
        entry = check_fit(state, combined, fit, [2] + [0] * 269, 5)
        assert entry.endswith(" = -0.000162x + 0.0292"), entry
        dialog.close()
