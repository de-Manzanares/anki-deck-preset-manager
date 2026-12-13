"""Exercise branch moves and FSRS fitting against the pinned Anki collection."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from anki.cards_pb2 import FsrsMemoryState
from anki.collection import Collection
from anki.consts import CARD_TYPE_LRN, CARD_TYPE_REV, QUEUE_TYPE_LRN, QUEUE_TYPE_REV
from anki.deck_config_pb2 import DeckConfig
from anki.decks import DEFAULT_DECK_CONF_ID
from anki.scheduler_pb2 import ComputeFsrsParamsResponse
from anki.search_pb2 import SearchNode

from anki_deck_preset_manager.move import (
    MoveChoice, StaleMove, move_to_top_level, read_move_preview,
)
from anki_deck_preset_manager.preset_updates import save_presets
from tests.fixtures import add_deck, add_move_history


class MoveTest(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.col = Collection(str(Path(folder) / "move.anki2"))
        self.addCleanup(self.col.close)
        self.decks = self.col.decks
        self.root_preset = self.decks.add_config_returning_id("Branch Review")
        self.other_preset = self.decks.add_config_returning_id("Other Review")
        self.root = add_deck(self.col, "Parent::B*", self.root_preset, newLimit=12)
        self.child = add_deck(
            self.col, "Parent::B*::Child", self.other_preset, reviewLimit=31,
            newLimitToday={"limit": 0, "today": self.col.sched.today},
        )
        self.grandchild = add_deck(self.col, "Parent::B*::Child::More", self.root_preset)
        self.sibling = add_deck(self.col, "Parent::Bee", self.root_preset)
        self.outside = add_deck(self.col, "Unrelated", self.other_preset)
        self.choice = MoveChoice("B*", "B*")
        self.col.set_config("fsrs", True, undoable=True)

    def preview(self):
        return read_move_preview(self.col, self.root)

    def content(self):
        return (
            self.col.db.all("select * from decks order by id"),
            self.col.db.all("select * from deck_config order by id"),
            self.col.db.all("select * from cards order by id"),
            self.col.db.all("select * from revlog order by id"),
            self.col.all_config(),
            self.col.db.all("select * from graves order by oid, type"),
        )

    def test_preview_and_failed_fit_do_not_initialize_scheduler_settings(self):
        self.col.remove_config("localOffset")
        self.col.remove_config("rollover")
        self.col.close()
        self.col.reopen()
        before = self.content()
        undo = self.col.undo_status()

        snapshot = self.preview()
        self.assertEqual(snapshot.root.id, self.root)
        self.assertEqual(self.content(), before)
        self.assertEqual(self.col.undo_status(), undo)

        with self.assertRaisesRegex(RuntimeError, "review history"):
            move_to_top_level(self.col, snapshot, self.choice)
        self.assertEqual(self.content(), before)
        self.assertEqual(self.col.undo_status(), undo)

    def test_success_and_undo_leave_cold_scheduler_settings_unchanged(self):
        add_move_history(self.col, {self.root: 8})
        self.col.remove_config("localOffset")
        self.col.remove_config("rollover")
        self.col.close()
        self.col.reopen()
        before = self.content()

        move_to_top_level(self.col, self.preview(), self.choice)
        after = self.content()
        self.assertEqual(after[4], before[4])
        self.col.undo()
        self.assertEqual(self.content(), before)
        self.col.redo()
        self.assertEqual(self.content(), after)

    def test_preview_lists_every_branch_deck_and_validates_names(self):
        occupied_deck = add_deck(self.col, "B*", DEFAULT_DECK_CONF_ID)
        self.decks.add_config_returning_id("b*")
        add_deck(self.col, "École", DEFAULT_DECK_CONF_ID)
        snapshot = self.preview()
        before = self.content()
        undo = self.col.undo_status()

        self.assertEqual(snapshot.default_choice, self.choice)
        self.assertEqual(
            [(row.id, row.path, row.preset_name) for row in snapshot.decks],
            [
                (self.root, "Parent::B*", "Branch Review"),
                (self.child, "Parent::B*::Child", "Other Review"),
                (self.grandchild, "Parent::B*::Child::More", "Branch Review"),
            ],
        )
        for choice, explanation in (
            (self.choice, "deck"),
            (MoveChoice("Different", "b*"), "preset"),
            (MoveChoice("A::B", "Different"), "top-level"),
            (MoveChoice("A:", "Different"), "top-level"),
            (MoveChoice(" e\u0301COLE ", "Different"), "deck"),
            (MoveChoice("   ", "Different"), "top-level"),
            (MoveChoice("Different", " "), "preset"),
        ):
            with self.subTest(choice=choice), self.assertRaisesRegex(ValueError, explanation):
                move_to_top_level(self.col, snapshot, choice)
        fixed = MoveChoice("New B", "New preset")
        self.assertEqual(snapshot.proposed_paths(fixed), ("New B", "New B::Child", "New B::Child::More"))
        self.assertEqual(self.content(), before)
        self.assertEqual(self.col.undo_status(), undo)
        self.assertEqual(self.decks.name(occupied_deck), "B*")

    def test_filtered_descendant_requires_moving_it_out_first(self):
        filtered = self.decks.new_deck_legacy(filtered=True)
        filtered["name"] = "Parent::B*::Filtered"
        self.decks.add_deck_legacy(filtered)
        before = self.content()
        undo = self.col.undo_status()
        with self.assertRaisesRegex(ValueError, "filtered deck.*out of this branch"):
            self.preview()
        self.assertEqual(self.content(), before)
        self.assertEqual(self.col.undo_status(), undo)

    def test_native_fit_moves_and_assigns_only_the_branch_with_one_undo_redo(self):
        ids = add_move_history(self.col, {self.root: 8, self.child: 12, self.grandchild: 6, self.sibling: 4})
        different = self.decks.get_config(self.other_preset)
        different["new"]["delays"] = [1.0, 5.0, 10.0, 30.0]
        different["new"]["order"] = 0
        self.decks.update_config(different)
        learning = self.col.get_card(ids[self.child][0])
        learning.type = CARD_TYPE_LRN
        learning.queue = QUEUE_TYPE_LRN
        learning.due = self.col.sched.day_cutoff - 2_500
        learning.left = 2002
        learning.memory_state = FsrsMemoryState(stability=3.7, difficulty=6.2)
        self.col.update_card(learning)
        review = self.col.get_card(ids[self.root][0])
        review.type = CARD_TYPE_REV
        review.queue = QUEUE_TYPE_REV
        review.due = self.col.sched.today
        review.ivl = 23
        review.memory_state = FsrsMemoryState(stability=16.7, difficulty=8.2)
        self.col.update_card(review)
        filtered = self.decks.new_deck_legacy(filtered=True)
        filtered["name"] = "Temporary Review"
        filtered_id = self.decks.add_deck_legacy(filtered).id
        held = self.col.get_card(ids[self.child][1])
        held.odid, held.did = held.did, filtered_id
        self.col.update_card(held)
        original = self._backend_decks()
        defaults = self.decks.get_deck_configs_for_update(self.root).defaults.config.fsrs_params_6
        root_config = self.decks.get_config(self.root_preset)
        root_config["fsrsParams6"] = [*defaults[:-1], 0.5]
        self.decks.update_config(root_config)
        source = self.col._backend.get_deck_config(self.root_preset)
        old_states = self.col._backend.get_scheduling_states(review.id)
        search = self.col.build_search_string(SearchNode(deck="Parent::B*"))
        self.assertEqual(set(self.col.find_cards(search)), set(ids[self.root] + ids[self.child] + ids[self.grandchild]))
        fit = self.col._backend.compute_fsrs_params(
            search=search, current_params=source.config.fsrs_params_6, ignore_revlogs_before_ms=0,
            num_of_relearning_steps=len(source.config.relearn_steps), health_check=False,
        )
        self.assertGreater(fit.fsrs_items, 400)
        self.assertTrue(fit.params)
        self.col.db.execute("update col set ls = scm")
        # Keep a preceding undoable action to detect accidental loss or extra steps.
        self.col.set_config("moveTestMarker", "keep", undoable=True)
        before = self.content()
        prior_action = self.col.undo_status().undo
        snapshot = self.preview()

        result = move_to_top_level(self.col, snapshot, self.choice)

        self.assertTrue(result.changes.deck and result.changes.deck_config)
        self.assertFalse(result.changes.card)
        self.assertEqual(self.col.undo_status().undo, "Move to Top Level")
        clone = self.col._backend.get_deck_config(result.preset_id)
        self.assertNotEqual(clone.id, self.root_preset)
        self.assertEqual(clone.name, "B*")
        expected = DeckConfig.Config()
        expected.CopyFrom(source.config)
        expected.fsrs_params_6[:] = fit.params
        self.assertEqual(clone.config, expected)
        self.assertEqual(self.col._backend.get_deck_config(self.root_preset), source)
        expected_paths = snapshot.proposed_paths(self.choice)
        after_decks = self._backend_decks()
        for deck_id, path in zip((self.root, self.child, self.grandchild), expected_paths):
            deck = after_decks.pop(deck_id)
            self.assertEqual(deck.name, path)
            self.assertEqual(deck.normal.config_id, clone.id)
            previous = original.pop(deck_id)
            previous.name = path
            previous.normal.config_id = clone.id
            previous.mtime_secs = deck.mtime_secs
            previous.usn = deck.usn
            self.assertEqual(deck, previous)
        self.assertEqual(after_decks, original)
        after = self.content()
        self.assertEqual(after[2:], before[2:])
        new_states = self.col._backend.get_scheduling_states(review.id)
        self.assertEqual(new_states.current, old_states.current)
        self.assertNotEqual(new_states.good.normal.review.memory_state, old_states.good.normal.review.memory_state)
        self.assertFalse(self.col.schema_changed())
        self.col.undo()
        self.assertEqual(self.content(), before)
        self.assertEqual(self.col.undo_status().undo, prior_action)
        self.assertFalse(self.col.schema_changed())
        self.col.redo()
        self.assertEqual(self.content(), after)
        self.assertFalse(self.col.schema_changed())

    def test_move_matches_default_native_optimizer_selection_and_persists_weights(self):
        col = self.col
        cards = add_move_history(col, {
            self.root: 71, self.child: 35, self.grandchild: 2, self.sibling: 110, self.outside: 3,
        })
        suspended = cards[self.root][1:]
        col.sched.suspend_cards(suspended)
        col.db.executemany(
            "update revlog set ease = 3 where type = 1 and ease = 1 and id % 5 <> 0 and cid = ?",
            [(cid,) for cid in cards[self.sibling]],
        )
        filtered = self.decks.new_deck_legacy(filtered=True)
        filtered["name"] = "Temporary Review"
        filtered_id = self.decks.add_deck_legacy(filtered).id
        for cid in (cards[self.child][0], cards[self.sibling][0]):
            held = col.get_card(cid)
            held.odid, held.did = held.did, filtered_id
            col.update_card(held)

        source = col._backend.get_deck_config(self.root_preset)
        defaults = self.decks.get_deck_configs_for_update(self.root).defaults.config.fsrs_params_6
        source.config.fsrs_params_6[:] = [*defaults[:-1], 0.5]
        source.config.param_search = "deck:Parent::Bee -is:suspended"
        save_presets(col, [source])
        source = col._backend.get_deck_config(self.root_preset)
        expected_cards = {cards[self.root][0], *cards[self.child], *cards[self.grandchild]}

        def fit(search, current):
            return col._backend.compute_fsrs_params(
                search=search, current_params=current, ignore_revlogs_before_ms=0,
                num_of_relearning_steps=1, health_check=False,
            )

        eligible = "cid:" + ",".join(map(str, sorted(expected_cards)))
        expected = fit(eligible, source.config.fsrs_params_6)
        broader = fit('deck:"Parent::B\\*"', source.config.fsrs_params_6)
        self.assertGreater(broader.fsrs_items, expected.fsrs_items)
        self.assertNotEqual(list(broader.params), list(expected.params))
        self.assertNotEqual(list(source.config.fsrs_params_6), list(expected.params))

        result = move_to_top_level(col, self.preview(), self.choice)

        col.close()
        col.reopen()
        clone = col._backend.get_deck_config(result.preset_id)
        self.assertEqual(list(clone.config.fsrs_params_6), list(expected.params))
        self.assertTrue(result.weights_changed)
        self.assertEqual(clone.config.param_search, "")
        self.assertEqual(col._backend.get_deck_config(source.id), source)
        self.assertEqual(col.get_card(cards[self.child][0]).did, filtered_id)
        native_search = 'preset:"B*" -is:suspended'
        self.assertEqual(set(col.find_cards(native_search)), expected_cards)
        immediate = fit(native_search, clone.config.fsrs_params_6)
        self.assertEqual(immediate.fsrs_items, expected.fsrs_items)
        self.assertEqual(list(immediate.params), list(clone.config.fsrs_params_6))

    def test_optimizer_compatible_preset_names_keep_exact_deck_and_source_names(self):
        col = self.col
        cards = add_move_history(col, {self.root: 8, self.child: 8})
        expected_cards = {*cards[self.root], *cards[self.child]}

        for character in ('"', "\\"):
            with self.subTest(character=character):
                source = col._backend.get_deck_config(self.root_preset)
                source.name = f"Original{character}Preset"
                source.config.param_search = "deck:Unrelated"
                save_presets(col, [source])
                source = col._backend.get_deck_config(self.root_preset)
                exact_path = f"Moved{character}Branch"
                snapshot = self.preview()
                before, undo = self.content(), col.undo_status()
                with self.assertRaisesRegex(ValueError, "default optimizer"):
                    snapshot.choice(MoveChoice(exact_path, f"New{character}Preset"))
                self.assertEqual(self.content(), before)
                self.assertEqual(col.undo_status(), undo)

                result = move_to_top_level(col, snapshot, MoveChoice(exact_path, "Compatible Preset"))
                self.assertEqual(self.decks.name(self.root), exact_path)
                self.assertEqual(col._backend.get_deck_config(source.id), source)
                clone = col._backend.get_deck_config(result.preset_id)
                self.assertFalse(clone.config.param_search)
                search = 'preset:"Compatible Preset" -is:suspended'
                self.assertEqual(set(col.find_cards(search)), expected_cards)
                native = col._backend.compute_fsrs_params(
                    search=search, current_params=clone.config.fsrs_params_6, ignore_revlogs_before_ms=0,
                    num_of_relearning_steps=1, health_check=False,
                )
                self.assertGreater(native.fsrs_items, 0)
                self.assertEqual(list(native.params), list(clone.config.fsrs_params_6))
                col.undo()
                self.assertEqual(self.content(), before)

    def test_move_retains_implicit_defaults_when_native_reports_usable_history(self):
        source = self.col._backend.get_deck_config(self.root_preset)
        self.assertFalse(source.config.fsrs_params_6)
        self.col.set_config("fsrsHealthCheck", True)
        response = ComputeFsrsParamsResponse(fsrs_items=21)

        with patch.object(self.col._backend, "compute_fsrs_params", return_value=response) as fit:
            result = move_to_top_level(self.col, self.preview(), self.choice)

        self.assertFalse(result.weights_changed)
        self.assertEqual(list(fit.call_args.kwargs["current_params"]), [])
        self.assertTrue(fit.call_args.kwargs["health_check"])
        clone = self.col._backend.get_deck_config(result.preset_id)
        self.assertEqual(clone.config, source.config)

    def test_move_retains_legacy_weights_when_native_match_at_four_decimals(self):
        col = self.col
        source = col._backend.get_deck_config(self.root_preset)
        legacy = [1.0] * 19
        source.config.fsrs_params_5[:] = legacy
        stored = source.config.SerializeToString().hex()
        col.db.execute(f"update deck_config set config = x'{stored}' where id = ?", source.id)
        nearby_fit = ComputeFsrsParamsResponse(params=[1.00001] * len(legacy), fsrs_items=21)

        with patch.object(col._backend, "compute_fsrs_params", return_value=nearby_fit) as fit:
            result = move_to_top_level(col, self.preview(), self.choice)

        self.assertEqual(list(fit.call_args.kwargs["current_params"]), legacy)
        self.assertFalse(result.weights_changed)
        clone = col._backend.get_deck_config(result.preset_id)
        self.assertEqual(list(clone.config.fsrs_params_6), legacy)
        self.assertEqual(col._backend.get_deck_config(source.id), source)

    def _backend_decks(self):
        return {deck.id: self.col._backend.get_deck(deck.id) for deck in self.decks.all_names_and_ids()}

    def test_stale_branch_source_and_destination_require_a_new_preview(self):
        for drift in ("branch", "source", "destination"):
            with self.subTest(drift=drift):
                choice = MoveChoice(f"New {drift}", f"Preset {drift}")
                snapshot = self.preview()
                if drift == "branch":
                    add_deck(self.col, "Parent::B*::New", self.other_preset)
                elif drift == "source":
                    config = self.decks.get_config(self.root_preset)
                    config["new"]["perDay"] = 51
                    self.decks.update_config(config)
                else:
                    add_deck(self.col, choice.deck_name, self.other_preset)
                before = self.content()
                undo = self.col.undo_status()
                with self.assertRaises(StaleMove):
                    move_to_top_level(self.col, snapshot, choice)
                self.assertEqual(self.content(), before)
                self.assertEqual(self.col.undo_status(), undo)

    def test_stale_during_optimization_requires_a_new_preview(self):
        snapshot = self.preview()
        add_move_history(self.col, {self.root: 8})
        native_fit = self.col._backend.compute_fsrs_params

        def change_branch(**request):
            result = native_fit(**request)
            add_deck(self.col, "Parent::B*::New during fit", self.root_preset)
            return result

        before = self.content()
        with patch.object(self.col._backend, "compute_fsrs_params", side_effect=change_branch):
            with self.assertRaises(StaleMove) as stale:
                move_to_top_level(self.col, snapshot, self.choice)
        self.assertEqual(self.content(), before)
        self.assertEqual(stale.exception.preview, self.preview())

    def test_no_history_disabled_fsrs_and_optimizer_error_leave_collection_untouched(self):
        snapshot = self.preview()
        before = self.content()
        undo = self.col.undo_status()
        with self.assertRaisesRegex(RuntimeError, "review history"):
            move_to_top_level(self.col, snapshot, self.choice)
        with patch.object(self.col._backend, "compute_fsrs_params", side_effect=ValueError("Fit failed")):
            with self.assertRaisesRegex(RuntimeError, "Fit failed"):
                move_to_top_level(self.col, snapshot, self.choice)
        self.assertEqual(self.content(), before)
        self.assertEqual(self.col.undo_status(), undo)
        self.col.set_config("fsrs", False, undoable=True)
        before = self.content()
        undo = self.col.undo_status()
        with self.assertRaisesRegex(RuntimeError, "FSRS"):
            move_to_top_level(self.col, self.preview(), self.choice)
        self.assertEqual(self.content(), before)
        self.assertEqual(self.col.undo_status(), undo)

    def test_late_native_failure_rolls_back_even_when_anki_clears_undo(self):
        add_move_history(self.col, {self.root: 8})
        self.col.db.execute(
            f"""create temp trigger fail_branch_assignment before update on decks
                when old.id = {int(self.grandchild)} and old.kind != new.kind
                begin select raise(ABORT, 'Deck update failed'); end"""
        )
        self.col.set_config("moveTestMarker", "keep", undoable=True)
        self.col.db.execute("update col set ls = scm")
        before = self.content()
        timestamps = self.col.db.first("select mod, scm, ls from col")

        with self.assertRaisesRegex(RuntimeError, "Deck update failed"):
            move_to_top_level(self.col, self.preview(), self.choice)
        self.assertEqual(self.content(), before)
        self.assertEqual(self.col.db.first("select mod, scm, ls from col"), timestamps)
        self.assertFalse(self.col.schema_changed())
        self.assertFalse(self.col.undo_status().undo or self.col.undo_status().redo)

    def test_late_error_discards_only_the_failed_step_when_native_undo_survives(self):
        add_move_history(self.col, {self.root: 8})
        self.col.set_config("moveTestMarker", "keep", undoable=True)
        before = self.content()
        undo = self.col.undo_status()
        native_update = self.col._backend.update_deck

        def fail_on_grandchild(deck):
            if deck.id == self.grandchild:
                raise RuntimeError("Deck update failed")
            return native_update(deck)

        with patch.object(self.col._backend, "update_deck", side_effect=fail_on_grandchild):
            with self.assertRaisesRegex(RuntimeError, "Deck update failed"):
                move_to_top_level(self.col, self.preview(), self.choice)
        self.assertEqual(self.content(), before)
        status = self.col.undo_status()
        self.assertEqual(status.undo, undo.undo)
        self.assertEqual(status.redo, undo.redo)
        self.col.undo()
        self.assertIsNone(self.col.get_config("moveTestMarker", default=None))

    def test_move_merges_native_steps_even_for_a_branch_larger_than_anki_undo_history(self):
        for index in range(31):
            add_deck(self.col, f"Parent::B*::Deck {index}", self.other_preset)
        add_move_history(self.col, {self.root: 8})
        snapshot = self.preview()
        before = self.content()

        result = move_to_top_level(self.col, snapshot, self.choice)

        self.assertTrue(result.changes.deck)
        self.assertEqual(self.col.undo_status().undo, "Move to Top Level")
        self.assertEqual(len(snapshot.decks), 34)
        self.assertTrue(all(
            self.decks.get_legacy(deck.id)["conf"] == result.preset_id for deck in snapshot.decks
        ))
        self.col.undo()
        self.assertEqual(self.content(), before)

    def test_outer_commit_failure_rolls_back_data_and_discards_the_move_undo(self):
        add_move_history(self.col, {self.root: 8})
        self.col.db.execute("pragma foreign_keys = on")
        self.col.db.execute("create temp table move_test_parent (id integer primary key)")
        self.col.db.execute(
            """create temp table move_test_child (
                id references move_test_parent (id) deferrable initially deferred
            )"""
        )
        self.col.db.execute(
            f"""create temp trigger fail_move_commit after update on decks
                when old.id = {int(self.grandchild)} and old.kind != new.kind
                begin insert into move_test_child values (1); end"""
        )
        self.col.set_config("moveTestMarker", "keep", undoable=True)
        before = self.content()
        prior_action = self.col.undo_status().undo

        with self.assertRaisesRegex(RuntimeError, "FOREIGN KEY constraint failed"):
            move_to_top_level(self.col, self.preview(), self.choice)
        self.assertEqual(self.content(), before)
        self.assertFalse(self.col.db.all("select * from move_test_child"))
        self.assertEqual(self.col.undo_status().undo, prior_action)
        self.assertFalse(self.col.undo_status().redo)
        self.col.undo()
        self.assertIsNone(self.col.get_config("moveTestMarker", default=None))
