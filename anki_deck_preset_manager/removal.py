"""Validate and remove unused presets from the current collection."""

from datetime import datetime

from anki.collection import Collection, OpChanges
from anki.decks import DEFAULT_DECK_CONF_ID, DeckConfigId, DeckId, UpdateDeckConfigs

from .inventory import Preset, read_inventory


class StaleRemoval(Exception):
    def __init__(self, presets: tuple[Preset, ...]) -> None:
        self.presets = presets


def unused_presets(presets: tuple[Preset, ...]) -> tuple[Preset, ...]:
    return tuple(sorted(
        (preset for preset in presets if not preset.decks and preset.id != DEFAULT_DECK_CONF_ID),
        key=lambda preset: (preset.name.casefold(), preset.id),
    ))


def remove_unused_presets(col: Collection, checked: dict[DeckConfigId, str]) -> OpChanges:
    inventory = read_inventory(col)
    unused = unused_presets(inventory.presets)
    eligible = {preset.id: preset.name for preset in unused}
    if any(eligible.get(preset_id) != name for preset_id, name in checked.items()):
        raise StaleRemoval(unused)
    if not checked:
        return OpChanges()

    ordinary_decks = [deck for deck in col.decks.all() if not deck["dyn"]]
    retained = {preset.id for preset in inventory.presets if preset.id not in checked}
    if any(int(deck["conf"]) not in retained for deck in ordinary_decks):
        raise RuntimeError("A deck is assigned to a missing preset. Check its Deck Options.")

    # In normal mode, a target of zero selects no deck. Anki still requires a
    # preset in the request, and will normalize its old FSRS data and future
    # ignore-review dates. Use a retained preset that needs neither change.
    date = datetime.fromtimestamp(inventory.day_cutoff - 86_400).date().isoformat()
    for preset_id in sorted(retained):
        # The Deck Options getter populates FSRS 6 parameters from older values.
        # Request the stored protobuf so the mandatory preset can pass unchanged.
        anchor = col._backend.get_deck_config(preset_id)
        config = anchor.config
        if config.ignore_revlogs_before_date > date:
            continue
        if not config.fsrs_params_6 and (config.fsrs_params_5 or config.fsrs_params_4):
            continue
        break
    else:
        raise RuntimeError("Anki could not remove these presets without changing other preset settings.")

    # The same native transaction that removes the presets records the full
    # sync requirement for Undo/Redo. Pass through collection-wide Deck Options.
    options = col.decks.get_deck_configs_for_update(DeckId(ordinary_decks[0]["id"]))
    return col.decks.update_deck_configs(UpdateDeckConfigs(
        target_deck_id=0,
        configs=[anchor],
        removed_config_ids=checked.keys(),
        card_state_customizer=options.card_state_customizer,
        new_cards_ignore_review_limit=options.new_cards_ignore_review_limit,
        apply_all_parent_limits=options.apply_all_parent_limits,
        fsrs=options.fsrs,
        fsrs_health_check=options.fsrs_health_check,
    ))
