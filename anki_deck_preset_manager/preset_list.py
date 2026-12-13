"""Shared stable-ID checkboxes for choosing presets."""

from collections.abc import Container, Iterable, Iterator

from anki.decks import DeckConfigId
from aqt.qt import QListWidget, QListWidgetItem, QSignalBlocker, Qt


PRESET_ID = Qt.ItemDataRole.UserRole
_PRESET_NAME = PRESET_ID + 1


class PresetList(QListWidget):
    def iter_items(self) -> Iterator[QListWidgetItem]:
        return (self.item(row) for row in range(self.count()))

    def populate(
        self,
        rows: Iterable[tuple[DeckConfigId, str, str]],
        checked: Container[DeckConfigId],
        current_id: DeckConfigId | None = None,
    ) -> None:
        with QSignalBlocker(self):
            self.clear()
            for preset_id, name, label in rows:
                item = QListWidgetItem(label)
                item.setData(PRESET_ID, preset_id)
                item.setData(_PRESET_NAME, name)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    Qt.CheckState.Checked if preset_id in checked else Qt.CheckState.Unchecked
                )
                self.addItem(item)
                if preset_id == current_id:
                    self.setCurrentItem(item)

    def checked_members(self) -> dict[DeckConfigId, str]:
        return {
            item.data(PRESET_ID): item.data(_PRESET_NAME) for item in self.iter_items()
            if item.checkState() == Qt.CheckState.Checked
        }

    def filter_names(self, search: str) -> bool:
        query = search.strip().casefold()
        matches = False
        for item in self.iter_items():
            visible = query in item.data(_PRESET_NAME).casefold()
            item.setHidden(not visible)
            matches |= visible
        return matches

    def set_visible_checks(self, state: Qt.CheckState) -> bool:
        changed = False
        with QSignalBlocker(self):
            for item in self.iter_items():
                if not item.isHidden() and item.checkState() != state:
                    item.setCheckState(state)
                    changed = True
        return changed
