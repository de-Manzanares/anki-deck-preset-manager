"""Project collection workload and describe proposed new-card limits."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

from anki.collection import Collection
from anki.decks import DeckConfigId, DeckId

from .forecast import ForecastSnapshot, capture_forecast_snapshot, simulate_forecast
from .inventory import AssignedDeck, Inventory, Limit, read_inventory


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


def _ordered_decks(inventory: Inventory) -> list[AssignedDeck]:
    return sorted((deck for preset in inventory.presets for deck in preset.decks),
                  key=lambda deck: (deck.path.casefold(), deck.id))


def top_level_decks(inventory: Inventory) -> tuple[AssignedDeck, ...]:
    return tuple(deck for deck in _ordered_decks(inventory) if "::" not in deck.path)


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


@dataclass(frozen=True)
class ForecastSeries:
    days: tuple[tuple[int, int, int], ...]
    zero_new: tuple[int, ...]


def project_view(
    inputs: ForecastInputs,
    horizon: int,
    source: DeckId | None,
    rate: int,
    *,
    all_top_level: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> ForecastSeries:
    baseline = simulate_forecast(inputs.snapshot, horizon, {}, cancelled=cancelled)
    rates = {source: rate} if source is not None else {}
    if not all_top_level and (source is None or rate == 0):
        scenario = baseline
    else:
        scenario = simulate_forecast(
            inputs.snapshot, horizon, rates, saved_rates=all_top_level, cancelled=cancelled,
        )
    days = [[0, 0, 0] for _ in range(horizon)]
    zero_new = [0] * horizon
    for workloads in scenario.by_deck.values():
        for totals, workload in zip(days, workloads, strict=True):
            totals[0] += workload.existing.cards
            totals[1] += workload.introductions.cards
            totals[2] += workload.follow_ups.cards
    for workloads in baseline.by_deck.values():
        for day, workload in enumerate(workloads):
            zero_new[day] += workload.existing.cards
    return ForecastSeries(
        tuple((existing, introduced, follow_ups) for existing, introduced, follow_ups in days),
        tuple(zero_new),
    )
