"""Register the Tools menu and route Anki hooks to the active session."""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqt import gui_hooks

from .browser import TITLE
from .forecast_dialog import TITLE as FORECAST_TITLE
from .new_card_rates import (
    PAUSE_TITLE,
    RESUME_TITLE,
)
from .new_card_timeline_dialog import TITLE as TIMELINE_TITLE
from .new_cards_admitted_dialog import TITLE as ADMITTED_TITLE
from .removal_dialog import REMOVE_TITLE
from .rename_dialog import RENAME_TITLE
from .session import PresetSession
from .source_preview import SOURCE_PREVIEW_TITLE

if TYPE_CHECKING:
    from collections.abc import Callable

    from anki.collection import Collection, OpChanges
    from aqt.main import AnkiQt


class PresetManager:
    def __init__(self, mw: AnkiQt) -> None:
        self._mw = mw
        self._session: PresetSession | None = None
        self._profile_active = False
        self._menu = mw.form.menuTools.addMenu(TITLE)
        self._menu.setEnabled(False)
        self._edit_actions = (
            self._menu.addAction(
                PAUSE_TITLE, lambda: self._launch(PresetSession.preview_zero_rates)
            ),
            self._menu.addAction(
                REMOVE_TITLE, lambda: self._launch(PresetSession.preview_unused)
            ),
            self._menu.addAction(
                RENAME_TITLE, lambda: self._launch(PresetSession.preview_rename)
            ),
            self._menu.addAction(
                RESUME_TITLE, lambda: self._launch(PresetSession.preview_resume_rates)
            ),
        )
        self._menu.addSeparator()
        self._menu.aboutToShow.connect(self._refresh_rate_actions)
        self._menu.addAction(
            SOURCE_PREVIEW_TITLE, lambda: self._launch(PresetSession.open_source_preview)
        )
        self._menu.addAction(TIMELINE_TITLE, lambda: self._launch(PresetSession.open_timeline))
        self._menu.addAction(ADMITTED_TITLE, lambda: self._launch(PresetSession.open_admitted))
        self._menu.addAction(FORECAST_TITLE, lambda: self._launch(PresetSession.open_forecast))
        self._menu.addAction("Preset Browser", lambda: self._launch(PresetSession.open_browser))
        gui_hooks.profile_did_open.append(self._profile_opened)
        gui_hooks.profile_will_close.append(self._profile_closing)
        gui_hooks.collection_will_temporarily_close.append(self._collection_closing)
        gui_hooks.collection_did_temporarily_close.append(self._collection_reopened)
        gui_hooks.day_did_change.append(self._day_changed)
        gui_hooks.operation_did_execute.append(self._operation_executed)

    def _launch(self, launch: Callable[[PresetSession], None]) -> None:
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
            self._session = PresetSession(self._mw, col, self._edit_actions)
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
