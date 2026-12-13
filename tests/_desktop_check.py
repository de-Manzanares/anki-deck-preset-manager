"""Exercise the installed add-on in isolated Anki Desktop profiles."""

from pathlib import Path
import shutil
import subprocess
import sys
import traceback

import anki.lang
from anki.collection import Collection
from anki.decks import DEFAULT_DECK_ID
from anki.utils import point_version
import aqt
from aqt import gui_hooks
from aqt.deckoptions import DeckOptionsDialog
from aqt.profiles import ProfileManager
from aqt.utils import closeTooltip
from aqt.qt import (
    QComboBox, QCoreApplication, QDialog,
    QDialogButtonBox, QEvent, QItemSelectionModel, QLabel, QListWidget, QMenuBar,
    QPushButton, QRadioButton, QTableWidget, QTimer, QTreeWidget, Qt,
)
from PyQt6.QtTest import QTest

from tests import desktop_aggregate
from tests import desktop_session
from tests import desktop_move
from tests import desktop_presets
from tests import desktop_rates
from tests import desktop_options
from tests import desktop_layout
from tests import desktop_browser
from tests import desktop_forecast_refresh
from tests import desktop_forecast_selection
from tests import desktop_forecast_rendering
from tests import desktop_timeline
from tests import desktop_admissions
from tests.desktop_helpers import ADDON, basic_note, text_rows, wait_until
from tests.fixtures import add_example


class DesktopCheck:
    def __init__(self, base):
        self.base = base
        self.mw = aqt.mw
        wait_until(lambda: self.mw.col, "the test collection")
        assert Path(self.mw.col.path).is_relative_to(base)
        self.action = next(
            action for action in self.mw.form.menuTools.actions()
            if action.text() == "Deck Preset Manager"
        )

    native_tools_menu = desktop_session.native_tools_menu

    native_menu_eligibility = desktop_session.native_menu_eligibility

    def tool_feedback(self, message):
        return any(
            isinstance(window, QLabel) and window.isVisible() and message in window.text()
            for window in self.mw.app.topLevelWidgets()
        )

    native_tool_feedback = desktop_session.native_tool_feedback

    native_preview_lifecycle = desktop_session.native_preview_lifecycle

    def visible_window(self, title, *, after=None):
        return next(
            (window for window in self.mw.app.topLevelWidgets()
             if window is not after and window.windowTitle() == title and window.isVisible()),
            None,
        )

    def wait_for_window(self, title, *, after=None):
        return wait_until(lambda: self.visible_window(title, after=after), title)

    def tool_action(self, text):
        return next(action for action in self.action.menu().actions() if action.text() == text)

    def open_inventory(self, count=4, *, layout=None):
        if layout is not None:
            self.mw.addonManager.writeConfig(ADDON, {"deck_layout": layout})
        assert self.action.isEnabled()
        self.tool_action("Preset Browser").trigger()
        self.dialog = wait_until(
            lambda: next(
                (window for window in self.mw.app.topLevelWidgets()
                 if window.windowTitle() == "Deck Preset Manager" and window.isVisible()),
                None,
            ),
            "the inventory",
        )
        tables = {
            table.accessibleName(): table for table in self.dialog.findChildren(QTableWidget)
        }
        self.presets = tables["Presets"]
        self.details = tables["Assigned decks"]
        wait_until(lambda: self.presets.rowCount() == count, "the preset snapshot")

    def choose_preset(self, name):
        self.presets.selectRow(text_rows(self.presets).index(name))

    def preset_card_counts(self):
        return dict(zip(text_rows(self.presets), map(int, text_rows(self.presets, 2))))

    def new_limit(self, path):
        return dict(zip(text_rows(self.details), text_rows(self.details, 1))).get(path)

    snapshot = desktop_browser.snapshot

    window_controls = desktop_browser.window_controls

    @staticmethod
    def check_window_transitions(window, assert_preserved=lambda: None):
        flags = window.windowFlags()
        assert flags & Qt.WindowType.WindowMinimizeButtonHint
        assert flags & Qt.WindowType.WindowMaximizeButtonHint
        assert flags & Qt.WindowType.WindowCloseButtonHint
        assert not window.isModal()
        window.showMinimized()
        wait_until(window.isMinimized, "window to minimize")
        assert_preserved()
        window.showNormal()
        wait_until(lambda: not window.isMinimized(), "window to restore after minimize")
        window.showMaximized()
        wait_until(window.isMaximized, "window to maximize")
        assert_preserved()
        window.showNormal()
        wait_until(lambda: not window.isMaximized(), "window to restore after maximize")
        assert_preserved()

    review_limits = desktop_browser.review_limits

    list = desktop_browser.list

    def options_button(self):
        return next(
            button for button in self.dialog.findChildren(QPushButton)
            if button.text() == "Open Deck Options"
        )

    def open_options(self, path, move_focus=False):
        loaded = []
        gui_hooks.deck_options_did_load.append(loaded.append)
        try:
            self.details.selectRow(text_rows(self.details).index(path))
            if move_focus:
                self.details.selectionModel().setCurrentIndex(
                    self.details.model().index(0, 0), QItemSelectionModel.SelectionFlag.NoUpdate
                )
            self.options_button().click()
            native = wait_until(lambda: loaded and loaded[-1], "native Deck Options")
        finally:
            gui_hooks.deck_options_did_load.remove(loaded.append)
        assert isinstance(native, DeckOptionsDialog)
        assert path in native.windowTitle()
        return native

    @staticmethod
    def web_eval(dialog, script):
        result = []
        dialog.web.evalWithCallback(script, result.append)
        wait_until(lambda: result, "Deck Options JavaScript")
        return result[0]

    double_click = desktop_browser.double_click

    edit_deck_rates = desktop_rates.edit_deck_rates

    zero_new_card_rates = desktop_rates.zero_new_card_rates

    def visible_options(self):
        return [
            widget for widget in self.mw.app.topLevelWidgets()
            if isinstance(widget, DeckOptionsDialog) and widget.isVisible()
        ]

    guarded_options = desktop_options.guarded_options

    native = desktop_options.native

    optimize_current_preset = desktop_options.optimize_current_preset

    _check_native_options = desktop_options._check_native_options

    external_operations = desktop_browser.external_operations

    card_count_operations = desktop_browser.card_count_operations

    operation_bursts = desktop_browser.operation_bursts

    rollover = desktop_browser.rollover

    rollover_timer = desktop_browser.rollover_timer

    # Bind the feature scenarios to the same context as the other CLI checks.
    source_picker_layout = desktop_aggregate.source_picker_layout
    source_picker = desktop_aggregate.source_picker
    source_fit = desktop_aggregate.source_fit
    source_new_deck = desktop_aggregate.source_new_deck
    saved_source_groups = desktop_aggregate.saved_source_groups
    source_groups_after_restart = desktop_aggregate.source_groups_after_restart

    def removal_action(self):
        return self.tool_action("Remove Unused Presets")

    def click_removal_menu(self):
        tools = self.mw.form.menuTools
        tools.popup(self.mw.mapToGlobal(self.mw.rect().center()))
        wait_until(tools.isVisible, "Anki Tools menu")
        QTest.mouseMove(tools, tools.actionGeometry(self.action).center())
        submenu = self.action.menu()
        wait_until(submenu.isVisible, "Deck Preset Manager submenu")
        action = self.removal_action()
        QTest.mouseClick(submenu, Qt.MouseButton.LeftButton, pos=submenu.actionGeometry(action).center())

    def removal_preview(self, *, after=None):
        preview = self.wait_for_window("Remove Unused Presets", after=after)
        items = preview.findChild(QListWidget)
        assert items is not None
        rows = {items.item(i).text(): items.item(i) for i in range(items.count())}
        box = preview.findChild(QDialogButtonBox)
        cancel = box.button(QDialogButtonBox.StandardButton.Cancel)
        remove = next(button for button in box.buttons() if button is not cancel)
        return preview, rows, cancel, remove

    bulk_remove = desktop_presets.bulk_remove

    bulk_remove_stale = desktop_presets.bulk_remove_stale

    bulk_remove_legacy = desktop_presets.bulk_remove_legacy

    def rename_action(self):
        return self.tool_action("Rename Presets from Deck Names")

    def rename_preview(self, after=None):
        preview = self.wait_for_window("Rename Presets from Deck Names", after=after)
        table = preview.findChild(QTableWidget)
        box = preview.findChild(QDialogButtonBox)
        cancel = box.button(QDialogButtonBox.StandardButton.Cancel)
        apply = next(button for button in box.buttons() if button is not cancel)
        rows = {
            table.item(row, 0).text(): tuple(table.cellWidget(row, col) for col in (1, 2, 3))
            for row in range(table.rowCount())
        }
        return preview, rows, cancel, apply

    bulk_rename = desktop_presets.bulk_rename

    rename_matching_names = desktop_presets.rename_matching_names

    @staticmethod
    def eval_web(web, script):
        values = []
        web.page().runJavaScript(script, values.append)
        wait_until(lambda: values, "webview JavaScript")
        return values[0]

    @staticmethod
    def forecast_control(dialog, cls, name):
        return next(widget for widget in dialog.findChildren(cls)
                    if widget.accessibleName() == name)

    def forecast_preset_controls(self, dialog):
        return (
            self.forecast_control(dialog, QListWidget, "Presets"),
            self.forecast_control(dialog, QPushButton, "All presets"),
            self.forecast_control(dialog, QLabel, "Preset selection summary"),
        )

    @staticmethod
    def forecast_preset_entries(presets):
        return {presets.item(row).data(Qt.ItemDataRole.UserRole): presets.item(row)
                for row in range(presets.count())}

    @staticmethod
    def toggle_forecast_preset(presets, item):
        presets.setCurrentItem(item)
        presets.setFocus()
        QTest.keyClick(presets, Qt.Key.Key_Space)

    def open_forecast(self, *, with_browser=True):
        if with_browser:
            self.open_inventory(count=len(self.mw.col.decks.all_config()))
        self.tool_action("Predicted Daily Load").trigger()
        return self.wait_for_window("Predicted Daily Load")

    @staticmethod
    def forecast_ranges(dialog):
        return {button.text(): button for button in dialog.findChildren(QRadioButton)}

    def forecast_presented(self, web):
        return self.eval_web(web, 'document.documentElement.hasAttribute("data-forecast-presented")')

    def first_day_introductions(self, web, *, selected=False):
        self.eval_web(web, """(() => {
            const first = document.querySelector("[data-forecast-chart] g.hover-columns rect");
            first.dispatchEvent(new PointerEvent("pointerleave", {bubbles: true}));
            first.dispatchEvent(new PointerEvent("pointermove", {bubbles: true}));
        })()""")
        return int(self.forecast_detail(web).splitlines()[2 if selected else 1].split(" · ")[1].split()[0])

    def forecast_detail(self, web):
        return self.eval_web(web, """(() => {
            const detail = document.querySelector("[data-forecast-chart] .forecast-detail");
            return detail && !detail.hidden && getComputedStyle(detail).visibility === "visible"
                ? detail.textContent : "";
        })()""")

    def open_new_card_timeline(self):
        self.tool_action("New Card Timeline").trigger()
        return self.wait_for_window("New Card Timeline")

    new_cards_admitted = desktop_admissions.new_cards_admitted

    forecast_new_card_timeline = desktop_timeline.forecast_new_card_timeline

    new_card_timeline_window_controls = desktop_timeline.new_card_timeline_window_controls

    forecast_chart = desktop_forecast_rendering.forecast_chart

    forecast_trends = desktop_forecast_rendering.forecast_trends

    forecast_loading = desktop_forecast_refresh.forecast_loading

    forecast_preset_search = desktop_forecast_selection.forecast_preset_search

    forecast_saved_groups = desktop_forecast_selection.forecast_saved_groups

    forecast_refresh = desktop_forecast_refresh.forecast_refresh

    forecast_rate_input = desktop_forecast_refresh.forecast_rate_input

    forecast_fsrs_disabled = desktop_forecast_refresh.forecast_fsrs_disabled

    branch_move = desktop_move.branch_move

    profile = desktop_session.profile

    def settings(self, current):
        menu = self.dialog.findChild(QMenuBar)
        assert menu is not None, "The inventory needs a View menu"
        view = next(action.menu() for action in menu.actions() if action.text() == "View")
        next(action for action in view.actions() if action.text() == "Settings…").trigger()
        settings = wait_until(
            lambda: next(
                (child for child in self.dialog.findChildren(QDialog)
                 if child.windowTitle() == "Settings" and child.isVisible()),
                None,
            ),
            "View Settings",
        )
        layout = settings.findChild(QComboBox)
        assert layout.currentText() == current
        close = settings.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Close)
        return layout, close

    default_layout = desktop_layout.default_layout

    deck_layout = desktop_layout.deck_layout

    @staticmethod
    def double_click_tree_item(tree, item):
        point = tree.visualItemRect(item).center()
        assert tree.itemAt(point) is item
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
        QTest.mouseDClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)

    layout_persistence = desktop_layout.layout_persistence

    def switch_profile(self, target):
        unloaded = []
        self.mw.unloadProfile(lambda: unloaded.append(True))
        wait_until(lambda: unloaded, "profile unload")
        self.mw.pm.openProfile(target)
        loaded = []
        self.mw.loadProfile(lambda: loaded.append(True))
        wait_until(lambda: loaded, "the other profile to load")
        assert Path(self.mw.col.path).is_relative_to(self.base / target)

    def open_saved_layout(self, expected):
        assert self.mw.addonManager.addonMeta(ADDON)["config"]["deck_layout"] == expected.lower()
        self.open_inventory(count=len(self.mw.col.decks.all_config()))
        if self.mw.pm.name == "Inventory Test":
            self.choose_preset("Language Review")
        tree = self.dialog.findChild(QTreeWidget)
        assert tree.isVisible() == (expected == "Nested")
        assert self.details.isVisible() == (expected == "Flat")
        if self.mw.pm.name == "Other Profile" and expected == "Nested":
            assert tree.topLevelItem(0).text(0) == "Other Profile Deck"
        return self.settings(expected)

    flat_after_restart = desktop_layout.flat_after_restart

    nested_after_restart = desktop_layout.nested_after_restart


def run_desktop(base: Path, checks: list[str], *, restart=False) -> int:
    assert point_version() in (260904, 260905), f"Unexpected Anki version: {aqt.appVersion}"
    if not restart:
        prepare_base(base)

    app = aqt._run(["anki", "-b", str(base), "-p", "Inventory Test", "-l", "en"], exec=False)
    assert app is not None
    status = 1

    def check():
        nonlocal status
        try:
            desktop = DesktopCheck(base)
            for name in checks or [
                "native_tools_menu", "native_menu_eligibility", "native_tool_feedback", "native_preview_lifecycle",
                "forecast_new_card_timeline", "new_card_timeline_window_controls", "new_cards_admitted",
                "source_picker_layout", "source_picker", "source_fit", "source_new_deck",
                "saved_source_groups",
                "bulk_remove", "bulk_remove_stale", "bulk_remove_legacy", "bulk_rename", "rename_matching_names",
                "default_layout", "branch_move", "snapshot", "window_controls", "review_limits", "list", "double_click",
                "guarded_options", "native", "optimize_current_preset", "rollover", "rollover_timer", "deck_layout",
                "external_operations", "card_count_operations", "operation_bursts",
                "edit_deck_rates", "zero_new_card_rates",
                "forecast_chart", "forecast_trends", "forecast_loading", "forecast_preset_search",
                "forecast_saved_groups", "forecast_refresh",
                "forecast_rate_input", "forecast_fsrs_disabled",
                "profile", "layout_persistence",
            ]:
                getattr(desktop, name)()
                closeTooltip()
                # The individual checks spin a nested event loop. Deliver deferred
                # deletes before the next check can unload the profile.
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                print(f"Anki {aqt.appVersion} {name} check passed", flush=True)
            status = 0
        except Exception:
            traceback.print_exc()
        finally:
            QTimer.singleShot(100, app.quit)

    QTimer.singleShot(100, check)
    app.exec()
    return status


def run_checks(base: Path, checks: list[str]) -> int:
    persistent_layout = not checks or "layout_persistence" in checks
    persistent_groups = not checks or "saved_source_groups" in checks
    if not (persistent_layout or persistent_groups):
        return run_desktop(base, checks)

    # Wait for the first process to release Anki's single-instance server.
    command = [sys.executable, "-m", "tests._desktop_check", str(base)]
    status = subprocess.call([*command, "--desktop", *checks])
    first_restart = []
    if persistent_layout:
        first_restart.append("flat_after_restart")
    if persistent_groups:
        first_restart.append("source_groups_after_restart")
    for restart_checks in (first_restart, ["nested_after_restart"] if persistent_layout else []):
        if status:
            return status
        if restart_checks:
            status = subprocess.call([*command, "--restart", *restart_checks])
    return status


def prepare_base(base):
    base.mkdir(parents=True)
    anki.lang.set_lang(anki.lang.get_def_lang("en")[1])
    pm = ProfileManager(base)
    pm.setupMeta()
    pm.set_update_check(False)
    pm.set_check_for_addon_updates(False)
    for name in ("Other Profile", "Inventory Test"):
        pm.create(name)
        pm.openProfile(name)
        col = Collection(pm.collectionPath())
        if name == "Other Profile":
            col.decks.rename(DEFAULT_DECK_ID, "Other Profile Deck")
            col.add_note(basic_note(col, "Replacement profile card"), DEFAULT_DECK_ID)
        else:
            add_example(col)
        col.close()
    pm.save()
    shutil.copytree(
        Path(__file__).resolve().parents[1] / ADDON,
        Path(pm.addonFolder()) / ADDON,
    )


if __name__ == "__main__":
    base = Path(sys.argv[1]).resolve()
    mode, *checks = sys.argv[2:]
    assert mode in ("--desktop", "--restart")
    sys.exit(run_desktop(base, checks, restart=mode == "--restart"))
