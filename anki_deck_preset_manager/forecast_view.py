"""Select forecast scopes and preview daily new-card limits."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

from anki.collection import Collection
from anki.decks import DeckConfigId, DeckId

from .forecast import ForecastSnapshot, capture_forecast_snapshot, simulate_forecast
from .inventory import AssignedDeck, Inventory, Limit, read_inventory


@dataclass(frozen=True)
class Scope:
    kind: Literal["collection", "decks", "presets", "none"]
    ids: frozenset[int] = frozenset()

    def deck_ids(self, inventory: Inventory) -> set[DeckId]:
        return {
            deck.id
            for preset in inventory.presets
            for deck in preset.decks
            if self.kind == "collection"
            or (self.kind == "presets" and preset.id in self.ids)
            or (self.kind == "decks" and deck.id in self.ids)
        }


@dataclass(frozen=True)
class RateEdit:
    kind: Literal["preset", "deck", "clear"]
    ids: frozenset[int]
    rate: int | None = None


@dataclass(frozen=True)
class RateRow:
    deck: AssignedDeck
    preset_id: DeckConfigId
    preset_name: str
    proposed: Limit

    @property
    def current(self) -> Limit:
        return self.deck.new


@dataclass(frozen=True)
class RatePreview:
    edit: RateEdit
    rows: tuple[RateRow, ...]
    preset: tuple[str, int] | None = None

    @property
    def changes_rates(self) -> bool:
        if self.preset is not None:
            return self.preset[1] != self.edit.rate
        return any(row.current.this_deck != row.proposed.this_deck for row in self.rows)


@dataclass(frozen=True)
class ForecastInputs:
    inventory: Inventory
    snapshot: ForecastSnapshot


def read_forecast_inputs(col: Collection) -> ForecastInputs:
    snapshot = capture_forecast_snapshot(col)
    clock = snapshot.clock
    return ForecastInputs(read_inventory(col, timing=(clock.today, clock.next_rollover)), snapshot)


def preview_rates(inventory: Inventory, edit: RateEdit) -> RatePreview:
    if edit.kind == "clear":
        if edit.rate is not None:
            raise ValueError("Clearing an override inherits the preset rate.")
    elif type(edit.rate) is not int or not 0 <= edit.rate <= 9999:
        raise ValueError("Choose a rate between 0 and 9999 cards per day.")

    if edit.kind == "preset":
        presets = [preset for preset in inventory.presets if preset.id in edit.ids]
        if len(edit.ids) != 1 or len(presets) != 1:
            raise ValueError("Choose one available preset.")
        preset = presets[0]
        assert edit.rate is not None
        rows = tuple(
            RateRow(deck, preset.id, preset.name, replace(deck.new, preset=edit.rate))
            for deck in preset.decks
        )
        return RatePreview(edit, rows, (preset.name, preset.new_per_day))

    rows = tuple(sorted((
        RateRow(deck, preset.id, preset.name, replace(deck.new, this_deck=edit.rate))
        for preset in inventory.presets
        for deck in preset.decks
        if deck.id in edit.ids
    ), key=lambda row: (row.deck.path.casefold(), row.deck.id)))
    if not rows or len(rows) != len(edit.ids):
        raise ValueError("Choose one or more available ordinary decks.")
    return RatePreview(edit, rows)


def ongoing_rate(limit: Limit) -> int:
    return limit.this_deck if limit.this_deck is not None else limit.preset


def project_view(
    inputs: ForecastInputs,
    horizon: int,
    view: Scope,
    sources: Scope,
    preview: RatePreview | None = None,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[tuple[int, int, int], ...]:
    source_ids = sources.deck_ids(inputs.inventory)
    proposed = {row.deck.id: row.proposed for row in preview.rows} if preview else {}
    rates = {
        deck.id: proposed.get(deck.id, deck.new)
        for preset in inputs.inventory.presets
        for deck in preset.decks
        if deck.id in source_ids
    }
    result = simulate_forecast(
        inputs.snapshot,
        horizon,
        {deck_id: ongoing_rate(limit) for deck_id, limit in rates.items()},
        first_day_rates={
            deck_id: limit.today for deck_id, limit in rates.items() if limit.today is not None
        },
        cancelled=cancelled,
    )
    days = [[0, 0, 0] for _ in range(horizon)]
    for deck_id in view.deck_ids(inputs.inventory):
        for totals, workload in zip(days, result.by_deck[deck_id]):
            totals[0] += workload.existing.cards
            totals[1] += workload.introductions.cards
            totals[2] += workload.follow_ups.cards
    return tuple((existing, introduced, follow_ups) for existing, introduced, follow_ups in days)
