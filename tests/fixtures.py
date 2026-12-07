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
    language = col.decks.add_config("Language Review")
    language["new"]["perDay"] = 23
    language["rev"]["perDay"] = 190
    col.decks.update_config(language)
    travel = col.decks.add_config("Travel Review")
    travel["new"]["perDay"] = 29
    col.decks.update_config(travel)
    unassigned = col.decks.add_config_returning_id("Unassigned")
    # Keep both yesterday and today representable in the fixture.
    col.crt -= 86_400
    col.close()
    col.reopen()
    today = col.sched.today
    parent = col.decks.get_legacy(DEFAULT_DECK_ID)
    parent["newLimitToday"] = {"limit": 3, "today": today - 1}
    col.decks.update_dict(parent)
    french = add_deck(
        col, "Languages::French", language["id"], newLimit=15,
        newLimitToday={"limit": 5, "today": today},
    )
    vocabulary = add_deck(col, "Languages::French::Vocabulary", language["id"])
    trips = add_deck(col, "Trips", travel["id"], newLimit=0, reviewLimit=0)
    phrases = add_deck(
        col, "Trips::Phrases", travel["id"],
        newLimitToday={"limit": 0, "today": today},
        reviewLimitToday={"limit": 7, "today": today},
    )
    filtered = col.decks.new_deck_legacy(filtered=True)
    filtered["name"] = "Filtered"
    filtered_id = DeckId(col.decks.add_deck_legacy(filtered).id)
    return Example(
        language["id"], travel["id"], unassigned, french, vocabulary, trips, phrases, filtered_id
    )
