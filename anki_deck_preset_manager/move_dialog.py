"""Confirmation dialog for move previews."""

from aqt.qt import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableWidgetItem,
    Qt,
    QVBoxLayout,
    QWidget,
)

from .move import MOVE_TITLE, MoveChoice, MovePreview
from .table_widgets import summary_table


class MovePreviewDialog(QDialog):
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

        self._paths = summary_table("Decks in the branch", ("Current path", "Proposed path", "Preset change"))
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
