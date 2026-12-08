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
actual timestamp, or capture time when overdue. The forecast uses the cutoff's
UTC offset for the horizon, so future daylight-saving or timezone changes can
shift projected boundaries. Deck and preset caps, parent-deck limits, and
temporary overrides are outside this model. The snapshot excludes currently
buried, suspended, and filtered-deck cards from the simulated workload.
Filtered cards' qualifying histories still train the preset of their original
deck. Cards in the new queue with prior graded scheduling history are outside
the unseen stock. Observed answer counts use the available history, which can
be incomplete for imported cards.

Each answer draws a positive delay from the card's frozen preset distribution
at its new completed answer count. If that count has no positive delay, use
the closest count with a positive delay in the same preset, choosing the lower
count on a tie. The card advances by one answer each time. If the preset has
no usable delay, include the current answer and omit later returns for that
card. The simulator records this case in its internal diagnostics.

Run the forecast tests, including the saved-cutoff backtest, with the pinned
environment from [Set up the test environment](#set-up-the-test-environment).

```sh
python -m unittest tests.test_forecast -v
```

The backtest saves a disposable Anki collection before adding synthetic
held-out answers and reopens the saved file for forecasting. It groups later
graded answers by distinct card, forecast study day, and deck assignment at
the cutoff. Over four days the fixture projects 2, 2, 1, and 0 cards for the
tracked deck. The held-out counts are 2, 1, 1, and 0. This exercises the cutoff
and scoring on one deterministic fixture.
