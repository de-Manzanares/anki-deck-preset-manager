# Anki Deck Preset Manager organization and simplicity review

December 9, 2026 · `codex/organization-review` ·
`fba48a375ad49423484dea22048b2e665c45f4a1`

The findings and line numbers below refer to the audited baseline. To see
the source at a cited line, run this command from the repository root and
substitute the path and line number from the finding.

```sh
git show fba48a375ad49423484dea22048b2e665c45f4a1:anki_deck_preset_manager/dialog.py |
  nl -ba | sed -n '144p'
```

Start with the preview dialogs and the duplicated native preset-save request.
Both have a clear boundary and can change independently. The forecast and
Desktop harness each have ordering constraints that warrant a separate
refactor.

## 1. Move feature dialogs out of the collection session module

`dialog.py` contains add-on registration and Anki hooks, the collection-scoped
session, the preset browser, and three feature-specific confirmation dialogs.
A Rename UI change starts in the same 1,665-line file as profile teardown and
browser refresh. Move the Rename, Removal, and Move preview widgets next to
their feature UI, following the existing pattern in `rate_widgets.py`. Keep
form validation with the widgets and keep collection ownership and async
callbacks with the session or browser. That makes separating the registration
and session code from the browser a smaller follow-up. Preserve the shared
busy checks and behavior when a profile closes with a preview open.
Removal preview (`anki_deck_preset_manager/dialog.py:144`) ·
Move preview (`anki_deck_preset_manager/dialog.py:221`) ·
Rename preview (`anki_deck_preset_manager/dialog.py:311`) ·
Session lifecycle (`anki_deck_preset_manager/dialog.py:495`) ·
Preset browser (`anki_deck_preset_manager/dialog.py:920`) ·
Rate dialog precedent (`anki_deck_preset_manager/rate_widgets.py:121`) ·
Desktop lifecycle check (`tests/_desktop_check.py:278`)

## 2. Make the two forecast phases explicit

`capture_forecast_snapshot()` produces the data that `simulate_forecast()`
consumes, and the forecast dialog sends simulation to a worker without a
collection. Use that boundary to group collection reads, timing, and history
replay on the capture side and queue simulation on the other. Within the
simulator, start by extracting the gather and answer phases for each root's
study session. Gathering accounts for review and new-card limits and passes
admitted events to the answer loop. The answer loop advances FSRS, updates
workload counts, schedules the next event, and records sibling burying that
later roots consult during gathering. Naming these phases makes the order
and state changes easier to trace. Preserve separate random streams for existing cards
and introductions, sibling burying across roots, and cancellation within long
loops. The simulator cases cover mixed roots, clipped horizons, and the
seeded baseline.
Snapshot capture (`anki_deck_preset_manager/forecast.py:315`) ·
Gather and answer loop (`anki_deck_preset_manager/forecast.py:643`) ·
Collection-free projection (`anki_deck_preset_manager/forecast_dialog.py:284`) ·
Cross-root burying case (`tests/test_forecast.py:143`) ·
Seeded baseline case (`tests/test_forecast.py:393`)

## 3. Share the native preset-save request and failed Undo cleanup

`save_presets()` and Move's `_save_clone()` build the same target-zero
`UpdateDeckConfigs` request and copy the same collection-wide options. Put
that request construction in `preset_updates.py` and have each caller pass its
already-read options and configs. Keep each caller's validation, including
Move's preset retention check. Separately, `source_fit._discard_creation_undo()`
repeats `discard_failed_undo_step()`. Share the cleanup body and retain the
row-existence guard and transaction around new-deck creation in source
fitting. These extractions give native defaults and failed Undo cleanup one
place to change. Preserve stored data and Undo/Redo behavior when an operation
fails, including at commit.
Target-zero request (`anki_deck_preset_manager/preset_updates.py:72`) ·
Move validation and save (`anki_deck_preset_manager/move.py:182`) ·
Shared Undo cleanup (`anki_deck_preset_manager/preset_updates.py:130`) ·
Source-fit cleanup and transaction (`anki_deck_preset_manager/source_fit.py:162`) ·
Move commit-failure case (`tests/test_move.py:465`) ·
Source-fit Undo case (`tests/test_source_fit.py:488`)

## 4. Organize Desktop checks by feature

`tests/_desktop_check.py` puts scenario bodies, shared widget helpers, profile
setup, and process orchestration in one 4,713-line file. The runner selects
methods by name on a single `DesktopCheck` instance. Move one cohesive group
first, such as aggregate preset or forecast scenarios, and pass it the shared
Desktop context. Keep the current CLI check names and execution order during
migration. Preserve deferred Qt cleanup between checks and the layout
persistence sequence across actual restarts. Feature modules would make
scenario setup and assertions easier to inspect together while keeping the
runner's process lifecycle visible.
Aggregate preset scenarios (`tests/_desktop_check.py:1342`) ·
Default scenario order and cleanup (`tests/_desktop_check.py:4638`) ·
Restart scenarios (`tests/_desktop_check.py:4605`) ·
Restart orchestration (`tests/_desktop_check.py:4672`)

## Review record

The static review covered the add-on entry point, UI and collection
boundaries, native preset writes, forecast and report layout, and Desktop
and collection test structure. Vendored FSRS internals were outside the
static review scope.

## Disposition on v2

The following follow-up describes `v2` at
`25b64886386307924af17cc685ef6e14eb280ee6`.

1. **Feature dialogs extracted.** Commit `bc18578` moved the Rename, Removal,
   and Move confirmation widgets and their form validation into
   [`rename_dialog.py`](anki_deck_preset_manager/rename_dialog.py),
   [`removal_dialog.py`](anki_deck_preset_manager/removal_dialog.py), and
   [`move_dialog.py`](anki_deck_preset_manager/move_dialog.py). The session
   and browser in [`dialog.py`](anki_deck_preset_manager/dialog.py) still
   coordinate collection access, busy state, and callbacks. Separating
   registration and session coordination from the browser remains a possible
   follow-up.
2. **Forecast phases extracted.** Commit `44950ea` moved collection reads,
   timing, and history replay to
   [`forecast_snapshot.py`](anki_deck_preset_manager/forecast_snapshot.py).
   [`forecast.py`](anki_deck_preset_manager/forecast.py) gathers and answers
   events for each root in that order through `_gather_root()` and
   `_answer_root()`. The answer phase updates sibling burying before the
   next root gathers. Simulation keeps separate random streams for existing
   cards and introductions and checks for cancellation inside long loops.
   [Forecast tests](tests/test_forecast.py)
3. **Native request and Undo cleanup shared.** Commit `7b8dadd` moved
   target-zero request construction to `preset_save_request()` in
   [`preset_updates.py`](anki_deck_preset_manager/preset_updates.py), used
   by `save_presets()` and Move's `_apply_move()`. Move still validates the
   saved FSRS weights and empty optimization search before assigning the
   clone. New-deck fitting calls
   `discard_failed_undo_step()` inside its own transaction, retaining the
   check that a created deck still exists before applying Undo.
   [Move save](anki_deck_preset_manager/move.py) ·
   [Source-fit save](anki_deck_preset_manager/source_fit.py)
4. **Aggregate Desktop scenarios extracted.** Commit `1e1c6ca` moved the
   first feature group to [`tests/desktop_aggregate.py`](tests/desktop_aggregate.py).
   The [runner](tests/_desktop_check.py) still exposes the existing check
   names, dispatches checks in order, delivers deferred Qt cleanup, and
   starts new Desktop processes for restart checks. Later aggregate work
   added layout and saved-group scenarios to the feature module. Other
   feature scenarios remain in the runner.

## Verification

Both suites ran on a clean export of the audited commit using Python 3.12.3,
Anki Desktop 26.09.5 (the `anki` and `aqt` 26.9.5 packages), PyQt 6.11.0,
and Qt 6.11.0 at build time and 6.11.2 at runtime. See the
[verification commands](DEVELOPMENT.md#verify) and
[required local checks](CI-GUIDELINES.md#required-local-checks).

### Fast suite

`python -m unittest discover -s tests -v` passed all 131 tests in 18.875
seconds and exited zero. Qt's offscreen plugin logged
`This plugin does not support propagateSizeHints()` during widget tests.

### Desktop acceptance

The full command was `python -m tests.desktop_check /path/to/new/disposable/base`.
Each attempt used a fresh base path. The first attempt exited before opening
Anki. Xvfb could not bind its local socket in the sandbox, and the launcher
found no matching Xauthority entry. The retry outside the sandbox started
Anki on private Xvfb and passed the first six checks. It stalled in New Cards
Admitted with a QtWebEngine `TypeError: Failed to fetch` dialog and was
stopped. That attempt exited with status 1 and logged a deleted-dialog
error during shutdown. A fresh full run disabled proxying for QtWebEngine
with `QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --no-proxy-server"`.

That run exited zero after all 42 checks passed. It used disposable
profiles and included `flat_after_restart` and `nested_after_restart` in
separate Desktop processes. The full run also passed New Cards Admitted.
The log contained Xvfb keymap warnings, a Qt GPUInfo warning, a Waitress
close diagnostic, temporary QLabel cleanup warnings, and late bridge and
JavaScript callback messages. All checks completed despite those diagnostics.

### Report checks

Pandoc rendered the report as GitHub Flavored Markdown to HTML. All 24
relative links resolved to source lines or document headings on the audited
revision. The change passed `git diff --check`.
