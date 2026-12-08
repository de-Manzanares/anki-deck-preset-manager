"""Show the collection's predicted daily load and an optional what-if scenario."""

from __future__ import annotations

from concurrent.futures import CancelledError
from datetime import datetime, timedelta
from math import ceil
from threading import Event
from time import time
from typing import TYPE_CHECKING

from aqt.operations import QueryOp
from aqt.qt import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QSignalBlocker, QSpinBox, QTimer, Qt, QVBoxLayout, QWidget,
)

from .forecast_chart import TITLE, ChartDays, ForecastChart
from .forecast_view import ForecastInputs, project_view, read_forecast_inputs

if TYPE_CHECKING:
    from anki.collection import Collection
    from aqt.main import AnkiQt


class ForecastDialog(QDialog):
    def __init__(self, parent: QWidget, mw: AnkiQt, col: Collection) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(TITLE)
        self.resize(900, 545)
        self._mw = mw
        self._col = col
        self._closed = Event()
        self._inputs: ForecastInputs | None = None
        self._capturing = False
        self._capture_version = 0
        self._request = 0
        self._projecting: Event | None = None
        self._days: ChartDays = ()
        self._work_timer = QTimer(self)
        self._work_timer.setSingleShot(True)
        self._work_timer.timeout.connect(self._work)
        self._rollover = QTimer(self)
        self._rollover.setSingleShot(True)
        self._rollover.setTimerType(Qt.TimerType.PreciseTimer)
        self._rollover.timeout.connect(self.refresh)

        self._source = QComboBox()
        self._source.setAccessibleName("Introduce new cards from")
        self._source.addItem("None")
        self._rate = QSpinBox()
        self._rate.setAccessibleName("Introductions per day")
        self._rate.setRange(0, 2_147_483_647)
        self._length = QComboBox()
        self._length.setAccessibleName("Forecast length")
        self._length.addItem("1 month", 31)
        self._length.addItem("3 months", 90)
        self._status = QLabel()
        self._status.setAccessibleName(f"{TITLE} status")
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)

        self._chart = ForecastChart(self)
        self._chart.close_requested.connect(self.reject)
        self._chart.ready.connect(self._chart_ready)
        self._chart.failed.connect(self._show_chart_error)
        self._day = QSpinBox()
        self._day.setAccessibleName("Forecast study day")
        self._day.setRange(1, 1)
        self._counts = QLabel()
        self._counts.setAccessibleName("Forecast day counts")
        self._counts.setWordWrap(True)
        self._day.valueChanged.connect(self._show_day)
        self._chart.day_pointed.connect(self._day.setValue)

        controls = QFormLayout()
        controls.addRow("Forecast length", self._length)
        controls.addRow("Introduce new cards from", self._source)
        controls.addRow("Introductions per day", self._rate)
        detail = QHBoxLayout()
        detail.addWidget(QLabel("Study day"))
        detail.addWidget(self._day)
        detail.addWidget(self._counts, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        footer = QHBoxLayout()
        footer.addWidget(self._status, 1)
        footer.addWidget(buttons)
        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self._chart, 1)
        layout.addLayout(detail)
        layout.addLayout(footer)
        self.finished.connect(self._finish)
        self._source.currentIndexChanged.connect(self._queue_projection)
        self._rate.valueChanged.connect(self._queue_projection)
        self._length.currentIndexChanged.connect(self._queue_projection)
        self.refresh()

    def _active(self) -> bool:
        return not self._closed.is_set() and self._mw.col is self._col

    def _finish(self) -> None:
        self._closed.set()
        self._work_timer.stop()
        self._rollover.stop()
        self._chart.cleanup()
        if self._projecting is not None:
            self._projecting.set()

    def refresh(self) -> None:
        if not self._active():
            return
        self._capture_version += 1
        self._inputs = None
        self._source.setEnabled(False)
        self._queue_projection()

    def _queue_projection(self) -> None:
        if not self._active():
            return
        self._request += 1
        if self._projecting is not None:
            self._projecting.set()
        self._chart.defer()
        self._day.setEnabled(False)
        self._days = ()
        self._counts.clear()
        self._status.setText(f"Loading {TITLE}…")
        self._work_timer.start(80)

    def _work(self) -> None:
        if self._capturing or self._projecting is not None or not self._active():
            return
        if self._inputs is None:
            self._capture()
        else:
            self._project(self._inputs)

    def _capture(self) -> None:
        self._capturing = True
        version = self._capture_version
        col = self._col

        def load(active_col: Collection | None) -> ForecastInputs:
            if self._closed.is_set() or active_col is not col or col.db is None:
                raise CancelledError
            return read_forecast_inputs(col)

        def finished(inputs: ForecastInputs | None, error: Exception | None = None) -> None:
            if not self._active():
                return
            self._capturing = False
            if version != self._capture_version:
                self._work_timer.start(0)
                return
            if inputs is None:
                self._status.setText(f"Unable to load {TITLE}. {error}")
                return
            self._inputs = inputs
            self._populate_sources(inputs)
            self._rollover.start(max(100, ceil((inputs.inventory.day_cutoff - time()) * 1000)))
            self._work_timer.start(0)

        QueryOp(parent=self, op=load, success=finished).failure(
            lambda error: finished(None, error)
        ).run_in_background()

    def _populate_sources(self, inputs: ForecastInputs) -> None:
        selected = self._source.currentData()
        decks = sorted(
            (deck for preset in inputs.inventory.presets for deck in preset.decks),
            key=lambda deck: (deck.path.casefold(), deck.id),
        )
        with QSignalBlocker(self._source):
            self._source.clear()
            self._source.addItem("None")
            for deck in decks:
                self._source.addItem(deck.path, deck.id)
            self._source.setCurrentIndex(max(0, self._source.findData(selected)))
        self._source.setEnabled(True)

    def _project(self, inputs: ForecastInputs) -> None:
        request = self._request
        source = self._source.currentData()
        rate = self._rate.value()
        horizon = self._length.currentData()
        cancelled = self._projecting = Event()

        def calculate(_col: Collection | None) -> ChartDays:
            return project_view(inputs, horizon, source, rate, cancelled=cancelled.is_set)

        def finished(days: ChartDays | None, error: Exception | None = None) -> None:
            if not self._active():
                return
            self._projecting = None
            if request != self._request:
                self._work_timer.start(0)
                return
            if days is None:
                self._status.setText(f"Unable to load {TITLE}. {error}")
                return
            self._days = days
            self._chart.set_days(request, days)

        QueryOp(parent=self, op=calculate, success=finished).without_collection().failure(
            lambda error: finished(None, error)
        ).run_in_background()

    def _chart_ready(self, request: int) -> None:
        if not self._active() or request != self._request:
            return
        self._day.setMaximum(len(self._days))
        self._day.setEnabled(True)
        self._show_day(self._day.value())
        self._status.clear()

    def _show_day(self, day: int) -> None:
        if self._inputs is None or not self._day.isEnabled() or day > len(self._days):
            return
        start = datetime.fromtimestamp(self._inputs.snapshot.clock.start_at(0)).date()
        date = (start + timedelta(days=day - 1)).strftime("%a %b %d")
        if day == 1:
            date = f"Today · {date}"
        existing, introductions, follow_ups = self._days[day - 1]
        self._counts.setText(
            f"{date}   ·   {existing} baseline · {introductions} introductions · {follow_ups} follow-ups"
            f" · {existing + introductions + follow_ups} total"
        )

    def _show_chart_error(self, request: int) -> None:
        if self._active() and request == self._request:
            self._status.setText("Unable to draw Anki’s Future Due chart.")
