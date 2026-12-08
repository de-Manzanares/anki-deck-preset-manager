from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from anki.cards_pb2 import FsrsMemoryState
from anki.collection import Collection
from anki.decks import DEFAULT_DECK_CONF_ID
from anki.errors import Interrupted

from anki_deck_preset_manager.inventory import read_inventory
from anki_deck_preset_manager.source_fit import SourceSelection, fit_sources, save_source_fit
from tests.fixtures import add_deck
from tests.fsrs_fixture import add_review_history, fit_fsrs


class SourceFitTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.col = Collection(str(Path(folder) / "collection.anki2"))
        self.addCleanup(self.col.close)

    def test_fits_the_preview_once_then_saves_one_unassigned_preset_with_undo_and_redo(self):
        col = self.col
        source_preset = col.decks.add_config("Chemistry source")
        source_preset["fsrsParams5"] = [1.0] * 19
        col.decks.update_config(source_preset)
        biology = add_deck(col, "Biology", DEFAULT_DECK_CONF_ID)
        child = add_deck(col, "Biology::Excluded", DEFAULT_DECK_CONF_ID)
        chemistry = add_deck(col, "Chemistry", source_preset["id"])
        add_review_history(col, biology, long_interval_recall=0.30)
        add_review_history(col, chemistry, long_interval_recall=0.35)
        add_review_history(col, child, long_interval_recall=0.95)

        held, suspended = col.find_cards("deck:Chemistry")[:2]
        filtered = col.decks.new_deck_legacy(filtered=True)
        filtered["name"] = "Filtered"
        filtered_id = col.decks.add_deck_legacy(filtered).id
        card = col.get_card(held)
        card.odid, card.did = chemistry, filtered_id
        col.update_card(card)
        col.sched.suspend_cards([suspended])

        reviewed_id = col.find_cards("deck:Biology::Excluded")[0]
        col.sched.set_due_date([reviewed_id], "17")
        reviewed = col.get_card(reviewed_id)
        reviewed.memory_state = FsrsMemoryState(stability=15.5, difficulty=6.25)
        col.update_card(reviewed)
        for key, value in {
            "fsrs": True,
            "fsrsHealthCheck": True,
            "cardStateCustomizer": "// unchanged",
            "newCardsIgnoreReviewLimit": True,
            "applyAllParentLimits": True,
        }.items():
            col.set_config(key, value)

        selection = SourceSelection(frozenset({biology, chemistry}), frozenset({source_preset["id"]}))
        shown = self.scope(selection)
        self.assertEqual(shown, ((biology, "Biology"), (chemistry, "Chemistry")))
        defaults = col.decks.get_deck_configs_for_update(biology).defaults.config
        excluded_cards = set(col.find_cards("deck:Biology::Excluded"))
        expected_cards = set(col.find_cards("deck:Biology OR deck:Chemistry"))
        expected_cards = (expected_cards | {held}) - excluded_cards - {suspended}
        reference_search = "cid:" + ",".join(str(card_id) for card_id in sorted(expected_cards))
        expected = fit_fsrs(col, reference_search, defaults)
        unscoped = fit_fsrs(col, "-is:suspended", defaults)
        self.assertGreater(expected.fsrs_items, 0)
        self.assertNotEqual(expected.params, defaults.fsrs_params_6)
        self.assertNotEqual(expected.params, unscoped.params)

        before = self.collection_content()
        with patch.object(col._backend, "compute_fsrs_params", wraps=col._backend.compute_fsrs_params) as native:
            draft = fit_sources(col, selection, shown)
        native.assert_called_once()
        request = native.call_args.kwargs
        self.assertEqual(set(col.find_cards(request["search"])), expected_cards)
        self.assertEqual(tuple(request["current_params"]), tuple(defaults.fsrs_params_6))
        self.assertEqual(request["ignore_revlogs_before_ms"], 0)
        self.assertEqual(request["num_of_relearning_steps"], 1)
        self.assertFalse(request["health_check"])
        self.assertEqual(draft.scope, shown)
        self.assertEqual(draft.parameters, tuple(expected.params))
        self.assertFalse(draft.retained_defaults)
        self.assertEqual(self.collection_content(), before)

        with patch.object(col._backend, "compute_fsrs_params") as native:
            changes = save_source_fit(col, draft, "  Science classes  ")
        native.assert_not_called()
        self.assertTrue(changes.deck_config)
        self.assertFalse(changes.deck or changes.card)
        after = self.collection_content()
        created = after[0].keys() - before[0].keys()
        self.assertEqual(len(created), 1)
        preset_id = created.pop()
        self.assertEqual(after[0][preset_id].name, "Science classes")
        expected_settings = type(defaults)()
        expected_settings.CopyFrom(defaults)
        expected_settings.fsrs_params_6[:] = expected.params
        self.assertEqual(after[0][preset_id].config, expected_settings)
        self.assertEqual(after[0][preset_id].config.param_search, "")
        self.assertEqual({key: after[0][key] for key in before[0]}, before[0])
        self.assertEqual(after[1:], before[1:])

        col.undo()
        self.assertEqual(self.collection_content(), before)
        col.redo()
        self.assertEqual(self.collection_content(), after)

    def test_an_eligible_default_result_can_be_saved_but_zero_items_cannot(self):
        deck, selection, shown = self.small_source()
        defaults = self.col.decks.get_deck_configs_for_update(deck).defaults.config
        self.col.set_config("fsrsHealthCheck", False)
        before_ids = self.preset_ids()
        draft = fit_sources(self.col, selection, shown)
        self.assertTrue(draft.retained_defaults)
        self.assertEqual(draft.parameters, tuple(defaults.fsrs_params_6))
        self.assertEqual(self.preset_ids(), before_ids)

        before_options = self.col.decks.get_deck_configs_for_update(deck)
        save_source_fit(self.col, draft, "Native defaults")
        new_id, = self.preset_ids() - before_ids
        settings = self.col._backend.get_deck_config(new_id).config
        self.assertEqual(settings, defaults)
        self.assertEqual(settings.param_search, "")
        self.assertFalse(before_options.fsrs)
        self.assertFalse(self.col.decks.get_deck_configs_for_update(deck).fsrs)
        self.assertFalse(self.col.decks.get_deck_configs_for_update(deck).fsrs_health_check)

        before_ids = self.preset_ids()
        reviews = self.col.db.list("select id from revlog order by id")
        self.col.db.execute("delete from revlog where id = ?", reviews[-1])
        with self.assertRaisesRegex(ValueError, "No usable review history"):
            fit_sources(self.col, selection, shown)
        self.assertEqual(self.preset_ids(), before_ids)

    def test_rejects_invalid_names_stale_sources_and_native_failures_without_writing(self):
        deck, selection, shown = self.small_source()
        draft = fit_sources(self.col, selection, shown)
        self.col.decks.add_config_returning_id("Café")
        before = self.preset_ids()
        for name in ("  ", "Cafe\u0301", "Line\x00break"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                save_source_fit(self.col, draft, name)
            self.assertEqual(self.preset_ids(), before)

        for error in (Interrupted("cancelled", None, None, None), RuntimeError("fit failed")):
            with (
                self.subTest(error=error),
                patch.object(self.col._backend, "compute_fsrs_params", side_effect=error),
                self.assertRaises(type(error)),
            ):
                fit_sources(self.col, selection, shown)
            self.assertEqual(self.preset_ids(), before)

        with patch.object(
            self.col.decks, "update_deck_configs", side_effect=RuntimeError("save failed"),
        ), self.assertRaisesRegex(RuntimeError, "save failed"):
            save_source_fit(self.col, draft, "Failed save")
        self.assertEqual(self.preset_ids(), before)

        add_deck(self.col, "Small class::New child", DEFAULT_DECK_CONF_ID)
        with patch.object(self.col._backend, "compute_fsrs_params") as native:
            with self.assertRaisesRegex(ValueError, "source decks changed"):
                fit_sources(self.col, selection, shown)
        native.assert_not_called()
        with self.assertRaisesRegex(ValueError, "source decks changed"):
            save_source_fit(self.col, draft, "Stale")
        self.assertEqual(self.preset_ids(), before)
        self.assertEqual(self.col.decks.get_legacy(deck)["conf"], DEFAULT_DECK_CONF_ID)

    def test_save_rechecks_selected_preset_membership_and_refuses_to_repair_assignments(self):
        col = self.col
        deck, _, _ = self.small_source()
        other = add_deck(col, "Other", DEFAULT_DECK_CONF_ID)
        preset_id = col.decks.add_config_returning_id("Own group")
        col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(deck), preset_id)
        selection = SourceSelection(frozenset(), frozenset({preset_id}))
        draft = fit_sources(col, selection, self.scope(selection))
        before = self.preset_ids()

        ordinary = col.decks.get_legacy(other)
        col.decks.set_config_id_for_deck_dict(ordinary, preset_id)
        with self.assertRaisesRegex(ValueError, "source decks changed"):
            save_source_fit(col, draft, "Stale membership")
        self.assertEqual(self.preset_ids(), before)

        ordinary["conf"] = 99_999_999
        col.decks.update_dict(ordinary)
        with self.assertRaisesRegex(ValueError, "assigned to a missing preset"):
            save_source_fit(col, draft, "Invalid assignment")
        self.assertEqual(self.preset_ids(), before)
        self.assertEqual(col.decks.get_legacy(other)["conf"], 99_999_999)

    def small_source(self):
        deck = add_deck(self.col, "Small class", DEFAULT_DECK_CONF_ID)
        add_review_history(self.col, deck, long_interval_recall=0.20, cards=1, reviews=2)
        selection = SourceSelection(frozenset({deck}), frozenset(), include_descendants=True)
        return deck, selection, self.scope(selection)

    def scope(self, selection):
        return selection.scope(read_inventory(self.col).source_decks)

    def preset_ids(self):
        return {config["id"] for config in self.col.decks.all_config()}

    def collection_content(self):
        col = self.col
        return (
            {preset_id: col._backend.get_deck_config(preset_id) for preset_id in self.preset_ids()},
            col.db.all("select * from decks order by id"),
            col.db.all("select * from cards order by id"),
            col.db.all("select * from revlog order by id"),
            col.all_config(),
        )
