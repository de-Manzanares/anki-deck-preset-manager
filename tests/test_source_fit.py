from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
import unittest
from unittest.mock import patch

from anki.cards_pb2 import FsrsMemoryState
from anki.collection import Collection
from anki.consts import CARD_TYPE_LRN, QUEUE_TYPE_LRN
from anki.decks import DEFAULT_DECK_CONF_ID
from anki.errors import Interrupted, InvalidInput

from anki_deck_preset_manager.inventory import SourceDeck, read_inventory
from anki_deck_preset_manager.preset_updates import save_presets
from anki_deck_preset_manager.source_fit import (
    DuplicatePresetName, fit_sources, save_source_fit, save_source_fit_with_name, source_scope,
)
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
        biology_preset = col.decks.add_config_returning_id("Biology source")
        biology = add_deck(col, "Biology", biology_preset)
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

        selection = frozenset({biology_preset, source_preset["id"]})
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

        preset_id, = selection
        add_deck(self.col, "Small class::New child", preset_id)
        with patch.object(self.col._backend, "compute_fsrs_params") as native:
            with self.assertRaisesRegex(ValueError, "source decks changed"):
                fit_sources(self.col, selection, shown)
        native.assert_not_called()
        with self.assertRaisesRegex(ValueError, "source decks changed"):
            save_source_fit(self.col, draft, "Stale")
        self.assertEqual(self.preset_ids(), before)
        self.assertEqual(self.col.decks.get_legacy(deck)["conf"], preset_id)

    def test_save_rechecks_selected_preset_membership_and_refuses_to_repair_assignments(self):
        col = self.col
        deck, _, _ = self.small_source()
        other = add_deck(col, "Other", DEFAULT_DECK_CONF_ID)
        preset_id = col.decks.add_config_returning_id("Own group")
        col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(deck), preset_id)
        selection = frozenset({preset_id})
        draft = fit_sources(col, selection, self.scope(selection))
        before = self.preset_ids()

        ordinary = col.decks.get_legacy(other)
        col.decks.set_config_id_for_deck_dict(ordinary, preset_id)
        with self.assertRaisesRegex(ValueError, "source decks changed"):
            save_source_fit(col, draft, "Stale membership")
        self.assertEqual(self.preset_ids(), before)

        ordinary["conf"] = 99_999_999
        col.decks.update_dict(ordinary)
        fallback = col.decks.get_config(DEFAULT_DECK_CONF_ID)
        fallback["ignoreRevlogsBeforeDate"] = "2100-01-01"
        col.decks.update_config(fallback)
        selected = self.target(other)
        col.set_config("sourceFitPriorUndo", True, undoable=True)
        content = self.collection_content()
        undo = col.undo_status()
        with self.assertRaisesRegex(ValueError, "assigned to a missing preset"):
            save_source_fit(col, draft, "Invalid assignment")
        with self.assertRaisesRegex(ValueError, "assigned to a missing preset"):
            save_source_fit(col, draft, "Invalid target assignment", target=selected)
        self.assertEqual(self.collection_content(), content)
        self.assertEqual(col.undo_status(), undo)

    def test_assigns_only_the_target_and_preserves_its_overrides_and_review_due(self):
        col = self.col
        col.crt -= 4 * 86_400
        col.close()
        col.reopen()
        today = col.sched.today
        self.assertGreater(today, 1)
        source, selection, shown = self.small_source()
        source_preset, = selection
        col.set_config("fsrs", True)

        old_id = col.decks.add_config_returning_id("Prior target settings")
        old = col._backend.get_deck_config(old_id)
        defaults = col.decks.get_deck_configs_for_update(source).defaults.config
        old.config.fsrs_params_6[:] = defaults.fsrs_params_6
        old.config.fsrs_params_6[0] += 0.3
        old.config.param_search = 'deck:"Course::Class" -is:suspended'
        old.config.learn_steps[:] = [2, 12]
        old.config.new_per_day = 23
        old.config.desired_retention = 0.86
        old.config.ignore_revlogs_before_date = "2000-01-01"
        save_presets(col, [old])
        target = add_deck(
            col, "Course::Class", old_id,
            newLimit=0, reviewLimit=47, desiredRetention=0.79,
            newLimitToday={"limit": 0, "today": today},
            reviewLimitToday={"limit": 13, "today": today - 1},
        )
        child = add_deck(col, "Course::Class::Archive", old_id)
        unrelated = add_deck(col, "Other::Class", old_id)
        add_review_history(col, target, long_interval_recall=0.55, cards=3, reviews=2)
        add_review_history(col, child, long_interval_recall=0.65, cards=1, reviews=2)
        add_review_history(col, unrelated, long_interval_recall=0.85, cards=1, reviews=2)
        review, learning, new = col.find_cards(f"did:{target}")
        col.sched.set_due_date([review], "11")
        card = col.get_card(review)
        card.memory_state = FsrsMemoryState(stability=33, difficulty=6)
        col.update_card(card)
        card = col.get_card(learning)
        card.type = CARD_TYPE_LRN
        card.queue = QUEUE_TYPE_LRN
        card.due = int(time()) + 600
        card.left = 1001
        col.update_card(card)
        due = {cid: col.get_card(cid).due for cid in (review, learning, new)}
        unaffected = {
            cid: col.get_card(cid)._to_backend_card()
            for cid in col.find_cards(f"did:{source},{child},{unrelated}")
        }

        draft = fit_sources(col, selection, shown)
        selected = self.target(target)
        old.config.reviews_per_day = 123
        save_presets(col, [old])
        expected_settings = col._backend.get_deck_config(old_id).config
        expected_settings.fsrs_params_6[:] = draft.parameters
        before = self.collection_content()
        before_normal = col._backend.get_deck(target).normal
        with patch.object(col._backend, "compute_fsrs_params") as native:
            changes = save_source_fit(col, draft, "Combined reviews", target=selected)
        native.assert_not_called()
        self.assertTrue(changes.deck and changes.deck_config)
        after = self.collection_content()

        preset_id, = after[0].keys() - before[0].keys()
        self.assertEqual(after[0][preset_id].name, "Combined reviews")
        self.assertEqual(after[0][preset_id].config, expected_settings)
        self.assertEqual({key: after[0][key] for key in before[0]}, before[0])
        self.assertEqual(
            {deck["id"]: deck["conf"] for deck in col.decks.all() if deck["id"] in {source, child, unrelated}},
            {source: source_preset, child: old_id, unrelated: old_id},
        )

        before_normal.config_id = preset_id
        self.assertEqual(col._backend.get_deck(target).normal, before_normal)
        limits = col.decks.get_deck_configs_for_update(target).current_deck.limits
        self.assertTrue(limits.new_today_active)
        self.assertFalse(limits.review_today_active)
        self.assertEqual(limits.new_today, 0)
        self.assertEqual(limits.review_today, 13)
        self.assertEqual({cid: col.get_card(cid).due for cid in due}, due)
        self.assertNotEqual(col.get_card(review).memory_state, FsrsMemoryState(stability=33, difficulty=6))
        self.assertEqual(
            {cid: col.get_card(cid)._to_backend_card() for cid in unaffected}, unaffected,
        )

        col.undo()
        self.assertEqual(self.collection_content(), before)
        col.redo()
        self.assertEqual(self.collection_content(), after)

    def test_automatic_existing_name_only_allows_controls_in_the_target_path(self):
        col = self.col
        _, selection, shown = self.small_source()
        draft = fit_sources(col, selection, shown)
        path = "Study::Home\x85Lab"
        target = self.target(col.decks.add_normal_deck_with_name(path).id)
        before = self.collection_content()
        undo = col.undo_status()
        for name in ("  ", "Other\x85name", f"{path}\x85 (new)"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "without control characters"):
                    save_source_fit_with_name(
                        col, draft, name, target=target, automatic_existing_name=True,
                    )
                self.assertEqual(self.collection_content(), before)
                self.assertEqual(col.undo_status(), undo)

    def test_existing_name_collision_does_not_initialize_timing_settings(self):
        col = self.col
        _, selection, shown = self.small_source()
        draft = fit_sources(col, selection, shown)
        preset = col.decks.add_config("Target settings")
        selected = self.target(add_deck(col, "Target", preset["id"]))
        col.decks.add_config_returning_id("TARGET")

        for cutoff in ("", "2006-01-01"):
            with self.subTest(cutoff=cutoff):
                preset["ignoreRevlogsBeforeDate"] = cutoff
                col.decks.update_config(preset)
                col.remove_config("localOffset")
                col.remove_config("rollover")
                col.close()
                col.reopen()
                col.set_config("sourceFitPriorUndo", cutoff, undoable=True)
                before = self.collection_content()
                undo = col.undo_status()
                self.assertTrue({"localOffset", "rollover"}.isdisjoint(before[4]))
                self.assertEqual(before[0][preset["id"]].config.ignore_revlogs_before_date, cutoff)

                with self.assertRaises(DuplicatePresetName):
                    save_source_fit_with_name(
                        col, draft, selected.path, target=selected, automatic_existing_name=True,
                    )

                self.assertEqual(self.collection_content(), before)
                self.assertEqual(col.undo_status(), undo)

    def test_refuses_target_with_cutoff_anki_would_shorten(self):
        col = self.col
        _, selection, shown = self.small_source()
        draft = fit_sources(col, selection, shown)
        preset = col.decks.add_config("Future cutoff")
        preset["ignoreRevlogsBeforeDate"] = "2100-01-01"
        col.decks.update_config(preset)
        target = add_deck(col, "Target", preset["id"])
        add_review_history(col, target, cards=1, reviews=2, long_interval_recall=0.55)
        selected = self.target(target)
        # Anki may initialize these settings the first time it reads study timing.
        col.remove_config("localOffset")
        col.remove_config("rollover")
        col.close()
        col.reopen()
        col.set_config("sourceFitPriorUndo", True, undoable=True)
        before = self.collection_content()
        undo = col.undo_status()
        self.assertTrue({"localOffset", "rollover"}.isdisjoint(before[4]))
        self.assertEqual(before[0][preset["id"]].config.ignore_revlogs_before_date, "2100-01-01")

        with self.assertRaisesRegex(ValueError, "review history cutoff.*Deck Options"):
            save_source_fit(col, draft, "Fitted", target=selected)
        self.assertEqual(self.collection_content(), before)
        self.assertEqual(col.undo_status(), undo)
        col.undo()
        self.assertIsNone(col.get_config("sourceFitPriorUndo"))

    def test_refuses_targets_that_are_stale_filtered_or_part_of_the_fit(self):
        col = self.col
        source, selection, shown = self.small_source()
        draft = fit_sources(col, selection, shown)
        chosen = add_deck(col, "Target", DEFAULT_DECK_CONF_ID)
        snapshot = self.target(chosen)
        other_preset = col.decks.add_config_returning_id("Another preset")
        filtered = col.decks.new_deck_legacy(filtered=True)
        filtered["name"] = "Filtered"
        filtered_id = col.decks.add_deck_legacy(filtered).id

        def assert_rejected(name, target, error="target deck changed"):
            before = self.collection_content()
            undo = col.undo_status()
            with self.assertRaisesRegex(ValueError, error):
                save_source_fit(col, draft, name, target=target)
            self.assertEqual(self.collection_content(), before)
            self.assertEqual(col.undo_status(), undo)

        for invalid in (
            self.target(source),
            SourceDeck(filtered_id, "Filtered", DEFAULT_DECK_CONF_ID),
        ):
            with self.subTest(invalid=invalid):
                assert_rejected("Invalid target", invalid)

        col.decks.rename(chosen, "Renamed")
        assert_rejected("Renamed target", snapshot)
        renamed = self.target(chosen)
        col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(chosen), other_preset)
        assert_rejected("Reassigned target", renamed)

        reassigned = self.target(chosen)
        col.decks.remove([chosen])
        assert_rejected("Deleted target", reassigned)

        added = add_deck(col, "Another target", DEFAULT_DECK_CONF_ID)
        added_target = self.target(added)
        preset_id, = selection
        col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(added), preset_id)
        assert_rejected("Target became a source", added_target, "source decks changed")

    def test_creates_new_deck_and_missing_parents_with_one_native_undo_step(self):
        col = self.col
        source, _, _ = self.small_source()
        col.decks.set_config_id_for_deck_dict(col.decks.get_legacy(source), DEFAULT_DECK_CONF_ID)
        prior_preset = col.decks.add_config_returning_id("Existing settings")
        ancestor = add_deck(col, "Study", prior_preset, reviewLimit=28)
        other = add_deck(col, "Unrelated", prior_preset)
        selection = frozenset({DEFAULT_DECK_CONF_ID})
        draft = fit_sources(col, selection, self.scope(selection))
        self.assertIn((source, "Small class"), draft.scope)
        for key, value in {
            "cardStateCustomizer": "// unchanged",
            "newCardsIgnoreReviewLimit": True,
            "applyAllParentLimits": True,
            "fsrsHealthCheck": False,
        }.items():
            col.set_config(key, value)
        col.set_config("sourceFitPriorUndo", True, undoable=True)
        prior = col.undo_status().undo
        before = self.creation_content()
        original = {deck["id"]: deck for deck in col.decks.all()}

        with patch.object(col._backend, "compute_fsrs_params") as native:
            changes = save_source_fit(
                col, draft, "  Physics reviews  ", new_deck_name="  sTUDY :: New term :: Physics  ",
            )
        native.assert_not_called()
        self.assertTrue(changes.deck and changes.deck_config)
        self.assertEqual(col.undo_status().undo, "Create deck and save fitted preset")
        parent = col.decks.id_for_name("Study::New term")
        leaf = col.decks.id_for_name("Study::New term::Physics")
        self.assertIsNotNone(parent)
        self.assertIsNotNone(leaf)
        self.assertNotEqual(leaf, parent)
        after = self.creation_content()
        presets_before = before[0][0]
        presets_after = after[0][0]
        preset_id, = presets_after.keys() - presets_before.keys()
        options = presets_after[preset_id]
        self.assertEqual(options.name, "Physics reviews")
        expected_settings = col.decks.get_deck_configs_for_update(source).defaults.config
        expected_settings.fsrs_params_6[:] = draft.parameters
        expected_settings.param_search = ""
        self.assertEqual(options.config, expected_settings)
        self.assertEqual({key: presets_after[key] for key in presets_before}, presets_before)
        decks = {deck["id"]: deck for deck in col.decks.all()}
        self.assertEqual(decks.keys() - original.keys(), {parent, leaf})
        self.assertEqual({deck_id: decks[deck_id] for deck_id in original}, original)
        self.assertEqual(decks[ancestor]["reviewLimit"], 28)
        self.assertEqual(decks[other]["conf"], prior_preset)
        self.assertFalse(decks[parent]["dyn"] or decks[leaf]["dyn"])
        self.assertEqual(decks[parent]["conf"], DEFAULT_DECK_CONF_ID)
        self.assertEqual(decks[leaf]["conf"], preset_id)
        self.assertEqual(after[0][2:], before[0][2:])
        self.assertEqual(after[1], before[1])

        col.undo()
        self.assertEqual(self.creation_content(), before)
        self.assertEqual(col.undo_status().undo, prior)
        col.redo()
        self.assertEqual(self.creation_content(), after)

    def test_creates_a_top_level_target_without_creating_other_decks(self):
        col = self.col
        _, selection, shown = self.small_source()
        draft = fit_sources(col, selection, shown)
        ids = {deck["id"] for deck in col.decks.all()}
        before = self.preset_ids()
        save_source_fit(col, draft, "New preset", new_deck_name="Physics")
        new_id = col.decks.id_for_name("Physics")
        self.assertEqual({deck["id"] for deck in col.decks.all()} - ids, {new_id})
        preset, = self.preset_ids() - before
        self.assertEqual(col.decks.get_legacy(new_id)["conf"], preset)
        self.assertEqual(col._backend.get_deck_config(preset).config.param_search, "")

    def test_new_deck_validation_rejects_collisions_and_stale_fit_before_writes(self):
        col = self.col
        _, selection, shown = self.small_source()
        draft = fit_sources(col, selection, shown)
        add_deck(col, "Study::Café", DEFAULT_DECK_CONF_ID)
        filtered = col.decks.new_deck_legacy(filtered=True)
        filtered["name"] = "Filtered"
        col.decks.add_deck_legacy(filtered)
        before = self.creation_content()
        for path, error in (
            ("  ", "Enter a valid deck path"),
            ("Study::::Physics", "Enter a valid deck path"),
            ("Study::", "Enter a valid deck path"),
            ("::Physics", "Enter a valid deck path"),
            ("Study:::Physics", "Enter a valid deck path"),
            ("Study::Phy\x00sics", "Enter a valid deck path"),
            ("  STUDY  ::  Cafe\u0301 ", "already exists"),
            ("fIlTeReD", "already exists"),
            ("FILTERED::New term::Physics", "filtered deck"),
        ):
            with (
                self.subTest(path=path),
                patch.object(col.decks, "add_normal_deck_with_name") as add,
                self.assertRaisesRegex(ValueError, error),
            ):
                save_source_fit(col, draft, "Physics reviews", new_deck_name=path)
            add.assert_not_called()
            self.assertEqual(self.creation_content(), before)

        find_deck = col.decks.id_for_name

        def missed_collision(path):
            return None if path == "Study::Café" else find_deck(path)

        # Even if preflight misses a collision, native AddDeck must return a fresh ID.
        with (
            patch.object(col.decks, "id_for_name", side_effect=missed_collision),
            self.assertRaisesRegex(ValueError, "could not create the exact deck path"),
        ):
            save_source_fit(col, draft, "Missed collision", new_deck_name="Study::Café")
        self.assertEqual(self.creation_content(), before)

        for preset_name in (" ", "Small source"):
            with self.subTest(preset_name=preset_name), self.assertRaises(ValueError):
                save_source_fit(col, draft, preset_name, new_deck_name="New::Class")
            self.assertEqual(self.creation_content(), before)

        preset_id, = selection
        add_deck(col, "New contributor", preset_id)
        changed = self.creation_content()
        with self.assertRaisesRegex(ValueError, "source decks changed"):
            save_source_fit(col, draft, "Stale fit", new_deck_name="New::Class")
        self.assertEqual(self.creation_content(), changed)

    def test_new_deck_path_checks_anki_limit_on_missing_levels_before_writing(self):
        col = self.col
        _, selection, shown = self.small_source()
        draft = fit_sources(col, selection, shown)
        parent = add_deck(col, "Existing ancestor", DEFAULT_DECK_CONF_ID)
        parts = ["Existing ancestor", *(f"Level {index}" for index in range(1, 13))]
        col.set_config("sourceFitPriorUndo", True, undoable=True)
        prior = col.undo_status().undo
        before = self.creation_content()
        with self.assertRaisesRegex(ValueError, "at most 11 new deck levels"):
            save_source_fit(col, draft, "Excess nesting", new_deck_name="::".join(parts))
        self.assertEqual(self.creation_content(), before)
        self.assertEqual(col.undo_status().undo, prior)
        col.undo()
        self.assertIsNone(col.get_config("sourceFitPriorUndo"))
        col.redo()
        self.assertEqual(self.creation_content(), before)

        # Twelve components are supported here because the ancestor already exists.
        path = "::".join(parts[:-1])
        before_ids = {deck["id"] for deck in col.decks.all()}
        before_presets = self.preset_ids()
        save_source_fit(col, draft, "Maximum permitted nesting", new_deck_name=path)
        leaf = col.decks.id_for_name(path)
        self.assertIsNotNone(leaf)
        created = {deck["id"]: deck for deck in col.decks.all() if deck["id"] not in before_ids}
        self.assertEqual(len(created), 11)
        new_preset, = self.preset_ids() - before_presets
        self.assertEqual(col.decks.get_legacy(parent)["conf"], DEFAULT_DECK_CONF_ID)
        self.assertEqual(created[leaf]["conf"], new_preset)
        self.assertEqual({deck["conf"] for did, deck in created.items() if did != leaf},
                         {DEFAULT_DECK_CONF_ID})
        after = self.creation_content()
        col.undo()
        self.assertEqual(self.creation_content(), before)
        col.redo()
        self.assertEqual(self.creation_content(), after)

    def test_failed_new_deck_save_keeps_prior_undo_without_an_abandoned_redo(self):
        col = self.col
        _, selection, shown = self.small_source()
        draft = fit_sources(col, selection, shown)
        col.set_config("sourceFitPriorUndo", True, undoable=True)
        prior = col.undo_status().undo
        before = self.creation_content()
        native_merge = col.merge_undo_entries
        native_commit = col._backend.db_commit

        for name, owner, method, original in (
            ("after AddDeck", col.decks, "update_deck_configs", col.decks.update_deck_configs),
            ("after assignment", col, "merge_undo_entries", native_merge),
            ("at commit", col._backend, "db_commit", native_commit),
        ):
            calls = 0

            def fail_once(*args, **kwargs):
                nonlocal calls
                calls += 1
                if calls == 1:
                    self.assertIsNotNone(col.decks.id_for_name("New parent"))
                    leaf = col.decks.id_for_name("New parent::New leaf")
                    self.assertIsNotNone(leaf)
                    if name != "after AddDeck":
                        self.assertNotEqual(col.decks.get_legacy(leaf)["conf"], DEFAULT_DECK_CONF_ID)
                    raise RuntimeError(f"Injected failure {name}")
                return original(*args, **kwargs)

            with (
                self.subTest(name=name),
                patch.object(owner, method, side_effect=fail_once),
                self.assertRaisesRegex(RuntimeError, f"Injected failure {name}"),
            ):
                save_source_fit(col, draft, "Failed preset", new_deck_name="New parent::New leaf")
            self.assertEqual(self.creation_content(), before)
            self.assertEqual(col.undo_status().undo, prior)
            self.assertEqual(col.undo_status().redo, "")
            col.undo()
            self.assertIsNone(col.get_config("sourceFitPriorUndo"))
            col.redo()
            self.assertEqual(self.creation_content(), before)

    def test_native_deck_options_failure_rolls_back_new_decks(self):
        col = self.col
        _, selection, shown = self.small_source()
        draft = fit_sources(col, selection, shown)
        before = self.creation_content()
        native_save = col.decks.update_deck_configs

        def reject_natively(request):
            self.assertEqual(col.decks.id_for_name("New parent::New leaf"), request.target_deck_id)
            request.ClearField("configs")
            return native_save(request)

        with (
            patch.object(col.decks, "update_deck_configs", side_effect=reject_natively),
            self.assertRaisesRegex(InvalidInput, "config not provided"),
        ):
            save_source_fit(col, draft, "Failed preset", new_deck_name="New parent::New leaf")
        self.assertEqual(self.creation_content(), before)
        self.assertEqual(col.undo_status().redo, "")

    def creation_content(self):
        return self.collection_content(), self.col.db.all("select * from graves order by oid")

    def target(self, deck_id):
        return next(deck for deck in read_inventory(self.col).source_decks if deck.id == deck_id)

    def small_source(self):
        preset = self.col.decks.add_config_returning_id("Small source")
        deck = add_deck(self.col, "Small class", preset)
        add_review_history(self.col, deck, long_interval_recall=0.20, cards=1, reviews=2)
        selection = frozenset({preset})
        return deck, selection, self.scope(selection)

    def scope(self, selection):
        return source_scope(read_inventory(self.col).source_decks, selection)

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
