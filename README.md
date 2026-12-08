# Anki Deck Preset Manager

Deck Preset Manager shows which decks in your current Anki Desktop profile
use each saved preset. A preset is a named set of deck options that multiple
decks can share. Use the add-on to find unused presets, see which decks share
settings, rename used presets from deck names, remove unused presets, and open
Anki's Deck Options for a specific deck.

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

## Predicted Daily Load

The development checkout includes **Tools → Predicted Daily Load…** in the
manager. Use the **1 month**, **3 months**, **6 months**, and **9 months**
radio buttons to show 31, 90, 180, or 270 study days, including today.
The chart defaults to **1 month**. Enable FSRS in Anki’s Deck Options to use the chart. You can
edit new-card rates with either scheduler.
[Copy the add-on folder](#copy-the-add-on-folder)

The chart uses Anki’s Future Due bars to show distinct cards per day from
the whole collection. The base projects workload from previously studied
cards starting on their actual due dates. It uses Py-FSRS to project returns
from the card’s memory state and the effective settings of its deck. Colored tips show first
introductions and follow-ups from the what-if scenario. Bars represent one
study day at 1 and 3 months, two at 6 months, and five at 9 months. A grouped
bar averages its daily counts. Hover over a bar for its dates and counts, or
focus the chart and use the left and right arrow keys to move between bars.

Straight trend lines fit the baseline and total cards per day across the
selected range. The fits use every study day, including days with zero cards.
The legend shows each slope in cards/day per week. For example, +2.0 means
the fitted daily load increases by two cards each week. One line and slope
represent both trends when they coincide.

For a what-if scenario, choose a top-level deck under **Introduce new cards
from** and set **Introductions per day**. That daily rate applies to the
combined pool of unseen cards from the deck and its ordinary subdecks.
Check **All top-level decks** to share that daily rate across the collection.
Top-level decks with eligible cards take turns in the source list’s order,
continuing over study days and skipping decks that run out. Each deck’s turn
can draw from the deck or its ordinary subdecks. Uncheck the box to restore
the individual source.
Each card uses its own preset parameters and learning steps, plus its deck’s
desired-retention override if set. The forecast draws **Good** with
probability equal to that retention target and **Again** otherwise.
With the box unchecked, **None** shows the baseline. A rate of zero shows
the baseline in either mode. Each time you open the chart, the box starts
unchecked and the scenario rate starts at zero. Changing the scenario leaves
saved rates, card scheduling, and review history intact.

The chart is an estimate. Py-FSRS projects intervals without Anki’s native
fuzz, load balancing, or daily limits. Cards whose memory state cannot be
recovered contribute their first scheduled event only.

## Edit new-card rates

In the manager, choose **Tools → Edit New-Card Rates…** to change a shared
preset rate, set a **This deck** override for one or more decks, or clear
overrides so those decks inherit their presets. **Review rate change…**
shows each affected deck’s current and proposed rates, including any active
**Today only** setting. Select **Apply Rates** to save. If the rates or
assignments changed, check the latest preview before confirming again.

Each successful save is one step in Anki’s **Undo**. Canceling a review leaves
your saved rates alone. If an unexpected native write error interrupts a
batch, the rates roll back. Anki may show an inert step for the failed
attempt or clear earlier **Undo** and **Redo** history.

## Development

See the [developer guide](DEVELOPMENT.md) for setup and verification.

## License

Anki Deck Preset Manager is licensed under the [GNU Affero General Public
License](LICENSE), version 3 or later (`AGPL-3.0-or-later`).
