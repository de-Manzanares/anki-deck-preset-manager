"""Disposable collection data for the single-preset FSRS optimization checks."""

from dataclasses import dataclass
from random import Random

from anki.collection import Collection
from anki.deck_config_pb2 import DeckConfig
from anki.decks import DEFAULT_DECK_CONF_ID, DeckConfigId, DeckId
from anki.scheduler_pb2 import ComputeFsrsParamsResponse
from anki.stats_pb2 import RevlogEntry

from tests.fixtures import add_deck


POOLED_SEARCH = "deck:Biology OR deck:Chemistry"
ELIGIBLE_SEARCH = "deck:Physics -is:suspended -tag:cram-only"
CLASS_PRESET = "Science classes"


@dataclass(frozen=True)
class OptimizationExample:
    biology: DeckId
    chemistry: DeckId
    physics: DeckId
    preset_id: DeckConfigId
    initial_config: DeckConfig.Config
    pooled: ComputeFsrsParamsResponse


def add_optimization_example(col: Collection) -> OptimizationExample:
    col.set_config("fsrs", True)
    col.set_config("fsrsHealthCheck", False)
    biology = add_deck(col, "Biology", DEFAULT_DECK_CONF_ID)
    chemistry = add_deck(col, "Chemistry", DEFAULT_DECK_CONF_ID)
    add_review_history(col, biology, long_interval_recall=0.30)
    add_review_history(col, chemistry, long_interval_recall=0.35)

    preset = col.decks.add_config(CLASS_PRESET)
    preset_id = preset["id"]
    initial = col._backend.get_deck_config(preset_id).config
    pooled = fit_fsrs(col, POOLED_SEARCH, initial)
    preset["fsrsParams6"] = list(pooled.params)
    col.decks.update_config(preset)

    physics = add_deck(col, "Physics", preset_id)
    add_review_history(col, physics, long_interval_recall=0.20)
    add_review_history(col, physics, long_interval_recall=0.15, cram_only=True)
    return OptimizationExample(biology, chemistry, physics, preset_id, initial, pooled)


def fit_fsrs(col: Collection, search: str, config: DeckConfig.Config) -> ComputeFsrsParamsResponse:
    # This fixture leaves the review cutoff blank and uses a single same-day relearning step.
    return col._backend.compute_fsrs_params(
        search=search,
        current_params=config.fsrs_params_6,
        ignore_revlogs_before_ms=0,
        num_of_relearning_steps=len(config.relearn_steps),
        health_check=False,
    )


def add_review_history(
    col: Collection, deck_id: DeckId, *, long_interval_recall: float, cram_only: bool = False,
    cards: int = 96, reviews: int = 22,
) -> None:
    """Seed repeatable learning and review histories for the native optimizer."""
    random = Random(82)
    model = col.models.by_name("Basic")
    day_ms = 86_400_000
    # Revlog timestamps are collection-wide keys. Offset each group of cards.
    offset_ms = col.db.scalar("select count(*) from revlog")
    start_ms = (col.sched.day_cutoff - 43_200) * 1000 - 800 * day_ms + offset_ms
    rows = []
    factor = 0 if cram_only else 2500
    for card_number in range(cards):
        note = col.new_note(model)
        note["Front"] = f"{deck_id}:{cram_only}:{card_number}"
        if cram_only:
            note.add_tag("cram-only")
        col.add_note(note, deck_id)
        card_id = note.cards()[0].id
        timestamp = start_ms + card_number
        previous_interval = 0
        for review_number in range(reviews):
            interval = random.randint(1, 25)
            timestamp += interval * day_ms
            recall = 0.98 if interval <= 4 else long_interval_recall
            ease = random.choice((2, 3, 4)) if random.random() < recall else 1
            review_kind = RevlogEntry.REVIEW if review_number else RevlogEntry.LEARNING
            if cram_only:
                review_kind = RevlogEntry.FILTERED
            rows.append((
                timestamp, card_id, -1, ease, interval, previous_interval, factor, 1000,
                review_kind,
            ))
            previous_interval = interval
    col.db.executemany(
        "insert into revlog (id, cid, usn, ease, ivl, lastIvl, factor, time, type)"
        " values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
