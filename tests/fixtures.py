from dataclasses import dataclass

from anki.collection import Collection
from anki.decks import DEFAULT_DECK_ID, DeckConfigId, DeckId


@dataclass(frozen=True)
class Example:
    language: DeckConfigId
    travel: DeckConfigId
    unassigned: DeckConfigId
    french: DeckId
    vocabulary: DeckId
    trips: DeckId
    phrases: DeckId
    filtered: DeckId


def add_deck(col: Collection, path: str, preset: DeckConfigId, **limits) -> DeckId:
    did = DeckId(col.decks.add_normal_deck_with_name(path).id)
    deck = col.decks.get_legacy(did)
    assert deck is not None
    deck.update(conf=preset, **limits)
    col.decks.update_dict(deck)
    return did


def add_example(col: Collection) -> Example:
    col.decks.rename(DEFAULT_DECK_ID, "Languages")
    language = col.decks.add_config_returning_id("Language Review")
    travel = col.decks.add_config_returning_id("Travel Review")
    unassigned = col.decks.add_config_returning_id("Unassigned")
    french = add_deck(
        col, "Languages::French", language, newLimit=15,
        newLimitToday={"limit": 5, "today": col.sched.today},
    )
    vocabulary = add_deck(col, "Languages::French::Vocabulary", language)
    trips = add_deck(col, "Trips", travel, reviewLimit=0)
    phrases = add_deck(
        col, "Trips::Phrases", travel,
        reviewLimitToday={"limit": 7, "today": col.sched.today},
    )
    filtered = col.decks.new_deck_legacy(filtered=True)
    filtered["name"] = "Filtered"
    filtered_id = DeckId(col.decks.add_deck_legacy(filtered).id)
    return Example(language, travel, unassigned, french, vocabulary, trips, phrases, filtered_id)
