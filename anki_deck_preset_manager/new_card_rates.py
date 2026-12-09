"""Save and clear native daily new-card settings for ordinary decks."""

from dataclasses import dataclass
from enum import Enum

from anki.collection import Collection, OpChanges
from anki.decks import DeckConfigId, DeckId
from anki.decks_pb2 import Deck
from anki.errors import NotFoundError

from .inventory import AssignedDeck, Limit, Preset, deck_limit
from .preset_updates import preset_for_update, save_preset_only, save_presets


MAX_NEW_CARDS = 9_999
INVALID_RATE = f"Enter a whole number from 0 to {MAX_NEW_CARDS:,}."
PAUSE_TITLE = "Pause All New Cards"


class RateScope(Enum):
    PRESET = "preset"
    THIS_DECK = "this_deck"
    TODAY_ONLY = "today"

    def saved_rate(self, limit: Limit) -> int | None:
        return getattr(limit, self.value)


class StaleDeckRate(Exception):
    pass


def _new_limit(deck: Deck, preset_rate: int, study_day: int) -> Limit:
    normal = deck.normal
    return Limit(
        preset_rate,
        normal.new_limit if normal.HasField("new_limit") else None,
        normal.new_limit_today.limit if (
            normal.HasField("new_limit_today") and normal.new_limit_today.today == study_day
        ) else None,
    )


def edit_deck_rate(
    col: Collection, preset: Preset, expected: AssignedDeck, scope: RateScope, rate: int | None,
    *, study_day: int,
) -> OpChanges:
    if rate is not None and (type(rate) is not int or not 0 <= rate <= MAX_NEW_CARDS):
        raise ValueError(INVALID_RATE)

    try:
        deck = col._backend.get_deck(expected.id)
        config = col._backend.get_deck_config(preset.id)
    except NotFoundError as error:
        raise StaleDeckRate from error
    today = col._backend.sched_timing_today().days_elapsed
    if (
        not deck.HasField("normal")
        or deck.name != expected.path
        or deck.normal.config_id != preset.id
        or config.id != preset.id
        or _new_limit(deck, config.config.new_per_day, today) != expected.new
        or (scope is RateScope.TODAY_ONLY and today != study_day)
    ):
        raise StaleDeckRate

    if rate == scope.saved_rate(expected.new):
        return OpChanges()
    if scope is RateScope.PRESET:
        if rate is None:
            raise ValueError(INVALID_RATE)
        assigned = {
            (row["id"], row["name"]) for row in col.decks.all()
            if not row["dyn"] and row["conf"] == preset.id
        }
        if config.name != preset.name or assigned != {(row.id, row.path) for row in preset.decks}:
            raise StaleDeckRate
        config = preset_for_update(col, preset.id)
        config.config.new_per_day = rate
        return save_preset_only(col, config, "Set Preset New-Card Limit")

    if scope is RateScope.TODAY_ONLY:
        if rate is None:
            deck.normal.ClearField("new_limit_today")
        else:
            deck.normal.new_limit_today.limit = rate
            deck.normal.new_limit_today.today = today
    elif rate is None:
        deck.normal.ClearField("new_limit")
    else:
        deck.normal.new_limit = rate
    # Updating the typed deck preserves its assignment, review limits and
    # other native fields, and Anki supplies a single native Undo step.
    return col._backend.update_deck(deck)


@dataclass(frozen=True)
class PresetRate:
    id: DeckConfigId
    name: str
    rate: int


@dataclass(frozen=True)
class DeckRate:
    id: DeckId
    path: str
    preset_id: DeckConfigId
    limit: Limit

    @property
    def has_overrides(self) -> bool:
        return self.limit.this_deck is not None or self.limit.today is not None


@dataclass(frozen=True)
class ZeroPreview:
    day_cutoff: int
    presets: tuple[PresetRate, ...]
    decks: tuple[DeckRate, ...]

    @property
    def has_changes(self) -> bool:
        return any(preset.rate for preset in self.presets) or any(
            deck.has_overrides for deck in self.decks
        )


class StaleZeroPreview(Exception):
    def __init__(self, preview: ZeroPreview) -> None:
        self.preview = preview


class _ZeroCrossedStudyDay(Exception):
    pass


def read_zero_preview(col: Collection) -> ZeroPreview:
    timing = col._backend.sched_timing_today()
    presets = {
        DeckConfigId(config["id"]): PresetRate(
            DeckConfigId(config["id"]), config["name"], config["new"]["perDay"],
        )
        for config in col.decks.all_config()
    }
    decks = []
    for deck in col.decks.all():
        if deck["dyn"]:
            continue
        preset_id = DeckConfigId(deck["conf"])
        preset = presets.get(preset_id)
        if preset is None:
            raise RuntimeError(f"“{deck['name']}” is assigned to a missing preset. Check its Deck Options.")
        decks.append(DeckRate(
            DeckId(deck["id"]), deck["name"], preset_id,
            deck_limit(deck, "newLimit", preset.rate, timing.days_elapsed),
        ))
    return ZeroPreview(
        timing.next_day_at,
        tuple(sorted(presets.values(), key=lambda preset: (preset.name.casefold(), preset.id))),
        tuple(sorted(decks, key=lambda deck: (deck.path.casefold(), deck.id))),
    )


def zero_new_card_rates(col: Collection, expected: ZeroPreview) -> OpChanges:
    preview = read_zero_preview(col)
    if preview != expected:
        raise StaleZeroPreview(preview)
    if not preview.has_changes:
        return OpChanges()

    configs = []
    for preset in preview.presets:
        if preset.rate:
            config = preset_for_update(col, preset.id)
            config.config.new_per_day = 0
            configs.append(config)
    decks = []
    for row in preview.decks:
        if row.has_overrides:
            deck = col._backend.get_deck(row.id)
            deck.normal.ClearField("new_limit")
            if row.limit.today is not None:
                deck.normal.ClearField("new_limit_today")
            decks.append(deck)
    # Staging can overlap the day boundary. Only the active Today overrides
    # in the confirmed preview may be cleared.
    if col.sched.day_cutoff != preview.day_cutoff:
        raise StaleZeroPreview(read_zero_preview(col))

    changes = OpChanges()
    target = None

    def apply() -> None:
        nonlocal target, changes
        target = col.add_custom_undo_entry(PAUSE_TITLE)
        if configs:
            save_presets(col, configs)
            changes = col.merge_undo_entries(target)
        # Merge after each write so the custom entry cannot age out of Anki's
        # bounded Undo history when a collection has many overrides.
        for deck in decks:
            col._backend.update_deck(deck)
            changes = col.merge_undo_entries(target)
        if col.sched.day_cutoff != preview.day_cutoff:
            raise _ZeroCrossedStudyDay

    try:
        col.db.transact(apply)
    except BaseException as error:
        # The SQL rollback restores the settings, but Anki's in-memory Undo
        # entries can outlive it. If a native error did not already discard
        # them, undo our partial step and clear its Redo with a no-op update.
        if target is not None and col.undo_status().undo:
            col.merge_undo_entries(target)
            col.undo()
            unchanged = col._backend.get_deck(preview.decks[0].id)
            col._backend.update_deck(unchanged)
        if isinstance(error, _ZeroCrossedStudyDay):
            # The new preview must reflect the restored settings and the new day.
            raise StaleZeroPreview(read_zero_preview(col)) from None
        raise
    return changes
