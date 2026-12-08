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

The chart uses Anki’s Future Due bars to show distinct cards per day
across ordinary decks. Each bar shows previously studied cards, first
introductions, and follow-ups studied under the selected scenario. Due
cards that exceed a daily limit or are buried wait for another study
day. Bars represent one study day at 1 and 3 months, two at 6 months,
and five at 9 months. Grouped bars show daily averages. Hover over a bar
for dates and counts, or focus the chart and use the arrow keys.

The **No-new trend** fits a separate projection with zero introductions.
The **Scenario total trend** fits the total height of the bars. Both use
every study day, including zero-count days. The legend shows slopes in
cards/day per week. The tooltip also shows the projected workload
without new cards for that date or group of dates. The no-new projection
can differ from the previously studied segment when introductions and
their follow-ups change which cards fit in the scenario.

Choose a top-level deck under **Introduce new cards from** and set
**Introductions per day** to give that deck and its ordinary subdecks a
shared maximum. Today’s study and active **Today only** cap can reduce
that maximum. Subdeck limits, review capacity, and sibling burying also
apply. Check **Include other decks at saved rates** to introduce cards
from the other top-level decks and their subdecks at their saved rates.
With **None** selected, the checkbox includes every ordinary top-level
deck at its saved rates. The chart still projects scheduled study across
all ordinary decks when the box is off. The box starts unchecked and the
rate starts at zero each time the chart opens.

The forecast assumes one study session per top-level deck per day in
Anki’s deck order and uses Py-FSRS with
each card’s owning deck settings. It draws **Good** with probability
equal to the deck’s desired retention and **Again** otherwise. The estimate
uses projected intervals without Anki’s fuzz or load balancing and can
vary with study order, timing, and recall. Cards without usable memory data
contribute their first eligible answer only. Forecasting leaves saved
rates, card scheduling, and review history intact.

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
