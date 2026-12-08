"""Show saved-rate new-card introduction estimates in an independent window."""

from __future__ import annotations

from concurrent.futures import CancelledError
from math import ceil, inf
from threading import Event
from time import time
from typing import TYPE_CHECKING

from aqt.operations import QueryOp
from aqt.qt import (
    QDialog, QDialogButtonBox, QHeaderView, QLabel, QTableWidget,
    QTableWidgetItem, QTimer, Qt, QVBoxLayout, QWidget,
)

from .forecast import ForecastSnapshot, capture_forecast_snapshot
from .forecast_view import NewCardTimelineRow, new_card_timeline

if TYPE_CHECKING:
    from anki.collection import Collection
    from aqt.main import AnkiQt


TITLE = "New Card Timeline"


class _TimelineItem(QTableWidgetItem):
    def __init__(self, text: str, order: str | int | tuple[int | None, int]) -> None:
        super().__init__(text)
        self.setData(Qt.ItemDataRole.UserRole, order)

    def __lt__(self, other: QTableWidgetItem) -> bool:
        return self.data(Qt.ItemDataRole.UserRole) < other.data(Qt.ItemDataRole.UserRole)


class _DaysItem(_TimelineItem):
    def __lt__(self, other: QTableWidgetItem) -> bool:
        days, remaining = self.data(Qt.ItemDataRole.UserRole)
        other_days, other_remaining = other.data(Qt.ItemDataRole.UserRole)
        order = self.tableWidget().horizontalHeader().sortIndicatorOrder()
        # Qt reverses this comparison for descending sorts. Keep Paused below
        # numeric estimates in either direction.
        paused = -inf if order == Qt.SortOrder.DescendingOrder else inf
        return (
            (paused if days is None else days, remaining)
            < (paused if other_days is None else other_days, other_remaining)
        )


class NewCardTimelineDialog(QDialog):
    def __init__(self, parent: QWidget, mw: AnkiQt, col: Collection) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowCloseButtonHint,
        )
        self._mw = mw
        self._col = col
        self._closed = Event()
        self._loading = False
        self._refresh_pending = False
        self._rollover = QTimer(self)
        self._rollover.setSingleShot(True)
        self._rollover.setTimerType(Qt.TimerType.PreciseTimer)
        self._rollover.timeout.connect(self.refresh)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(TITLE)

        self._table = QTableWidget(0, 4)
        self._table.setAccessibleName(TITLE)
        self._table.setHorizontalHeaderLabels((
            "Deck", "New cards remaining", "New cards per day", "Days to introduce",
        ))
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().hide()
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._table.sortItems(0, Qt.SortOrder.AscendingOrder)
        self._table.setSortingEnabled(True)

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
        self.resize(740, 380)
        self.finished.connect(self._finish)
        self.refresh()

    def _active(self) -> bool:
        return not self._closed.is_set() and self._mw.col is self._col

    def _finish(self) -> None:
        self._closed.set()
        self._rollover.stop()

    def refresh(self) -> None:
        if not self._active():
            return
        if self._loading:
            self._refresh_pending = True
            return
        self._show_status(f"Loading {TITLE}…")
        self._loading = True
        col = self._col

        def load(active_col: Collection | None) -> ForecastSnapshot:
            if self._closed.is_set() or active_col is not col or col.db is None:
                raise CancelledError
            return capture_forecast_snapshot(col)

        def finished(snapshot: ForecastSnapshot | None, error: Exception | None = None) -> None:
            if not self._active():
                return
            self._loading = False
            if self._refresh_pending:
                self._refresh_pending = False
                self.refresh()
                return
            if snapshot is None:
                self._show_status(f"Unable to load {TITLE}. {error}")
                return
            if snapshot.fsrs_enabled:
                self._show_rows(new_card_timeline(snapshot))
            else:
                self._show_status(f"Enable FSRS in Anki’s Deck Options to see {TITLE}.")
            self._rollover.start(max(100, ceil((snapshot.clock.next_rollover - time()) * 1000)))

        QueryOp(parent=self, op=load, success=finished).failure(
            lambda error: finished(None, error)
        ).run_in_background()

    def _show_status(self, message: str) -> None:
        self._table.setRowCount(0)
        self._table.hide()
        self._status.setText(message)
        self._status.show()

    def _show_rows(self, rows: tuple[NewCardTimelineRow, ...]) -> None:
        if not rows:
            self._show_status("No new cards to introduce")
            return

        self._table.setSortingEnabled(False)
        self._table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            if row.days is None:
                days = "Paused"
            else:
                days = "1 day" if row.days == 1 else f"{row.days} days"
            cells = (
                (row.deck, row.deck.casefold()),
                (str(row.remaining), row.remaining),
                (str(row.per_day), row.per_day),
            )
            for column, (text, order) in enumerate(cells):
                self._table.setItem(row_index, column, _TimelineItem(text, order))
            self._table.setItem(row_index, 3, _DaysItem(days, (row.days, row.remaining)))
            self._table.item(row_index, 0).setToolTip(row.deck)
            if row.remaining_today != row.per_day:
                self._table.item(row_index, 2).setToolTip(
                    f"Today’s remaining allowance: {row.remaining_today}"
                )
        self._table.setSortingEnabled(True)
        self._status.hide()
        self._table.show()
