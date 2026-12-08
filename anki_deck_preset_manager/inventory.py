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


@dataclass(frozen=True)
class SourceDeck:
    id: DeckId
    path: str
    preset_id: DeckConfigId


@dataclass(frozen=True)
class Inventory:
    presets: tuple[Preset, ...]
    day_cutoff: int
    source_decks: tuple[SourceDeck, ...]


def source_decks_for(decks: Iterable[DeckDict]) -> tuple[SourceDeck, ...]:
    return tuple(sorted(
        (
            SourceDeck(DeckId(int(deck["id"])), deck["name"], DeckConfigId(int(deck["conf"])))
            for deck in decks if not deck["dyn"]
        ),
        key=lambda deck: (deck.path.casefold(), deck.id),
    ))


def _limit(deck: DeckDict, key: str, preset: int, study_day: int) -> Limit:
    temporary = deck.get(f"{key}Today")
    active = temporary["limit"] if temporary and temporary["today"] == study_day else None
    return Limit(preset, deck.get(key), active)


def read_inventory(col: Collection) -> Inventory:
    configs = {
        DeckConfigId(int(config["id"])): config
        for config in col.decks.all_config()
    }
    assignments: dict[DeckConfigId, list[AssignedDeck]] = {key: [] for key in configs}
    decks = col.decks.all()
    day_cutoff = col.sched.day_cutoff
    study_day = col.sched.today
    for deck in decks:
        if deck["dyn"]:
            continue
        preset_id = DeckConfigId(int(deck["conf"]))
        deck_id = DeckId(int(deck["id"]))
        if (config := configs.get(preset_id)) is not None:
            assignments[preset_id].append(
                AssignedDeck(
                    deck_id,
                    deck["name"],
                    _limit(deck, "newLimit", config["new"]["perDay"], study_day),
                    _limit(deck, "reviewLimit", config["rev"]["perDay"], study_day),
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
            )
            for preset_id, config in configs.items()
        ),
        day_cutoff,
        source_decks_for(decks),
    )
