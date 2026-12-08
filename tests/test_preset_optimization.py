from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
import unittest

from anki.collection import Collection
from anki.decks import (
    DEFAULT_DECK_CONF_ID, UpdateDeckConfigs, UpdateDeckConfigsMode,
)
from anki.stats_pb2 import RevlogEntry

from tests.fixtures import add_deck


class PresetOptimizationTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.col = Collection(str(Path(folder) / "collection.anki2"))
        self.addCleanup(self.col.close)
        self.col.set_config("fsrs", True)

    def test_optimize_all_uses_current_preset_assignments_after_a_pooled_fit(self):
        biology = add_deck(self.col, "Biology", DEFAULT_DECK_CONF_ID)
        chemistry = add_deck(self.col, "Chemistry", DEFAULT_DECK_CONF_ID)
        self.add_review_history(biology, long_interval_recall=0.30)
        self.add_review_history(chemistry, long_interval_recall=0.35)
        pooled_search = "deck:Biology OR deck:Chemistry"

        preset = self.col.decks.add_config("Science classes")
        preset_id = preset["id"]
        initial = self.col._backend.get_deck_config(preset_id).config
        pooled = self.fit(pooled_search, initial)
        biology_fit = self.fit("deck:Biology", initial)
        chemistry_fit = self.fit("deck:Chemistry", initial)
        self.assertTrue(pooled.params)
        self.assertTrue(biology_fit.params)
        self.assertTrue(chemistry_fit.params)
        self.assertGreater(biology_fit.fsrs_items, 0)
        self.assertGreater(chemistry_fit.fsrs_items, 0)
        self.assertEqual(pooled.fsrs_items, biology_fit.fsrs_items + chemistry_fit.fsrs_items)
        self.assertNotEqual(pooled.params, biology_fit.params)
        self.assertNotEqual(pooled.params, chemistry_fit.params)

        preset["fsrsParams6"] = list(pooled.params)
        self.col.decks.update_config(preset)
        physics = add_deck(self.col, "Physics", preset_id)
        self.add_review_history(physics, long_interval_recall=0.20)
        self.add_review_history(physics, long_interval_recall=0.15, cram_only=True)

        for deck_id in (biology, chemistry):
            self.assertEqual(self.col.decks.get_legacy(deck_id)["conf"], DEFAULT_DECK_CONF_ID)
        self.assertEqual(self.col.decks.get_legacy(physics)["conf"], preset_id)
        saved = self.col._backend.get_deck_config(preset_id).config
        self.assertEqual(saved.fsrs_params_6, pooled.params)
        self.assertEqual(saved.param_search, "")

        # The native optimizer ignores cram-only logs even on an assigned deck.
        eligible_search = "deck:Physics -tag:cram-only"
        current = self.fit(eligible_search, saved)
        self.assertGreater(current.fsrs_items, 0)
        cram_search = "deck:Physics tag:cram-only"
        self.assertTrue(self.col.find_cards(cram_search))
        self.assertEqual(self.fit(cram_search, saved).fsrs_items, 0)

        options = self.col.decks.get_deck_configs_for_update(physics)
        # Check that each incorrect scope or fallback would fail the assertion below.
        stale = self.fit(pooled_search, saved)
        union = self.fit(f"({pooled_search}) OR ({eligible_search})", saved)
        self.assertEqual(union.fsrs_items, pooled.fsrs_items + current.fsrs_items)
        self.assertNotEqual(current.params, saved.fsrs_params_6, "No-op")
        self.assertNotEqual(current.params, options.defaults.config.fsrs_params_6, "Default fallback")
        self.assertNotEqual(current.params, stale.params, "Stale pool")
        self.assertNotEqual(current.params, union.params, "Union of old and new classes")

        selected = next(entry.config for entry in options.all_config if entry.config.id == preset_id)
        self.col.decks.update_deck_configs(UpdateDeckConfigs(
            target_deck_id=physics,
            configs=[selected],
            mode=UpdateDeckConfigsMode.UPDATE_DECK_CONFIGS_MODE_COMPUTE_ALL_PARAMS,
            limits=options.current_deck.limits,
            fsrs=options.fsrs,
        ))

        reoptimized = self.col._backend.get_deck_config(preset_id).config
        self.assertEqual(reoptimized.fsrs_params_6, current.params)
        self.assertEqual(reoptimized.param_search, "")

    def fit(self, search, config):
        return self.col._backend.compute_fsrs_params(
            search=search,
            current_params=config.fsrs_params_6,
            ignore_revlogs_before_ms=0,
            num_of_relearning_steps=len(config.relearn_steps),
            health_check=False,
        )

    def add_review_history(self, deck_id, *, long_interval_recall, cram_only=False):
        """Seed repeatable learning and review histories for the native optimizer."""
        random = Random(82)
        model = self.col.models.by_name("Basic")
        day_ms = 86_400_000
        # Revlog timestamps are collection-wide keys. Offset each group of cards.
        offset_ms = self.col.db.scalar("select count(*) from revlog")
        start_ms = (self.col.sched.day_cutoff - 43_200) * 1000 - 800 * day_ms + offset_ms
        rows = []
        factor = 0 if cram_only else 2500
        for card_number in range(96):
            note = self.col.new_note(model)
            note["Front"] = f"{deck_id}:{cram_only}:{card_number}"
            if cram_only:
                note.add_tag("cram-only")
            self.col.add_note(note, deck_id)
            card_id = note.cards()[0].id
            timestamp = start_ms + card_number
            previous_interval = 0
            for review_number in range(22):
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
        self.col.db.executemany(
            "insert into revlog (id, cid, usn, ease, ivl, lastIvl, factor, time, type)"
            " values (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
