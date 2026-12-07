# Anki Deck Preset Manager

Deck Preset Manager shows which decks in your current Anki Desktop profile
use each saved preset. A preset is a named set of deck options that multiple
decks can share. Use the add-on to find unused presets, see which decks share
settings, rename used presets from deck names, remove unused presets, and open
Anki's Deck Options for a specific deck.

## Install locally

Deck Preset Manager `0.1.0` targets Anki Desktop `26.09.5`.

1. In Anki, open **Tools → Add-ons**. With no add-on selected, click
   **View Files** to open the add-ons folder.
2. Copy the entire `anki_deck_preset_manager` folder from this repository into
   the add-ons folder. The resulting path should end in
   `addons21/anki_deck_preset_manager/__init__.py`.
3. Restart Anki, open a profile, and choose **Tools → Deck Preset Manager**.

To uninstall, quit Anki, remove the copied `anki_deck_preset_manager` folder,
and reopen Anki. Your presets and deck assignments are stored in your Anki
collection.

## Find presets and their decks

- Use **Search** to find a preset by name or by any part of an assigned deck's
  full path, such as `Languages::French`. A matching deck path brings up the
  preset with its full assignment list and total.
- Clear **Search** to see all saved presets. Click the **Preset** or
  **Decks** column header to sort by name or deck count.
- Select a preset to see every deck directly assigned to it. The **Decks**
  count includes empty ordinary decks and excludes filtered decks. Each deck
  counts toward its own preset, so a parent deck and its subdeck can count
  toward different presets. Unused presets show a count of zero.

## Remove unused presets

In the manager, choose **Tools → Remove Unused Presets…**. The preview lists
eligible presets across the current profile, regardless of your search or
selected row. Eligible presets have no directly assigned ordinary decks.
Anki's built-in Default preset is protected even if renamed or unused. The
menu action is disabled while presets load or when none are eligible.

Uncheck any presets you want to keep, then click **Remove** with the
displayed count. If a checked preset changed while the preview was open,
review the updated list and confirm again. Click **Cancel** to leave the
presets as they are.

When Anki needs to copy older FSRS weights into its newer field, the preview
names the preset it will keep and update. The copy uses the same weights and
preserves review scheduling. If removing the selected presets would require
changing a scheduling setting, the add-on leaves the collection untouched
and explains the error.

Removing presets requires a full sync the next time you sync the profile.
Before syncing, use Anki's **Undo** to restore the whole batch in one step or
**Redo** to remove it again. The removal preserves deck assignments and
other preset settings.

## Rename presets from deck names

In the manager, choose **Tools → Rename Presets from Deck Names…**. The
preview covers used presets in the current profile, regardless of your
search or selected row. Anki's built-in Default preset is protected even if
renamed. Unused presets are omitted.

A source is an ordinary deck directly assigned to the preset with no ancestor
assigned to that same preset. Empty decks can be sources. The preview
suggests the full path when there is one source, such as
`Languages::French`. If the preset has several sources, choose a deck from
the list of full paths.

Edit the proposed names or uncheck rows to skip them. Rows with unchanged
names or no chosen source are skipped automatically. A new name must contain
non-whitespace text and must not match another final name, ignoring case.
Click **Rename** to apply the batch or **Cancel** to discard it. If
the selected presets or their source decks changed, review the refreshed
preview and confirm again.

The rename preserves deck assignments, scheduling, limits, and other preset
settings. If Anki cannot preserve settings or scheduling, it stops before
applying the batch and reports why it stopped. Anki's
**Undo** and **Redo** apply to the whole batch in one step. Renaming does not
require a full sync.

## Choose a deck layout

Open **View → Settings…** in the inventory and choose a **Deck layout**.

- **Nested** is the default. It shows assigned decks in an expanded hierarchy.
  Muted parent rows show where a deck belongs in the hierarchy. Those rows have
  no assignment to the selected preset and are excluded from its count.
- **Flat** shows each deck's full path in a row, such as
  `Languages::French::Vocabulary`.

Hover over a deck name to see its full path. The layout choice applies across
Anki profiles and is remembered when you restart Anki.

## Read the daily limit

**New cards per day** shows the configured limit for each assigned deck and
where it comes from.

- **Preset** is the value inherited from the shared preset.
- **This deck** overrides the preset for that deck.
- **Today only** overrides both for the current Anki study day. At the next
  study day, the saved **This deck** value resumes if there is one. Otherwise,
  the deck uses the **Preset** value.

## Edit in Anki Deck Options

Double-click an assigned deck, or select it and click **Open Deck Options**.
Changing a shared preset setting affects all decks using it. Choosing a
different preset for the selected deck moves that deck to the chosen preset.
A deck-specific limit applies to that deck.

The inventory refreshes when Deck Options closes, when decks or presets are
changed elsewhere in Anki (including undo and redo), and at the start of the
next Anki study day. Open the inventory in another profile to see that
profile's presets and assignments.

## Development

See the [developer guide](DEVELOPMENT.md) for setup and verification.

## License

Anki Deck Preset Manager is licensed under the [GNU Affero General Public
License](LICENSE), version 3 or later (`AGPL-3.0-or-later`).
