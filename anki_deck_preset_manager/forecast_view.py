"""Project collection workload under the selected forecast settings."""

from collections.abc import Callable
from dataclasses import dataclass

from anki.collection import Collection
from anki.decks import DeckId

from .forecast import ForecastSnapshot, capture_forecast_snapshot, simulate_forecast
from .inventory import AssignedDeck, Inventory, read_inventory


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
