# Anki Deck Preset Manager

Deck Preset Manager shows which decks in your current Anki Desktop profile
use each saved preset. A preset is a named set of deck options that multiple
decks can share. Use the add-on to find unused presets, see which decks share
settings, rename and remove presets, move a deck branch to the top level,
and open Anki's Deck Options for a specific deck.

## Install locally

Deck Preset Manager `0.1.0` was verified on Anki Desktop `26.09.5`,
including installation from a locally built archive. The GitHub release
provides the tagged source. [Deck Preset Manager v0.1.0](https://github.com/de-Manzanares/anki-deck-preset-manager/releases/tag/v0.1.0)

### Copy the add-on folder

1. In Anki, open **Tools → Add-ons**. With no add-on selected, click
   **View Files** to open the add-ons folder.
2. Copy the entire `anki_deck_preset_manager` folder from this repository into
   the add-ons folder. The resulting path should end in
   `addons21/anki_deck_preset_manager/__init__.py`.
3. Restart Anki, open a profile, and choose **Tools → Deck Preset Manager**.

To uninstall, quit Anki, remove the copied `anki_deck_preset_manager` folder,
and reopen Anki. Your presets and deck assignments are stored in your Anki
collection.

### Install a locally built archive

Check out the `v0.1.0` tag in Git and follow the archive build instructions
in that checkout's `RELEASE-GUIDELINES.md`.
If you already copied the source folder into Anki, remove that copy while
Anki is closed before installing the archive. In Anki, open
**Tools → Add-ons → Install from file...**, select the built `.ankiaddon`,
and restart. Open a profile and choose **Tools → Deck Preset Manager**.

## Find presets and their decks

- Use **Search** to find a preset by name or by any part of an assigned deck's
  full path, such as `Languages::French`. Search ignores case and leading or
  trailing spaces. A match shows the full assignment list and total.
- Clear **Search** to see all saved presets. The inventory opens in name
  order. Click the **Preset** or **Decks** header to sort by name or deck count,
  and click the same header again to reverse the order. Sort by **Decks** in
  ascending order to bring unused presets to the top.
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
displayed count. If a checked preset was renamed, deleted, or assigned to
an ordinary deck, or if the disclosed FSRS copy changed, review the updated
preview and confirm again. Click **Cancel** to leave the presets as they are.

When Anki needs to copy older FSRS weights into its newer field, the preview
names the preset it will keep and update. The copy uses the same weights and
preserves review scheduling. If removing the selected presets would require
changing a scheduling setting, the add-on leaves the collection untouched
and explains the error.

Removing presets requires a full sync the next time you sync the profile.
Before syncing, use Anki's **Undo** to restore the whole batch in one step
and reverse any disclosed weight copy. Use **Redo** to reapply the operation.
The removal preserves deck assignments and other preset settings.

## Rename presets from deck names

To use this feature, install the development checkout by copying its add-on
folder. [Copy the add-on folder](#copy-the-add-on-folder)

In the manager, choose **Tools → Rename Presets from Deck Names…**. The
preview covers used presets in the current profile, regardless of your
search or selected row. Anki's built-in Default preset is protected even if
renamed. Unused presets are omitted.

A source is an ordinary deck directly assigned to the preset with no ancestor
assigned to that same preset. Empty decks can be sources. The preview
suggests the full path when there is one source, such as
`Languages::French`. If the preset has several sources, choose a deck from
the list of full paths. A preset is omitted if its current name already
matches any of its source paths exactly, including case. Omitted preset
names still count when checking proposed names for conflicts.

Edit the proposed names or uncheck rows to skip them. Rows with unchanged
names or no chosen source are skipped automatically. A new name must contain
non-whitespace text and must not match another final name, ignoring case.
Click **Rename** to apply the batch or **Cancel** to discard it. If
the selected presets or their source decks changed, review the refreshed
preview and confirm again. If no presets remain eligible, the manager reports
that in its main window.

The rename preserves deck assignments, scheduling, limits, and other preset
settings. If Anki cannot preserve settings or scheduling, it stops before
applying the batch and reports why it stopped. Anki's
**Undo** and **Redo** apply to the whole batch in one step. Renaming does not
require a full sync.

## Move a deck branch to the top level

Select a nested deck and click **Move to Top Level…** beside **Open Deck
Options**, or right-click the deck row and choose the same action. Both
layouts support the action. In Nested, you can also move an ordinary deck
shown as a muted ancestor. [Copy the development add-on folder](#copy-the-add-on-folder)

The preview shows every deck's current and proposed path and identifies
subdecks that will switch from a different preset. The new top-level deck
and preset both start with the selected deck's short name. Edit either
name to resolve a conflict before confirming. If the move details change
while the preview is open, review the refreshed details and confirm again.
Move any filtered deck out of the branch first so all decks that move can
use the new preset.

Anki clones the selected deck's preset, fits FSRS using the branch's review
history, and assigns the fitted preset to the entire branch. FSRS must be
enabled, and the branch needs usable review history. The move preserves
card and deck IDs, review history, existing due dates and intervals, and
deck-specific limits. The fitted settings apply to future reviews. Decks
outside the branch keep their presets. Cancel closes the preview without
changing the collection.

Anki's **Undo** and **Redo** apply to the complete move in one step. The
move and new preset use Anki's regular incremental sync.

## Choose a deck layout

Open **View → Settings…** in the inventory and choose a **Deck layout**.

- **Nested** is the default. It shows assigned decks in an expanded hierarchy.
  Muted parent rows show where a deck belongs in the hierarchy. Only assigned
  rows contribute to the count, show daily limits, and open Deck Options.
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

See **Maximum reviews/day** in Anki's Deck Options.

## Edit in Anki Deck Options

Double-click an assigned deck, or select it and click **Open Deck Options**.
Changing a shared preset setting affects all decks using it. Choosing a
different preset for the selected deck moves that deck to the chosen preset.
A deck-specific limit applies to that deck.

The inventory refreshes when its Deck Options dialog closes, when Anki
reports changes to decks or presets (including undo and redo), and at the
start of the next Anki study day. The inventory closes when you close your
profile. Reopen it in another profile to see that profile's presets and
assignments.

## Development

See the [developer guide](DEVELOPMENT.md) for setup and verification.

## License

Anki Deck Preset Manager is licensed under the [GNU Affero General Public
License](LICENSE), version 3 or later (`AGPL-3.0-or-later`).
