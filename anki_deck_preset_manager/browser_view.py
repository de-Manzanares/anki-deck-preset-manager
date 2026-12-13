"""Filter and order the browser’s preset rows independently of Qt."""

from dataclasses import dataclass

from anki.decks import DeckConfigId

from .inventory import Preset


@dataclass(frozen=True)
class PresetRows:
    visible: tuple[Preset, ...]
    selected: int | None
    clear_search: bool


def preset_rows(
    presets: tuple[Preset, ...],
    card_counts: dict[DeckConfigId, int],
    search: str,
    column: int,
    ascending: bool,
    selected: DeckConfigId | None,
    moved: DeckConfigId | None,
) -> PresetRows:
    query = search.strip().casefold()
    visible = [preset for preset in presets if _matches_preset(preset, query)]
    clear_search = False
    if moved is not None:
        selected = moved
        if any(preset.id == moved for preset in presets) and not any(preset.id == moved for preset in visible):
            clear_search = True
            visible = list(presets)

    # Stable sorts preserve ascending IDs across equal names in either direction.
    visible.sort(key=lambda preset: preset.id)
    visible.sort(key=lambda preset: preset.name.casefold(), reverse=column == 0 and not ascending)
    if column == 1:
        visible.sort(key=lambda preset: len(preset.decks), reverse=not ascending)
    elif column == 2:
        visible.sort(key=lambda preset: card_counts[preset.id], reverse=not ascending)
    selected_row = next((row for row, preset in enumerate(visible) if preset.id == selected),
                        0 if visible else None)
    return PresetRows(tuple(visible), selected_row, clear_search)


def _matches_preset(preset: Preset, query: str) -> bool:
    return query in preset.name.casefold() or any(query in deck.path.casefold() for deck in preset.decks)
