"""Save deck presets through native Deck Options without selecting a deck."""

from collections.abc import Sequence
from datetime import datetime
from math import isnan

from anki.collection import Collection, OpChanges
from anki.deck_config_pb2 import DeckConfig
from anki.decks import DeckConfigId, DeckId, UpdateDeckConfigs


def preset_for_update(col: Collection, preset_id: DeckConfigId) -> DeckConfig:
    raw = col._backend.get_deck_config(preset_id)
    # The protobuf accessor can normalize old values as it reads them.
    # Compare with storage before asking the native operation to save.
    stored = DeckConfig.Config.FromString(
        bytes(col.db.scalar("select config from deck_config where id = ?", preset_id))
    )
    settings = raw.config
    today = datetime.fromtimestamp(col.sched.day_cutoff - 86_400).date().isoformat()
    if (
        settings != stored
        or settings.ignore_revlogs_before_date > today
        or (not settings.fsrs_params_6 and (settings.fsrs_params_4 or settings.fsrs_params_5))
    ):
        raise RuntimeError(f"Anki would change other preset settings when saving “{raw.name}”.")
    return raw


def save_presets(col: Collection, configs: Sequence[DeckConfig]) -> OpChanges:
    ordinary = [deck for deck in col.decks.all() if not deck["dyn"]]
    used = {int(deck["conf"]) for deck in ordinary}
    if used.difference(config["id"] for config in col.decks.all_config()):
        raise RuntimeError("A deck is assigned to a missing preset. Check its Deck Options.")

    if not ordinary:
        raise RuntimeError("Anki needs an ordinary deck to read the collection’s Deck Options.")
    options = col.decks.get_deck_configs_for_update(DeckId(ordinary[0]["id"]))
    # Native Deck Options compares these fields for every assigned preset.
    # NaN compares unequal to itself and can cause a scheduling update even
    # on a deck whose preset is outside the rename batch.
    for entry in options.all_config:
        preset = entry.config
        if preset.id not in used:
            continue
        settings = preset.config
        checked = (settings.learn_steps, settings.relearn_steps, settings.fsrs_params_6)
        if any(isnan(value) for field in checked for value in field):
            raise RuntimeError(
                f"Anki would update card scheduling for decks using “{preset.name}”. "
                "Check that preset’s Deck Options."
            )

    # The legacy deck read casts retention to an integer, mapping NaN to
    # zero. Check the native value in that case.
    for deck in ordinary:
        if deck.get("desiredRetention") != 0:
            continue
        normal = col._backend.get_deck(deck["id"]).normal
        if isnan(normal.desired_retention):
            raise RuntimeError(
                f"Anki would update card scheduling for “{deck['name']}”. Check its Deck Options."
            )

    # Target zero in normal mode selects no deck. Anki saves the whole batch in
    # one undoable transaction and keeps the effective collection-wide options.
    return col.decks.update_deck_configs(UpdateDeckConfigs(
        target_deck_id=0,
        configs=configs,
        card_state_customizer=options.card_state_customizer,
        new_cards_ignore_review_limit=options.new_cards_ignore_review_limit,
        apply_all_parent_limits=options.apply_all_parent_limits,
        fsrs=options.fsrs,
        fsrs_health_check=options.fsrs_health_check,
    ))
