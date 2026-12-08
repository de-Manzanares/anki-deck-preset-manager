"""Recheck and save the new-card rates confirmed in the forecast."""

from anki.collection import Collection, OpChanges
from anki.decks import DeckConfigId

from .forecast import read_study_day_clock
from .forecast_view import RatePreview, preview_rates
from .inventory import read_inventory
from .preset_updates import preset_for_update, save_presets


class StaleRatePreview(Exception):
    def __init__(self, current: RatePreview | None) -> None:
        self.current = current


def save_rates(col: Collection, confirmed: RatePreview) -> OpChanges:
    edit = confirmed.edit
    try:
        clock = read_study_day_clock(col)
        current = preview_rates(read_inventory(col, timing=(clock.today, clock.next_rollover)), edit)
    except ValueError as error:
        raise StaleRatePreview(None) from error
    if current != confirmed:
        raise StaleRatePreview(current)
    if not current.changes_rates:
        return OpChanges()

    if edit.kind == "preset":
        preset_id = DeckConfigId(next(iter(edit.ids)))
        config = preset_for_update(col, preset_id)
        assert edit.rate is not None
        config.config.new_per_day = edit.rate
        return save_presets(col, [config])

    updates = []
    for row in current.rows:
        if row.current.this_deck == row.proposed.this_deck:
            continue
        deck = col._backend.get_deck(row.deck.id)
        if deck is None or not deck.HasField("normal"):
            raise StaleRatePreview(None)
        if edit.rate is None:
            deck.normal.ClearField("new_limit")
        else:
            deck.normal.new_limit = edit.rate
        updates.append(deck)

    changes = OpChanges()

    def save_batch() -> None:
        nonlocal changes
        undo_step = col.add_custom_undo_entry("Change New-Card Rates")
        try:
            for deck in updates:
                col._backend.update_deck(deck)
        except Exception as error:
            # SQL rollback does not rewind Anki's in-memory history. Group any
            # recorded writes before rolling back their data. A native backend
            # failure can already have cleared the entry and earlier history.
            try:
                col.merge_undo_entries(undo_step)
            except Exception as undo_error:
                error.add_note(f"Unable to group the rolled-back Undo entry: {undo_error}")
            raise
        changes = col.merge_undo_entries(undo_step)

    # Anki serializes the operation and this transaction keeps an error on
    # any update from committing only part of the deck batch.
    col.db.transact(save_batch)
    return changes
