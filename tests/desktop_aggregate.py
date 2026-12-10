"""Desktop scenarios for creating an aggregate preset."""

from __future__ import annotations

from threading import Event
from typing import TYPE_CHECKING
from unittest.mock import patch

from anki.collection import OpChanges
from anki.decks import DEFAULT_DECK_CONF_ID
from aqt import gui_hooks
from aqt.operations.collection import redo, undo
from aqt.operations.deck import remove_decks, rename_deck
from aqt.qt import (
    QAbstractItemView, QCheckBox, QComboBox, QLabel, QLineEdit, QListWidget,
    QPlainTextEdit, QPushButton, Qt,
)

from tests.desktop_helpers import wait_until
from tests.fixtures import add_deck, add_example
from tests.fsrs_fixture import add_review_history, fit_fsrs

if TYPE_CHECKING:
    from tests._desktop_check import DesktopCheck


def open_source_picker(desktop: DesktopCheck):
    action = desktop.tool_action("Create Aggregate Preset")
    assert action.isEnabled()
    action.trigger()
    picker = desktop.wait_for_window("Create Aggregate Preset")
    sources = next(
        view for view in picker.findChildren(QListWidget)
        if view.accessibleName() == "Source presets"
    )
    wait_until(sources.count, "the source preset snapshot")
    return picker


def source_picker(desktop: DesktopCheck):
    def rows(picker, name):
        return next(
            view for view in picker.findChildren(QListWidget)
            if view.accessibleName() == name
        )

    def by_name(view):
        return {view.item(i).text(): view.item(i) for i in range(view.count())}

    def check(view, name, checked=True):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        by_name(view)[name].setCheckState(state)

    profile = "Source Picker Test"
    desktop.mw.pm.create(profile)
    desktop.switch_profile(profile)
    col = desktop.mw.col
    add_example(col)

    extra_path = "Trips::Vocabulary"
    extra = add_deck(col, extra_path, DEFAULT_DECK_CONF_ID)
    art = col.decks.add_config_returning_id("Shared Classes")
    math = col.decks.add_config_returning_id("Shared Classes")
    literal_name = col.decks.add_config_returning_id("Shared Classes — Math")
    for path, preset in (("Art", art), ("Math", math), ("Science", literal_name)):
        add_deck(col, path, preset)
    unused_duplicates = [
        col.decks.add_config_returning_id("Unused Classes") for _ in range(2)
    ]
    before_decks = {deck["id"]: deck for deck in col.decks.all()}
    before_configs = {config["id"]: config for config in col.decks.all_config()}
    assert not desktop.visible_window("Deck Preset Manager")
    picker = open_source_picker(desktop)
    assert not desktop.visible_window("Deck Preset Manager")
    assert {view.accessibleName() for view in picker.findChildren(QListWidget)} == {
        "Source presets", "Contributing decks",
    }
    assert not picker.findChildren(QCheckBox)
    presets = rows(picker, "Source presets")
    contributions = rows(picker, "Contributing decks")
    assert contributions.selectionMode() == QAbstractItemView.SelectionMode.NoSelection
    search = next(edit for edit in picker.findChildren(QLineEdit)
                  if edit.accessibleName() == "Search presets")
    select_all = next(button for button in picker.findChildren(QPushButton)
                      if button.text() == "Select all")

    def visible_presets():
        return [name for name, item in by_name(presets).items() if not item.isHidden()]
    empty = next(
        label for label in picker.findChildren(QLabel)
        if label.text() == "No contributing decks."
    )
    assert empty.isVisible() and contributions.count() == 0

    check(presets, "Unassigned")
    assert empty.isVisible() and contributions.count() == 0
    check(presets, "Unassigned", False)
    for label, path in (
        ("Shared Classes — Art", "Art"),
        (f"Shared Classes — Math (ID {math})", "Math"),
        (f"Shared Classes — Math (ID {literal_name})", "Science"),
    ):
        assert label in by_name(presets), "Same-named presets need visible deck context"
        check(presets, label)
        assert list(by_name(contributions)) == [path]
        check(presets, label, False)
    for preset_id in unused_duplicates:
        label = f"Unused Classes — No assigned decks (ID {preset_id})"
        check(presets, label)
        assert empty.isVisible() and contributions.count() == 0
        check(presets, label, False)

    search.setText("aRt")
    assert visible_presets() == [], "Search should ignore generated deck context"
    search.setText("sHaReD cLaSsEs")
    assert visible_presets() == [
        "Shared Classes — Art",
        f"Shared Classes — Math (ID {math})",
        f"Shared Classes — Math (ID {literal_name})",
    ]
    search.clear()
    check(presets, "Default")
    assert list(by_name(contributions)) == ["Languages", extra_path]
    for item in by_name(contributions).values():
        assert not item.flags() & (Qt.ItemFlag.ItemIsEditable | Qt.ItemFlag.ItemIsUserCheckable)
    search.setText("  rEvIeW  ")
    assert visible_presets() == ["Language Review", "Travel Review"]
    select_all.click()
    all_contributions = [
        "Languages", "Languages::French", "Languages::French::Vocabulary",
        "Trips", "Trips::Phrases", extra_path,
    ]
    assert list(by_name(contributions)) == all_contributions
    search.setText("no matching preset")
    assert visible_presets() == [] and not select_all.isEnabled()
    assert list(by_name(contributions)) == all_contributions
    search.clear()
    actual_checks = {
        name for name, item in by_name(presets).items()
        if item.checkState() == Qt.CheckState.Checked
    }
    assert actual_checks == {"Default", "Language Review", "Travel Review"}
    desktop.check_window_transitions(
        picker, lambda: _assert_source_paths(contributions, all_contributions),
    )
    picker.showMaximized()
    assert open_source_picker(desktop) is picker and picker.isMaximized()
    picker.showMinimized()
    wait_until(picker.isMinimized, "picker to minimize before reopening")
    assert open_source_picker(desktop) is picker
    wait_until(lambda: not picker.isMinimized(), "Tools to restore the existing picker")
    picker.showNormal()

    assert {deck["id"]: deck for deck in col.decks.all()} == before_decks
    assert {config["id"]: config for config in col.decks.all_config()} == before_configs

    check(presets, "Language Review", False)
    check(presets, "Travel Review", False)
    search.setText("Review")
    renamed = "Trips::Review Vocabulary"
    rename_deck(parent=desktop.mw, deck_id=extra, new_name=renamed).run_in_background()
    wait_until(lambda: renamed in by_name(contributions), "renamed source in the open picker")
    assert by_name(presets)["Default"].isHidden()
    assert by_name(presets)["Default"].checkState() == Qt.CheckState.Checked
    assert visible_presets() == ["Language Review", "Travel Review"]
    remove_decks(parent=desktop.mw, deck_ids=[extra], deck_name=renamed).run_in_background()
    wait_until(lambda: renamed not in by_name(contributions), "deleted source removed from picker")
    assert list(by_name(contributions)) == ["Languages"]

    search.clear()
    check(presets, "Default", False)
    previous_count = presets.count()
    nested_name = f"Shared Classes — Math (ID {math})"
    nested = col.decks.add_config_returning_id(nested_name)
    add_deck(col, "Geometry", nested)
    gui_hooks.operation_did_execute(OpChanges(deck=True, deck_config=True), None)
    wait_until(lambda: presets.count() == previous_count + 1, "new preset in the open picker")
    assert len(by_name(presets)) == presets.count(), "Generated ID labels must stay distinct"
    for label, path in (
        (f"Shared Classes — Math (ID {math})", "Math"),
        (f"{nested_name} (ID {nested})", "Geometry"),
    ):
        check(presets, label)
        assert list(by_name(contributions)) == [path]
        check(presets, label, False)

    finished = []
    picker.finished.connect(finished.append)
    desktop.switch_profile("Other Profile")
    assert finished

    assert not desktop.visible_window("Deck Preset Manager")
    picker = open_source_picker(desktop)
    assert not desktop.visible_window("Deck Preset Manager")
    assert list(by_name(rows(picker, "Source presets"))) == ["Default"]
    assert rows(picker, "Contributing decks").count() == 0
    check(rows(picker, "Source presets"), "Default")
    assert list(by_name(rows(picker, "Contributing decks"))) == ["Other Profile Deck"]
    finished = []
    picker.finished.connect(finished.append)
    picker.close()
    assert finished

    desktop.switch_profile("Inventory Test")


def _assert_source_paths(view, paths):
    assert [view.item(index).text() for index in range(view.count())] == paths


def source_fit(desktop: DesktopCheck):
    from anki_deck_preset_manager import source_fit, source_preview

    profile = "Source Fit Test"
    desktop.mw.pm.create(profile)
    desktop.switch_profile(profile)
    col = desktop.mw.col
    biology_preset = col.decks.add_config_returning_id("Biology source")
    biology = add_deck(col, "Biology", biology_preset)
    chemistry_preset = col.decks.add_config_returning_id("Chemistry source")
    chemistry = add_deck(col, "Chemistry", chemistry_preset)
    biology_child = add_deck(col, "Biology::Spring", DEFAULT_DECK_CONF_ID)
    chemistry_child = add_deck(col, "Chemistry::Spring", DEFAULT_DECK_CONF_ID)
    filtered = col.decks.new_deck_legacy(filtered=True)
    filtered["name"] = "Filtered"
    col.decks.add_deck_legacy(filtered)
    add_review_history(col, biology, long_interval_recall=0.30)
    add_review_history(col, chemistry, long_interval_recall=0.35)
    defaults = col.decks.get_deck_configs_for_update(biology).defaults.config
    expected = fit_fsrs(col, "deck:Biology OR deck:Chemistry", defaults).params

    def preset_ids():
        return {config["id"] for config in col.decks.all_config()}

    def assignments():
        return {deck["id"]: deck["conf"] for deck in col.decks.all() if not deck["dyn"]}

    before = preset_ids()
    old_assignments = assignments()
    assert not desktop.visible_window("Deck Preset Manager")
    picker = open_source_picker(desktop)
    assert not desktop.visible_window("Deck Preset Manager")
    buttons = {button.text(): button for button in picker.findChildren(QPushButton)}
    fit = buttons["Fit FSRS"]
    visualize = buttons["Visualize FSRS Schedule"]
    cancel = buttons["Cancel Fit"]
    save = buttons["Save Preset"]
    name = next(edit for edit in picker.findChildren(QLineEdit)
                if edit.accessibleName() == "Preset name")
    search = next(edit for edit in picker.findChildren(QLineEdit)
                  if edit.accessibleName() == "Search presets")
    select_all = buttons["Select all"]
    params = picker.findChild(QPlainTextEdit)
    targets = next(
        (combo for combo in picker.findChildren(QComboBox) if combo.accessibleName() == "Target deck"),
        None,
    )
    assert targets is not None, "A fitted preset needs an optional target deck picker"
    assert not fit.isEnabled() and not save.isVisible()
    assert visualize.isVisible() and not visualize.isEnabled()
    presets = next(
        view for view in picker.findChildren(QListWidget)
        if view.accessibleName() == "Source presets"
    )
    search.setText("sOuRcE")
    select_all.click()
    assert fit.isEnabled()
    search.clear()
    scope = next(
        view for view in picker.findChildren(QListWidget)
        if view.accessibleName() == "Contributing decks"
    )
    assert [scope.item(row).text() for row in range(scope.count())] == ["Biology", "Chemistry"]

    entered = Event()
    release = Event()

    def held_fit(collection, selection, shown):
        entered.set()
        assert release.wait(8)
        return source_fit.fit_sources(collection, selection, shown)

    with patch.object(source_preview, "fit_sources", side_effect=held_fit):
        fit.click()
        try:
            wait_until(entered.is_set, "fit to start in the background")
            assert cancel.isVisible() and not save.isVisible()
            cancel.click()
        finally:
            release.set()
        wait_until(fit.isEnabled, "cancelled fit to finish")
    assert not params.isVisible() and preset_ids() == before

    fit.click()
    wait_until(params.isVisible, "fit result to display")
    weights_text = ", ".join(f"{weight:.9g}" for weight in expected)
    assert params.toPlainText() == weights_text
    assert visualize.isEnabled()
    assert preset_ids() == before
    assert not save.isEnabled()
    assert targets.currentText() == "Leave unassigned"
    assert [targets.itemText(row) for row in range(targets.count())] == [
        "Leave unassigned", "Create new deck…", "Biology::Spring", "Chemistry::Spring", "Default",
    ]
    name.setText("Name retained while choosing")
    for label in ("Biology::Spring", "Chemistry::Spring"):
        targets.setCurrentText(label)
        assert targets.currentText() == label
        assert params.toPlainText() == weights_text and name.text() == "Name retained while choosing"

    def check_fit_preserved():
        _assert_source_paths(scope, ["Biology", "Chemistry"])
        assert params.toPlainText() == weights_text
        assert name.text() == "Name retained while choosing"
        assert targets.currentText() == "Chemistry::Spring"
        assert save.isEnabled()

    search.setText("cHeMiStRy")
    select_all.click()
    check_fit_preserved()
    search.setText("not a preset")
    assert not select_all.isEnabled()
    check_fit_preserved()
    desktop.check_window_transitions(picker, check_fit_preserved)
    assert params.isVisible()

    search.setText("Default")
    select_all.click()
    assert not params.isVisible() and not save.isEnabled()
    search.clear()
    next(presets.item(row) for row in range(presets.count())
         if presets.item(row).text() == "Default").setCheckState(Qt.CheckState.Unchecked)
    fit.click()
    wait_until(params.isVisible, "fit after restoring source checks")
    name.setText("Default")
    save.click()
    wait_until(save.isEnabled, "rejected duplicate name to allow editing")
    assert preset_ids() == before and params.isVisible()

    name.setText("Science classes")
    save.click()
    save.click()
    created = wait_until(lambda: preset_ids() - before, "one named preset saved")
    new_id, = created
    wait_until(fit.isEnabled, "picker to finish saving")
    preset = col._backend.get_deck_config(new_id)
    assert preset.name == "Science classes"
    assert preset.config.fsrs_params_6 == expected and preset.config.param_search == ""
    assert assignments() == old_assignments
    assert not col.decks.get_deck_configs_for_update(biology).fsrs

    fit.click()
    wait_until(params.isVisible, "second fit result")
    assert targets.currentText() == "Leave unassigned"
    name.setText("Spring term")
    targets.setCurrentText("Biology::Spring")
    # Edit without a UI refresh to exercise the queued save's own stale check.
    col.decks.rename(biology_child, "Biology::Updated Spring")
    save.click()
    wait_until(
        lambda: targets.currentIndex() == -1 and targets.isEnabled()
        and targets.findText("Biology::Updated Spring") >= 0,
        "the stale target to clear and refresh",
    )
    assert params.isVisible() and params.toPlainText() == weights_text
    assert name.text() == "Spring term" and not save.isEnabled()
    assert visualize.isEnabled()
    assert any(label.isVisible() and "Choose a target again" in label.text()
               for label in picker.findChildren(QLabel))
    assert preset_ids() == before | {new_id}
    targets.setCurrentText("Biology::Updated Spring")
    save.click()
    assigned_id, = wait_until(
        lambda: preset_ids() - before - {new_id}, "the refreshed target to be assigned",
    )
    wait_until(fit.isEnabled, "targeted save to finish")
    assert assignments() == {**old_assignments, biology_child: assigned_id}
    assert desktop.mw.col.decks.get_legacy(chemistry_child)["conf"] == DEFAULT_DECK_CONF_ID
    assert col._backend.get_deck_config(assigned_id).config.param_search == ""

    fit.click()
    wait_until(params.isVisible, "fit result before profile closes")
    name.setText("Another spring term")
    targets.setCurrentText("Chemistry::Spring")
    rename_deck(
        parent=desktop.mw, deck_id=chemistry_child, new_name="Chemistry::Summer",
    ).run_in_background()
    wait_until(
        lambda: targets.currentIndex() == -1 and targets.findText("Chemistry::Summer") >= 0,
        "the selected target invalidated by a live rename",
    )
    assert params.isVisible() and not save.isEnabled()
    assert name.text() == "Another spring term"
    finished = []
    picker.finished.connect(finished.append)
    desktop.switch_profile("Other Profile")
    assert finished
    desktop.switch_profile(profile)
    col = desktop.mw.col
    assert preset_ids() == before | {new_id, assigned_id}

    small_preset = col.decks.add_config_returning_id("Small source")
    small = add_deck(col, "Small class", small_preset)
    add_deck(col, "Leave unassigned", DEFAULT_DECK_CONF_ID)
    add_review_history(col, small, long_interval_recall=0.20, cards=1, reviews=2)
    assert not desktop.visible_window("Deck Preset Manager")
    picker = open_source_picker(desktop)
    assert not desktop.visible_window("Deck Preset Manager")
    presets = next(
        view for view in picker.findChildren(QListWidget) if view.accessibleName() == "Source presets"
    )
    next(presets.item(row) for row in range(presets.count())
         if presets.item(row).text() == "Small source").setCheckState(Qt.CheckState.Checked)
    next(button for button in picker.findChildren(QPushButton)
         if button.text() == "Fit FSRS").click()
    wait_until(
        lambda: any(label.isVisible() and label.text() == "Anki retained its default FSRS parameters."
                    for label in picker.findChildren(QLabel)),
        "the retained-default disclosure",
    )
    assert preset_ids() == before | {new_id, assigned_id, small_preset}
    targets = next(
        combo for combo in picker.findChildren(QComboBox) if combo.accessibleName() == "Target deck"
    )
    assert targets.currentText() == "Leave unassigned"
    assert targets.findText("Deck — Leave unassigned") > 0
    picker.close()
    desktop.switch_profile("Inventory Test")


def source_new_deck(desktop: DesktopCheck):
    profile = "New Deck Fit Test"
    desktop.mw.pm.create(profile)
    desktop.switch_profile(profile)
    col = desktop.mw.col
    source_preset = col.decks.add_config_returning_id("Fit source")
    source = add_deck(col, "Fit source deck", source_preset)
    add_review_history(col, source, long_interval_recall=0.20, cards=1, reviews=2)
    study = add_deck(col, "Study", DEFAULT_DECK_CONF_ID)
    add_deck(col, "Create new deck…", DEFAULT_DECK_CONF_ID)

    def decks():
        return {deck["id"]: deck for deck in col.decks.all()}

    def presets():
        return {config["id"] for config in col.decks.all_config()}

    original_decks = decks()
    original_presets = presets()
    assert not desktop.visible_window("Deck Preset Manager")
    picker = open_source_picker(desktop)
    assert not desktop.visible_window("Deck Preset Manager")
    sources = next(
        view for view in picker.findChildren(QListWidget) if view.accessibleName() == "Source presets"
    )
    next(sources.item(row) for row in range(sources.count())
         if sources.item(row).text() == "Fit source").setCheckState(Qt.CheckState.Checked)
    buttons = {button.text(): button for button in picker.findChildren(QPushButton)}
    buttons["Fit FSRS"].click()
    weights = picker.findChild(QPlainTextEdit)
    wait_until(weights.isVisible, "fitted result for a new target")
    original_weights = weights.toPlainText()
    targets = next(
        combo for combo in picker.findChildren(QComboBox) if combo.accessibleName() == "Target deck"
    )
    assert targets.currentText() == "Leave unassigned"
    assert targets.findText("Create new deck…") == 1, "The picker needs a create-new-deck option"
    assert targets.findText("Deck — Create new deck…") > 1
    fields = {field.accessibleName(): field for field in picker.findChildren(QLineEdit)}
    deck_name = fields["New deck name"]
    preset_name = fields["Preset name"]
    save = buttons["Save Preset"]

    assert not deck_name.isVisible()
    targets.setCurrentText("Create new deck…")
    assert deck_name.isVisible() and not save.isEnabled()
    deck_name.setText("  sTUDY :: Initial  ")
    assert preset_name.text() == "Study::Initial" and save.isEnabled()
    deck_name.clear()
    assert preset_name.text() == "" and not save.isEnabled()
    preset_name.setText("Fit for Physics")
    assert not save.isEnabled()
    deck_name.setText("Study::Collision")
    assert save.isEnabled()
    targets.setCurrentText("Deck — Study")
    assert not deck_name.isVisible()
    targets.setCurrentText("Leave unassigned")
    assert not deck_name.isVisible()
    targets.setCurrentText("Create new deck…")
    assert deck_name.isVisible() and deck_name.text() == "Study::Collision"
    assert weights.toPlainText() == original_weights
    assert decks() == original_decks and presets() == original_presets

    # The deck appeared while the picker was open, before Save reached Anki.
    add_deck(col, "Study::Collision", DEFAULT_DECK_CONF_ID)
    original_decks = decks()
    save.click()
    wait_until(
        lambda: any("already exists" in label.text() for label in picker.findChildren(QLabel)),
        "the deck collision to be reported",
    )
    assert weights.isVisible() and weights.toPlainText() == original_weights
    assert decks() == original_decks and presets() == original_presets

    deck_name.setText("::".join(["Study", *(f"Level {index}" for index in range(1, 13))]))
    save.click()
    wait_until(
        lambda: any("at most 11 new deck levels" in label.text()
                    for label in picker.findChildren(QLabel)),
        "the deck nesting limit to be reported",
    )
    assert weights.isVisible() and weights.toPlainText() == original_weights
    assert decks() == original_decks and presets() == original_presets

    deck_name.setText("Study::New parent::Physics")
    save.click()
    save.click()
    leaf = wait_until(lambda: col.decks.id_for_name("Study::New parent::Physics"), "nested deck creation")
    parent = col.decks.id_for_name("Study::New parent")
    wait_until(buttons["Fit FSRS"].isEnabled, "the save operation to finish")
    new_preset, = presets() - original_presets
    assert decks().keys() - original_decks.keys() == {parent, leaf}
    assert decks()[study] == original_decks[study]
    assert decks()[parent]["conf"] == DEFAULT_DECK_CONF_ID
    assert decks()[leaf]["conf"] == new_preset
    saved = col._backend.get_deck_config(new_preset)
    assert saved.name == "Fit for Physics" and saved.config.param_search == ""
    assert ", ".join(f"{weight:.9g}" for weight in saved.config.fsrs_params_6) == original_weights

    picker.close()
    changes = []

    def record_creation_operation(change, _initiator):
        if change.deck and change.deck_config:
            changes.append(change)

    gui_hooks.operation_did_execute.append(record_creation_operation)
    try:
        undo(parent=desktop.mw)
        wait_until(lambda: len(changes) == 1, "creation undone")
        assert decks() == original_decks and presets() == original_presets
        redo(parent=desktop.mw)
        wait_until(lambda: len(changes) == 2, "creation redone")
        assert col.decks.id_for_name("Study::New parent") == parent
        assert col.decks.id_for_name("Study::New parent::Physics") == leaf
        assert decks()[leaf]["conf"] == new_preset and presets() == original_presets | {new_preset}
    finally:
        gui_hooks.operation_did_execute.remove(record_creation_operation)
    desktop.switch_profile("Inventory Test")
