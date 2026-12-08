"""Preview source decks and review a fitted preset before saving it."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING

from anki.errors import Interrupted
from aqt.operations import CollectionOp, QueryOp

from aqt.qt import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QSignalBlocker, Qt, QVBoxLayout, QWidget,
)

from .inventory import Inventory, Preset
from .source_fit import (
    TARGET_CHANGED, DeckScope, SourceFit, SourceSelection, StaleSourceScope,
    StaleTargetDeck, available_targets, fit_sources, save_source_fit,
)

if TYPE_CHECKING:
    from anki.collection import Collection, OpChanges
    from aqt.main import AnkiQt


SOURCE_PREVIEW_TITLE = "Preview Preset Sources"
SOURCE_ID = Qt.ItemDataRole.UserRole
LEAVE_UNASSIGNED = "Leave unassigned"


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
    def __init__(
        self, parent: QDialog, inventory: Inventory, mw: AnkiQt, col: Collection,
        refresh_inventory: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self._mw = mw
        self._refresh_inventory = refresh_inventory
        self._col: Collection | None = col
        self._scope: DeckScope = ()
        self._draft: SourceFit | None = None
        self._fitting = False
        self._fit_cancelled = False
        self._saving = False
        self._target_refresh_pending = False
        self.finished.connect(self._on_finished)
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

        self._weights = QPlainTextEdit()
        self._weights.setReadOnly(True)
        self._weights.setMaximumHeight(100)
        self._weights.setAccessibleName("FSRS parameters")
        weights_label = QLabel("FSRS parameters")
        weights_label.setBuddy(self._weights)
        self._target = QComboBox()
        self._target.setAccessibleName("Target deck")
        self._target.setPlaceholderText("Choose a target again")
        self._target.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._target.setMinimumContentsLength(24)
        target_label = QLabel("&Target deck")
        target_label.setBuddy(self._target)
        target_row = QHBoxLayout()
        target_row.addWidget(target_label)
        target_row.addWidget(self._target, 1)
        self._target_notice = QLabel(TARGET_CHANGED)
        self._target_notice.setWordWrap(True)

        self._name = QLineEdit()
        self._name.setAccessibleName("Preset name")
        name_label = QLabel("Preset &name")
        name_label.setBuddy(self._name)
        self._save_button = QPushButton("Save Preset")
        self._save_button.setAutoDefault(False)
        self._save_button.clicked.connect(self._save_fit)
        name_row = QHBoxLayout()
        name_row.addWidget(name_label)
        name_row.addWidget(self._name, 1)
        name_row.addWidget(self._save_button)

        self._result = QWidget()
        result_layout = QVBoxLayout(self._result)
        result_layout.setContentsMargins(0, 0, 0, 0)
        result_layout.addWidget(weights_label)
        result_layout.addWidget(self._weights)
        result_layout.addLayout(target_row)
        result_layout.addWidget(self._target_notice)
        result_layout.addLayout(name_row)
        self._result.hide()
        layout.addWidget(self._result)

        self._status = QLabel()
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self._close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        self._fit_button = buttons.addButton("Fit FSRS", QDialogButtonBox.ButtonRole.ActionRole)
        self._fit_button.clicked.connect(self._start_fit)
        self._cancel_button = buttons.addButton("Cancel Fit", QDialogButtonBox.ButtonRole.ActionRole)
        self._cancel_button.clicked.connect(self._cancel_fit)
        layout.addWidget(buttons)

        self._decks.itemChanged.connect(self._update_contributions)
        self._presets.itemChanged.connect(self._update_contributions)
        self._descendants.toggled.connect(self._update_contributions)
        self._name.textChanged.connect(self._update_controls)
        self._target.currentIndexChanged.connect(self._update_controls)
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
        self._target_refresh_pending = False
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

    def _selection(self) -> SourceSelection:
        return SourceSelection(
            frozenset(self._checked(self._decks)),
            frozenset(self._checked(self._presets)),
            self._descendants.isChecked(),
        )

    def _update_contributions(self) -> None:
        selection = self._selection()
        self._scope = selection.scope(self._inventory.source_decks)
        self._contributing.clear()
        self._contributing.addItems([path for _, path in self._scope])
        self._empty.setVisible(not self._scope)
        if self._draft is not None and not self._matches(self._draft):
            self._discard_result()
            self._status.setText("The source decks changed. Review the current scope and fit it again.")
        if self._draft is not None:
            self._set_target_choices()
        self._update_controls()

    def _set_target_choices(self, *, reset: bool = False) -> None:
        previous = self._target.currentData()
        targets = available_targets(self._inventory.source_decks, self._scope)
        if reset or self._target.currentIndex() == 0:
            index = 0
        else:
            index = next((row for row, deck in enumerate(targets, 1) if deck == previous), -1)
        # A deck can have the same name as the no-target option.
        prefix = "Deck — " if any(
            deck.path.casefold() == LEAVE_UNASSIGNED.casefold() for deck in targets
        ) else ""
        with QSignalBlocker(self._target):
            self._target.clear()
            self._target.addItem(LEAVE_UNASSIGNED)
            for deck in targets:
                self._target.addItem(prefix + deck.path, deck)
            self._target.setCurrentIndex(index)

    def _matches(self, draft: SourceFit) -> bool:
        return draft.scope == self._scope and draft.selection == self._selection()

    def _discard_result(self) -> None:
        self._draft = None
        self._result.hide()

    def _update_controls(self) -> None:
        busy = self._fitting or self._saving
        self._decks.setEnabled(not busy)
        self._presets.setEnabled(not busy)
        self._descendants.setEnabled(not busy)
        self._fit_button.setEnabled(not busy and bool(self._scope))
        self._cancel_button.setVisible(self._fitting)
        self._cancel_button.setEnabled(not self._fit_cancelled)
        self._close_button.setEnabled(not self._saving)
        self._name.setEnabled(not self._saving)
        self._target.setEnabled(not busy and not self._target_refresh_pending)
        target_chosen = self._target.currentIndex() >= 0
        self._target_notice.setVisible(self._draft is not None and not target_chosen)
        self._save_button.setEnabled(
            not busy and self._draft is not None and bool(self._name.text().strip())
            and target_chosen and not self._target_refresh_pending
        )

    def _on_finished(self) -> None:
        self._col = None

    def _is_open(self) -> bool:
        return self._col is not None and self._mw.col is self._col

    def _start_fit(self) -> None:
        col = self._col
        if col is None or not self._is_open() or not self._fit_button.isEnabled():
            return
        self._discard_result()
        self._fitting = True
        self._fit_cancelled = False
        self._status.setText("Fitting FSRS parameters…")
        self._update_controls()
        selection = self._selection()
        scope = self._scope

        def run(active_col: Collection | None) -> SourceFit:
            if not self._fit_cancelled and active_col is col and self._col is col and col.db is not None:
                return fit_sources(col, selection, scope)
            raise RuntimeError("The fit was cancelled or the collection is unavailable.")

        QueryOp(parent=self, op=run, success=self._show_fit).failure(
            self._report_fit_error
        ).run_in_background()

    def _cancel_fit(self) -> None:
        self._fit_cancelled = True
        self._status.setText("Fit cancelled. Waiting for Anki to finish…")
        self._update_controls()

    def _finish_fit(self) -> bool:
        if not self._is_open():
            return False
        self._fitting = False
        self._update_controls()
        if self._fit_cancelled:
            self._status.setText("Fit cancelled.")
            return False
        return True

    def _show_fit(self, draft: SourceFit) -> None:
        if not self._finish_fit():
            return
        if not self._matches(draft):
            self._status.setText("The source decks changed. Review the current scope and fit it again.")
            return
        self._draft = draft
        self._weights.setPlainText(", ".join(f"{value:.9g}" for value in draft.parameters))
        self._set_target_choices(reset=True)
        self._result.show()
        self._show_fit_status(draft)
        self._update_controls()

    def _show_fit_status(self, draft: SourceFit) -> None:
        self._status.setText(
            "Anki retained its default FSRS parameters." if draft.retained_defaults
            else "Anki fitted FSRS parameters for the contributing decks."
        )

    def _report_fit_error(self, error: Exception) -> None:
        if self._finish_fit():
            self._status.setText("Fit cancelled." if isinstance(error, Interrupted) else str(error))

    def _save_fit(self) -> None:
        col, draft = self._col, self._draft
        if col is None or draft is None or not self._is_open() or not self._save_button.isEnabled():
            return
        name = self._name.text()
        target = self._target.currentData()
        self._saving = True
        self._status.setText("Saving preset…")
        self._update_controls()

        def run(active_col: Collection | None) -> OpChanges:
            if active_col is not col or self._col is not col or col.db is None:
                raise RuntimeError("The collection is unavailable.")
            return save_source_fit(col, draft, name, target=target)

        def saved(_changes: OpChanges) -> None:
            if self._is_open():
                self._saving = False
                self._discard_result()
                self._name.clear()
                message = f"Created preset “{name.strip()}”"
                if target is not None:
                    message += f" and assigned it to “{target.path}”"
                self._status.setText(message + ".")
                self._update_controls()

        def failed(error: Exception) -> None:
            if self._is_open():
                self._saving = False
                if isinstance(error, StaleTargetDeck):
                    self._target_refresh_pending = True
                    self._target.setCurrentIndex(-1)
                    self._show_fit_status(draft)
                    self._refresh_inventory()
                else:
                    if isinstance(error, StaleSourceScope):
                        self._discard_result()
                    self._status.setText(str(error))
                self._update_controls()

        CollectionOp(parent=self, op=run).success(saved).failure(failed).run_in_background(
            initiator=self,
        )
