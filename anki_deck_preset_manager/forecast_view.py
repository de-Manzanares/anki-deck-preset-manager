"""Project collection workload under the selected forecast settings."""

from collections.abc import Callable, Mapping
from concurrent.futures import CancelledError
from dataclasses import dataclass
from types import MappingProxyType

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


@dataclass(frozen=True)
class ForecastScenario:
    """Only the last completed projection. Never retain per-answer simulation state."""

    snapshot: ForecastSnapshot
    source: DeckId | None
    rate: int
    all_top_level: bool
    seed: int
    zero_new: tuple[int, ...]
    # Per deck, keep only nonempty (day, existing, introductions, follow-ups).
    by_deck: Mapping[DeckId, tuple[tuple[int, int, int, int], ...]]

    def totals(self, preset_ids: frozenset[DeckConfigId] | None) -> tuple[tuple[int, int, int], ...]:
        days = [[0, 0, 0] for _ in self.zero_new]
        for deck_id, workloads in self.by_deck.items():
            deck = self.snapshot.decks[deck_id]
            if preset_ids is not None and (not deck.has_preset or deck.preset_id not in preset_ids):
                continue
            for day, existing, introductions, follow_ups in workloads:
                days[day][0] += existing
                days[day][1] += introductions
                days[day][2] += follow_ups
        return tuple((existing, introduced, follow_ups) for existing, introduced, follow_ups in days)


@dataclass(frozen=True)
class ProjectedView:
    series: ForecastSeries
    scenario: ForecastScenario


def _simulate_scenario(
    snapshot: ForecastSnapshot,
    horizon: int,
    source: DeckId | None,
    rate: int,
    all_top_level: bool,
    seed: int,
    cancelled: Callable[[], bool] | None,
    previous: ForecastScenario | None,
) -> ForecastScenario:
    no_new = not all_top_level and (source is None or rate == 0)
    if previous is None or no_new:
        # Aggregated no-new totals cannot shade individual decks. Recompute
        # this scenario once when switching to the no-introductions policy.
        baseline = simulate_forecast(snapshot, horizon, {}, seed=seed, cancelled=cancelled)
        totals = [0] * horizon
        for workloads in baseline.by_deck.values():
            for day, workload in enumerate(workloads):
                totals[day] += workload.existing.cards
        zero_new = tuple(totals)
        result = baseline
    else:
        zero_new = previous.zero_new

    if not no_new:
        rates = {source: rate} if source is not None else {}
        result = simulate_forecast(
            snapshot, horizon, rates, saved_rates=all_top_level, seed=seed, cancelled=cancelled,
        )
    by_deck = {}
    for deck_id, workloads in result.by_deck.items():
        counts = tuple(
            (day, w.existing.cards, w.introductions.cards, w.follow_ups.cards)
            for day, w in enumerate(workloads)
            if w.existing.cards or w.introductions.cards or w.follow_ups.cards
        )
        if counts:
            by_deck[deck_id] = counts
    return ForecastScenario(
        snapshot, source, rate, all_top_level, seed, zero_new, MappingProxyType(by_deck),
    )


def project_view(
    inputs: ForecastInputs,
    horizon: int,
    source: DeckId | None,
    rate: int,
    *,
    all_top_level: bool = False,
    preset_ids: frozenset[DeckConfigId] | None = None,
    cancelled: Callable[[], bool] | None = None,
    previous: ForecastScenario | None = None,
    seed: int = 0,
) -> ProjectedView:
    if cancelled is not None and cancelled():
        raise CancelledError
    if previous is not None and (
        previous.snapshot is not inputs.snapshot or len(previous.zero_new) != horizon or previous.seed != seed
    ):
        previous = None
    if previous is not None and (
        previous.source, previous.rate, previous.all_top_level
    ) == (source, rate, all_top_level):
        scenario = previous
    else:
        scenario = _simulate_scenario(
            inputs.snapshot, horizon, source, rate, all_top_level, seed, cancelled, previous,
        )
    # Filter only after shared limits and sibling burying have been applied.
    highlighted = scenario.totals(preset_ids) if preset_ids is not None else None
    series = ForecastSeries(scenario.totals(None), scenario.zero_new, highlighted)
    return ProjectedView(series, scenario)
