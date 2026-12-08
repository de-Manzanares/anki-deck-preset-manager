"""Read-only picker for the ordinary decks that contribute to a source selection."""

from collections import Counter
from collections.abc import Iterable

from aqt.qt import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QSignalBlocker, Qt, QVBoxLayout,
)

from .inventory import Inventory, Preset


SOURCE_PREVIEW_TITLE = "Preview Preset Sources"
SOURCE_ID = Qt.ItemDataRole.UserRole


def _preset_choices(presets: tuple[Preset, ...]) -> list[tuple[int, str]]:
    name_counts = Counter(preset.name.casefold() for preset in presets)
    choices = []
    for preset in sorted(presets, key=lambda preset: (preset.name.casefold(), preset.id)):
        label = preset.name
        if name_counts[label.casefold()] > 1:
            if preset.decks:
                label += f" — {preset.decks[0].path}"
                if len(preset.decks) > 1:
                    label += f" (+{len(preset.decks) - 1} more)"
            else:
                label += " — No assigned decks"
        choices.append((preset.id, label))

    # A preset's actual name can match another row's generated label.
    label_counts = Counter(label.casefold() for _, label in choices)
    labeled = [
        (preset_id, f"{label} (ID {preset_id})" if label_counts[label.casefold()] > 1 else label)
        for preset_id, label in choices
    ]
    if len({label.casefold() for _, label in labeled}) == len(labeled):
        return labeled

    # Literal names can also contain the ID suffix. Distinct terminal IDs make
    # every label unique when the selective suffixes still collide.
    return [(preset_id, f"{label} (ID {preset_id})") for preset_id, label in choices]


class SourcePreview(QDialog):
    def __init__(self, parent: QDialog, inventory: Inventory) -> None:
        super().__init__(parent)
        self.setWindowTitle(SOURCE_PREVIEW_TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(720, 520)

        self._decks = QListWidget()
        self._presets = QListWidget()
        self._contributing = QListWidget()
        self._empty = QLabel("No contributing decks.")
        self._descendants = QCheckBox("Include subdecks of selected decks")
        self._empty.setWordWrap(True)

        selectors = QHBoxLayout()
        deck_choices = QVBoxLayout()
        self._add_list(deck_choices, self._decks, "Source decks")
        deck_choices.addWidget(self._descendants)
        selectors.addLayout(deck_choices, 1)
        preset_choices = QVBoxLayout()
        self._add_list(preset_choices, self._presets, "Source presets")
        selectors.addLayout(preset_choices, 1)

        layout = QVBoxLayout(self)
        layout.addLayout(selectors, 2)
        self._add_list(layout, self._contributing, "Contributing decks")
        layout.addWidget(self._empty)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._decks.itemChanged.connect(self._update_contributions)
        self._presets.itemChanged.connect(self._update_contributions)
        self._descendants.toggled.connect(self._update_contributions)
        self.set_inventory(inventory)

    @staticmethod
    def _add_list(layout: QVBoxLayout, view: QListWidget, name: str) -> None:
        label = QLabel(name)
        label.setBuddy(view)
        view.setAccessibleName(name)
        layout.addWidget(label)
        layout.addWidget(view, 1)

    def set_inventory(self, inventory: Inventory) -> None:
        self._inventory = inventory
        self._fill(self._decks, ((deck.id, deck.path) for deck in inventory.source_decks))
        self._fill(self._presets, _preset_choices(inventory.presets))
        self._update_contributions()

    @staticmethod
    def _checked(view: QListWidget) -> set[int]:
        return {
            item.data(SOURCE_ID)
            for row in range(view.count())
            if (item := view.item(row)).checkState() == Qt.CheckState.Checked
        }

    def _fill(self, view: QListWidget, choices: Iterable[tuple[int, str]]) -> None:
        checked = self._checked(view)
        with QSignalBlocker(view):
            view.clear()
            for source_id, name in choices:
                item = QListWidgetItem(name)
                item.setData(SOURCE_ID, source_id)
                item.setCheckState(
                    Qt.CheckState.Checked if source_id in checked else Qt.CheckState.Unchecked
                )
                view.addItem(item)

    def _update_contributions(self) -> None:
        deck_ids = self._checked(self._decks)
        preset_ids = self._checked(self._presets)
        decks = self._inventory.source_decks
        prefixes = ()
        if self._descendants.isChecked():
            prefixes = tuple(f"{deck.path}::" for deck in decks if deck.id in deck_ids)
        paths = [
            deck.path
            for deck in decks
            if deck.id in deck_ids or deck.preset_id in preset_ids or deck.path.startswith(prefixes)
        ]
        self._contributing.clear()
        self._contributing.addItems(paths)
        self._empty.setVisible(not paths)
