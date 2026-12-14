# Release Deck Preset Manager

## Unreleased changes

No add-on changes since `v0.2.0`.

## Deck Preset Manager 0.2.0

[Deck Preset Manager v0.2.0](https://github.com/de-Manzanares/anki-deck-preset-manager/releases/tag/v0.2.0)
was released on GitHub on December 13, 2026. It targets Anki Desktop
**26.09.5**. The release provides tagged source without an attached
`.ankiaddon`. To install from a file, [build the archive](#build-the-archive)
from the tag.

If you copied [v0.1.0](https://github.com/de-Manzanares/anki-deck-preset-manager/releases/tag/v0.1.0)
into Anki, [remove that copy before installing](README.md#install-locally).
**Tools → Deck Preset Manager** now opens a submenu. Choose
[Preset Browser](README.md#preset-browser) to see your presets and decks.

- **Manage presets and new cards.** Pause and resume new-card limits across
  the profile, rename presets from deck paths and remove unused presets
  directly from the [submenu](README.md#use-the-deck-preset-manager-menu).
  In Preset Browser, sort by card count, edit new-card limits or move an
  entire branch to the top level with a fitted FSRS preset.
- **[Create Aggregate Preset](README.md#create-aggregate-preset)** fits
  FSRS using review history from multiple decks. Save source selections
  as groups, visualize a draft and save it unassigned or assign it to a
  new or existing deck.
- **Plan your workload.** [New Card Timeline](README.md#new-card-timeline)
  estimates when each deck will finish introducing new cards.
  [New Cards Admitted](README.md#new-cards-admitted) charts past starts
  and restarts by period, with totals by current home deck or preset.
  [Predicted Daily Load](README.md#predicted-daily-load) compares new-card
  rates and highlights selected presets without changing your schedule.

## Choose distribution channels

- Decide whether the release will provide versioned source on GitHub, a
  direct-install `.ankiaddon` asset on GitHub, an AnkiWeb listing, or a
  combination. Confirm maintainer access on each selected channel.
  [GitHub release permissions](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository) ·
  [AnkiWeb add-on directory](https://ankiweb.net/shared/addons)
- Include the add-on's AGPL-3.0-or-later
  [license](anki_deck_preset_manager/LICENSE) and
  [notice](anki_deck_preset_manager/NOTICE) in the release archive.
- Keep the direct-install package name `anki_deck_preset_manager`. For
  AnkiWeb, record the numeric ID when a listing is created. The direct
  install and the AnkiWeb install use different folders. Before switching
  between them, select the old copy under **Tools → Add-ons** and use
  **View Files** to identify it. Remove or disable it, install the new copy,
  then restart Anki and check that the menu appears once.
  [Anki add-on folders](https://docs.ankiweb.net/addons/addon-folders)

## Select the release candidate

- Compare the full candidate with the last release and choose the version
  using the [repository versioning rules](AGENTS.md#release-versioning).
  Check the committed `__version__` in the
  [add-on package](anki_deck_preset_manager/__init__.py), the README, the
  tag, and the artifact filename for agreement.
- Record the full commit SHA from the integration branch. Build and run the
  [required local checks](CI-GUIDELINES.md#required-local-checks) from that
  exact revision in a clean verification workspace. Run the collection suite
  and Desktop acceptance on each Anki Desktop version planned for support.
  The Desktop harness tests a source copy, so also exercise the archive
  through Anki's installer. Apply the
  [release package checks](CI-GUIDELINES.md#release-packages) before
  publishing. List a Desktop version as supported only after the candidate
  passes the release checks on that version.

## Build the archive

To rebuild `v0.1.0`, check out the tag and use the archive recipe in that
checkout's release guide.

For `v0.2.0` or a development build, run this recipe from the root of a
clean Git checkout. Set `release_version` to that checkout's committed
`__version__`. Record the source commit with each build.
The recipe compares the versions and writes a ZIP with a
fixed entry order, timestamps, and permissions in a fresh temporary directory.
Update the [builder’s runtime list](build_addon.py) with each new package
file or required notice. The builder compares it with the committed package
tree, excludes local metadata and rejects tracked Python caches.

```sh
set -eu
release_version=0.2.0  # Use the version committed at HEAD.
build_dir=$(mktemp -d)
./build_addon.py "$release_version" "$build_dir"
```

Confirm that the add-on runtime files, `config.json`, `manifest.json`,
`LICENSE`, and `NOTICE` are at the archive root.
Keep the private Py-FSRS runtime and its MIT license in `_fsrs/` inside
the archive. Exclude the enclosing package folder, caches, tests, development
files, the Py-FSRS optimizer, and local metadata such as `meta.json`. Retain the file and SHA-256 for publication.
[Anki add-on sharing and manifest format](https://docs.ankiweb.net/addons/sharing)

With the [pinned development environment](DEVELOPMENT.md#set-up-the-test-environment)
active, run the archive import check from the repository root in the same
shell. It loads the exact archive without the checkout on Python's import
path, compares the loaded version with the manifest, loads both charts
with their shared JavaScript bridge, and runs a scheduling transition
through the extracted Py-FSRS package.

```sh
python -m tests.archive_check "$build_dir/deck-preset-manager-$release_version.ankiaddon"
```

## Verify installation and upgrades

Use separate disposable Anki data directories for fresh installs and
upgrades. Quit any running Anki instance, then start Anki with a new data
directory using the `-b` startup option. Desktop profiles within one data
directory share installed add-ons.
For each claimed Desktop version, record the result of each applicable check.
To verify the installed version and identity, select Deck Preset Manager
under **Tools → Add-ons**, open **View Files**, and check the folder name
and `__version__` in its `__init__.py`.
[Anki add-on folders](https://docs.ankiweb.net/addons/addon-folders) ·
[Anki startup options](https://docs.ankiweb.net/manual/files#startup-options) ·
[Anki profiles](https://docs.ankiweb.net/manual/profiles)

1. In a fresh data directory, open **Tools → Add-ons → Install from file...**,
   select the built `.ankiaddon`, and restart. Confirm the add-on loads and
   **Tools → Deck Preset Manager → Preset Browser** opens. To verify a rebuild
   of `v0.1.0`, open **Tools → Deck Preset Manager** directly. Use test decks
   to verify counts for an unused preset and an empty deck, open a deck's
   native **Deck Options**, and check that the inventory reflects an
   assignment change after Deck Options closes. In **View → Settings…**,
   select **Flat**, restart Anki, and reopen the inventory to confirm it
   remembers the layout. For 0.2.0, open **Create
   Aggregate Preset**, **New Card Timeline**, **New Cards Admitted**, and
   **Predicted Daily Load** from the submenu. With FSRS enabled and test
   study history, fit an aggregate draft and confirm the visualizer opens
   with the draft settings. Choose a new deck and check its preset-name
   suggestion. Confirm both packaged charts load and that the admissions
   table fits its pane and the chart shows a cumulative line with admissions.
2. For a direct-install update, install the previous published archive in a
   second data directory when one is available for that Desktop version.
   Set up and record test presets, assignments, and deck overrides. Install
   the candidate over it and restart. Confirm one add-on entry and one
   **Deck Preset Manager** entry under Anki's **Tools** menu, the expected
   installed version, and matching collection data.
   Repeat the inventory and Deck Options checks. When a previous packaged
   version is unavailable, record why an archive upgrade is inapplicable.
   To test migration from a [copied source folder](README.md#copy-the-add-on-folder),
   create the test data with that copy installed, then identify and remove
   it while Anki is closed. Install the candidate archive and check the same
   collection data and workflow.
3. Before publishing, make sure the collection suite, Desktop acceptance,
   and applicable archive checks passed on each advertised version. Resolve
   failures and retest any changed candidate. For AnkiWeb delivery, also
   verify the download through the listing after publishing.

## Record the release and recover from failures

- Record the add-on version, full commit SHA and tag, archive filename and
  SHA-256, verification date, exact Desktop, Python, Anki and Qt versions,
  and results for collection, Desktop, fresh install, and upgrade checks.
  Include the previous version tested or why an upgrade was inapplicable,
  the release URL and download verification for each channel used, and the
  numeric add-on ID for AnkiWeb when applicable. Keep the verified archive
  and prior released assets available for recovery.
- If a pre-publication check fails, hold publication. Fix the issue in a new
  candidate revision and repeat the affected checks before publishing. If
  publication succeeds on one channel and fails on the other, record which
  channel is live. Check for an existing listing or release before retrying.
  Once access or listing metadata is corrected, resume with the verified
  archive if its bytes are unchanged.
- If a published release is faulty, describe the affected versions and
  temporary workaround in the release notes and listing. Users can disable
  the add-on and restart Anki while preserving their collection. If a
  known-good direct archive is appropriate, remove or disable the faulty
  installation first to avoid loading two copies. Retest the fix and
  publish a new version through the same channels and AnkiWeb listing. Keep
  previous published tags and artifacts fixed.
  [Repository versioning rules](AGENTS.md#release-versioning) ·
  [Anki Desktop add-on guide](https://docs.ankiweb.net/manual/addons)
