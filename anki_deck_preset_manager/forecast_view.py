"""Project collection workload and describe proposed new-card limits."""

from collections import defaultdict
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


def _pool_decks(inventory: Inventory, source: DeckId) -> tuple[DeckId, ...]:
    decks = _ordered_decks(inventory)
    root = next((deck for deck in decks if deck.id == source), None)
    if root is None:
        raise ValueError(f"Unknown introduction deck {source}")
    prefix = f"{root.path}::"
    return (source, *(deck.id for deck in decks if deck.path.startswith(prefix)))


def _all_root_pools(snapshot: ForecastSnapshot) -> tuple[tuple[DeckId, ...], ...]:
    # The snapshot includes ordinary decks that use the existing preset fallback.
    decks = sorted(snapshot.decks.items(), key=lambda entry: (entry[1].path.casefold(), entry[0]))
    descendants = defaultdict(list)
    roots = []
    for deck_id, deck in decks:
        # Anki can store distinct roots whose names have the same casefold.
        root_path, separator, _ = deck.path.partition("::")
        if separator:
            descendants[root_path].append(deck_id)
        else:
            roots.append((root_path, deck_id))
    return tuple((deck_id, *descendants[path]) for path, deck_id in roots)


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
    source: DeckId | None,
    rate: int,
    *,
    all_top_level: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[tuple[int, int, int], ...]:
    # The hypothetical rate is independent of saved preset and deck limits.
    pools = ()
    if rate:
        if all_top_level:
            pools = _all_root_pools(inputs.snapshot)
        elif source is not None:
            pools = (_pool_decks(inputs.inventory, source),)
    rates = {pools[0][0]: rate} if pools else {}
    result = simulate_forecast(inputs.snapshot, horizon, rates, round_robin_pools=pools, cancelled=cancelled)
    days = [[0, 0, 0] for _ in range(horizon)]
    for workloads in result.by_deck.values():
        for totals, workload in zip(days, workloads):
            totals[0] += workload.existing.cards
            totals[1] += workload.introductions.cards
            totals[2] += workload.follow_ups.cards
    return tuple((existing, introduced, follow_ups) for existing, introduced, follow_ups in days)
