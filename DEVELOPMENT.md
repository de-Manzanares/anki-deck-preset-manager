# Develop Deck Preset Manager

The add-on targets Anki Desktop `26.09.5`. The
[Anki development reference](ANKI-DEVELOPMENT.md) covers collection APIs,
hooks, and native Deck Options. To try a source checkout in your own Desktop
installation, follow the [local installation steps](README.md#install-locally).

## Set up the test environment

Use a dedicated Python environment with the pinned Anki packages and Qt.
The pinned CI suite uses Python 3.12. Run the following command in your
active environment to install the packages.

```sh
python -m pip install "anki==26.9.5" "aqt[qt]==26.9.5"
```

To reproduce the separate Anki Desktop `26.09.4` compatibility check, use
another Python environment and install `anki==26.9.4` and `aqt[qt]==26.9.4`.
Run the collection and Desktop checks below in that environment as well.

The Desktop check requires `xvfb-run`, `Xvfb`, `xauth`, and `xdpyinfo` on your
`PATH`. On Debian and Ubuntu, install them with the following command.

```sh
sudo apt install xvfb xauth x11-utils
```

## Verify

Run these commands from the repository root in the selected environment.

- Temporary-collection tests

  ```sh
  python -m unittest discover -s tests -v
  ```

- Desktop acceptance check on a private Xvfb display

  ```sh
  python -m tests.desktop_check /path/to/new/disposable/base
  ```

Choose a base directory path that does not exist for each Desktop run. The
check copies the add-on into that base and creates two test profiles. It starts
its own virtual display, uses it for the whole run including restarts, and
stops before opening Anki if it cannot start or connect to that display.

The check covers both the study-day change notification and the fallback timer.
To run just the fallback timer, use the following command with a new base path.

```sh
python -m tests.desktop_check /path/to/new/disposable/base rollover_timer
```

See the [CI guidelines](CI-GUIDELINES.md#required-local-checks) for when each
check is required and how to record the results.
