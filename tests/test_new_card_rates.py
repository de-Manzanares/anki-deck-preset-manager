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
        self.assertTrue(changes.deck_config and changes.deck and changes.config)
        record = col.get_config(self.rates.PAUSED_RATES_KEY)
        self.assertEqual(record["version"], 1)
        self.assertEqual(record["day"], col.sched.today)
        self.assertNotIn(DEFAULT_DECK_ID, {row[0] for row in record["decks"]})
        self.assertEqual(col.decks.get_legacy(DEFAULT_DECK_ID)["newLimitToday"],
                         {"limit": 3, "today": col.sched.today - 1})
        self.assertEqual(dict(record["presets"]), {row.id: row.rate for row in preview.presets})
        self.assertEqual(
            {did: (recurring, today) for did, recurring, today in record["decks"]},
            {did: (row.limit.this_deck, row.limit.today) for did, row in overrides.items()},
        )
        self.assertEqual(col.undo_status().undo, "Pause All New Cards")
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
        self.assertIsNone(col.get_config(self.rates.PAUSED_RATES_KEY))
        self.assertEqual(col.undo_status().undo, "Prior scheduling change")
        col.redo()
        self.assertEqual(col.get_config(self.rates.PAUSED_RATES_KEY), record)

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
        self.assertEqual(col.get_config(self.rates.PAUSED_RATES_KEY), record)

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
        with self.assertRaisesRegex(RuntimeError, "already paused"):
            self.rates.zero_new_card_rates(col, self.rates.read_zero_preview(col))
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

    def pause(self):
        self.rates.zero_new_card_rates(self.col, self.rates.read_zero_preview(self.col))
        return self.col.get_config(self.rates.PAUSED_RATES_KEY)

    def resume(self):
        preview = self.rates.read_resume_preview(self.col)
        return self.rates.resume_new_card_rates(self.col, preview)

    def test_resume_uses_native_ids_and_restores_only_captured_fields_after_reopen(self):
        col, example = self.col, self.example
        zero = col.decks.add_config("Zero preset")
        zero["new"]["perDay"] = 0
        col.decks.update_config(zero)
        col.set_config("applyAllParentLimits", True)
        col.remove_config("cardStateCustomizer")
        col.remove_config("newCardsIgnoreReviewLimit")
        col.remove_config("fsrsHealthCheck")
        settings = col.all_config()
        record = self.pause()
        self.assertEqual(col.all_config(), {**settings, self.rates.PAUSED_RATES_KEY: record})
        self.assertNotIn(zero["id"], dict(record["presets"]))

        col.close()
        col.reopen()
        self.assertEqual(col.get_config(self.rates.PAUSED_RATES_KEY), record)
        col.decks.rename(example.french, "Moved French")
        french = col._backend.get_deck(example.french)
        french.normal.config_id = example.travel
        french.normal.new_limit = 9
        french.normal.review_limit = 91
        col._backend.update_deck(french)
        trips = col._backend.get_deck(example.trips)
        trips.normal.new_limit_today.limit = 13
        trips.normal.new_limit_today.today = col.sched.today
        col._backend.update_deck(trips)
        preset = col.decks.get_config(example.language)
        preset["name"] = "Renamed preset"
        preset["new"]["perDay"] = 8
        preset["rev"]["perDay"] = 191
        col.decks.update_config(preset)
        new_deck = add_deck(col, "Added while paused", example.language, newLimit=17)
        with self.assertRaisesRegex(RuntimeError, "already paused"):
            self.pause()
        self.assertEqual(col.get_config(self.rates.PAUSED_RATES_KEY), record)

        preview = self.rates.read_resume_preview(col)
        rows = {(row.id, row.scope): row for row in preview.rows}
        scope = self.rates.RateScope
        for did, field, name, old, saved in (
            (example.language, scope.PRESET, "Renamed preset", 8, 23),
            (example.french, scope.THIS_DECK, "Moved French", 9, 15),
            (example.trips, scope.THIS_DECK, "Trips", None, 0),
            (example.phrases, scope.TODAY_ONLY, "Trips::Phrases", None, 0),
        ):
            row = rows[(did, field)]
            self.assertEqual((row.name, row.current, row.saved, row.skip), (name, old, saved, None))
        self.assertNotIn((example.trips, scope.TODAY_ONLY), rows)
        self.assertNotIn((new_deck, scope.THIS_DECK), rows)
        prior = col.undo_status().undo
        before = self.state()
        changes = self.rates.resume_new_card_rates(col, preview)
        self.assertTrue(changes.config and changes.deck and changes.deck_config)
        self.assertEqual(col.undo_status().undo, "Resume All New Cards")
        self.assertIsNone(col.get_config(self.rates.PAUSED_RATES_KEY))
        after = self.state()

        french = col._backend.get_deck(example.french)
        self.assertEqual(french.normal.config_id, example.travel)
        self.assertEqual(french.normal.review_limit, 91)
        self.assertEqual(french.normal.new_limit, 15)
        self.assertEqual(french.normal.new_limit_today.limit, 5)
        self.assertEqual(french.normal.new_limit_today.today, record["day"])
        trips = col._backend.get_deck(example.trips)
        self.assertTrue(trips.normal.HasField("new_limit"))
        self.assertEqual(trips.normal.new_limit, 0)
        self.assertEqual(trips.normal.new_limit_today.limit, 13)
        phrases = col._backend.get_deck(example.phrases)
        self.assertTrue(phrases.normal.HasField("new_limit_today"))
        self.assertEqual(phrases.normal.new_limit_today.limit, 0)
        preset = col.decks.get_config(example.language)
        self.assertEqual((preset["name"], preset["new"]["perDay"], preset["rev"]["perDay"]),
                         ("Renamed preset", 23, 191))
        self.assertEqual(col.decks.get_legacy(new_deck)["newLimit"], 17)
        col.undo()
        self.assertEqual(self.state(), before)
        self.assertEqual(col.get_config(self.rates.PAUSED_RATES_KEY), record)
        self.assertEqual(col.undo_status().undo, prior)
        col.redo()
        self.assertEqual(self.state(), after)
        self.assertIsNone(col.get_config(self.rates.PAUSED_RATES_KEY))

    def test_resume_skips_missing_filtered_and_expired_including_all_skipped(self):
        col, example = self.col, self.example
        default = col.decks.get_config(DEFAULT_DECK_CONF_ID)
        default["new"]["perDay"] = 0
        col.decks.update_config(default)
        for pid in (example.language, example.travel):
            preset = col.decks.get_config(pid)
            preset["new"]["perDay"] = 0
            col.decks.update_config(preset)
        record = self.pause()
        col.decks.remove_config(example.unassigned)
        col.decks.remove([example.trips])  # Includes its child Trips::Phrases.
        did = example.french
        deck = col._backend.get_deck(did)
        deck.filtered.CopyFrom(col._backend.get_deck(example.filtered).filtered)
        col._backend.update_deck(deck)
        col.crt -= 86_400
        col.close()
        col.reopen()
        preview = self.rates.read_resume_preview(col)
        self.assertEqual(len(preview.rows), len(record["presets"]) + 4)
        skips = {(row.id, row.scope): row.skip for row in preview.rows}
        self.assertIn("Preset was removed", skips.values())
        self.assertIn("Deck was removed", skips.values())
        self.assertIn("Deck is filtered", skips.values())
        before = self.state()
        changes = self.rates.resume_new_card_rates(col, preview)
        self.assertTrue(changes.config)
        self.assertFalse(changes.deck or changes.deck_config)
        self.assertEqual(self.state(), before)
        self.assertIsNone(col.get_config(self.rates.PAUSED_RATES_KEY))
        col.undo()
        self.assertEqual(col.get_config(self.rates.PAUSED_RATES_KEY), record)

    def test_resume_reconfirms_after_rename_override_or_study_day_drift(self):
        col, example = self.col, self.example
        record = self.pause()
        for change in ("rename", "override", "day"):
            with self.subTest(change=change):
                preview = self.rates.read_resume_preview(col)
                if change == "rename":
                    col.decks.rename(example.french, "French lessons")
                elif change == "override":
                    deck = col._backend.get_deck(example.french)
                    deck.normal.new_limit = 31
                    col._backend.update_deck(deck)
                else:
                    col.crt -= 86_400
                    col.close()
                    col.reopen()
                    deck = col._backend.get_deck(example.french)
                    deck.normal.new_limit_today.limit = 43
                    deck.normal.new_limit_today.today = col.sched.today
                    col._backend.update_deck(deck)
                before = self.state()
                undo = col.undo_status()
                with self.assertRaises(self.rates.StaleResumePreview) as error:
                    self.rates.resume_new_card_rates(col, preview)
                self.assertEqual(error.exception.preview, self.rates.read_resume_preview(col))
                self.assertEqual(self.state(), before)
                self.assertEqual(col.undo_status(), undo)
                self.assertEqual(col.get_config(self.rates.PAUSED_RATES_KEY), record)
        preview = self.rates.read_resume_preview(col)
        self.assertTrue(any(row.skip == "Study day ended" for row in preview.rows))
        self.rates.resume_new_card_rates(col, preview)
        deck = col._backend.get_deck(example.french)
        self.assertEqual(deck.normal.new_limit, 15)
        self.assertEqual(deck.normal.new_limit_today.limit, 43)
        self.assertEqual(deck.normal.new_limit_today.today, col.sched.today)
        self.assertFalse(col._backend.get_deck(example.phrases).normal.HasField("new_limit_today"))

    def test_noop_pause_and_invalid_records_do_not_write(self):
        col = self.col
        for preset in col.decks.all_config():
            preset["new"]["perDay"] = 0
            col.decks.update_config(preset)
        for draft in col.decks.all():
            if not draft["dyn"]:
                draft.pop("newLimit", None)
                draft.pop("newLimitToday", None)
                col.decks.update_dict(draft)
        before = col.undo_status()
        self.assertIsNone(self.pause())
        self.assertEqual(col.undo_status(), before)

        config = self.rates.PAUSED_RATES_KEY
        for invalid in (None, {"version": 2}, {"version": 1, "day": True}, {
            "version": 1, "day": col.sched.today,
            "presets": [], "decks": [[self.example.french, None, None]],
        }):
            with self.subTest(invalid=invalid):
                col.set_config(config, invalid)
                before = self.state()
                undo = col.undo_status()
                self.assertEqual(self.rates.rate_action_availability(col), (False, False))
                with self.assertRaisesRegex(RuntimeError, "pause record"):
                    self.pause()
                with self.assertRaisesRegex(RuntimeError, "pause record"):
                    self.resume()
                self.assertEqual(self.state(), before)
                self.assertEqual(col.undo_status(), undo)
                self.assertEqual(col.get_config(config, object()), invalid)

    def test_config_write_failures_restore_settings_record_and_prior_undo(self):
        col = self.col
        for action in ("pause", "resume"):
            with self.subTest(action=action):
                if action == "resume":
                    self.pause()
                before = (self.state(), col.all_config())
                previous = col.undo_status().undo
                method = "set_config" if action == "pause" else "remove_config"
                native = getattr(col, method)

                def fail_after_record_write(key, *args, **kwargs):
                    changes = native(key, *args, **kwargs)
                    if key == self.rates.PAUSED_RATES_KEY:
                        raise RuntimeError("after native record write")
                    return changes

                with patch.object(col, method, side_effect=fail_after_record_write):
                    with self.assertRaisesRegex(RuntimeError, "after native record write"):
                        getattr(self, action)()
                self.assertEqual((self.state(), col.all_config()), before)
                self.assertEqual(col.undo_status().undo, previous)
                self.assertFalse(col.undo_status().redo)

    def test_rollover_during_resume_restores_record_and_requires_fresh_confirmation(self):
        col = self.col
        record = self.pause()
        preview = self.rates.read_resume_preview(col)
        initial_timing = col._backend.sched_timing_today()
        timing = initial_timing
        remove_config = col.remove_config

        def cross_study_day(key):
            nonlocal timing
            changes = remove_config(key)
            if key == self.rates.PAUSED_RATES_KEY:
                timing = type(initial_timing)(
                    days_elapsed=initial_timing.days_elapsed + 1,
                    next_day_at=initial_timing.next_day_at + 86_400,
                )
            return changes

        before = (self.state(), col.all_config(), col.undo_status())
        with (patch.object(col._backend, "sched_timing_today", side_effect=lambda: timing),
              patch.object(col, "remove_config", side_effect=cross_study_day)):
            with self.assertRaises(self.rates.StaleResumePreview) as error:
                self.rates.resume_new_card_rates(col, preview)
            self.assertEqual(error.exception.preview, self.rates.read_resume_preview(col))
            self.assertEqual(error.exception.preview.study_day, record["day"] + 1)
            self.assertTrue(any(row.skip == "Study day ended"
                                for row in error.exception.preview.rows))

        self.assertEqual((self.state(), col.all_config()), before[:2])
        self.assertEqual(col.undo_status().undo, before[2].undo)
        self.assertFalse(col.undo_status().redo)

    def test_unreadable_native_pause_record_is_neither_absent_nor_overwritten(self):
        col = self.col
        key = self.rates.PAUSED_RATES_KEY
        # The config API cannot write malformed JSON. Simulate a damaged row
        # in this disposable collection to exercise the native read behavior.
        col.db.execute(
            "insert into config (key, usn, mtime_secs, val) values (?, 0, 0, cast(? as blob))",
            key, "invalid JSON",
        )
        before = self.state()
        undo = col.undo_status()
        self.assertEqual(self.rates.rate_action_availability(col), (False, False))
        with self.assertRaisesRegex(RuntimeError, "pause record"):
            self.pause()
        with self.assertRaisesRegex(RuntimeError, "pause record"):
            self.resume()
        self.assertEqual(self.state(), before)
        self.assertEqual(col.undo_status(), undo)
        self.assertEqual(bytes(col.db.scalar("select val from config where key = ?", key)), b"invalid JSON")

    def test_resume_supports_native_signed_preset_and_deck_ids(self):
        col = self.col
        preset = col.decks.get_config(DEFAULT_DECK_CONF_ID)
        preset.update(id=-21, name="Native signed preset")
        preset["new"]["perDay"] = 31
        col.decks.update_config(preset)
        deck = col.decks.get_legacy(DEFAULT_DECK_ID)
        deck.update(id=-42, name="Native signed deck", newLimit=12, conf=-21)
        col.decks.update(deck)

        self.pause()
        self.assertEqual(col.decks.get_config(-21)["new"]["perDay"], 0)
        self.assertIsNone(col.decks.get_legacy(-42)["newLimit"])
        self.assertEqual(self.rates.rate_action_availability(col), (False, True))
        self.resume()
        self.assertEqual(col.decks.get_config(-21)["new"]["perDay"], 31)
        self.assertEqual(col.decks.get_legacy(-42)["newLimit"], 12)
        self.assertEqual(self.rates.rate_action_availability(col), (True, False))
