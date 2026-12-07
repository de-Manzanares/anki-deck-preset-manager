# Anki Deck Preset Manager

Deck Preset Manager shows which ordinary decks directly use each saved preset
in the current Anki Desktop collection. It includes unused presets and counts
empty decks.

## Install locally

Deck Preset Manager `0.1.0` is the first usable add-on version. It targets
Anki Desktop `26.09.5`, which is versioned separately. The add-on version is
defined in [`anki_deck_preset_manager/__init__.py`](anki_deck_preset_manager/__init__.py).

1. In Anki, open **Tools → Add-ons → View Files** to find the add-ons folder.
2. Copy the entire `anki_deck_preset_manager` folder from this checkout into
   that folder. The resulting path should end in
   `addons21/anki_deck_preset_manager/__init__.py`.
3. Restart Anki, open a profile, and choose **Tools → Deck Preset Manager**.

To uninstall, remove the copied folder and restart Anki. Presets and deck
assignments live in Anki's collection.

## Use the inventory

- Search by preset name or full deck path. Use **Usage** to show all, used, or
  unused presets. Click **Preset** or **Decks** to sort the inventory.
- In **View → Settings…**, choose **Flat** (the default) to show full deck paths or
  **Nested** to show an expanded deck hierarchy. Muted ancestors provide
  context. Hover over a deck to see its full path. The layout is shared across
  Anki profiles and remembered when Anki restarts.
- Select a preset to see its assigned decks and configured new-card limits.
  **Preset** is inherited from the shared preset. **This deck** is saved on that
  deck. **Today only** takes precedence until Anki's next study day, when the
  deck's saved override or preset limit resumes.
- Double-click an assigned deck, or select it and click **Open Deck Options**,
  to edit it in Anki. Saving a shared preset setting affects all decks using
  that preset. Changing the preset for a deck moves its assignment. Review the
  options in Anki before saving. The inventory refreshes when Deck Options closes.
- The open inventory also refreshes after deck and preset changes made
  elsewhere in Anki, including undo and redo.

## Verify

From the repository root, use a Python environment with the Anki Desktop
26.09.5 packages and Qt available for the pinned checks. To reproduce the
26.09.4 compatibility check, run both commands again in a separate Python
environment with the matching Anki packages and Qt.

- Temporary-collection tests `python -m unittest discover -s tests -v`
- Desktop acceptance check `python -m tests.desktop_check /path/to/new/disposable/base`

Choose a base directory path that does not exist for each desktop run. The
check copies the add-on into that base and creates two test profiles. It covers both the
day-change notification and the fallback timer. To run just the fallback
timer, use
`python -m tests.desktop_check /path/to/new/disposable/base rollover_timer`.

See the [CI guidelines](CI-GUIDELINES.md#required-local-checks) for when each
check is required and how to record the results.

## License

Anki Deck Preset Manager is licensed under the [GNU Affero General Public
License](LICENSE), version 3 or later (`AGPL-3.0-or-later`).
