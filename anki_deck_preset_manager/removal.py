"""Validate and remove unused presets from the current collection."""

from dataclasses import dataclass
from datetime import datetime

from anki.collection import Collection, OpChanges
from anki.deck_config_pb2 import DeckConfig
from anki.decks import DEFAULT_DECK_CONF_ID, DeckConfigId, DeckId, UpdateDeckConfigs

from .inventory import Inventory, Preset, read_inventory


@dataclass(frozen=True)
class WeightCopy:
    preset_id: DeckConfigId
    name: str
    weights: tuple[float, ...]


@dataclass(frozen=True)
class _KeptPreset:
    config: DeckConfig
    copy: WeightCopy | None


@dataclass(frozen=True)
class RemovalPreview:
    presets: tuple[Preset, ...]
    _kept_candidates: tuple[_KeptPreset, ...]

    def _kept_preset(self, checked: dict[DeckConfigId, str]) -> _KeptPreset | None:
        return next(
            (candidate for candidate in self._kept_candidates if candidate.config.id not in checked),
            None,
        )

    def weight_copy(self, checked: dict[DeckConfigId, str]) -> WeightCopy | None:
        kept = self._kept_preset(checked) if checked else None
        return kept.copy if kept is not None else None


class StaleRemoval(Exception):
    def __init__(self, preview: RemovalPreview) -> None:
        self.preview = preview


def unused_presets(presets: tuple[Preset, ...]) -> tuple[Preset, ...]:
    return tuple(sorted(
        (preset for preset in presets if not preset.decks and preset.id != DEFAULT_DECK_CONF_ID),
        key=lambda preset: (preset.name.casefold(), preset.id),
    ))


def read_removal_preview(col: Collection) -> RemovalPreview:
    return _removal_preview(col, read_inventory(col))


def _removal_preview(col: Collection, inventory: Inventory) -> RemovalPreview:
    date = datetime.fromtimestamp(inventory.day_cutoff - 86_400).date().isoformat()
    unchanged = []
    copies = []
    for preset_id in sorted(preset.id for preset in inventory.presets):
        # Deck Options pre-fills FSRS 6 from older values. Use the stored
        # protobuf to distinguish an unchanged save from a weight copy.
        raw = col._backend.get_deck_config(preset_id)
        config = raw.config
        if raw.id != preset_id or config.ignore_revlogs_before_date > date:
            continue
        legacy = config.fsrs_params_5 or config.fsrs_params_4
        if not config.fsrs_params_6 and legacy:
            copies.append(_KeptPreset(raw, WeightCopy(preset_id, raw.name, tuple(legacy))))
        else:
            unchanged.append(_KeptPreset(raw, None))
    return RemovalPreview(unused_presets(inventory.presets), tuple(unchanged + copies))


def remove_unused_presets(
    col: Collection,
    checked: dict[DeckConfigId, str],
    confirmed_copy: WeightCopy | None = None,
) -> OpChanges:
    if not checked:
        return OpChanges()

    inventory = read_inventory(col)
    preview = _removal_preview(col, inventory)
    eligible = {preset.id: preset.name for preset in preview.presets}
    if any(eligible.get(preset_id) != name for preset_id, name in checked.items()):
        raise StaleRemoval(preview)
    if preview.weight_copy(checked) != confirmed_copy:
        raise StaleRemoval(preview)

    ordinary_decks = [deck for deck in col.decks.all() if not deck["dyn"]]
    retained = {preset.id for preset in inventory.presets if preset.id not in checked}
    if any(int(deck["conf"]) not in retained for deck in ordinary_decks):
        raise RuntimeError("A deck is assigned to a missing preset. Check its Deck Options.")

    kept = preview._kept_preset(checked)
    if kept is None:
        raise RuntimeError(
            "Anki could not remove these presets without changing other preset settings, "
            "such as a future date for ignoring reviews."
        )
    if kept.copy is not None:
        kept.config.config.fsrs_params_6.extend(kept.copy.weights)

    # Normal mode with target zero selects no deck. The same native transaction
    # records the full sync requirement for Undo/Redo and preserves current
    # collection-wide Deck Options.
    options = col.decks.get_deck_configs_for_update(DeckId(ordinary_decks[0]["id"]))
    return col.decks.update_deck_configs(UpdateDeckConfigs(
        target_deck_id=0,
        configs=[kept.config],
        removed_config_ids=checked.keys(),
        card_state_customizer=options.card_state_customizer,
        new_cards_ignore_review_limit=options.new_cards_ignore_review_limit,
        apply_all_parent_limits=options.apply_all_parent_limits,
        fsrs=options.fsrs,
        fsrs_health_check=options.fsrs_health_check,
    ))
