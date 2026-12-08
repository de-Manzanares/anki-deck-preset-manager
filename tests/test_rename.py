"""Exercise batch preset renames against a temporary Anki collection."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from anki.cards_pb2 import FsrsMemoryState
from anki.collection import Collection
from anki.consts import CARD_TYPE_LRN, QUEUE_TYPE_LRN
from anki.deck_config_pb2 import DeckConfig
from anki.decks import DEFAULT_DECK_CONF_ID, DEFAULT_DECK_ID
from anki.decks_pb2 import Deck
from anki.errors import DBError
from anki.scheduler_pb2 import CardAnswer

from anki_deck_preset_manager.rename import (
    RenameChoice, StaleRename, read_rename_preview, rename_presets,
)
from tests.fixtures import add_deck, add_example


class RenameTest(TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.col = Collection(str(Path(folder) / "rename.anki2"))
        self.addCleanup(self.col.close)
        self.decks = self.col.decks
        self.example = add_example(self.col)

    def update_config(self, preset, **values):
        config = self.decks.get_config(preset)
        config.update(values)
        self.decks.update_config(config)

    def preview(self):
        return read_rename_preview(self.col)

    def choices(self, snapshot, **names):
        return {
            preset.id: RenameChoice(preset.sources[0].id, names[key])
            for key in names
            for preset in snapshot.rows
            if preset.id == getattr(self.example, key)
        }

    def preset_names(self):
        return {config["id"]: config["name"] for config in self.decks.all_config()}

    def test_sources_are_first_direct_assignments_per_branch_even_for_empty_decks(self):
        self.update_config(DEFAULT_DECK_CONF_ID, name="Renamed built-in")
        self.update_config(self.example.language, name="Default")
        add_deck(self.col, "Languages::French::Different", self.example.travel)
        add_deck(self.col, "Languages::French::Different::More", self.example.language)
        other = add_deck(self.col, "Elsewhere::French", self.example.language)
        lookalike = add_deck(self.col, "Languages::French2", self.example.language)

        rows = {row.id: row for row in self.preview().rows}

        self.assertEqual(set(rows), {self.example.language, self.example.travel})
        self.assertEqual(
            [(source.id, source.path) for source in rows[self.example.language].sources],
            [
                (other, "Elsewhere::French"),
                (self.example.french, "Languages::French"),
                (lookalike, "Languages::French2"),
            ],
        )
        self.assertEqual(
            [source.path for source in rows[self.example.travel].sources],
            ["Languages::French::Different", "Trips"],
        )

    def test_invalid_final_names_leave_presets_and_undo_intact(self):
        snapshot = self.preview()
        before = self.preset_names()
        undo = self.col.undo_status()
        for targets in (
            {"language": "  "},
            {"language": "unassigned"},
            {"language": "dEfAuLt"},
            {"language": "Trips", "travel": "TRIPS"},
            {"language": "travel review", "travel": "Travel Review"},
        ):
            with self.subTest(targets=targets), self.assertRaises(ValueError):
                rename_presets(self.col, snapshot, self.choices(snapshot, **targets))
        self.assertEqual(self.preset_names(), before)
        self.assertEqual(self.col.undo_status(), undo)

    def test_omits_only_exact_matches_to_any_highest_assigned_deck(self):
        add_deck(self.col, "Other::French", self.example.language)
        for name, expected_sources in (
            ("Other::French", None),
            ("Other::french", ["Languages::French", "Other::French"]),
            ("French", ["Languages::French", "Other::French"]),
            ("Languages::French::Vocabulary", ["Languages::French", "Other::French"]),
        ):
            with self.subTest(name=name):
                self.update_config(self.example.language, name=name)
                rows = {row.id: row for row in self.preview().rows}
                if expected_sources is None:
                    self.assertNotIn(self.example.language, rows)
                else:
                    self.assertEqual(
                        [source.path for source in rows[self.example.language].sources], expected_sources,
                    )

    def test_hidden_preset_name_is_reserved_in_the_batch(self):
        self.update_config(self.example.travel, name="Trips")
        snapshot = self.preview()
        self.assertEqual([row.id for row in snapshot.rows], [self.example.language])
        before = self.preset_names()
        undo = self.col.undo_status()

        with self.assertRaisesRegex(ValueError, "already in use"):
            rename_presets(self.col, snapshot, self.choices(snapshot, language="trips"))

        self.assertEqual(self.preset_names(), before)
        self.assertEqual(self.col.undo_status(), undo)

    def test_updates_only_names_as_one_native_undo_step_without_full_sync(self):
        self.update_config(self.example.language, fsrsWeights=[1.0] * 17, fsrsParams6=[1.0] * 21)
        self.col.set_config("cardStateCustomizer", "// retained")
        self.col.set_config("newCardsIgnoreReviewLimit", True)
        self.col.set_config("applyAllParentLimits", True)
        self.col.set_config("fsrsHealthCheck", False)
        note = self.col.new_note(self.col.models.by_name("Basic"))
        note["Front"] = "Example"
        self.col.add_note(note, self.example.french)
        cid = note.cards()[0].id
        self.col.sched.set_due_date([cid], "12")
        self.col.db.execute("update col set ls = scm")
        snapshot = self.preview()
        before_names = self.preset_names()
        before_settings = self.col.db.all("select id, config from deck_config order by id")
        before_decks = {deck["id"]: deck for deck in self.decks.all()}
        before_card = self.col.get_card(cid)._to_backend_card()
        before_options = self.col.all_config()
        self.assertFalse(self.col.schema_changed())

        changes = rename_presets(
            self.col, snapshot, self.choices(snapshot, language="Travel Review", travel="Language Review"),
        )

        self.assertTrue(changes.deck_config)
        self.assertFalse(changes.card or changes.deck)
        after_names = before_names | {
            self.example.language: "Travel Review",
            self.example.travel: "Language Review",
        }
        self.assertEqual(self.preset_names(), after_names)
        self.assertEqual(self.col.db.all("select id, config from deck_config order by id"), before_settings)
        self.assertEqual({deck["id"]: deck for deck in self.decks.all()}, before_decks)
        self.assertEqual(self.col.get_card(cid)._to_backend_card(), before_card)
        self.assertEqual(self.col.all_config(), before_options)
        self.assertFalse(self.col.schema_changed())
        self.col.undo()
        self.assertEqual(self.preset_names(), before_names)
        self.assertFalse(self.col.schema_changed())
        self.col.redo()
        self.assertEqual(self.preset_names(), after_names)
        self.assertFalse(self.col.schema_changed())

    def test_case_only_change_applies_and_unchanged_choice_stays_out(self):
        before = self.preset_names()
        snapshot = self.preview()
        rename_presets(
            self.col, snapshot, self.choices(snapshot, language="language review", travel="Travel Review"),
        )
        self.assertEqual(self.preset_names(), before | {self.example.language: "language review"})

    def test_compares_final_names_without_blocking_unrelated_existing_duplicates(self):
        self.update_config(DEFAULT_DECK_CONF_ID, name="Existing duplicate")
        self.update_config(self.example.unassigned, name="Existing Duplicate")
        before = self.preset_names()
        snapshot = self.preview()

        rename_presets(self.col, snapshot, self.choices(snapshot, language="French"))

        self.assertEqual(self.preset_names(), before | {self.example.language: "French"})

    def test_fresh_collection_preserves_effective_options(self):
        def options():
            current = self.decks.get_deck_configs_for_update(self.example.french)
            return (
                current.card_state_customizer,
                current.new_cards_ignore_review_limit,
                current.apply_all_parent_limits,
                current.fsrs,
                current.fsrs_health_check,
            )

        snapshot = self.preview()
        before = options()
        stored_before = self.col.all_config()
        self.col.db.execute("update col set ls = scm")
        rename_presets(self.col, snapshot, self.choices(snapshot, language="French"))
        stored_after = self.col.all_config()
        self.assertEqual(stored_after, stored_before | {
            "cardStateCustomizer": "",
            "newCardsIgnoreReviewLimit": False,
            "applyAllParentLimits": False,
            "fsrsHealthCheck": True,
        })
        self.assertEqual(options(), before)
        self.assertFalse(self.col.schema_changed())
        self.col.undo()
        self.assertEqual(self.col.all_config(), stored_before)
        self.assertEqual(options(), before)
        self.assertFalse(self.col.schema_changed())
        self.col.redo()
        self.assertEqual(self.col.all_config(), stored_after)
        self.assertEqual(options(), before)
        self.assertFalse(self.col.schema_changed())

    def test_leaves_unchanged_whitespace_only_legacy_name_out_of_batch(self):
        self.update_config(self.example.travel, name="   ")
        before = self.preset_names()
        snapshot = self.preview()

        rename_presets(self.col, snapshot, self.choices(snapshot, language="French", travel="   "))

        self.assertEqual(self.preset_names(), before | {self.example.language: "French"})

    def test_refuses_if_ankis_batch_would_rewrite_cards_using_an_untouched_preset(self):
        preset = self.example.travel
        raw = self.col._backend.get_deck_config(preset)
        raw.config.learn_steps[:] = [float("nan"), 4, float("nan"), 10, float("nan")]
        self.col.db.execute(
            f"update deck_config set config = x'{raw.config.SerializeToString().hex()}' where id = ?",
            preset,
        )
        note = self.col.new_note(self.col.models.by_name("Basic"))
        note["Front"] = "In learning under an untouched preset"
        self.col.add_note(note, self.example.trips)
        card = note.cards()[0]
        card.queue = QUEUE_TYPE_LRN
        card.type = CARD_TYPE_LRN
        card.left = 2
        self.col.update_card(card)

        before = self.preset_names()
        undo = self.col.undo_status()
        snapshot = self.preview()
        with self.assertRaisesRegex(RuntimeError, "scheduling"):
            rename_presets(self.col, snapshot, self.choices(snapshot, language="French"))
        self.assertEqual(self.preset_names(), before)
        self.assertEqual(self.col.get_card(card.id).left, 2)
        self.assertEqual(self.col.undo_status(), undo)

    def test_refuses_if_invalid_deck_retention_would_recompute_memory_state(self):
        did = self.example.french
        self.col.set_config("fsrs", True)
        self.decks.set_current(did)
        note = self.col.new_note(self.col.models.by_name("Basic"))
        note["Front"] = "Reviewed under an untouched preset"
        self.col.add_note(note, did)
        card = note.cards()[0]
        card.start_timer()
        queued = self.col.sched.get_queued_cards().cards[0]
        self.col.sched.answer_card(
            self.col.sched.build_answer(card=card, states=queued.states, rating=CardAnswer.EASY)
        )
        card = self.col.get_card(card.id)
        card.memory_state = FsrsMemoryState(stability=100.0, difficulty=10.0)
        self.col.update_card(card)

        kind = Deck.KindContainer.FromString(bytes(
            self.col.db.scalar("select kind from decks where id = ?", did)
        ))
        kind.normal.desired_retention = float("nan")
        self.col.db.execute(
            f"update decks set kind = x'{kind.SerializeToString().hex()}' where id = ?", did,
        )

        before = self.preset_names()
        undo = self.col.undo_status()
        snapshot = self.preview()
        with self.assertRaisesRegex(RuntimeError, "scheduling"):
            rename_presets(self.col, snapshot, self.choices(snapshot, travel="Travel"))
        self.assertEqual(self.preset_names(), before)
        self.assertEqual(self.col.get_card(card.id).memory_state, card.memory_state)
        self.assertEqual(self.col.undo_status(), undo)

    def test_detects_stale_name_path_assignment_and_collision(self):
        changes = (
            lambda: self.update_config(self.example.language, name="Renamed"),
            lambda: self.decks.rename(self.example.french, "New French"),
            lambda: add_deck(self.col, "Other Branch", self.example.language),
            lambda: self.update_config(self.example.unassigned, name="New source name"),
        )
        for change in changes:
            with self.subTest(change=change):
                snapshot = self.preview()
                choices = self.choices(snapshot, language="New source name", travel="Trips")
                change()
                before = self.preset_names()
                undo = self.col.undo_status()

                with self.assertRaises(StaleRename) as raised:
                    rename_presets(self.col, snapshot, choices)

                self.assertEqual(raised.exception.preview, self.preview())
                self.assertEqual(self.preset_names(), before)
                self.assertEqual(self.col.undo_status(), undo)

    def test_selected_preset_that_now_matches_its_deck_stales_the_whole_batch(self):
        snapshot = self.preview()
        choices = self.choices(snapshot, language="French Study", travel="Trip Study")
        self.decks.rename(self.example.trips, "Travel Review")
        before = self.preset_names()
        undo = self.col.undo_status()

        with self.assertRaises(StaleRename) as raised:
            rename_presets(self.col, snapshot, choices)

        refreshed = raised.exception.preview
        self.assertEqual([row.id for row in refreshed.rows], [self.example.language])
        self.assertEqual(self.preset_names(), before)
        self.assertEqual(self.col.undo_status(), undo)

    def test_native_failure_after_a_valid_change_is_atomic(self):
        self.col.db.execute("""
            create temp trigger reject_second_preset
            before update of name on deck_config when new.name = 'Trips'
            begin select raise(abort, 'second preset rejected'); end
        """)
        snapshot = self.preview()
        before = self.col.db.all("select * from deck_config order by id")
        before_options = self.col.all_config()
        undo = self.col.undo_status()

        with self.assertRaisesRegex(DBError, "second preset rejected"):
            rename_presets(
                self.col, snapshot, self.choices(snapshot, language="French", travel="Trips"),
            )

        self.assertEqual(self.col.db.all("select * from deck_config order by id"), before)
        self.assertEqual(self.col.all_config(), before_options)
        self.assertEqual(self.col.undo_status(), undo)

    def test_refuses_native_rewrites_of_other_data(self):
        config_id = self.example.travel
        snapshot = self.preview()
        choices = self.choices(snapshot, language="French", travel="Trips")
        original = self.col._backend.get_deck_config(config_id).config
        future = DeckConfig.Config.FromString(original.SerializeToString())
        future.ignore_revlogs_before_date = "2100-01-01"
        legacy = DeckConfig.Config.FromString(original.SerializeToString())
        legacy.fsrs_params_5.extend([1.0] * 19)
        normalized = DeckConfig.Config.FromString(original.SerializeToString())
        normalized.initial_ease = 0.5
        for unsafe in (future, legacy, normalized):
            with self.subTest(config=unsafe):
                self.col.db.execute(
                    f"update deck_config set config = x'{unsafe.SerializeToString().hex()}' where id = ?",
                    config_id,
                )
                before = self.col.db.all("select * from deck_config order by id")
                undo = self.col.undo_status()

                with self.assertRaisesRegex(RuntimeError, "preset settings"):
                    rename_presets(self.col, snapshot, choices)

                self.assertEqual(self.col.db.all("select * from deck_config order by id"), before)
                self.assertEqual(self.col.undo_status(), undo)
        self.col.db.execute(
            f"update deck_config set config = x'{original.SerializeToString().hex()}' where id = ?",
            config_id,
        )
        deck = self.decks.get_legacy(DEFAULT_DECK_ID)
        deck["conf"] = 99999999
        self.decks.update_dict(deck)
        before = {deck["id"]: deck for deck in self.decks.all()}
        with self.assertRaisesRegex(RuntimeError, "missing preset"):
            rename_presets(self.col, snapshot, choices)
        self.assertEqual({deck["id"]: deck for deck in self.decks.all()}, before)
