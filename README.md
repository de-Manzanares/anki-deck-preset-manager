# Anki Deck Preset Manager

See which decks share settings, change your daily pace, and try out a
study plan before you commit to it. A **preset** is a named set of deck
options. French and Spanish might share a preset even if they sit in
different parts of your deck list.

[Install or upgrade locally](#install-locally), then open a profile and
choose **Tools → Deck Preset Manager**. This guide covers
[version 0.2.0](https://github.com/de-Manzanares/anki-deck-preset-manager/releases/tag/v0.2.0)
for Anki Desktop **26.09.5**. The GitHub release provides source only.

## What do you want to do?

The three reports leave your schedule unchanged. The timeline and
forecast require **FSRS**, Anki’s scheduler that uses your answer
history to predict when to review a card. Check Deck Options to see
whether it’s enabled.

Pause, Resume, Rename and Remove preview changes across the **open profile**,
regardless of your selection in Preset Browser. You can cancel a preview
or undo a confirmed batch in one step. If a preview changes, check the
new values before confirming again.

| My goal | Open |
| --- | --- |
| Start fewer cards today or change my usual limit | [Preset Browser → New cards per day](#edit-a-decks-new-card-limit) |
| Catch up on reviews across my profile | [Pause All New Cards](#pause-all-new-cards) |
| Get my old limits back | [Resume All New Cards](#resume-all-new-cards) |
| Count the new cards I started recently | [New Cards Admitted](#new-cards-admitted) |
| Estimate when I’ll finish introducing new cards | [New Card Timeline](#new-card-timeline) |
| See how busy next month could be at a different pace | [Predicted Daily Load](#predicted-daily-load) |
| Check which decks share settings or switch a deck to another preset | [Preset Browser](#preset-browser) |
| Give presets recognizable names | [Rename Presets from Deck Names](#rename-presets-from-deck-names) |
| Clean up presets I no longer use | [Remove Unused Presets](#remove-unused-presets) |
| Use study history from several decks to set up another deck | [Create Aggregate Preset](#create-aggregate-preset) |
| Make a subdeck and its children a separate branch | [Preset Browser → Move to Top Level…](#move-a-deck-branch-to-the-top-level) |

## Use the Deck Preset Manager menu

<a id="find-presets-and-their-decks"></a>

### Preset Browser

Before you change a shared setting, search for a preset name or deck path
and select the preset. You’ll see **every deck assigned to it**, including
those outside your search. A subdeck can have a different preset from its
parent.

- Sort by **Decks** to find unused presets. An empty ordinary deck still
  counts. A filtered deck, which temporarily gathers cards from other
  decks, doesn’t.
- Sort by **Cards** to compare how much material each preset covers.
  Suspended, buried and temporarily filtered cards count under their home
  deck.
- Under **View → Settings… → Deck layout**, choose **Nested** (the default)
  to see the tree or **Flat** to read full paths. Anki remembers the
  layout across profiles on this installation.

Muted parents in the tree don’t use the selected preset. To edit their
limits or open Deck Options, select their own preset. You can still
[move a nested parent](#move-a-deck-branch-to-the-top-level) from this
view, which affects its entire branch.

#### Edit a deck’s new-card limit

Short on time today? In **Preset Browser**, select the preset for your
deck. Double-click its **New cards per day** value or select the deck and
press **F2**. Choose the scope first.

| Choose | Use it for | How long it applies |
| --- | --- | --- |
| **Today only** | A temporary limit on this deck, overriding both settings below | Until Anki’s next study day |
| **This deck** (default) | A recurring exception for this deck, overriding the preset | Until you change or clear it |
| **Preset** | A shared pace for all the decks listed in the editor | Until changed, with deck and daily overrides still in effect |

Suppose French and Spanish share a limit of 10, and Spanish has **This
deck** set to 6. Set Spanish to **2** under **Today only**. If you’ve
already started one Spanish card today, that leaves room for one more.
Tomorrow Spanish returns to 6. French stays at 10.

Enter a whole number from **0 to 9999**. Zero stops introductions at that
scope. A blank **Today only** restores the recurring limit. A blank **This
deck** restores the preset rate. When studying a parent deck, its limit can
also restrict how many cards you see from its children.

Assignments and review limits stay intact. Check the scope, then click
**Save**. Saving a changed rate, pausing or resuming returns an open
[forecast](#predicted-daily-load) to saved rates.

#### Edit in Anki Deck Options

Want Spanish to use an entirely different set of options? Double-click
its deck name or click **Open Deck Options**. Choose another preset to switch
just that deck. Its former preset remains available to the other decks.

Editing a shared preset changes it for **every deck using it**. If you
opt to reschedule cards when changing FSRS settings, existing due dates
can change. Check the affected decks before using Anki’s regular **Save**.

#### Move a deck branch to the top level

Want `Languages::Spanish` to become `Spanish`, with its own settings?
In **Preset Browser**, select the nested deck and click **Move to Top Level…**.
You need FSRS enabled and usable review history from unsuspended cards
in the branch. Move any filtered decks out
of the branch first.

Both names start as `Spanish`. Choose an unused **New top-level deck name**
without `::` and an unused **New preset name** without double quotes or
backslashes. Check **Proposed path** and **Preset change** for each row.

> **Every deck in the branch switches to one new preset**, even children
> that used different presets. Anki copies the selected deck’s preset,
> fits FSRS to the branch’s history and uses the default search for future
> optimization. The original preset keeps its settings and custom search.

Deck-specific limits, review history and existing due dates stay intact.
One **Undo** reverses the whole move. Choose **Move to Top Level** to
apply the paths and assignments together.

<a id="pause-and-resume-new-cards"></a>
<a id="set-new-cards-to-zero-for-the-profile"></a>

### Pause All New Cards

Want to keep reviewing while you catch up? For a single deck, set its
[limit](#edit-a-decks-new-card-limit) to zero under **Today only** or
**This deck**. For a break across the profile, check the preview of
shared limits and deck overrides.

**Pause All New Cards** sets every preset’s new-card limit to zero,
including Default and unused presets. It clears **This deck** and active
**Today only** new-card overrides on ordinary decks. Review limits and
assignments stay as they are.

Pause saves the original values it changes for [Resume](#resume-all-new-cards).
They sync with the collection and survive a restart. The pause has no
end date, but you can still edit limits and allow new cards again. If
everything is already zero with no overrides to clear, there’s nothing
to confirm.

### Resume All New Cards

Ready for new cards again? Resume becomes available after a pause.
Compare **Current** and **Saved** and read **Skip reason** before you
decide. If the saved record is unreadable, both Pause and Resume are disabled.

> **Resume replaces later edits to the limits Pause saved.** If Pause
> changed a preset from 10 to zero and you then set it to 5, Resume
> restores 10. A deck override you added where none existed stays in place.

Saved limits follow the original presets and decks through renames and
moves. Resume skips deleted items, filtered decks and **Today only**
limits from an earlier study day. Confirming **Resume All New Cards**
ends the pause even if every row is skipped. Cancel to keep the current
values and the option to resume later.

### New Cards Admitted

How many times did you start a new card? This report works with or without
FSRS. It counts the first graded answer from New. Reset a card to New and
answer it again within the same period, and it counts twice. Later reviews
and deleted cards don’t count.

Choose **1 month** (default), **3 months**, **6 months**, **9 months** or
**12 months** ending today. Bars show starts in each period. The line
shows the running total. Hover over a bar or focus the chart and use the
arrow keys to inspect dates and counts.

Use **Group by** to change the table. **Deck** (default) shows each
card’s current home deck. **Preset** combines decks using the same preset
today. Move a card from French to Spanish and its earlier starts appear
under Spanish, on their original dates. The chart stays the same. If the
report fails to load, choose **Retry**.

### New Card Timeline

When will you have seen all your new cards at your saved pace? With FSRS
enabled, sort by **Days to introduce** to compare decks with new cards
left. Each row counts that deck’s own cards. Reviews continue after the
last introduction.

**New cards per day** shows the recurring limit. Hover over it to check
today’s remaining allowance when it differs. Today counts as day one.
With 12 left, room for 2 today and a recurring rate of 5, expect **3 days**.
**Paused** means some cards will remain after today and the recurring
rate is zero.

The count includes buried cards and cards reset to New. It excludes
suspended cards and cards currently in filtered decks. Missed days, shared
parent limits, review limits and Anki hiding related cards until another
day can all delay introductions.

If a deck’s preset is missing, both the timeline and the forecast use a
fallback of 9,999 new cards per day for its saved rate. They ignore that
deck’s overrides and today’s study counts. Check its assignment in Anki’s
Deck Options before relying on either estimate.

### Predicted Daily Load

Could you manage a faster pace next month? With FSRS enabled, set
**Forecast length** to 1 (default), 3, 6, 9 or 12 months and compare **New-card
policy** options. None changes your saved limits or schedule.

| Choose | What the forecast assumes |
| --- | --- |
| **Saved rates across the collection** (default) | Keep studying at your saved limits. |
| **No introductions anywhere** | Keep reviewing without adding new cards anywhere. |
| **Custom rate for a deck** | Try one daily maximum in place of the recurring limits for a top-level deck and all its subdecks. |

**What if I start up to 20 new Spanish cards a day?** Choose **Custom rate
for a deck**, select **Spanish** under **Top-level deck** and enter **20**
under **Introductions per day**. Spanish and its subdecks share those 20.
You may see fewer if you’ve already studied today, a **Today only** or
review limit applies, or Anki buries related cards.

- Leave **Use saved rates outside this deck tree** checked (the default)
  to keep introducing cards elsewhere at their usual rates.
- Clear it to introduce cards only in Spanish and its subdecks.
  **Other decks’ reviews count either way.**

**Read the chart.** Starting with the work left today, each card counts
once per study day, even if you answer it several times. Bars separate
previously studied cards, introductions and later days’ follow-ups to
those introductions. At 6 months or longer, bars show daily averages
over several days. Hover for the breakdown and running total. The trend
lines compare the scenario total with zero introductions. Matching trends
appear as one line.

**Compare presets.** Check names under **Presets** or load a
[saved group](#reuse-a-selection).
Stronger colors show their share of the collection. Other decks stay in
the total, even with nothing checked. Search by preset name to narrow
**Select all** and **Deselect all** to visible rows. **All presets**
highlights the whole collection again, including future presets and decks
with [missing presets](#new-card-timeline).

The forecast omits suspended and currently filtered cards. It simulates
daily study and estimates answers from your target recall rate. Missed
days, different answers or incomplete scheduling history can change the
workload you actually see.

### Rename Presets from Deck Names

If preset names like `Copy 2` mean little to you, use the highest deck
assigned to each preset in each branch. For example, if French and
French’s Vocabulary subdeck share a preset, the suggestion is the full
path `Languages::French`.

Rows start checked. Choose a **Source deck** if several paths qualify.
That fills **Proposed name**, which you can edit. Uncheck **Rename**
to skip a row. Rows still showing **Choose a deck…** also stay unchanged.
Resolve duplicate names and check the count before confirming.
Only the preset names change.
Deck paths, assignments and scheduling stay intact.

The built-in Default preset, unused presets and names already matching
a suggested path are skipped. The command is unavailable if none qualify.

### Remove Unused Presets

Tidying up old experiments? Check **Decks** in [Preset Browser](#preset-browser)
first. Even one empty ordinary deck protects a preset. Anki also keeps
the built-in Default preset. If nothing qualifies, the command is disabled.

> **After removal, your next sync must be a full, one-way sync.** To restore
> the entire batch, use **Undo before syncing**. If the preview flags older
> FSRS settings, Anki will also copy the same values into a newer field
> on a retained preset. Scheduling stays the same. Undo reverses that copy too.

All eligible presets start checked, including any fitted presets you left
unassigned. Uncheck those you want to keep, then confirm the removal count.

<a id="preview-preset-sources"></a>
<a id="create-an-aggregate-preset"></a>

### Create Aggregate Preset

Starting Italian with little history of its own? Use your French and
Spanish reviews to fit a new preset. The fit produces numbers called
*parameters* that FSRS uses to estimate review intervals. You can fit
and save a preset with FSRS off. Neither action turns it on.

1. Check **Source presets** and read **Contributing decks**. Each ordinary
   deck using those presets directly contributes. A child using another
   preset stays out unless you select that preset too. **Select all** and
   **Deselect all** affect only visible search results. Hidden checks stay.
2. Choose **Fit FSRS** to make a draft. Anki needs usable review history
   from unsuspended cards and may retain its default parameters. **Cancel
   Fit** discards the pending result. If the sources change, fit again.
3. Optionally choose **Visualize FSRS Schedule** to explore intervals in
   your browser. The external site receives the draft parameters and
   Anki’s default desired retention (the fraction you aim to remember)
   in the link. Fitting and visualizing leave your decks unchanged.

After fitting, choose a **Target deck**. All three choices create a new
preset and leave the contributing decks on their original presets.

| Target | When to use it | What saving does |
| --- | --- | --- |
| **Leave unassigned** (default) | Keep the fit for later | Uses Anki’s default settings with the fitted parameters. No deck switches. |
| **Create new deck…** | Start fresh | Enter a **New deck name** such as `Languages::Italian`. Creates missing parents and assigns the default settings with the fit to Italian only. |
| An existing ordinary deck outside **Contributing decks** | Keep Italian’s other options | Copies Italian’s current preset with the fitted parameters and **replaces Italian’s assignment only**. Deck overrides and review due dates stay intact. |

With FSRS on, Anki can update its estimates of how well you remember
cards in the existing target deck, affecting future review intervals.
If that target changes, select it again. For a new deck, use a new path
with at most 11 new levels and no filtered parent.

Check **Preset name** before saving. Deck targets suggest their full path,
adding a suffix for an existing deck if needed. Type a unique name to
override a suggestion, or clear it to restore automatic naming. Enter
your own name for an unassigned preset.

One **Undo** can reverse the preset and deck changes together. Choose
**Save Preset** when you’re ready to apply them.

#### Reuse a selection

Often use the same sources? Under **Manage saved groups**, choose **Save
as new group…** to remember the checked presets locally in this profile.
A group stores the selection, so loading it under **Saved groups** here or
in the forecast uses current assignments. Renamed presets still match.
Missing members are flagged.

With a group selected, **Rename group…** changes its name and **Delete
group…** removes only the saved selection. Changing checks is temporary.
**Update group** replaces the membership with the current checks, dropping
missing members even if that leaves an empty group.

## Install locally

Choose one method for this version. **Upgrading from a copied folder?**
In **Tools → Add-ons**, select the old copy and click **View Files**.
Quit Anki and move that folder out of `addons21` before installing the
replacement. Presets and deck assignments stay in your collection.

### Install a locally built archive

[Build the archive](RELEASE-GUIDELINES.md#build-the-archive) from source
if needed. In **Tools → Add-ons → Install from file...**, select
`deck-preset-manager-0.2.0.ankiaddon` and restart Anki.

### Copy the add-on folder

To install directly from source, open **Tools → Add-ons** and click
**View Files** with no add-on selected. Quit Anki, copy the entire
`anki_deck_preset_manager` folder into `addons21`, then reopen Anki.

Open a profile and check that **Tools → Deck Preset Manager** appears
once. Choose [Preset Browser](#preset-browser) to see your decks.

## Development

See the [developer guide](DEVELOPMENT.md) for setup and verification.

## License

Anki Deck Preset Manager uses the [GNU Affero General Public License](LICENSE),
version 3 or later (`AGPL-3.0-or-later`).
