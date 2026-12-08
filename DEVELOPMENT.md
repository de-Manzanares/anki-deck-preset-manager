# Develop Deck Preset Manager

Anki Desktop `26.09.5` is the pinned development target. For collection APIs,
hooks, and native Deck Options, see the [Anki development reference](ANKI-DEVELOPMENT.md).
To try a source checkout in Desktop, follow the
[source installation steps](README.md#copy-the-add-on-folder).

## Set up the test environment

Use a dedicated Python environment with the pinned Anki packages and Qt.
The pinned CI suite uses Python 3.12. Run the following command in your
active environment to install the packages.

```sh
python -m pip install "anki==26.9.5" "aqt[qt]==26.9.5"
```

For a separate Anki Desktop `26.09.4` compatibility check, use another
Python environment with `anki==26.9.4` and `aqt[qt]==26.9.4`. Run the
collection and Desktop checks in that environment and record the results
against the revision you tested.

The Desktop check requires `xvfb-run`, `Xvfb`, `xauth`, and `xdpyinfo` on your
`PATH`. On Debian and Ubuntu, install them with the following command.

```sh
sudo apt install xvfb xauth x11-utils
```

## Verify

Run these commands from the repository root in the selected environment.

- **Fast suite.** Temporary collections exercise direct assignments,
  daily limits, and preset removal, including undo, redo, and FSRS handling.
  The tests import `aqt` and Qt without launching Desktop.

  ```sh
  python -m unittest discover -s tests -v
  ```

- **Desktop acceptance.** The check runs on a private Xvfb display.

  ```sh
  python -m tests.desktop_check /path/to/new/disposable/base
  ```

Choose a base directory path that does not exist for each Desktop run. The
check copies the source add-on into that base and creates two test profiles.
It uses its private display for the whole run, including restarts, and stops
before opening Anki if it cannot start or connect to that display.

It covers the inventory, search and sorting, both deck layouts and their
persistence across restarts, native Deck Options, refreshes and profile
switching, the study-day change notification and fallback timer, and the
removal preview and confirmation. To exercise only the fallback timer, use
a new base path.

```sh
python -m tests.desktop_check /path/to/new/disposable/base rollover_timer
```

Use the [required local checks](CI-GUIDELINES.md#required-local-checks) to
decide which checks to run and what to record. To check the exact bytes
intended for distribution, follow the
[archive import and installation checks](RELEASE-GUIDELINES.md#build-the-archive).

## Verify the workload simulator

`capture_forecast_snapshot()` reads an open collection as one serialized
collection operation. The result can be passed to `simulate_forecast()` after
the collection closes. Provide a positive number of study days and a mapping
from ordinary deck IDs to non-negative daily introduction rates. An empty
mapping introduces zero cards. Rates apply to direct deck assignments and
each deck's remaining stock, using new-queue order and card ID to break ties.
The result includes each ordinary deck and each day in the horizon, with
separate distinct-card and answer counts for existing workload, introductions,
and follow-ups. An introduced card's same-day repeats count toward introduction
answers. The seed reproduces the realization, with an independent sequence of
draws for existing workload.

The simulator assumes every due card is answered each day. Today's due or
overdue work and new introductions start at capture time. On later days,
day-based work starts at the study-day rollover. Intraday learning uses its
actual timestamp, or capture time when overdue. Projected desktop study
days follow the local calendar's rollover time across daylight-saving
changes. The answer calculation uses the fixed UTC offset at the event,
as Anki does when calculating timing afresh. Around clock changes a running
Anki scheduler can briefly retain its previous cutoff. Server forecasts
use the configured fixed UTC offset. It excludes currently buried,
suspended, and filtered-deck cards. The unseen stock excludes cards in the
new queue with prior graded scheduling history, including reset cards.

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
scheduled at that study day's rollover, as are whole-day review intervals. The model omits Anki's native interval adjustments
and fuzz, review load balancing, sibling burying, leech actions, deck and
preset caps, parent limits, and temporary rate overrides. Individual bars
can differ from Anki even when memory states agree. See the [model
validation and limits](PLAN.md#fsrs-forecast-validation).

Run the forecast tests with the [pinned environment](#set-up-the-test-environment).

```sh
python -m unittest tests.test_forecast tests.test_forecast_view -v
```

The saved-cutoff backtest reopens a disposable collection saved before
synthetic held-out answers. It groups later scheduling grades by distinct
card, forecast study day, and deck at capture. It exercises the cutoff and
scoring over four days. The native-reference tests also check memory values
from pinned Anki for stored and replayed grades and for a learning step at
rollover.
