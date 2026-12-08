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


def _trend_coefficients(
    days: tuple[tuple[int, int, int], ...],
    zero_new: tuple[int, ...],
    bucket_width: int,
) -> tuple[tuple[float, float], tuple[float, float]]:
    horizon = len(days)
    starts = range(0, horizon, bucket_width)
    # Measure bar centers from the middle of the axis. Doubling keeps
    # day positions and bucket totals integral for the covariance.
    centered = [2 * start + bucket_width - horizon for start in starts]
    variance = sum(day * day for day in centered)

    def fit(counts: tuple[int, ...]) -> tuple[float, float]:
        totals = [sum(counts[start:start + bucket_width]) for start in starts]
        covariance = sum(day * total for day, total in zip(centered, totals))
        # Convert doubled day positions and summed counts to days and daily averages.
        slope = 2 * covariance / (bucket_width * variance) if variance else 0
        mean = sum(totals) / horizon
        return slope, mean - slope * horizon / 2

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
        self._cover: QLabel | None = None
        self._presenting: int | None = None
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
        if self._presenting is not None:
            self._presenting = None
            self._ready_timeout.stop()
        self._keep_previous = keep_previous
        if not keep_previous:
            self._has_presentation = False
            if self._cover is not None:
                self._cover.clear()
        if self._script is not None:
            # Keep the webview active so the mounted chart can redraw.
            self.page().runJavaScript(f"window.deferForecast?.({dumps(keep_previous)});")

    def set_days(self, request: int, series: ForecastSeries, first_date: date) -> None:
        self._request = (request, _ChartData(series, first_date))
        self._render_requested()

    def restore(self, request: int) -> bool:
        if self._rendered is None or self._rendering is not None:
            return False
        self._request = (request, self._rendered)
        self._render_requested()
        return True

    def _render_requested(self) -> None:
        if self._request is None or self._rendering is not None:
            return
        request, data = self._request
        if data == self._rendered:
            # Qt owns publication. Cover the staged WebEngine frame until the
            # page has drawn it and the dialog still requests the same result.
            self._cover_staged_page()
            self._presenting = request
            self._ready_timeout.start(RENDER_TIMEOUT_MS)
            self.page().runJavaScript(f"window.presentForecast?.({self._generation}, {request});")
            return

        self._generation += 1
        self._rendering = (request, data)
        self._ready_timeout.start(RENDER_TIMEOUT_MS)
        horizon = len(data.series.days)
        _, bucket_width = FORECAST_RANGES[horizon]
        trends = _trend_coefficients(data.series.days, data.series.zero_new, bucket_width)
        first_center = bucket_width / 2
        last_center = horizon - first_center
        peak = max(slope * day + intercept
                   for slope, intercept in trends for day in (first_center, last_center))
        scale_anchor = max(1, ceil(peak * bucket_width))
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

        if self._keep_previous and self._has_presentation:
            # A timed-out renderer needs a fresh document. Keep the preview
            # painted through navigation as well as final publication.
            self._cover_staged_page()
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
        if self._presenting is not None and command == f"forecast-presented:{self._presenting}":
            request = self._presenting
            self._presenting = None
            self._ready_timeout.stop()
            self._has_presentation = True
            self.page().runJavaScript(f"window.activateForecast?.({request});")
            self._remove_cover()
            self.ready.emit(request)

    def _cover_staged_page(self) -> None:
        if self._cover is not None:
            return
        pixmap = self.grab() if self._keep_previous and self._has_presentation else None
        self._cover = QLabel(self)
        self._cover.setAutoFillBackground(True)
        if pixmap is not None:
            self._cover.setPixmap(pixmap)
        self._cover.setScaledContents(True)
        self._cover.setGeometry(self.rect())
        self._cover.show()
        self._cover.raise_()

    def _remove_cover(self) -> None:
        if self._cover is not None:
            self._cover.hide()
            self._cover.deleteLater()
            self._cover = None

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._cover is not None:
            self._cover.setGeometry(self.rect())

    def _not_ready(self) -> None:
        request = self._rendering[0] if self._rendering is not None else self._presenting
        if request is None:
            return
        self._ready_timeout.stop()
        self._page_started = False
        self._presenting = None
        self._rendering = None
        self._rendered = None
        if self._request is not None and request == self._request[0]:
            self._request = None
            self.failed.emit(request)
        else:
            # A failed older page must not prevent a newer request from rendering.
            self._render_requested()

    def cleanup(self) -> None:
        self._remove_cover()
        self._presenting = None
        self._request = None
        self._rendering = None
        self._ready_timeout.stop()
        super().cleanup()
