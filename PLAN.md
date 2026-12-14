# Anki Deck Preset Manager plan

## Current status

Development continues on `main` after the `v2` merge.
[Version 0.2.0](https://github.com/de-Manzanares/anki-deck-preset-manager/releases/tag/v0.2.0)
was released on December 13, 2026, for Anki Desktop `26.09.5`. GitHub
provides the source only. You can [build an archive locally](RELEASE-GUIDELINES.md#build-the-archive).

Open [Tools → Deck Preset Manager](README.md#use-the-deck-preset-manager-menu)
to launch the browser, preset tools and standalone reports.

- The inventory displays saved presets and direct ordinary-deck assignments
  in the active profile. Search matches preset names and deck paths. Sort by
  preset name, assignment count or card count. The selected preset shows its assigned
  decks in the default Nested layout or in the Flat layout with full paths.
  Deck rows display new-card limits and can open native Deck Options.
  [User guide](README.md#find-presets-and-their-decks)
- The inventory refreshes after Deck Options closes, on Anki deck and preset
  changes, and at the study-day boundary. Bulk removal previews unused
  presets, protects the built-in Default preset, and uses a single native
  Undo step. [Deck Options](README.md#edit-in-anki-deck-options) ·
  [Remove unused presets](README.md#remove-unused-presets)
- **Rename Presets from Deck Names** previews names for used presets.
  It suggests full paths from the highest assigned deck in each branch,
  omits presets whose names already match a source path exactly, and
  protects the built-in Default preset. Confirmed renames apply in one
  native Undo step.
  [Rename presets from deck names](README.md#rename-presets-from-deck-names)
- **Preset Browser** supports inline new-card limit edits. Moving a nested
  branch to the top level assigns the whole branch to a new preset fitted
  to its review history. Pause and Resume save and restore profile-wide
  new-card rates through native undoable operations.
  [Edit limits](README.md#edit-a-decks-new-card-limit) ·
  [Move a deck branch](README.md#move-a-deck-branch-to-the-top-level) ·
  [Pause and Resume](README.md#pause-and-resume-new-cards)
- **Create Aggregate Preset** fits FSRS against pooled review history from
  ordinary decks directly assigned to selected presets. The picker shows
  presets and their current contributing decks side by side. Named source
  groups restore preset selections within the active profile. Open the
  FSRS visualizer with the current draft. Save the preset unassigned,
  assign it to an eligible existing deck, or create a target deck.
  For an existing target, the picker suggests its full path with a suffix
  if needed and saves a copy of its current preset with the new name and
  fitted weights. For a new target, it suggests the full path as Anki will
  save it.
  [Create an aggregate preset](README.md#create-an-aggregate-preset)
- **New Card Timeline** estimates when decks will finish introducing their
  remaining new cards. **New Cards Admitted** counts admissions by
  current home deck or preset, including a new admission when a reset card
  is graded again. Its chart shows a running total alongside admission counts. **Predicted Daily Load** compares
  projected FSRS study workload across five horizons.
  [Timeline](README.md#new-card-timeline) ·
  [Admissions](README.md#new-cards-admitted) ·
  [Forecast implementation and checks](#predicted-daily-load)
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
- **Optional custom groups or tags for the inventory.** Revisit after usage
  shows a need for inventory organization beyond names and assignment filters.

## Roadmap candidates

- **Select decks directly for aggregate fitting.** Extend the existing
  preset-source picker to accept individual decks. Define whether a deck
  selection includes subdecks and how to preview the combined scope.
  Count each review once when deck and preset sources overlap.
  [Current aggregate preset workflow](README.md#create-an-aggregate-preset) ·
  [Anki manual on FSRS parameters](https://docs.ankiweb.net/manual/deck-options#fsrs-parameters)

## Predicted Daily Load

[Predicted Daily Load](README.md#predicted-daily-load) uses one collection-wide
chart of distinct cards per Anki study day. It keeps Anki's native Future Due
axes and date readouts, with previously studied cards in the simulated base
and separate tips for first introductions and later follow-ups.

### Controls and loading

The chart starts at the current Anki study day. It offers 31, 90, 180, 270,
and 365 days, with a 31-day default and grouped daily averages on the three
longest horizons. The default policy uses saved rates across the collection.
You can turn off all introductions or set a shared cap for a top-level deck
and its subdecks. With a custom cap, you can also turn off introductions
outside that deck tree. Reviews stay in scope across the collection.

Select presets or load a [saved group](README.md#reuse-a-selection) to
highlight their share of the workload. The chart still shows the whole
collection. [Forecast controls](README.md#predicted-daily-load)

The no-new and scenario-total trends use ordinary least squares at the
centers of the displayed bars, including zeros and grouped daily averages.
The no-new values match the tooltips. The legend shows `N(x)` and `T(x)`
in cards per study day. The horizontal axis and both equations use elapsed
study days, with today at zero. The equations use up to three significant
figures per coefficient. The chart draws one line and legend entry when
both fits coincide.

A valid typed rate applies after one second or on Enter. A rate-only update
keeps the previous complete chart visible and suspends chart readouts
until the current result is drawn. Loading covers collection read,
projection, and renderer readiness. Superseded results and render
acknowledgements cannot publish a frame. A result identical to the
acknowledged chart state can reuse the current chart. Failures for the
active request appear in the status area.

The open forecast keeps the current scenario’s per-deck counts for preset
highlighting. A rate change can reuse the no-new totals for the same
snapshot, horizon and seed. A new capture or horizon, or closing the dialog,
clears the result. Reuse across dialog openings remains a separate follow-up.

The default Desktop acceptance run exercises the following behavior.

- Chart rendering for all five horizons, including grouped averages,
  resize, pointer and keyboard readouts, a separate ordinary Stats chart,
  and forecast isolation from saved settings, card state, and review history.
- Source choices, including descendant stock under an empty root, saved
  rates with and without a selected source, refresh after source deletion,
  and reset of the scenario controls on reopening.
- Preset search, highlighting without rerunning the simulation, and saved
  groups with changed assignments or missing members.
- Separate and coinciding trend fits, trends extending above bars, clipping
  at zero, and horizontal ticks and equations in elapsed study days.
- Delayed capture, projection, and paint acknowledgements, plus stale
  results, chart retention while typing, and recovery from capture,
  projection, and rendering failures.
- Rate edits applied by debounce or Enter, refresh after a native saved-rate
  edit and study-cutoff changes, profile isolation, and the FSRS-disabled
  state.

The fast suite covers the simulator, scenario limits, and trend calculations
on pinned Anki. [Developer verification](DEVELOPMENT.md#verify)

[Saving a changed new-card limit](README.md#edit-a-decks-new-card-limit) or
[pausing or resuming new cards](README.md#pause-and-resume-new-cards)
returns an open forecast to saved rates. Pinned collection and Desktop
checks cover the edit scope, override precedence, stale previews, failure
recovery, Undo, and forecast updates.

### Planned follow-ups

1. **Show the forecast beside the preset browser.** Add a split view with
   the preset browser and forecast chart side by side in the manager window.

2. **Reuse within the active profile session.** Keep a bounded in-memory
   cache across forecast dialog openings. Cache the snapshot
   data separately from the no-new-card baseline and source scenarios.
   Key forecast results by snapshot identity, study day, and horizon,
   adding source deck ID and scenario rate for introductions. Reuse a
   longer result for the shorter horizon only if checks show that its
   first 31 days match a fresh 31-day run. Invalidate on study-day rollover,
   real grading, relevant card, deck, preset, or configuration changes,
   Undo or Redo of those changes, sync, and the bulk rate save. Clear the
   cache when the collection closes or changes. Before implementing
   reuse, define when a same-day snapshot expires because the time of
   capture affects day-zero events. Keep cache data in memory for this
   milestone.

   Verify that reopening with the same inputs reuses a valid result and
   that changing only the deck or rate reuses a valid history and base.
   Check that different sources, rates, and horizons return the expected
   results. Repeat after rollover, grading, card or deck changes, preset
   edits, relevant configuration changes, bulk save, Undo and Redo, sync,
   and profile close or switch. Verify the forecast uses refreshed inputs
   for each change.
   Exercise the chosen same-day expiry around a day-zero event, and check
   that cache growth stays bounded as inputs change.

## FSRS forecast validation

Predicted Daily Load uses Py-FSRS 6.3.4 for both previously studied cards
and introductions. The [developer guide](DEVELOPMENT.md#verify-the-workload-simulator)
describes the snapshot, the per-answer model, and the forecasting assumptions.

A controlled-clock probe exercised Anki Desktop 26.09.5 on disposable copies.
It compared native per-answer transitions for new, learning, review, and
relearning cards, including a deck retention override, configured and empty
steps, and rollover. Supplying only `answered_at_millis` yielded a 3-day
interval where the controlled clock yielded 11 days. Anki also reads the
backend time when building scheduling states. The Linux clock interposer
was used only for the comparison.
[Pinned native answer transition](https://github.com/ankitects/anki/blob/26.09.5/rslib/src/scheduler/answering/mod.rs#L217-L248)
· [Pinned scheduler timing](https://github.com/ankitects/anki/blob/26.09.5/rslib/src/scheduler/mod.rs#L30-L47)

The Py-FSRS comparison matched Anki's stability and difficulty within 0.002
on 21 fixed transitions after aligning elapsed days to Anki's study-day
cutoff. The default and custom-weight fixtures paired 24 grade sequences for
each of four cohorts, with stored native state or a fresh card. Over 90 days,
cutoff-adjusted Py-FSRS totals were within five distinct card-days of Anki
for each cohort. A card studied again on a different day adds another
card-day. Individual days differed because the schedulers can assign
different intervals. The fixture does not establish accuracy for other
histories or predict anyone's actual answer patterns.

Further validation should compare distinct daily cards and answer totals
against more saved cutoffs at multiple forecast horizons. Use only the card
state, settings, and scheduling grades present at each cutoff to initialize
the forecast.
Use later answers to score it. Account for differences in actual
introductions and study timing before interpreting errors or changing how
grades are drawn.
