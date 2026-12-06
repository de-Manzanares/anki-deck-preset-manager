"""Native Qt inventory for the current Anki profile."""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqt import gui_hooks
from aqt.operations import QueryOp
from aqt.qt import (
    QAbstractItemView,
    QAction,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    Qt,
    QVBoxLayout,
    QWidget,
)

from .inventory import Inventory, Limit, Preset, read_inventory

if TYPE_CHECKING:
    from anki.collection import Collection
    from aqt.main import AnkiQt


TITLE = "Deck Preset Manager"


class PresetManager:
    def __init__(self, mw: AnkiQt) -> None:
        self._mw = mw
        self._dialog: PresetDialog | None = None
        self._action = QAction(TITLE, mw)
        self._action.setEnabled(False)
        self._action.triggered.connect(self._open)
        mw.form.menuTools.addAction(self._action)
        gui_hooks.profile_did_open.append(self._profile_opened)
        gui_hooks.profile_will_close.append(self._profile_closing)

    def _profile_opened(self) -> None:
        self._action.setEnabled(True)

    def _profile_closing(self) -> None:
        self._action.setEnabled(False)
        if self._dialog is not None:
            self._dialog.close()

    def _open(self) -> None:
        col = self._mw.col
        if col is None:
            return
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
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
        super().__init__(mw)
        self._mw = mw
        self._col = col
        self._closed = False
        self._presets: tuple[Preset, ...] = ()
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
        self._preset_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self._preset_table.itemSelectionChanged.connect(self._show_details)

        self._deck_table = _table("Assigned decks", ("Deck path", "New cards per day", "Maximum reviews per day"))
        deck_header = self._deck_table.horizontalHeader()
        for column in (1, 2):
            deck_header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self._deck_status = QLabel()
        details = QWidget()
        detail_layout = QVBoxLayout(details)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.addWidget(self._deck_table)
        detail_layout.addWidget(self._deck_status)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self._preset_table)
        split.addWidget(details)
        split.setSizes([280, 720])

        self._status = QLabel("Loading presets…")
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
        self._presets = ()

    def refresh(self) -> None:
        col = self._col

        def load(active_col: Collection | None) -> Inventory | None:
            if active_col is not None and active_col is col:
                return read_inventory(active_col)
            return None

        QueryOp(parent=self, op=load, success=self._show_inventory).failure(
            self._show_error
        ).run_in_background()

    def _show_error(self, error: Exception) -> None:
        if not self._closed and self._mw.col is self._col:
            self._status.setText("Unable to load deck presets.")
            self._status.setToolTip(str(error))

    def _show_inventory(self, inventory: Inventory | None) -> None:
        if inventory is None or self._closed or self._mw.col is not self._col:
            return
        self._status.clear()
        self._presets = tuple(sorted(inventory.presets, key=lambda preset: (preset.name.casefold(), preset.id)))
        self._preset_table.setRowCount(len(self._presets))
        for row, preset in enumerate(self._presets):
            self._preset_table.setItem(row, 0, QTableWidgetItem(preset.name))
            self._preset_table.setItem(row, 1, QTableWidgetItem(str(len(preset.decks))))
        if self._presets:
            self._preset_table.selectRow(0)

    def _show_details(self) -> None:
        row = self._preset_table.currentRow()
        decks = self._presets[row].decks if self._preset_table.selectedItems() else ()
        self._deck_table.setRowCount(len(decks))
        for row, deck in enumerate(decks):
            for column, text in enumerate((deck.path, _limit_text(deck.new), _limit_text(deck.reviews))):
                self._deck_table.setItem(row, column, QTableWidgetItem(text))
        self._deck_table.resizeRowsToContents()
        self._deck_status.setText("No decks use this preset." if not decks else "")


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
