"""Fit a new preset to a previewed set of ordinary decks."""

from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import accumulate, takewhile
from math import isfinite, isnan
from unicodedata import category, normalize

from anki.collection import Collection, OpChanges
from anki.deck_config_pb2 import DeckConfig, DeckConfigsForUpdate
from anki.decks import DeckConfigId, DeckDict, DeckId, UpdateDeckConfigs

from .inventory import SourceDeck, source_decks_for


DeckScope = tuple[tuple[DeckId, str], ...]


@dataclass(frozen=True)
class SourceSelection:
    deck_ids: frozenset[DeckId]
    preset_ids: frozenset[DeckConfigId]
    include_descendants: bool = False

    def scope(self, decks: tuple[SourceDeck, ...]) -> DeckScope:
        prefixes = ()
        if self.include_descendants:
            prefixes = tuple(f"{deck.path}::" for deck in decks if deck.id in self.deck_ids)
        return tuple(
            (deck.id, deck.path)
            for deck in decks
            if deck.id in self.deck_ids or deck.preset_id in self.preset_ids
            or deck.path.startswith(prefixes)
        )


class StaleSourceScope(ValueError):
    """The current source selection differs from the scope the user reviewed."""


def _check_scope(
    decks: list[DeckDict], selection: SourceSelection, scope: DeckScope,
) -> None:
    if not scope:
        raise ValueError("Choose at least one contributing deck.")
    if selection.scope(source_decks_for(decks)) != scope:
        raise StaleSourceScope("The source decks changed. Review the current scope and fit it again.")


@dataclass(frozen=True)
class SourceFit:
    selection: SourceSelection
    scope: DeckScope
    defaults: DeckConfig.Config
    parameters: tuple[float, ...]

    @property
    def retained_defaults(self) -> bool:
        return self.parameters == tuple(self.defaults.fsrs_params_6)


def fit_sources(col: Collection, selection: SourceSelection, scope: DeckScope) -> SourceFit:
    _check_scope(col.decks.all(), selection, scope)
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
    return SourceFit(selection, scope, defaults, parameters)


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
            raise ValueError("A deck is assigned to a missing preset. Check its Deck Options.")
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


def save_source_fit(col: Collection, draft: SourceFit, name: str) -> OpChanges:
    name = normalize("NFC", name.strip())
    if not name or any(category(character) == "Cc" for character in name):
        raise ValueError("Enter a nonempty preset name without control characters.")
    decks = col.decks.all()
    _check_scope(decks, draft.selection, draft.scope)
    options = col.decks.get_deck_configs_for_update(draft.scope[0][0])
    existing_names = {normalize("NFC", entry.config.name).casefold() for entry in options.all_config}
    if name.casefold() in existing_names:
        raise ValueError(f"The preset name “{name}” is already in use.")

    _check_save_safety(col, decks, options)
    preset = DeckConfig(name=name, config=draft.defaults)
    preset.config.fsrs_params_6[:] = draft.parameters
    preset.config.param_search = ""
    # Normal mode with no target creates one preset without assigning any deck.
    return col.decks.update_deck_configs(UpdateDeckConfigs(
        target_deck_id=0,
        configs=[preset],
        card_state_customizer=options.card_state_customizer,
        new_cards_ignore_review_limit=options.new_cards_ignore_review_limit,
        apply_all_parent_limits=options.apply_all_parent_limits,
        fsrs=options.fsrs,
        fsrs_health_check=options.fsrs_health_check,
    ))
