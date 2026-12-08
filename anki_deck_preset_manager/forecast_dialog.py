"""Show the collection's predicted daily load and an optional what-if scenario."""

from __future__ import annotations

from concurrent.futures import CancelledError
from datetime import datetime
from math import ceil
from threading import Event
from time import time
from typing import TYPE_CHECKING

from aqt.operations import QueryOp
from aqt.qt import (
    QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QRadioButton, QSignalBlocker, QSpinBox, QTimer, Qt, QVBoxLayout, QWidget,
)

from .forecast import FSRS_REQUIRED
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
        self._length = QButtonGroup(self)
        length_options = QHBoxLayout()
        for label, days in (("1 month", 31), ("3 months", 90)):
            button = QRadioButton(label)
            self._length.addButton(button, days)
            length_options.addWidget(button)
        self._length.button(31).setChecked(True)
        length_options.addStretch()
        self._status = QLabel()
        self._status.setAccessibleName(f"{TITLE} status")
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)

        self._summary = QLabel()
        self._summary.setAccessibleName("Daily workload comparison")
        self._summary.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._summary.setTextFormat(Qt.TextFormat.PlainText)
        self._summary.setMinimumHeight(self._summary.fontMetrics().height())
        # Reserve one line so publishing the summary does not resize the native plot.
        summary_size = self._summary.sizePolicy()
        summary_size.setRetainSizeWhenHidden(True)
        self._summary.setSizePolicy(summary_size)
        self._summary.hide()

        self._chart = ForecastChart(self)
        self._chart.close_requested.connect(self.reject)
        self._chart.ready.connect(self._chart_ready)
        self._chart.failed.connect(self._show_chart_error)

        controls = QFormLayout()
        controls.addRow("Forecast length", length_options)
        controls.addRow("Introduce new cards from", self._source)
        controls.addRow("Introductions per day", self._rate)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        footer = QHBoxLayout()
        footer.addWidget(self._status, 1)
        footer.addWidget(buttons)
        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self._chart, 1)
        layout.addWidget(self._summary)
        layout.addLayout(footer)
        self.finished.connect(self._finish)
        self._source.currentIndexChanged.connect(self._queue_projection)
        self._rate.valueChanged.connect(self._queue_projection)
        self._length.idToggled.connect(self._length_changed)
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
        self._summary.clear()
        self._summary.hide()
        self._chart.defer()
        self._status.setText(f"Loading {TITLE}…")
        self._work_timer.start(80)

    def _length_changed(self, _days: int, checked: bool) -> None:
        if checked:
            self._queue_projection()

    def _work(self) -> None:
        if self._capturing or self._projecting is not None or not self._active():
            return
        if self._inputs is None:
            self._capture()
        elif self._inputs.snapshot.fsrs_enabled:
            self._project(self._inputs)
        else:
            self._status.setText(FSRS_REQUIRED)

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
            enabled = inputs.snapshot.fsrs_enabled
            self._rate.setEnabled(enabled)
            for button in self._length.buttons():
                button.setEnabled(enabled)
            if enabled:
                self._populate_sources(inputs)
            self._rollover.start(max(100, ceil((inputs.inventory.day_cutoff - time()) * 1000)))
            self._work_timer.start(0)

        QueryOp(parent=self, op=load, success=finished).failure(
            lambda error: finished(None, error)
        ).run_in_background()

    def _populate_sources(self, inputs: ForecastInputs) -> None:
        selected = self._source.currentData()
        decks = sorted(
            (deck for preset in inputs.inventory.presets for deck in preset.decks if "::" not in deck.path),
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
        horizon = self._length.checkedId()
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
            first_date = datetime.fromtimestamp(inputs.snapshot.clock.start_at(0)).date()
            self._chart.set_days(request, days, first_date)

        QueryOp(parent=self, op=calculate, success=finished).without_collection().failure(
            lambda error: finished(None, error)
        ).run_in_background()

    def _chart_ready(self, request: int, days: ChartDays) -> None:
        if not self._active() or request != self._request:
            return
        baseline = sum(existing for existing, _, _ in days)
        projected = sum(sum(counts) for counts in days)
        projected_average = projected / len(days)
        if baseline:
            summary = (
                f"{projected / baseline:.3f}× daily workload · "
                f"{projected_average:.1f} vs {baseline / len(days):.1f} cards/day"
            )
        else:
            summary = f"{projected_average:.1f} cards/day · No baseline for comparison"
        self._summary.setText(summary)
        self._summary.show()
        self._status.clear()

    def _show_chart_error(self, request: int) -> None:
        if self._active() and request == self._request:
            self._status.setText("Unable to draw Anki’s Future Due chart.")
