"""Review and save native new-card preset and deck rates."""

from __future__ import annotations

from concurrent.futures import CancelledError
from math import ceil
from threading import Event
from time import time
from typing import TYPE_CHECKING

from aqt.operations import CollectionOp, QueryOp
from aqt.qt import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QListWidget, QListWidgetItem, QPushButton, QSignalBlocker,
    QSpinBox, QTableWidget, QTableWidgetItem, QTimer, Qt, QVBoxLayout, QWidget, pyqtSignal,
)

from .forecast_rates import StaleRatePreview, save_rates
from .forecast_view import RateEdit, RatePreview, ongoing_rate, preview_rates
from .inventory import read_inventory

if TYPE_CHECKING:
    from anki.collection import Collection, OpChanges
    from aqt.main import AnkiQt
    from .inventory import Inventory, Limit


TITLE = "Edit New-Card Rates"


def _refill(listing: QListWidget, choices: list[tuple[str, int]]) -> None:
    selected = _selected_ids(listing)
    with QSignalBlocker(listing):
        listing.clear()
        for text, identifier in choices:
            item = QListWidgetItem(text, listing)
            item.setData(Qt.ItemDataRole.UserRole, identifier)
            item.setSelected(identifier in selected)


def _selected_ids(listing: QListWidget) -> frozenset[int]:
    return frozenset(item.data(Qt.ItemDataRole.UserRole) for item in listing.selectedItems())


def _choices(inventory: Inventory) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    presets = [(preset.name, preset.id) for preset in inventory.presets]
    decks = [(deck.path, deck.id) for preset in inventory.presets for deck in preset.decks]
    def sort_key(row: tuple[str, int]) -> tuple[str, int]:
        return row[0].casefold(), row[1]

    return sorted(presets, key=sort_key), sorted(decks, key=sort_key)


def _selection(name: str, *, single: bool = False) -> QListWidget:
    listing = QListWidget()
    listing.setAccessibleName(name)
    listing.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection if single
                             else QAbstractItemView.SelectionMode.ExtendedSelection)
    listing.setMaximumHeight(105)
    return listing


class _DraftRates(QGroupBox):
    changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__("Rate change")
        self._mode = QComboBox()
        self._mode.setAccessibleName("Rate preview mode")
        for label, kind in (
            ("Choose a rate change", None), ("Edit shared preset rate", "preset"),
            ("Set This deck override", "deck"), ("Clear This deck overrides", "clear"),
        ):
            self._mode.addItem(label, kind)
        self._preset_rates: dict[int, int] = {}
        self._presets = _selection("Rate preview preset", single=True)
        self._decks = _selection("Rate preview decks")
        self._rate = QSpinBox()
        self._rate.setAccessibleName("Proposed new cards per day")
        self._rate.setRange(0, 9999)
        self._rate.setValue(20)
        self._rate.setSuffix(" cards/day")
        layout = QVBoxLayout(self)
        for widget in (self._mode, self._presets, self._decks, self._rate):
            layout.addWidget(widget)
        self._mode.currentIndexChanged.connect(self._mode_changed)
        self._presets.itemSelectionChanged.connect(self._preset_changed)
        self._decks.itemSelectionChanged.connect(self.changed)
        self._rate.valueChanged.connect(self.changed)
        self._mode_changed()

    def _mode_changed(self) -> None:
        kind = self._mode.currentData()
        self._presets.setVisible(kind == "preset")
        self._decks.setVisible(kind == "deck" or kind == "clear")
        self._rate.setVisible(kind == "preset" or kind == "deck")
        self.changed.emit()

    def _preset_changed(self) -> None:
        selected = _selected_ids(self._presets)
        if selected:
            with QSignalBlocker(self._rate):
                self._rate.setValue(self._preset_rates[next(iter(selected))])
        self.changed.emit()

    def populate(
        self, inventory: Inventory, presets: list[tuple[str, int]], decks: list[tuple[str, int]],
    ) -> None:
        self._preset_rates = {preset.id: preset.new_per_day for preset in inventory.presets}
        _refill(self._presets, presets)
        _refill(self._decks, decks)

    def reset(self) -> None:
        with QSignalBlocker(self):
            self._mode.setCurrentIndex(0)

    def edit(self) -> RateEdit | None:
        kind = self._mode.currentData()
        if kind is None:
            return None
        ids = _selected_ids(self._presets if kind == "preset" else self._decks)
        if not ids:
            return None
        return RateEdit(kind, ids, None if kind == "clear" else self._rate.value())


def _today_text(limit: Limit) -> str:
    return f"{limit.today} · Today only" if limit.today is not None else str(ongoing_rate(limit))


def _ongoing_text(limit: Limit) -> str:
    source = "This deck" if limit.this_deck is not None else "Preset"
    return f"{ongoing_rate(limit)} · {source}"


class RateReview(QDialog):
    def __init__(self, parent: QWidget, preview: RatePreview, notice: str = "") -> None:
        super().__init__(parent)
        self.preview = preview
        self.setWindowTitle("Review New-Card Rates")
        self.resize(810, 330)
        layout = QVBoxLayout(self)
        if notice:
            message = QLabel(notice)
            message.setTextFormat(Qt.TextFormat.PlainText)
            message.setWordWrap(True)
            layout.addWidget(message)
        if preview.preset is not None:
            name, rate = preview.preset
            summary = QLabel(f"Shared preset “{name}” · {rate} → {preview.edit.rate} new cards per day")
            summary.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(summary)

        columns = ("Deck", "Today · Current", "Today · Proposed", "Ongoing · Current", "Ongoing · Proposed")
        table = QTableWidget(len(preview.rows), len(columns))
        table.setAccessibleName("Affected deck rates")
        table.setHorizontalHeaderLabels(columns)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().hide()
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for index, row in enumerate(preview.rows):
            values = (row.deck.path, _today_text(row.current), _today_text(row.proposed),
                      _ongoing_text(row.current), _ongoing_text(row.proposed))
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                table.setItem(index, column, cell)
        layout.addWidget(table, 1)
        if not preview.rows:
            layout.addWidget(QLabel("No ordinary decks use this preset."))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        apply = buttons.addButton("Apply Rates", QDialogButtonBox.ButtonRole.AcceptRole)
        apply.setEnabled(preview.changes_rates)
        apply.setAutoDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class RateDialog(QDialog):
    def __init__(self, parent: QWidget, mw: AnkiQt, col: Collection) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(TITLE)
        self.resize(510, 260)
        self._mw = mw
        self._col = col
        self._closed = Event()
        self._inventory: Inventory | None = None
        self._capturing = False
        self._version = 0
        self._review: RateReview | None = None
        self._saving = False
        self._rollover = QTimer(self)
        self._rollover.setSingleShot(True)
        self._rollover.setTimerType(Qt.TimerType.PreciseTimer)
        self._rollover.timeout.connect(self.refresh)

        self._draft = _DraftRates()
        self._rate_feedback = QLabel()
        self._rate_feedback.setAccessibleName("New-card rate status")
        self._rate_feedback.setTextFormat(Qt.TextFormat.PlainText)
        self._rate_feedback.setWordWrap(True)
        self._review_button = QPushButton("Review rate change…")
        self._review_button.clicked.connect(self._show_review)
        self._draft.changed.connect(self._update_review_action)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(self._review_button)
        footer.addWidget(buttons)
        layout = QVBoxLayout(self)
        layout.addWidget(self._draft, 1)
        layout.addWidget(self._rate_feedback)
        layout.addLayout(footer)
        self.finished.connect(self._finish)
        self.refresh()

    def _active(self) -> bool:
        return not self._closed.is_set() and self._mw.col is self._col

    def _finish(self) -> None:
        self._closed.set()
        self._rollover.stop()
        if self._review is not None:
            self._review.reject()

    def refresh(self) -> None:
        if not self._active():
            return
        if self._review is not None:
            self._review.reject()
            self._rate_feedback.setText("The collection changed. Review the rates again.")
        self._version += 1
        self._inventory = None
        self._draft.setEnabled(False)
        self._update_review_action()
        self._capture()

    def _capture(self) -> None:
        if self._capturing or self._saving:
            return
        self._capturing = True
        version = self._version
        col = self._col

        def load(active_col: Collection | None) -> Inventory:
            if self._closed.is_set() or active_col is not col or col.db is None:
                raise CancelledError
            return read_inventory(col)

        def finished(inventory: Inventory | None, error: Exception | None = None) -> None:
            if not self._active():
                return
            self._capturing = False
            if version != self._version:
                self._capture()
                return
            if inventory is None:
                self._rate_feedback.setText(f"Unable to load current new-card rates. {error}")
                return
            self._inventory = inventory
            self._draft.populate(inventory, *_choices(inventory))
            self._draft.setEnabled(not self._saving)
            self._update_review_action()
            self._rollover.start(max(100, ceil((inventory.day_cutoff - time()) * 1000)))

        QueryOp(parent=self, op=load, success=finished).failure(
            lambda error: finished(None, error)
        ).run_in_background()

    def _update_review_action(self) -> None:
        self._review_button.setEnabled(
            self._inventory is not None and not self._saving and self._draft.edit() is not None
        )

    def _show_review(self) -> None:
        if self._inventory is None or (edit := self._draft.edit()) is None:
            return
        self._open_review(preview_rates(self._inventory, edit))

    def _open_review(self, preview: RatePreview, notice: str = "") -> None:
        if self._review is not None or self._saving or not self._active():
            return
        review = RateReview(self, preview, notice)
        review.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._review = review
        review.finished.connect(lambda result: self._finish_review(review, result))
        review.open()

    def _finish_review(self, review: RateReview, result: int) -> None:
        self._review = None
        if (result != QDialog.DialogCode.Accepted or not self._active()
                or not review.preview.changes_rates):
            return
        col = self._col
        confirmed = review.preview
        self._saving = True
        self._draft.setEnabled(False)
        self._review_button.setEnabled(False)
        self._rate_feedback.setText("Saving new-card rates…")

        def perform(active_col: Collection | None) -> OpChanges:
            if self._closed.is_set() or active_col is not col or col.db is None:
                raise RuntimeError("The collection is unavailable.")
            return save_rates(col, confirmed)

        def saved(_changes: OpChanges) -> None:
            if not self._active():
                return
            self._saving = False
            self._draft.reset()
            self._rate_feedback.setText("New-card rates saved.")
            self.refresh()

        def failed(error: Exception) -> None:
            if not self._active():
                return
            self._saving = False
            self.refresh()
            if isinstance(error, StaleRatePreview):
                notice = "The collection changed. Review the current rates and confirm again."
                self._rate_feedback.setText(notice)
                if error.current is not None:
                    self._open_review(error.current, notice)
            else:
                self._mw.update_undo_actions()
                self._rate_feedback.setText(f"No new-card rates were saved. {error}")

        CollectionOp(parent=self, op=perform).success(saved).failure(failed).run_in_background(
            initiator=self,
        )
