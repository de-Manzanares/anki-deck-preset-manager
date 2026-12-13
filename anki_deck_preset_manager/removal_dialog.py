"""Confirmation dialog for removal previews."""

from __future__ import annotations

from typing import TYPE_CHECKING

from anki.decks import DeckConfigId
from aqt.qt import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    Qt,
    QVBoxLayout,
    QWidget,
)

from .removal import RemovalPreview, StaleRemoval, read_removal_preview, remove_unused_presets

if TYPE_CHECKING:
    from .session import PresetSession


NO_UNUSED_PRESETS = "No unused presets to remove."
REMOVE_TITLE = "Remove Unused Presets"


class RemovalPreviewDialog(QDialog):
    def __init__(
        self,
        parent: QWidget,
        snapshot: RemovalPreview,
        previous: dict[DeckConfigId, str] | None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(REMOVE_TITLE)
        self.resize(460, 360)
        self.snapshot = snapshot

        layout = QVBoxLayout(self)
        scope = QLabel("Choose unused presets to remove from this profile.")
        scope.setWordWrap(True)
        layout.addWidget(scope)
        if previous is not None:
            changed = QLabel("Removal details changed. Review the updated preview before removing any presets.")
            changed.setWordWrap(True)
            layout.addWidget(changed)

        self._items = QListWidget()
        self._items.setAccessibleName("Unused presets in this profile")
        for preset in snapshot.presets:
            item = QListWidgetItem(preset.name, self._items)
            item.setData(Qt.ItemDataRole.UserRole, preset.id)
            checked = previous is None or previous.get(preset.id) == preset.name
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        layout.addWidget(self._items, 1)

        self._copy_notice = QLabel()
        self._copy_notice.setTextFormat(Qt.TextFormat.PlainText)
        self._copy_notice.setWordWrap(True)
        layout.addWidget(self._copy_notice)

        sync = QLabel(
            "Removing presets requires a full sync the next time you sync this profile. "
            "Before syncing, Undo restores the whole batch in one step."
        )
        sync.setWordWrap(True)
        layout.addWidget(sync)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self._remove = buttons.addButton("", QDialogButtonBox.ButtonRole.DestructiveRole)
        self._remove.setAutoDefault(False)
        self._remove.clicked.connect(self.accept)
        cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        cancel.setDefault(True)
        cancel.setFocus()
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._items.itemChanged.connect(self._update_button)
        self._update_button()

    def checked_presets(self) -> dict[DeckConfigId, str]:
        return {
            item.data(Qt.ItemDataRole.UserRole): item.text()
            for row in range(self._items.count())
            if (item := self._items.item(row)).checkState() == Qt.CheckState.Checked
        }

    def _update_button(self) -> None:
        checked = self.checked_presets()
        copy = self.snapshot.weight_copy(checked)
        self._copy_notice.setVisible(copy is not None)
        if copy is not None:
            self._copy_notice.setText(
                f"Anki will copy the same weights from “{copy.name}” into its newer FSRS field. "
                "Review scheduling stays the same. One Undo also reverses this format update."
            )
        count = len(checked)
        noun = "Preset" if count == 1 else "Presets"
        self._remove.setText(f"Remove {count} {noun}")
        self._remove.setEnabled(count > 0)


class RemovalWorkflow:
    def __init__(self, parent: QWidget, session: PresetSession) -> None:
        self._parent = parent
        self._session = session

    def start(self) -> None:
        self._session.start_preview(read_removal_preview, self._show, self._failed)

    def _show(
        self,
        snapshot: RemovalPreview,
        previous: dict[DeckConfigId, str] | None = None,
    ) -> None:
        if not snapshot.presets:
            self._session.disable_removal()
            self._session.report(NO_UNUSED_PRESETS)
            return
        preview = RemovalPreviewDialog(self._parent, snapshot, previous)
        self._session.open_preview(preview, lambda result: self._finish(preview, result))

    def _finish(self, preview: RemovalPreviewDialog, result: int) -> None:
        if result != QDialog.DialogCode.Accepted:
            return
        checked = preview.checked_presets()
        if not checked:
            return
        confirmed_copy = preview.snapshot.weight_copy(checked)

        def failed(error: Exception) -> None:
            if isinstance(error, StaleRemoval):
                self._show(error.preview, checked)
            else:
                self._failed(error)

        count = len(checked)
        noun = "preset" if count == 1 else "presets"
        self._session.apply_preview(
            lambda col: remove_unused_presets(col, checked, confirmed_copy),
            lambda: self._session.report(f"Removed {count} {noun}."),
            failed,
        )

    def _failed(self, error: Exception) -> None:
        self._session.report(f"Unable to remove unused presets. {error}")
