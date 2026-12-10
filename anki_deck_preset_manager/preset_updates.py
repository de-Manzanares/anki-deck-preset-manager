"""Save deck presets through native Deck Options without selecting a deck."""

from collections.abc import Callable, Sequence
from datetime import datetime
from math import isnan

from anki.collection import Collection, OpChanges
from anki.deck_config_pb2 import DeckConfig, DeckConfigsForUpdate
from anki.decks import DeckConfigId, DeckId, UpdateDeckConfigs
from anki.errors import InvalidInput


_PRESET_SAVE_SETTINGS = (
    "cardStateCustomizer", "newCardsIgnoreReviewLimit", "applyAllParentLimits", "fsrsHealthCheck",
)
_MISSING = object()


def cutoff_is_after_study_date(col: Collection, cutoff: str) -> bool:
    today = datetime.fromtimestamp(col.sched.day_cutoff - 86_400).date().isoformat()
    return cutoff > today


def preset_for_update(col: Collection, preset_id: DeckConfigId) -> DeckConfig:
    raw = col._backend.get_deck_config(preset_id)
    # The protobuf accessor can normalize old values as it reads them.
    # Compare with storage before asking the native operation to save.
    stored = DeckConfig.Config.FromString(
        bytes(col.db.scalar("select config from deck_config where id = ?", preset_id))
    )
    settings = raw.config
    cutoff_in_future = cutoff_is_after_study_date(col, settings.ignore_revlogs_before_date)
    if (
        settings != stored
        or cutoff_in_future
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

    return col.decks.update_deck_configs(preset_save_request(options, configs))


def preset_save_request(
    options: DeckConfigsForUpdate, configs: Sequence[DeckConfig],
) -> UpdateDeckConfigs:
    """Save presets in normal mode without changing deck assignments."""
    # Target zero selects no deck. Pass the effective collection-wide
    # options back so the same transaction keeps them in effect.
    return UpdateDeckConfigs(
        target_deck_id=0,
        configs=configs,
        card_state_customizer=options.card_state_customizer,
        new_cards_ignore_review_limit=options.new_cards_ignore_review_limit,
        apply_all_parent_limits=options.apply_all_parent_limits,
        fsrs=options.fsrs,
        fsrs_health_check=options.fsrs_health_check,
    )


def save_preserving_collection_options(
    col: Collection, undo_step: int, save: Callable[[], OpChanges],
) -> OpChanges:
    originals = {key: col.get_config(key, _MISSING) for key in _PRESET_SAVE_SETTINGS}
    changes = save()
    col.merge_undo_entries(undo_step)
    # Native Deck Options writes effective defaults even when the keys were
    # absent. Restore their exact values in the same undo step as the preset.
    for key, original in originals.items():
        if col.get_config(key, _MISSING) == original:
            continue
        if original is _MISSING:
            col.remove_config(key)
        else:
            col.set_config(key, original, undoable=True)
        col.merge_undo_entries(undo_step)
    changes.config = False
    return changes


def save_preset_only(col: Collection, preset: DeckConfig, undo_title: str) -> OpChanges:
    step = None
    changes = None

    def apply() -> None:
        nonlocal step, changes
        step = col.add_custom_undo_entry(undo_title)
        try:
            changes = save_preserving_collection_options(col, step, lambda: save_presets(col, [preset]))
        except Exception:
            discard_failed_undo_step(col, step)
            raise

    try:
        col.db.transact(apply)
    except Exception:
        if changes is not None and step is not None:
            # The outer transaction failed after the native write succeeded.
            # Remove the in-memory undo step without writing to the collection.
            rollback_native_writes(col, lambda: discard_failed_undo_step(col, step))
        raise
    assert changes is not None
    return changes


def discard_failed_undo_step(col: Collection, step: int) -> None:
    try:
        col.merge_undo_entries(step)
    except InvalidInput:
        # A failed native write already dropped this checkpoint.
        return
    col.undo()
    # An undoable no-op clears the failed operation from Redo without changing the
    # active deck. The surrounding DB transaction restores persistent state.
    col.set_config("curDeck", col.get_config("curDeck"), undoable=True)


class _RollbackNativeWrites(Exception):
    """Signal that only the operation's in-memory effects should remain."""


def rollback_native_writes(col: Collection, op: Callable[[], object]) -> None:
    def run() -> None:
        op()
        raise _RollbackNativeWrites

    try:
        col.db.transact(run)
    except _RollbackNativeWrites:
        pass
