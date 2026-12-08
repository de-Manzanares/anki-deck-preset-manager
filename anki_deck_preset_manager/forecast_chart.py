"""Host Anki's bundled Future Due renderer in the forecast window."""

from base64 import b64encode
from json import dumps
from pathlib import Path

from anki.stats_pb2 import GraphPreferences, GraphsResponse
from aqt.qt import QTimer, QWidget, QWebEngineScript, pyqtSignal
from aqt.utils import tr
from aqt.webview import StatsWebView
from google.protobuf.message import Message


TITLE = "Predicted Daily Load"
RENDER_TIMEOUT_MS = 8000
ChartDays = tuple[tuple[int, int, int], ...]


def _initialize_messages(message: Message) -> None:
    # The bundled Stats page renders sibling graphs from the same response.
    # Supply their empty message fields without querying collection statistics.
    for field in message.DESCRIPTOR.fields:
        if field.message_type is not None and not field.is_repeated:
            child = getattr(message, field.name)
            child.SetInParent()
            _initialize_messages(child)


def _graph_response(days: ChartDays) -> str:
    response = GraphsResponse()
    _initialize_messages(response)
    response.future_due.future_due.update({day: sum(counts) for day, counts in enumerate(days)})
    # Future Due's All range uses the largest key as its right boundary.
    response.future_due.future_due[len(days)] = 0
    return b64encode(response.SerializeToString()).decode("ascii")


class ForecastChart(StatsWebView):
    day_pointed = pyqtSignal(int)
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
        # The dialog request can advance while the page is still drawing an older payload.
        self._request: tuple[int, ChartDays] | None = None
        self._rendering: tuple[int, ChartDays] | None = None
        self._rendered: ChartDays | None = None
        self._ready_timeout = QTimer(self)
        self._ready_timeout.setSingleShot(True)
        self._ready_timeout.timeout.connect(self._not_ready)
        self.set_bridge_command(self._chart_command, self)

    def defer(self) -> None:
        self._request = None
        if self._page_started:
            # Keep the webview active so the mounted chart can redraw.
            self.page().runJavaScript("delete document.documentElement.dataset.forecastPresented;")

    def set_days(self, request: int, days: ChartDays) -> None:
        self._request = (request, days)
        self._render_requested()

    def _render_requested(self) -> None:
        if self._request is None or self._rendering is not None:
            return
        request, days = self._request
        if days == self._rendered:
            self.page().runJavaScript(
                f"if (document.documentElement.dataset.forecastReady === '{self._generation}') "
                "document.documentElement.dataset.forecastPresented = '';"
            )
            self.ready.emit(request)
            return

        self._generation += 1
        self._rendering = (request, days)
        self._ready_timeout.start(RENDER_TIMEOUT_MS)
        payload = {
            "generation": self._generation,
            "days": days,
            "graphs": _graph_response(days),
        }
        if self._page_started:
            # Update the existing Stats store through its search events instead
            # of remounting the Svelte app or issuing another i18n request.
            self.page().runJavaScript("window.updateForecast(" + dumps(payload) + ");")
            return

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
        prefix = f"forecast-day:{self._generation}:"
        if self._request is not None and self._rendering is None and command.startswith(prefix):
            _, _, day = command.partition(prefix)
            if day.isascii() and day.isdecimal() and len(day) <= 2 and 1 <= int(day) <= len(self._request[1]):
                self.day_pointed.emit(int(day))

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
        self._request = None
        self._rendering = None
        self._ready_timeout.stop()
        super().cleanup()
