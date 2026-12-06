"""Run from this checkout using the Anki runtime and a fresh application base."""
from pathlib import Path
import shutil
import sys
import time
import traceback

import anki.lang
from anki.collection import Collection
from anki.utils import point_version
import aqt
from aqt.profiles import ProfileManager
from aqt.qt import QLabel, QTableWidget, QTimer

from tests.fixtures import add_example


def main() -> int:
    assert point_version() == 260905
    base = Path(sys.argv[1]).resolve()
    base.mkdir(parents=True)
    anki.lang.set_lang(anki.lang.get_def_lang("en")[1])
    pm = ProfileManager(base)
    pm.setupMeta()
    pm.create("Inventory Test")
    pm.openProfile("Inventory Test")
    pm.save()
    col = Collection(pm.collectionPath())
    add_example(col)
    col.close()
    shutil.copytree(
        Path(__file__).resolve().parents[1] / "anki_deck_preset_manager",
        Path(pm.addonFolder()) / "anki_deck_preset_manager",
        dirs_exist_ok=False,
    )
    app = aqt._run(["anki", "-b", str(base), "-p", "Inventory Test", "-l", "en"], exec=False)
    assert app is not None

    def wait_until(condition, description):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            app.processEvents()
            if value := condition():
                return value
            time.sleep(0.02)
        raise AssertionError(f"Timed out waiting for {description}")

    status = 1

    def check():
        nonlocal status
        try:
            mw = aqt.mw
            wait_until(lambda: mw.col, "the test collection")
            assert Path(mw.col.path).is_relative_to(base)
            action = next(
                action for action in mw.form.menuTools.actions()
                if action.text() == "Deck Preset Manager"
            )
            action.trigger()
            dialog = wait_until(
                lambda: next(
                    (window for window in app.topLevelWidgets()
                     if window.windowTitle() == "Deck Preset Manager" and window.isVisible()),
                    None,
                ),
                "the inventory",
            )
            tables = {table.accessibleName(): table for table in dialog.findChildren(QTableWidget)}
            presets, details = tables["Presets"], tables["Assigned decks"]
            try:
                wait_until(lambda: presets.rowCount() == 4, "the preset snapshot")
            except AssertionError as error:
                labels = [(label.text(), label.toolTip()) for label in dialog.findChildren(QLabel)]
                raise AssertionError(f"Preset rows: {presets.rowCount()}. Labels: {labels}") from error
            assert [presets.item(row, 0).text() for row in range(4)] == [
                "Default", "Language Review", "Travel Review", "Unassigned",
            ]
            assert [presets.item(row, 1).text() for row in range(4)] == ["1", "2", "2", "0"]
            assert presets.currentRow() == 0
            assert details.item(0, 0).text() == "Languages"
            presets.selectRow(1)
            assert [details.item(row, 0).text() for row in range(2)] == [
                "Languages::French", "Languages::French::Vocabulary",
            ]
            assert details.item(0, 1).text() == "This deck: 15\nToday only: 5"
            assert details.item(1, 1).text() == "Uses preset"
            dialog.close()
            print(f"Anki {aqt.appVersion} inventory check passed", flush=True)
            status = 0
        except Exception:
            traceback.print_exc()
        finally:
            app.quit()

    QTimer.singleShot(100, check)
    app.exec()
    return status


if __name__ == "__main__":
    sys.exit(main())
