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
