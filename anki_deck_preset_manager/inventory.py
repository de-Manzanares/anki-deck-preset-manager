"""Read the preset inventory from one open Anki collection."""

from collections.abc import Iterable
from dataclasses import dataclass

from anki.collection import Collection
from anki.decks import DeckConfigId, DeckDict, DeckId


@dataclass(frozen=True)
class Limit:
    preset: int
    this_deck: int | None
    today: int | None

    @property
    def recurring(self) -> int:
        return self.preset if self.this_deck is None else self.this_deck

    @property
    def effective_today(self) -> int:
        return self.recurring if self.today is None else self.today


@dataclass(frozen=True)
class AssignedDeck:
    id: DeckId
    path: str
    new: Limit
    reviews: Limit


@dataclass(frozen=True)
class Preset:
    id: DeckConfigId
    name: str
    decks: tuple[AssignedDeck, ...]
    new_per_day: int


@dataclass(frozen=True)
class SourceDeck:
    id: DeckId
    path: str
    preset_id: DeckConfigId


@dataclass(frozen=True)
class Inventory:
    presets: tuple[Preset, ...]
    day_cutoff: int
    study_day: int
    source_decks: tuple[SourceDeck, ...]


@dataclass(frozen=True)
class BrowserSnapshot:
    inventory: Inventory
    card_counts: dict[DeckConfigId, int]


def source_decks_for(decks: Iterable[DeckDict]) -> tuple[SourceDeck, ...]:
    return tuple(sorted(
        (
            SourceDeck(DeckId(int(deck["id"])), deck["name"], DeckConfigId(int(deck["conf"])))
            for deck in decks if not deck["dyn"]
        ),
        key=lambda deck: (deck.path.casefold(), deck.id),
    ))


def deck_limit(deck: DeckDict, key: str, preset: int, study_day: int) -> Limit:
    temporary = deck.get(f"{key}Today")
    active = temporary["limit"] if temporary and temporary["today"] == study_day else None
    return Limit(preset, deck.get(key), active)


def read_inventory(
    col: Collection, *, timing: tuple[int, int] | None = None,
) -> Inventory:
    configs = {
        DeckConfigId(int(config["id"])): config
        for config in col.decks.all_config()
    }
    assignments: dict[DeckConfigId, list[AssignedDeck]] = {key: [] for key in configs}
    decks = col.decks.all()
    study_day, day_cutoff = timing if timing is not None else (col.sched.today, col.sched.day_cutoff)
    for deck in decks:
        if deck["dyn"]:
            continue
        preset_id = DeckConfigId(int(deck["conf"]))
        if (config := configs.get(preset_id)) is not None:
            assignments[preset_id].append(
                AssignedDeck(
                    DeckId(int(deck["id"])),
                    deck["name"],
                    deck_limit(deck, "newLimit", config["new"]["perDay"], study_day),
                    deck_limit(deck, "reviewLimit", config["rev"]["perDay"], study_day),
                )
            )
    return Inventory(
        tuple(
            Preset(
                preset_id,
                config["name"],
                tuple(sorted(
                    assignments[preset_id], key=lambda deck: (deck.path.casefold(), deck.id)
                )),
                config["new"]["perDay"],
            )
            for preset_id, config in configs.items()
        ),
        day_cutoff,
        study_day,
        source_decks_for(decks),
    )


def read_browser_snapshot(col: Collection) -> BrowserSnapshot:
    inventory = read_inventory(col)
    # A filtered card still belongs to the deck it will return to.
    cards_by_home = dict(col.db.all("""
        SELECT coalesce(nullif(odid, 0), did) AS home, count(*)
        FROM cards
        GROUP BY home
    """))
    return BrowserSnapshot(
        inventory,
        {
            preset.id: sum(cards_by_home.get(deck.id, 0) for deck in preset.decks)
            for preset in inventory.presets
        },
    )
