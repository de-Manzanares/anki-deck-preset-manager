"""Fit a new preset to a previewed set of ordinary decks."""

from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import accumulate, takewhile
from math import isfinite, isnan
from unicodedata import category, normalize

from anki.collection import Collection, OpChanges
from anki.deck_config_pb2 import DeckConfig, DeckConfigsForUpdate
from anki.decks import DeckConfigId, DeckDict, DeckId, UpdateDeckConfigs
from anki.errors import InvalidInput

from .inventory import SourceDeck, source_decks_for
from .preset_updates import cutoff_is_after_study_date


DeckScope = tuple[tuple[DeckId, str], ...]
MAX_NEW_DECK_LEVELS = 11


def source_scope(
    decks: tuple[SourceDeck, ...], preset_ids: frozenset[DeckConfigId],
) -> DeckScope:
    return tuple((deck.id, deck.path) for deck in decks if deck.preset_id in preset_ids)


class StaleSourceScope(ValueError):
    """The current source selection differs from the scope the user reviewed."""


class StaleTargetDeck(ValueError):
    """The selected target no longer matches the available target decks."""


class DuplicatePresetName(ValueError):
    """The name is occupied in the preset inventory used to validate the save."""

    def __init__(self, name: str, existing_names: frozenset[str]) -> None:
        super().__init__(f"The preset name “{name}” is already in use.")
        self.existing_names = existing_names


TARGET_CHANGED = "The target deck changed. Choose a target again or select Leave unassigned."
_MISSING_PRESET = "A deck is assigned to a missing preset. Check its Deck Options."


def available_targets(decks: tuple[SourceDeck, ...], scope: DeckScope) -> tuple[SourceDeck, ...]:
    source_ids = {deck_id for deck_id, _ in scope}
    return tuple(deck for deck in decks if deck.id not in source_ids)


def _check_scope(
    decks: tuple[SourceDeck, ...], preset_ids: frozenset[DeckConfigId], scope: DeckScope,
) -> None:
    if not scope:
        raise ValueError("Choose at least one contributing deck.")
    if source_scope(decks, preset_ids) != scope:
        raise StaleSourceScope("The source decks changed. Review the current scope and fit it again.")


@dataclass(frozen=True)
class SourceFit:
    preset_ids: frozenset[DeckConfigId]
    scope: DeckScope
    defaults: DeckConfig.Config
    parameters: tuple[float, ...]

    @property
    def retained_defaults(self) -> bool:
        return self.parameters == tuple(self.defaults.fsrs_params_6)


@dataclass(frozen=True)
class SavedSourceFit:
    changes: OpChanges
    name: str


def fit_sources(
    col: Collection, preset_ids: frozenset[DeckConfigId], scope: DeckScope,
) -> SourceFit:
    _check_scope(source_decks_for(col.decks.all()), preset_ids, scope)
    defaults = col.decks.get_deck_configs_for_update(scope[0][0]).defaults.config
    cutoff = defaults.ignore_revlogs_before_date
    cutoff_ms = int(
        datetime.fromisoformat(cutoff).replace(tzinfo=timezone.utc).timestamp() * 1000
    ) if cutoff else 0
    steps = takewhile(lambda minutes: minutes < 1440, accumulate(defaults.relearn_steps))
    # did: matches only these deck IDs, including cards temporarily in a filtered deck.
    ids = ",".join(str(deck_id) for deck_id, _ in scope)
    fit = col._backend.compute_fsrs_params(
        search=f"did:{ids} -is:suspended",
        current_params=defaults.fsrs_params_6,
        ignore_revlogs_before_ms=cutoff_ms,
        num_of_relearning_steps=sum(1 for _ in steps),
        health_check=False,
    )
    if not fit.fsrs_items:
        raise ValueError("No usable review history was found in the contributing decks.")
    parameters = tuple(fit.params)
    if (
        not parameters or len(parameters) != len(defaults.fsrs_params_6)
        or any(not isfinite(parameter) for parameter in parameters)
    ):
        raise ValueError("Anki did not return usable FSRS parameters.")
    return SourceFit(preset_ids, scope, defaults, parameters)


def _check_save_safety(
    col: Collection, decks: list[DeckDict], options: DeckConfigsForUpdate,
) -> None:
    # Native Deck Options will repair missing assignments or may recompute
    # scheduling if an existing NaN compares unequal to itself.
    configs = {entry.config.id: entry.config for entry in options.all_config}
    for deck in decks:
        if deck["dyn"]:
            continue
        preset = configs.get(int(deck["conf"]))
        if preset is None:
            raise ValueError(_MISSING_PRESET)
        settings = preset.config
        compared = (settings.learn_steps, settings.relearn_steps, settings.fsrs_params_6)
        if (
            isnan(settings.desired_retention)
            or any(isnan(value) for values in compared for value in values)
            or (
                deck.get("desiredRetention") == 0
                and isnan(col._backend.get_deck(deck["id"]).normal.desired_retention)
            )
        ):
            raise ValueError(f"Check the scheduling settings for “{preset.name}” in Deck Options.")


def _target_preset_settings(col: Collection, target: SourceDeck) -> DeckConfig.Config:
    current = col._backend.get_deck_config(target.preset_id)
    if current.id != target.preset_id:
        raise ValueError(_MISSING_PRESET)
    cutoff = current.config.ignore_revlogs_before_date
    if cutoff:
        def check_cutoff() -> None:
            if cutoff_is_after_study_date(col, cutoff):
                raise ValueError(
                    f"Set a review history cutoff on or before the current study date in Deck Options "
                    f"for “{current.name}”, or choose another target or Leave unassigned."
                )

        # Anki can initialize timing settings during a read. Roll them back on rejection.
        col.db.transact(check_cutoff)
    return current.config


def new_deck_name_parts(name: str) -> list[str]:
    return [normalize("NFC", part.strip()) for part in name.split("::")]


def _new_deck_path(col: Collection, name: str) -> str:
    parts = new_deck_name_parts(name)
    if any(category(character) == "Cc" for character in name) or any(
        not part or part.startswith(":") or part.endswith(":") for part in parts
    ):
        raise ValueError("Enter a valid deck path with nonempty names separated by ::.")

    path = ""
    missing_levels = 0
    for index, part in enumerate(parts):
        path = f"{path}::{part}" if path else part
        deck_id = col.decks.id_for_name(path)
        if deck_id is None:
            missing_levels += 1
            continue
        missing_levels = 0
        if index == len(parts) - 1:
            raise ValueError(f"A deck named “{path}” already exists.")
        existing = col.decks.get_legacy(deck_id)
        if existing is None:
            raise ValueError("A parent deck changed. Check the deck path and try again.")
        if existing["dyn"]:
            raise ValueError(
                f"Anki cannot create a child deck under the filtered deck “{existing['name']}”."
            )
        path = existing["name"]

    # Anki limits how many levels one Add Deck call may create below the last existing parent.
    if missing_levels > MAX_NEW_DECK_LEVELS:
        raise ValueError(f"Anki can create at most {MAX_NEW_DECK_LEVELS} new deck levels at once.")
    return path


def _discard_creation_undo(col: Collection, step: int) -> None:
    try:
        col.merge_undo_entries(step)
    except InvalidInput:
        # A failed native operation can clear the group itself.
        return
    col.undo()
    # Clear Redo without introducing a change to the active deck.
    col.set_config("curDeck", col.get_config("curDeck"), undoable=True)


def _save_with_new_deck(
    col: Collection, path: str, existing_ids: set[int], request: UpdateDeckConfigs,
) -> OpChanges:
    backend = col._backend
    step = None
    created = None
    # Keep failed Undo entries recoverable while their rows still exist. DBProxy
    # would roll back the database before returning an outer commit failure.
    backend.db_begin()
    try:
        step = col.add_custom_undo_entry("Create deck and save fitted preset")
        created = DeckId(col.decks.add_normal_deck_with_name(path).id)
        deck = col.decks.get_legacy(created)
        if created in existing_ids or deck is None or deck["dyn"] or deck["name"] != path:
            raise ValueError(f"Anki could not create the exact deck path “{path}”.")
        request.target_deck_id = created
        col.decks.update_deck_configs(request)
        changes = col.merge_undo_entries(step)
        backend.db_commit()
        return changes
    except BaseException:
        try:
            # If the database already rolled back, don't undo writes to missing rows.
            if step is not None and (created is None or col.decks.get_legacy(created) is not None):
                _discard_creation_undo(col, step)
        finally:
            backend.db_rollback()
        raise


def preset_name_key(name: str) -> str:
    return normalize("NFC", name).casefold()


def save_source_fit(
    col: Collection, draft: SourceFit, name: str, *, target: SourceDeck | None = None,
    new_deck_name: str | None = None,
) -> OpChanges:
    return save_source_fit_with_name(
        col, draft, name, target=target, new_deck_name=new_deck_name,
    ).changes


def save_source_fit_with_name(
    col: Collection, draft: SourceFit, name: str | None, *, target: SourceDeck | None = None,
    new_deck_name: str | None = None, automatic_existing_name: bool = False,
) -> SavedSourceFit:
    """Save the fit and return its final name. None uses the new deck's path."""
    if name is not None:
        name = normalize("NFC", name.strip())
        checked_text = name
        if automatic_existing_name and target is not None:
            # Anki has already validated the native path. Check any added text.
            checked_text = name.removeprefix(normalize("NFC", target.path))
        if not name or any(category(character) == "Cc" for character in checked_text):
            raise ValueError("Enter a nonempty preset name without control characters.")
    decks = col.decks.all()
    ordinary = source_decks_for(decks)
    _check_scope(ordinary, draft.preset_ids, draft.scope)
    if target is not None:
        if new_deck_name is not None:
            raise ValueError("Choose one target deck.")
        if target not in available_targets(ordinary, draft.scope):
            raise StaleTargetDeck(TARGET_CHANGED)
    path = None
    if name is None:
        if new_deck_name is None:
            raise ValueError("Choose a new deck to use its path as the preset name.")
        path = _new_deck_path(col, new_deck_name)
        name = path
    settings = _target_preset_settings(col, target) if target else draft.defaults
    options = col.decks.get_deck_configs_for_update(target.id if target else draft.scope[0][0])
    existing_names = frozenset(preset_name_key(entry.config.name) for entry in options.all_config)
    if preset_name_key(name) in existing_names:
        raise DuplicatePresetName(name, existing_names)

    _check_save_safety(col, decks, options)
    if path is None and new_deck_name is not None:
        path = _new_deck_path(col, new_deck_name)
    preset = DeckConfig(name=name, config=settings)
    preset.config.fsrs_params_6[:] = draft.parameters
    if target is None:
        preset.config.param_search = ""
    limits = options.current_deck.limits if target else None
    if limits is not None:
        # Anki reads back the last today-only amounts even when they have expired.
        # Sending either optional value back would activate it for the current day.
        if not limits.new_today_active:
            limits.ClearField("new_today")
        if not limits.review_today_active:
            limits.ClearField("review_today")

    # In normal mode, Anki assigns only the target and records both changes together.
    request = UpdateDeckConfigs(
        target_deck_id=target.id if target else 0,
        configs=[preset],
        limits=limits,
        card_state_customizer=options.card_state_customizer,
        new_cards_ignore_review_limit=options.new_cards_ignore_review_limit,
        apply_all_parent_limits=options.apply_all_parent_limits,
        fsrs=options.fsrs,
        fsrs_reschedule=False,
        fsrs_health_check=options.fsrs_health_check,
    )
    if path is not None:
        changes = _save_with_new_deck(col, path, {int(deck["id"]) for deck in decks}, request)
    else:
        changes = col.decks.update_deck_configs(request)
    return SavedSourceFit(changes, name)
