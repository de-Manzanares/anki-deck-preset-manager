# Release Deck Preset Manager

The first-release example uses Deck Preset Manager `0.1.0` and targets Anki
Desktop `26.09.5`. List a Desktop version as supported only after the release
candidate passes the checks below on that version.

## One-time setup

- If the project is still local, create its GitHub repository and configure
  the Git remote. Confirm that a maintainer has write access and can create
  releases. Sign in to the AnkiWeb account that will own the listing and
  confirm **Upload** is available in the add-on directory. If the account
  cannot upload, resolve eligibility before scheduling AnkiWeb publication.
  [GitHub release permissions](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository) ·
  [AnkiWeb add-on directory](https://ankiweb.net/shared/addons) ·
  [AnkiWeb account eligibility](https://forums.ankiweb.net/t/please-may-my-account-be-whitelisted/69571)
- Deck Preset Manager is licensed under the GNU Affero General Public
  License, version 3 or later (`AGPL-3.0-or-later`). Include the add-on's
  [license](anki_deck_preset_manager/LICENSE) and
  [notice](anki_deck_preset_manager/NOTICE) in the release archive.
- Use the stable direct-install package name `anki_deck_preset_manager` and
  save the numeric AnkiWeb ID once assigned.
  AnkiWeb installs into a folder named for that ID, so the two installation
  methods have separate identities. When switching between direct and
  AnkiWeb installs, select the old copy under **Tools → Add-ons** and use
  **View Files** to confirm its folder. Remove or disable it, install the
  new copy, then restart Anki and check that the menu appears once.
  [Anki add-on folders](https://docs.ankiweb.net/addons/addon-folders)

## Select the release candidate

- Compare the full candidate with the last release and choose the version
  using the [repository versioning rules](AGENTS.md#release-versioning).
  Check the committed `__version__` in the
  [add-on package](anki_deck_preset_manager/__init__.py), the README, the tag
  (`v0.1.0` in the example), and the artifact filename for agreement.
- Record the full commit SHA from the integration branch. Build and run the
  [required local checks](CI-GUIDELINES.md#required-local-checks) from that
  exact revision in a clean verification workspace. Run the collection suite
  and Desktop acceptance on each Anki Desktop version planned for support.
  The Desktop harness tests a source copy, so also exercise the archive
  through Anki's installer. Apply the
  [release package checks](CI-GUIDELINES.md#release-packages) before
  publishing.

## Build the archive

Run this from the clean candidate checkout using Git and Python 3. Substitute
the selected version for `0.1.0`. The build reads committed files and writes a
ZIP with a fixed entry order, timestamps, and permissions in a fresh temporary
directory. Review the file list when the add-on gains runtime files or
requires additional notices.

```sh
set -eu
release_commit=$(git rev-parse --verify 'HEAD^{commit}')
release_version=0.1.0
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
        "__init__.py", "config.json", "dialog.py", "inventory.py", "removal.py",
        "rename.py", "LICENSE", "NOTICE",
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

Confirm that `__init__.py`, `config.json`, `dialog.py`, `inventory.py`,
`removal.py`, `rename.py`, `manifest.json`, `LICENSE`, and `NOTICE` are at the
archive root.
The archive should exclude the enclosing
package folder, caches, tests, development files, and local metadata such as
`meta.json`. Retain the file and SHA-256 for publication.
[Anki add-on sharing and manifest format](https://docs.ankiweb.net/addons/sharing)

With the [pinned development environment](DEVELOPMENT.md#set-up-the-test-environment)
active, run the archive import check from the repository root. It loads the
exact archive's contents without the checkout on Python's import path and
compares the loaded add-on version with the manifest.

```sh
python -m tests.archive_check "$build_dir/deck-preset-manager-$release_version.ankiaddon"
```

## Verify installation and upgrades

Use separate disposable Anki data directories for fresh installs and
upgrades. Start Anki with a new data directory using the `-b` startup
option. Desktop profiles within one data directory share installed add-ons.
For each claimed Desktop version, record the result of each applicable check.
To verify the installed version and identity, select Deck Preset Manager
under **Tools → Add-ons**, open **View Files**, and check the folder name
and `__version__` in its `__init__.py`.
[Anki add-on folders](https://docs.ankiweb.net/addons/addon-folders) ·
[Anki startup options](https://docs.ankiweb.net/manual/files#startup-options) ·
[Anki profiles](https://docs.ankiweb.net/manual/profiles)

1. In a fresh data directory, open **Tools → Add-ons → Install from file**,
   select the built `.ankiaddon`, and restart. Confirm the add-on loads and
   **Tools → Deck Preset Manager** opens. Use test decks to verify inventory
   counts including an unused preset and an empty deck, open a deck's native
   **Deck Options**, and check that the inventory reflects an assignment
   change after the options close. In **View → Settings…**, select
   **Nested**, restart Anki, and reopen the inventory to confirm it remembers
   the layout.
2. For a direct-install update, install the previous published archive in a
   second data directory. Set up and record test presets, assignments, and
   deck overrides. Install the candidate over it and restart. Confirm one
   add-on entry and one menu action, the expected installed version, and
   matching collection data. Repeat the inventory and Deck Options checks.
   For the first release, record that there is no previous published version
   and use a [locally copied install](README.md#install-locally) as the
   starting point. Confirm the copied folder with **View Files**, quit Anki,
   and remove that folder as described in the README. Then install the archive
   and check the same outcomes. If a prior release was unavailable for a
   newly supported Desktop version, record why the upgrade was inapplicable
   and complete the fresh-install check.
3. Before publishing, make sure the collection suite, Desktop acceptance,
   and applicable archive checks passed on each advertised version. Resolve
   failures and retest any changed candidate. A source-copy test and a direct
   installation cover the candidate code and archive, while AnkiWeb delivery
   is checked by downloading through the listing after publishing.

## Publish on GitHub

1. Create an annotated tag at the verified commit, for example
   `git tag -a v0.1.0 FULL_COMMIT_SHA -m "Deck Preset Manager 0.1.0"`.
   When publication is authorized, push the approved release commit and tag.
   Confirm the remote tag resolves to the recorded commit.
2. Open **Releases → Draft a new release**, choose the verified tag, and
   attach the exact tested `.ankiaddon`. Include the changes, verified Anki
   Desktop versions, installation or migration steps, and the SHA-256. Direct
   users to the attached asset for installation.
3. Check the draft, then publish. Download the public asset and compare its
   SHA-256 with the release record.
   [GitHub release management](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)

## Publish on AnkiWeb

1. **First release.** Sign in as the owner, select **Upload** from the add-on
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
   entry and one menu action, and that the inventory works. In the upgrade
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
  the GitHub release URL, the AnkiWeb listing URL and ID, and verification
  results from both published channels. Keep the verified archive and
  prior released assets available for recovery.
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
