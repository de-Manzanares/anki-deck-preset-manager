# Continuous integration guidelines

Integrate small changes frequently and keep checks fast and reproducible.
If required checks fail on `main`, fix or revert the change that broke them
before integrating more work. [Martin Fowler · Continuous Integration](https://martinfowler.com/articles/continuousIntegration.html) ·
[DORA · Continuous integration](https://dora.dev/capabilities/continuous-integration/)

## Required local checks

Run checks from the repository root using the
[developer verification instructions](DEVELOPMENT.md#verify).

| Check | What it covers |
| --- | --- |
| Fast suite | `python -m unittest discover -s tests -v` covers assignments, rate edits and Pause and Resume, removal and rename, deck branch moves, pooled FSRS fit and save, saved source groups, aggregate naming and visualizer URLs, admission history, and forecast simulation, scenarios, and trends. Imports require `aqt` and Qt. The suite runs without launching Desktop. |
| Desktop acceptance | `python -m tests.desktop_check /path/to/new/disposable/base` checks the source add-on in disposable profiles. It covers submenu order and eligibility, the inventory and native Deck Options, preset tools, aggregate drafts and saved source groups, New Card Timeline, the New Cards Admitted table and chart, and Predicted Daily Load. Use a new directory path and install the [Xvfb dependencies](DEVELOPMENT.md#set-up-the-test-environment). See the [developer guide](DEVELOPMENT.md#verify) for the exercised behavior. |

Before integrating software changes, run the fast suite on the Anki version
pinned in the [developer guide](DEVELOPMENT.md#set-up-the-test-environment)
and record the Python, Anki, and Qt versions. Desktop `26.09.5` corresponds
to Python package version `26.9.5` for `anki` and `aqt`. Also run Desktop
acceptance on the pinned release for changes that affect add-on loading,
UI, hooks, profile handling, native Deck Options, preset tools, new-card
rate workflows, or the timeline, admission report, or forecast.
[Anki · Desktop 26.09.5](https://github.com/ankitects/anki/releases/tag/26.09.5) ·
[PyPI · anki 26.9.5](https://pypi.org/project/anki/26.9.5/) ·
[PyPI · aqt 26.9.5](https://pypi.org/project/aqt/26.9.5/)

For documentation-only changes, choose checks appropriate to the edit, such
as checking claims against source or release records, validating relative
links and anchors, and rendering changed Markdown. Record
required results against the exact candidate under the
[repository verification workflow](AGENTS.md#implement-and-verify). A failed
or unrun required check blocks integration, including a local fast-forward.
Resolve reproducible failures and rerun checks affected by environment
failures. Follow the [testing standards](coding-best-practices-for-agents.md#testing)
to choose checks for additional behaviors.
[Anki Add-on Guide · The anki module](https://docs.ankiweb.net/addons/the-anki-module)

## Latest stable Anki

For an advisory compatibility check, find the latest published stable release
in Anki's releases or the GitHub latest-release API. Install the corresponding
Python packages with Qt and run the collection suite. Record the exact commit,
upstream tag, and installed Python, Anki, and Qt versions. A pass covers the
asserted collection behavior in that environment.
[Anki · Latest release](https://github.com/ankitects/anki/releases/latest) ·
[GitHub REST API · Get the latest release](https://docs.github.com/en/rest/releases/releases#get-the-latest-release) ·
[PyPI · aqt](https://pypi.org/project/aqt/)

Report failures in the advisory result and distinguish release discovery and
dependency setup failures from import and test failures after setup. If
dependencies are unavailable, record the result as unverified and retry when
they are available. Investigate reproducible regressions against the pinned
baseline and track follow-up work. Integration depends on the required checks
in [Required local checks](#required-local-checks).

When evaluating a new stable release for support, run Desktop acceptance on
that exact release. Update the version assertion in the
[Desktop harness](tests/_desktop_check.py) in the verification workspace for
the candidate run and record the tested version. Investigate harness or add-on
failures before declaring support. Update the documented support baseline once
collection and Desktop checks pass on the candidate release.

## GitHub Actions

Both workflows run `python -m unittest discover -s tests -v` and log the
checked-out commit and installed Python, Anki, aqt, and Qt versions.

- [**Pinned Anki fast suite**](.github/workflows/anki-fast-suite.yml) runs on
  pull requests targeting `main` when opened, synchronized, reopened, or edited,
  and on every push to `main`. It installs `anki==26.9.5` and `aqt[qt]==26.9.5`.
  Configure any required status check
  so its suite actually runs. GitHub can accept skipped or neutral statuses
  for branch protection.
- [**Latest stable Anki**](.github/workflows/anki-latest-stable.yml) runs
  weekly on the default branch and is available by manual dispatch. It logs
  the upstream release tag and installs the corresponding Anki packages
  with Qt. Release discovery, dependency setup, and the fast suite have
  separate steps so failures are visible. Keep this workflow advisory.

Before integrating into `main`, run the applicable
[local checks](#required-local-checks) on the exact candidate. Neither
workflow runs Desktop acceptance.

[GitHub Actions · Workflow events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows) ·
[GitHub · Required status checks](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches#require-status-checks-before-merging)

## Release packages

Follow the [release checklist](RELEASE-GUIDELINES.md) to prepare and
publish an add-on release.

Build the archive from the exact release candidate and check its contents,
layout, manifest, and version. Use [build_addon.py](build_addon.py) from a clean Git checkout to check the
committed runtime list and tracked Python caches. Run the [focused hygiene
checks](DEVELOPMENT.md#verify) on first-party code. The add-on files, `manifest.json`, `LICENSE`,
and `NOTICE` go at the archive root. Run the
[isolated archive import check](RELEASE-GUIDELINES.md#build-the-archive)
to confirm it loads without the source checkout.
[Anki Add-on Guide · Sharing add-ons](https://docs.ankiweb.net/addons/sharing)

Use Anki's installer to verify the exact archive in a fresh disposable data
directory on each Desktop version claimed for the release. Check upgrades
where applicable and exercise the key workflow through the installed copy.
Record the archive and versions tested. If a required check fails or cannot
run, hold publication until the candidate passes. Publish the exact verified
archive on each selected package channel.
[Installation and upgrade checks](RELEASE-GUIDELINES.md#verify-installation-and-upgrades)
