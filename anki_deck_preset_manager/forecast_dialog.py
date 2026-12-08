"""Show the current collection's workload and preview changes to new-card rates."""

from __future__ import annotations

from concurrent.futures import CancelledError
from datetime import datetime, timedelta
from math import ceil
from threading import Event
from time import time
from typing import TYPE_CHECKING

from aqt.operations import QueryOp
from aqt.qt import (
    QAbstractItemView, QBrush, QColor, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QListWidget, QListWidgetItem,
    QPainter, QPalette, QPointF, QPushButton, QRectF, QSignalBlocker, QSizePolicy, QSpinBox, QTableWidget, QTableWidgetItem,
    QTimer, Qt, QVBoxLayout, QWidget, pyqtSignal,
)

from .forecast_view import (
    ForecastInputs, RateEdit, RatePreview, Scope, ongoing_rate, preview_rates,
    project_view, read_forecast_inputs,
)

if TYPE_CHECKING:
    from anki.collection import Collection
    from aqt.main import AnkiQt
    from .inventory import Inventory, Limit


TITLE = "New-card Workload Forecast"
DEFAULT_DAYS = 14
MAX_DAYS = 60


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


class _ScopePicker(QGroupBox):
    changed = pyqtSignal()

    def __init__(self, title: str, name: str, *, source: bool = False) -> None:
        super().__init__(title)
        self._mode = QComboBox()
        self._mode.setAccessibleName(title)
        options = [("Collection", "collection"), ("Selected decks", "decks"),
                   ("Selected presets", "presets")]
        if source:
            options = [("Same as workload", "linked"), *options, ("No new cards", "none")]
        for label, value in options:
            self._mode.addItem(label, value)
        self._decks = _selection(f"{name} decks")
        self._presets = _selection(f"{name} presets")
        layout = QVBoxLayout(self)
        for widget in (self._mode, self._decks, self._presets):
            layout.addWidget(widget)
        self._mode.currentIndexChanged.connect(self._mode_changed)
        self._decks.itemSelectionChanged.connect(self.changed)
        self._presets.itemSelectionChanged.connect(self.changed)
        self._mode_changed()

    def _mode_changed(self) -> None:
        kind = self._mode.currentData()
        self._decks.setVisible(kind == "decks")
        self._presets.setVisible(kind == "presets")
        self.changed.emit()

    def populate(self, presets: list[tuple[str, int]], decks: list[tuple[str, int]]) -> None:
        _refill(self._presets, presets)
        _refill(self._decks, decks)

    def scope(self) -> Scope | None:
        kind = self._mode.currentData()
        if kind == "linked":
            return None
        if kind == "collection" or kind == "none":
            return Scope(kind)
        return Scope(kind, _selected_ids(self._decks if kind == "decks" else self._presets))


class _DraftRates(QGroupBox):
    changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__("New-card rates for this forecast")
        self._mode = QComboBox()
        self._mode.setAccessibleName("Rate preview mode")
        for label, kind in (
            ("Use saved rates", None), ("Edit shared preset rate", "preset"),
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
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class _WorkloadChart(QWidget):
    day_pointed = pyqtSignal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setAccessibleName("Stacked forecast of distinct cards by study day")
        self.setMouseTracking(True)
        self.setMinimumHeight(235)
        self.days: tuple[tuple[int, int, int], ...] = ()
        self.day = 1

    def _plot(self) -> QRectF:
        metrics = self.fontMetrics()
        largest = max((sum(day) for day in self.days), default=0)
        margin = metrics.horizontalAdvance(str(largest)) + 16
        return QRectF(margin, 27, max(1, self.width() - margin - 12), self.height() - 54)

    def paintEvent(self, event) -> None:
        with QPainter(self) as painter:
            palette = self.palette()
            ink = palette.color(QPalette.ColorRole.WindowText)
            painter.setPen(ink)
            painter.drawText(0, 16, "Distinct cards")
            if not self.days:
                return
            plot = self._plot()
            maximum = max(1, max(map(sum, self.days)))
            tick = max(1, ceil(maximum / 4))
            top = tick * ceil(maximum / tick)
            width = plot.width() / len(self.days)
            scale = plot.height() / top
            painter.fillRect(
                QRectF(plot.left() + (self.day - 1) * width, plot.top(), width, plot.height()),
                palette.color(QPalette.ColorRole.AlternateBase),
            )
            for value in range(0, top + 1, tick):
                y = plot.bottom() - value * scale
                painter.setPen(palette.color(QPalette.ColorRole.Mid))
                painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
                painter.setPen(ink)
                painter.drawText(QRectF(0, y - 10, plot.left() - 6, 20),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                 str(value))
            dark = palette.color(QPalette.ColorRole.Window).lightness() < 128
            colors = ("#8d99a6", "#63b8fb", "#f4a64f") if dark else ("#697582", "#2875b9", "#b85b13")
            brushes = (
                QBrush(QColor(colors[0])),
                QBrush(QColor(colors[1]), Qt.BrushStyle.Dense1Pattern),
                QBrush(QColor(colors[2]), Qt.BrushStyle.Dense3Pattern),
            )
            label_every = max(1, ceil(38 / width))
            for index, counts in enumerate(self.days):
                x = plot.left() + index * width
                y = plot.bottom()
                for count, brush in zip(counts, brushes):
                    if count:
                        height = count * scale
                        y -= height
                        painter.fillRect(QRectF(x + width * .12, y, width * .76, height), brush)
                if index % label_every == 0:
                    painter.drawText(QRectF(x + width / 2 - 18, plot.bottom(), 36, 23),
                                     Qt.AlignmentFlag.AlignCenter, str(index + 1))
            x = 120
            for name, brush in zip(("Baseline", "Introductions", "Follow-ups"), brushes):
                painter.fillRect(QRectF(x, 6, 13, 10), brush)
                painter.drawText(x + 18, 16, name)
                x += 36 + self.fontMetrics().horizontalAdvance(name)

    def mouseMoveEvent(self, event) -> None:
        plot = self._plot()
        if self.days and plot.contains(event.position()):
            day = int((event.position().x() - plot.left()) * len(self.days) / plot.width()) + 1
            self.day_pointed.emit(min(day, len(self.days)))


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
        self._projecting: Event | None = None
        self._preview: RatePreview | None = None
        self._review: RateReview | None = None
        self._work_timer = QTimer(self)
        self._work_timer.setSingleShot(True)
        self._work_timer.timeout.connect(self._work)
        self._rollover = QTimer(self)
        self._rollover.setSingleShot(True)
        self._rollover.setTimerType(Qt.TimerType.PreciseTimer)
        self._rollover.timeout.connect(self.refresh)

        self._view = _ScopePicker("Show workload for", "Workload")
        self._source = _ScopePicker("Introduce new cards from", "Introduction", source=True)
        self._draft = _DraftRates()
        self._length = QSpinBox()
        self._length.setAccessibleName("Forecast length")
        self._length.setRange(1, MAX_DAYS)
        self._length.setValue(DEFAULT_DAYS)
        self._length.setSuffix(" days")
        self._length.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._status = QLabel()
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        self._review_button = QPushButton("Review rate change…")
        self._review_button.clicked.connect(self._show_review)

        self._chart = _WorkloadChart()
        self._day = QSpinBox()
        self._day.setAccessibleName("Forecast study day")
        self._day.setRange(1, 1)
        self._counts = QLabel()
        self._counts.setAccessibleName("Forecast day counts")
        self._counts.setWordWrap(True)
        self._day.valueChanged.connect(self._show_day)
        self._chart.day_pointed.connect(self._day.setValue)

        scopes = QHBoxLayout()
        scopes.addWidget(self._view, 1)
        scopes.addWidget(self._source, 1)
        scopes.addWidget(self._draft, 1)
        length = QFormLayout()
        length.addRow("Forecast length", self._length)
        detail = QHBoxLayout()
        detail.addWidget(QLabel("Study day"))
        detail.addWidget(self._day)
        detail.addWidget(self._counts, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        footer = QHBoxLayout()
        footer.addWidget(self._status, 1)
        footer.addWidget(self._review_button)
        footer.addWidget(buttons)
        layout = QVBoxLayout(self)
        layout.addLayout(scopes)
        layout.addLayout(length)
        layout.addWidget(self._chart, 1)
        layout.addLayout(detail)
        layout.addLayout(footer)
        self.finished.connect(self._finish)
        self._view.changed.connect(self._queue_projection)
        self._source.changed.connect(self._queue_projection)
        self._draft.changed.connect(self._queue_projection)
        self._length.valueChanged.connect(self._queue_projection)
        self.refresh()

    def _active(self) -> bool:
        return not self._closed.is_set() and self._mw.col is self._col

    def _finish(self) -> None:
        self._closed.set()
        self._work_timer.stop()
        self._rollover.stop()
        if self._projecting is not None:
            self._projecting.set()
        if self._review is not None:
            self._review.reject()

    def refresh(self) -> None:
        if not self._active():
            return
        if self._review is not None:
            self._review.reject()
        self._capture_version += 1
        self._inputs = None
        self._controls_enabled(False)
        self._queue_projection()

    def _controls_enabled(self, enabled: bool) -> None:
        for control in (self._view, self._source, self._draft, self._length):
            control.setEnabled(enabled)

    def _queue_projection(self) -> None:
        if not self._active():
            return
        if self._projecting is not None:
            self._projecting.set()
        self._preview = None
        self._review_button.setEnabled(False)
        self._status.setText("Reading collection…" if self._inputs is None else "Updating forecast…")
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
                self._show_error(error)
                return
            self._inputs = inputs
            presets, decks = _choices(inputs.inventory)
            self._view.populate(presets, decks)
            self._source.populate(presets, decks)
            self._draft.populate(inputs.inventory, presets, decks)
            self._controls_enabled(True)
            self._rollover.start(max(100, ceil((inputs.inventory.day_cutoff - time()) * 1000)))
            self._work_timer.start(0)

        QueryOp(parent=self, op=load, success=finished).failure(
            lambda error: finished(None, error)
        ).run_in_background()

    def _project(self, inputs: ForecastInputs) -> None:
        view = self._view.scope()
        assert view is not None
        source = self._source.scope() or view
        horizon = self._length.value()
        edit = self._draft.edit()
        preview = preview_rates(inputs.inventory, edit) if edit is not None else None
        cancelled = self._projecting = Event()

        def calculate(_col: Collection | None) -> tuple[tuple[int, int, int], ...]:
            return project_view(inputs, horizon, view, source, preview, cancelled=cancelled.is_set)

        def finished(days: tuple[tuple[int, int, int], ...] | None, error: Exception | None = None) -> None:
            if not self._active():
                return
            self._projecting = None
            if cancelled.is_set():
                self._work_timer.start(0)
                return
            if days is None:
                self._show_error(error)
                return
            self._chart.days = days
            self._day.setEnabled(True)
            self._day.setMaximum(horizon)
            self._show_day(self._day.value())
            self._preview = preview
            self._review_button.setEnabled(preview is not None)
            if not view.deck_ids(inputs.inventory):
                self._status.setText("Choose decks or presets with decks to see their workload.")
            else:
                self._status.setText("Showing proposed rates." if preview is not None else "")

        QueryOp(parent=self, op=calculate, success=finished).without_collection().failure(
            lambda error: finished(None, error)
        ).run_in_background()

    def _show_day(self, day: int) -> None:
        self._chart.day = day
        self._chart.update()
        if self._inputs is None or day > len(self._chart.days):
            return
        start = datetime.fromtimestamp(self._inputs.snapshot.clock.start_at(0)).date()
        date = (start + timedelta(days=day - 1)).strftime("%a %b %d")
        if day == 1:
            date = f"Today · {date}"
        existing, introductions, follow_ups = self._chart.days[day - 1]
        self._counts.setText(
            f"{date}   ·   {existing} baseline · {introductions} introductions · {follow_ups} follow-ups"
            f" · {existing + introductions + follow_ups} total"
        )

    def _show_error(self, error: Exception | None) -> None:
        self._chart.days = ()
        self._chart.update()
        self._day.setEnabled(False)
        self._counts.clear()
        self._status.setText(f"Unable to load the forecast. {error}")

    def _show_review(self) -> None:
        if self._preview is None or self._review is not None:
            return
        review = RateReview(self, self._preview)
        review.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._review = review
        review.finished.connect(self._review_closed)
        review.open()

    def _review_closed(self) -> None:
        self._review = None
