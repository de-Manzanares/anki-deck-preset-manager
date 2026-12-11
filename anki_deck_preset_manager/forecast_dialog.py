"""Show the collection's predicted daily load and an optional what-if scenario."""

from __future__ import annotations

from collections import Counter
from concurrent.futures import CancelledError
from datetime import datetime
from math import ceil
from threading import Event
from time import time
from typing import TYPE_CHECKING

from aqt.operations import QueryOp
from aqt.qt import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QKeyEvent, QLabel, QListWidget, QListWidgetItem, QPushButton, QRadioButton, QSignalBlocker,
    QSpinBox, QTimer, Qt, QVBoxLayout, QWidget,
    pyqtSignal,
)

from .forecast import FSRS_REQUIRED
from .forecast_chart import FORECAST_RANGES, TITLE, ForecastChart
from .forecast_view import ForecastInputs, ForecastSeries, project_view, read_forecast_inputs, top_level_decks
from .inventory import Inventory

if TYPE_CHECKING:
    from anki.collection import Collection
    from anki.decks import DeckConfigId
    from aqt.main import AnkiQt


_SELECT_PRESET = "Select at least one preset to see predicted daily load."


class _PresetPicker(QWidget):
    changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        # None tracks the full collection, including future presets. A custom
        # selection can contain all current IDs after an unselected preset is removed.
        self.preset_ids: frozenset[DeckConfigId] | None = None
        self._entries = QListWidget()
        self._entries.setAccessibleName("Presets")
        self._entries.setMaximumHeight(4 * self._entries.fontMetrics().lineSpacing())
        self._summary = QLabel()
        self._summary.setAccessibleName("Preset selection summary")
        self._all = QPushButton("All presets")
        self._all.setAccessibleName(self._all.text())
        self._all.setAutoDefault(False)
        actions = QVBoxLayout()
        actions.addWidget(self._summary)
        actions.addWidget(self._all)
        actions.addStretch()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._entries, 1)
        layout.addLayout(actions)
        self._entries.itemChanged.connect(self._checks_changed)
        self._all.clicked.connect(self._select_all)
        self._update_summary()

    def populate(self, inventory: Inventory) -> None:
        presets = sorted(inventory.presets, key=lambda preset: (preset.name.casefold(), preset.id))
        names = Counter(preset.name for preset in presets)
        if self.preset_ids is not None:
            self.preset_ids = self.preset_ids.intersection(preset.id for preset in presets)
        current = self._entries.currentItem()
        current_id = current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        with QSignalBlocker(self._entries):
            self._entries.clear()
            for preset in presets:
                label = preset.name if names[preset.name] == 1 else f"{preset.name} (ID {preset.id})"
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, preset.id)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                checked = self.preset_ids is None or preset.id in self.preset_ids
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                self._entries.addItem(item)
                if preset.id == current_id:
                    self._entries.setCurrentItem(item)
        self._update_summary()

    def _checks_changed(self) -> None:
        items = (self._entries.item(row) for row in range(self._entries.count()))
        selected = frozenset(item.data(Qt.ItemDataRole.UserRole)
                             for item in items if item.checkState() == Qt.CheckState.Checked)
        self.preset_ids = None if len(selected) == self._entries.count() else selected
        self._update_summary()
        self.changed.emit()

    def _select_all(self) -> None:
        if self.preset_ids is None:
            return
        self.preset_ids = None
        with QSignalBlocker(self._entries):
            for row in range(self._entries.count()):
                self._entries.item(row).setCheckState(Qt.CheckState.Checked)
        self._update_summary()
        self.changed.emit()

    def _update_summary(self) -> None:
        if self.preset_ids is None:
            self._summary.setText("All presets selected")
        else:
            self._summary.setText(f"{len(self.preset_ids)} of {self._entries.count()} presets selected")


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


class ForecastDialog(QDialog):
    def __init__(self, parent: QWidget, mw: AnkiQt, col: Collection) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(TITLE)
        self.resize(900, 605)
        self._mw = mw
        self._col = col
        self._closed = Event()
        self._inputs: ForecastInputs | None = None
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

        self._presets = _PresetPicker()
        self._presets.setEnabled(False)
        self._source = QComboBox()
        self._source.setAccessibleName("Introduce new cards from")
        self._source.addItem("None")
        self._all_top_level = QCheckBox("Include other decks at saved rates")
        self._all_top_level.setChecked(True)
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
            "Shared new-card maximum per study day for the selected deck and its subdecks. "
            "Today’s study, Today only limits, review capacity, and sibling burying can reduce introductions."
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
        controls.addRow("Presets", self._presets)
        controls.addRow("Forecast length", length_options)
        controls.addRow("Introduce new cards from", source_options)
        controls.addRow("Introductions per day", self._rate)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        footer = QHBoxLayout()
        footer.addWidget(self._status, 1)
        footer.addWidget(buttons)
        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self._chart, 1)
        layout.addLayout(footer)
        self.finished.connect(self._finish)
        self._presets.changed.connect(self._queue_projection)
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
        self._chart.cleanup()
        if self._projecting is not None:
            self._projecting.set()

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
        self._chart.defer(keep_previous=keep_previous and not self._empty_selection())
        self._set_waiting_status()

    def _empty_selection(self) -> bool:
        selected = self._presets.preset_ids
        return self._presets.isEnabled() and selected is not None and not selected

    def _set_waiting_status(self, message: str = f"Loading {TITLE}…") -> None:
        if self._inputs is not None and not self._inputs.snapshot.fsrs_enabled:
            message = FSRS_REQUIRED
        elif self._empty_selection():
            message = _SELECT_PRESET
        self._status.setText(message)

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
            self._set_waiting_status()
            self._rate_timer.start(1000)
        else:
            self._set_waiting_status("Enter a valid number of introductions.")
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
            self._set_waiting_status()
            self._work_timer.start(0)

    def _length_changed(self, _days: int, checked: bool) -> None:
        if checked:
            self._queue_projection()

    def _work(self) -> None:
        if self._rate_pending or self._capturing or self._projecting is not None or not self._active():
            return
        if self._inputs is None:
            self._capture()
        elif self._inputs.snapshot.fsrs_enabled and not self._empty_selection():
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
                self._show_failure(f"Unable to load {TITLE}. {error}")
                return
            self._inputs = inputs
            enabled = inputs.snapshot.fsrs_enabled
            self._presets.populate(inputs.inventory)
            self._presets.setEnabled(enabled)
            self._all_top_level.setEnabled(enabled)
            self._rate.setEnabled(enabled)
            for button in self._length.buttons():
                button.setEnabled(enabled)
            if enabled:
                self._populate_sources(inputs)
                if self._empty_selection():
                    self._status.setText(_SELECT_PRESET)
            else:
                self._status.setText(FSRS_REQUIRED)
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
        preset_ids = self._presets.preset_ids
        cancelled = self._projecting = Event()

        def calculate(_col: Collection | None) -> ForecastSeries:
            return project_view(
                inputs, horizon, source, rate, all_top_level=all_top_level,
                preset_ids=preset_ids, cancelled=cancelled.is_set,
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
