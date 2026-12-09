"""Present historical admission counts using the native Stats histogram."""

from datetime import timedelta
from math import ceil

from aqt.qt import QLabel, QResizeEvent, QTimer, QWidget, QWebEngineScript, pyqtSignal
from aqt.webview import StatsWebView

from .native_histogram import RENDER_TIMEOUT_MS, graph_response, histogram_script, load_histogram
from .new_cards_admitted import NewCardsAdmittedReport


class AdmittedChart(StatsWebView):
    failed = pyqtSignal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAccessibleName("New Cards Admitted chart")
        self.setMinimumHeight(225)
        self._script: QWebEngineScript | None = None
        self._generation = 0
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(self._render_failed)
        self._cover = QLabel(self)
        self._cover.setAutoFillBackground(True)
        self.set_bridge_command(self._chart_command, self)
        self.hide()

    def clear_report(self) -> None:
        self._timeout.stop()
        self.hide()

    def show_report(self, report: NewCardsAdmittedReport) -> None:
        # Keep one native bin per bucket. Future Due uses unit bins over a
        # synthetic range of at most 70 positions. The last bucket may be shorter.
        days = len(report.daily)
        width = ceil(days / 70)
        buckets = [
            ((report.start + timedelta(days=index)).isoformat(),
             (report.start + timedelta(days=min(index + width, days) - 1)).isoformat(),
             sum(report.daily[index:index + width]))
            for index in range(0, days, width)
        ]
        self._generation += 1
        payload = {
            "generation": self._generation,
            "buckets": buckets,
            # Anki includes the zero-width boundary bin in the running total.
            "graphs": graph_response((count for _, _, count in buckets), scale_anchor=0),
        }
        source = histogram_script("admitted_chart.js")
        # Keep the page visible to WebEngine while covering its transitional frame.
        self._cover.setGeometry(self.rect())
        self._cover.show()
        self._cover.raise_()
        self.show()
        self._timeout.start(RENDER_TIMEOUT_MS)
        self._script = load_histogram(self, source, payload, self._script)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._cover.setGeometry(self.rect())

    def _chart_command(self, command: str) -> None:
        if command == f"admitted-ready:{self._generation}" and self._timeout.isActive():
            self._timeout.stop()
            self._cover.hide()

    def _render_failed(self) -> None:
        self.clear_report()
        self.failed.emit()

    def cleanup(self) -> None:
        self._timeout.stop()
        super().cleanup()
