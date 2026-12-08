"""Host Anki's bundled Future Due renderer in the forecast window."""

from base64 import b64encode
from dataclasses import dataclass
from datetime import date
from json import dumps
from math import ceil
from pathlib import Path

from anki.stats_pb2 import GraphPreferences, GraphsResponse
from aqt.qt import QLabel, QResizeEvent, QTimer, QWidget, QWebEngineScript, pyqtSignal
from aqt.utils import tr
from aqt.webview import StatsWebView
from google.protobuf.message import Message


from .forecast_view import ForecastSeries


TITLE = "Predicted Daily Load"
RENDER_TIMEOUT_MS = 8000
# Pinned Future Due uses D3 ticks over [0, horizon] with a target of
# min(70, horizon) bins. The long ranges are exact multiples of their bins.
FORECAST_RANGES = {
    31: ("1 month", 1),
    90: ("3 months", 1),
    180: ("6 months", 2),
    270: ("9 months", 5),
    365: ("12 months", 5),
}


@dataclass(frozen=True)
class _ChartData:
    series: ForecastSeries
    first_date: date


def _initialize_messages(message: Message) -> None:
    # The bundled Stats page renders sibling graphs from the same response.
    # Supply their empty message fields without querying collection statistics.
    for field in message.DESCRIPTOR.fields:
        if field.message_type is not None and not field.is_repeated:
            child = getattr(message, field.name)
            child.SetInParent()
            _initialize_messages(child)


def _trend_endpoints(days: tuple[tuple[int, int, int], ...], zero_new: tuple[int, ...]) -> tuple[tuple[float, float], tuple[float, float]]:
    # Center day indices on the middle of the range. Doubling keeps the
    # covariance terms integral for both odd and even study-day counts.
    span = len(days) - 1
    centered = [2 * day - span for day in range(len(days))]
    variance = sum(day * day for day in centered)

    def fit(counts: tuple[int, ...]) -> tuple[float, float]:
        mean = sum(counts) / len(counts)
        covariance = sum(day * count for day, count in zip(centered, counts))
        offset = span * covariance / variance if variance else 0
        return mean - offset, mean + offset

    return fit(zero_new), fit(tuple(map(sum, days)))


def _graph_response(days: tuple[tuple[int, int, int], ...], scale_anchor: int) -> str:
    response = GraphsResponse()
    _initialize_messages(response)
    response.future_due.future_due.update({day: sum(counts) for day, counts in enumerate(days)})
    # Future Due's All range uses the largest key as its right boundary.
    # For these horizons that key falls in a bin of width zero. Its count
    # gives the native y scale room for fits above the tallest real bar.
    response.future_due.future_due[len(days)] = scale_anchor
    return b64encode(response.SerializeToString()).decode("ascii")


class ForecastChart(StatsWebView):
    close_requested = pyqtSignal()
    ready = pyqtSignal(int)
    failed = pyqtSignal(int)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAccessibleName("Predicted Daily Load chart of distinct cards")
        self.setMinimumHeight(260)
        self._script_source = Path(__file__).with_name("forecast_chart.js").read_text(encoding="utf-8")
        self._script: QWebEngineScript | None = None
        self._generation = 0
        self._page_started = False
        self._keep_previous = False
        self._has_presentation = False
        self._reload_preview: QLabel | None = None
        # The dialog request can advance while the page is still drawing an older payload.
        self._request: tuple[int, _ChartData] | None = None
        self._rendering: tuple[int, _ChartData] | None = None
        self._rendered: _ChartData | None = None
        self._ready_timeout = QTimer(self)
        self._ready_timeout.setSingleShot(True)
        self._ready_timeout.timeout.connect(self._not_ready)
        self.set_bridge_command(self._chart_command, self)

    def defer(self, *, keep_previous: bool = False) -> None:
        self._request = None
        self._keep_previous = keep_previous
        if not keep_previous:
            self._has_presentation = False
            self._remove_reload_preview()
        if self._script is not None:
            # Keep the webview active so the mounted chart can redraw.
            self.page().runJavaScript(f"window.deferForecast?.({dumps(keep_previous)});")

    def set_days(self, request: int, series: ForecastSeries, first_date: date) -> None:
        self._request = (request, _ChartData(series, first_date))
        self._render_requested()

    def _render_requested(self) -> None:
        if self._request is None or self._rendering is not None:
            return
        request, data = self._request
        if data == self._rendered:
            reload_preview = self._reload_preview is not None

            def presented(shown: bool) -> None:
                if shown and not reload_preview:
                    self._presented(request)

            self.page().runJavaScript(
                f"window.presentForecast?.({self._generation}, {request if reload_preview else 'null'});",
                presented,
            )
            return

        self._generation += 1
        self._rendering = (request, data)
        self._ready_timeout.start(RENDER_TIMEOUT_MS)
        trends = _trend_endpoints(data.series.days, data.series.zero_new)
        _, bucket_width = FORECAST_RANGES[len(data.series.days)]
        scale_anchor = max(1, ceil(max(map(max, trends)) * bucket_width))
        payload = {
            "generation": self._generation,
            "days": data.series.days,
            "zeroNew": data.series.zero_new,
            "firstDate": data.first_date.isoformat(),
            "graphs": _graph_response(data.series.days, scale_anchor),
            "trends": trends,
            "bucketWidth": bucket_width,
            "scaleAnchor": scale_anchor,
        }
        if self._page_started:
            # Update the existing Stats store through its search events instead
            # of remounting the Svelte app or issuing another i18n request.
            self.page().runJavaScript("window.updateForecast(" + dumps(payload) + ");")
            return

        if self._keep_previous and self._has_presentation and self._reload_preview is None:
            # A timed-out renderer needs a fresh document. Preserve the already
            # frozen web preview through navigation and the next native render.
            pixmap = self.grab()
            self._reload_preview = QLabel(self)
            self._reload_preview.setPixmap(pixmap)
            self._reload_preview.setScaledContents(True)
            self._reload_preview.setGeometry(self.rect())
            self._reload_preview.show()
            self._reload_preview.raise_()
        self._page_started = True
        prefs = GraphPreferences(browser_links_supported=False, future_due_show_backlog=False)
        payload["nativeTitle"] = tr.statistics_future_due_title()
        payload["title"] = TITLE
        payload["renderTimeoutMs"] = RENDER_TIMEOUT_MS
        payload["preferences"] = b64encode(prefs.SerializeToString()).decode("ascii")
        scripts = self.page().scripts()
        if self._script is not None:
            scripts.remove(self._script)
        script = QWebEngineScript()
        script.setName("Deck Preset Manager forecast")
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(False)
        script.setSourceCode("const forecastPayload = " + dumps(payload) + ";\n" + self._script_source)
        scripts.insert(script)
        self._script = script
        self.load_sveltekit_page("graphs", cache_bust=True)

    def _chart_command(self, command: str) -> None:
        if command == "close":
            self.close_requested.emit()
            return
        if self._rendering is not None and command == f"forecast-ready:{self._generation}":
            self._ready_timeout.stop()
            _, self._rendered = self._rendering
            self._rendering = None
            self._render_requested()
            return
        if self._request is not None and command == f"forecast-presented:{self._request[0]}":
            self._presented(self._request[0])

    def _presented(self, request: int) -> None:
        if self._request is not None and self._request[0] == request:
            self._has_presentation = True
            self._remove_reload_preview()
            self.ready.emit(request)

    def _remove_reload_preview(self) -> None:
        if self._reload_preview is not None:
            self._reload_preview.hide()
            self._reload_preview.deleteLater()
            self._reload_preview = None

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._reload_preview is not None:
            self._reload_preview.setGeometry(self.rect())

    def _not_ready(self) -> None:
        if self._rendering is None:
            return
        request, _ = self._rendering
        self._ready_timeout.stop()
        self._page_started = False
        self._rendering = None
        self._rendered = None
        if self._request is not None and request == self._request[0]:
            self._request = None
            self.failed.emit(request)
        else:
            # A failed older page must not prevent a newer request from rendering.
            self._render_requested()

    def cleanup(self) -> None:
        self._remove_reload_preview()
        self._request = None
        self._rendering = None
        self._ready_timeout.stop()
        super().cleanup()
