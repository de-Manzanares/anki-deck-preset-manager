"""Save and clear native daily new-card settings for ordinary decks."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from anki.collection import Collection, OpChanges
from anki.deck_config_pb2 import DeckConfig
from anki.decks import DeckConfigId, DeckId
from anki.decks_pb2 import Deck
from anki.errors import NotFoundError

from .inventory import AssignedDeck, Limit, Preset, deck_limit
from .preset_updates import (
    discard_failed_undo_step,
    preset_for_update,
    rollback_native_writes,
    save_preserving_collection_options,
    save_preset_only,
    save_presets,
)


MAX_NEW_CARDS = 9_999
INVALID_RATE = f"Enter a whole number from 0 to {MAX_NEW_CARDS:,}."
PAUSE_TITLE = "Pause All New Cards"
RESUME_TITLE = "Resume All New Cards"
PAUSED_RATES_KEY = "anki_deck_preset_manager_paused_new_card_rates"
PAUSED_RATES_VERSION = 1
_MISSING = object()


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
    study_day: int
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


class _CrossedStudyDay(Exception):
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
        timing.days_elapsed, timing.next_day_at,
        tuple(sorted(presets.values(), key=lambda preset: (preset.name.casefold(), preset.id))),
        tuple(sorted(decks, key=lambda deck: (deck.path.casefold(), deck.id))),
    )


@dataclass(frozen=True)
class PausedRates:
    day: int
    presets: tuple[tuple[DeckConfigId, int], ...]
    decks: tuple[tuple[DeckId, int | None, int | None], ...]

    def save(self, col: Collection) -> OpChanges:
        return col.set_config(PAUSED_RATES_KEY, {
            "version": PAUSED_RATES_VERSION, "day": self.day,
            "presets": self.presets, "decks": self.decks,
        }, undoable=True)


class InvalidPauseRecord(RuntimeError):
    pass


def _native_int(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def _native_id(value: object) -> bool:
    # Native IDs are signed. Zero is reserved for assigning a new ID.
    return _native_int(value, -(1 << 63), (1 << 63) - 1) and value != 0


def _read_paused_rates(col: Collection) -> PausedRates | None:
    error = InvalidPauseRecord(
        "This collection has an invalid or unsupported pause record."
    )
    raw = col.get_config(PAUSED_RATES_KEY, _MISSING)
    if raw is _MISSING:
        # Anki's config getter reports unreadable JSON as missing. Check
        # whether the row exists before allowing Pause to write a record.
        if col.db.scalar("select 1 from config where key = ?", PAUSED_RATES_KEY):
            raise error
        return None
    native_max = (1 << 32) - 1
    if (
        not isinstance(raw, dict)
        or set(raw) != {"version", "day", "presets", "decks"}
        or not _native_int(raw["version"], PAUSED_RATES_VERSION, PAUSED_RATES_VERSION)
        or not _native_int(raw["day"], 0, native_max)
        or not isinstance(raw["presets"], list)
        or not isinstance(raw["decks"], list)
        or not (raw["presets"] or raw["decks"])
    ):
        raise error

    presets = {}
    for row in raw["presets"]:
        if (
            not isinstance(row, list) or len(row) != 2
            or not _native_id(row[0]) or row[0] in presets
            or not _native_int(row[1], 1, native_max)
        ):
            raise error
        presets[DeckConfigId(row[0])] = row[1]

    decks = {}
    for row in raw["decks"]:
        if (
            not isinstance(row, list) or len(row) != 3
            or not _native_id(row[0]) or row[0] in decks
            or (row[1] is None and row[2] is None)
            or any(value is not None and not _native_int(value, 0, native_max) for value in row[1:])
        ):
            raise error
        decks[DeckId(row[0])] = (row[1], row[2])
    return PausedRates(
        raw["day"], tuple(presets.items()),
        tuple((did, recurring, today) for did, (recurring, today) in decks.items()),
    )


def rate_action_availability(col: Collection) -> tuple[bool, bool]:
    try:
        paused = _read_paused_rates(col) is not None
    except InvalidPauseRecord:
        return False, False
    return not paused, paused


def _require_unpaused(col: Collection) -> None:
    if _read_paused_rates(col) is not None:
        raise RuntimeError("New cards are already paused. Resume them before pausing again.")


def zero_new_card_rates(col: Collection, expected: ZeroPreview) -> OpChanges:
    _require_unpaused(col)
    preview = read_zero_preview(col)
    if preview != expected:
        raise StaleZeroPreview(preview)
    if not preview.has_changes:
        return OpChanges()

    configs = []
    saved_presets = []
    for preset in preview.presets:
        if preset.rate:
            config = preset_for_update(col, preset.id)
            config.config.new_per_day = 0
            configs.append(config)
            saved_presets.append((preset.id, preset.rate))
    decks = []
    saved_decks = []
    for row in preview.decks:
        if row.has_overrides:
            deck = col._backend.get_deck(row.id)
            deck.normal.ClearField("new_limit")
            if row.limit.today is not None:
                deck.normal.ClearField("new_limit_today")
            decks.append(deck)
            saved_decks.append((row.id, row.limit.this_deck, row.limit.today))
    record = PausedRates(preview.study_day, tuple(saved_presets), tuple(saved_decks))
    try:
        return _save_rate_batch(
            col, PAUSE_TITLE, configs, decks, lambda: record.save(col),
            study_day=preview.study_day, day_cutoff=preview.day_cutoff,
        )
    except _CrossedStudyDay:
        raise StaleZeroPreview(read_zero_preview(col)) from None


@dataclass(frozen=True)
class ResumeRate:
    id: DeckConfigId | DeckId
    name: str
    scope: RateScope
    current: int | None
    saved: int
    skip: str | None = None


@dataclass(frozen=True)
class ResumePreview:
    study_day: int
    day_cutoff: int
    record: PausedRates
    rows: tuple[ResumeRate, ...]


class StaleResumePreview(Exception):
    def __init__(self, preview: ResumePreview) -> None:
        self.preview = preview


def read_resume_preview(col: Collection) -> ResumePreview:
    record = _read_paused_rates(col)
    if record is None:
        raise RuntimeError("This collection has no saved rates to resume.")

    timing = col._backend.sched_timing_today()
    presets = {config["id"]: config for config in col.decks.all_config()}
    decks = {deck["id"]: deck for deck in col.decks.all()}
    rows = []
    for pid, saved in record.presets:
        preset = presets.get(pid)
        if preset is None:
            rows.append(ResumeRate(pid, f"Preset #{pid}", RateScope.PRESET,
                                   None, saved, "Preset was removed"))
        else:
            rows.append(ResumeRate(pid, preset["name"], RateScope.PRESET,
                                   preset["new"]["perDay"], saved))
    for did, recurring, today in record.decks:
        deck = decks.get(did)
        if deck is None:
            name = f"Deck #{did}"
            skip = "Deck was removed"
        else:
            name = deck["name"]
            skip = "Deck is filtered" if deck["dyn"] else None
        limit = None if skip else deck_limit(deck, "newLimit", 0, timing.days_elapsed)
        if recurring is not None:
            rows.append(ResumeRate(did, name, RateScope.THIS_DECK,
                                   limit.this_deck if limit else None, recurring, skip))
        if today is not None:
            reason = skip or ("Study day ended" if timing.days_elapsed != record.day else None)
            rows.append(ResumeRate(did, name, RateScope.TODAY_ONLY,
                                   limit.today if limit else None, today, reason))

    return ResumePreview(timing.days_elapsed, timing.next_day_at, record, tuple(rows))


def resume_new_card_rates(col: Collection, expected: ResumePreview) -> OpChanges:
    preview = read_resume_preview(col)
    if preview != expected:
        raise StaleResumePreview(preview)

    configs = []
    decks = {}
    for row in preview.rows:
        if row.skip or row.current == row.saved:
            continue
        if row.scope is RateScope.PRESET:
            config = preset_for_update(col, DeckConfigId(row.id))
            config.config.new_per_day = row.saved
            configs.append(config)
            continue
        did = DeckId(row.id)
        if did not in decks:
            decks[did] = col._backend.get_deck(did)
        normal = decks[did].normal
        if row.scope is RateScope.THIS_DECK:
            normal.new_limit = row.saved
        else:
            normal.new_limit_today.limit = row.saved
            normal.new_limit_today.today = preview.record.day

    try:
        return _save_rate_batch(
            col, RESUME_TITLE, configs, list(decks.values()),
            lambda: col.remove_config(PAUSED_RATES_KEY),
            study_day=preview.study_day, day_cutoff=preview.day_cutoff,
        )
    except _CrossedStudyDay:
        raise StaleResumePreview(read_resume_preview(col)) from None


def _save_rate_batch(
    col: Collection, title: str, configs: list[DeckConfig], decks: list[Deck],
    save_record: Callable[[], OpChanges], *, study_day: int, day_cutoff: int,
) -> OpChanges:
    step = None
    changes = None

    def check_day() -> None:
        timing = col._backend.sched_timing_today()
        if (timing.days_elapsed, timing.next_day_at) != (study_day, day_cutoff):
            raise _CrossedStudyDay

    def apply() -> None:
        nonlocal step, changes
        check_day()
        step = col.add_custom_undo_entry(title)
        try:
            if configs:
                save_preserving_collection_options(col, step, lambda: save_presets(col, configs))
            # Merge as we go to keep the checkpoint in Anki's bounded history.
            for deck in decks:
                col._backend.update_deck(deck)
                col.merge_undo_entries(step)
            save_record()
            col_changes = col.merge_undo_entries(step)
            check_day()
            changes = col_changes
        except BaseException:
            discard_failed_undo_step(col, step)
            raise

    try:
        col.db.transact(apply)
    except BaseException:
        if changes is not None and step is not None:
            rollback_native_writes(col, lambda: discard_failed_undo_step(col, step))
        raise
    assert changes is not None
    return changes
