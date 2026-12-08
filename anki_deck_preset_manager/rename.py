"""Choose deck-derived names and apply a batch in one Anki operation."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from math import isnan

from anki.collection import Collection, OpChanges
from anki.deck_config_pb2 import DeckConfig
from anki.decks import DEFAULT_DECK_CONF_ID, DeckConfigId, DeckId, UpdateDeckConfigs

from .inventory import Preset, read_inventory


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


def read_rename_preview(col: Collection) -> RenamePreview:
    presets = sorted(read_inventory(col).presets, key=lambda preset: (preset.name.casefold(), preset.id))
    rows = []
    for preset in presets:
        if not preset.decks or preset.id == DEFAULT_DECK_CONF_ID:
            continue
        row = _rename_row(preset)
        if all(source.path != preset.name for source in row.sources):
            rows.append(row)
    return RenamePreview(tuple(rows), {preset.id: preset.name for preset in presets})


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

    ordinary = [deck for deck in col.decks.all() if not deck["dyn"]]
    used = {int(deck["conf"]) for deck in ordinary}
    if used.difference(current.names):
        raise RuntimeError("A deck is assigned to a missing preset. Check its Deck Options.")

    configs = []
    today = datetime.fromtimestamp(col.sched.day_cutoff - 86_400).date().isoformat()
    for preset_id, name in proposed.items():
        raw = col._backend.get_deck_config(preset_id)
        # Even the protobuf accessor can normalize old values as it reads them.
        # Check the stored settings before asking the native operation to save.
        stored = DeckConfig.Config.FromString(
            bytes(col.db.scalar("select config from deck_config where id = ?", preset_id))
        )
        settings = raw.config
        if (
            settings != stored
            or settings.ignore_revlogs_before_date > today
            or (not settings.fsrs_params_6 and (settings.fsrs_params_4 or settings.fsrs_params_5))
        ):
            raise RuntimeError(
                f"Anki would change other preset settings when saving “{raw.name}”. "
                "Skip it to rename the other presets."
            )
        raw.name = name
        configs.append(raw)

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
