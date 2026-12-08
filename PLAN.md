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
- In the development checkout, **Tools → Rename Presets from Deck Names…**
  previews proposed names for used presets in the current profile. It groups
  source decks by direct assignment, protects the built-in Default preset, and
  applies confirmed renames in one native Undo step.
  [Rename presets from deck names](README.md#rename-presets-from-deck-names)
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

The Desktop acceptance checks cover the following behavior.

1. **Introduction sources.** Choose **None** or one top-level ordinary deck,
   or check **All top-level decks**. Each root pools its own unseen cards
   and those of its ordinary subdecks. Draw from the root and then its
   descendants in path order. In all-deck mode the roots take turns in
   source list order, continuing across study days and skipping exhausted
   pools. Each card uses its owning preset and the effective desired
   retention of its deck.

   Verify with a parent, child, deeper descendant, similarly named root,
   and filtered deck. Selecting the parent draws unseen stock from the
   parent and both descendants. Verify that an empty root still draws
   from its descendants and that cards from a subdeck with a different
   preset follow that preset's FSRS settings. Scheduled work from
   unrelated ordinary decks still contributes to the baseline. Check that
   all-deck mode starts off and disables the picker while active. Unchecking
   it restores the prior source, or **None** if that deck was removed.

2. **Introductions per day.** The scenario uses a nonnegative whole-number
   rate that starts at zero and applies once across the selected source or
   all the roots together. With no source selected and all-deck mode off, or
   with a zero rate, the chart shows the no-new-card baseline.
   The rate stays in the dialog. The separate **Edit New-Card Rates…** manager
   action saves shared preset rates and single- or multiple-deck overrides.

   Verify that a rate of two with three unseen cards adds two introductions
   today and one on the next study day, with later bars showing only any
   follow-ups from that cohort above the base. Changing the rate to zero
   clears the tips. Closing and reopening resets the input. Compare the
   collection's limits, due dates, and review history before and after
   changing the input. Verify that the separate editing workflow can still
   save a shared preset rate and set or clear overrides for one deck or
   multiple decks.

3. **Forecast horizons.** Offer inline **1 month**, **3 months**,
   **6 months**, and **9 months** radio choices for 31, 90, 180, and 270
   study days. Default to **1 month**. Each range starts today according
   to Anki's study-day boundary. Show one bar per day at 1 and 3 months,
   two-day average bars at 6 months, and five-day average bars at
   9 months. Hover or use the arrow keys to inspect each bar's dates and
   workload. Use Anki's Future Due title to locate the native section
   and set the forecast heading independently.

   Verify the first and last dates at all four horizons, including
   around rollover. Check that the average counts in grouped bars agree
   with the left axis and detail. Confirm the **Predicted Daily Load**
   heading after the first render and after changing the horizon. Open
   ordinary Anki Stats and verify that its Future Due chart is intact.

4. **Loading and chart readiness.** Show a visible loading indicator while
   the current request is pending, computing, or waiting for the native
   renderer to report that the chart is ready. Apply results and render
   acknowledgements only for the latest request in the current profile
   session. If the mounted chart already has the same acknowledged data, it
   is ready immediately. On failure, clear loading and show the error for the
   current request.

   Verify by delaying computation and then delaying the native chart
   acknowledgement. The indicator stays visible through both waits.
   Complete requests out of order after changing the controls or switching
   profiles and verify that only the current request can update the chart
   or clear its loading state. Exercise repeat data, computation failure,
   and render failure.

5. **Daily workload trends.** Draw ordinary least-squares lines for the
   baseline and the total, including introductions and follow-ups. Fit the
   original daily counts over the selected horizon, including zero days
   and days shown in grouped bars. Use the left cards-per-day axis. In the
   legend, show each signed weekly slope to one decimal place in cards/day
   per week. Show one line and slope when the fits coincide. Keep the native
   cumulative plot and its right axis out of the forecast.

   Verify sparse, coinciding, and zero-count fits, and check that equal slopes
   with distinct intercepts still have two labels. Check that the lines
   follow the day's position on the horizontal axis, stay visible above the
   tallest bar when the fit extends higher, and clip at zero. Verify that
   slope values use the original fits when drawing clips a line or groups
   the bars. Hold the current chart acknowledgement and confirm the previous
   fit stays hidden while loading and after a render error.

### Planned follow-ups

1. **Set all preset new-card rates to zero.** Add a button that previews
   each shared preset's current rate and proposed zero, including Default
   and unused presets. Identify decks whose **This deck** or active
   **Today only** limits could still allow new cards and indicate whether
   that is possible today, on later days, or both. Only the shared preset
   new-card rates are written. Deck overrides, Today-only limits, review
   rates, and deck assignments stay in place, so this action can leave
   some decks able to introduce new cards. Reuse the guarded rate-save and
   preset-update paths. If relevant presets, deck assignments, or limits
   change or the study day rolls over after the preview, show a fresh
   preview and require confirmation again. Group a successful batch in
   one native Undo step. After saving, invalidate the affected cache entries
   and refresh the chart. The what-if rate can still preview a positive
   number of introductions.

   Verify with positive rates on Default, an assigned preset, and an
   unused preset. Preview a positive deck override and a positive
   Today-only limit and check their timing. With a positive deck override
   and an active Today-only limit of zero, verify that the preview shows
   introductions are possible on later days only. Cancel and confirm
   separately, then check the saved rates, deck overrides, Today-only
   limits, review rates, and assignments.
   Check that the chart refreshes and can still preview introductions at a
   positive what-if rate. Restore the previous rates with one Undo. Change
   a preset rate, a deck assignment, or a deck limit (including Today only)
   between preview and confirmation, then repeat across a study-day
   rollover. Each stale attempt writes nothing and requires confirmation
   of a fresh preview.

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

Validate against more saved cutoffs and compare distinct daily cards and
answer totals at both ranges. Use only the card state, settings, and
scheduling grades present at each cutoff to initialize the forecast.
Use later answers to score it. Account for differences in actual
introductions and study timing before interpreting errors or changing how
grades are drawn.
