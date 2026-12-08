import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from anki.collection import Collection
from anki.decks import DEFAULT_DECK_CONF_ID, DEFAULT_DECK_ID
from anki_deck_preset_manager.inventory import read_inventory
from tests.fixtures import add_deck, add_example


class NewCardRatesTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.col = Collection(str(Path(self.directory.name) / "collection.anki2"))
        self.addCleanup(self.col.close)
        self.example = add_example(self.col)

    def assigned(self):
        return next(
            deck for preset in read_inventory(self.col).presets
            for deck in preset.decks if deck.id == self.example.french
        )

    def edit(self, scope, rate, *, inventory=None):
        from anki_deck_preset_manager.new_card_rates import edit_deck_rate

        inventory = inventory or read_inventory(self.col)
        preset = next(preset for preset in inventory.presets if preset.id == self.example.language)
        deck = next(deck for deck in preset.decks if deck.id == self.example.french)
        return edit_deck_rate(self.col, preset, deck, scope, rate, study_day=inventory.study_day)

    def test_shared_edit_changes_only_preset_rate_and_rejects_drift_in_affected_decks(self):
        from anki_deck_preset_manager.new_card_rates import RateScope, StaleDeckRate

        col, example = self.col, self.example
        col.set_config("applyAllParentLimits", True)
        col.remove_config("cardStateCustomizer")
        col.remove_config("newCardsIgnoreReviewLimit")
        col.remove_config("fsrsHealthCheck")
        saved_options = col.all_config()
        original = col._backend.get_deck_config(example.language)
        saved_decks = {row.id: col._backend.get_deck(row.id) for row in col.decks.all_names_and_ids()}
        saved_presets = {row["id"]: col._backend.get_deck_config(row["id"])
                         for row in col.decks.all_config() if row["id"] != example.language}

        for invalid in (None, -1, 10_000):
            with self.assertRaises(ValueError):
                self.edit(RateScope.PRESET, invalid)
        self.assertTrue(self.edit(RateScope.PRESET, 0).deck_config)
        stored = col._backend.get_deck_config(example.language)
        self.assertEqual(stored.config.new_per_day, 0)
        self.assertEqual(col.all_config(), saved_options)
        self.assertEqual(self.assigned().new.effective_today, 5)
        stored.config.new_per_day = original.config.new_per_day
        stored.mtime_secs, stored.usn = original.mtime_secs, original.usn
        self.assertEqual(stored, original)
        self.assertEqual({did: col._backend.get_deck(did) for did in saved_decks}, saved_decks)
        self.assertEqual(
            {pid: col._backend.get_deck_config(pid) for pid in saved_presets}, saved_presets,
        )
        col.undo()
        self.assertEqual(col._backend.get_deck_config(example.language), original)
        self.assertEqual(col.all_config(), saved_options)
        col.redo()
        self.assertEqual(col._backend.get_deck_config(example.language).config.new_per_day, 0)
        self.assertEqual(col.all_config(), saved_options)
        col.undo()

        inventory = read_inventory(col)
        add_deck(col, "Newly assigned", example.language)
        undo = col.undo_status()
        with self.assertRaises(StaleDeckRate):
            self.edit(RateScope.PRESET, 35, inventory=inventory)
        self.assertEqual(col.undo_status(), undo)

    def test_shared_edit_rolls_back_if_restoring_native_options_fails(self):
        from anki_deck_preset_manager.new_card_rates import RateScope

        col = self.col
        col.remove_config("cardStateCustomizer")
        col.set_config("rateTestMarker", True, undoable=True)
        saved_options = col.all_config()
        original = col._backend.get_deck_config(self.example.language)
        previous = col.undo_status()

        with patch.object(col, "remove_config", side_effect=RuntimeError("Option write failed")):
            with self.assertRaisesRegex(RuntimeError, "Option write failed"):
                self.edit(RateScope.PRESET, 42)

        self.assertEqual(col._backend.get_deck_config(original.id), original)
        self.assertEqual(col.all_config(), saved_options)
        status = col.undo_status()
        self.assertEqual((status.undo, status.redo), (previous.undo, previous.redo))
        col.undo()
        self.assertIsNone(col.get_config("rateTestMarker"))

    def test_today_only_preserves_recurring_rate_clears_and_expires_on_native_rollover(self):
        from anki_deck_preset_manager.new_card_rates import RateScope, StaleDeckRate

        col, example = self.col, self.example
        original = col._backend.get_deck(example.french)
        preset = col._backend.get_deck_config(example.language)
        self.assertTrue(self.edit(RateScope.TODAY_ONLY, None).deck)
        self.assertFalse(col._backend.get_deck(example.french).normal.HasField("new_limit_today"))
        self.assertEqual(self.assigned().new.effective_today, 15)
        col.undo()
        self.assertEqual(col._backend.get_deck(example.french), original)
        self.assertTrue(self.edit(RateScope.TODAY_ONLY, 0).deck)
        active = col._backend.get_deck(example.french)
        self.assertEqual(active.normal.new_limit_today.today, col.sched.today)
        self.assertEqual(self.assigned().new.effective_today, 0)
        active.normal.new_limit_today.CopyFrom(original.normal.new_limit_today)
        active.mtime_secs, active.usn = original.mtime_secs, original.usn
        self.assertEqual(active, original)
        self.assertEqual(col._backend.get_deck_config(example.language), preset)
        inventory = read_inventory(col)
        today = col.sched.today
        col.crt -= 86_400
        col.close()
        col.reopen()
        self.assertEqual(col.sched.today, today + 1)
        self.assertIsNone(self.assigned().new.today)
        self.assertEqual(self.assigned().new.effective_today, 15)
        with self.assertRaises(StaleDeckRate):
            self.edit(RateScope.TODAY_ONLY, 2, inventory=inventory)

    def test_edit_preserves_today_and_other_settings_and_can_undo(self):
        from anki_deck_preset_manager.new_card_rates import RateScope

        col = self.col
        example = self.example
        before = col._backend.get_deck(example.french)
        sibling = col._backend.get_deck(example.vocabulary)
        parent = col._backend.get_deck(DEFAULT_DECK_ID)
        preset = col._backend.get_deck_config(example.language)

        for value in (9_999, 0, None):
            with self.subTest(value=value):
                previous = col.undo_status()
                changes = self.edit(RateScope.THIS_DECK, value)
                self.assertTrue(changes.deck)
                self.assertEqual(self.assigned().new.this_deck, value)
                self.assertEqual(self.assigned().new.today, 5)
                edited = col._backend.get_deck(example.french)
                edited.normal.ClearField("new_limit")
                if before.normal.HasField("new_limit"):
                    edited.normal.new_limit = before.normal.new_limit
                edited.mtime_secs = before.mtime_secs
                edited.usn = before.usn
                self.assertEqual(edited, before)
                self.assertEqual(col._backend.get_deck(example.vocabulary), sibling)
                self.assertEqual(col._backend.get_deck(DEFAULT_DECK_ID), parent)
                self.assertEqual(col._backend.get_deck_config(example.language), preset)
                col.undo()
                self.assertEqual(col._backend.get_deck(example.french), before)
                self.assertEqual(col.undo_status().undo, previous.undo)

    def test_invalid_unchanged_and_stale_edits_do_not_write(self):
        from anki_deck_preset_manager.new_card_rates import RateScope, StaleDeckRate

        col = self.col
        example = self.example
        snapshot = read_inventory(col)
        before = col._backend.get_deck(example.french)
        undo = col.undo_status()
        for value in (-1, 1.5, True, 10_000, "20"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.edit(RateScope.THIS_DECK, value, inventory=snapshot)
        self.assertFalse(self.edit(RateScope.THIS_DECK, 15, inventory=snapshot).deck)
        self.assertEqual(col.undo_status(), undo)
        self.assertEqual(col._backend.get_deck(example.french), before)

        changed = col._backend.get_deck(example.french)
        changed.normal.new_limit_today.limit = 4
        col._backend.update_deck(changed)
        undo = col.undo_status()
        with self.assertRaises(StaleDeckRate):
            self.edit(RateScope.THIS_DECK, 6, inventory=snapshot)
        self.assertEqual(col.undo_status(), undo)
        self.assertEqual(self.assigned().new.this_deck, 15)
        self.assertEqual(self.assigned().new.today, 4)

    def test_saved_rate_applies_after_rollover(self):
        from anki_deck_preset_manager.new_card_rates import RateScope

        self.edit(RateScope.THIS_DECK, 40)
        self.assertEqual(self.assigned().new.today, 5)
        self.col.crt -= 86_400
        self.col.close()
        self.col.reopen()
        self.assertIsNone(self.assigned().new.today)
        self.assertEqual(self.assigned().new.this_deck, 40)
        self.assertEqual(
            self.col.decks.get_config(DEFAULT_DECK_CONF_ID)["new"]["perDay"], 20,
        )


class ZeroNewCardRatesTest(unittest.TestCase):
    def setUp(self):
        from anki_deck_preset_manager import new_card_rates

        self.rates = new_card_rates
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.col = Collection(str(Path(self.directory.name) / "collection.anki2"))
        self.addCleanup(self.col.close)
        self.example = add_example(self.col)

    def state(self):
        col = self.col
        return (
            {p["id"]: col._backend.get_deck_config(p["id"])
             for p in col.decks.all_config()},
            {d["id"]: col._backend.get_deck(d["id"]) for d in col.decks.all()},
        )

    def test_preview_and_zero_all_preserve_other_settings_and_undo(self):
        col = self.col
        example = self.example
        # Exercise more steps than the native Undo stack can retain ungrouped.
        for index in range(36):
            add_deck(col, f"Override {index:02}", example.language, newLimit=index)
        note = col.new_note(col.models.by_name("Basic"))
        note["Front"] = "A new card in French"
        col.add_note(note, example.french)
        card_id = note.card_ids()[0]
        card = col.get_card(card_id)
        prior = col.add_custom_undo_entry("Prior scheduling change")
        card.due = 13
        col.update_card(card)
        col.merge_undo_entries(prior)
        card_before = card._to_backend_card()

        preview = self.rates.read_zero_preview(col)
        presets = {preset.id: preset for preset in preview.presets}
        self.assertEqual(presets[DEFAULT_DECK_CONF_ID].name, "Default")
        self.assertEqual(presets[DEFAULT_DECK_CONF_ID].rate, 20)
        self.assertEqual(presets[example.unassigned].name, "Unassigned")
        self.assertEqual(presets[example.unassigned].rate, 20)
        overrides = {deck.id: deck for deck in preview.decks if deck.has_overrides}
        self.assertEqual(overrides[example.french].limit.this_deck, 15)
        self.assertEqual(overrides[example.french].limit.today, 5)
        self.assertEqual(overrides[example.phrases].limit.today, 0)
        self.assertNotIn(DEFAULT_DECK_ID, overrides)  # Its Today-only limit expired.
        self.assertNotIn(example.filtered, overrides)

        old_presets, old_decks = self.state()
        changes = self.rates.zero_new_card_rates(col, preview)
        self.assertTrue(changes.deck_config and changes.deck)
        new_presets, new_decks = self.state()
        for preset_id, saved in new_presets.items():
            before = old_presets[preset_id]
            self.assertEqual(saved.config.new_per_day, 0)
            saved.config.new_per_day = before.config.new_per_day
            saved.mtime_secs, saved.usn = before.mtime_secs, before.usn
            self.assertEqual(saved, before)
        for deck_id, saved in new_decks.items():
            before = old_decks[deck_id]
            if deck_id in overrides:
                self.assertFalse(saved.normal.HasField("new_limit"))
                self.assertFalse(saved.normal.HasField("new_limit_today"))
                if before.normal.HasField("new_limit"):
                    saved.normal.new_limit = before.normal.new_limit
                if before.normal.HasField("new_limit_today"):
                    saved.normal.new_limit_today.CopyFrom(before.normal.new_limit_today)
                saved.mtime_secs, saved.usn = before.mtime_secs, before.usn
            self.assertEqual(saved, before)
        self.assertEqual(col.get_card(card_id)._to_backend_card(), card_before)
        col.undo()
        self.assertEqual(self.state(), (old_presets, old_decks))
        self.assertEqual(col.undo_status().undo, "Prior scheduling change")
        col.redo()

        def check_zero_today():
            levels = [d.new for p in read_inventory(col).presets for d in p.decks]
            self.assertTrue(levels)
            self.assertTrue(all(level.preset == 0 and level.this_deck is None and level.today is None
                                for level in levels))
        check_zero_today()
        col.crt -= 86_400
        col.close()
        col.reopen()
        check_zero_today()

    def test_stale_rate_assignment_override_and_rollover_require_fresh_preview(self):
        col = self.col
        example = self.example
        for change in ("rate", "assignment", "override", "rollover"):
            with self.subTest(change=change):
                old = self.rates.read_zero_preview(col)
                if change == "rate":
                    config = col.decks.get_config(example.unassigned)
                    config["new"]["perDay"] = 68
                    col.decks.update_config(config)
                elif change in ("assignment", "override"):
                    deck = col._backend.get_deck(example.french)
                    if change == "assignment":
                        deck.normal.config_id = example.travel
                    else:
                        deck.normal.new_limit_today.limit = 6
                    col._backend.update_deck(deck)
                else:
                    col.crt -= 86_400
                    col.close()
                    col.reopen()
                before = self.state()
                undo = col.undo_status()
                with self.assertRaises(self.rates.StaleZeroPreview) as raised:
                    self.rates.zero_new_card_rates(col, old)
                self.assertEqual(self.state(), before)
                self.assertEqual(col.undo_status(), undo)
                self.assertEqual(raised.exception.preview, self.rates.read_zero_preview(col))
        self.rates.zero_new_card_rates(col, raised.exception.preview)
        self.assertFalse(self.rates.read_zero_preview(col).has_changes)
        undo = col.undo_status()
        changes = self.rates.zero_new_card_rates(col, self.rates.read_zero_preview(col))
        self.assertFalse(col.op_made_changes(changes))
        self.assertEqual(col.undo_status(), undo)

    def test_rollover_during_batch_rolls_back_and_requires_fresh_confirmation(self):
        col = self.col
        tomorrow = col._backend.get_deck(self.example.vocabulary)
        old_timing = col._backend.sched_timing_today()
        tomorrow.normal.new_limit_today.today = old_timing.days_elapsed + 1
        tomorrow.normal.new_limit_today.limit = 17
        col._backend.update_deck(tomorrow)
        new_timing = type(old_timing)(
            days_elapsed=old_timing.days_elapsed + 1,
            next_day_at=old_timing.next_day_at + 86_400,
        )
        timing = old_timing
        preview = self.rates.read_zero_preview(col)
        before = self.state()
        undo = col.undo_status()
        save_presets = self.rates.save_presets

        def save_across_rollover(col, configs):
            nonlocal timing
            changes = save_presets(col, configs)
            timing = new_timing
            return changes

        with (patch.object(col._backend, "sched_timing_today", side_effect=lambda: timing),
              patch.object(self.rates, "save_presets", side_effect=save_across_rollover)):
            with self.assertRaises(self.rates.StaleZeroPreview) as raised:
                self.rates.zero_new_card_rates(col, preview)
            fresh = self.rates.read_zero_preview(col)
            self.assertEqual(raised.exception.preview, fresh)
            rates = {row.id: row.limit for row in fresh.decks}
            self.assertIsNone(rates[self.example.french].today)
            self.assertEqual(rates[self.example.vocabulary].today, 17)
            self.assertEqual(self.state(), before)
            self.assertEqual(col.undo_status().undo, undo.undo)
            self.assertFalse(col.undo_status().redo)

    def test_mid_batch_failure_cannot_be_redone(self):
        col = self.col
        preview = self.rates.read_zero_preview(col)
        before = self.state()
        original = col._backend.update_deck
        calls = 0

        def fail_second_update(deck):
            nonlocal calls
            calls += 1
            changes = original(deck)
            if calls == 2:
                raise RuntimeError("injected failure after a native deck save")
            return changes

        previous = col.undo_status()
        with patch.object(col._backend, "update_deck", side_effect=fail_second_update):
            with self.assertRaisesRegex(RuntimeError, "injected failure"):
                self.rates.zero_new_card_rates(col, preview)
        self.assertGreaterEqual(calls, 2)
        self.assertEqual(self.state(), before)
        self.assertFalse(col.undo_status().redo)
        self.assertEqual(col.undo_status().undo, previous.undo)
        self.rates.zero_new_card_rates(col, preview)
        self.assertFalse(self.rates.read_zero_preview(col).has_changes)
