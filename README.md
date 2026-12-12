# Anki Deck Preset Manager

Deck Preset Manager shows which decks in your current Anki Desktop profile
use each saved preset. A preset is a named set of deck options that multiple
decks can share. Use the add-on to find unused presets, see which decks share
settings, remove unused presets, and open Anki's Deck Options for a specific
deck. The `v2` development branch adds bulk renaming, deck branch
moves, new-card rate editing and Pause and Resume, and pooled FSRS fitting.
It also adds reports for remaining new cards, past admissions, and projected
study workload. See the [unreleased changes](RELEASE-GUIDELINES.md#unreleased-changes).

## Install locally

**Development.** Use the local checkout of the `v2` branch. Run
`git worktree list` to find it if it is already checked out. If the branch
exists locally and has no checkout, run `git switch v2` from the
repository root. The pinned development target is Anki Desktop `26.09.5`.
[Development commands](#use-the-deck-preset-manager-menu)

**Released version.** The last release is `v0.1.0`. To install it, use the
tagged source or check out the tag with `git switch --detach v0.1.0`. That
release was verified on Anki Desktop `26.09.5`, including installation from
a locally built archive.
[Deck Preset Manager v0.1.0](https://github.com/de-Manzanares/anki-deck-preset-manager/releases/tag/v0.1.0)

### Copy the add-on folder

1. In Anki, open **Tools → Add-ons**. With no add-on selected, click
   **View Files** to open the add-ons folder.
2. Quit Anki. If you already installed Deck Preset Manager, move the old
   add-on folder out of `addons21` before copying the new one.
3. Copy the entire `anki_deck_preset_manager` folder from your chosen
   checkout into the add-ons folder. The resulting path should end in
   `addons21/anki_deck_preset_manager/__init__.py`.
4. Restart Anki and open a profile. On the development branch, choose
   **Tools → Deck Preset Manager → Preset Browser**. In v0.1.0, choose
   **Tools → Deck Preset Manager**.

To uninstall, quit Anki, remove the copied `anki_deck_preset_manager` folder,
and reopen Anki. Your presets and deck assignments are stored in your Anki
collection.

### Install a locally built archive

Run the archive recipe from the root of the checkout you want to install.
For development, use the [recipe on the `v2` branch](RELEASE-GUIDELINES.md#build-the-archive).
For the release, check out the `v0.1.0` tag and use that checkout's
`RELEASE-GUIDELINES.md`. The development branch currently reports
`__version__ = "0.1.0"`, so identify your development build by its source
commit as well as its version.

If you already copied the source folder into Anki, remove that copy while
Anki is closed before installing the archive. In Anki, open
**Tools → Add-ons → Install from file...**, select the built `.ankiaddon`,
and restart. Open a profile and use the menu path for your version above.

## Use the Deck Preset Manager menu

The development branch adds a submenu under **Tools → Deck Preset Manager**.
The commands appear in this order.

1. [Pause All New Cards](#pause-and-resume-new-cards)
2. [Remove Unused Presets](#remove-unused-presets)
3. [Rename Presets from Deck Names](#rename-presets-from-deck-names)
4. [Resume All New Cards](#pause-and-resume-new-cards)

The submenu then lists these windows.

1. [Create Aggregate Preset](#create-an-aggregate-preset)
2. [New Card Timeline](#new-card-timeline)
3. [New Cards Admitted](#new-cards-admitted)
4. [Predicted Daily Load](#predicted-daily-load)
5. [Preset Browser](#find-presets-and-their-decks)

Each command opens directly from Anki. The other windows stay open when
you close **Preset Browser**. Switching profiles closes windows tied to the
previous collection.

## Find presets and their decks

Open **Preset Browser** from the development submenu. In `v0.1.0`, choose
**Tools → Deck Preset Manager**. Change the deck layout under
**View → Settings…**.

- Use **Search** to find a preset by name or by any part of an assigned deck's
  full path, such as `Languages::French`. Search ignores case and leading or
  trailing spaces. A match shows the full assignment list and total.
- Clear **Search** to see all saved presets. The inventory opens in name
  order. Click **Preset**, **Decks**, or **Cards** to sort by name, deck count,
  or card count. Click the same header again to reverse the order. Counts sort
  numerically, with ties in ascending preset name order (ignoring case), then
  by preset ID. Sort by **Decks** in ascending order to bring unused presets
  to the top.
- Select a preset to see every deck directly assigned to it. The **Decks**
  count includes empty ordinary decks and excludes filtered decks. Each deck
  counts toward its own preset, so a parent deck and its subdeck can count
  toward different presets. Unused presets show a count of zero.
- **Cards** counts each card under the preset currently assigned to its home
  deck, including siblings, suspended and buried cards, and cards temporarily in a
  filtered deck. Cards with a missing or filtered home deck, or a home deck whose
  preset is unavailable, are excluded. Presets with no cards show zero.

<a id="preview-preset-sources"></a>

## Create an aggregate preset

Choose **Tools → Deck Preset Manager → Create Aggregate Preset** in Anki and
check the presets you want to use in the left pane. **Search** filters by
preset name, ignoring case and surrounding whitespace. **Select all** checks
the visible presets, and **Deselect all** clears their checks. Both apply to
every listed preset when the search is empty. Presets hidden by the filter
keep their check state.

Above the divider, use **Manage saved groups → Save as new group…** to name
the current checks, including checked presets hidden by search. **Saved groups**
restores those checks and clears search. You can make one-off edits and load
the same group again to restore its saved choices. **Update group** replaces
its membership with the current checks. The menu also lets you rename or
delete a group.

Groups are stored locally in the current Anki profile. A renamed preset
stays in its groups. If a preset goes missing, the dialog shows its last
known name and checks the remaining members. Check any replacements you want
to include and use **Update group** to save the revised selection.

**Contributing decks** on the right lists the full paths of the ordinary decks
directly assigned to the checked presets. Filtered decks and decks assigned to
other presets are excluded. Drag the divider to adjust the pane widths.
Loading a group refreshes the list from current assignments. If the checked
presets or contributing decks change, fit again before saving.

Click **Fit FSRS** to have Anki fit its default FSRS settings using eligible
reviews from the contributing decks. Review the resulting parameters alongside
the deck paths. The preview tells you if Anki retained its defaults.
Click **Visualize FSRS Schedule** to open the FSRS visualizer in your browser
with the current draft's parameters and desired retention.
Choose the output preset name and destination for the current run and click
**Save Preset**. **Leave unassigned** is the default.
To assign the preset immediately, choose one ordinary **Target deck** outside
the contributing decks. The suggested name is the deck's full path, with
the first available suffix such as `(new)` or `(new 2)` if a preset already
uses that name. You can enter your own name or clear it to restore the
suggestion. If the suggested name is taken before you save, review the updated
suggestion and click **Save Preset** again. The deck receives a copy of its current
preset with only the name and FSRS weights changed. Its optimization search,
deck-specific overrides, and existing review due dates are preserved. If the
target changes before saving, choose a target again.

To use a new target, choose **Create new deck…** and enter a name or a path
such as `Courses::Physics`. The preset name follows the full deck path as
Anki will save it until you enter your own name. Clear your custom name to
follow the path again. **Save Preset** creates the deck, any missing parents,
and the fitted preset. Only the new target deck uses the new preset.
One Undo or Redo covers the creations and assignment together.
Subsequent optimization uses Anki's normal scope for decks assigned to the
preset.

## Remove unused presets

On the development branch, choose
**Tools → Deck Preset Manager → Remove Unused Presets** in Anki. In v0.1.0,
open the manager and choose **Tools → Remove Unused Presets…** there.
The preview lists eligible presets across the current profile, regardless
of your search or selected row. Eligible presets have no directly assigned
ordinary decks. Anki's built-in Default preset is protected even if renamed
or unused. The development command is disabled when there are no unused presets.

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

On the `v2` development branch, choose
**Tools → Deck Preset Manager → Rename Presets from Deck Names** in Anki.
The preview covers used presets in the current profile, regardless of your search or
selected row. Anki's built-in Default preset is protected even if renamed.
Unused presets are omitted. The command is disabled when no presets are eligible.
[Install the development version](#install-locally)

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
preview and confirm again. If no presets remain eligible, Anki shows a
message.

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
name to resolve a conflict before confirming. Choose a new preset name
without double quotes or backslashes so Anki's default optimizer can find
it. If the move details change while the preview is open, review the
refreshed details and confirm again.
Move any filtered deck out of the branch first so all decks that move can
use the new preset.

Anki clones the selected deck's preset, fits FSRS, and assigns the new
preset to the entire branch. The fit uses the review history of unsuspended
branch cards, including branch cards temporarily in filtered decks. The new
preset uses Anki's default optimizer search. The source preset keeps its
settings, including any custom optimizer search. The result reports whether
FSRS saved new weights or retained the current ones. FSRS must be enabled,
and the branch needs usable review history. The move preserves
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

## Edit a deck’s new-card limit

On the `v2` development branch, double-click **New cards per day** for
an assigned deck in either layout, or select the deck and press **F2**.
Choose **Preset**, **This deck**, or **Today only** to see that scope’s saved
value. A **Preset** edit shows the decks using it. Existing deck and
Today-only overrides keep their precedence. Enter a whole number from 0 to
9,999, or leave either override blank to clear it. Click **Save** or press
**Enter** to save the selected scope. Use **Cancel** or **Esc** to dismiss the
editor. A **Today only** limit expires when Anki’s next study day begins.
Anki’s **Undo** restores the previous value. [Install the development version](#install-locally)

<a id="set-new-cards-to-zero-for-the-profile"></a>
<a id="pause-all-new-cards"></a>

## Pause and resume new cards

Choose **Tools → Deck Preset Manager → Pause All New Cards** and review the
shared preset rates, including Default and unused presets, and the ordinary
decks with saved **This deck** or active **Today only** overrides. Confirm to
set the shared rates to zero and clear those overrides. The collection saves
only the values that Pause changed, including any explicit zero overrides.
The saved values survive across Anki restarts and sync with the collection.

If there are no rates to change, the Pause preview explains that.
Choose **Resume All New Cards** when a pause is saved to compare the current
and saved values.
Resume restores the captured settings on the original presets and decks
even if you renamed, moved, or reassigned them. Later edits to captured
rates are replaced with the saved values. Settings outside the pause, along
with new presets and decks, keep their current values. The preview marks
removed presets and decks, filtered decks, and **Today only** overrides from
a previous study day as skipped. Confirmation ends the pause even if all
the saved rates are skipped. If either preview changes, review it and
confirm again. Each action is one native **Undo** or **Redo** step.

## Edit in Anki Deck Options

Double-click an assigned deck’s name, or select it and click **Open Deck Options**.
Changing a shared preset setting affects all decks using it. Choosing a
different preset for the selected deck moves that deck to the chosen preset.
A deck-specific limit applies to that deck.

The inventory refreshes when its Deck Options dialog closes, when Anki
reports changes to decks or presets (including undo and redo), and at the
start of the next Anki study day. The inventory closes when you close your
profile. Reopen it in another profile to see that profile's presets and
assignments.

## New Card Timeline

Choose **Tools → Deck Preset Manager → New Card Timeline** in Anki. Enable FSRS
in Anki's Deck Options to use the timeline. The table lists ordinary decks
with eligible new cards, their remaining counts, their saved daily rates,
and the study days needed to introduce those cards. Each row uses the full
deck path and counts only cards owned by that deck. The count includes
cards reset to New, even when you keep their repetition counts, and buried
new cards. It excludes suspended cards and cards in filtered decks.
Choose the menu command again to refresh the open window without losing
your sort order.

The daily rate uses the **This deck** limit when set and otherwise uses the
**Preset** limit. Hover over the rate when today's remaining allowance differs
from that rate. The estimate starts with today's allowance, including any
active **Today only** limit and introductions already made today. If more
cards remain and the saved daily rate is zero, the row shows **Paused**.

Click a column heading to sort by it. Click it again to change direction.
In descending **Days to introduce** order, ties show the deck with more
remaining cards first, and **Paused** decks appear last. The timeline keeps
its sort when Anki's collection or study day changes. Predicted Daily Load's
what-if controls have no effect on the timeline. Use the window controls to
resize, maximize, or restore the timeline.

The estimate assumes daily study at the listed pace. Shared parent limits,
review limits, and sibling burying can delay introductions.

## New Cards Admitted

Choose **Tools → Deck Preset Manager → New Cards Admitted** in Anki. The report
counts each graded answer that moves a card from New into Learning or Review
in the active profile. If you reset a card to New and study it again, it counts
again on the day you grade it, even if you kept its repetition count. Both
admissions count if they fall in the same period. A reset alone, subsequent
learning or review answers, preview-only study, and manually setting due dates
do not add to the count. The report works with FSRS on or off.

Use the period radio buttons above the chart to choose **1 month** (the default),
**3 months**, **6 months**, **9 months**, or **12 months**. The period begins on
the same day of the month that many calendar months earlier, or the last day
of the month if needed. It runs through today's Anki study day. Study days
start at the rollover time in Anki preferences.

Use **Group by** above the table to choose **Deck** (the default) or **Preset**.
Both groupings share the selected period, summary total, and **New Cards
Admitted Over Time** chart. Drag the divider between the table and chart to
resize both panes. The columns fill the table and keep their proportions as
the table resizes, within the minimum widths for their headings. Drag between
the headings to change the split.

The bars use the left axis and show admissions per study day, or per group of
consecutive days for longer periods. The line uses the right axis and shows the
running total for the selected period. Buckets with no admissions leave the
total unchanged. An empty period shows zero-height bars. Hover over a bar
to see its exact date or date range and count.

Use the window controls to minimize, maximize, or restore the report. Selecting
**New Cards Admitted** from the menu again brings the open report back with its
selected period and grouping.

The total covers surviving cards. **Deck** shows each current home deck's full
path and counts its direct admissions. A card studied in a filtered deck
counts toward its home deck, and a moved card follows its current home deck.
**Preset** combines admissions from decks that currently use the same preset
directly and shows its current name. A deck whose assigned preset is
unavailable contributes to **Missing preset**. The table starts with the
highest count first. Click either heading to sort by that column.

Missing review history or records from older schedulers can affect the counts.

## Predicted Daily Load

Use **Predicted Daily Load** to estimate how many cards you’ll study each
day and compare new-card policies against a forecast with zero introductions.
On the `v2` development branch, choose
**Tools → Deck Preset Manager → Predicted Daily Load** in Anki. Select
**1 month**, **3 months**, **6 months**, **9 months**, or **12 months** to show 31, 90,
180, 270, or 365 study days, including today. The chart defaults to
**1 month**. Enable FSRS in Anki's Deck Options to use the chart.
[Install the development version](#install-locally)

The chart uses Anki’s Future Due bars to show projected study. Drag the
divider to resize the **Presets** pane. Search by preset name, use the arrow
keys to move through the results, and press Space to toggle a preset.
**Select all** and **Deselect all** change the matching rows and preserve
hidden checks. **All presets** highlights the whole collection, including new
presets and ordinary decks whose preset is missing. Checking the last
unchecked entry individually also highlights the whole collection. An unused
preset contributes zero highlighted cards.

**Saved groups** loads a group from **Create Aggregate Preset** in the current
profile. Loading clears the search and replaces the selection with the group’s
available presets. The chart uses their current direct deck assignments.
Renamed presets stay selected, and missing presets appear by their last saved
names. A group selects only its saved presets, even when it covers every
current preset. An empty selection or a group with no available presets leaves
the collection forecast visible with all bars muted. You can adjust the
selection and choose the group again to restore it.

The chart counts each card once per study day even if you answer
it several times. Each bar shows cards already in learning, relearning,
or review when the forecast starts, new cards introduced that day, and
follow-ups on cards introduced earlier in the forecast. Cards reset to New
count as introductions when studied again in the forecast. Within each category, the
stronger shade shows cards in the selected presets and the muted shade shows
the rest of the collection. Bar heights, the vertical scale, and both trend
lines always reflect the entire collection. Bars represent one study day
at 1 and 3 months, two at 6 months, and five at 9 and 12 months. Grouped bars
show daily averages. Hover over a bar, or focus the chart and use the arrow
keys, to see dates and the collection and selected counts for each category.

The **No introductions anywhere** trend fits the workload without new cards shown in the
tooltips. The **Scenario total trend** fits the total projected workload
shown by the bars. Both use the value at each bar’s center, including zeros
and the daily averages shown for grouped bars. The legend shows equations
for `N(x)` and `T(x)`. Both equations and the horizontal axis use elapsed
study days, with today at zero. Both equations give projected cards per
study day. When both fits coincide, the chart shows one line and equation.
The no-new projection can differ from the previously studied segment when
introductions and their follow-ups change which cards fit in the scenario.

**New-card policy** controls introductions across the collection.
**Saved rates across the collection** uses current new-card limits and is
the default for each new window. **No introductions anywhere** shows the
workload from learning, relearning, and review cards only. It excludes cards
reset to New. **Custom rate for a deck**
shows the top-level deck, **Introductions per day**, and **Use saved rates
outside this deck tree** controls. Choose any eligible top-level deck and
set a shared maximum for it and its ordinary subdecks. This rate replaces
recurring preset and deck-specific new-card limits throughout the chosen
tree. Today’s study and active **Today only** limits can reduce
introductions. Review capacity and sibling burying also apply. The custom
rate starts at zero, and the other decks use their saved rates by default.
Clear **Use saved rates outside this deck tree** to stop introductions outside
the chosen tree.

Preset selections change the shading independently of the new-card policy.
Decks outside the selection still participate in shared limits and sibling
burying. Your new-card policy and custom settings stay in effect while
the window is open, including when the chart refreshes. If the custom deck
becomes unavailable, the policy switches to **Saved rates across the
collection** when outside saved rates are on, or **No introductions anywhere**
when they are off. After a successful inline rate edit, Pause, or Resume,
the manager switches the open chart to **Saved rates across the collection**
and keeps the current horizon and preset selection. A valid typed rate applies
one second after the last edit, or immediately when you press Enter. During a rate-only update, the previous complete chart
stays visible with a loading message until the new chart is ready. The
forecast also refreshes when Anki reports edits from Deck Options and
when the study day rolls over.

### How the forecast works

Both projections start from the same snapshot of your current collection.
The forecast uses eligible cards, their due dates and FSRS memory data,
deck options, and study already completed today. Today’s bar estimates
the study still ahead, starting when the snapshot was taken and using the
remaining daily limits. Due cards that exceed those limits carry forward
until there is room to study them.

The forecast assumes one session per top-level deck and its subdecks
each day, in Anki’s deck order. It uses Py-FSRS with each card’s owning
deck settings, drawing **Good** with probability equal to the deck’s
desired retention and **Again** otherwise. The estimate uses projected
intervals without Anki’s fuzz or load balancing and can vary with study
order, timing, and recall. Cards without usable memory data contribute
their first eligible answer only.

### How sibling burying affects the forecast

Siblings are cards from the same note, such as the forward and reverse
cards for a vocabulary word. The forecast uses the three
[burying options in Anki’s Deck Options](https://docs.ankiweb.net/manual/deck-options#burying)
to decide which kinds of siblings can be deferred.

- **Bury new siblings** applies to siblings that are still new.
- **Bury review siblings** applies to siblings in the review queue.
- **Bury interday learning siblings** applies to learning and relearning
  siblings whose step crossed a study-day boundary.

When gathering cards for a session, the forecast checks intraday learning
and relearning cards first, then interday learning and relearning cards,
reviews, and new cards. Within each group, card order can affect which
sibling is deferred. At the session’s burying check, each card contributes
the switches from its own deck’s preset for siblings considered after it.
Those switches can apply even if an earlier sibling in the same session
caused the card to be skipped at that check. Intraday learning and
relearning cards can trigger the switches, which only defer siblings in
the other three groups.

A simulated answer can also defer a sibling still waiting in a later
top-level deck’s session. This applies to siblings in the same queue or a
later queue in the gather order. Those siblings are skipped before the
later session checks their preset switches. For example, a review answer
can defer a new sibling in a later session if **Bury new siblings** is on
in the answered card’s preset.

Simulated burying clears at the next study-day boundary. Deferred cards
keep their due dates or new-card positions and can be considered again
subject to the usual order and limits. For cards already buried in Anki,
manually or as siblings, the forecast uses Anki’s last recorded unbury
day to estimate when it can consider them again, usually on the next study
day. If the burying period has already passed, it can consider them today.

Running the forecast leaves Anki’s presets, saved rates, card scheduling,
buried status, and review history intact.

## Development

See the [developer guide](DEVELOPMENT.md) for setup and verification.

## License

Anki Deck Preset Manager is licensed under the [GNU Affero General Public
License](LICENSE), version 3 or later (`AGPL-3.0-or-later`).
