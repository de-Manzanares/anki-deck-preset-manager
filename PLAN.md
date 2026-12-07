# Anki Deck Preset Manager plan

## Current status

- The read-only inventory is implemented. It shows saved presets, their direct
  ordinary-deck assignments, full deck paths, and daily limit overrides. It
  supports search, usage filters, sorting, and switching profiles.
- **Open Deck Options** opens Anki's native dialog for the selected deck. The
  inventory refreshes when the dialog closes. Desktop acceptance covers
  both the study-day change notification and the fallback timer that expire
  **Today only** values in an open inventory.
- The add-on declares version `0.1.0`. Anki Desktop `26.09.5` is the pinned
  target, with a separate `26.09.4` compatibility check. The local repository
  had no Git tags at the time of this update. [Add-on version](anki_deck_preset_manager/__init__.py) ·
  [Verification instructions](DEVELOPMENT.md#verify)
- Local checks are in place. The repository defines GitHub Actions workflows for
  the pinned collection suite and an advisory latest-stable check. Activation on
  GitHub is pending. Building and verifying a distributable add-on package are
  planned. [GitHub Actions](CI-GUIDELINES.md#github-actions) ·
  [Release package checks](CI-GUIDELINES.md#release-packages)

## Native Anki baseline

In Anki Desktop 26.09.5, Deck Options opens in the context of a deck. Its
preset picker lists presets alphabetically and displays a deck-use count for
each one. Deck Options can add, clone, rename, and delete presets, edit shared
settings, and save a selected preset for the current deck or for that deck and
all of its subdecks. [Anki 26.09.5 release](https://github.com/ankitects/anki/releases/tag/26.09.5),
[Preset picker](https://github.com/ankitects/anki/blob/26.09.5/ts/routes/deck-options/ConfigSelector.svelte),
[Picker ordering and counts](https://github.com/ankitects/anki/blob/26.09.5/ts/routes/deck-options/lib.ts),
[Anki manual on presets](https://docs.ankiweb.net/manual/deck-options#presets)

New card and review limits have three scopes in Deck Options. The preset
supplies a shared value, a deck can override it, and a deck can set a temporary
override for today. The Browser's `preset:` search returns cards in decks
using the preset. These tools leave room for a collection-wide view of presets,
their assigned deck paths, and unused presets. [Anki manual on per-deck daily limits](https://docs.ankiweb.net/manual/deck-options#per-deck-daily-limits),
[Anki manual on Browser search](https://docs.ankiweb.net/manual/searching#tags-decks-cards-and-notes)

## First release

Provide a read-only inventory of the active collection. Use
[the Anki development reference](ANKI-DEVELOPMENT.md) for collection access,
profile changes, and release verification.

### Preset list

- Show one row per saved preset, including unused presets, with sortable
  **Preset** and **Decks** columns. A **Default** marker may appear beside the
  name of Anki's built-in default preset.
- **Decks** is the exact count of ordinary decks directly assigned to the
  preset. Count empty decks and count each directly assigned parent or child
  separately. Exclude filtered decks and count from actual assignments even
  when the list is narrowed by a search or filter.
- Start with **All**, an empty search, and name A–Z. Support both directions for
  each column. Sort names alphabetically, ignoring case, and use ascending
  preset ID when names compare equal. Sort counts numerically, with ties ordered
  by name A–Z and then ascending preset ID in both count directions.
- Trim leading and trailing whitespace from search input. Match the remaining
  text as a case-insensitive literal substring of the preset name or any
  assigned deck's full path. Blank input matches every preset. A matching deck
  path keeps its preset row visible with the full count and complete detail.
- Intersect the search with one filter. **All** accepts every count, **Used**
  accepts counts above zero, and **Unused** accepts zero.
- Select the first row on open when rows are available. Keep the selected
  preset by ID as long as it stays visible. When it disappears, select the
  first remaining row in the current sort order. If no rows remain, clear the
  selection and show a no-results message with the detail pane empty.

### Preset detail and native navigation

- Show the selected preset's assigned decks by full path, such as
  `Languages::French::Vocabulary`. For each deck, show saved overrides for
  new cards per day and maximum reviews per day. Label persistent overrides
  **This deck**. Show **Today only** separately for a temporary override active
  on Anki's current study day. It takes precedence over the persistent value
  for that limit until the study day rolls over. Indicate when both limits
  use the preset. For a selected unused preset, show **No decks use this
  preset** in the detail pane. [Anki 26.09.5 daily-limit state](https://github.com/ankitects/anki/blob/26.09.5/rslib/src/deckconfig/update.rs#L416-L429)
- Offer **Open Deck Options** for each assigned deck. Open Anki's native
  dialog for that exact deck. Opening or cancelling the dialog makes no
  collection changes. Save any edits through Anki's dialog and refresh the
  inventory on return. An unused preset has no deck action.
- Discard collection-specific state when a profile closes. Load the inventory
  from the current collection when it opens or when switching profiles.

### Acceptance examples

Use a temporary collection for assignment checks and an Anki Desktop 26.09.5
test profile for navigation and profile switching. A representative collection
has these presets and ordinary deck assignments.

| Preset | Directly assigned decks |
| --- | --- |
| Default | `Languages` |
| Language Review | `Languages::French`, `Languages::French::Vocabulary` (empty) |
| Travel Review | `Trips`, `Trips::Phrases` |
| Unassigned | None |

- Under **All**, show every preset once with counts of 1, 2, 2, and 0 in
  name order. Selecting **Language Review** lists both French paths. The
  parent `Languages` belongs to **Default**. A filtered deck adds no
  assignment to the inventory.
- Set `Languages::French` to 15 new cards per day for **This deck** and 5
  for **Today only**. Show 5 as active for the current study day and 15 as
  the persistent override. After Anki rolls over to the next study day,
  the detail shows 15 and omits the expired **Today only** value even if Anki
  still stores it. The `Languages::French::Vocabulary` row shows that its
  limits use the preset. Set a maximum-reviews override of 0 on `Trips` and
  check that the detail shows 0 under **This deck**.
- Search for `  FRENCH::VOCAB  ` under **Used**. Only **Language Review**
  appears, still with count 2 and both paths in the detail pane. **Unused**
  with that search shows no results and no selection. Searching for `ASSIGNED`
  under **Unused** selects **Unassigned**, shows count 0, and explains that
  no decks use it.
- Sort by count in either direction. **Language Review** comes before
  **Travel Review** within the count-2 tie. Add a preset used by 10 decks and
  check that 10 sorts after 2 in ascending order and before 2 in descending
  order. Select **Travel Review**, change the sort, and check that it remains
  selected. Apply a search that hides it but leaves **Language Review** visible
  and check that **Language Review** becomes selected.
- Open Deck Options for `Languages::French::Vocabulary`. Verify that the
  dialog targets that child and shows **Language Review**. Close without saving
  and verify assignments and limits are unchanged. Reopen and use Anki's
  dialog to assign that child to **Travel Review**. After saving, verify that
  **Language Review** drops to 1 and still lists `Languages::French`, and
  **Travel Review** rises to 3 and now also lists the child. All other deck
  assignments stay the same. Switch to a separate profile and check that its
  own presets, counts, and deck actions populate the inventory.

## Roadmap priorities

1. **Remove unused presets.** Start from the **Unused** filter and preview
   the presets to remove. Let users uncheck presets before confirming and
   always protect **Default**, even when it is unused. Tell users before
   confirmation that preset deletion requires a full sync. In a disposable
   Anki Desktop 26.09.5 collection, one native Undo restored both deleted
   presets and cleared the full-sync requirement before syncing. Redo
   reapplied the deletion.
2. **Optimize all presets.** Run Anki's native FSRS optimization operation on
   demand. Keep a last-run summary for each profile with the date and time,
   whether the run was manual or scheduled, and the overall outcome. Show
   each preset's result and an expandable comparison of its before-and-after
   FSRS parameters, with exact values shown by parameter index. Distinguish
   changed, unchanged, skipped, failed, and unknown results when the
   available data supports them. Equal parameters alone leave the result
   unknown when the optimizer's outcome is unavailable. Determine how to
   obtain structured per-preset results since the native operation currently
   logs each outcome and returns a collection change summary.
3. **Scheduled optimization.** Build on the manual optimization workflow
   after it is available. Make scheduling opt-in. Decide the cadence and
   what should happen when the profile is closed at the scheduled time.

Use Anki's native Undo and Redo for supported bulk changes. Group each
confirmed change into a single undo step where Anki supports it.

## Later milestones

- **Bulk rename.** Preview each preset's current and proposed names. Use the
  highest directly assigned deck as the source of a suggestion when every
  other direct assignment is a descendant of that deck. Show the full deck
  path that led to the suggestion. Flag presets with no direct assignments
  or assignments in separate branches for manual naming. Flag name
  collisions with existing presets or within the batch. Let users edit or
  skip suggestions before confirming and protect **Default** from renaming.
- **Bulk reassignment.** Preview the exact decks, their current and proposed
  presets, and relevant deck-level limit overrides before applying changes.
- **By deck view.** Browse the deck hierarchy and see each deck's assigned
  preset.
- **Preset comparison and consolidation.** Compare shared settings side by
  side and highlight differences. For identical presets, preview which
  preset to keep, which decks would move to it, and which unused duplicate
  presets would be removed.
- **Optional bulk editing of deck-level overrides.** Preview edits to
  per-deck daily limits independently of shared preset settings.
- **Optional custom groups or tags.** Revisit after usage shows a need for
  organization beyond names and assignment filters.

## Roadmap candidates

- **Create a preset from pooled review history.** Let users choose source
  decks, presets, or both. Preview the combined scope, including any
  subdecks and the decks directly assigned to selected presets. Count each
  review once when sources overlap and fit FSRS once on the combined review
  history. Save the fitted parameters in a separate preset. For example,
  combine the reviews from `X`, `Y`, and `Z` and optionally assign the new
  preset to a separate target deck `α`. Preserve the source presets and
  their deck assignments. Explore using Anki's custom optimization search
  for the combined scope. Leave the policy for subsequent manual or
  scheduled reoptimization open. [Anki manual on FSRS parameters](https://docs.ankiweb.net/manual/deck-options#fsrs-parameters)
