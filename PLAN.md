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
- On the local `v0.2.0` development branch, **Tools → Rename Presets from
  Deck Names…** previews names for used presets. It suggests full paths
  from the highest assigned deck in each branch, omits presets whose names
  already match a source path exactly, and protects the built-in Default
  preset. Confirmed renames apply in one native Undo step.
  [Rename presets from deck names](README.md#rename-presets-from-deck-names)
- The development branch also includes **Tools → Predicted Daily Load…**.
  The chart compares FSRS study workloads across five horizons, with
  controls for a top-level deck's introduction rate and the saved rates
  of other decks. [User guide](README.md#predicted-daily-load) ·
  [Forecast implementation and checks](#predicted-daily-load)
- The last GitHub release, `v0.1.0`, provides versioned source. Its tagged code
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

## Predicted Daily Load

[Predicted Daily Load](README.md#predicted-daily-load) uses one collection-wide
chart of distinct cards per Anki study day. It keeps Anki's native Future Due
axes and study-day labels, with previously studied cards in the simulated base
and separate tips for first introductions and later follow-ups.

### Controls and loading

The chart starts at the current Anki study day. It offers 31, 90, 180, 270,
and 365 days, with a 31-day default and grouped daily averages on the three
longest horizons. It accepts a nonnegative introduction cap across a
selected top-level deck and its subdecks. With no source selected, the
saved-rate option applies across all ordinary decks. Regular scheduled
study stays in scope across the collection. The user guide describes the
limit and scenario controls. [Predicted Daily Load](README.md#predicted-daily-load)

The no-new and scenario-total trends fit the original daily counts over the
selected horizon, including zeros, using ordinary least squares. The legend
shows signed weekly slopes in cards per study day per week, rounded to one
decimal place. The chart draws one line and legend entry when both fits
coincide. It uses the cards-per-day axis for bars and trend lines.

A valid typed rate applies after one second or on Enter. A rate-only update
keeps the previous complete chart visible and suspends chart readouts
until the current result is drawn. Loading covers collection read,
projection, and renderer readiness. Superseded results and render
acknowledgements cannot publish a frame. A result identical to the
acknowledged chart state can reuse the current chart. Failures for the
active request appear in the status area.

The default Desktop acceptance run exercises the following behavior.

- Chart rendering for all five horizons, including grouped averages,
  resize, pointer and keyboard readouts, a separate ordinary Stats chart,
  and forecast isolation from saved settings, card state, and review history.
- Source choices, including descendant stock under an empty root, saved
  rates with and without a selected source, refresh after source deletion,
  and reset of the scenario controls on reopening.
- Separate and coinciding trend fits, trends extending above bars, clipping
  at zero, and slopes based on original daily counts in grouped views.
- Delayed capture, projection, and paint acknowledgements, plus stale
  results, chart retention while typing, and recovery from capture,
  projection, and rendering failures.
- Rate edits applied by debounce or Enter, refresh after a native saved-rate
  edit and study-cutoff changes, profile isolation, and the FSRS-disabled
  state.

The fast suite covers the simulator, scenario limits, and trend calculations
on pinned Anki. [Developer verification](DEVELOPMENT.md#verify)

### Planned follow-ups

1. **Show the forecast beside the preset browser.** Add a split view with
   the preset browser and forecast chart side by side in the manager window.

2. **Edit new cards per day by deck.** Let users edit individual deck rates
   inline in the preset browser and see their effect on the forecast. Decide
   later whether edits are what-if rates, saved per-deck overrides, or both,
   and when edits take effect.

3. **Set new cards to zero for all decks.** Add an occasional-use
   **Tools → Set New Cards to Zero…** action in the preset manager.
   Preview each shared preset's current and proposed new-card rate,
   including Default and unused presets, and list the **This deck** and
   active **Today only** new-card overrides that will be cleared. Confirm
   to set the shared rates to zero and clear those overrides so every
   ordinary deck inherits zero from its existing preset today and on
   subsequent study days. Preserve preset assignments, review limits,
   and other unrelated settings. Reuse the shared preset-update path
   for the preset edits. If a relevant preset, deck assignment, or
   new-card limit changes, or if the study day rolls over after the
   preview, show a fresh preview and require confirmation again.
   Group a successful batch in one native Undo step. After saving,
   invalidate affected cache entries and refresh the forecast. The
   what-if rate can still preview positive introductions.

   Verify with positive rates on Default, an assigned preset, and an
   unused preset. Include a deck with a positive **This deck** override,
   a deck with a positive **Today only** override, and a deck whose
   positive **This deck** override is masked by an active **Today only**
   limit of zero. Check that the preview lists each override to clear.
   Verify that cancel leaves all settings intact. After confirmation,
   check that all shared rates are zero, the listed overrides are
   cleared, and review limits, assignments, and other settings retain
   their values. Verify that ordinary decks inherit zero immediately
   and after study-day rollover. In a same-day run, verify that one Undo
   restores the original shared rates and overrides, including the active
   **Today only** values. Check the forecast refresh and verify that a
   positive what-if rate can still show introductions. Change a preset
   rate, a deck assignment, or a new-card limit (including **Today only**)
   between preview and confirmation, then repeat across a study-day
   rollover. Each stale attempt writes nothing. Confirm the fresh preview
   and verify that it applies the updated scope.

4. **Reuse within the active profile session.** Keep a bounded in-memory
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
