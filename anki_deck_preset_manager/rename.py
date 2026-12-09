"""Choose deck-derived names and apply a batch in one Anki operation."""

from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from anki.collection import Collection, OpChanges
from anki.decks import DEFAULT_DECK_CONF_ID, DeckConfigId, DeckId

from .inventory import Preset, read_inventory
from .preset_updates import preset_for_update, save_presets


@dataclass(frozen=True)
class DeckSource:
    id: DeckId
    path: str


@dataclass(frozen=True)
class RenameRow:
    id: DeckConfigId
    name: str
    sources: tuple[DeckSource, ...]
    assigned: tuple[DeckSource, ...]


@dataclass(frozen=True)
class RenameChoice:
    source_id: DeckId
    name: str


@dataclass(frozen=True)
class RenamePreview:
    rows: tuple[RenameRow, ...]
    names: dict[DeckConfigId, str]

    def proposed_names(self, choices: dict[DeckConfigId, RenameChoice]) -> dict[DeckConfigId, str]:
        proposed = {}
        rows = {row.id: row for row in self.rows}
        for preset_id, choice in choices.items():
            row = rows.get(preset_id)
            if row is None or all(source.id != choice.source_id for source in row.sources):
                raise ValueError("Choose an assigned deck for each preset you want to rename.")
            name = choice.name
            if name == row.name:
                continue
            if not name.strip():
                raise ValueError(f"Enter a proposed name for “{row.name}” or skip that preset.")
            proposed[preset_id] = name
        counts = Counter(name.casefold() for name in (self.names | proposed).values())
        for name in proposed.values():
            if counts[name.casefold()] > 1:
                raise ValueError(f"The name “{name}” is already in use in the resulting preset list.")
        return proposed


class StaleRename(Exception):
    def __init__(self, preview: RenamePreview) -> None:
        self.preview = preview


def _rename_row(preset: Preset) -> RenameRow:
    assigned = tuple(DeckSource(deck.id, deck.path) for deck in preset.decks)
    paths = {deck.path.casefold() for deck in assigned}
    sources = []
    for deck in assigned:
        components = deck.path.casefold().split("::")
        if not any("::".join(components[:depth]) in paths for depth in range(1, len(components))):
            sources.append(deck)
    return RenameRow(preset.id, preset.name, tuple(sources), assigned)


def eligible_rename_rows(presets: Iterable[Preset]) -> Iterator[RenameRow]:
    for preset in presets:
        if not preset.decks or preset.id == DEFAULT_DECK_CONF_ID:
            continue
        row = _rename_row(preset)
        if all(source.path != preset.name for source in row.sources):
            yield row


def read_rename_preview(col: Collection) -> RenamePreview:
    presets = sorted(read_inventory(col).presets, key=lambda preset: (preset.name.casefold(), preset.id))
    return RenamePreview(
        tuple(eligible_rename_rows(presets)), {preset.id: preset.name for preset in presets},
    )


def rename_presets(
    col: Collection,
    snapshot: RenamePreview,
    choices: dict[DeckConfigId, RenameChoice],
) -> OpChanges:
    proposed = snapshot.proposed_names(choices)
    if not proposed:
        return OpChanges()

    current = read_rename_preview(col)
    old_rows = {row.id: row for row in snapshot.rows}
    new_rows = {row.id: row for row in current.rows}
    if any(old_rows[preset_id] != new_rows.get(preset_id) for preset_id in proposed):
        raise StaleRename(current)
    try:
        current.proposed_names({preset_id: choices[preset_id] for preset_id in proposed})
    except ValueError as error:
        raise StaleRename(current) from error

    configs = []
    for preset_id, name in proposed.items():
        config = preset_for_update(col, preset_id)
        config.name = name
        configs.append(config)
    return save_presets(col, configs)
