"""Store aggregate source choices in the local Anki profile."""

import json
from pathlib import Path

from anki.decks import DeckConfigId
from aqt.qt import QIODevice, QSaveFile


SavedGroups = dict[str, dict[DeckConfigId, str]]
GROUPS_FILENAME = "deck-preset-manager-source-groups.json"


def read_groups(path: Path) -> SavedGroups:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Expected saved groups by name.")

    groups: SavedGroups = {}
    for name, presets in data.items():
        if not name.strip() or not isinstance(presets, dict):
            raise ValueError("A saved group is invalid.")
        members = {}
        for key, preset_name in presets.items():
            if not isinstance(preset_name, str):
                raise ValueError("A saved preset name is invalid.")
            members[DeckConfigId(int(key))] = preset_name
        groups[name] = members
    return groups


def missing_presets_message(members: dict[DeckConfigId, str], available: set[DeckConfigId]) -> str:
    missing = sorted((name for key, name in members.items() if key not in available), key=str.casefold)
    return "Missing presets: " + ", ".join(missing) if missing else ""


def write_groups(path: Path, groups: SavedGroups) -> None:
    data = (json.dumps(groups, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    file = QSaveFile(str(path))
    if not file.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(file.errorString())
    if file.write(data) != len(data) or not file.commit():
        raise OSError(file.errorString())
