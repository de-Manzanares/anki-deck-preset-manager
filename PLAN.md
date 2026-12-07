# Anki Deck Preset Manager plan

## Current status

- The inventory displays saved presets and direct ordinary-deck assignments
  in the active profile. Search matches preset names and deck paths. Sort by
  preset name or assignment count. The selected preset shows its assigned
  decks in the default Nested layout or in the Flat layout with full paths.
  Deck rows display new-card limits and can open native Deck Options.
  [User guide](README.md#find-presets-and-their-decks)
- The inventory refreshes after Deck Options closes, on Anki deck and preset
  changes, and at the study-day boundary. Bulk removal previews unused
  presets, protects the built-in Default preset, and uses a single native
  Undo step. [Deck Options](README.md#edit-in-anki-deck-options) ·
  [Remove unused presets](README.md#remove-unused-presets)
- The GitHub release for `v0.1.0` provides versioned source. Its tagged code
  passed the collection suite, Desktop acceptance, and a locally built
  archive installation on Anki Desktop `26.09.5`.
  [GitHub release](https://github.com/de-Manzanares/anki-deck-preset-manager/releases/tag/v0.1.0)
- GitHub Actions defines a pinned fast suite and an advisory latest-stable
  suite. The release guide documents the deterministic `.ankiaddon` build,
  isolated import check, and installer checks.
  [GitHub Actions](CI-GUIDELINES.md#github-actions) ·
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

## Roadmap priorities

1. **Optimize all presets.** Run Anki's native FSRS optimization operation on
   demand. Keep a last-run summary for each profile with the date and time,
   whether the run was manual or scheduled, and the overall outcome. Show
   each preset's result and an expandable comparison of its before-and-after
   FSRS parameters, with exact values shown by parameter index. Distinguish
   changed, unchanged, skipped, failed, and unknown results when the
   available data supports them. Equal parameters alone leave the result
   unknown when the optimizer's outcome is unavailable. Determine how to
   obtain structured per-preset results since the native operation currently
   logs each outcome and returns a collection change summary.
2. **Scheduled optimization.** Build on the manual optimization workflow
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
