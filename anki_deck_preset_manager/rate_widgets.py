"""Qt controls for changing saved new-card limits."""

from __future__ import annotations

from typing import TYPE_CHECKING

from aqt.qt import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QHBoxLayout,
    QKeyEvent,
    QLabel,
    QLineEdit,
    QPushButton,
    QSignalBlocker,
    QTableWidget,
    QTableWidgetItem,
    Qt,
    QVBoxLayout,
    QWidget,
    pyqtSignal,
)

from .inventory import Limit
from .new_card_rates import (
    INVALID_RATE, MAX_NEW_CARDS, PAUSE_TITLE, RESUME_TITLE, RateScope, ResumePreview, ZeroPreview,
    StaleResumePreview, StaleZeroPreview, read_resume_preview, read_zero_preview,
    resume_new_card_rates, zero_new_card_rates,
)

if TYPE_CHECKING:
    from .session import PresetSession


class _RateField(QLineEdit):
    confirmed = pyqtSignal()
    canceled = pyqtSignal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.canceled.emit()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()
            self.confirmed.emit()
        else:
            super().keyPressEvent(event)


class DeckRateEditor(QWidget):
    submitted = pyqtSignal(object, object)
    canceled = pyqtSignal()
    validation_changed = pyqtSignal(str)

    def __init__(self, limits: Limit) -> None:
        super().__init__()
        self._limits = limits
        self._scope = QComboBox()
        self._scope.setAccessibleName("New-card limit scope")
        self._scope.addItem("Preset", RateScope.PRESET)
        self._scope.addItem("This deck", RateScope.THIS_DECK)
        self._scope.addItem("Today only", RateScope.TODAY_ONLY)
        self._scope.setCurrentIndex(self._scope.findData(RateScope.THIS_DECK))
        self.field = _RateField()
        self.field.setAccessibleName("Saved new cards per day")
        self.field.setMinimumWidth(self.field.fontMetrics().horizontalAdvance("Use recurring rate") + 14)
        self._save = QPushButton("Save")
        cancel = QPushButton("Cancel")
        for button in (self._save, cancel):
            button.setAutoDefault(False)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._scope)
        layout.addWidget(self.field, 1)
        layout.addWidget(self._save)
        layout.addWidget(cancel)
        self.field.canceled.connect(self.canceled)
        self.field.confirmed.connect(self._submit)
        self.field.textChanged.connect(self._validate)
        self._save.clicked.connect(self._submit)
        cancel.clicked.connect(self.canceled)
        self._scope.currentIndexChanged.connect(self._show_saved_rate)
        self._show_saved_rate()

    @property
    def scope(self) -> RateScope:
        return self._scope.currentData()

    def _show_saved_rate(self) -> None:
        rate = self.scope.saved_rate(self._limits)
        self.field.setPlaceholderText({
            RateScope.PRESET: "",
            RateScope.THIS_DECK: "Use preset",
            RateScope.TODAY_ONLY: "Use recurring rate",
        }[self.scope])
        with QSignalBlocker(self.field):
            self.field.setText("" if rate is None else str(rate))
            self.field.selectAll()
        self._validate()

    def _rate(self) -> int | None:
        text = self.field.text().strip()
        if not text and self.scope is not RateScope.PRESET:
            return None
        digits = text.lstrip("0") or "0"
        if text.isascii() and text.isdecimal() and len(digits) <= len(str(MAX_NEW_CARDS)):
            rate = int(digits)
            if rate <= MAX_NEW_CARDS:
                return rate
        raise ValueError(INVALID_RATE)

    def _validate(self) -> None:
        message = ""
        try:
            self._rate()
        except ValueError as error:
            message = str(error)
        self._save.setEnabled(not message)
        self.validation_changed.emit(message)

    def _submit(self) -> None:
        if self._save.isEnabled():
            self.submitted.emit(self.scope, self._rate())


class ZeroRatePreview(QDialog):
    def __init__(self, parent: QWidget, snapshot: ZeroPreview, *, stale: bool) -> None:
        super().__init__(parent)
        self.setWindowTitle(PAUSE_TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(660, 540)
        self.snapshot = snapshot

        layout = QVBoxLayout(self)
        scope = QLabel(
            "Set the shared new-card rates in this profile to zero and clear the listed deck "
            "overrides. Resume All New Cards can restore the saved rates."
        )
        scope.setWordWrap(True)
        layout.addWidget(scope)
        if stale:
            notice = QLabel("The preview changed. Review the current rates and confirm again.")
            notice.setWordWrap(True)
            layout.addWidget(notice)

        presets = _rate_table(
            "Shared new-card rates", ("Shared preset", "Current rate", "After saving"),
            [(row.name, str(row.rate), "0") for row in snapshot.presets],
        )
        layout.addWidget(presets, 1)
        overrides = [
            (row.path, _rate_text(row.limit.this_deck), _rate_text(row.limit.today))
            for row in snapshot.decks if row.has_overrides
        ]
        if overrides:
            layout.addWidget(QLabel("New-card overrides to clear"))
            layout.addWidget(_rate_table(
                "New-card overrides to clear", ("Deck", "This deck", "Today only"), overrides,
            ), 1)
        else:
            layout.addWidget(QLabel("There are no new-card overrides to clear."))
        if not snapshot.has_changes:
            layout.addWidget(QLabel("Every shared preset rate is already zero."))

        layout.addWidget(_rate_confirmation(self, PAUSE_TITLE, enabled=snapshot.has_changes))


class ResumeRatePreview(QDialog):
    def __init__(self, parent: QWidget, snapshot: ResumePreview, *, stale: bool) -> None:
        super().__init__(parent)
        self.setWindowTitle(RESUME_TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(710, 470)
        layout = QVBoxLayout(self)
        scope = QLabel(
            "Restore the rates saved when you paused new cards. Confirmation ends the pause "
            "even if some or all of the saved rates are skipped."
        )
        scope.setWordWrap(True)
        layout.addWidget(scope)
        if stale:
            notice = QLabel("The preview changed. Review the current rates and confirm again.")
            notice.setWordWrap(True)
            layout.addWidget(notice)

        names = {RateScope.PRESET: "Preset", RateScope.THIS_DECK: "This deck",
                 RateScope.TODAY_ONLY: "Today only"}
        rows = [
            (row.name, names[row.scope], _rate_text(row.current), str(row.saved), row.skip or "")
            for row in snapshot.rows
        ]
        layout.addWidget(_rate_table(
            "Saved new-card rates", ("Preset or deck", "Scope", "Current", "Saved", "Skip reason"),
            rows,
        ), 1)
        layout.addWidget(_rate_confirmation(self, RESUME_TITLE))


def _rate_confirmation(dialog: QDialog, title: str, *, enabled: bool = True) -> QDialogButtonBox:
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
    apply = buttons.addButton(title, QDialogButtonBox.ButtonRole.ActionRole)
    apply.setAutoDefault(False)
    apply.setEnabled(enabled)
    apply.clicked.connect(dialog.accept)
    cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
    cancel.setDefault(True)
    cancel.setFocus()
    buttons.rejected.connect(dialog.reject)
    return buttons


def _rate_table(name: str, columns: tuple[str, ...], rows: list[tuple[str, ...]]) -> QTableWidget:
    table = QTableWidget(len(rows), len(columns))
    table.setAccessibleName(name)
    table.setHorizontalHeaderLabels(columns)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.verticalHeader().hide()
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    for index, values in enumerate(rows):
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            if column == 0:
                item.setToolTip(value)
            table.setItem(index, column, item)
    return table


def _rate_text(rate: int | None) -> str:
    return "—" if rate is None else str(rate)


class RateWorkflow:
    def __init__(self, parent: QWidget, session: PresetSession) -> None:
        self._parent = parent
        self._session = session

    def pause(self) -> None:
        self._session.start_preview(read_zero_preview, self._show_zero_preview, self._report_zero_error)

    def _show_zero_preview(self, snapshot: ZeroPreview, *, stale: bool = False) -> None:
        preview = ZeroRatePreview(self._parent, snapshot, stale=stale)
        self._session.open_preview(preview, lambda result: self._finish_zero_preview(snapshot, result))

    def _finish_zero_preview(self, snapshot: ZeroPreview, result: int) -> None:
        if result == QDialog.DialogCode.Accepted and snapshot.has_changes:
            def succeeded() -> None:
                self._session.use_saved_rates()
                self._session.report("Paused new cards for this profile.")

            self._session.apply_preview(lambda col: zero_new_card_rates(col, snapshot), succeeded, self._report_zero_error)

    def _report_zero_error(self, error: Exception) -> None:
        if isinstance(error, StaleZeroPreview):
            self._show_zero_preview(error.preview, stale=True)
        else:
            self._session.refresh_rate_actions()
            self._session.report(f"Unable to pause new cards. {error}")

    def resume(self) -> None:
        self._session.start_preview(read_resume_preview, self._show_resume_preview, self._report_resume_error)

    def _show_resume_preview(self, snapshot: ResumePreview, *, stale: bool = False) -> None:
        preview = ResumeRatePreview(self._parent, snapshot, stale=stale)

        def finished(result: int) -> None:
            if result == QDialog.DialogCode.Accepted:
                self._session.apply_preview(
                    lambda col: resume_new_card_rates(col, snapshot),
                    succeeded, self._report_resume_error,
                )

        def succeeded() -> None:
            self._session.use_saved_rates()
            self._session.report("Ended the pause for new cards.")

        self._session.open_preview(preview, finished)

    def _report_resume_error(self, error: Exception) -> None:
        if isinstance(error, StaleResumePreview):
            self._show_resume_preview(error.preview, stale=True)
        else:
            self._session.refresh_rate_actions()
            self._session.report(f"Unable to resume new cards. {error}")
