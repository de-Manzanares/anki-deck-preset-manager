"""Project collection workload under the selected forecast settings."""

from collections.abc import Callable
from dataclasses import dataclass

from anki.collection import Collection
from anki.decks import DeckConfigId, DeckId

from .forecast import ForecastSnapshot, capture_forecast_snapshot, simulate_forecast
from .forecast_snapshot import TimelineSnapshot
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
class NewCardTimelineRow:
    deck: str
    remaining: int
    per_day: int
    remaining_today: int
    days: int | None


def new_card_timeline(snapshot: TimelineSnapshot | ForecastSnapshot) -> tuple[NewCardTimelineRow, ...]:
    rows = []
    for deck in snapshot.decks.values():
        remaining = deck.remaining_new
        if not remaining:
            continue
        per_day = deck.new.recurring
        remaining_today = max(0, deck.new.effective_today - deck.new_studied)
        after_today = remaining - remaining_today
        if after_today <= 0:
            days = 1
        elif per_day == 0:
            days = None
        else:
            days = 1 + (after_today + per_day - 1) // per_day
        rows.append(NewCardTimelineRow(deck.path, remaining, per_day, remaining_today, days))
    return tuple(rows)


@dataclass(frozen=True)
class ForecastSeries:
    days: tuple[tuple[int, int, int], ...]
    zero_new: tuple[int, ...]
    # None means the entire collection is highlighted.
    highlighted: tuple[tuple[int, int, int], ...] | None = None


def project_view(
    inputs: ForecastInputs,
    horizon: int,
    source: DeckId | None,
    rate: int,
    *,
    all_top_level: bool = False,
    preset_ids: frozenset[DeckConfigId] | None = None,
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
    def count_days(deck_ids: tuple[DeckId, ...]) -> tuple[tuple[int, int, int], ...]:
        days = [[0, 0, 0] for _ in range(horizon)]
        for deck_id in deck_ids:
            for totals, workload in zip(days, scenario.by_deck[deck_id], strict=True):
                totals[0] += workload.existing.cards
                totals[1] += workload.introductions.cards
                totals[2] += workload.follow_ups.cards
        return tuple((existing, introduced, follow_ups) for existing, introduced, follow_ups in days)

    zero_new = [0] * horizon
    for workloads in baseline.by_deck.values():
        for day, workload in enumerate(workloads):
            zero_new[day] += workload.existing.cards
    # Apply highlighting after both projections account for collection-wide
    # shared limits and sibling burying.
    highlighted = None
    if preset_ids is not None:
        highlighted = count_days(tuple(
            deck_id for deck_id, deck in inputs.snapshot.decks.items()
            if deck.has_preset and deck.preset_id in preset_ids
        ))
    return ForecastSeries(count_days(tuple(scenario.by_deck)), tuple(zero_new), highlighted)
