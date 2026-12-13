"""Native Qt inventory for the current Anki profile."""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING, TypeVar

from aqt import gui_hooks
from aqt.operations import CollectionOp, QueryOp
from aqt.qt import (
    QDialog,
    Qt,
)
from aqt.utils import closeTooltip, tooltip

from . import inventory
from .browser import TITLE, PresetDialog
from .forecast_dialog import TITLE as FORECAST_TITLE, ForecastDialog
from .new_card_rates import (
    PAUSE_TITLE,
    RESUME_TITLE,
    ResumePreview,
    StaleResumePreview,
    StaleZeroPreview,
    ZeroPreview,
    rate_action_availability,
    read_resume_preview,
    read_zero_preview,
    resume_new_card_rates,
    zero_new_card_rates,
)
from .new_card_timeline_dialog import TITLE as TIMELINE_TITLE, NewCardTimelineDialog
from .new_cards_admitted_dialog import TITLE as ADMITTED_TITLE, NewCardsAdmittedDialog
from .rate_widgets import ResumeRatePreview, ZeroRatePreview
from .removal import (
    RemovalPreview,
    StaleRemoval,
    read_removal_preview,
    remove_unused_presets,
    unused_presets,
)
from .removal_dialog import REMOVE_TITLE, RemovalPreviewDialog
from .rename import (
    RenameChoice,
    RenamePreview,
    StaleRename,
    eligible_rename_rows,
    read_rename_preview,
    rename_presets,
)
from .rename_dialog import RENAME_TITLE, RenamePreviewDialog
from .source_preview import SOURCE_PREVIEW_TITLE, SourcePreview

if TYPE_CHECKING:
    from collections.abc import Callable

    from anki.collection import Collection, OpChanges
    from anki.decks import DeckConfigId
    from aqt.main import AnkiQt
    from aqt.qt import QAction


NO_UNUSED_PRESETS = "No unused presets to remove."
NO_ELIGIBLE_RENAMES = "No presets are eligible to rename."
Preview = TypeVar("Preview")


class PresetManager:
    def __init__(self, mw: AnkiQt) -> None:
        self._mw = mw
        self._session: _PresetSession | None = None
        self._profile_active = False
        self._menu = mw.form.menuTools.addMenu(TITLE)
        self._menu.setEnabled(False)
        self._edit_actions = (
            self._menu.addAction(
                PAUSE_TITLE, lambda: self._launch(_PresetSession.preview_zero_rates)
            ),
            self._menu.addAction(
                REMOVE_TITLE, lambda: self._launch(_PresetSession.preview_unused)
            ),
            self._menu.addAction(
                RENAME_TITLE, lambda: self._launch(_PresetSession.preview_rename)
            ),
            self._menu.addAction(
                RESUME_TITLE, lambda: self._launch(_PresetSession.preview_resume_rates)
            ),
        )
        self._menu.addSeparator()
        self._menu.aboutToShow.connect(self._refresh_rate_actions)
        self._menu.addAction(
            SOURCE_PREVIEW_TITLE, lambda: self._launch(_PresetSession.open_source_preview)
        )
        self._menu.addAction(TIMELINE_TITLE, lambda: self._launch(_PresetSession.open_timeline))
        self._menu.addAction(ADMITTED_TITLE, lambda: self._launch(_PresetSession.open_admitted))
        self._menu.addAction(FORECAST_TITLE, lambda: self._launch(_PresetSession.open_forecast))
        self._menu.addAction("Preset Browser", lambda: self._launch(_PresetSession.open_browser))
        gui_hooks.profile_did_open.append(self._profile_opened)
        gui_hooks.profile_will_close.append(self._profile_closing)
        gui_hooks.collection_will_temporarily_close.append(self._collection_closing)
        gui_hooks.collection_did_temporarily_close.append(self._collection_reopened)
        gui_hooks.day_did_change.append(self._day_changed)
        gui_hooks.operation_did_execute.append(self._operation_executed)

    def _launch(self, launch: Callable[[_PresetSession], None]) -> None:
        if self._session is not None and self._session.active:
            launch(self._session)

    def _profile_opened(self) -> None:
        self._profile_active = True
        self._collection_reopened(self._mw.col)

    def _profile_closing(self) -> None:
        self._profile_active = False
        self._collection_closing(self._mw.col)

    def _collection_reopened(self, col: Collection | None) -> None:
        if self._session is not None:
            if self._session.owns(col):
                return
            self._collection_closing(self._mw.col)
        if self._profile_active and col is not None and self._mw.col is col:
            self._session = _PresetSession(self._mw, col, self._edit_actions)
            self._menu.setEnabled(True)

    def _collection_closing(self, _col: Collection | None) -> None:
        self._menu.setEnabled(False)
        if self._session is not None:
            self._session.close()
            self._session = None

    def _refresh_rate_actions(self) -> None:
        if self._session is not None:
            self._session.refresh_rate_actions()

    def _day_changed(self) -> None:
        if self._session is not None and self._session.active:
            self._session.day_changed()

    def _operation_executed(self, changes: OpChanges, initiator: object | None) -> None:
        if self._session is not None and self._session.active:
            self._session.operation_executed(changes, initiator)


class _PresetSession:
    """Own the collection-specific windows opened by Anki's Tools submenu."""

    def __init__(
        self, mw: AnkiQt, col: Collection, edit_actions: tuple[QAction, QAction, QAction, QAction],
    ) -> None:
        self._mw = mw
        self._col: Collection | None = col
        self._pause_action, self._remove_action, self._rename_action, self._resume_action = edit_actions
        self._can_pause, self._can_resume = rate_action_availability(col)
        self._remove_available = False
        self._rename_available = False
        self._loading_eligibility = False
        self._eligibility_refresh_pending = False
        self._dialog: PresetDialog | None = None
        self._forecast: ForecastDialog | None = None
        self._timeline: NewCardTimelineDialog | None = None
        self._admitted: NewCardsAdmittedDialog | None = None
        self._source_preview: SourcePreview | None = None
        self._preview: QDialog | None = None
        self._pending = False
        self._update_controls()
        self._refresh_eligibility()

    @property
    def active(self) -> bool:
        return self._col is not None and self.owns(self._mw.col)

    @property
    def busy(self) -> bool:
        return self._pending or self._preview is not None

    def owns(self, col: Collection | None) -> bool:
        return self._col is not None and self._col is col

    def close(self) -> None:
        self._col = None
        closeTooltip()
        for window in (
            self._preview, self._forecast, self._timeline, self._admitted,
            self._source_preview, self._dialog,
        ):
            if window is not None:
                window.close()

    def day_changed(self) -> None:
        if self._dialog is not None:
            self._dialog.refresh()
        self._refresh_study_estimates()
        if self._admitted is not None:
            self._admitted.refresh()

    def operation_executed(self, changes: OpChanges, initiator: object | None) -> None:
        assignments_changed = changes.deck or changes.deck_config
        if assignments_changed:
            self._refresh_eligibility()
        if self._dialog is not None and (assignments_changed or changes.card):
            self._dialog.collection_changed(initiator)
        if assignments_changed and self._source_preview is not None:
            self._source_preview.refresh()
        if changes.config:
            self.refresh_rate_actions()
        if assignments_changed or changes.card or changes.config:
            self._refresh_study_estimates()
            if self._admitted is not None:
                self._admitted.refresh()

    def open_browser(self) -> None:
        col = self._col
        if col is None:
            return
        if self._dialog is None:
            self._dialog = PresetDialog(self._mw, col, self)
            self._dialog.finished.connect(self._dialog_closed)
        _show_window(self._dialog)
        self._dialog.refresh()

    def _dialog_closed(self) -> None:
        self._dialog = None
        self.update_edit_actions()

    def open_forecast(self) -> None:
        col = self._col
        if col is None:
            return
        if self._forecast is None:
            self._forecast = ForecastDialog(self._mw, self._mw, col)
            self._forecast.finished.connect(self._forecast_closed)
        _show_window(self._forecast)

    def _forecast_closed(self) -> None:
        self._forecast = None

    def open_timeline(self) -> None:
        col = self._col
        if col is None:
            return
        if self._timeline is None:
            self._timeline = NewCardTimelineDialog(self._mw, self._mw, col)
            self._timeline.finished.connect(self._timeline_closed)
        else:
            self._timeline.refresh()
        _show_window(self._timeline)

    def _timeline_closed(self) -> None:
        self._timeline = None

    def open_admitted(self) -> None:
        col = self._col
        if col is None:
            return
        if self._admitted is None:
            self._admitted = NewCardsAdmittedDialog(self._mw, col)
            self._admitted.finished.connect(self._admitted_closed)
        _show_window(self._admitted)

    def _admitted_closed(self) -> None:
        self._admitted = None

    def open_source_preview(self) -> None:
        col = self._col
        if col is None:
            return
        if self._source_preview is None:
            self._source_preview = SourcePreview(self._mw, col)
            self._source_preview.finished.connect(self._source_preview_closed)
        self._source_preview.refresh()
        _show_window(self._source_preview)

    def _source_preview_closed(self) -> None:
        self._source_preview = None

    def _refresh_study_estimates(self) -> None:
        if self._forecast is not None:
            self._forecast.refresh()
        if self._timeline is not None:
            self._timeline.refresh()

    def use_saved_rates(self) -> None:
        if self._forecast is not None:
            self._forecast.show_saved_rates()

    def _can_edit(self) -> bool:
        return self.active and not self.busy and (self._dialog is None or not self._dialog.busy)

    def update_edit_actions(self) -> None:
        if self.active:
            ready = self._can_edit()
            self._pause_action.setEnabled(ready and self._can_pause)
            self._remove_action.setEnabled(ready and self._remove_available)
            self._rename_action.setEnabled(ready and self._rename_available)
            self._resume_action.setEnabled(ready and self._can_resume)

    def _refresh_eligibility(self) -> None:
        if self._loading_eligibility:
            self._eligibility_refresh_pending = True
            return
        self._loading_eligibility = True

        def load(active_col: Collection | None) -> tuple[bool, bool]:
            presets = inventory.read_inventory(self._require_collection(active_col)).presets
            return bool(unused_presets(presets)), next(eligible_rename_rows(presets), None) is not None

        def finished(available: tuple[bool, bool]) -> None:
            if not self.active:
                return
            self._loading_eligibility = False
            if self._eligibility_refresh_pending:
                # A newer deck or preset change supersedes this snapshot.
                self._eligibility_refresh_pending = False
                self._refresh_eligibility()
            else:
                self._remove_available, self._rename_available = available
                self.update_edit_actions()

        QueryOp(parent=self._mw, op=load, success=finished).failure(
            lambda _error: finished((False, False))
        ).run_in_background()

    def refresh_rate_actions(self) -> None:
        col = self._col
        if col is not None and col.db is not None and self.owns(self._mw.col):
            self._can_pause, self._can_resume = rate_action_availability(col)
            self.update_edit_actions()

    def _update_controls(self) -> None:
        self.update_edit_actions()
        if self._dialog is not None:
            self._dialog.update_deck_controls()

    def _start_preview(
        self,
        read: Callable[[Collection], Preview],
        ready: Callable[[Preview], None],
        failed: Callable[[Exception], None],
    ) -> None:
        if not self._can_edit():
            return
        closeTooltip()
        self._pending = True
        self._update_controls()

        def load(active_col: Collection | None) -> Preview:
            return read(self._require_collection(active_col))

        def loaded(snapshot: Preview) -> None:
            if self.active:
                self._pending = False
                ready(snapshot)
                self._update_controls()

        def report(error: Exception) -> None:
            if self.active:
                self._pending = False
                failed(error)
                self._update_controls()

        QueryOp(parent=self._mw, op=load, success=loaded).failure(report).run_in_background()

    def _open_preview(self, preview: QDialog, finished: Callable[[int], None]) -> None:
        self._preview = preview

        def closed(result: int) -> None:
            self._preview = None
            if self.active:
                finished(result)
                self._update_controls()

        preview.finished.connect(closed)
        preview.open()

    def _apply(
        self,
        write: Callable[[Collection], OpChanges],
        succeeded: Callable[[], None],
        failed: Callable[[Exception], None],
    ) -> None:
        self._pending = True
        self._update_controls()

        def perform(active_col: Collection | None) -> OpChanges:
            return write(self._require_collection(active_col))

        def success(_changes: OpChanges) -> None:
            if self.active:
                self._pending = False
                succeeded()
                self._update_controls()

        def failure(error: Exception) -> None:
            if self.active:
                self._pending = False
                self._mw.update_undo_actions()
                failed(error)
                if self._dialog is not None:
                    self._dialog.request_refresh()
                self._update_controls()

        CollectionOp(parent=self._mw, op=perform).success(success).failure(failure).run_in_background(
            initiator=self,
        )

    def _require_collection(self, col: Collection | None) -> Collection:
        if col is None or not self.owns(col) or col.db is None:
            raise RuntimeError("The collection is unavailable.")
        return col

    def _report(self, message: str) -> None:
        tooltip(escape(message), parent=self._mw)
        if self._dialog is not None:
            self._dialog.show_feedback(message)

    def preview_zero_rates(self) -> None:
        if self._can_pause:
            self._start_preview(read_zero_preview, self._show_zero_preview, self._report_zero_error)

    def _show_zero_preview(self, snapshot: ZeroPreview, *, stale: bool = False) -> None:
        preview = ZeroRatePreview(self._mw, snapshot, stale=stale)
        self._open_preview(preview, lambda result: self._finish_zero_preview(snapshot, result))

    def _finish_zero_preview(self, snapshot: ZeroPreview, result: int) -> None:
        if result == QDialog.DialogCode.Accepted and snapshot.has_changes:
            def succeeded() -> None:
                self.use_saved_rates()
                self._report("Paused new cards for this profile.")

            self._apply(lambda col: zero_new_card_rates(col, snapshot), succeeded, self._report_zero_error)

    def _report_zero_error(self, error: Exception) -> None:
        if isinstance(error, StaleZeroPreview):
            self._show_zero_preview(error.preview, stale=True)
        else:
            self.refresh_rate_actions()
            self._report(f"Unable to pause new cards. {error}")

    def preview_resume_rates(self) -> None:
        if self._can_resume:
            self._start_preview(
                read_resume_preview, self._show_resume_preview, self._report_resume_error,
            )

    def _show_resume_preview(self, snapshot: ResumePreview, *, stale: bool = False) -> None:
        preview = ResumeRatePreview(self._mw, snapshot, stale=stale)

        def finished(result: int) -> None:
            if result == QDialog.DialogCode.Accepted:
                self._apply(
                    lambda col: resume_new_card_rates(col, snapshot),
                    succeeded, self._report_resume_error,
                )

        def succeeded() -> None:
            self.use_saved_rates()
            self._report("Ended the pause for new cards.")

        self._open_preview(preview, finished)

    def _report_resume_error(self, error: Exception) -> None:
        if isinstance(error, StaleResumePreview):
            self._show_resume_preview(error.preview, stale=True)
        else:
            self.refresh_rate_actions()
            self._report(f"Unable to resume new cards. {error}")

    def preview_rename(self) -> None:
        def ready(snapshot: RenamePreview) -> None:
            if snapshot.rows:
                self._show_rename_preview(snapshot)
            else:
                self._rename_available = False
                self._report(NO_ELIGIBLE_RENAMES)

        self._start_preview(
            read_rename_preview, ready,
            lambda error: self._report(f"Unable to load the rename preview. {error}"),
        )

    def _show_rename_preview(
        self,
        snapshot: RenamePreview,
        previous: dict[DeckConfigId, RenameChoice] | None = None,
        notice: str = "",
    ) -> None:
        preview = RenamePreviewDialog(self._mw, snapshot, previous, notice)
        self._open_preview(preview, lambda result: self._finish_rename_preview(preview, result))

    def _finish_rename_preview(self, preview: RenamePreviewDialog, result: int) -> None:
        if result != QDialog.DialogCode.Accepted:
            return
        snapshot = preview.snapshot
        choices = preview.choices()
        count = len(snapshot.proposed_names(choices))
        if not count:
            return

        def failed(error: Exception) -> None:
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
                self._rename_available = False
                self._report(NO_ELIGIBLE_RENAMES)

        noun = "preset" if count == 1 else "presets"
        self._apply(
            lambda col: rename_presets(col, snapshot, choices),
            lambda: self._report(f"Renamed {count} {noun}."),
            failed,
        )

    def preview_unused(self) -> None:
        self._start_preview(read_removal_preview, self._show_removal_preview, self._report_removal_error)

    def _show_removal_preview(
        self,
        snapshot: RemovalPreview,
        previous: dict[DeckConfigId, str] | None = None,
    ) -> None:
        if not snapshot.presets:
            self._remove_available = False
            self._report(NO_UNUSED_PRESETS)
            return
        preview = RemovalPreviewDialog(self._mw, snapshot, previous)
        self._open_preview(preview, lambda result: self._finish_removal_preview(preview, result))

    def _finish_removal_preview(self, preview: RemovalPreviewDialog, result: int) -> None:
        if result != QDialog.DialogCode.Accepted:
            return
        checked = preview.checked_presets()
        if not checked:
            return
        confirmed_copy = preview.snapshot.weight_copy(checked)

        def failed(error: Exception) -> None:
            if isinstance(error, StaleRemoval):
                self._show_removal_preview(error.preview, checked)
            else:
                self._report_removal_error(error)

        count = len(checked)
        noun = "preset" if count == 1 else "presets"
        self._apply(
            lambda col: remove_unused_presets(col, checked, confirmed_copy),
            lambda: self._report(f"Removed {count} {noun}."),
            failed,
        )

    def _report_removal_error(self, error: Exception) -> None:
        self._report(f"Unable to remove unused presets. {error}")


def _show_window(window: QDialog) -> None:
    if window.isMinimized():
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    window.raise_()
    window.activateWindow()
