"""Preview and move an ordinary deck branch using Anki's native undo operations."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from itertools import accumulate, takewhile
from math import isnan
from unicodedata import category, normalize

from anki.collection import Collection, OpChanges
from anki.deck_config_pb2 import DeckConfig, DeckConfigsForUpdate
from anki.decks import DeckConfigId, DeckId, UpdateDeckConfigs
from anki.errors import InvalidInput, NotFoundError


MOVE_TITLE = "Move to Top Level"
_PRESET_SAVE_SETTINGS = (
    "cardStateCustomizer", "newCardsIgnoreReviewLimit", "applyAllParentLimits", "fsrsHealthCheck",
)
_MISSING = object()


@dataclass(frozen=True)
class MoveChoice:
    deck_name: str
    preset_name: str


@dataclass(frozen=True)
class MoveDeck:
    id: DeckId
    path: str
    preset_id: DeckConfigId
    preset_name: str


@dataclass(frozen=True)
class MovePreview:
    decks: tuple[MoveDeck, ...]
    source: DeckConfig
    deck_names: frozenset[str]
    preset_names: frozenset[str]
    fsrs: bool

    @property
    def root(self) -> MoveDeck:
        return self.decks[0]

    @property
    def default_choice(self) -> MoveChoice:
        name = self.root.path.rsplit("::", 1)[1]
        return MoveChoice(name, name)

    def choice(self, choice: MoveChoice) -> MoveChoice:
        deck = normalize("NFC", choice.deck_name.strip())
        preset = normalize("NFC", choice.preset_name.strip())
        if (
            not deck or "::" in deck or deck.startswith(":") or deck.endswith(":")
            or any(category(character) == "Cc" for character in deck)
        ):
            raise ValueError("Enter a valid top-level deck name without a hierarchy separator or control characters.")
        if deck.casefold() in self.deck_names:
            raise ValueError(f"The deck name “{deck}” is already in use.")
        if not preset or any(category(character) == "Cc" for character in preset):
            raise ValueError("Enter a preset name without control characters.")
        if preset.casefold() in self.preset_names:
            raise ValueError(f"The preset name “{preset}” is already in use.")
        return MoveChoice(deck, preset)

    def proposed_paths(self, choice: MoveChoice) -> tuple[str, ...]:
        # Paths are visible even while the two proposed names conflict.
        name = normalize("NFC", choice.deck_name.strip())
        return tuple(name + deck.path[len(self.root.path):] for deck in self.decks)


@dataclass(frozen=True)
class MoveResult:
    changes: OpChanges
    preset_id: DeckConfigId
    weights_changed: bool


class StaleMove(RuntimeError):
    def __init__(self, preview: MovePreview | None, reason: str = "") -> None:
        self.preview = preview
        super().__init__(reason or "The move details changed. Review the updated preview and confirm again.")


def _name_key(name: str) -> str:
    return normalize("NFC", name).casefold()


def read_move_preview(col: Collection, root_id: DeckId) -> MovePreview:
    root = col.decks.get_legacy(root_id)
    if root is None or root["dyn"] or "::" not in root["name"]:
        raise ValueError("Choose an ordinary deck below the top level.")
    branch = col._backend.get_deck_and_child_names(root_id)
    presets = {config["id"]: config["name"] for config in col.decks.all_config()}
    decks = []
    for entry in sorted(branch, key=lambda entry: (_name_key(entry.name), entry.id)):
        deck = col._backend.get_deck(entry.id)
        if not deck.HasField("normal"):
            raise ValueError(f"Move the filtered deck “{entry.name}” out of this branch first.")
        preset_id = DeckConfigId(deck.normal.config_id)
        if preset_id not in presets:
            raise ValueError(f"Choose an existing preset in Deck Options for “{entry.name}” first.")
        decks.append(MoveDeck(DeckId(entry.id), deck.name, preset_id, presets[preset_id]))
    source = col._backend.get_deck_config(decks[0].preset_id)
    return MovePreview(
        tuple(decks),
        source,
        frozenset(_name_key(entry.name.split("::", 1)[0]) for entry in col.decks.all_names_and_ids()),
        frozenset(_name_key(name) for name in presets.values()),
        col.get_config("fsrs", False) is True,
    )


def _validate_current(col: Collection, snapshot: MovePreview, choice: MoveChoice) -> MovePreview:
    try:
        current = read_move_preview(col, snapshot.root.id)
    except (ValueError, NotFoundError) as error:
        raise StaleMove(None, f"The move details changed. {error}") from error
    if (
        current.decks != snapshot.decks or current.source != snapshot.source
        or current.fsrs != snapshot.fsrs
    ):
        raise StaleMove(current)
    try:
        current.choice(choice)
    except ValueError as error:
        raise StaleMove(current) from error
    return current


def _optimize(
    col: Collection, snapshot: MovePreview, options: DeckConfigsForUpdate,
) -> tuple[float, ...] | None:
    settings = snapshot.source.config
    start = settings.ignore_revlogs_before_date
    current_params = tuple(settings.fsrs_params_6 or settings.fsrs_params_5 or settings.fsrs_params_4)
    # Match the new preset's default Optimize search before assigning it.
    # Native did: matches both current and original decks for filtered cards.
    # Group it so the suspension filter applies to both sets on older Anki.
    deck_ids = ",".join(str(deck.id) for deck in snapshot.decks)
    try:
        ignore_before_ms = int(
            datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp() * 1000
        ) if start else 0
        response = col._backend.compute_fsrs_params(
            search=f"(did:{deck_ids}) -is:suspended",
            current_params=current_params,
            ignore_revlogs_before_ms=ignore_before_ms,
            num_of_relearning_steps=sum(1 for _ in takewhile(
                lambda minutes: minutes < 1440, accumulate(settings.relearn_steps),
            )),
            health_check=options.fsrs_health_check,
        )
    except Exception as error:
        raise RuntimeError(f"Unable to optimize FSRS for this branch. {error}") from error
    if not response.fsrs_items:
        raise RuntimeError("This branch has too little usable review history to optimize FSRS.")
    if not response.params:
        return None
    # Native Deck Options keeps the current values when their four-decimal
    # representations match, and does not materialize implicit defaults.
    precision = Decimal("0.0001")
    if len(current_params) == len(response.params) and all(
        Decimal(before).quantize(precision, rounding=ROUND_HALF_UP)
        == Decimal(after).quantize(precision, rounding=ROUND_HALF_UP)
        for before, after in zip(current_params, response.params)
    ):
        return None
    return tuple(response.params)


def _check_preset_save(col: Collection, options: DeckConfigsForUpdate) -> None:
    # Even with no target deck, Deck Options compares scheduling-related
    # settings on assigned presets. Missing IDs or NaNs can trigger changes.
    configs = {entry.config.id: entry.config.config for entry in options.all_config}
    for deck in col.decks.all():
        if deck["dyn"]:
            continue
        settings = configs.get(int(deck["conf"]))
        if settings is None:
            raise RuntimeError(f"Choose an existing preset in Deck Options for “{deck['name']}” first.")
        fields = (settings.learn_steps, settings.relearn_steps, settings.fsrs_params_6)
        if (
            isnan(settings.desired_retention)
            or any(isnan(value) for field in fields for value in field)
            or (
                deck.get("desiredRetention") == 0
                and isnan(col._backend.get_deck(deck["id"]).normal.desired_retention)
            )
        ):
            raise RuntimeError(f"Check the scheduling settings in Deck Options for “{deck['name']}” first.")


def _save_clone(col: Collection, clone: DeckConfig, options: DeckConfigsForUpdate) -> OpChanges:
    # Target zero leaves deck assignments alone. Applying Deck Options to
    # child decks would also replace their limits and could update cards.
    return col.decks.update_deck_configs(UpdateDeckConfigs(
        target_deck_id=0,
        configs=[clone],
        card_state_customizer=options.card_state_customizer,
        new_cards_ignore_review_limit=options.new_cards_ignore_review_limit,
        apply_all_parent_limits=options.apply_all_parent_limits,
        fsrs=options.fsrs,
        fsrs_health_check=options.fsrs_health_check,
    ))


def move_to_top_level(col: Collection, snapshot: MovePreview, choice: MoveChoice) -> MoveResult:
    choice = snapshot.choice(choice)
    current = _validate_current(col, snapshot, choice)
    if not current.fsrs:
        raise RuntimeError("Enable FSRS in Anki’s Deck Options before moving this branch.")
    root_id = current.root.id

    # Native timing reads can initialize collection settings, so preparation,
    # optimization and mutation all share one storage transaction. Start the
    # Undo checkpoint only after the optimizer and validation have succeeded.
    result = None
    step = None

    def apply() -> None:
        nonlocal result, step
        weights = _optimize(col, current, col.decks.get_deck_configs_for_update(root_id))
        validated = _validate_current(col, snapshot, choice)
        options = col.decks.get_deck_configs_for_update(root_id)
        _check_preset_save(col, options)
        cutoff = datetime.fromtimestamp(col.sched.day_cutoff - 86_400).date().isoformat()
        if validated.source.config.ignore_revlogs_before_date > cutoff:
            raise RuntimeError("Check the date for ignoring reviews in the source preset’s Deck Options.")
        clone = DeckConfig(name=choice.preset_name, config=validated.source.config)
        clone.config.ClearField("param_search")
        if weights is not None:
            clone.config.fsrs_params_6[:] = weights
        step = col.add_custom_undo_entry(MOVE_TITLE)
        try:
            result = _apply_move(col, validated, choice, clone, options, step, weights is not None)
        except Exception:
            _discard_failed_undo_step(col, step)
            raise

    try:
        # Warm Anki's timing cache without keeping the default settings the
        # first timing read may save. The preparation transaction also covers
        # timing reads if a study-day rollover invalidates that cache.
        _rollback_native_writes(col, lambda: col.sched.day_cutoff)
        col.db.transact(apply)
    except StaleMove as error:
        # Read the replacement preview from the collection after rollback.
        live = _validate_current(col, snapshot, choice)
        raise StaleMove(live, str(error)) from error
    except Exception as error:
        if step is None:
            raise
        if result is not None:
            try:
                # The data has already been restored by DBProxy. Remove the
                # in-memory checkpoint and roll back the Undo writes too.
                _rollback_native_writes(col, lambda: _discard_failed_undo_step(col, step))
            except Exception as cleanup_error:
                raise RuntimeError(
                    f"Unable to move this branch. {error} Anki also could not update its Undo history. "
                    f"{cleanup_error}"
                ) from error
        raise RuntimeError(f"Unable to move this branch. {error}") from error
    assert result is not None
    return result


def _apply_move(
    col: Collection,
    preview: MovePreview,
    choice: MoveChoice,
    clone: DeckConfig,
    options: DeckConfigsForUpdate,
    step: int,
    weights_changed: bool,
) -> MoveResult:
    root_id = preview.root.id
    original_settings = {key: col.get_config(key, _MISSING) for key in _PRESET_SAVE_SETTINGS}
    changes = _save_clone(col, clone, options)
    col.merge_undo_entries(step)
    if changes.card or changes.deck:
        raise RuntimeError("Anki tried to change scheduling or assignments while creating the preset.")
    # Saving Deck Options can materialize default global settings. Keep
    # their original values, including missing keys, in the same undo step.
    for key, original in original_settings.items():
        if col.get_config(key, _MISSING) == original:
            continue
        if original is _MISSING:
            col.remove_config(key)
        else:
            col.set_config(key, original, undoable=True)
        col.merge_undo_entries(step)
    preset_id = next(
        DeckConfigId(entry.config.id)
        for entry in col.decks.get_deck_configs_for_update(root_id).all_config
        if entry.config.name == choice.preset_name
    )
    saved = col._backend.get_deck_config(preset_id).config
    if saved.fsrs_params_6 != clone.config.fsrs_params_6 or saved.param_search:
        raise RuntimeError("Anki did not save the new preset’s FSRS weights and optimizer search.")
    col.decks.rename(root_id, choice.deck_name)
    col.merge_undo_entries(step)
    for deck, path in zip(preview.decks, preview.proposed_paths(choice)):
        updated = col._backend.get_deck(deck.id)
        if updated.name != path:
            raise RuntimeError(f"Anki could not move “{deck.path}” to “{path}”.")
        updated.normal.config_id = preset_id
        col._backend.update_deck(updated)
        changes = col.merge_undo_entries(step)
    return MoveResult(changes, preset_id, weights_changed)


def _discard_failed_undo_step(col: Collection, step: int) -> None:
    try:
        col.merge_undo_entries(step)
    except InvalidInput:
        # A failed native write already dropped this checkpoint.
        return
    col.undo()
    # An undoable no-op clears the failed move from Redo without changing the
    # active deck. The surrounding DB transaction restores persistent state.
    col.set_config("curDeck", col.get_config("curDeck"), undoable=True)


class _RollbackNativeWrites(Exception):
    """Signal that only the operation's in-memory effects should remain."""


def _rollback_native_writes(col: Collection, op: Callable[[], object]) -> None:
    def run() -> None:
        op()
        raise _RollbackNativeWrites

    try:
        col.db.transact(run)
    except _RollbackNativeWrites:
        pass
