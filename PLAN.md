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

## New-card workload forecast

This section records the original interval-sampling design. See
[Predicted Daily Load](#predicted-daily-load) for the current controls and
[Native FSRS forecast](#native-fsrs-forecast) for the planned scheduling model.

Show how introducing new cards changes the projected workload over a
user-selected number of Anki study days. Start from a read-only snapshot of
the active collection's due dates, review history, deck and preset assignments,
daily new-card rates, and unseen cards. Keep all simulated answers and due-date
changes in memory.

### Build the forecast

1. For each preset, pool the history of cards in all decks using that preset
   at the start of the run. For each card, count real graded answers that
   affect scheduling in chronological order, including each same-day answer.
   Exclude manual rescheduling and practice that leaves scheduling unchanged.
   For each completed answer count, turn the recorded next intervals into an
   empirical probability distribution by dividing the frequency of each
   interval by the number of observations at that count. Preserve day- and
   second-based intervals in their recorded units. Freeze these distributions
   for the whole run.
   [Anki statistics](https://docs.ankiweb.net/manual/stats#today) ·
   [Anki 26.09.5 review-log fields and helpers](https://github.com/ankitects/anki/blob/26.09.5/rslib/src/revlog/mod.rs#L32-L122)
2. Seed previously studied cards with their completed answer counts and their
   actual due dates, interpreted according to their Anki queues. Start each
   introduced card with zero completed answers and simulate its first answer
   on its introduction day. Process due events in order within the forecast.
   Each simulated answer advances that card's count by one, draws a positive
   delay from its preset's distribution for the new count, and schedules the
   next answer. If the new count has no positive delay, draw from the closest
   count with a positive delay in the same preset, choosing the lower count
   on a tie. With no usable delay anywhere in the preset, include the current
   answer and omit later returns for that card. Use Anki's study-day boundary
   to process repeats before advancing to the next day. Use only real answers
   to build the distributions.

### Controls and chart

- **Introduce new cards.** Choose no decks, selected decks, or all decks.
  Introduce unseen cards from the chosen decks at their daily new-card rates,
  limited by each deck's remaining supply. Introduce each card only once.
  Introduction sources follow the workload selection by default. The user can
  choose sources independently by deck, preset, or collection, or turn them off.
- **Show workload for.** Choose selected ordinary decks, selected presets, or
  the collection. A deck selection is direct and a preset selection is the
  union of its direct ordinary assignments. Both controls leave the preset
  history pools unchanged.
- **Forecast length.** Choose 1 to 60 Anki study days starting today. The
  default is 14 days.
- **New-card rate preview.** Compare a proposed shared preset rate, a This deck
  override for selected decks, or clearing overrides. Use an active Today only
  value on the first forecast day and the ongoing rate on later days.

Use Anki Desktop's bundled Future Due renderer inside the forecast window
with the day's total distinct cards as the native bar height. Use the
projected workload with zero introductions in the native bar color. Build that baseline by simulating forward from the current due dates.
Stack colored tips for workload from the selected introductions and show
first introductions and follow-ups separately in the day detail. Use the
same simulated workload for previously studied cards in the base and the
comparison so the tips isolate the added cohort.

The proposed bar unit is distinct cards per study day. A new card counts once
as an introduction on its first day, even if it takes several answers that
day. On later days it can count once per day as a follow-up. Keep every
answer event in the simulation and decide separately whether to show answer
totals in the day detail. Missing usable preset history is recorded only in
internal diagnostics, with no chart alert.

### Worked example

French and Spanish share a preset. Its pooled first-answer history has two
one-day intervals and one two-day interval, so the one-day draw has probability
two thirds. Its second-answer history yields a three-day delay. The user
introduces new cards from French and views the whole collection. One unseen
French card gets its first answer on Monday and draws one day. Its second
answer is due Tuesday and draws three days, placing its third answer on Friday.
That card adds one introduction to Monday's bar and one follow-up to both
Tuesday's and Friday's bars. The base on each day still includes the work
projected from previously studied French and Spanish cards.

### Implementation stages

1. Read an active-collection snapshot and verify which review-log entries
   represent graded answers that affect scheduling. Build per-preset interval
   distributions and test their counts and probabilities with a small fixture.
2. Build the forward simulation with controlled draws in tests. Verify the
   zero-introduction baseline, same-day repeats, and daily introduction rates
   when decks have more or fewer unseen cards than their rates allow.
   Backtest daily counts over short horizons from saved collection snapshots.
   Use only the card state, deck settings and assignments, and real answer
   history available at each cutoff. Use later answers only to score the
   forecast.
3. Add independent scope and length controls, stacked bars, and per-day detail.
   Verify the forecast in a disposable Anki Desktop profile, including that
   the forecast leaves real due dates and review history intact.

### Acceptance criteria

- Two qualifying historical answers on the same study day contribute to two
  successive answer counts. Two simulated answers on a card's introduction
  day advance its count twice and the day's tip shows one introduced card.
- A fixture with two one-day delays and one two-day delay at the same answer
  count yields probabilities of two thirds and one third. Running simulated
  answers leaves those probabilities unchanged.
- With the example's draws, a Monday introduction produces follow-ups on
  Tuesday and Friday. A forecast ending Thursday omits Friday.
- With two decks sharing a preset, both sets of eligible history contribute
  even when only one deck introduces cards or is shown. Selecting one deck
  to introduce cards adds tips only for its cards, and switching the view
  between one deck and the collection leaves the introductions unchanged.
- With zero introductions, the chart shows only the simulated workload from
  previously studied cards, including their projected later due dates.
- A deck with two unseen cards and a daily rate of five introduces both on
  its first forecast day and introduces none on later days. Its scheduled
  follow-ups still appear.

### Open decisions

- Decide how to handle incomplete histories, including cards imported with
  partial records or moved between presets.
- Decide whether a parent deck selection includes its descendants for each
  scope and how to handle filtered decks and overlapping selections.
- Decide how to apply native deck and preset limits, today's overrides,
  parent limits, review caps, and overdue work. Verify the intended rules
  against Anki when defining how much work the chart projects on each day.
- Choose a default and maximum forecast length, and decide how to communicate
  uncertainty when longer forecasts require many simulated answers.

## Predicted Daily Load

[Predicted Daily Load](README.md#predicted-daily-load) uses one collection-wide
chart of distinct cards per Anki study day. It keeps Anki's native Future Due
axes and study-day labels, with previously studied cards in the simulated base
and separate tips for first introductions and later follow-ups.

### Controls and loading

The Desktop acceptance checks cover the following behavior.

1. **Whole collection and one introduction source.** Choose **None** or one
   top-level ordinary deck. Its unseen cards and those of its ordinary
   subdecks share a single pool. Take cards from the root and then its
   descendants in path order, using each card's owning preset for its
   follow-ups. The simulation pools qualifying history by preset across
   the collection.

   Verify with a parent, child, deeper descendant, similarly named root,
   and filtered deck. Selecting the parent draws unseen stock from the
   parent and both descendants. Verify that an empty root still draws
   from its descendants and that cards from a subdeck with a different
   preset follow that preset's observed intervals. Scheduled work from
   unrelated ordinary decks still contributes to the baseline.

2. **Introductions per day.** The scenario uses a nonnegative whole-number
   rate that starts at zero and applies once to the combined unseen-card pool.
   With no source or a zero rate, the chart shows the no-new-card baseline.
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

3. **One- and three-month views.** Offer inline **1 month** (31 study days,
   the default) and **3 months** (90 study days) radio choices. Both start today
   according to Anki's study-day boundary. Hover over a bar or focus the chart
   and use the arrow keys to inspect the date and load breakdown on the chart.
   Use the native Future Due title for section lookup and set the visible
   forecast heading independently.

   Verify that the default shows study-day offsets 0–30 and switching to
   **3 months** shows offsets 0–89. Confirm that the chart displays
   **Predicted Daily Load** after the first render and after changing the
   horizon. Check that the native axes, study-day labels, and bar details
   agree at both horizons, including around rollover. Open ordinary Anki
   Stats and verify that its Future Due heading is intact.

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

5. **Average daily workload.** Show the projected daily card count alongside
   the no-new-card baseline and their ratio. Average over all 31 or 90 study
   days, including zero days. Use the same distinct card counts as the bars.
   With a zero baseline, show the projected average and **No baseline for
   comparison**. Show the summary once the current chart is ready.

   Verify the displayed comparison against both horizons, including sparse
   counts and a zero baseline. Verify that the multiplier is computed before
   rounding the averages. Hold the current chart acknowledgement and confirm
   the previous summary remains hidden while loading and after a render error.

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
   cache across forecast dialog openings. Cache the snapshot and history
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

## Native FSRS forecast

Use Anki's native FSRS scheduling transitions to project previously studied
cards and new introductions in [Predicted Daily Load](#predicted-daily-load).
Keep the collection-wide baseline at zero introductions and apply the scenario
rate once to the selected top-level deck and its ordinary descendants. Each
introduced card uses its own deck's effective settings and starts in the native
new-card state with an empty review history.

### Snapshot and simulated answers

1. Snapshot each eligible card's actual queue and due value at the forecast
   cutoff, including the distinction between timestamp-based and study-day
   queues. Preserve that first due event. Process already-due work on the first
   forecast day. Resolve the effective FSRS parameters and desired retention
   from the card's current deck and preset, using the deck's desired-retention
   override when enabled. Capture the preset's learning and relearning steps,
   including empty lists, and the other inputs needed by the native transition.
2. Initialize previously studied cards from valid stored native memory state,
   or reconstruct it with Anki's native rules from real scheduler-affecting
   review history through the cutoff. Preserve the real last-review timing and
   other queue state needed for the next transition. Apply each historical
   answer at most once, including any answer already represented in stored
   memory state. Keep real card data and history frozen and read-only.
3. At each simulated event, draw **Good** with probability equal to the card's
   effective desired retention and **Again** with the remaining probability.
   Use separate provisional assumptions for first exposure, learning,
   relearning, and early, on-time, and overdue review. The first model uses
   the same probability rule for all of them. Desired retention still enters
   the native scheduler as a scheduling target.
4. Apply the native transition for the chosen grade. In initial learning,
   **Good** advances or graduates the card and **Again** stays in learning
   at the step Anki selects. A lapse in review enters relearning when steps
   are configured. **Again** can repeat or restart relearning and **Good**
   advances it or returns the card to review. With empty steps, use the
   native FSRS decision for the next due time. Record the answer timestamp,
   grade, resulting state, queue, and interval in that simulation branch
   and use them for the next event. Use native
   queue and review-log classifications to distinguish first exposure,
   learning, relearning, and review answers. Process same-day repeats as
   separate answers that advance native state. Count a card once per Anki
   study day in the workload chart, including on its introduction day.
   [Anki manual on learning and relearning steps](https://docs.ankiweb.net/manual/deck-options#learning-and-relearning-steps)

### Feasibility on Anki 26.09.5

A Linux test process with its own controlled clock ran native Good and Again
transitions on disposable copies of a fixture collection. It reproduced the
native due values, queues, memory state, and review-log classifications for
new, learning, review, and relearning cards. The probe crossed study-day
rollover, compared configured and empty steps, and observed a change in the
interval when the deck's desired retention overrode the preset's. A stored
memory state and one reconstructed from the fixture's review history produced
the same results across a lapse, a repeat, and graduation. Review-log entries,
deck counters, sibling burying, and leech suspension stayed in the copies.
The closed source database's checksum was unchanged.

The same future Good answer gave an 11-day interval with the test clock and a
3-day interval with only the answer timestamp supplied. The scheduler also
reads the backend clock for elapsed time, rollover, and timestamp-based due
values. The pinned Python interface has no event-time input for obtaining
scheduling states. Load balancing depends on the scheduler's built queues,
which the isolated per-card probe did not exercise.

This checkpoint establishes that native transitions work with a controlled
clock. Standard Anki installations remain the compatibility target. Predicted
Daily Load continues using its current projection until Anki exposes a native
scheduler interface that accepts simulated time. The Linux clock shim is a
test tool.
[Pinned native answer transition](https://github.com/ankitects/anki/blob/26.09.5/rslib/src/scheduler/answering/mod.rs#L217-L248) ·
[Pinned scheduler timing](https://github.com/ankitects/anki/blob/26.09.5/rslib/src/scheduler/mod.rs#L30-L47)

### Implementation and validation

1. First, verify that the pinned Anki scheduler can make per-answer
   transitions with controlled timestamps, grades, and settings on isolated
   state. Evaluate a supported callable entry point or a private disposable
   collection for simulation. The aggregate FSRS simulation request has no
   field for a per-event grade stream. Confirm which native calls may write
   and verify isolation of all scheduling, review-log, and statistics changes
   from the active profile. Check how sibling burying, leech suspension, and
   load balancing affect the shared baseline. Record a blocker if neither
   route can meet the isolation and scheduling requirements.
   [Pinned scheduler request and response definitions](https://github.com/ankitects/anki/blob/26.09.5/proto/anki/scheduler.proto#L398-L425)
2. Compare fixed grade sequences and event times against native scheduling in
   a disposable collection on the pinned release. Check the resulting
   memory state, due value, interval, queue, and answer classification after
   every grade. Cover a stored state and a history reconstruction, existing
   learning, relearning and review cards, early and overdue reviews, and a
   new card's first answer. Exercise **Good** and **Again**, a deck override,
   configured and empty learning and relearning steps, and repeats on both
   sides of the study-day boundary. Check that equivalent stored and
   reconstructed starting states give the same results across several grades
   without replaying the last real answer twice.
3. Run the forecast from a snapshot containing a future timestamp-based
   learning card, a future study-day review card, and an overdue card.
   Verify the original queues, the time or study day of each first answer,
   and that the overdue card starts once on day zero. Simulate different
   grade sequences from the same snapshot and verify that a branch's
   simulated grades and states never enter another branch.
4. Verify that identical snapshots and seeds reproduce the same event
   sequences and daily counts. Reuse one previously studied workload across
   scenarios so a change in source or rate affects only introductions and
   their follow-ups. Test a root and descendants with different presets,
   unrelated ordinary decks, and an exhausted unseen pool. Check the
   31- and 90-day chart totals and averages against distinct daily cards.
   Use controlled draws to verify the Good and Again probabilities in every
   phase, including the effect of a deck override.
5. Backtest both horizons on held-out snapshots. Fit or choose any phase
   assumptions using only data available before the validation cutoffs. Use
   later real answers only to score workload and observed grades by phase.
   Compare distinct daily cards and answer totals with the current forecast,
   and note differences in actual introductions or study timing when
   interpreting errors.
6. Before switching the model, decide how the forecast handles FSRS being
   disabled or native state being unrecoverable from available history.
   Exercise both cases on a disposable profile, including imported and
   partial histories and cards moved between presets.
   If the existing projection is used for continuity, track the affected
   cases and their workload separately in validation.
