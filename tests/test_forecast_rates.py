"""Exercise forecast rate changes against a pinned Anki collection."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from anki.collection import Collection
from anki.errors import DBError

from anki_deck_preset_manager.forecast_view import RateEdit, preview_rates
from anki_deck_preset_manager.inventory import read_inventory
from tests.fixtures import add_deck, add_example


class ForecastRateTest(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.col = Collection(str(Path(folder) / "collection.anki2"))
        self.addCleanup(self.col.close)
        self.example = add_example(self.col)

    def preview(self, kind, ids, rate=None):
        return preview_rates(read_inventory(self.col), RateEdit(kind, frozenset(ids), rate))

    def deck(self, did):
        return self.col._backend.get_deck(did)

    def test_shared_rate_changes_only_preset_setting_and_is_undoable(self):
        from anki_deck_preset_manager.forecast_rates import save_rates

        note = self.col.new_note(self.col.models.by_name("Basic"))
        note["Front"] = "Question"
        self.col.add_note(note, self.example.french)
        self.col.sched.set_due_date([note.cards()[0].id], "2")
        cards = self.col.db.all("select * from cards")
        history = self.col.db.all("select * from revlog")
        def effective_options():
            options = self.col.decks.get_deck_configs_for_update(self.example.french)
            return (
                options.card_state_customizer, options.new_cards_ignore_review_limit,
                options.apply_all_parent_limits, options.fsrs, options.fsrs_health_check,
            )

        settings = effective_options()
        stored_settings = self.col.all_config()
        preset = self.example.language
        before = self.col._backend.get_deck_config(preset)
        decks = {deck["id"]: self.deck(deck["id"]) for deck in self.col.decks.all()}
        self.col.db.execute("update col set ls = scm")

        changes = save_rates(self.col, self.preview("preset", {preset}, 0))

        self.assertTrue(changes.deck_config)
        self.assertFalse(changes.card or changes.deck)
        after = self.col._backend.get_deck_config(preset)
        self.assertEqual(after.config.new_per_day, 0)
        after.config.new_per_day = before.config.new_per_day
        after.usn, after.mtime_secs = before.usn, before.mtime_secs
        self.assertEqual(after, before)
        self.assertEqual({did: self.deck(did) for did in decks}, decks)
        self.assertEqual(self.col.db.all("select * from cards"), cards)
        self.assertEqual(self.col.db.all("select * from revlog"), history)
        self.assertEqual(effective_options(), settings)
        self.assertFalse(self.col.schema_changed())
        self.col.undo()
        self.assertEqual(self.col._backend.get_deck_config(preset).config.new_per_day, 23)
        self.assertEqual(self.col.all_config(), stored_settings)

    def test_set_zero_then_clear_batch_preserves_today_and_undoes_together(self):
        from anki_deck_preset_manager.forecast_rates import save_rates

        targets = {self.example.french, self.example.vocabulary}
        before = {deck["id"]: self.deck(deck["id"]) for deck in self.col.decks.all()}
        changes = save_rates(self.col, self.preview("deck", targets, 0))
        self.assertTrue(changes.deck)
        self.assertFalse(changes.card or changes.deck_config)
        for did, original in before.items():
            updated = self.deck(did)
            if did in targets:
                self.assertTrue(updated.normal.HasField("new_limit"))
                self.assertEqual(updated.normal.new_limit, 0)
                updated.normal.ClearField("new_limit")
                if original.normal.HasField("new_limit"):
                    updated.normal.new_limit = original.normal.new_limit
                updated.usn, updated.mtime_secs = original.usn, original.mtime_secs
            self.assertEqual(updated, original)

        save_rates(self.col, self.preview("clear", targets))
        self.assertTrue(all(not self.deck(did).normal.HasField("new_limit") for did in targets))
        self.col.undo()
        self.assertTrue(all(self.deck(did).normal.HasField("new_limit") for did in targets))
        self.assertTrue(all(self.deck(did).normal.new_limit == 0 for did in targets))
        self.col.undo()
        self.assertEqual(self.deck(self.example.french).normal.new_limit, 15)
        self.assertFalse(self.deck(self.example.vocabulary).normal.HasField("new_limit"))

    def test_stale_deck_and_preset_previews_require_new_confirmation(self):
        from anki_deck_preset_manager.forecast_rates import StaleRatePreview, save_rates

        french = self.example.french
        deck_preview = self.preview("deck", {french}, 0)
        preset_preview = self.preview("preset", {self.example.language}, 1)
        new_deck = add_deck(self.col, "Added", self.example.language)
        changed = self.deck(french)
        changed.normal.config_id = self.example.travel
        self.col._backend.update_deck(changed)
        undo = self.col.undo_status()

        with self.assertRaises(StaleRatePreview) as stale_deck:
            save_rates(self.col, deck_preview)
        self.assertEqual(stale_deck.exception.current.rows[0].preset_id, self.example.travel)
        self.assertEqual(self.deck(french).normal.new_limit, 15)
        with self.assertRaises(StaleRatePreview) as stale_preset:
            save_rates(self.col, preset_preview)
        self.assertEqual(
            {row.deck.id for row in stale_preset.exception.current.rows},
            {self.example.vocabulary, new_deck},
        )
        self.assertEqual(self.col._backend.get_deck_config(self.example.language).config.new_per_day, 23)
        self.assertEqual(self.col.undo_status(), undo)

    def test_stale_recheck_does_not_initialize_collection_timing(self):
        from anki_deck_preset_manager.forecast_rates import StaleRatePreview, save_rates

        preview = self.preview("deck", {self.example.french}, 0)
        self.col.decks.rename(self.example.french, "Renamed")
        self.col.remove_config("rollover")
        self.col.remove_config("localOffset")
        self.col.close()
        self.col.reopen()
        settings = self.col.all_config()
        with self.assertRaises(StaleRatePreview):
            save_rates(self.col, preview)
        self.assertEqual(self.col.all_config(), settings)

    def test_second_native_deck_failure_rolls_back_first_update(self):
        from anki_deck_preset_manager.forecast_rates import save_rates

        targets = {self.example.french, self.example.vocabulary}
        self.col.decks.rename(self.example.trips, "Updated Trips")
        preview = self.preview("deck", targets, 12)
        update = self.col._backend.update_deck
        native_calls = []

        def fail_second(deck):
            native_calls.append(deck.id)
            if len(native_calls) == 2:
                raise RuntimeError("Second deck failed")
            return update(deck)

        before = {did: self.deck(did) for did in targets}
        with patch.object(self.col._backend, "update_deck", fail_second):
            with self.assertRaisesRegex(RuntimeError, "Second deck failed"):
                save_rates(self.col, preview)
        self.assertEqual(set(native_calls), targets)
        self.assertEqual({did: self.deck(did) for did in targets}, before)

        # Anki does not restore the in-memory history with its SQL transaction.
        # The failed batch can leave one step, and neither direction may write a rate.
        self.assertEqual(self.col.undo_status().undo, "Change New-Card Rates")
        self.col.undo()
        self.assertEqual({did: self.deck(did) for did in targets}, before)
        self.col.redo()
        self.assertEqual({did: self.deck(did) for did in targets}, before)
        self.col.undo()
        self.col.undo()
        self.assertIsNotNone(self.col.decks.by_name("Trips"))
        self.assertIsNone(self.col.decks.by_name("Updated Trips"))

    def test_native_storage_failure_rolls_back_all_deck_rates(self):
        from anki_deck_preset_manager.forecast_rates import save_rates

        targets = {self.example.french, self.example.vocabulary}
        preview = self.preview("deck", targets, 12)
        self.col.db.execute(
            f"CREATE TEMP TRIGGER refuse_deck_rate BEFORE UPDATE ON decks "
            f"WHEN NEW.id = {self.example.vocabulary} "
            "BEGIN SELECT RAISE(ABORT, 'deck rate storage failure'); END"
        )
        self.col.decks.rename(self.example.trips, "Updated Trips")
        before = {did: self.deck(did) for did in targets}
        self.assertEqual(self.col.undo_status().undo, "Rename Deck")

        with self.assertRaisesRegex(DBError, "deck rate storage failure"):
            save_rates(self.col, preview)

        self.assertEqual({did: self.deck(did) for did in targets}, before)
        self.assertIsNotNone(self.col.decks.by_name("Updated Trips"))
        self.assertFalse(self.col.undo_status().redo)
