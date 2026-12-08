"""Host Anki's bundled Future Due renderer in the forecast window."""

from base64 import b64encode
from json import dumps
from pathlib import Path

from anki.stats_pb2 import GraphPreferences, GraphsResponse
from aqt.qt import QTimer, QWidget, QWebEngineScript, pyqtSignal
from aqt.utils import tr
from aqt.webview import StatsWebView
from google.protobuf.message import Message


def _initialize_messages(message: Message) -> None:
    # The bundled Stats page renders sibling graphs from the same response.
    # Supply their empty message fields without querying collection statistics.
    for field in message.DESCRIPTOR.fields:
        if field.message_type is not None and not field.is_repeated:
            child = getattr(message, field.name)
            child.SetInParent()
            _initialize_messages(child)


def _graph_response(days: tuple[tuple[int, int, int], ...]) -> str:
    response = GraphsResponse()
    _initialize_messages(response)
    response.future_due.future_due.update({day: sum(counts) for day, counts in enumerate(days)})
    # Future Due's All range uses the largest key as its right boundary.
    response.future_due.future_due[len(days)] = 0
    return b64encode(response.SerializeToString()).decode("ascii")


class ForecastChart(StatsWebView):
    day_pointed = pyqtSignal(int)
    close_requested = pyqtSignal()
    failed = pyqtSignal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAccessibleName("Future Due forecast of distinct cards")
        self.setMinimumHeight(260)
        self._script_source = Path(__file__).with_name("forecast_chart.js").read_text(encoding="utf-8")
        self._script: QWebEngineScript | None = None
        self._generation = 0
        self.days: tuple[tuple[int, int, int], ...] = ()
        self._ready_timeout = QTimer(self)
        self._ready_timeout.setSingleShot(True)
        self._ready_timeout.timeout.connect(self._not_ready)
        self.set_bridge_command(self._chart_command, self)
        self.hide_while_preserving_layout()

    def set_days(self, days: tuple[tuple[int, int, int], ...]) -> None:
        if days == self.days:
            return
        self.days = days
        self._generation += 1
        self._ready_timeout.stop()
        self.hide_while_preserving_layout()
        if not days:
            return

        prefs = GraphPreferences(browser_links_supported=False, future_due_show_backlog=False)
        payload = {
            "generation": self._generation,
            "title": tr.statistics_future_due_title(),
            "days": days,
            "responses": {
                "/_anki/graphs": _graph_response(days),
                "/_anki/getGraphPreferences": b64encode(prefs.SerializeToString()).decode("ascii"),
                "/_anki/setGraphPreferences": "",
            },
        }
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
        self._ready_timeout.start(5000)
        self.load_sveltekit_page("graphs", cache_bust=True)

    def _chart_command(self, command: str) -> None:
        if command == "close":
            self.close_requested.emit()
            return
        if command == f"forecast-ready:{self._generation}":
            self._ready_timeout.stop()
            return
        prefix = f"forecast-day:{self._generation}:"
        if command.startswith(prefix):
            _, _, day = command.partition(prefix)
            if day.isascii() and day.isdecimal() and len(day) <= 2 and 1 <= int(day) <= len(self.days):
                self.day_pointed.emit(int(day))

    def _not_ready(self) -> None:
        self.days = ()
        self.hide_while_preserving_layout()
        self.failed.emit()

    def cleanup(self) -> None:
        self._generation += 1
        self._ready_timeout.stop()
        super().cleanup()
