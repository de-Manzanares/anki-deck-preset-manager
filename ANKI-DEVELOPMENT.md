# Anki development reference

## Deck options and profiles

Anki groups shared deck options into presets. Editing a preset changes the options for every deck using it. A deck can use a different preset from its parent, and daily limits can be set for the preset, for a particular deck, or for that deck for today. The selected deck also affects study order and session limits when studying subdecks. Consult the manual when deciding which setting or study context a feature affects. [Anki Manual · Deck Options](https://docs.ankiweb.net/manual/deck-options)

For this add-on, make the scope of each change visible and verify shared preset edits, deck assignments, and deck-specific overrides separately. For example, test a shared edit with two decks using the same preset and a one-deck assignment with another deck left on the original preset. Check the relevant Anki behavior when the operation has wider effects. The manual documents that deleting a preset makes the next sync one-way and that opting into FSRS rescheduling can change existing due dates. [Deck Options · Presets](https://docs.ankiweb.net/manual/deck-options#presets), [Deck Options · Reschedule Cards on Change](https://docs.ankiweb.net/manual/deck-options#reschedule-cards-on-change)

Each Anki profile has its own collection and program settings. Installed add-ons are shared across profiles. Scope lookups of deck and preset IDs to the active collection and refresh any collection-specific state when the profile changes. Consult the profiles manual when deciding where state belongs or checking behavior across profiles. [Anki Manual · Profiles](https://docs.ankiweb.net/manual/profiles)

## Collection access and deck-config writes

Register UI actions and hooks at initialization. Access `mw.col` only once a collection is open, such as in the action that needs it. Use Anki's collection and deck APIs for writes so Anki can validate data and track changes for sync. Leave database tables, sync metadata, and undo bookkeeping to Anki. Consult the add-on guide for the package entry point and collection methods. [A Basic Add-on](https://docs.ankiweb.net/addons/a-basic-addon), [The anki Module](https://docs.ankiweb.net/addons/the-anki-module)

For a change to an existing preset, start from the data returned by the running Anki version. Keep its ID and preserve fields outside the intended change, including settings this add-on does not expose. Use native creation or cloning when a separate preset is needed. Consult the Python deck manager for lookup and mutation behavior, and the schema for the fields and scope of the native Deck Options request. Upstream `main` currently includes the target deck, a list of presets whose last entry is selected, removals, deck-specific limits, and wider options in that request. These source files describe the current implementation. Verify the actual behavior and API signatures in the release being tested. [Anki source · Python deck manager](https://github.com/ankitects/anki/blob/main/pylib/anki/decks.py), [Anki source · Deck configuration schema](https://github.com/ankitects/anki/blob/main/proto/anki/deck_config.proto)

## Hooks and background operations

Use documented hooks and filters to connect add-on behavior to Anki. Consult the hook guide for callback signatures and registration. When extending the Deck Options UI, consult the official example for `deck_options_did_load`. The demo uses HTML and JavaScript inside the dialog. Treat its DOM selectors and dialog internals as version-sensitive implementation details. [Hooks & Filters](https://docs.ankiweb.net/addons/hooks-and-filters), [Official Deck Options HTML/JS demo](https://github.com/ankitects/anki-addons/tree/main/demos/deckoptions_raw_html)

Gather UI inputs and update Qt on the main thread. Use `QueryOp` for long-running read-only or non-undoable work and `CollectionOp` for undoable collection changes. Anki serializes collection operations by default. Prefer a native operation wrapper when it matches the intended mutation. Consult the background guide for callbacks and the current desktop deck operations for wrappers and their arguments, including `update_deck_configs`. [Background Operations](https://docs.ankiweb.net/addons/background-ops), [Anki source · Desktop deck operation wrappers](https://github.com/ankitects/anki/blob/main/qt/aqt/operations/deck.py)

## Native Stats chart integration

Predicted Daily Load hosts the bundled Stats page in its own Anki Stats webview. A
page-scoped script supplies a synthetic Future Due protobuf response, isolates
the native chart, and shades each workload category within the native bars
using the projected counts for the selected presets and the rest of the
collection. It keeps one page mounted while the controls change.
The adapter does not edit installed resources or persist
graph preferences. Verify the response fields, native daily bin binding,
interactions, the visible chart heading, and ordinary Stats isolation on the pinned
release when upgrading Anki.

New Cards Admitted uses the same native histogram and a synthetic response
built from its read-only collection snapshot. The adapter relabels each bar
with the historical study date or date range it represents and uses the native
cumulative line and right-hand count axis. Verify the oldest and newest bars,
dates with zero admissions, grouped counts, the running total, and the absence
of forecast elements on the pinned release. A period with zero admissions uses
Anki’s empty presentation with zero-height bars.
[Anki 26.09.5 Future Due component](https://github.com/ankitects/anki/blob/c2d0ab093763cc00321732deca7725adb645b832/ts/routes/graphs/FutureDue.svelte) ·
[Anki 26.09.5 histogram renderer](https://github.com/ankitects/anki/blob/c2d0ab093763cc00321732deca7725adb645b832/ts/routes/graphs/histogram-graph.ts)

## Add-on settings and release checks

Use add-on configuration for preferences about the add-on itself. Keep native preset data and assignments in the collection. Consult the configuration guide for `config.json` defaults, `getConfig()` and `writeConfig()`, and the `user_files` directory when files need to survive upgrades. For any preference meant to follow a profile, define its scope explicitly because the add-on installation is shared. [Add-on Config](https://docs.ankiweb.net/addons/addon-config), [Anki Manual · Profiles](https://docs.ankiweb.net/manual/profiles)

Use the editor guide to set up type information for the Anki version under development. The Python library can open a collection outside the desktop app, so use a temporary collection for data-layer checks where practical. Exercise UI hooks and end-to-end behavior in the corresponding desktop release using a separate test profile. [Editor Setup](https://docs.ankiweb.net/addons/editor-setup), [The anki Module](https://docs.ankiweb.net/addons/the-anki-module), [Anki Manual · Profiles](https://docs.ankiweb.net/manual/profiles)

Consult the sharing guide when preparing a `.ankiaddon` package or checking archive layout and manifest requirements for the distribution channel. [Sharing Add-ons](https://docs.ankiweb.net/addons/sharing)
