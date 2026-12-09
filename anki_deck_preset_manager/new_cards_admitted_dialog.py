"""Display the active collection's first recorded study counts."""

from __future__ import annotations

from concurrent.futures import CancelledError
from math import ceil
from threading import Event
from time import time
from typing import TYPE_CHECKING

from aqt.operations import QueryOp
from aqt.qt import (
    QButtonGroup, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView,
    QLabel, QRadioButton, QTableWidget, QTableWidgetItem, QTimer, Qt, QVBoxLayout,
)

from .admitted_chart import AdmittedChart
from .new_cards_admitted import NewCardsAdmittedReport, read_new_cards_admitted

if TYPE_CHECKING:
    from anki.collection import Collection
    from aqt.main import AnkiQt


TITLE = "New Cards Admitted"
PERIODS = (1, 3, 6, 9, 12)


class NewCardsAdmittedDialog(QDialog):
    def __init__(self, mw: AnkiQt, col: Collection) -> None:
        super().__init__(
            mw,
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowCloseButtonHint,
        )
        self._mw = mw
        self._col = col
        self._closed = Event()
        self._loading = False
        self._refresh_pending = False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(TITLE)

        self._period = QButtonGroup(self)
        period_options = QHBoxLayout()
        for months in PERIODS:
            button = QRadioButton("1 month" if months == 1 else f"{months} months")
            self._period.addButton(button, months)
            period_options.addWidget(button)
        self._period.button(1).setChecked(True)
        period_options.addStretch()
        form = QFormLayout()
        form.addRow("Period", period_options)

        self._summary = QLabel()
        self._summary.setTextFormat(Qt.TextFormat.PlainText)
        self._summary.setWordWrap(True)

        self._chart = AdmittedChart(self)
        self._chart.setMaximumHeight(380)
        self._chart.failed.connect(self._chart_failed)
        self._chart_status = QLabel("Unable to draw the chart.")
        self._chart_status.hide()

        self._table = QTableWidget(0, 2)
        table_size = self._table.sizePolicy()
        table_size.setRetainSizeWhenHidden(True)
        self._table.setSizePolicy(table_size)
        self._table.setAccessibleName(TITLE)
        self._table.setHorizontalHeaderLabels(("Current home deck", "Cards admitted"))
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().hide()
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._table.sortItems(1, Qt.SortOrder.DescendingOrder)
        self._table.setSortingEnabled(True)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self._retry = buttons.addButton("Retry", QDialogButtonBox.ButtonRole.ActionRole)
        self._retry.clicked.connect(self.refresh)

        chart_pane = QVBoxLayout()
        chart_pane.addStretch()
        chart_pane.addWidget(self._chart, 1)
        chart_pane.addWidget(self._chart_status, alignment=Qt.AlignmentFlag.AlignHCenter)
        chart_pane.addStretch()
        panes = QHBoxLayout()
        panes.addWidget(self._table, 1)
        panes.addLayout(chart_pane, 2)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self._summary)
        layout.addLayout(panes, 1)
        layout.addWidget(buttons)
        self.resize(960, 560)

        self._rollover = QTimer(self)
        self._rollover.setSingleShot(True)
        self._rollover.setTimerType(Qt.TimerType.PreciseTimer)
        self._rollover.timeout.connect(self.refresh)
        self.finished.connect(self._finish)
        self._period.idToggled.connect(self._period_changed)
        self.refresh()

    def _active(self) -> bool:
        return not self._closed.is_set() and self._mw.col is self._col

    def _finish(self) -> None:
        self._closed.set()
        self._rollover.stop()
        self._chart.cleanup()

    def _period_changed(self, _months: int, checked: bool) -> None:
        if checked:
            self.refresh()

    def refresh(self) -> None:
        if not self._active():
            return
        if self._loading:
            self._refresh_pending = True
            return
        self._loading = True
        self._show_status("Loading new cards admitted…")
        self._retry.hide()
        col = self._col
        months = self._period.checkedId()
        closed = self._closed

        def load(active_col: Collection | None) -> NewCardsAdmittedReport:
            if closed.is_set() or active_col is not col or col.db is None:
                raise CancelledError
            return read_new_cards_admitted(col, months)

        def finished(report: NewCardsAdmittedReport | None, error: Exception | None = None) -> None:
            if not self._active():
                return
            self._loading = False
            if self._refresh_pending:
                self._refresh_pending = False
                self.refresh()
                return
            if report is None:
                self._show_status(f"Unable to load new cards admitted. {error}")
                self._retry.show()
                return
            self._show_report(report)
            self._rollover.start(max(100, ceil((report.next_rollover - time()) * 1000)))

        QueryOp(parent=self, op=load, success=finished).failure(
            lambda error: finished(None, error)
        ).run_in_background()

    def _show_status(self, text: str) -> None:
        self._summary.setText(text)
        self._chart.clear_report()
        self._chart_status.hide()
        self._table.setRowCount(0)
        self._table.hide()

    def _show_report(self, report: NewCardsAdmittedReport) -> None:
        count = report.total
        noun = "card" if count == 1 else "cards"
        self._summary.setText(f"{report.start} to {report.end}\n{count:,} {noun} admitted")
        self._table.setSortingEnabled(False)
        self._table.setRowCount(len(report.rows))
        for index, (deck, admitted) in enumerate(report.rows):
            name = QTableWidgetItem(deck)
            name.setToolTip(deck)
            self._table.setItem(index, 0, name)
            count_item = QTableWidgetItem()
            count_item.setData(Qt.ItemDataRole.DisplayRole, admitted)
            count_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._table.setItem(index, 1, count_item)
        self._table.setSortingEnabled(True)
        self._table.setVisible(bool(report.rows))

        try:
            self._chart.show_report(report)
        except OSError:
            self._chart_failed()

    def _chart_failed(self) -> None:
        self._chart_status.show()
