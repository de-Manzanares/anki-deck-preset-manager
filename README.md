# Anki Deck Preset Manager

See which decks share settings, adjust how many new cards you study, and
estimate how those changes could affect your workload. A **preset** is a
named set of deck options that several decks can share.

This guide covers **Deck Preset Manager 0.2.0** for Anki Desktop **26.09.5**.

## Install locally

**Upgrading from a copied folder?** In **Tools → Add-ons**, select Deck
Preset Manager and click **View Files** to locate it. Quit Anki and move
the old folder out of `addons21` before installing one copy of the new
version. Your presets and deck assignments stay in your collection.

### Install a locally built archive

In **Tools → Add-ons → Install from file…**, select
`deck-preset-manager-0.2.0.ankiaddon` and restart Anki.
If you have the source, you can [build the archive](RELEASE-GUIDELINES.md#build-the-archive)
or copy the folder directly.

### Copy the add-on folder

In **Tools → Add-ons**, click **View Files** with no add-on selected.
Quit Anki, copy the entire `anki_deck_preset_manager` folder from the
source into `addons21`, then reopen Anki.

## Use the Deck Preset Manager menu

Open a profile and choose **Tools → Deck Preset Manager**. The tools below
appear in menu order. The first four preview changes across the current
profile, regardless of what you select in [Preset Browser](#preset-browser).
You can cancel any preview or undo each confirmed batch in one step.

<a id="pause-and-resume-new-cards"></a>
<a id="set-new-cards-to-zero-for-the-profile"></a>

### Pause All New Cards

Keep reviewing while you take a break from new cards. Pause sets every
preset’s daily new-card limit to zero, including Default and unused presets.
It clears **This deck** and active **Today only** overrides on ordinary
decks. Anki saves the changed values with your collection, so you can
[resume](#resume-all-new-cards) after a restart or sync.

### Remove Unused Presets

Delete presets with no ordinary decks assigned. Anki keeps the built-in
Default preset and any preset assigned to even one empty deck. Uncheck
anything you want to keep. The preview flags any older FSRS weights that
Anki will copy to a newer field without changing scheduling.

**Removal requires a full sync.** Use **Undo** before syncing to restore
the whole batch.

### Rename Presets from Deck Names

Give used presets names like `Languages::French`. The preview suggests the
full path of the highest deck using each preset in each branch. Choose a
path if several qualify, edit the suggestion or skip the row. Default,
unused presets and names that already match a suggested path are skipped.
Renaming leaves deck assignments and scheduling intact.

### Resume All New Cards

Compare current limits with the values saved by Pause. Confirming restores
the saved values on the original decks and presets, even after a rename or
move. **This replaces later edits to those limits.** Resume skips removed
items, filtered decks and expired **Today only** overrides. It leaves other
settings alone and ends the pause even if everything was skipped.

<a id="preview-preset-sources"></a>
<a id="create-an-aggregate-preset"></a>

### Create Aggregate Preset

Build a new preset from the combined review history of several decks.
Select source presets and check **Contributing decks** for the ordinary
decks that use them directly. **Fit FSRS** needs usable review history
from unsuspended cards. Review the draft or open **Visualize FSRS Schedule**
in your browser to see how its parameters and desired retention affect
intervals.

**Save Preset** leaves the new preset unassigned by default. You can instead
create a deck or choose one existing ordinary deck outside the contributing
decks. For an existing target, Anki copies its current preset with the
new name and fitted weights, preserving deck overrides and review due dates.
The source decks keep their assignments.

Use **Manage saved groups** to save your selection locally in this profile.
You can reuse it here or in [Predicted Daily Load](#predicted-daily-load).

### New Card Timeline

**Read-only · Requires FSRS.** Estimate how many study days each deck
needs to introduce its remaining new cards. The estimate starts with
today’s remaining allowance, then uses the deck’s recurring limit.
**Paused** means cards will remain after today and the recurring limit is zero.

Counts include buried and reset new cards, excluding suspended cards and
cards in filtered decks. Parent limits, review limits and sibling burying
can delay introductions.

### New Cards Admitted

**Read-only · Works with or without FSRS.** See how many times you started
studying new cards over the past 1, 3, 6, 9 or 12 months. A card counts
when you first grade it, and again if you reset it to New and grade it
again. The bars show admissions per period and the line shows the running
total. Group the table by each surviving card’s **current** home deck or
preset, even if the card moved after you studied it.

### Predicted Daily Load

**Read-only · Requires FSRS.** How much work would 20 new cards a day
add? Compare your saved rates with zero introductions, or try a custom
daily maximum shared by a top-level deck and its subdecks. These scenarios
leave your real limits and schedule unchanged.

The chart estimates distinct cards per study day for up to a year,
starting with the work left today. It separates previously studied cards,
new introductions and follow-ups. The trend lines compare your scenario
with zero introductions. Selecting presets or a saved group highlights
their share of the collection total. Actual workloads depend on your
answers and study habits.

<a id="find-presets-and-their-decks"></a>

### Preset Browser

Search by preset name or deck path, then select a preset to see the decks
that use it. Sort by **Decks** to find unused presets or by **Cards** to
see how many cards share each preset. Deck counts include empty ordinary
decks and exclude filtered decks. Cards count under their home deck, even
when suspended, buried or temporarily in a filtered deck.

Under **View → Settings…**, choose **Nested** for a deck tree or **Flat**
for full paths. Muted ancestors in the tree show where assigned decks sit.

#### Edit in Anki Deck Options

Double-click an assigned deck’s name or click **Open Deck Options**.
Choosing a different preset changes that deck’s assignment. Editing a
shared preset affects every deck using it.

#### Edit a deck’s new-card limit

Double-click **New cards per day** or select a deck and press **F2**.
Choose **Preset** for the shared limit, **This deck** to override it for
one deck, or **Today only** to override both until the next Anki study
day. Enter 0 to 9,999 or clear an override to use the underlying limit.

#### Move a deck branch to the top level

Select a nested deck and click **Move to Top Level…**. Review the new
paths and preset changes before confirming. This needs FSRS enabled,
usable review history and a branch without filtered decks.

Anki copies the selected deck’s preset, fits FSRS using the branch’s
unsuspended cards and assigns the new preset to **every deck in the
branch**, including subdecks that used different presets. Existing due
dates, review history and deck-specific limits stay intact. One **Undo**
reverses the move and preset changes together.

## Development

See the [developer guide](DEVELOPMENT.md) for setup and verification.

## License

Anki Deck Preset Manager is licensed under the [GNU Affero General Public
License](LICENSE), version 3 or later (`AGPL-3.0-or-later`).
