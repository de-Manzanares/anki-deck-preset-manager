"""Native Qt inventory for the current Anki profile."""

from __future__ import annotations

from math import ceil
from time import time
from typing import TYPE_CHECKING

from anki.decks import DEFAULT_DECK_CONF_ID
from aqt import gui_hooks
from aqt.deckoptions import DeckOptionsDialog
from aqt.operations import CollectionOp, QueryOp
from aqt.qt import (
    QAbstractItemView,
    QAction,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QKeySequence,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMenuBar,
    QPalette,
    QPushButton,
    QShortcut,
    QSignalBlocker,
    QSplitter,
    QStackedWidget,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QTimer,
    QTreeWidget,
    QTreeWidgetItem,
    Qt,
    QVBoxLayout,
    QWidget,
)

from .forecast_dialog import TITLE as FORECAST_TITLE, ForecastDialog
from .inventory import AssignedDeck, Inventory, Limit, Preset, read_inventory
from .move import (
    MOVE_TITLE,
    MoveChoice,
    MovePreview,
    MoveResult,
    StaleMove,
    move_to_top_level,
    read_move_preview,
)
from .new_card_rates import (
    RateScope,
    StaleDeckRate,
    StaleZeroPreview,
    ZeroPreview,
    edit_deck_rate,
    read_zero_preview,
    zero_new_card_rates,
)
from .new_card_timeline_dialog import TITLE as TIMELINE_TITLE, NewCardTimelineDialog
from .rate_widgets import ZERO_TITLE, DeckRateEditor, ZeroRatePreview
from .removal import (
    RemovalPreview,
    StaleRemoval,
    read_removal_preview,
    remove_unused_presets,
    unused_presets,
)

from .rename import RenameChoice, RenamePreview, StaleRename, read_rename_preview, rename_presets

if TYPE_CHECKING:
    from anki.collection import Collection, OpChanges
    from anki.decks import DeckConfigId
    from aqt.main import AnkiQt
    from aqt.qt import QModelIndex, QPoint, QSize


TITLE = "Deck Preset Manager"
RENAME_TITLE = "Rename Presets from Deck Names"
NO_ELIGIBLE_RENAMES = "No presets are eligible to rename."
DECK_LAYOUT = "deck_layout"
DECK_ROLE = Qt.ItemDataRole.UserRole
MOVE_DECK_ROLE = DECK_ROLE + 1
NEW_RATE_COLUMN = 1


class _DeckTreeDelegate(QStyledItemDelegate):
    def __init__(self, tree: QTreeWidget, flat_table: QTableWidget) -> None:
        super().__init__(tree)
        self._flat_table = flat_table
        self._minimum_height = 0

    def update_minimum_height(self) -> None:
        table = self._flat_table
        # The hidden vertical header also participates in resizeRowsToContents().
        # Give it a section to measure when the dialog opens directly in Nested.
        was_empty = table.rowCount() == 0
        with QSignalBlocker(table):
            if was_empty:
                table.setRowCount(1)
            self._minimum_height = table.verticalHeader().sectionSizeHint(0)
            if was_empty:
                table.setRowCount(0)

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        size = super().sizeHint(option, index)
        # The flat table adds a pixel for its grid line to the content height.
        content_height = size.height() + int(self._flat_table.showGrid())
        size.setHeight(max(content_height, self._minimum_height))
        return size


class _RemovalPreview(QDialog):
    def __init__(
        self,
        parent: QWidget,
        snapshot: RemovalPreview,
        previous: dict[DeckConfigId, str] | None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Remove Unused Presets")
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


class _MovePreview(QDialog):
    def __init__(
        self,
        parent: QWidget,
        snapshot: MovePreview,
        previous: MoveChoice | None,
        notice: str,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(MOVE_TITLE)
        self.resize(760, 390)
        self.snapshot = snapshot
        choice = previous or snapshot.default_choice
        layout = QVBoxLayout(self)
        intro = QLabel(
            f"Anki will copy “{snapshot.source.name}”, fit FSRS using review history from "
            "this branch’s unsuspended cards, and assign the new preset to all decks listed below."
        )
        if snapshot.source.config.param_search:
            intro.setText(
                intro.text() + " The new preset will use Anki’s default optimizer search. "
                "The source preset keeps its custom search."
            )
        intro.setTextFormat(Qt.TextFormat.PlainText)
        intro.setWordWrap(True)
        layout.addWidget(intro)
        if notice:
            changed = QLabel(notice)
            changed.setTextFormat(Qt.TextFormat.PlainText)
            changed.setWordWrap(True)
            layout.addWidget(changed)

        self._deck_name = QLineEdit(choice.deck_name)
        self._deck_name.setAccessibleName("New top-level deck name")
        self._preset_name = QLineEdit(choice.preset_name)
        self._preset_name.setAccessibleName("New preset name")
        names = QFormLayout()
        names.addRow("New top-level &deck name", self._deck_name)
        names.addRow("New &preset name", self._preset_name)
        layout.addLayout(names)

        self._paths = _table("Decks in the branch", ("Current path", "Proposed path", "Preset change"))
        header = self._paths.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self._paths.setRowCount(len(snapshot.decks))
        for row, deck in enumerate(snapshot.decks):
            old_path = QTableWidgetItem(deck.path)
            old_path.setToolTip(deck.path)
            self._paths.setItem(row, 0, old_path)
            self._paths.setItem(row, 1, QTableWidgetItem())
            change = f"Switches from {deck.preset_name}" if deck.preset_id != snapshot.source.id else ""
            self._paths.setItem(row, 2, QTableWidgetItem(change))
        layout.addWidget(self._paths, 1)

        self._problem = QLabel()
        self._problem.setTextFormat(Qt.TextFormat.PlainText)
        self._problem.setWordWrap(True)
        layout.addWidget(self._problem)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self._submit = buttons.addButton(MOVE_TITLE, QDialogButtonBox.ButtonRole.AcceptRole)
        self._submit.setAutoDefault(False)
        self._submit.clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        layout.addWidget(buttons)
        self._deck_name.textChanged.connect(self._update_paths)
        self._preset_name.textChanged.connect(self._update_paths)
        self._update_paths()

    def choice(self) -> MoveChoice:
        return MoveChoice(self._deck_name.text(), self._preset_name.text())

    def _update_paths(self) -> None:
        choice = self.choice()
        for row, path in enumerate(self.snapshot.proposed_paths(choice)):
            item = self._paths.item(row, 1)
            item.setText(path)
            item.setToolTip(path)
        problem = ""
        try:
            self.snapshot.choice(choice)
        except ValueError as error:
            problem = str(error)
        self._problem.setText(problem)
        self._submit.setEnabled(not problem)


class _RenamePreview(QDialog):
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

        table = _table("Preset rename preview", ("Current name", "Source deck", "Proposed name", "Rename"))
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
            self._dialog.refresh_study_estimates()

    def _operation_executed(self, changes: OpChanges, initiator: object | None) -> None:
        if self._profile_active and self._dialog is not None:
            if changes.deck or changes.deck_config:
                self._dialog.collection_changed(initiator)
            if changes.deck or changes.deck_config or changes.card or changes.config:
                self._dialog.refresh_study_estimates()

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
        self._study_day = 0
        self._unused_presets: tuple[Preset, ...] = ()
        self._visible_presets: list[Preset] = []
        self._visible_decks: tuple[AssignedDeck, ...] = ()
        config = mw.addonManager.getConfig(__name__) or {}
        self._nested = config.get(DECK_LAYOUT) != "flat"
        self._sort_column = 0
        self._ascending = True
        self._native_options: DeckOptionsDialog | None = None
        self._forecast: ForecastDialog | None = None
        self._timeline: NewCardTimelineDialog | None = None
        self._forecast_saved_rates = False
        self._rate_editor: DeckRateEditor | None = None
        self._rate_item: QTableWidgetItem | QTreeWidgetItem | None = None
        self._saving_rate = False
        self._zero_preview: ZeroRatePreview | None = None
        self._zeroing = False
        self._removal_preview: _RemovalPreview | None = None
        self._removing = False
        self._rename_preview: _RenamePreview | None = None
        self._renaming = False
        self._move_preview: _MovePreview | None = None
        self._moving = False
        self._select_after_move: DeckConfigId | None = None
        self._tool_feedback = ""
        self._rollover = QTimer(self)
        self._rollover.setSingleShot(True)
        self._rollover.setTimerType(Qt.TimerType.PreciseTimer)
        self._rollover.timeout.connect(self.refresh)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(TITLE)
        self.resize(1000, 450)

        menu = QMenuBar(self)
        menu.setNativeMenuBar(False)
        view = menu.addMenu("View")
        view.addAction("Settings…", self._open_settings)
        tools = menu.addMenu("Tools")
        self._remove_unused = tools.addAction("Remove Unused Presets…", self._preview_unused)
        self._remove_unused.setEnabled(False)
        self._rename_presets = tools.addAction(f"{RENAME_TITLE}…", self._preview_rename)
        self._rename_presets.setEnabled(False)
        self._zero_rates = tools.addAction(f"{ZERO_TITLE}…", self._preview_zero_rates)
        self._zero_rates.setEnabled(False)
        tools.addAction(f"{FORECAST_TITLE}…", self._open_forecast)
        tools.addAction(f"{TIMELINE_TITLE}…", self._open_timeline)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Preset name or deck path")
        search_label = QLabel("&Search")
        search_label.setBuddy(self._search)
        search_row = QHBoxLayout()
        search_row.addWidget(search_label)
        search_row.addWidget(self._search, 1)

        self._preset_table = _table("Presets", ("Preset", "Decks"))
        preset_header = self._preset_table.horizontalHeader()
        preset_header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        preset_header.setSectionsClickable(True)
        preset_header.setSortIndicatorShown(True)
        preset_header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        preset_header.sectionClicked.connect(self._sort)
        self._preset_table.itemSelectionChanged.connect(self._show_details)
        self._search.textChanged.connect(self._show_presets)

        deck_headers = ("Deck path", "New cards per day", "Maximum reviews per day")
        self._deck_table = _table("Assigned decks", deck_headers)
        self._deck_table.itemSelectionChanged.connect(self._update_options_button)
        self._deck_table.cellDoubleClicked.connect(self._open_clicked_deck_options)

        self._deck_tree = QTreeWidget()
        self._deck_tree.setAccessibleName("Assigned decks")
        self._deck_tree.setHeaderLabels(("Deck", *deck_headers[1:]))
        self._deck_tree.header().setStretchLastSection(False)
        self._deck_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._deck_tree.setWordWrap(True)
        self._deck_tree_delegate = _DeckTreeDelegate(self._deck_tree, self._deck_table)
        self._deck_tree.setItemDelegate(self._deck_tree_delegate)
        self._deck_tree.itemSelectionChanged.connect(self._update_options_button)
        self._deck_tree.itemDoubleClicked.connect(self._open_clicked_tree_options)
        for deck_view, header in (
            (self._deck_table, self._deck_table.horizontalHeader()),
            (self._deck_tree, self._deck_tree.header()),
        ):
            deck_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            deck_view.customContextMenuRequested.connect(
                lambda point, view=deck_view: self._show_move_context_menu(view, point)
            )
            for column in (1, 2):
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
            deck_view.setColumnHidden(2, True)
            shortcut = QShortcut(QKeySequence(Qt.Key.Key_F2), deck_view)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(self._edit_selected_deck_rate)

        self._deck_views = QStackedWidget()
        self._deck_views.addWidget(self._deck_table)
        self._deck_views.addWidget(self._deck_tree)
        self._deck_views.hide()
        self._deck_status = QLabel()
        self._deck_status.setWordWrap(True)
        self._deck_status.setTextFormat(Qt.TextFormat.PlainText)
        self._rate_affected = QListWidget()
        self._rate_affected.setAccessibleName("Decks using this preset")
        self._rate_affected.setMaximumHeight(100)
        self._rate_affected.hide()
        self._open_options = QPushButton("Open Deck Options")
        self._open_options.setEnabled(False)
        self._open_options.hide()
        self._open_options.clicked.connect(lambda: self._open_deck_options(self._selected_deck()))
        self._move_deck = QPushButton(f"{MOVE_TITLE}…")
        self._move_deck.setEnabled(False)
        self._move_deck.hide()
        self._move_deck.clicked.connect(lambda: self._preview_move(self._selected_move_deck()))
        details = QWidget()
        detail_layout = QVBoxLayout(details)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.addWidget(self._deck_views)
        detail_controls = QHBoxLayout()
        detail_controls.addWidget(self._deck_status, 1)
        detail_controls.addWidget(self._open_options)
        detail_controls.addWidget(self._move_deck)
        detail_layout.addLayout(detail_controls)
        detail_layout.addWidget(self._rate_affected)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self._preset_table)
        split.addWidget(details)
        split.setSizes([280, 720])

        self._status = QLabel()
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setMenuBar(menu)
        layout.addLayout(search_row)
        layout.addWidget(split, 1)
        layout.addWidget(self._status)
        layout.addWidget(buttons)
        self.finished.connect(self._on_finished)

    def _open_forecast(self) -> None:
        col = self._col
        if col is None or self._mw.col is not col:
            return
        if self._forecast is None:
            self._forecast = ForecastDialog(
                self, self._mw, col, saved_rates=self._forecast_saved_rates,
            )
            self._forecast.finished.connect(self._forecast_closed)
        self._forecast.show()
        self._forecast.raise_()
        self._forecast.activateWindow()

    def _forecast_closed(self) -> None:
        self._forecast = None

    def _open_timeline(self) -> None:
        col = self._col
        if col is None or self._mw.col is not col:
            return
        if self._timeline is None:
            self._timeline = NewCardTimelineDialog(self, self._mw, col)
            self._timeline.finished.connect(self._timeline_closed)
        self._timeline.show()
        self._timeline.raise_()
        self._timeline.activateWindow()

    def _timeline_closed(self) -> None:
        self._timeline = None

    def refresh_forecast(self) -> None:
        if self._forecast is not None:
            self._forecast.refresh()

    def refresh_study_estimates(self) -> None:
        self.refresh_forecast()
        if self._timeline is not None:
            self._timeline.refresh()

    def _saved_rates_changed(self, feedback: str) -> None:
        self._tool_feedback = feedback
        self._forecast_saved_rates = True
        if self._forecast is not None:
            self._forecast.show_saved_rates()
        self.request_refresh()

    def _open_settings(self) -> None:
        settings = QDialog(self)
        settings.setWindowTitle("Settings")
        settings.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        choices = QComboBox()
        choices.addItem("Flat", "flat")
        choices.addItem("Nested", "nested")
        choices.setCurrentIndex(int(self._nested))
        choices.currentIndexChanged.connect(
            lambda: self._set_deck_layout(choices.currentData())
        )
        label = QLabel("&Deck layout")
        label.setBuddy(choices)
        row = QHBoxLayout()
        row.addWidget(label)
        row.addWidget(choices, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(settings.close)
        layout = QVBoxLayout(settings)
        layout.addLayout(row)
        layout.addWidget(buttons)
        settings.open()

    def _set_deck_layout(self, layout: str) -> None:
        addons = self._mw.addonManager
        config = addons.getConfig(__name__) or {}
        config[DECK_LAYOUT] = layout
        addons.writeConfig(__name__, config)
        self._nested = layout == "nested"
        self._show_details()

    def _on_finished(self) -> None:
        self._closed = True
        self._col = None
        self._refresh_timer.stop()
        self._refresh_pending = False
        self._rollover.stop()
        self._presets = ()
        self._unused_presets = ()
        self._visible_presets.clear()
        self._visible_decks = ()
        if self._forecast is not None:
            self._forecast.close()
        if self._timeline is not None:
            self._timeline.close()
        if self._zero_preview is not None:
            self._zero_preview.reject()
        if self._removal_preview is not None:
            self._removal_preview.reject()
        if self._rename_preview is not None:
            self._rename_preview.reject()
        if self._move_preview is not None:
            self._move_preview.reject()
        if self._native_options is not None:
            self._native_options.require_close()

    def collection_changed(self, initiator: object | None) -> None:
        if initiator is not self:
            self._tool_feedback = ""
        self.request_refresh()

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
        self._update_tool_actions()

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
        self._unused_presets = ()
        self._show_presets()
        self._update_tool_actions()
        self._status.setText("Unable to load deck presets.")
        self._status.setToolTip(str(error))

    def _show_inventory(self, inventory: Inventory | None) -> None:
        if inventory is None:
            self._show_error(RuntimeError("The collection is unavailable."))
            return
        if not self._accept_refresh_result():
            return
        self._presets = inventory.presets
        self._study_day = inventory.study_day
        self._unused_presets = unused_presets(inventory.presets)
        preferred = self._select_after_move
        self._select_after_move = None
        if preferred is not None:
            moved_preset = next((preset for preset in self._presets if preset.id == preferred), None)
            query = self._search.text().strip().casefold()
            if moved_preset is not None and not _matches_preset(moved_preset, query):
                with QSignalBlocker(self._search):
                    self._search.clear()
        self._show_presets(preferred=preferred)
        self._update_tool_actions()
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

    def _show_presets(self, *, preferred: DeckConfigId | None = None) -> None:
        if self._closed:
            return
        selected = self._selected_preset()
        selected_id = preferred if preferred is not None else (selected.id if selected else None)
        query = self._search.text().strip().casefold()
        visible = [preset for preset in self._presets if _matches_preset(preset, query)]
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
                    (row for row, preset in enumerate(visible) if preset.id == selected_id),
                    0,
                )
                table.selectRow(row)
        self._show_details()
        if not self._loading:
            self._status.setText(
                self._tool_feedback
                or ("" if visible else "No presets match your search.")
            )

    def _update_tool_actions(self) -> None:
        ready = (
            not self._loading and not self._removing and not self._renaming
            and not self._moving and self._move_preview is None
            and self._removal_preview is None and self._rename_preview is None
            and self._rate_editor is None and not self._saving_rate
            and self._zero_preview is None and not self._zeroing
        )
        self._zero_rates.setEnabled(ready and bool(self._presets) and self._native_options is None)
        self._remove_unused.setEnabled(ready and bool(self._unused_presets))
        self._rename_presets.setEnabled(ready and any(
            preset.decks and preset.id != DEFAULT_DECK_CONF_ID for preset in self._presets
        ))
        self._update_options_button()

    def _preview_move(self, target: AssignedDeck | None) -> None:
        col = self._col
        if col is None or target is None or not self._can_move(target):
            return
        self._tool_feedback = ""
        self._moving = True
        self._update_tool_actions()

        def load(active_col: Collection | None) -> MovePreview:
            if self._closed or active_col is not col or col.db is None:
                raise RuntimeError("The collection is unavailable.")
            return read_move_preview(col, target.id)

        def loaded(snapshot: MovePreview) -> None:
            if self._col is col and self._mw.col is col:
                self._moving = False
                self._show_move_preview(snapshot)

        def failed(error: Exception) -> None:
            if self._col is col and self._mw.col is col:
                self._moving = False
                self._tool_feedback = str(error)
                self.refresh()

        QueryOp(parent=self, op=load, success=loaded).failure(failed).run_in_background()

    def _show_move_preview(
        self, snapshot: MovePreview, previous: MoveChoice | None = None, notice: str = "",
    ) -> None:
        preview = _MovePreview(self, snapshot, previous, notice)
        self._move_preview = preview
        self._update_tool_actions()
        preview.finished.connect(lambda result: self._finish_move_preview(preview, result))
        preview.open()

    def _finish_move_preview(self, preview: _MovePreview, result: int) -> None:
        self._move_preview = None
        col = self._col
        if col is None or self._mw.col is not col:
            return
        if result != QDialog.DialogCode.Accepted:
            self._update_tool_actions()
            return
        snapshot = preview.snapshot
        choice = preview.choice()
        self._moving = True
        self._update_tool_actions()

        def perform(active_col: Collection | None) -> MoveResult:
            if self._closed or active_col is not col or col.db is None:
                raise RuntimeError("The collection is unavailable.")
            return move_to_top_level(col, snapshot, choice)

        def succeeded(result: MoveResult) -> None:
            if self._col is col and self._mw.col is col:
                self._moving = False
                self._select_after_move = result.preset_id
                path = snapshot.choice(choice).deck_name
                fit = (
                    "FSRS saved new weights for this branch." if result.weights_changed
                    else "FSRS retained the current weights for this branch."
                )
                self._tool_feedback = f"Moved “{path}” to the top level. {fit}"
                self.request_refresh()

        def failed(error: Exception) -> None:
            if self._col is not col or self._mw.col is not col:
                return
            self._moving = False
            if isinstance(error, StaleMove) and error.preview is not None:
                self._show_move_preview(error.preview, choice, str(error))
            else:
                self._tool_feedback = str(error)
                self.refresh()
            self._mw.update_undo_actions()

        CollectionOp(parent=self, op=perform).success(succeeded).failure(failed).run_in_background(
            initiator=self,
        )

    def _preview_zero_rates(self) -> None:
        col = self._col
        if col is None or not self._zero_rates.isEnabled():
            return
        self._tool_feedback = ""
        self._zeroing = True
        self._update_tool_actions()
        self._update_options_button()

        def load(active_col: Collection | None) -> ZeroPreview | None:
            if not self._closed and active_col is col and col.db is not None:
                return read_zero_preview(col)
            return None

        def loaded(snapshot: ZeroPreview | None) -> None:
            if self._col is not col or self._mw.col is not col:
                return
            self._zeroing = False
            if snapshot is not None:
                self._show_zero_preview(snapshot)

        QueryOp(parent=self, op=load, success=loaded).failure(self._report_zero_error).run_in_background()

    def _show_zero_preview(self, snapshot: ZeroPreview, *, stale: bool = False) -> None:
        preview = ZeroRatePreview(self, snapshot, stale=stale)
        self._zero_preview = preview
        self._update_tool_actions()
        preview.finished.connect(lambda result: self._finish_zero_preview(preview, result))
        preview.open()

    def _finish_zero_preview(self, preview: ZeroRatePreview, result: int) -> None:
        self._zero_preview = None
        col = self._col
        if col is None or self._mw.col is not col:
            return
        snapshot = preview.snapshot
        if result != QDialog.DialogCode.Accepted or not snapshot.has_changes:
            self._update_tool_actions()
            self._update_options_button()
            return
        self._zeroing = True
        self._update_tool_actions()

        def perform(active_col: Collection | None) -> OpChanges:
            if self._closed or active_col is not col or col.db is None:
                raise RuntimeError("The collection is unavailable.")
            return zero_new_card_rates(col, snapshot)

        def succeeded(_changes: OpChanges) -> None:
            if self._col is col and self._mw.col is col:
                self._zeroing = False
                self._saved_rates_changed("Set new cards to zero for this profile.")

        CollectionOp(parent=self, op=perform).success(succeeded).failure(
            self._report_zero_error
        ).run_in_background(initiator=self)

    def _report_zero_error(self, error: Exception) -> None:
        if self._col is None or self._mw.col is not self._col:
            return
        self._zeroing = False
        if isinstance(error, StaleZeroPreview):
            self._show_zero_preview(error.preview, stale=True)
        else:
            self._mw.update_undo_actions()
            self._tool_feedback = f"Unable to set new cards to zero. {error}"
        self.request_refresh()

    def _preview_rename(self) -> None:
        col = self._col
        if col is None or not self._rename_presets.isEnabled():
            return
        self._tool_feedback = ""
        self._renaming = True
        self._update_tool_actions()

        def load(active_col: Collection | None) -> RenamePreview | None:
            if not self._closed and active_col is col and col.db is not None:
                return read_rename_preview(col)
            return None

        def loaded(snapshot: RenamePreview | None) -> None:
            if self._col is not col or self._mw.col is not col:
                return
            self._renaming = False
            if snapshot is not None and snapshot.rows:
                self._show_rename_preview(snapshot)
            else:
                self._tool_feedback = NO_ELIGIBLE_RENAMES
                self.refresh()

        def failed(error: Exception) -> None:
            if self._col is not col or self._mw.col is not col:
                return
            self._renaming = False
            self._tool_feedback = f"Unable to load the rename preview. {error}"
            self.refresh()

        QueryOp(parent=self, op=load, success=loaded).failure(failed).run_in_background()

    def _show_rename_preview(
        self,
        snapshot: RenamePreview,
        previous: dict[DeckConfigId, RenameChoice] | None = None,
        notice: str = "",
    ) -> None:
        preview = _RenamePreview(self, snapshot, previous, notice)
        self._rename_preview = preview
        self._update_tool_actions()
        preview.finished.connect(lambda result: self._finish_rename_preview(preview, result))
        preview.open()

    def _finish_rename_preview(self, preview: _RenamePreview, result: int) -> None:
        self._rename_preview = None
        col = self._col
        if col is None or self._mw.col is not col:
            return
        if result != QDialog.DialogCode.Accepted:
            self._update_tool_actions()
            return

        snapshot = preview.snapshot
        choices = preview.choices()
        proposed = snapshot.proposed_names(choices)
        if not proposed:
            self._update_tool_actions()
            return
        self._renaming = True
        self._update_tool_actions()

        def perform(active_col: Collection | None) -> OpChanges:
            if self._closed or active_col is not col or col.db is None:
                raise RuntimeError("The collection is unavailable.")
            return rename_presets(col, snapshot, choices)

        def succeeded(_changes: OpChanges) -> None:
            if self._col is not col or self._mw.col is not col:
                return
            self._renaming = False
            count = len(proposed)
            noun = "preset" if count == 1 else "presets"
            self._tool_feedback = f"Renamed {count} {noun}."
            self.request_refresh()

        def failed(error: Exception) -> None:
            if self._col is not col or self._mw.col is not col:
                return
            self._renaming = False
            if not isinstance(error, StaleRename):
                self._show_rename_preview(snapshot, choices, f"Unable to rename presets. {error}")
            elif error.preview.rows:
                old = {row.id: row for row in snapshot.rows}
                retained = {
                    row.id: choices[row.id] for row in error.preview.rows
                    if row.id in choices and old.get(row.id) == row
                }
                self._show_rename_preview(
                    error.preview, retained,
                    "Rename details changed. Review the updated preview and confirm again.",
                )
            else:
                self._tool_feedback = NO_ELIGIBLE_RENAMES
            self.refresh()

        CollectionOp(parent=self, op=perform).success(succeeded).failure(failed).run_in_background(
            initiator=self,
        )

    def _preview_unused(self) -> None:
        col = self._col
        if col is None or not self._remove_unused.isEnabled():
            return
        self._tool_feedback = ""
        self._removing = True
        self._update_tool_actions()

        def load(active_col: Collection | None) -> RemovalPreview | None:
            if not self._closed and active_col is col and col.db is not None:
                return read_removal_preview(col)
            return None

        def loaded(snapshot: RemovalPreview | None) -> None:
            if self._col is not col or self._mw.col is not col:
                return
            self._removing = False
            if snapshot is not None and snapshot.presets:
                self._show_removal_preview(snapshot)
            else:
                self.refresh()

        QueryOp(parent=self, op=load, success=loaded).failure(
            self._report_removal_error
        ).run_in_background()

    def _show_removal_preview(
        self,
        snapshot: RemovalPreview,
        previous: dict[DeckConfigId, str] | None = None,
    ) -> None:
        preview = _RemovalPreview(self, snapshot, previous)
        self._removal_preview = preview
        self._update_tool_actions()
        preview.finished.connect(lambda result: self._finish_removal_preview(preview, result))
        preview.open()

    def _finish_removal_preview(self, preview: _RemovalPreview, result: int) -> None:
        self._removal_preview = None
        col = self._col
        if col is None or self._mw.col is not col:
            return
        checked = preview.checked_presets() if result == QDialog.DialogCode.Accepted else {}
        if not checked:
            self._update_tool_actions()
            return

        confirmed_copy = preview.snapshot.weight_copy(checked)
        self._removing = True
        self._update_tool_actions()

        def perform(active_col: Collection | None) -> OpChanges:
            if self._closed or active_col is not col or col.db is None:
                raise RuntimeError("The collection is unavailable.")
            return remove_unused_presets(col, checked, confirmed_copy)

        def succeeded(_changes: OpChanges) -> None:
            if self._col is not col or self._mw.col is not col:
                return
            self._removing = False
            count = len(checked)
            noun = "preset" if count == 1 else "presets"
            self._tool_feedback = f"Removed {count} {noun}."
            self.request_refresh()

        def failed(error: Exception) -> None:
            if self._col is not col or self._mw.col is not col:
                return
            self._removing = False
            if isinstance(error, StaleRemoval):
                self._show_removal_preview(error.preview, checked)
                self.refresh()
            else:
                self._report_removal_error(error)

        CollectionOp(parent=self, op=perform).success(succeeded).failure(failed).run_in_background(
            initiator=self,
        )

    def _report_removal_error(self, error: Exception) -> None:
        if self._col is None or self._mw.col is not self._col:
            return
        self._removing = False
        self._tool_feedback = f"Unable to remove unused presets. {error}"
        self.refresh()

    def _selected_preset(self) -> Preset | None:
        selection = self._preset_table.selectedRanges()
        return self._visible_presets[selection[0].topRow()] if selection else None

    def _selected_deck(self) -> AssignedDeck | None:
        if self._deck_views.currentWidget() is self._deck_tree:
            selection = self._deck_tree.selectedItems()
            return selection[0].data(0, DECK_ROLE) if selection else None
        selection = self._deck_table.selectedRanges()
        return self._visible_decks[selection[0].topRow()] if selection else None

    def _selected_move_deck(self) -> AssignedDeck | None:
        if self._deck_views.currentWidget() is self._deck_tree:
            selection = self._deck_tree.selectedItems()
            return selection[0].data(0, MOVE_DECK_ROLE) if selection else None
        return self._selected_deck()

    def _can_move(self, deck: AssignedDeck | None) -> bool:
        return (
            deck is not None and "::" in deck.path
            and self._col is not None and self._mw.col is self._col
            and not (self._loading or self._moving or self._removing or self._renaming)
            and self._native_options is None and self._move_preview is None
            and self._removal_preview is None and self._rename_preview is None
            and self._rate_editor is None and not self._saving_rate
            and self._zero_preview is None and not self._zeroing
        )

    def _show_move_context_menu(self, view: QTreeWidget | QTableWidget, point: QPoint) -> None:
        if view is not self._deck_views.currentWidget() or (item := view.itemAt(point)) is None:
            return
        if isinstance(view, QTreeWidget):
            deck = item.data(0, MOVE_DECK_ROLE)
        else:
            deck = self._visible_decks[item.row()]
        if deck is None:
            return
        menu = QMenu(view)
        action = menu.addAction(self._move_deck.text(), lambda: self._preview_move(deck))
        action.setEnabled(self._can_move(deck))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(view.viewport().mapToGlobal(point))

    def _show_details(self) -> None:
        selected = self._selected_deck()
        selected_id = selected.id if selected else None
        preset = self._selected_preset()
        decks = preset.decks if preset is not None else ()
        view = self._deck_tree if self._nested else self._deck_table
        if self._rate_editor is not None:
            if decks == self._visible_decks and view is self._deck_views.currentWidget():
                return
            self._stop_deck_rate_edit()
            self._tool_feedback = "The deck list changed. Reopen the new-card limit to edit it."
        self._visible_decks = decks
        self._deck_views.setCurrentWidget(view)
        self._deck_views.setVisible(bool(self._visible_decks))
        with QSignalBlocker(view):
            if self._nested:
                self._show_nested_decks(selected_id)
            else:
                self._show_flat_decks(selected_id)
        self._deck_status.setText(
            "No decks use this preset." if preset is not None and not preset.decks else self._rate_hint()
        )
        self._update_options_button()

    def _show_flat_decks(self, selected_id: int | None) -> None:
        table = self._deck_table
        table.setRowCount(len(self._visible_decks))
        selected_row = 0
        for row, deck in enumerate(self._visible_decks):
            path = QTableWidgetItem(deck.path)
            path.setToolTip(deck.path)
            table.setItem(row, 0, path)
            for column, limit in enumerate(_deck_limits(deck), start=1):
                item = QTableWidgetItem(limit)
                if column == NEW_RATE_COLUMN:
                    item.setToolTip(f"{limit}\n{self._rate_hint()}")
                table.setItem(row, column, item)
            if deck.id == selected_id:
                selected_row = row
        table.resizeRowsToContents()
        if self._visible_decks:
            table.selectRow(selected_row)

    def _show_nested_decks(self, selected_id: int | None) -> None:
        tree = self._deck_tree
        tree.clear()
        self._deck_tree_delegate.update_minimum_height()
        muted = tree.palette().brush(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text)
        assignments = {deck.path: deck for deck in self._visible_decks}
        move_targets = {deck.path: deck for preset in self._presets for deck in preset.decks}
        items: dict[str, QTreeWidgetItem] = {}
        default = selected = None
        for path in sorted(assignments, key=lambda path: path.casefold().split("::")):
            parent: QTreeWidget | QTreeWidgetItem = tree
            parts = path.split("::")
            for depth, name in enumerate(parts, start=1):
                prefix = "::".join(parts[:depth])
                item = items.get(prefix)
                if item is None:
                    deck = assignments.get(prefix)
                    item = QTreeWidgetItem(parent, [name])
                    item.setToolTip(0, prefix)
                    items[prefix] = item
                    if target := move_targets.get(prefix):
                        item.setData(0, MOVE_DECK_ROLE, target)
                    if deck is None:
                        item.setForeground(0, muted)
                    else:
                        for column, limit in enumerate(_deck_limits(deck), start=1):
                            item.setText(column, limit)
                        item.setToolTip(
                            NEW_RATE_COLUMN, f"{item.text(NEW_RATE_COLUMN)}\n{self._rate_hint()}",
                        )
                        item.setData(0, DECK_ROLE, deck)
                        if default is None:
                            default = item
                        if deck.id == selected_id:
                            selected = item
                parent = item
        tree.expandAll()
        if default is not None:
            tree.setCurrentItem(selected if selected is not None else default)

    def _update_options_button(self) -> None:
        visible = bool(self._visible_decks)
        self._open_options.setVisible(visible)
        self._open_options.setEnabled(
            not self._loading and not self._moving and self._move_preview is None
            and self._native_options is None and self._selected_deck() is not None
            and self._rate_editor is None and not self._saving_rate and not self._zeroing
        )
        self._move_deck.setVisible(visible)
        self._move_deck.setEnabled(self._can_move(self._selected_move_deck()))

    def _open_clicked_deck_options(self, row: int, column: int) -> None:
        if (
            self._deck_views.currentWidget() is self._deck_table
            and self._deck_table.item(row, column) is not None
            and not self._deck_table.isColumnHidden(column)
        ):
            if column == NEW_RATE_COLUMN:
                self._start_deck_rate_edit(
                    self._deck_table.item(row, column), self._visible_decks[row],
                )
            else:
                self._open_deck_options(self._visible_decks[row])

    def _open_clicked_tree_options(self, item: QTreeWidgetItem, column: int) -> None:
        if (
            self._deck_views.currentWidget() is self._deck_tree
            and not self._deck_tree.isColumnHidden(column)
        ):
            deck = item.data(0, DECK_ROLE)
            if column == NEW_RATE_COLUMN:
                self._start_deck_rate_edit(item, deck)
            else:
                self._open_deck_options(deck)

    def _rate_hint(self) -> str:
        return "Double-click a new-card limit or press F2 to edit." if self._visible_decks else ""

    def _edit_selected_deck_rate(self) -> None:
        view = self._deck_views.currentWidget()
        item = (
            self._deck_tree.currentItem() if view is self._deck_tree
            else self._deck_table.item(self._deck_table.currentRow(), NEW_RATE_COLUMN)
        )
        if item is not None:
            self._start_deck_rate_edit(item, self._selected_deck())

    def _start_deck_rate_edit(
        self, item: QTableWidgetItem | QTreeWidgetItem, deck: AssignedDeck | None,
    ) -> None:
        preset = self._selected_preset()
        if (
            preset is None or deck is None or self._loading or self._native_options is not None
            or self._moving or self._move_preview is not None
            or self._rate_editor is not None or self._saving_rate or self._zeroing
        ):
            return
        editor = self._rate_editor = DeckRateEditor(deck.new)
        self._rate_item = item
        if isinstance(item, QTableWidgetItem):
            self._deck_table.setCellWidget(item.row(), NEW_RATE_COLUMN, editor)
            self._deck_table.resizeRowToContents(item.row())
            header = self._deck_table.horizontalHeader()
        else:
            self._deck_tree.setItemWidget(item, NEW_RATE_COLUMN, editor)
            header = self._deck_tree.header()
        width = max(header.sectionSize(NEW_RATE_COLUMN), editor.minimumSizeHint().width())
        header.setSectionResizeMode(NEW_RATE_COLUMN, QHeaderView.ResizeMode.Interactive)
        header.resizeSection(NEW_RATE_COLUMN, width)
        study_day = self._study_day
        self._rate_affected.addItems([row.path for row in preset.decks])

        def show_scope(message: str = "") -> None:
            scope = editor.scope
            self._rate_affected.setVisible(scope is RateScope.PRESET)
            hint = {
                RateScope.PRESET: f"Decks using “{preset.name}”. Existing overrides still apply.",
                RateScope.THIS_DECK: f"Leave blank to use the preset rate of {deck.new.preset}.",
                RateScope.TODAY_ONLY: "Leave blank to use the recurring rate. Expires at Anki’s next study day.",
            }[scope]
            self._deck_status.setText(message or hint)

        show_scope()
        editor.validation_changed.connect(show_scope)
        editor.canceled.connect(self._stop_deck_rate_edit)
        editor.submitted.connect(
            lambda scope, rate: self._save_deck_rate(preset, deck, scope, rate, study_day)
        )
        self._update_tool_actions()
        self._update_options_button()
        editor.field.setFocus()
        editor.field.selectAll()

    def _stop_deck_rate_edit(self) -> None:
        item, editor = self._rate_item, self._rate_editor
        if item is None or editor is None:
            return
        self._rate_editor = None
        self._rate_item = None
        editor.hide()
        self._rate_affected.hide()
        self._rate_affected.clear()
        if isinstance(item, QTableWidgetItem):
            self._deck_table.removeCellWidget(item.row(), NEW_RATE_COLUMN)
            self._deck_table.resizeRowToContents(item.row())
            view = self._deck_table
            header = view.horizontalHeader()
        else:
            self._deck_tree.removeItemWidget(item, NEW_RATE_COLUMN)
            view = self._deck_tree
            header = view.header()
        header.setSectionResizeMode(NEW_RATE_COLUMN, QHeaderView.ResizeMode.ResizeToContents)
        view.setFocus()
        self._deck_status.setText(self._rate_hint())
        self._update_tool_actions()
        self._update_options_button()

    def _save_deck_rate(
        self, preset: Preset, deck: AssignedDeck, scope: RateScope, rate: int | None, study_day: int,
    ) -> None:
        col = self._col
        self._stop_deck_rate_edit()
        if col is None or col is not self._mw.col or rate == scope.saved_rate(deck.new):
            return
        self._saving_rate = True
        self._update_tool_actions()
        self._update_options_button()

        def perform(active_col: Collection | None) -> OpChanges:
            if self._closed or active_col is not col or col.db is None:
                raise RuntimeError("The collection is unavailable.")
            return edit_deck_rate(col, preset, deck, scope, rate, study_day=study_day)

        def succeeded(_changes: OpChanges) -> None:
            if self._col is col and self._mw.col is col:
                self._saving_rate = False
                feedback = {
                    RateScope.PRESET: "Saved the preset’s new-card limit.",
                    RateScope.THIS_DECK: "Saved the deck’s new-card limit.",
                    RateScope.TODAY_ONLY: "Saved today’s new-card limit.",
                }[scope]
                self._saved_rates_changed(feedback)

        def failed(error: Exception) -> None:
            if self._col is not col or self._mw.col is not col:
                return
            self._saving_rate = False
            self._tool_feedback = (
                "The new-card limit changed. Review it before editing again."
                if isinstance(error, StaleDeckRate)
                else f"Unable to save the new-card limit. {error}"
            )
            self.request_refresh()

        CollectionOp(parent=self, op=perform).success(succeeded).failure(failed).run_in_background(
            initiator=self,
        )

    def _open_deck_options(self, assigned: AssignedDeck | None) -> None:
        col = self._col
        if (
            assigned is None
            or col is None
            or col is not self._mw.col
            or self._loading
            or self._moving
            or self._move_preview is not None
            or self._native_options is not None
            or self._rate_editor is not None
            or self._saving_rate
            or self._zeroing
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
        self._update_tool_actions()

    def _native_options_closed(self) -> None:
        self._native_options = None
        # Anki emits the save operation hook just after closing the native dialog.
        self.request_refresh()


def _matches_preset(preset: Preset, query: str) -> bool:
    return query in preset.name.casefold() or any(query in deck.path.casefold() for deck in preset.decks)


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


def _deck_limits(deck: AssignedDeck) -> tuple[str, str]:
    return _limit_text(deck.new), _limit_text(deck.reviews)


def _limit_text(limit: Limit) -> str:
    if limit.today is not None:
        today = f"{limit.today} · Today only"
        if limit.this_deck is not None:
            return f"{today}\n{limit.this_deck} · This deck (resumes next study day)"
        return today
    if limit.this_deck is not None:
        return f"{limit.this_deck} · This deck"
    return f"{limit.preset} · Preset"
