"""Display the active collection's admissions from New."""

from __future__ import annotations

from concurrent.futures import CancelledError
from math import ceil
from threading import Event
from time import time
from typing import TYPE_CHECKING

from aqt import gui_hooks
from aqt.operations import QueryOp
from aqt.qt import (
    QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QEvent, QGridLayout, QHBoxLayout, QHeaderView,
    QLabel, QRadioButton, QSplitter, QTableWidget, QTableWidgetItem, QTimer, Qt, QVBoxLayout, QWidget,
)

from aqt.theme import theme_manager

from .admitted_chart import AdmittedChart
from .new_cards_admitted import NewCardsAdmittedReport, read_new_cards_admitted

if TYPE_CHECKING:
    from anki.collection import Collection
    from aqt.main import AnkiQt


TITLE = "New Cards Admitted"
PERIODS = (1, 3, 6, 9, 12)
DECK_HEADING = "Current home deck"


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
        self._accepted_report: NewCardsAdmittedReport | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(TITLE)

        self._period = QButtonGroup(self)
        self._period_controls = QWidget()
        self._period_controls.setAccessibleName("Period")
        period_options = QHBoxLayout(self._period_controls)
        period_options.setContentsMargins(0, 0, 0, 0)
        period_options.setSpacing(0)
        for months in PERIODS:
            button = QRadioButton("1 month" if months == 1 else f"{months} months")
            self._period.addButton(button, months)
            period_options.addWidget(button)
        self._period.button(1).setChecked(True)
        self._style_period_controls()

        self._summary = QLabel()
        self._summary.setTextFormat(Qt.TextFormat.PlainText)
        self._summary.setWordWrap(True)

        self._chart = AdmittedChart(self)
        chart_size = self._chart.sizePolicy()
        chart_size.setRetainSizeWhenHidden(True)
        self._chart.setSizePolicy(chart_size)
        self._chart.failed.connect(self._chart_failed)
        self._chart_status = QLabel("Unable to draw the chart.")
        self._chart_status.hide()

        self._table = QTableWidget(0, 2)
        self._table.setAccessibleName(TITLE)
        self._table.setHorizontalHeaderLabels((DECK_HEADING, "Cards admitted"))
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().hide()
        self._table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        table_size = self._table.sizePolicy()
        # Loading and empty reports hide the table without collapsing its pane.
        table_size.setRetainSizeWhenHidden(True)
        self._table.setSizePolicy(table_size)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self._table.sortItems(1, Qt.SortOrder.DescendingOrder)
        self._table.setSortingEnabled(True)
        name_min = header.sectionSizeHint(0)
        initial_name_width = max(190, name_min)
        header.resizeSection(0, initial_name_width)
        header.resizeSection(1, header.sectionSizeHint(1))
        self._name_column_share = header.sectionSize(0) / header.length()
        self._sizing_columns = False
        self._update_table_minimum()
        header.sortIndicatorChanged.connect(self._sort_column_changed)
        header.sectionResized.connect(self._column_resized)
        self._table.viewport().installEventFilter(self)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self._retry = buttons.addButton("Retry", QDialogButtonBox.ButtonRole.ActionRole)
        self._retry.clicked.connect(self.refresh)

        table_pane = QWidget()
        table_layout = QVBoxLayout(table_pane)
        table_layout.setContentsMargins(0, 0, 0, 0)
        self._group = QComboBox()
        self._group.addItems(("Deck", "Preset"))
        self._group.setAccessibleName("Group by")
        self._group.currentIndexChanged.connect(self._group_changed)
        group_label = QLabel("&Group by")
        group_label.setBuddy(self._group)
        group_layout = QHBoxLayout()
        group_layout.addWidget(group_label)
        group_layout.addWidget(self._group)
        group_layout.addStretch()
        table_layout.addLayout(group_layout)
        table_layout.addWidget(self._table)

        chart_area = QWidget()
        chart_area.setMaximumHeight(380)
        chart_layout = QGridLayout(chart_area)
        chart_layout.setContentsMargins(0, 0, 0, 0)
        chart_layout.addWidget(self._chart, 0, 0)
        chart_layout.addWidget(self._chart_status, 0, 0, Qt.AlignmentFlag.AlignCenter)

        chart_pane = QWidget()
        chart_stack = QVBoxLayout(chart_pane)
        # Offset the period row so the plot itself stays vertically centered.
        chart_stack.setContentsMargins(
            0, 0, 0, self._period_controls.sizeHint().height() + chart_stack.spacing(),
        )
        chart_stack.addStretch()
        chart_stack.addWidget(self._period_controls, alignment=Qt.AlignmentFlag.AlignHCenter)
        chart_stack.addWidget(chart_area, 1)
        chart_stack.addStretch()

        panes = QSplitter(Qt.Orientation.Horizontal)
        panes.setChildrenCollapsible(False)
        panes.addWidget(table_pane)
        panes.addWidget(chart_pane)

        layout = QVBoxLayout(self)
        layout.addWidget(self._summary)
        layout.addWidget(panes, 1)
        layout.addWidget(buttons)
        # Start with enough space for both headings and a scrollbar.
        table_width = self._table.minimumWidth() + (initial_name_width - name_min) + 20
        self.resize(960, 560)
        layout.activate()
        panes.setSizes([table_width, panes.width() - panes.handleWidth() - table_width])

        self._rollover = QTimer(self)
        self._rollover.setSingleShot(True)
        self._rollover.setTimerType(Qt.TimerType.PreciseTimer)
        self._rollover.timeout.connect(self.refresh)
        self.finished.connect(self._finish)
        self._period.idToggled.connect(self._period_changed)
        gui_hooks.theme_did_change.append(self._style_period_controls)
        self.refresh()

    def eventFilter(self, watched, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize and watched is self._table.viewport():
            self._fit_columns()
        return super().eventFilter(watched, event)

    def _update_table_minimum(self) -> None:
        header = self._table.horizontalHeader()
        self._table.setMinimumWidth(
            header.sectionSizeHint(0) + header.sectionSizeHint(1)
            + 2 * self._table.frameWidth() + self._table.verticalScrollBar().sizeHint().width()
        )

    def _sort_column_changed(self) -> None:
        self._update_table_minimum()
        self._fit_columns()

    def _column_resized(self, column: int, previous: int, width: int) -> None:
        if column == 0:
            self._fit_columns(width, previous)

    def _fit_columns(self, requested: int | None = None, previous: int | None = None) -> None:
        if self._sizing_columns:
            return
        header = self._table.horizontalHeader()
        available = self._table.viewport().width()
        name_min, count_min = header.sectionSizeHint(0), header.sectionSizeHint(1)
        if available < name_min + count_min:
            return  # Wait for the layout to apply the table's minimum width.
        name_width = round(available * self._name_column_share) if requested is None else requested
        name_width = min(max(name_width, name_min), available - count_min)
        # A narrow viewport can clamp the displayed split without changing the saved share.
        if requested is not None and name_width != previous:
            self._name_column_share = name_width / available
        self._sizing_columns = True
        try:
            header.resizeSection(0, name_width)
            header.resizeSection(1, available - name_width)
        finally:
            self._sizing_columns = False

    def _style_period_controls(self) -> None:
        # Use Future Due's 13 px Chromium indicator and replace Anki's checked icon.
        if theme_manager.night_mode:
            checked, fill, outline = "#99c8ff", "#3b3b3b", "#858585"
        else:
            checked, fill, outline = "#0075ff", "#ffffff", "#767676"
        self._period_controls.setStyleSheet(f"""
            QRadioButton {{ padding: 0 7px; spacing: 4px; }}
            QRadioButton::indicator {{
                width: 11px;
                height: 11px;
                border: 1px solid {outline};
                border-radius: 6px;
                background: {fill};
            }}
            QRadioButton::indicator:checked {{
                image: none;
                border-color: {checked};
                background: qradialgradient(cx: 0.5, cy: 0.5, fx: 0.5, fy: 0.5,
                                            radius: 0.5, stop: 0.59 {checked}, stop: 0.62 {fill});
            }}
        """)

    def _active(self) -> bool:
        return not self._closed.is_set() and self._mw.col is self._col

    def _finish(self) -> None:
        self._closed.set()
        self._accepted_report = None
        gui_hooks.theme_did_change.remove(self._style_period_controls)
        self._rollover.stop()
        self._chart.cleanup()

    def _period_changed(self, _months: int, checked: bool) -> None:
        if checked:
            self.refresh()

    def _group_changed(self, index: int) -> None:
        self._table.horizontalHeaderItem(0).setText("Preset" if index == 1 else DECK_HEADING)
        self._update_table_minimum()
        self._fit_columns()
        if self._accepted_report is not None:
            self._show_table(self._accepted_report)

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
        self._accepted_report = None
        self._summary.setText(text)
        self._chart.clear_report()
        self._chart_status.hide()
        self._table.setRowCount(0)
        self._table.hide()

    def _show_report(self, report: NewCardsAdmittedReport) -> None:
        self._accepted_report = report
        count = report.total
        noun = "card" if count == 1 else "cards"
        self._summary.setText(
            f"{report.start} to {report.end}\n{count:,} {noun} admitted. "
            "The first answer after each reset counts again."
        )
        self._show_table(report)

        try:
            self._chart.show_report(report)
        except OSError:
            self._chart_failed()

    def _show_table(self, report: NewCardsAdmittedReport) -> None:
        rows = report.preset_rows if self._group.currentIndex() == 1 else report.rows
        self._table.setSortingEnabled(False)
        self._table.setRowCount(len(rows))
        for index, (label, admitted) in enumerate(rows):
            name = QTableWidgetItem(label)
            name.setToolTip(label)
            self._table.setItem(index, 0, name)
            count_item = QTableWidgetItem()
            count_item.setData(Qt.ItemDataRole.DisplayRole, admitted)
            count_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._table.setItem(index, 1, count_item)
        self._table.setSortingEnabled(True)
        self._table.setVisible(bool(rows))

    def _chart_failed(self) -> None:
        self._chart_status.show()
