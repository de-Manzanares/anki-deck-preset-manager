#!/usr/bin/env python3
"""Build the Deck Preset Manager archive from committed files at HEAD."""

import argparse
import ast
import hashlib
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZipInfo


PACKAGE = "anki_deck_preset_manager"
# Every tracked package file needs a decision. Developer scripts, tests,
# and repository documentation live outside the package.
EXCLUSIONS = frozenset({"meta.json"})
RUNTIME_FILES = frozenset({
    "__init__.py", "config.json", "registration.py", "session.py", "browser.py", "browser_view.py", "inventory.py", "removal.py", "removal_dialog.py",
    "rename.py", "rename_dialog.py", "forecast.py", "forecast_chart.py", "forecast_chart.js",
    "forecast_dialog.py", "forecast_view.py", "forecast_fsrs.py", "forecast_snapshot.py",
    "native_histogram.py", "native_histogram.js", "admitted_chart.py", "admitted_chart.js",
    "new_cards_admitted.py", "new_cards_admitted_dialog.py", "new_card_timeline_dialog.py",
    "move.py", "move_dialog.py", "new_card_rates.py", "preset_list.py", "preset_updates.py", "rate_widgets.py",
    "report_refresh.py", "review_history.py", "source_fit.py", "source_groups.py", "source_preview.py", "table_widgets.py",
    "LICENSE", "NOTICE",
    "_fsrs/__init__.py", "_fsrs/card.py", "_fsrs/rating.py", "_fsrs/review_log.py",
    "_fsrs/scheduler.py", "_fsrs/state.py", "_fsrs/LICENSE",
})


def committed_files(commit: str) -> dict[str, bytes]:
    paths = subprocess.check_output(
        ["git", "ls-tree", "-r", "--name-only", "-z", commit],
    ).decode().split("\0")
    files = {}
    for path in paths:
        if "__pycache__" in Path(path).parts or path.endswith((".pyc", ".pyo")):
            raise ValueError(f"Tracked Python cache: {path}")
        if path.startswith(PACKAGE + "/"):
            name = path.removeprefix(PACKAGE + "/")
            if name not in EXCLUSIONS:
                files[name] = subprocess.check_output(["git", "show", f"{commit}:{path}"])
    return files


def package_version(files: dict[str, bytes]) -> str:
    versions = [
        ast.literal_eval(statement.value)
        for statement in ast.parse(files["__init__.py"]).body
        if isinstance(statement, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "__version__"
                for target in statement.targets)
    ]
    if len(versions) != 1 or not isinstance(versions[0], str):
        raise ValueError("Expected a single committed __version__")
    return versions[0]


def build(files: dict[str, bytes], version: str, directory: Path) -> Path:
    if differences := RUNTIME_FILES ^ files.keys():
        raise ValueError(f"Runtime file list differs from package: {sorted(differences)}")
    if version != package_version(files):
        raise ValueError(f"Requested version {version} differs from committed __version__")
    if json.loads(files["config.json"]).get("deck_layout") not in ("nested", "flat"):
        raise ValueError("Invalid default deck layout")
    for name in ("LICENSE", "NOTICE", "_fsrs/LICENSE"):
        if not files[name].strip():
            raise ValueError(f"Empty {name}")
    manifest = {"package": PACKAGE, "name": "Deck Preset Manager", "human_version": version}
    contents = {**files, "manifest.json": (json.dumps(manifest, indent=2) + "\n").encode()}
    directory.mkdir(parents=True, exist_ok=True)
    artifact = directory / f"deck-preset-manager-{version}.ankiaddon"
    with ZipFile(artifact, "x") as archive:
        for name, data in sorted(contents.items()):
            entry = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data)

    with ZipFile(artifact) as archive:
        if archive.testzip() is not None or archive.namelist() != sorted(contents):
            raise ValueError("Archive integrity or layout check failed")
    return artifact


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    commit = subprocess.check_output(["git", "rev-parse", "--verify", "HEAD^{commit}"], text=True).strip()
    artifact = build(committed_files(commit), args.version, args.directory)
    print(commit)
    print(f"{hashlib.sha256(artifact.read_bytes()).hexdigest()}  {artifact}")


if __name__ == "__main__":
    main()
