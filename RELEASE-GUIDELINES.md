# Release Deck Preset Manager

The last GitHub release, `v0.1.0`, provides the tagged source. Its locally
built archive passed installation checks on Anki Desktop `26.09.5`. The local
`v2` branch is development work. To prepare a release candidate from it,
follow the versioning and verification steps below. List a Desktop version as
supported after the candidate passes the release checks on that version.
[Deck Preset Manager v0.1.0](https://github.com/de-Manzanares/anki-deck-preset-manager/releases/tag/v0.1.0)

## Unreleased changes

These draft release notes describe the local `v2` development branch.
It reports add-on version `0.1.0` while the candidate is in development.

- **Preset tools.** Open the preset browser and collection-wide tools from
  **Tools → Deck Preset Manager**. Rename presets from their deck names,
  move a nested deck branch to the top level with a fitted preset, edit
  new-card limits inline, and pause or resume new-card rates across the
  profile. [Preset tool commands](README.md#use-the-deck-preset-manager-menu)
- **Create Aggregate Preset.** Select source presets beside a live list of
  contributing decks. Save and reload source selections as named groups in
  the current profile. Fit FSRS from the contributing decks and visualize
  the draft's parameters and desired retention in your browser. Save the
  preset unassigned, create a new target deck, or assign it to an eligible
  existing deck. For an existing deck, the picker suggests its full path
  with the first available suffix when needed. The save copies the deck's
  current preset with the new name and fitted weights, preserving the deck's
  overrides and existing review due dates. For a new deck, the suggestion
  is its full path as Anki will save it.
  [Create an aggregate preset](README.md#create-an-aggregate-preset)
- **Study reports.** New Card Timeline estimates when each deck will finish
  introducing its new cards. New Cards Admitted shows past first admissions
  by deck and over time, with fitted table columns, per-bucket bars, and a
  cumulative line. Predicted Daily Load compares projected study workload
  under different introduction rates.
  [New Card Timeline](README.md#new-card-timeline) ·
  [New Cards Admitted](README.md#new-cards-admitted) ·
  [Predicted Daily Load](README.md#predicted-daily-load)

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
  publishing.

## Build the archive

To rebuild `v0.1.0`, check out the tag and use the archive recipe in that
checkout's release guide.

For a development or release-candidate build, run this recipe from the root
of its clean Git checkout. Set `release_version` to that checkout's committed
`__version__`. The development branch currently uses `0.1.0`, so its archive
filename matches a locally rebuilt `v0.1.0` archive. Record the source commit
with each build. The recipe compares the versions and writes a ZIP with a
fixed entry order, timestamps, and permissions in a fresh temporary directory.
Review the file list when the add-on gains runtime files or requires
additional notices.

```sh
set -eu
release_commit=$(git rev-parse --verify 'HEAD^{commit}')
release_version=0.1.0  # Set this to the checked-out candidate's version.
build_dir=$(mktemp -d)

python3 - "$release_commit" "$release_version" "$build_dir" <<'PY'
import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile, ZipInfo

commit, version, build_dir = sys.argv[1:]
package = "anki_deck_preset_manager"

def committed_file(path):
    return subprocess.check_output(["git", "show", f"{commit}:{path}"])

files = {
    name: committed_file(f"{package}/{name}")
    for name in (
        "__init__.py", "config.json", "dialog.py", "inventory.py", "removal.py", "removal_dialog.py",
        "rename.py", "rename_dialog.py", "forecast.py", "forecast_chart.py", "forecast_chart.js",
        "forecast_dialog.py", "forecast_view.py", "forecast_fsrs.py", "forecast_snapshot.py",
        "native_histogram.py", "native_histogram.js", "admitted_chart.py", "admitted_chart.js",
        "new_cards_admitted.py", "new_cards_admitted_dialog.py", "new_card_timeline_dialog.py",
        "move.py", "move_dialog.py", "new_card_rates.py", "preset_updates.py", "rate_widgets.py",
        "review_history.py", "source_fit.py", "source_groups.py", "source_preview.py", "table_widgets.py",
        "LICENSE", "NOTICE",
        "_fsrs/__init__.py", "_fsrs/card.py", "_fsrs/rating.py", "_fsrs/review_log.py",
        "_fsrs/scheduler.py", "_fsrs/state.py", "_fsrs/LICENSE",
    )
}
version_assignments = [
    ast.literal_eval(statement.value)
    for statement in ast.parse(files["__init__.py"]).body
    if isinstance(statement, ast.Assign)
    and any(
        isinstance(target, ast.Name) and target.id == "__version__"
        for target in statement.targets
    )
]
if version_assignments != [version]:
    raise SystemExit(f"Requested version {version} disagrees with {version_assignments}")

files["manifest.json"] = (
    json.dumps(
        {"package": package, "name": "Deck Preset Manager", "human_version": version},
        indent=2,
    ).encode("utf-8")
    + b"\n"
)
artifact = Path(build_dir) / f"deck-preset-manager-{version}.ankiaddon"
with ZipFile(artifact, "x") as archive:
    for name, contents in sorted(files.items()):
        entry = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
        entry.create_system = 3
        entry.external_attr = 0o100644 << 16
        archive.writestr(entry, contents)

with ZipFile(artifact) as archive:
    if archive.testzip() is not None or archive.namelist() != sorted(files):
        raise SystemExit("Archive integrity or layout check failed")
    print(archive.read("manifest.json").decode("utf-8").strip())
    print("\n".join(archive.namelist()))

print(f"{hashlib.sha256(artifact.read_bytes()).hexdigest()}  {artifact}")
PY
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
path, compares the loaded version with the manifest, and runs a scheduling
transition through the extracted Py-FSRS package.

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
   remembers the layout. For a development candidate, open **Create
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

## Publish on GitHub

1. Create an annotated tag named `v<VERSION>` at the verified commit. When
   publication is authorized, push the approved release commit and tag.
   Confirm the remote tag resolves to the recorded commit.
2. Open **Releases → Draft a new release** and choose the verified tag.
   Include the changes, the verified Anki Desktop versions, and the
   applicable install or migration steps. For a source release, point to
   the source installation instructions. For direct archive distribution,
   attach the exact tested `.ankiaddon` and include its SHA-256.
3. Check the draft, then publish. If you attached an archive, download the
   public asset and compare its SHA-256 with the release record.
   [GitHub release management](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)

## Publish on AnkiWeb

1. **New listing.** Sign in as the owner, select **Upload** from the add-on
   directory, and attach the verified archive. Fill in the description,
   verified Anki Desktop versions, and project or support details. Submit
   the listing and record its URL and numeric add-on code.
   [AnkiWeb add-on directory](https://ankiweb.net/shared/addons) ·
   [Anki add-on sharing](https://docs.ankiweb.net/addons/sharing)
2. **Updates.** Before uploading, install the previously published version
   from the existing numeric code into a disposable upgrade directory for
   each claimed Desktop version where the prior add-on was available. Record
   the installed version. Set up and record test presets, assignments, and
   deck overrides as in the direct upgrade check. Keep these installations
   for the update check. Sign in as the listing owner, open the saved
   listing, select **Update**, and upload the exact verified archive. Check
   the published description and version settings against the tested Desktop
   versions.
   [Anki maintainer's update instructions](https://forums.ankiweb.net/t/upload-an-update-to-a-plugin/44429)
3. In each claimed Desktop version, use **Tools → Add-ons → Get Add-ons**
   with the listing code in a fresh data directory. For updates, also use
   **Check for Updates** in the retained installation. Restart and confirm
   that the expected version loads under the same numeric ID, with one add-on
   entry and one **Deck Preset Manager** entry under Anki's **Tools** menu,
   and that the inventory works. In the upgrade
   directory, compare the presets, assignments, and overrides with the data
   recorded before uploading. AnkiWeb download applies the listing ID and
   compatibility metadata, so these checks exercise the published path.
   [Anki Desktop add-on guide](https://docs.ankiweb.net/manual/addons) ·
   [Anki Desktop download handling](https://github.com/ankitects/anki/blob/26.09.5/qt/aqt/addons.py#L1103-L1126)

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
