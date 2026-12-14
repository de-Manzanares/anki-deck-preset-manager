# Develop Deck Preset Manager

Start new work from `main`. To reproduce the
[0.2.0 release](https://github.com/de-Manzanares/anki-deck-preset-manager/releases/tag/v0.2.0),
check out `v0.2.0`. Follow the [local installation steps](README.md#install-locally)
to try either checkout in Anki Desktop `26.09.5`, the pinned development target.

For collection APIs, hooks, and native Deck Options, see the
[Anki development reference](ANKI-DEVELOPMENT.md).

## Set up the test environment

Use a dedicated Python environment with the pinned Anki packages and Qt.
The pinned CI suite uses Python 3.12. Run the following command in your
active environment to install the packages.

```sh
python -m pip install "anki==26.9.5" "aqt[qt]==26.9.5"
```

For a separate Anki Desktop `26.09.4` compatibility check, use another
Python environment with `anki==26.9.4` and `aqt[qt]==26.9.4`. The Desktop
harness accepts both `26.09.4` and `26.09.5`. Run the fast suite and Desktop
acceptance in that environment and record the results against the revision
you tested.

The Desktop check requires `xvfb-run`, `Xvfb`, `xauth`, and `xdpyinfo` on your
`PATH`. On Debian and Ubuntu, install them with the following command.

```sh
sudo apt install xvfb xauth x11-utils
```

## Feature boundaries

[Registration](anki_deck_preset_manager/registration.py) binds menu entries
and routes hooks to one [session](anki_deck_preset_manager/session.py)
per open collection. The session owns edit guards, operation callbacks,
window lifetimes and teardown. [Browser presentation](anki_deck_preset_manager/browser_view.py)
owns search, ordering and row selection. Each preview owns its choices,
reconfirmation and feedback. See [Rename](anki_deck_preset_manager/rename_dialog.py)
for an example using the session’s guarded read, open and apply callbacks.

The [Desktop check](tests/desktop_options.py) exercises **Optimize Current
Preset** in native Deck Options. For the planned **Optimize all presets**
command, add a menu entry and a session launch method.
Have a feature operation use Anki’s collection
operation wrapper and send results to a dedicated view while the session
is active. This leaves browser, Admissions and existing preset transactions
unchanged. The command and scheduling remain on the [roadmap](PLAN.md#roadmap-priorities).

## Verify

For runtime imports, debug calls and Python caches, run these narrow checks
from the repository root. The build reads committed files at `HEAD`. See
[the archive checks](RELEASE-GUIDELINES.md#build-the-archive) for the full
recipe. Keep intentional re-exports explicit with `as` aliases.

```sh
python -m pip install ruff==0.11.12
ruff check --select F401,T20,T100 --exclude _fsrs anki_deck_preset_manager
ruff check --select F401 tests build_addon.py
./build_addon.py 0.2.0 "$(mktemp -d)"
```

Run these commands from the repository root in the selected environment.

- **Fast suite.** Temporary collections exercise direct assignments,
  daily limits, preset removal and rename, and FSRS workload simulation.
  The suite checks rename eligibility, stale previews, and native Undo and
  Redo. Pause and Resume checks cover collection persistence, stable-ID
  restoration, study-day expiry, and rollback. The suite also checks pooled
  FSRS fit and all three save modes, including stale inputs, Undo and Redo,
  rollback, and preservation of an existing target's preset settings, deck
  overrides, and review due dates. Aggregate picker tests cover restoring
  saved selections by preset ID, resolving missing presets and current
  deck assignments, existing- and new-deck path suggestions, name collisions,
  and the visualizer URL for a valid draft. Other tests check native
  optimization scope, forecast scenarios, projection limits, and trend fits.
  New Cards Admitted checks use native answers and cover starts and restarts,
  home deck attribution, and study-day boundaries. The tests import `aqt` and
  Qt without launching Desktop.

  ```sh
  python -m unittest discover -s tests -v
  ```

- **Desktop acceptance.** The check runs on a private Xvfb display.

  ```sh
  python -m tests.desktop_check /path/to/new/disposable/base
  ```

Choose a base directory path that does not exist for each Desktop run. The
check copies the source add-on into that base and creates disposable test
profiles. It uses its private display for the whole run, including restarts,
and stops before opening Anki if it cannot start or connect to that display.

If Xvfb cannot bind its local socket or the launcher reports a missing
Xauthority entry, startup stops before opening Anki. If sandbox restrictions
prevent the bind, retry in an environment that permits a private,
authenticated Xvfb display. Use the same launcher and a fresh disposable base.

If Anki starts but a QtWebEngine `TypeError: Failed to fetch` dialog blocks
the suite, retry the full check with a fresh disposable base and set the
flags for that command only.

```sh
QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --no-proxy-server" \
  python -m tests.desktop_check /path/to/another/new/disposable/base
```

Record the initial failure, the setup or command change, and the retry
outcome in the verification record.

The [Desktop runner](tests/_desktop_check.py) owns the disposable profiles,
shared context, check order, deferred Qt deletion and process restarts. Bind
new checks there and put the scenario in its feature’s `tests/desktop_*.py`
module. Examples include [Admissions](tests/desktop_admissions.py),
[Forecast selection](tests/desktop_forecast_selection.py) and
[browser refresh](tests/desktop_browser.py).

The full Desktop run covers these workflows.

- **Tools and preset management.** Submenu order and eligibility, standalone
  previews, native feedback, and collection-close behavior. Removal and rename
  checks cover stale previews, eligible entries with the browser closed, and
  menu updates after Undo, Redo, and profile switches. Aggregate fitting
  checks cover the resizable source and contributing-deck panes, selection
  and scope refresh, fit review, visualizer button availability, and all
  three save modes. They exercise existing-target name suggestions and
  collisions, stale targets, preservation of the existing preset settings,
  canonical new-deck naming, and native deck-depth validation. Saved group
  checks cover search-hidden choices, live preset and deck changes, group
  management, profile isolation, and a Desktop restart.
  [Aggregate Desktop checks](tests/desktop_aggregate.py)
- **Inventory and rates.** Search, sorting, both deck layouts and persistence
  across restarts, native Deck Options and single-preset optimization, deck
  branch moves, and study-day refresh through both change notification and
  its fallback timer. Inline rate edits and Pause and Resume checks exercise
  the inventory, forecast, timeline, and profile isolation.
- **Forecast and timeline.** The forecast checks cover collection-wide
  chart heights and trends, preset shading and saved groups, new-card policies,
  loading and superseded renders, typed rate input, saved-rate and study-cutoff
  refreshes, and the FSRS-disabled state. The standalone timeline checks
  cover FSRS availability, sorting, refresh, and its window controls.
- **Admission report.** Checks exercise the standalone menu entry, daily and
  grouped native bars, cumulative counts and their right-hand axis, and the
  empty chart. They also check hover dates and counts, period selection by
  mouse and keyboard, fitted columns and a manual split, sorting, query and
  chart failures, rollover refresh, and profile isolation.

To run a named check, pass its name after a new base path. For example, run
only the fallback timer check with this command.

```sh
python -m tests.desktop_check /path/to/new/disposable/base rollover_timer
```

To run the aggregate Desktop checks, use a fresh base and pass the check
names below. The launcher runs `source_groups_after_restart` in a new
Desktop process after `saved_source_groups`.

```sh
python -m tests.desktop_check /path/to/new/disposable/base \
  source_picker_layout source_picker source_fit source_new_deck saved_source_groups
```

Use the [required local checks](CI-GUIDELINES.md#required-local-checks) to
decide which checks to run and what to record. To check the exact bytes
intended for distribution, follow the
[archive build and import checks](RELEASE-GUIDELINES.md#build-the-archive)
and [Desktop installation checks](RELEASE-GUIDELINES.md#verify-installation-and-upgrades).

## Verify the workload simulator

New Card Timeline uses `read_timeline()` in
[forecast_snapshot.py](anki_deck_preset_manager/forecast_snapshot.py)
to count eligible new stock, including reset and buried cards. It needs
the same study clock, saved limits and current counters as Forecast,
without loading scheduled cards or replaying review history.

[Forecast](anki_deck_preset_manager/forecast_view.py) returns the chart
series and its completed scenario separately. The dialog retains one
scenario with sparse counts for each deck and daily no-new totals.
A highlight change aggregates those counts after collection-wide limits
and sibling burying. Rate changes can reuse the no-new totals for the same
snapshot, horizon and seed. Switching to no introductions needs per-deck
counts for that scenario. A new capture, horizon change or dialog close
discards the retained scenario. Loading a saved group requests a new capture.

`capture_forecast_snapshot()` in
[`forecast_snapshot.py`](anki_deck_preset_manager/forecast_snapshot.py)
reads an open collection as one serialized collection operation. The result
can be passed to `simulate_forecast()` in
[`forecast.py`](anki_deck_preset_manager/forecast.py) after the collection
closes. Provide a positive number of study days and a mapping from
top-level deck IDs to non-negative introduction maxima.
Pass `saved_rates=True` to allow introductions in the other ordinary roots
using their own saved limits. The default empty mapping introduces zero
cards. The result includes separate distinct-card and answer counts for
previously studied cards, introductions, and follow-ups by deck and day.
An introduced card's same-day repeats count toward introduction answers.
The seed reproduces a realization, with separate random draws for existing
cards and introductions with their follow-ups.

The simulator assumes a study session per top-level deck per day in
Anki’s deck order. It gathers intraday learning, interday learning,
reviews, and introductions in that order. It applies deck and ancestor
limits, Today-only overrides, and current study counters. A simulated
introduction rate replaces the recurring new-card limits throughout its
top-level deck tree with one shared maximum. Interday learning and reviews
share review capacity. New cards also use that capacity when
Anki’s setting couples the limits. Intraday learning runs independently.
Burying uses each card’s owning preset and note ID. Cards that cannot
be studied can return on a later study day with their original due priority.
Previously buried cards return at rollover. Suspended and filtered-deck
cards are excluded. The snapshot separates eligible new cards with a prior
scheduling answer (`reset_card_ids`) from those without one (`unseen_card_ids`).
The timeline counts both groups. The simulator gathers them together in the
configured order and starts both as new cards.

Today’s day-based work starts at capture time. Later day-based work starts
at rollover. Intraday learning uses its timestamp or the session start when
overdue. Desktop days use the local calendar’s rollover across daylight-saving
changes. Answer timing uses the UTC offset at the event, as Anki does when
calculating timing afresh. Around a clock change a running Anki scheduler can
briefly retain its previous cutoff. Server forecasts use a fixed offset.

Both cohorts use the bundled Py-FSRS 6.3.4 runtime. Each card uses its
owning preset's weights, learning and relearning steps, and maximum review
interval. A deck's desired-retention override takes precedence over the
preset's desired retention. At each answer, the simulator uses that value
as both the interval target and the probability of drawing **Good**.
It draws **Again** otherwise. Introductions start with empty memory. An
existing card starts with its stored FSRS stability, difficulty and
last-review time when usable. Otherwise the snapshot replays available
scheduling grades beginning with initial learning through the capture
cutoff and after any reset. If the preset’s ignore-history date splits
that learning run, the snapshot treats the history as incomplete. Imported or
truncated logs starting mid-review may leave memory unrecoverable. Such
cards and invalid projected returns count the current scheduled event and
produce an internal diagnostic. An FSRS-disabled collection has no forecast.

Py-FSRS advances a separate simulation state for each card. Elapsed days
are whole 24-hour periods between the real previous answer and the next
study-day cutoff. Same-day learning and relearning steps use timestamps.
Learning delays that reach the answer cutoff become day-based and are
scheduled at that study day's rollover, as are whole-day review intervals.
The forecast uses Py-FSRS intervals and leaves out native fuzz, review load
balancing, and leech actions. Individual bars can vary with answer timing,
scheduler differences, and how study is spread across decks. See the
[model validation and limits](PLAN.md#fsrs-forecast-validation).

Run the simulator, scenario, and trend-fit tests with the
[pinned environment](#set-up-the-test-environment).

```sh
python -m unittest tests.test_forecast tests.test_forecast_view tests.test_forecast_chart -v
```

The saved-cutoff backtest reopens a disposable collection saved before
synthetic held-out answers. It groups later scheduling grades by distinct
card, forecast study day, and deck at capture. It exercises the cutoff and
scoring over four days. The native-reference tests also check memory values
from pinned Anki for stored and replayed grades and for a learning step at
rollover.
