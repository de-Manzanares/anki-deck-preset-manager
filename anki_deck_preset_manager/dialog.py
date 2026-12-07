"""Native Qt inventory for the current Anki profile."""

from __future__ import annotations

from math import ceil
from time import time
from typing import TYPE_CHECKING

from aqt import gui_hooks
from aqt.deckoptions import DeckOptionsDialog
from aqt.operations import QueryOp
from aqt.qt import (
    QAbstractItemView,
    QAction,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSignalBlocker,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTimer,
    Qt,
    QVBoxLayout,
    QWidget,
)

from .inventory import AssignedDeck, Inventory, Limit, Preset, read_inventory

if TYPE_CHECKING:
    from anki.collection import Collection, OpChanges
    from aqt.main import AnkiQt


TITLE = "Deck Preset Manager"


class PresetManager:
    def __init__(self, mw: AnkiQt) -> None:
        self._mw = mw
        self._dialog: PresetDialog | None = None
        self._profile_active = False
        self._action = QAction(TITLE, mw)
        self._action.setEnabled(False)
        self._action.triggered.connect(self._open)
        mw.form.menuTools.addAction(self._action)
        gui_hooks.profile_did_open.append(self._profile_opened)
        gui_hooks.profile_will_close.append(self._profile_closing)
        gui_hooks.collection_will_temporarily_close.append(self._collection_closing)
        gui_hooks.collection_did_temporarily_close.append(self._collection_reopened)
        gui_hooks.day_did_change.append(self._day_changed)
        gui_hooks.operation_did_execute.append(self._operation_executed)

    def _profile_opened(self) -> None:
        self._profile_active = True
        self._collection_reopened(self._mw.col)

    def _profile_closing(self) -> None:
        self._profile_active = False
        self._collection_closing(self._mw.col)

    def _collection_reopened(self, col: Collection | None) -> None:
        self._action.setEnabled(self._profile_active and col is not None)

    def _collection_closing(self, col: Collection | None) -> None:
        self._action.setEnabled(False)
        if self._dialog is not None:
            self._dialog.close()

    def _day_changed(self) -> None:
        if self._dialog is not None:
            self._dialog.refresh()

    def _operation_executed(self, changes: OpChanges, _initiator: object | None) -> None:
        if (
            self._profile_active
            and self._dialog is not None
            and (changes.deck or changes.deck_config)
        ):
            self._dialog.request_refresh()

    def _open(self) -> None:
        col = self._mw.col
        if col is None or not self._action.isEnabled():
            return
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            self._dialog.refresh()
            return

        dialog = PresetDialog(self._mw, col)
        self._dialog = dialog
        dialog.finished.connect(self._dialog_closed)
        dialog.show()
        dialog.refresh()

    def _dialog_closed(self) -> None:
        self._dialog = None


class PresetDialog(QDialog):
    def __init__(self, mw: AnkiQt, col: Collection) -> None:
        super().__init__(
            mw,
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowCloseButtonHint,
        )
        self._mw = mw
        self._col: Collection | None = col
        self._closed = False
        self._loading = False
        self._refresh_pending = False
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self.refresh)
        self._presets: tuple[Preset, ...] = ()
        self._visible_presets: list[Preset] = []
        self._visible_decks: tuple[AssignedDeck, ...] = ()
        self._sort_column = 0
        self._ascending = True
        self._native_options: DeckOptionsDialog | None = None
        self._rollover = QTimer(self)
        self._rollover.setSingleShot(True)
        self._rollover.setTimerType(Qt.TimerType.PreciseTimer)
        self._rollover.timeout.connect(self.refresh)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(TITLE)
        self.resize(1000, 450)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Preset name or deck path")
        self._usage = QComboBox()
        self._usage.addItems(["All", "Used", "Unused"])
        search_label = QLabel("&Search")
        search_label.setBuddy(self._search)
        filter_label = QLabel("&Usage")
        filter_label.setBuddy(self._usage)
        filters = QHBoxLayout()
        filters.addWidget(search_label)
        filters.addWidget(self._search, 1)
        filters.addWidget(filter_label)
        filters.addWidget(self._usage)

        self._preset_table = _table("Presets", ("Preset", "Decks"))
        preset_header = self._preset_table.horizontalHeader()
        preset_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        preset_header.setSectionsClickable(True)
        preset_header.setSortIndicatorShown(True)
        preset_header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        preset_header.sectionClicked.connect(self._sort)
        self._preset_table.itemSelectionChanged.connect(self._show_details)
        self._search.textChanged.connect(self._show_presets)
        self._usage.currentIndexChanged.connect(self._show_presets)

        self._deck_table = _table(
            "Assigned decks", ("Deck path", "New cards per day", "Maximum reviews per day")
        )
        deck_header = self._deck_table.horizontalHeader()
        for column in (1, 2):
            deck_header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self._deck_table.setColumnHidden(2, True)
        self._deck_table.itemSelectionChanged.connect(self._update_options_button)
        self._deck_table.cellDoubleClicked.connect(self._open_clicked_deck_options)
        self._deck_table.hide()
        self._deck_status = QLabel()
        show_reviews = QCheckBox("Show maximum reviews per day")
        show_reviews.toggled.connect(self._show_review_limits)
        self._open_options = QPushButton("Open Deck Options")
        self._open_options.setEnabled(False)
        self._open_options.hide()
        self._open_options.clicked.connect(lambda: self._open_deck_options(self._selected_deck()))
        details = QWidget()
        detail_layout = QVBoxLayout(details)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.addWidget(self._deck_table)
        detail_controls = QHBoxLayout()
        detail_controls.addWidget(self._deck_status, 1)
        detail_controls.addWidget(show_reviews)
        detail_controls.addWidget(self._open_options)
        detail_layout.addLayout(detail_controls)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self._preset_table)
        split.addWidget(details)
        split.setSizes([280, 720])

        self._status = QLabel()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(filters)
        layout.addWidget(split, 1)
        layout.addWidget(self._status)
        layout.addWidget(buttons)
        self.finished.connect(self._on_finished)

    def _on_finished(self) -> None:
        self._closed = True
        self._col = None
        self._refresh_timer.stop()
        self._refresh_pending = False
        self._rollover.stop()
        self._presets = ()
        self._visible_presets.clear()
        self._visible_decks = ()
        if self._native_options is not None:
            self._native_options.require_close()

    def request_refresh(self) -> None:
        if self._col is None or self._mw.col is not self._col:
            return
        if self._loading:
            self._refresh_pending = True
        # Closing the inventory's Deck Options always requests a refresh.
        elif self._native_options is None and not self._refresh_timer.isActive():
            self._refresh_timer.start(0)

    def refresh(self) -> None:
        col = self._col
        if col is None or self._mw.col is not col:
            return
        if self._loading or self._native_options is not None:
            self.request_refresh()
            return
        self._refresh_timer.stop()
        self._loading = True
        self._status.setText("Loading presets…")
        self._status.setToolTip("")
        self._update_options_button()

        def load(active_col: Collection | None) -> Inventory | None:
            if not self._closed and active_col is col and col.db is not None:
                return read_inventory(col)
            return None

        QueryOp(parent=self, op=load, success=self._show_inventory).failure(
            self._show_error
        ).run_in_background()

    def _show_error(self, error: Exception) -> None:
        if not self._accept_refresh_result():
            return
        self._presets = ()
        self._show_presets()
        self._status.setText("Unable to load deck presets.")
        self._status.setToolTip(str(error))

    def _show_inventory(self, inventory: Inventory | None) -> None:
        if inventory is None:
            self._show_error(RuntimeError("The collection is unavailable."))
            return
        if not self._accept_refresh_result():
            return
        self._presets = inventory.presets
        self._show_presets()
        # The inventory can stay open outside the main window's day-change path.
        delay_ms = max(100, ceil((inventory.day_cutoff - time()) * 1000))
        self._rollover.start(delay_ms)

    def _accept_refresh_result(self) -> bool:
        if self._col is None or self._mw.col is not self._col:
            return False
        self._loading = False
        if self._refresh_pending:
            # A newer request makes this result obsolete. Keep the current selection
            # until the follow-up can restore it against the newest snapshot.
            self._refresh_pending = False
            self.request_refresh()
            return False
        return True

    def _sort(self, column: int) -> None:
        self._ascending = not self._ascending if column == self._sort_column else True
        self._sort_column = column
        order = Qt.SortOrder.AscendingOrder if self._ascending else Qt.SortOrder.DescendingOrder
        self._preset_table.horizontalHeader().setSortIndicator(column, order)
        self._show_presets()

    def _show_presets(self) -> None:
        selected = self._selected_preset()
        query = self._search.text().strip().casefold()
        usage = self._usage.currentText()
        visible = [
            preset for preset in self._presets
            if (usage == "All" or bool(preset.decks) == (usage == "Used"))
            and (query in preset.name.casefold()
                 or any(query in deck.path.casefold() for deck in preset.decks))
        ]
        # Stable sorts preserve ascending IDs across equal names in either direction.
        visible.sort(key=lambda preset: preset.id)
        visible.sort(
            key=lambda preset: preset.name.casefold(),
            reverse=self._sort_column == 0 and not self._ascending,
        )
        if self._sort_column == 1:
            visible.sort(key=lambda preset: len(preset.decks), reverse=not self._ascending)

        self._visible_presets = visible
        table = self._preset_table
        with QSignalBlocker(table):
            table.setRowCount(len(visible))
            for row, preset in enumerate(visible):
                table.setItem(row, 0, QTableWidgetItem(preset.name))
                count = QTableWidgetItem(str(len(preset.decks)))
                count.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                table.setItem(row, 1, count)
            if visible:
                row = next(
                    (row for row, preset in enumerate(visible) if selected and preset.id == selected.id),
                    0,
                )
                table.selectRow(row)
        self._show_details()
        if not self._loading:
            self._status.setText("" if visible else "No presets match your search and usage filter.")

    def _selected_preset(self) -> Preset | None:
        selection = self._preset_table.selectedRanges()
        return self._visible_presets[selection[0].topRow()] if selection else None

    def _selected_deck(self) -> AssignedDeck | None:
        selection = self._deck_table.selectedRanges()
        return self._visible_decks[selection[0].topRow()] if selection else None

    def _show_details(self) -> None:
        selected = self._selected_deck()
        preset = self._selected_preset()
        self._visible_decks = preset.decks if preset is not None else ()
        table = self._deck_table
        table.setVisible(bool(self._visible_decks))
        with QSignalBlocker(table):
            table.setRowCount(len(self._visible_decks))
            for row, deck in enumerate(self._visible_decks):
                path = QTableWidgetItem(deck.path)
                path.setToolTip(deck.path)
                table.setItem(row, 0, path)
                table.setItem(row, 1, QTableWidgetItem(_limit_text(deck.new)))
                table.setItem(row, 2, QTableWidgetItem(_limit_text(deck.reviews)))
            table.resizeRowsToContents()
            if self._visible_decks:
                row = next(
                    (row for row, deck in enumerate(self._visible_decks) if selected and deck.id == selected.id),
                    0,
                )
                table.selectRow(row)
        self._deck_status.setText(
            "No decks use this preset." if preset is not None and not preset.decks else ""
        )
        self._update_options_button()

    def _update_options_button(self) -> None:
        self._open_options.setVisible(bool(self._visible_decks))
        self._open_options.setEnabled(
            not self._loading and self._native_options is None and self._selected_deck() is not None
        )

    def _show_review_limits(self, show: bool) -> None:
        self._deck_table.setColumnHidden(2, not show)
        self._deck_table.resizeRowsToContents()

    def _open_clicked_deck_options(self, row: int, column: int) -> None:
        if self._deck_table.item(row, column) is not None and not self._deck_table.isColumnHidden(column):
            self._open_deck_options(self._visible_decks[row])

    def _open_deck_options(self, assigned: AssignedDeck | None) -> None:
        col = self._col
        if (
            assigned is None
            or col is None
            or col is not self._mw.col
            or self._loading
            or self._native_options is not None
        ):
            return

        # Use an exact lookup: the deck could have been removed since the snapshot.
        deck = col.decks.get_legacy(assigned.id)
        if not deck or deck["dyn"]:
            self.refresh()
            return
        self._native_options = DeckOptionsDialog(self._mw, deck)
        self._native_options.finished.connect(self._native_options_closed)
        self._update_options_button()

    def _native_options_closed(self) -> None:
        self._native_options = None
        # Anki emits the save operation hook just after closing the native dialog.
        self.request_refresh()


def _table(name: str, headers: tuple[str, ...]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setAccessibleName(name)
    table.setHorizontalHeaderLabels(headers)
    table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    return table


def _limit_text(limit: Limit) -> str:
    lines = []
    if limit.this_deck is not None:
        lines.append(f"This deck: {limit.this_deck}")
    if limit.today is not None:
        lines.append(f"Today only: {limit.today}")
    return "\n".join(lines) if lines else "Uses preset"
