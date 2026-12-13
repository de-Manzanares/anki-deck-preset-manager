"""Confirmation dialog for rename previews."""

from __future__ import annotations

from typing import TYPE_CHECKING

from anki.decks import DeckConfigId
from aqt.qt import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableWidgetItem,
    Qt,
    QVBoxLayout,
    QWidget,
)

from .rename import RenameChoice, RenamePreview, StaleRename, read_rename_preview, rename_presets
from .table_widgets import summary_table

if TYPE_CHECKING:
    from .session import PresetSession


NO_ELIGIBLE_RENAMES = "No presets are eligible to rename."
RENAME_TITLE = "Rename Presets from Deck Names"


class RenamePreviewDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        snapshot: RenamePreview,
        previous: dict[DeckConfigId, RenameChoice] | None = None,
        notice: str = "",
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(RENAME_TITLE)
        self.resize(900, 390)
        self.snapshot = snapshot
        self._rows: dict[DeckConfigId, tuple[QComboBox, QLineEdit, QCheckBox]] = {}

        layout = QVBoxLayout(self)
        help_text = QLabel(
            "Choose a source deck, edit the proposed name if needed, and uncheck any presets to skip."
        )
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        if notice:
            changed = QLabel(notice)
            changed.setTextFormat(Qt.TextFormat.PlainText)
            changed.setWordWrap(True)
            layout.addWidget(changed)

        table = summary_table("Preset rename preview", ("Current name", "Source deck", "Proposed name", "Rename"))
        header = table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        table.setRowCount(len(snapshot.rows))
        for index, row in enumerate(snapshot.rows):
            table.setItem(index, 0, QTableWidgetItem(row.name))
            source = QComboBox()
            source.setAccessibleName(f"Source deck for {row.name}")
            if len(row.sources) > 1:
                source.addItem("Choose a deck…")
            for deck in row.sources:
                source.addItem(deck.path, deck.id)
                source.setItemData(source.count() - 1, deck.path, Qt.ItemDataRole.ToolTipRole)
            choice = previous.get(row.id) if previous is not None else None
            if choice is not None:
                source.setCurrentIndex(source.findData(choice.source_id))
            proposed = QLineEdit(choice.name if choice else (source.currentText() if source.currentData() else ""))
            proposed.setAccessibleName(f"Proposed name for {row.name}")
            proposed.setEnabled(source.currentData() is not None)
            checked = QCheckBox()
            checked.setAccessibleName(f"Rename {row.name}")
            checked.setChecked(previous is None or choice is not None)
            source.setToolTip(source.currentText())
            source.currentIndexChanged.connect(
                lambda _index, combo=source, edit=proposed: self._source_changed(combo, edit)
            )
            proposed.textChanged.connect(self._update_button)
            checked.toggled.connect(self._update_button)
            table.setCellWidget(index, 1, source)
            table.setCellWidget(index, 2, proposed)
            table.setCellWidget(index, 3, checked)
            self._rows[row.id] = (source, proposed, checked)
        table.resizeRowsToContents()
        layout.addWidget(table, 1)

        self._validation = QLabel()
        self._validation.setTextFormat(Qt.TextFormat.PlainText)
        self._validation.setWordWrap(True)
        layout.addWidget(self._validation)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self._apply = buttons.addButton("", QDialogButtonBox.ButtonRole.ActionRole)
        self._apply.setAutoDefault(False)
        self._apply.clicked.connect(self.accept)
        cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel.setDefault(True)
        cancel.setFocus()
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._update_button()

    def choices(self) -> dict[DeckConfigId, RenameChoice]:
        return {
            preset_id: RenameChoice(source_id, proposed.text())
            for preset_id, (source, proposed, checked) in self._rows.items()
            if checked.isChecked() and (source_id := source.currentData()) is not None
        }

    def _source_changed(self, source: QComboBox, proposed: QLineEdit) -> None:
        resolved = source.currentData() is not None
        source.setToolTip(source.currentText())
        proposed.setEnabled(resolved)
        proposed.setText(source.currentText() if resolved else "")
        self._update_button()

    def _update_button(self) -> None:
        message = ""
        count = 0
        try:
            count = len(self.snapshot.proposed_names(self.choices()))
        except ValueError as error:
            message = str(error)
        self._validation.setText(message)
        self._validation.setVisible(bool(message))
        noun = "Preset" if count == 1 else "Presets"
        self._apply.setText(f"Rename {count} {noun}" if count else "Rename")
        self._apply.setEnabled(count > 0)


class RenameWorkflow:
    def __init__(self, parent: QWidget, session: PresetSession) -> None:
        self._parent = parent
        self._session = session

    def start(self) -> None:
        def ready(snapshot: RenamePreview) -> None:
            if snapshot.rows:
                self._show(snapshot)
            else:
                self._session.disable_rename()
                self._session.report(NO_ELIGIBLE_RENAMES)

        self._session.start_preview(
            read_rename_preview, ready,
            lambda error: self._session.report(f"Unable to load the rename preview. {error}"),
        )

    def _show(
        self,
        snapshot: RenamePreview,
        previous: dict[DeckConfigId, RenameChoice] | None = None,
        notice: str = "",
    ) -> None:
        preview = RenamePreviewDialog(self._parent, snapshot, previous, notice)
        self._session.open_preview(preview, lambda result: self._finish(preview, result))

    def _finish(self, preview: RenamePreviewDialog, result: int) -> None:
        if result != QDialog.DialogCode.Accepted:
            return
        snapshot = preview.snapshot
        choices = preview.choices()
        count = len(snapshot.proposed_names(choices))
        if not count:
            return

        def failed(error: Exception) -> None:
            if not isinstance(error, StaleRename):
                self._show(snapshot, choices, f"Unable to rename presets. {error}")
            elif error.preview.rows:
                old = {row.id: row for row in snapshot.rows}
                retained = {
                    row.id: choices[row.id] for row in error.preview.rows
                    if row.id in choices and old.get(row.id) == row
                }
                self._show(
                    error.preview, retained,
                    "Rename details changed. Review the updated preview and confirm again.",
                )
            else:
                self._session.disable_rename()
                self._session.report(NO_ELIGIBLE_RENAMES)

        noun = "preset" if count == 1 else "presets"
        self._session.apply_preview(
            lambda col: rename_presets(col, snapshot, choices),
            lambda: self._session.report(f"Renamed {count} {noun}."),
            failed,
        )
