"""Read the preset inventory from one open Anki collection."""

from dataclasses import dataclass

from anki.collection import Collection
from anki.decks import DeckConfigId, DeckDict, DeckId


@dataclass(frozen=True)
class Limit:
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
class Inventory:
    presets: tuple[Preset, ...]
    day_cutoff: int


def _limit(deck: DeckDict, key: str, study_day: int) -> Limit:
    temporary = deck.get(f"{key}Today")
    active = temporary["limit"] if temporary and temporary["today"] == study_day else None
    return Limit(deck.get(key), active)


def read_inventory(col: Collection) -> Inventory:
    configs = {
        DeckConfigId(int(config["id"])): config["name"]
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
        if preset_id in assignments:
            assignments[preset_id].append(
                AssignedDeck(
                    DeckId(int(deck["id"])),
                    deck["name"],
                    _limit(deck, "newLimit", study_day),
                    _limit(deck, "reviewLimit", study_day),
                )
            )
    return Inventory(
        tuple(
            Preset(
                preset_id,
                name,
                tuple(sorted(
                    assignments[preset_id], key=lambda deck: (deck.path.casefold(), deck.id)
                )),
            )
            for preset_id, name in configs.items()
        ),
        day_cutoff,
    )
