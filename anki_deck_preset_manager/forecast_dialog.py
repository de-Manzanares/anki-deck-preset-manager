"""Show the collection's predicted daily load and an optional what-if scenario."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from concurrent.futures import CancelledError
from datetime import datetime
from enum import IntEnum
from math import ceil
from pathlib import Path
from threading import Event
from time import time
from typing import TYPE_CHECKING

from aqt.operations import QueryOp
from aqt.qt import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout,
    QKeyEvent, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QRadioButton,
    QSignalBlocker, QSpinBox, QSplitter, QTextOption, QTimer, Qt, QVBoxLayout, QWidget,
    pyqtSignal,
)

from .forecast import FSRS_REQUIRED
from .forecast_chart import FORECAST_RANGES, TITLE, ForecastChart
from .forecast_view import ForecastInputs, ForecastSeries, project_view, read_forecast_inputs, top_level_decks
from .inventory import Inventory
from .source_groups import GROUPS_FILENAME, missing_presets_message, read_groups

if TYPE_CHECKING:
    from anki.collection import Collection
    from anki.decks import DeckConfigId
    from aqt.main import AnkiQt


_PRESET_ID = Qt.ItemDataRole.UserRole
_PRESET_NAME = Qt.ItemDataRole.UserRole + 1


class _NewCardPolicy(IntEnum):
    SAVED = 0
    NONE = 1
    CUSTOM = 2


class _PresetSearch(QLineEdit):
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # Search already updates as the user types. Keep Enter in the picker.
            event.accept()
            return
        super().keyPressEvent(event)


class _PresetPicker(QWidget):
    changed = pyqtSignal()
    group_requested = pyqtSignal()

    def __init__(self, group_path: Path) -> None:
        super().__init__()
        # None tracks the full collection, including future presets. An exact
        # selection can contain every current ID, for example after loading a group.
        self.preset_ids: frozenset[DeckConfigId] | None = None
        self._pending_group: int | None = None
        self._active_group = -1
        self._groups = QComboBox()
        self._groups.setAccessibleName("Saved groups")
        self._groups.setPlaceholderText("Choose a group")
        self._groups.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._groups.setMinimumContentsLength(12)
        groups_label = QLabel("Saved &groups")
        groups_label.setBuddy(self._groups)
        groups_row = QHBoxLayout()
        groups_row.addWidget(groups_label)
        groups_row.addWidget(self._groups, 1)
        self._group_error = QLabel()
        self._group_error.setAccessibleName("Saved groups status")
        self._group_error.setTextFormat(Qt.TextFormat.PlainText)
        self._group_error.setWordWrap(True)
        self._group_error.hide()
        self._missing = QPlainTextEdit()
        self._missing.setAccessibleName("Missing presets")
        self._missing.setReadOnly(True)
        self._missing.setFrameShape(QFrame.Shape.NoFrame)
        self._missing.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        margin = ceil(self._missing.document().documentMargin())
        self._missing.setFixedHeight(3 * self._missing.fontMetrics().lineSpacing() + 2 * margin)
        self._missing.hide()
        try:
            self._saved_groups = read_groups(group_path)
        except (OSError, ValueError) as error:
            self._saved_groups = {}
            self._group_error.setText("Unable to load saved groups.")
            self._group_error.setToolTip(str(error))
            self._group_error.show()
        self._groups.addItems(sorted(self._saved_groups, key=str.casefold))
        self._groups.setCurrentIndex(-1)
        self._groups.setEnabled(bool(self._saved_groups))
        self._entries = QListWidget()
        self._entries.setAccessibleName("Presets")
        presets_label = QLabel("&Presets")
        presets_label.setBuddy(self._entries)
        self._search = _PresetSearch()
        self._search.setAccessibleName("Search presets")
        self._search.setPlaceholderText("Preset name")
        search_label = QLabel("&Search")
        search_label.setBuddy(self._search)
        search_row = QHBoxLayout()
        search_row.addWidget(search_label)
        search_row.addWidget(self._search, 1)
        self._select_visible = QPushButton("Select all")
        self._deselect_visible = QPushButton("Deselect all")
        bulk = QHBoxLayout()
        for button, tooltip in (
            (self._select_visible, "Check all presets matching the search."),
            (self._deselect_visible, "Uncheck all presets matching the search."),
        ):
            button.setAccessibleName(button.text())
            button.setToolTip(tooltip)
            button.setAutoDefault(False)
            bulk.addWidget(button)
        self._no_matches = QLabel("No presets match your search.")
        self._no_matches.setWordWrap(True)
        self._no_matches.hide()
        self._summary = QLabel()
        self._summary.setAccessibleName("Preset selection summary")
        self._summary.setWordWrap(True)
        self._all = QPushButton("All presets")
        self._all.setAccessibleName(self._all.text())
        self._all.setToolTip("Highlight the entire collection, including decks with missing presets.")
        self._all.setAutoDefault(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(presets_label)
        layout.addLayout(groups_row)
        layout.addWidget(self._group_error)
        layout.addWidget(self._missing)
        layout.addLayout(search_row)
        layout.addLayout(bulk)
        layout.addWidget(self._entries, 1)
        layout.addWidget(self._no_matches)
        layout.addWidget(self._summary)
        layout.addWidget(self._all)
        self._entries.itemChanged.connect(self._checks_changed)
        self._groups.activated.connect(self._request_group)
        self._all.clicked.connect(self._select_all)
        self._search.textChanged.connect(self._filter)
        self._select_visible.clicked.connect(lambda: self._set_visible_checks(Qt.CheckState.Checked))
        self._deselect_visible.clicked.connect(lambda: self._set_visible_checks(Qt.CheckState.Unchecked))
        self._update_summary()

    def populate(self, inventory: Inventory) -> None:
        presets = sorted(inventory.presets, key=lambda preset: (preset.name.casefold(), preset.id))
        names = Counter(preset.name for preset in presets)
        available = {preset.id for preset in presets}
        if self._pending_group is not None:
            # Resolve group membership against the same capture used for projection.
            self._active_group = self._pending_group
            self._pending_group = None
            self.preset_ids = frozenset(self._saved_groups[self._groups.itemText(self._active_group)])
            with QSignalBlocker(self._search):
                self._search.clear()
        if self.preset_ids is not None:
            self.preset_ids = self.preset_ids.intersection(available)
        current = self._entries.currentItem()
        current_id = current.data(_PRESET_ID) if current is not None else None
        with QSignalBlocker(self._entries):
            self._entries.clear()
            for preset in presets:
                label = preset.name if names[preset.name] == 1 else f"{preset.name} (ID {preset.id})"
                item = QListWidgetItem(label)
                item.setData(_PRESET_ID, preset.id)
                item.setData(_PRESET_NAME, preset.name)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                checked = self.preset_ids is None or preset.id in self.preset_ids
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                self._entries.addItem(item)
                if preset.id == current_id:
                    self._entries.setCurrentItem(item)
        self._filter()
        self._update_summary()
        group = self._groups.itemText(self._active_group)
        message = missing_presets_message(self._saved_groups.get(group, {}), available)
        self._missing.setPlainText(message)
        self._missing.setVisible(bool(message))

    def _request_group(self, index: int) -> None:
        self._pending_group = index
        self.setEnabled(False)
        self.group_requested.emit()

    def cancel_group_request(self) -> None:
        if self._pending_group is not None:
            self._pending_group = None
            self._groups.setCurrentIndex(self._active_group)
            self.setEnabled(True)

    def _items(self) -> Iterator[QListWidgetItem]:
        return (self._entries.item(row) for row in range(self._entries.count()))

    def _filter(self) -> None:
        query = self._search.text().strip().casefold()
        matches = False
        for item in self._items():
            visible = query in item.data(_PRESET_NAME).casefold()
            item.setHidden(not visible)
            matches |= visible
        self._no_matches.setVisible(not matches)
        self._select_visible.setEnabled(matches)
        self._deselect_visible.setEnabled(matches)
        current = self._entries.currentItem()
        if current is None or current.isHidden():
            self._entries.setCurrentItem(next((item for item in self._items() if not item.isHidden()), None))

    def _checked_ids(self) -> frozenset[DeckConfigId]:
        return frozenset(item.data(_PRESET_ID) for item in self._items()
                         if item.checkState() == Qt.CheckState.Checked)

    def _checks_changed(self) -> None:
        checked = self._checked_ids()
        self._set_selection(None if len(checked) == self._entries.count() else checked)

    def _set_visible_checks(self, state: Qt.CheckState) -> None:
        visible_changes = [item for item in self._items()
                           if not item.isHidden() and item.checkState() != state]
        if not visible_changes:
            return
        with QSignalBlocker(self._entries):
            for item in visible_changes:
                item.setCheckState(state)
        self._set_selection(self._checked_ids())

    def _set_selection(self, preset_ids: frozenset[DeckConfigId] | None) -> None:
        if self.preset_ids == preset_ids:
            return
        self.preset_ids = preset_ids
        self._active_group = -1
        self._groups.setCurrentIndex(-1)
        self._missing.hide()
        self._update_summary()
        self.changed.emit()

    def _select_all(self) -> None:
        with QSignalBlocker(self._entries):
            for item in self._items():
                item.setCheckState(Qt.CheckState.Checked)
        self._set_selection(None)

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

        self._presets = _PresetPicker(Path(mw.pm.profileFolder()) / GROUPS_FILENAME)
        self._presets.setEnabled(False)
        self._policy = QComboBox()
        self._policy.setAccessibleName("New-card policy")
        self._policy.addItems([
            "Saved rates across the collection", "No introductions anywhere", "Custom rate for a deck",
        ])
        self._source = QComboBox()
        self._source.setAccessibleName("Top-level deck")
        self._source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._source.setMinimumContentsLength(12)
        self._outside_saved = QCheckBox("Use saved rates outside this deck tree")
        self._outside_saved.setChecked(True)
        self._outside_saved.setAccessibleName(self._outside_saved.text())
        self._outside_saved.setToolTip("Use saved new-card limits in the other top-level decks and their subdecks.")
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
        self._chart.setMinimumWidth(360)
        self._chart.close_requested.connect(self.reject)
        self._chart.ready.connect(self._chart_ready)
        self._chart.failed.connect(self._show_chart_error)

        self._controls = QFormLayout()
        self._controls.addRow("Forecast length", length_options)
        self._controls.addRow("New-card policy", self._policy)
        self._controls.addRow("Top-level deck", self._source)
        self._custom_rate = QHBoxLayout()
        self._custom_rate.addWidget(self._rate)
        self._custom_rate.addWidget(self._outside_saved)
        self._custom_rate.addStretch()
        self._controls.addRow("Introductions per day", self._custom_rate)
        self._apply_policy_visibility()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        footer = QHBoxLayout()
        footer.addWidget(self._status, 1)
        footer.addWidget(buttons)
        panes = QSplitter(Qt.Orientation.Horizontal)
        panes.setChildrenCollapsible(False)
        panes.addWidget(self._presets)
        panes.addWidget(self._chart)
        panes.setStretchFactor(1, 1)
        panes.setSizes([260, 620])
        layout = QVBoxLayout(self)
        layout.addLayout(self._controls)
        layout.addWidget(panes, 1)
        layout.addLayout(footer)
        self.finished.connect(self._finish)
        self._presets.changed.connect(self._queue_projection)
        self._presets.group_requested.connect(self.refresh)
        self._source.currentIndexChanged.connect(self._queue_projection)
        self._outside_saved.toggled.connect(self._queue_projection)
        self._policy.currentIndexChanged.connect(self._policy_changed)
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
        with QSignalBlocker(self._policy), QSignalBlocker(self._source), QSignalBlocker(self._outside_saved):
            self._policy.setCurrentIndex(_NewCardPolicy.SAVED)
            self._source.setCurrentIndex(-1)
            self._outside_saved.setChecked(True)
        self._apply_policy_visibility()
        self.refresh()

    def _apply_policy_visibility(self) -> None:
        custom = self._policy.currentIndex() == _NewCardPolicy.CUSTOM
        self._controls.setRowVisible(self._source, custom)
        self._controls.setRowVisible(self._custom_rate, custom)

    def _policy_changed(self) -> None:
        self._apply_policy_visibility()
        self._queue_projection()

    def refresh(self) -> None:
        if not self._active():
            return
        self._capture_version += 1
        self._inputs = None
        self._source.setEnabled(False)
        self._policy.setEnabled(False)
        self._outside_saved.setEnabled(False)
        self._rate.setEnabled(False)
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
        self._set_waiting_status()

    def _set_waiting_status(self, message: str = f"Loading {TITLE}…") -> None:
        if self._inputs is not None and not self._inputs.snapshot.fsrs_enabled:
            message = FSRS_REQUIRED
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
        elif self._inputs.snapshot.fsrs_enabled:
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
                self._presets.cancel_group_request()
                self._show_failure(f"Unable to load {TITLE}. {error}")
                return
            self._inputs = inputs
            enabled = inputs.snapshot.fsrs_enabled
            self._presets.populate(inputs.inventory)
            self._presets.setEnabled(enabled)
            self._policy.setEnabled(enabled)
            self._outside_saved.setEnabled(enabled)
            self._rate.setEnabled(enabled)
            for button in self._length.buttons():
                button.setEnabled(enabled)
            if enabled:
                self._populate_sources(inputs)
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
            for deck in top_level_decks(inputs.inventory):
                self._source.addItem(deck.path, deck.id)
            index = self._source.findData(selected) if selected is not None else -1
            self._source.setCurrentIndex(max(0, index))
        has_sources = self._source.count() > 0
        self._policy.model().item(_NewCardPolicy.CUSTOM).setEnabled(has_sources)
        source_removed = selected is not None and index == -1
        if self._policy.currentIndex() == _NewCardPolicy.CUSTOM and (not has_sources or source_removed):
            fallback = _NewCardPolicy.SAVED if self._outside_saved.isChecked() else _NewCardPolicy.NONE
            with QSignalBlocker(self._policy):
                self._policy.setCurrentIndex(fallback)
            self._apply_policy_visibility()
        self._source.setEnabled(has_sources)

    def _project(self, inputs: ForecastInputs) -> None:
        request = self._request
        policy = self._policy.currentIndex()
        custom = policy == _NewCardPolicy.CUSTOM
        source = self._source.currentData() if custom else None
        all_top_level = policy == _NewCardPolicy.SAVED or (custom and self._outside_saved.isChecked())
        rate = self._rate.value() if custom else 0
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
