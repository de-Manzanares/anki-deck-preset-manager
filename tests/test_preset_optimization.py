from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from anki.collection import Collection
from anki.decks import (
    DEFAULT_DECK_CONF_ID, UpdateDeckConfigs, UpdateDeckConfigsMode,
)

from tests.fsrs_fixture import ELIGIBLE_SEARCH, POOLED_SEARCH, add_optimization_example, fit_fsrs


class PresetOptimizationTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.col = Collection(str(Path(folder) / "collection.anki2"))
        self.addCleanup(self.col.close)

    def test_optimize_current_preset_uses_its_assignments_after_a_pooled_fit(self):
        example = add_optimization_example(self.col)
        pooled = example.pooled
        biology_fit = fit_fsrs(self.col, "deck:Biology", example.initial_config)
        chemistry_fit = fit_fsrs(self.col, "deck:Chemistry", example.initial_config)
        self.assertTrue(pooled.params)
        self.assertTrue(biology_fit.params)
        self.assertTrue(chemistry_fit.params)
        self.assertGreater(biology_fit.fsrs_items, 0)
        self.assertGreater(chemistry_fit.fsrs_items, 0)
        self.assertEqual(pooled.fsrs_items, biology_fit.fsrs_items + chemistry_fit.fsrs_items)
        self.assertNotEqual(pooled.params, biology_fit.params)
        self.assertNotEqual(pooled.params, chemistry_fit.params)

        for deck_id in (example.biology, example.chemistry):
            self.assertEqual(self.col.decks.get_legacy(deck_id)["conf"], DEFAULT_DECK_CONF_ID)
        self.assertEqual(self.col.decks.get_legacy(example.physics)["conf"], example.preset_id)
        saved = self.col._backend.get_deck_config(example.preset_id).config
        self.assertEqual(saved.fsrs_params_6, pooled.params)
        self.assertEqual(saved.param_search, "")

        # The native optimizer ignores cram-only logs even on an assigned deck.
        current = fit_fsrs(self.col, ELIGIBLE_SEARCH, saved)
        self.assertGreater(current.fsrs_items, 0)
        cram_search = "deck:Physics tag:cram-only"
        self.assertTrue(self.col.find_cards(cram_search))
        self.assertEqual(fit_fsrs(self.col, cram_search, saved).fsrs_items, 0)

        options = self.col.decks.get_deck_configs_for_update(example.physics)
        # Check that each incorrect scope or fallback would fail the assertion below.
        stale = fit_fsrs(self.col, POOLED_SEARCH, saved)
        union = fit_fsrs(self.col, f"({POOLED_SEARCH}) OR ({ELIGIBLE_SEARCH})", saved)
        self.assertEqual(union.fsrs_items, pooled.fsrs_items + current.fsrs_items)
        self.assertNotEqual(current.params, saved.fsrs_params_6, "No-op")
        self.assertNotEqual(current.params, options.defaults.config.fsrs_params_6, "Default fallback")
        self.assertNotEqual(current.params, stale.params, "Stale pool")
        self.assertNotEqual(current.params, union.params, "Union of old and new classes")

        unrelated = self.col._backend.get_deck_config(DEFAULT_DECK_CONF_ID).config
        unrelated_fit = fit_fsrs(self.col, "preset:Default -is:suspended", unrelated)
        self.assertGreater(unrelated_fit.fsrs_items, 0)
        self.assertNotEqual(
            unrelated_fit.params, unrelated.fsrs_params_6, "Optimize All would change Default",
        )

        selected = next(
            entry.config for entry in options.all_config if entry.config.id == example.preset_id
        )
        # Deck Options builds the one-preset request here, then saves its returned
        # weights through the ordinary save operation.
        search = selected.config.param_search or f'preset:"{selected.name}" -is:suspended'
        fit = fit_fsrs(self.col, search, selected.config)
        self.assertTrue(fit.params)
        self.assertNotEqual(
            [f"{weight:.4f}" for weight in selected.config.fsrs_params_6],
            [f"{weight:.4f}" for weight in fit.params],
        )
        selected.config.fsrs_params_6[:] = fit.params
        self.col.decks.update_deck_configs(UpdateDeckConfigs(
            target_deck_id=example.physics,
            configs=[selected],
            mode=UpdateDeckConfigsMode.UPDATE_DECK_CONFIGS_MODE_NORMAL,
            limits=options.current_deck.limits,
            fsrs=options.fsrs,
        ))

        reoptimized = self.col._backend.get_deck_config(example.preset_id).config
        self.assertEqual(reoptimized.fsrs_params_6, current.params)
        self.assertEqual(reoptimized.param_search, "")
        self.assertEqual(
            self.col._backend.get_deck_config(DEFAULT_DECK_CONF_ID).config.fsrs_params_6,
            unrelated.fsrs_params_6,
        )
