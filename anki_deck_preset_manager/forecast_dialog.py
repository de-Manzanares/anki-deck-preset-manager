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
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QHeaderView, QKeyEvent, QLabel, QPushButton, QRadioButton, QSignalBlocker, QSpinBox,
    QTableWidget, QTableWidgetItem, QTimer, Qt, QVBoxLayout, QWidget,
    pyqtSignal,
)

from .forecast import FSRS_REQUIRED
from .forecast_chart import FORECAST_RANGES, TITLE, ForecastChart
from .forecast_view import (
    ForecastInputs, ForecastSeries, NewCardTimelineRow, new_card_timeline, project_view,
    read_forecast_inputs, top_level_decks,
)

if TYPE_CHECKING:
    from anki.collection import Collection
    from aqt.main import AnkiQt


class _RateSpinBox(QSpinBox):
    commit_requested = pyqtSignal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        super().keyPressEvent(event)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # The spin box commits the text before allowing the dialog's Close
            # button to handle the same key.
            event.accept()
            self.commit_requested.emit()

    def stepBy(self, steps: int) -> None:
        super().stepBy(steps)
        self.commit_requested.emit()


class _NewCardTimelineDialog(QDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("New Card Timeline")
        self.resize(740, 380)

        self._table = QTableWidget(0, 4)
        self._table.setAccessibleName(self.windowTitle())
        self._table.setHorizontalHeaderLabels((
            "Deck", "New cards remaining", "New cards per day", "Days to introduce",
        ))
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().hide()
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)

        self._status = QLabel()
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        caveat = QLabel(
            "This estimate assumes daily study at the listed pace. Shared parent limits, "
            "review limits, and sibling burying can make introductions take longer."
        )
        caveat.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self._status, 1)
        layout.addWidget(self._table, 1)
        layout.addWidget(caveat)
        layout.addWidget(buttons)

    def show_status(self, message: str) -> None:
        self._table.setRowCount(0)
        self._table.hide()
        self._status.setText(message)
        self._status.show()

    def show_rows(self, rows: tuple[NewCardTimelineRow, ...]) -> None:
        if not rows:
            self.show_status("No new cards to introduce")
            return

        self._table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            if row.days is None:
                days = "Paused"
            else:
                days = "1 day" if row.days == 1 else f"{row.days} days"
            for column, text in enumerate((row.deck, str(row.remaining), str(row.per_day), days)):
                self._table.setItem(row_index, column, QTableWidgetItem(text))
            self._table.item(row_index, 0).setToolTip(row.deck)
            if row.remaining_today != row.per_day:
                self._table.item(row_index, 2).setToolTip(
                    f"Today’s remaining allowance: {row.remaining_today}"
                )
        self._status.hide()
        self._table.show()


class ForecastDialog(QDialog):
    def __init__(
        self, parent: QWidget, mw: AnkiQt, col: Collection, *, saved_rates: bool = False,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(TITLE)
        self.resize(900, 545)
        self._mw = mw
        self._col = col
        self._closed = Event()
        self._inputs: ForecastInputs | None = None
        self._timeline: _NewCardTimelineDialog | None = None
        self._capturing = False
        self._capture_version = 0
        self._request = 0
        self._projecting: Event | None = None
        self._failure: str | None = None
        self._rate_pending = False
        self._rate_before_edit = 0
        self._rate_text_valid = True
        self._rate_had_ready_chart = False
        self._rate_timer = QTimer(self)
        self._rate_timer.setSingleShot(True)
        self._rate_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._rate_timer.timeout.connect(self._apply_typed_rate)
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
        self._all_top_level = QCheckBox("Include other decks at saved rates")
        self._all_top_level.setChecked(saved_rates)
        self._all_top_level.setAccessibleName(self._all_top_level.text())
        self._all_top_level.setToolTip(
            "Use saved new-card limits in the other top-level decks and their subdecks. "
            "With None selected, use saved limits in every top-level deck."
        )
        source_options = QHBoxLayout()
        source_options.addWidget(self._source, 1)
        source_options.addWidget(self._all_top_level)
        self._rate = _RateSpinBox()
        self._rate.setAccessibleName("Introductions per day")
        self._rate.setToolTip(
            "Maximum new cards per study day in the selected deck and its subdecks. "
            "Today’s study, daily limits, and sibling burying can reduce introductions."
        )
        self._rate.setRange(0, 2_147_483_647)
        self._rate.setKeyboardTracking(False)
        self._length = QButtonGroup(self)
        length_options = QHBoxLayout()
        for days, (label, _) in FORECAST_RANGES.items():
            button = QRadioButton(label)
            self._length.addButton(button, days)
            length_options.addWidget(button)
        self._length.button(31).setChecked(True)
        length_options.addStretch()
        self._status = QLabel()
        self._status.setAccessibleName(f"{TITLE} status")
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)

        self._chart = ForecastChart(self)
        self._chart.close_requested.connect(self.reject)
        self._chart.ready.connect(self._chart_ready)
        self._chart.failed.connect(self._show_chart_error)

        controls = QFormLayout()
        controls.addRow("Forecast length", length_options)
        controls.addRow("Introduce new cards from", source_options)
        controls.addRow("Introductions per day", self._rate)
        self._timeline_button = QPushButton("New Card Timeline…")
        self._timeline_button.setAutoDefault(False)
        self._timeline_button.clicked.connect(self._open_timeline)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        footer = QHBoxLayout()
        footer.addWidget(self._status, 1)
        footer.addWidget(self._timeline_button)
        footer.addWidget(buttons)
        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self._chart, 1)
        layout.addLayout(footer)
        self.finished.connect(self._finish)
        self._source.currentIndexChanged.connect(self._queue_projection)
        self._all_top_level.toggled.connect(self._queue_projection)
        self._rate.lineEdit().textEdited.connect(self._rate_text_edited)
        self._rate.editingFinished.connect(self._rate_editing_finished)
        self._rate.commit_requested.connect(self._apply_typed_rate)
        self._rate.valueChanged.connect(self._rate_changed)
        self._length.idToggled.connect(self._length_changed)
        self.refresh()

    def _active(self) -> bool:
        return not self._closed.is_set() and self._mw.col is self._col

    def _finish(self) -> None:
        self._closed.set()
        self._rate_timer.stop()
        self._work_timer.stop()
        self._rollover.stop()
        if self._timeline is not None:
            self._timeline.reject()
        self._chart.cleanup()
        if self._projecting is not None:
            self._projecting.set()

    def _open_timeline(self) -> None:
        if not self._active() or self._inputs is None or not self._inputs.snapshot.fsrs_enabled:
            return
        if self._timeline is not None:
            return
        self._timeline = _NewCardTimelineDialog(self)
        self._timeline.finished.connect(self._timeline_closed)
        self._timeline.show_rows(new_card_timeline(self._inputs.snapshot))
        self._timeline.open()

    def _timeline_closed(self) -> None:
        self._timeline = None

    def show_saved_rates(self) -> None:
        with QSignalBlocker(self._source), QSignalBlocker(self._all_top_level):
            self._source.setCurrentIndex(0)
            self._all_top_level.setChecked(True)
        self.refresh()

    def refresh(self) -> None:
        if not self._active():
            return
        self._capture_version += 1
        self._inputs = None
        self._timeline_button.setEnabled(False)
        if self._timeline is not None:
            self._timeline.show_status("Loading New Card Timeline…")
        self._source.setEnabled(False)
        self._all_top_level.setEnabled(False)
        self._queue_projection()

    def _queue_projection(self, *, keep_previous: bool = False) -> None:
        if not self._active():
            return
        if self._rate_pending and not keep_previous:
            self._commit_typed_rate()
        self._failure = None
        self._defer_projection(keep_previous)
        self._work_timer.start(80)

    def _defer_projection(self, keep_previous: bool) -> None:
        self._request += 1
        if self._projecting is not None:
            self._projecting.set()
        self._chart.defer(keep_previous=keep_previous)
        self._status.setText(f"Loading {TITLE}…")

    def _rate_changed(self, _rate: int) -> None:
        if not self._rate_pending:
            self._queue_projection(keep_previous=True)

    def _rate_text_edited(self, _text: str) -> None:
        if not self._active():
            return
        if not self._rate_pending:
            self._rate_before_edit = self._rate.value()
            self._rate_had_ready_chart = not self._status.text()
            self._rate_pending = True
            self._work_timer.stop()
            self._defer_projection(keep_previous=True)
        self._rate_text_valid = self._rate.hasAcceptableInput()
        if self._rate_text_valid:
            self._status.setText(f"Loading {TITLE}…")
            self._rate_timer.start(1000)
        else:
            self._status.setText("Enter a valid number of introductions.")
            self._rate_timer.stop()

    def _rate_editing_finished(self) -> None:
        if not self._rate_timer.isActive():
            self._apply_typed_rate()

    def _commit_typed_rate(self) -> None:
        self._rate_timer.stop()
        self._rate.interpretText()
        self._rate_pending = False

    def _apply_typed_rate(self) -> None:
        if self._rate_pending and self._active():
            self._commit_typed_rate()
            rate = self._rate.value()
            if rate == self._rate_before_edit:
                if not self._rate_text_valid and self._failure is not None:
                    self._status.setText(self._failure)
                    return
                if self._rate_had_ready_chart and self._chart.restore(self._request):
                    self._status.clear()
                    return
            self._failure = None
            self._status.setText(f"Loading {TITLE}…")
            self._work_timer.start(0)

    def _length_changed(self, _days: int, checked: bool) -> None:
        if checked:
            self._queue_projection()

    def _work(self) -> None:
        if self._rate_pending or self._capturing or self._projecting is not None or not self._active():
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
                message = f"Unable to load {TITLE}. {error}"
                if self._timeline is not None:
                    self._timeline.show_status(message)
                self._show_failure(message)
                return
            self._inputs = inputs
            enabled = inputs.snapshot.fsrs_enabled
            self._timeline_button.setEnabled(enabled)
            if self._timeline is not None:
                if enabled:
                    self._timeline.show_rows(new_card_timeline(inputs.snapshot))
                else:
                    self._timeline.show_status(FSRS_REQUIRED)
            self._all_top_level.setEnabled(enabled)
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
        with QSignalBlocker(self._source):
            self._source.clear()
            self._source.addItem("None")
            for deck in top_level_decks(inputs.inventory):
                self._source.addItem(deck.path, deck.id)
            self._source.setCurrentIndex(max(0, self._source.findData(selected)))
        self._source.setEnabled(True)

    def _project(self, inputs: ForecastInputs) -> None:
        request = self._request
        source = self._source.currentData()
        all_top_level = self._all_top_level.isChecked()
        rate = self._rate.value()
        horizon = self._length.checkedId()
        cancelled = self._projecting = Event()

        def calculate(_col: Collection | None) -> ForecastSeries:
            return project_view(
                inputs, horizon, source, rate, all_top_level=all_top_level, cancelled=cancelled.is_set,
            )

        def finished(days: ForecastSeries | None, error: Exception | None = None) -> None:
            if not self._active():
                return
            self._projecting = None
            if request != self._request:
                self._work_timer.start(0)
                return
            if days is None:
                self._show_failure(f"Unable to load {TITLE}. {error}")
                return
            first_date = datetime.fromtimestamp(inputs.snapshot.clock.start_at(0)).date()
            self._chart.set_days(request, days, first_date)

        QueryOp(parent=self, op=calculate, success=finished).without_collection().failure(
            lambda error: finished(None, error)
        ).run_in_background()

    def _chart_ready(self, request: int) -> None:
        if self._active() and request == self._request:
            self._status.clear()

    def _show_chart_error(self, request: int) -> None:
        if self._active() and request == self._request:
            self._show_failure("Unable to draw Anki’s Future Due chart.")

    def _show_failure(self, message: str) -> None:
        self._failure = message
        self._status.setText(message)
