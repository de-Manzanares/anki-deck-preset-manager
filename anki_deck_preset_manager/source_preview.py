"""Preview source decks and review a fitted preset before saving it."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from anki.errors import Interrupted
from aqt.operations import CollectionOp, QueryOp

from aqt.qt import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit,
    QPushButton, QSignalBlocker, QSplitter, Qt, QVBoxLayout, QWidget,
)
from aqt.utils import openLink

from .inventory import Inventory, Preset, SourceDeck, read_inventory
from .source_fit import (
    TARGET_CHANGED, DeckScope, DuplicatePresetName, SavedSourceFit, SourceFit, StaleSourceScope,
    StaleTargetDeck, available_targets, fit_sources, new_deck_name_parts, preset_name_key,
    save_source_fit_with_name, source_scope,
)
from .source_groups import GROUPS_FILENAME, SavedGroups, read_groups, write_groups

if TYPE_CHECKING:
    from anki.collection import Collection
    from anki.decks import DeckConfigId, DeckId
    from aqt.main import AnkiQt


SOURCE_PREVIEW_TITLE = "Create Aggregate Preset"
SOURCE_ID = Qt.ItemDataRole.UserRole
PRESET_NAME = Qt.ItemDataRole.UserRole + 1
LEAVE_UNASSIGNED = "Leave unassigned"
CREATE_NEW_DECK = "Create new deck…"
FSRS_VISUALIZER_URL = "https://open-spaced-repetition.github.io/anki_fsrs_visualizer/"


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
    def __init__(self, mw: AnkiQt, col: Collection) -> None:
        super().__init__(
            mw,
            Qt.WindowType.Window
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowCloseButtonHint,
        )
        self._mw = mw
        self._col: Collection | None = col
        self._source_decks: tuple[SourceDeck, ...] = ()
        self._preset_names: frozenset[str] = frozenset()
        self._deck_paths: dict[str, dict[DeckId, str]] = {}
        self._scope: DeckScope = ()
        self._draft: SourceFit | None = None
        self._automatic_name = True
        self._fitting = False
        self._fit_cancelled = False
        self._saving = False
        self._target_refresh_pending = False
        self._loading_inventory = False
        self._inventory_refresh_pending = False
        self._inventory_error = False
        self._group_path = Path(mw.pm.profileFolder()) / GROUPS_FILENAME
        self._saved_groups: SavedGroups | None = None
        self._active_group: str | None = None
        self._group_to_load: str | None = None
        self.finished.connect(self._on_finished)
        self.setWindowTitle(SOURCE_PREVIEW_TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(720, 520)

        self._presets = QListWidget()
        self._contributing = QListWidget()
        self._contributing.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._contributing.setTextElideMode(Qt.TextElideMode.ElideNone)
        self._contributing.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._empty = QLabel("No contributing decks.")
        self._empty.setWordWrap(True)
        self._no_matches = QLabel("No presets match your search.")
        self._no_matches.setWordWrap(True)
        self._search = QLineEdit()
        self._search.setAccessibleName("Search presets")
        self._search.setPlaceholderText("Preset name")
        search_label = QLabel("&Search")
        search_label.setBuddy(self._search)
        self._select_all = QPushButton("Select all")
        self._deselect_all = QPushButton("Deselect all")
        search_row = QHBoxLayout()
        search_row.addWidget(search_label)
        search_row.addWidget(self._search, 1)
        for button in (self._select_all, self._deselect_all):
            button.setAutoDefault(False)
            search_row.addWidget(button)

        source_pane = QWidget()
        source_layout = QVBoxLayout(source_pane)
        source_layout.setContentsMargins(0, 0, 0, 0)
        source_layout.addWidget(self._list_label(self._presets, "Source presets"))
        source_layout.addLayout(search_row)
        source_layout.addWidget(self._presets, 1)
        source_layout.addWidget(self._no_matches)

        deck_pane = QWidget()
        deck_layout = QVBoxLayout(deck_pane)
        deck_layout.setContentsMargins(0, 0, 0, 0)
        deck_layout.addWidget(self._list_label(self._contributing, "Contributing decks"))
        deck_layout.addWidget(self._contributing, 1)
        deck_layout.addWidget(self._empty)

        panes = QSplitter(Qt.Orientation.Horizontal)
        panes.setChildrenCollapsible(False)
        panes.addWidget(source_pane)
        panes.addWidget(deck_pane)
        panes.setSizes([360, 360])

        self._groups = QComboBox()
        self._groups.setAccessibleName("Saved groups")
        self._groups.setPlaceholderText("Choose a group")
        self._groups.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._groups.setMinimumContentsLength(16)
        self._groups.activated.connect(self._load_group)
        groups_label = QLabel("Saved &groups")
        groups_label.setBuddy(self._groups)
        self._manage_groups = QPushButton("Manage saved groups")
        self._manage_groups.setAutoDefault(False)
        menu = QMenu(self._manage_groups)
        menu.addAction("Save as new group…", self._save_group_as_new)
        self._update_group_action = menu.addAction("Update group", self._update_group)
        self._rename_group_action = menu.addAction("Rename group…", self._rename_group)
        self._delete_group_action = menu.addAction("Delete group…", self._delete_group)
        self._manage_groups.setMenu(menu)
        groups_row = QHBoxLayout()
        groups_row.addWidget(groups_label)
        groups_row.addWidget(self._groups, 1)
        groups_row.addWidget(self._manage_groups)

        self._group_error = QLabel()
        self._missing_members = QLabel()
        for label in (self._group_error, self._missing_members):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.hide()

        layout = QVBoxLayout(self)
        layout.addLayout(groups_row)
        layout.addWidget(self._group_error)
        layout.addWidget(self._missing_members)
        layout.addWidget(panes, 1)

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
        self._new_deck_name = QLineEdit()
        self._new_deck_name.setAccessibleName("New deck name")
        self._new_deck_name.setPlaceholderText("Name or :: path")
        deck_name_label = QLabel("New deck &name")
        deck_name_label.setBuddy(self._new_deck_name)
        self._new_deck_row = QWidget()
        deck_name_row = QHBoxLayout(self._new_deck_row)
        deck_name_row.setContentsMargins(0, 0, 0, 0)
        deck_name_row.addWidget(deck_name_label)
        deck_name_row.addWidget(self._new_deck_name, 1)

        self._name = QLineEdit()
        self._name.setAccessibleName("Preset name")
        name_label = QLabel("&Preset name")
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
        result_layout.addWidget(self._new_deck_row)
        result_layout.addLayout(name_row)
        self._result.hide()
        layout.addWidget(self._result)

        self._status = QLabel("Loading presets…")
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self._close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        self._close_button.setAutoDefault(False)
        self._fit_button = buttons.addButton("Fit FSRS", QDialogButtonBox.ButtonRole.ActionRole)
        self._fit_button.setAutoDefault(False)
        self._fit_button.clicked.connect(self._start_fit)
        self._visualize_button = buttons.addButton(
            "Visualize FSRS Schedule", QDialogButtonBox.ButtonRole.ActionRole,
        )
        self._visualize_button.setAutoDefault(False)
        self._visualize_button.clicked.connect(self._visualize_fit)
        self._cancel_button = buttons.addButton("Cancel Fit", QDialogButtonBox.ButtonRole.ActionRole)
        self._cancel_button.setAutoDefault(False)
        self._cancel_button.clicked.connect(self._cancel_fit)
        layout.addWidget(buttons)

        self._search.textChanged.connect(self._filter_presets)
        self._select_all.clicked.connect(
            lambda: self._set_visible_preset_checks(Qt.CheckState.Checked)
        )
        self._deselect_all.clicked.connect(
            lambda: self._set_visible_preset_checks(Qt.CheckState.Unchecked)
        )
        self._presets.itemChanged.connect(self._update_contributions)
        self._name.textChanged.connect(self._preset_name_changed)
        self._new_deck_name.textChanged.connect(self._update_controls)
        self._target.currentIndexChanged.connect(self._update_controls)
        try:
            self._saved_groups = read_groups(self._group_path)
        except (OSError, ValueError) as error:
            self._show_group_error(f"Unable to load saved groups. {error}")
        self._set_group_choices()
        self._update_contributions()

    @staticmethod
    def _list_label(view: QListWidget, name: str) -> QLabel:
        label = QLabel(name)
        label.setBuddy(view)
        view.setAccessibleName(name)
        return label

    def refresh(self) -> None:
        col = self._col
        if col is None or not self._is_open():
            return
        if self._loading_inventory:
            self._inventory_refresh_pending = True
            return

        self._loading_inventory = True
        self._update_controls()

        def load(active_col: Collection | None) -> Inventory:
            if active_col is not col or self._col is not col or col.db is None:
                raise RuntimeError("The collection is unavailable.")
            return read_inventory(col)

        def finished(inventory: Inventory | None, error: Exception | None = None) -> None:
            if not self._is_open():
                return
            self._loading_inventory = False
            if self._inventory_refresh_pending:
                self._inventory_refresh_pending = False
                self.refresh()
                return
            if inventory is None:
                self._group_to_load = None
                self._groups.setCurrentIndex(self._groups.findText(self._active_group or ""))
                self._inventory_error = True
                self._status.setText(f"Unable to load presets. {error}")
                self._update_controls()
                return
            if self._status.text() == "Loading presets…" or self._inventory_error:
                self._status.clear()
                if self._draft is not None:
                    self._show_fit_status(self._draft)
            self._inventory_error = False
            self._set_inventory(inventory)

        QueryOp(parent=self, op=load, success=finished).failure(
            lambda error: finished(None, error)
        ).run_in_background()

    def _set_inventory(self, inventory: Inventory) -> None:
        self._source_decks = inventory.source_decks
        self._deck_paths.clear()
        for deck in self._source_decks:
            self._deck_paths.setdefault(deck.path.casefold(), {})[deck.id] = deck.path
        self._target_refresh_pending = False
        checked = self._checked_presets()
        names = {preset.id: preset.name for preset in inventory.presets}
        self._preset_names = frozenset(preset_name_key(name) for name in names.values())
        self._remember_preset_names(names)
        if self._group_to_load is not None:
            # Apply the group to refreshed rows before comparing it with the draft.
            self._active_group = self._group_to_load
            self._group_to_load = None
            assert self._saved_groups is not None
            checked = frozenset(self._saved_groups[self._active_group])
            with QSignalBlocker(self._search):
                self._search.clear()
        with QSignalBlocker(self._presets):
            self._presets.clear()
            for preset_id, label in _preset_choices(inventory.presets):
                item = QListWidgetItem(label)
                item.setData(SOURCE_ID, preset_id)
                item.setData(PRESET_NAME, names[preset_id])
                item.setCheckState(
                    Qt.CheckState.Checked if preset_id in checked else Qt.CheckState.Unchecked
                )
                self._presets.addItem(item)
        self._filter_presets()
        self._show_missing_members()
        self._update_contributions()

    def _preset_items(self) -> Iterator[QListWidgetItem]:
        return (self._presets.item(row) for row in range(self._presets.count()))

    def _checked_presets(self) -> frozenset[DeckConfigId]:
        return frozenset(self._checked_members())

    def _set_group_choices(self) -> None:
        self._groups.clear()
        self._groups.addItems(sorted(self._saved_groups or {}, key=str.casefold))
        self._groups.setCurrentIndex(self._groups.findText(self._active_group or ""))

    def _load_group(self, index: int) -> None:
        if index < 0 or not self._groups.isEnabled() or not self._is_open():
            return
        self._group_to_load = self._groups.itemText(index)
        self.refresh()

    def _checked_members(self) -> dict[DeckConfigId, str]:
        return {
            item.data(SOURCE_ID): item.data(PRESET_NAME) for item in self._preset_items()
            if item.checkState() == Qt.CheckState.Checked
        }

    def _prompt_group_name(self, title: str, current: str | None = None) -> str | None:
        name, accepted = QInputDialog.getText(self, title, "Group name", text=current or "")
        if not accepted or not self._is_open():
            return None
        name = name.strip()
        if not name:
            self._show_group_error("Enter a group name.")
            return None
        if any(
            other != current and other.casefold() == name.casefold()
            for other in self._saved_groups or {}
        ):
            self._show_group_error("A saved group already uses that name.")
            return None
        return name

    def _save_group_as_new(self) -> None:
        name = self._prompt_group_name("Save as new group")
        if name is not None:
            groups = {**(self._saved_groups or {}), name: self._checked_members()}
            self._commit_groups(groups, name)

    def _update_group(self) -> None:
        if self._active_group is None or self._saved_groups is None:
            return
        groups = {**self._saved_groups, self._active_group: self._checked_members()}
        self._commit_groups(groups, self._active_group)

    def _rename_group(self) -> None:
        if self._active_group is None or self._saved_groups is None:
            return
        name = self._prompt_group_name("Rename group", self._active_group)
        if name is not None:
            groups = self._saved_groups.copy()
            groups[name] = groups.pop(self._active_group)
            self._commit_groups(groups, name)

    def _delete_group(self) -> None:
        if self._active_group is None or self._saved_groups is None:
            return
        prompt = QMessageBox(
            QMessageBox.Icon.Question, "Delete group", "",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self,
        )
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setText(f"Delete the saved group “{self._active_group}”?")
        prompt.setDefaultButton(QMessageBox.StandardButton.No)
        answer = prompt.exec()
        prompt.deleteLater()
        if answer == QMessageBox.StandardButton.Yes and self._is_open():
            groups = self._saved_groups.copy()
            del groups[self._active_group]
            self._commit_groups(groups, None)

    def _commit_groups(self, groups: SavedGroups, active: str | None) -> None:
        if not self._is_open() or not self._persist_groups(groups):
            return
        self._active_group = active
        self._set_group_choices()
        self._show_missing_members()
        self._update_controls()

    def _remember_preset_names(self, names: dict[DeckConfigId, str]) -> None:
        if not self._saved_groups:
            return
        # Keep the last observed name for IDs that are currently missing.
        updated = {
            group: {key: names.get(key, name) for key, name in members.items()}
            for group, members in self._saved_groups.items()
        }
        if updated != self._saved_groups:
            self._persist_groups(updated)

    def _persist_groups(self, groups: SavedGroups) -> bool:
        try:
            write_groups(self._group_path, groups)
        except OSError as error:
            self._show_group_error(f"Unable to save groups. {error}")
            return False
        self._saved_groups = groups
        self._show_group_error("")
        return True

    def _show_group_error(self, text: str) -> None:
        self._group_error.setText(text)
        self._group_error.setVisible(bool(text))

    def _show_missing_members(self) -> None:
        active = (self._saved_groups or {}).get(self._active_group or "", {})
        available = {item.data(SOURCE_ID) for item in self._preset_items()}
        missing = sorted(
            (name for key, name in active.items() if key not in available), key=str.casefold,
        )
        self._missing_members.setText("Missing presets: " + ", ".join(missing) if missing else "")
        self._missing_members.setVisible(bool(missing))

    def _filter_presets(self) -> None:
        query = self._search.text().strip().casefold()
        for item in self._preset_items():
            item.setHidden(query not in item.data(PRESET_NAME).casefold())
        self._update_controls()

    def _set_visible_preset_checks(self, state: Qt.CheckState) -> None:
        with QSignalBlocker(self._presets):
            for item in self._preset_items():
                if not item.isHidden():
                    item.setCheckState(state)
        self._update_contributions()

    def _update_contributions(self) -> None:
        self._scope = source_scope(self._source_decks, self._checked_presets())
        self._contributing.clear()
        for _, path in self._scope:
            item = QListWidgetItem(path)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self._contributing.addItem(item)
        self._empty.setVisible(not self._scope)
        if self._draft is not None and not self._matches(self._draft):
            self._discard_result()
            self._status.setText("The source decks changed. Review the current scope and fit it again.")
        if self._draft is not None:
            self._set_target_choices()
        self._update_controls()

    def _set_target_choices(self, *, reset: bool = False) -> None:
        previous = self._target.currentData()
        targets = available_targets(self._source_decks, self._scope)
        if reset or self._target.currentIndex() == 0:
            index = 0
        elif previous == CREATE_NEW_DECK:
            index = 1
        else:
            index = next((row for row, deck in enumerate(targets, 2) if deck == previous), -1)
        # A deck can have the same name as a built-in target choice.
        built_in = {LEAVE_UNASSIGNED.casefold(), CREATE_NEW_DECK.casefold()}
        prefix = "Deck — " if any(deck.path.casefold() in built_in for deck in targets) else ""
        with QSignalBlocker(self._target):
            self._target.clear()
            self._target.addItem(LEAVE_UNASSIGNED)
            self._target.addItem(CREATE_NEW_DECK, CREATE_NEW_DECK)
            for deck in targets:
                self._target.addItem(prefix + deck.path, deck)
            self._target.setCurrentIndex(index)

    def _matches(self, draft: SourceFit) -> bool:
        return draft.scope == self._scope and draft.preset_ids == self._checked_presets()

    def _discard_result(self) -> None:
        self._draft = None
        self._result.hide()

    def _preset_name_changed(self, name: str) -> None:
        self._automatic_name = not name.strip()
        self._update_controls()

    def _new_deck_preset_name(self, deck_name: str) -> str:
        parts = new_deck_name_parts(deck_name)
        col = self._col
        for index in range(len(parts) - 1, 0, -1):
            parent = "::".join(parts[:index])
            matches = self._deck_paths.get(parent.casefold())
            if not matches:
                continue
            if parent in matches.values():
                break
            if parent.isascii():
                canonical = next((path for path in matches.values() if path.isascii()), None)
            else:
                canonical = None
            # The collection's Unicode collation can distinguish some Python case-fold matches.
            if (
                canonical is None and col is not None and col.db is not None and self._is_open()
                and not (self._loading_inventory or self._fitting or self._saving)
            ):
                deck_id = col.decks.id_for_name(parent)
                if deck_id is not None:
                    canonical = matches.get(deck_id)
            if canonical is not None:
                return "::".join([canonical, *parts[index:]])
        return "::".join(parts)

    def _existing_deck_preset_name(self, path: str) -> str:
        name = path
        index = 1
        while preset_name_key(name) in self._preset_names:
            suffix = "new" if index == 1 else f"new {index}"
            name = f"{path} ({suffix})"
            index += 1
        return name

    def _update_controls(self) -> None:
        busy = self._fitting or self._saving or self._group_to_load is not None
        manage_groups = (
            not busy and not self._loading_inventory and not self._inventory_error
            and self._saved_groups is not None and bool(self._presets.count())
        )
        self._groups.setEnabled(manage_groups and self._groups.count() > 0)
        self._manage_groups.setEnabled(manage_groups)
        has_group = manage_groups and self._active_group is not None
        for action in (self._update_group_action, self._rename_group_action, self._delete_group_action):
            action.setEnabled(has_group)
        self._presets.setEnabled(not busy)
        self._search.setEnabled(self._group_to_load is None)
        any_visible = any(not item.isHidden() for item in self._preset_items())
        for button in (self._select_all, self._deselect_all):
            button.setEnabled(not busy and any_visible)
        self._no_matches.setVisible(not any_visible)
        self._fit_button.setEnabled(not busy and not self._inventory_error and bool(self._scope))
        self._visualize_button.setEnabled(
            not busy and not self._loading_inventory and not self._inventory_error
            and self._draft is not None
        )
        self._cancel_button.setVisible(self._fitting)
        self._cancel_button.setEnabled(not self._fit_cancelled)
        self._close_button.setEnabled(not self._saving)
        self._name.setEnabled(not self._saving)
        self._new_deck_name.setEnabled(not self._saving)
        self._target.setEnabled(not busy and not self._target_refresh_pending)
        target_chosen = self._target.currentIndex() >= 0
        target = self._target.currentData()
        creating_deck = target == CREATE_NEW_DECK
        self._new_deck_row.setVisible(creating_deck)
        deck_name = self._new_deck_name.text().strip()
        if self._automatic_name and not self._saving:
            suggested = ""
            if self._draft is not None:
                if isinstance(target, SourceDeck):
                    suggested = self._existing_deck_preset_name(target.path)
                    # Qt counts UTF-16 units and silently truncates long text.
                    if len(suggested.encode("utf-16-le")) // 2 > self._name.maxLength():
                        self._name.setMaxLength(2**31 - 1)
                elif creating_deck:
                    suggested = self._new_deck_preset_name(deck_name)
            if self._name.text() != suggested:
                with QSignalBlocker(self._name):
                    self._name.setText(suggested)
        self._target_notice.setVisible(self._draft is not None and not target_chosen)
        self._save_button.setEnabled(
            not busy and not self._inventory_error and self._draft is not None
            and bool(self._name.text().strip())
            and target_chosen and not self._target_refresh_pending
            and (not creating_deck or bool(deck_name))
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
        preset_ids = self._checked_presets()
        scope = self._scope

        def run(active_col: Collection | None) -> SourceFit:
            if not self._fit_cancelled and active_col is col and self._col is col and col.db is not None:
                return fit_sources(col, preset_ids, scope)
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

    def _visualize_fit(self) -> None:
        draft = self._draft
        if draft is None or not self._is_open() or not self._visualize_button.isEnabled():
            return
        query = urlencode({
            "a": "fsrs-6",
            "w": ",".join(str(value) for value in draft.parameters),
            "m": draft.defaults.desired_retention,
        })
        openLink(f"{FSRS_VISUALIZER_URL}?{query}")

    def _save_fit(self) -> None:
        col, draft = self._col, self._draft
        if col is None or draft is None or not self._is_open() or not self._save_button.isEnabled():
            return
        name: str | None = self._name.text()
        target = self._target.currentData()
        automatic_existing_name = self._automatic_name and isinstance(target, SourceDeck)
        new_deck_name = None
        if target == CREATE_NEW_DECK:
            target = None
            new_deck_name = self._new_deck_name.text()
            if self._automatic_name:
                name = None
        self._saving = True
        self._status.setText("Saving preset…")
        self._update_controls()

        def run(active_col: Collection | None) -> SavedSourceFit:
            if active_col is not col or self._col is not col or col.db is None:
                raise RuntimeError("The collection is unavailable.")
            return save_source_fit_with_name(
                col, draft, name, target=target, new_deck_name=new_deck_name,
                automatic_existing_name=automatic_existing_name,
            )

        def saved(result: SavedSourceFit) -> None:
            if self._is_open():
                self._saving = False
                self._discard_result()
                self._name.clear()
                self._new_deck_name.clear()
                message = f"Created preset “{result.name}”"
                if target is not None:
                    message += f" and assigned it to “{target.path}”"
                elif new_deck_name is not None:
                    message += " and assigned it to the new deck"
                self._status.setText(message + ".")
                self._update_controls()

        def failed(error: Exception) -> None:
            if self._is_open():
                self._saving = False
                if isinstance(error, StaleTargetDeck):
                    self._target_refresh_pending = True
                    self._target.setCurrentIndex(-1)
                    self._show_fit_status(draft)
                    self.refresh()
                else:
                    message = str(error)
                    if isinstance(error, StaleSourceScope):
                        self._discard_result()
                    if isinstance(error, DuplicatePresetName) and target is not None:
                        self._preset_names = error.existing_names
                        if automatic_existing_name:
                            message += " Review the new suggestion and save again."
                    self._status.setText(message)
                self._update_controls()

        CollectionOp(parent=self, op=run).success(saved).failure(failed).run_in_background(
            initiator=self,
        )
