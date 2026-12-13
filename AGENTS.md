# Software development workflow

The chat where the user sends prompts is the administrator. It owns the request from intake through delivery. Each assignment has one author who implements the change, verifies it, coordinates review, and makes repairs.

Maintain the shared workflow in this file. Maintain technical standards in [Coding best practices for AI authors and reviewers](coding-best-practices-for-agents.md). Link to the section that owns a rule wherever another step depends on it. Keep component-specific instructions in the component’s own `AGENTS.md` and read any that apply to the files you touch.

Before assigning any role, including alignment, review, audit and merge,
apply the [agent model and reasoning policy](AGENT-REASONING.md).

## Choose a workflow

Use all applicable rows. Repository changes follow [alignment](#align-the-request), [assignment setup](#set-up-the-assignment), [verification](#implement-and-verify), [review](#review-and-repair) and [delivery](#integrate-and-deliver).

| Task | Additional guidance |
| --- | --- |
| Software changes | Follow [test-driven development](#test-driven-development) and select [required checks](CI-GUIDELINES.md#required-local-checks). |
| Documentation only | Choose [documentation checks](CI-GUIDELINES.md#required-local-checks) for the edit. |
| Audit | [Inspect the baseline read-only](#audit-existing-work). Assign repairs separately. |
| Release preparation | [Choose the version](#release-versioning) and [prepare and verify the candidate](RELEASE-GUIDELINES.md#select-the-release-candidate). |
| Publication | With user authorization, follow the selected [GitHub](RELEASE-GUIDELINES.md#publish-on-github) or [AnkiWeb](RELEASE-GUIDELINES.md#publish-on-ankiweb) instructions and [record the release](RELEASE-GUIDELINES.md#record-the-release-and-recover-from-failures). |

## Align the request

- Handle status questions, discussion, and read-only reviews directly. For work that changes the repository, including documentation, configuration, and tests, assign a read-only intention alignment agent. For a mixed request, send the portion that requires changes.
- The original task wording and applicable user clarifications govern the work. A brief helps apply them. Give the alignment agent the original request, clarifications, relevant context and prior decisions.
- The alignment agent and administrator prepare a versioned brief. The agent preserves every requirement, constraint, example and exclusion, adds relevant evidence from documentation, current behavior, tests and callers, and defines observable acceptance criteria. Separate explicit requirements from assumptions and decisions left to the author. Record whether delivery is local or includes a user-authorized GitHub push or pull request.
- For substantial requests, the agent includes a coverage table with one row per requirement or constraint. Map each verbatim passage to the responsible assignment, brief provision, observable outcome and planned check. The agent audits every brief in both directions against the original wording and clarifications. Before assignment the administrator independently checks fidelity and complete coverage across assignments, using the table when required.
- Start authors and reviewers, including merge roles, in fresh contexts without inherited history. Only the administrator and alignment agent may receive the full chat. Pass each role the relevant original task wording and applicable clarifications verbatim, preserving qualifying context, plus only the supporting context needed for the role. Keep these boundaries in records, handoffs and updates. Follow [independent behavior review](#independent-behavior-review) for timing.
- Before assigning an author, the administrator posts the exact agreed brief in the user’s chat. If the brief changes materially, the administrator posts the exact revised brief before affected work resumes. Treat these posts as progress updates and proceed under the usual clarification rules.
- Check for omissions, weakened constraints, unsupported additions and material ambiguities. Pause affected work on any discrepancy. Authors, including merge authors, send discrepancies and unresolved questions to the administrator with evidence and the decision needed. The administrator consults the alignment agent, alone asks the user any remaining focused questions and returns answers to the same agent. If required alignment is unavailable, report the blocker and hold affected changes.
- Handle corrections and follow-ups in the same assignment, reusing the alignment agent when available. Repeat the audit and administrator check on the revised brief and updated coverage table where applicable. The administrator supplies the author with verbatim updates and the revised brief. The author passes them to affected reviewers in the required order. Resume affected work only after resolution, required posting, distribution and affected fidelity checks. Reconfirm affected approvals before integration. Honor pause or stop requests immediately. Unrelated assignments may continue.

## Set up the assignment

1. Select the user-specified integration branch, otherwise use the repository’s established integration branch. Fall back to its default branch. Start from the target’s current commit unless the assignment needs a specific prerequisite revision. Record the target, exact base commit, and any prerequisite revisions before assigning work.
2. Create a dedicated Git branch and worktree for every repository-changing assignment, even a single assignment. Give the author the [original wording and clarifications](#align-the-request), brief, any coverage table, branch, worktree path, exact base commit, integration target, and any prerequisite revisions. Keep the assignment’s changes and commits there. Preserve user changes in existing checkouts. If the target checkout contains unrelated work, use a clean integration worktree when Git permits.
3. For parallel work, define each author’s scope and agree on ownership of shared files and merge order before editing. Track these decisions and [substantive prerequisites](#prerequisites) in the [active assignment register](#active-assignment-register).
4. Divide substantial changes into reviewable checkpoints. Review a new interface, data representation, or shared dependency with its first real use before building on it. Keep each behavior change with the checks that demonstrate it.

**Before the repository has a first commit**, identify the intended integration branch. The administrator records the starting state of every affected destination, including paths that are absent, and creates an isolated orphan worktree for the author to prepare a fixed draft and coordinate both reviews under the [review protocol](#review-and-repair).

Immediately before applying the approved draft, the administrator compares each affected destination with its recorded starting state. If a destination has changed, have the author reconcile the draft with the intervening edits and run the resulting fixed draft through review again. Record the destination state used for reconciliation and compare against it before applying the newly approved draft. Apply the exact approved draft while preserving unrelated local work. If initialization is in scope, the administrator obtains any required user decision before committing the approved starting files and recording the first commit as the base. Continue independent planning while waiting for a decision. The regular branch and merge procedure starts after the first commit.

### Prerequisites

Record the owner of each substantive prerequisite supplied by another assignment. Mark it pending until the required checks pass and the approvals or applicable waivers are recorded under the [review protocol](#review-and-repair). Record the exact commit or fixed draft this review covers. While review is pending, proceed with planning and work that can be done independently. Base dependent work on the recorded revision or verify that the chosen base contains the recorded prerequisite content. Integrate prerequisites before their dependents when landing assignments separately, and keep the same order when preparing a [combined merge candidate](#coordinate-overlapping-or-changed-integrations).

If a prerequisite changes, update the register and notify affected authors and reviewers. Reconcile dependent work against the updated reviewed revision and rerun affected checks and reviews before integration.

## Implement and verify

The author uses the agreed brief and the [author checklist](coding-best-practices-for-agents.md#author) to implement each checkpoint. Identify required checks from the repository instructions, user requirements and agreed brief. Run the full required set on the exact final version in a [clean verification workspace](coding-best-practices-for-agents.md#verification-workspace) before handoff. Record which checks passed, failed, or could not run in the verification record. If repository evidence calls a material requirement into question, return to [intention alignment](#align-the-request).

Reviewers use a [scratch copy](coding-best-practices-for-agents.md#verification-workspace) for checks that write files. Keep the author’s worktree and the reviewed files untouched by those checks.

Use the [CI guidelines](CI-GUIDELINES.md#required-local-checks) to select the
pinned collection and Desktop acceptance checks for the candidate.

### Anki add-on development

Use the [Anki development reference](ANKI-DEVELOPMENT.md) for API details and examples. Apply the [native compatibility standard](coding-best-practices-for-agents.md#native-anki-compatibility) when making or reviewing compatibility claims.

- Distinguish shared preset edits, deck assignments, and deck-specific overrides. Make the affected decks and any material effects on sync or scheduling clear.
- Access the collection only while it is open. Scope deck and preset lookups to the active collection and refresh collection-specific state when the profile changes.
- Use Anki’s native collection APIs and operation wrappers for writes, preserve unrelated preset settings, and use documented hooks for integration. Keep Qt work on the main thread and run long-running collection operations in the background.
- Keep add-on preferences separate from native preset data and assignments. Define the scope of any preference intended to follow a profile.
- Verify each affected change type separately on the relevant Anki release. Use a temporary collection for data checks where practical and a separate desktop test profile for UI and end-to-end checks.

### Test-driven development

For new or changed software behavior, including bug fixes, start behavior review before implementation. During [intention alignment](#align-the-request), the intention alignment agent and administrator express the acceptance criteria as observable outcomes for the ordinary case and any material boundary or failure cases. For a bug fix, identify the triggering condition and the expected result.

Start [independent behavior review](#independent-behavior-review). The author and reviewer agree on coverage. The author sends the agreed cases, expected outcomes, and coverage rationale to the administrator, who records them in the [active assignment register](#active-assignment-register) for use when work resumes or is reassigned. The author sends unresolved questions about intended behavior to the administrator through [intention alignment](#align-the-request).

The author follows the [red–green–refactor cycle](coding-best-practices-for-agents.md#testing) for one behavior at a time, uses focused checks during each cycle, and records the commands and observed results. If a required test cannot run, record it as unrun and follow the readiness rule in [review and repair](#review-and-repair). For pure refactors, check the behavior callers rely on. For documentation-only changes, run applicable documentation checks.

### Independent behavior review

For every behavior reviewer, including a replacement or a
reviewer first appointed at final or merge review, the author first supplies
only the [verbatim requirements and clarifications](#align-the-request) and
relevant baseline context. Have the reviewer record and return independent
cases and expected outcomes before sharing the brief, coverage table, author’s
plan, implementation or prior review conclusions. Then send the identified
brief and any coverage table for [comparison](coding-best-practices-for-agents.md#behavior-reviewer).
Resolve discrepancies through [alignment](#align-the-request) before proceeding.
On revisions, repeat this sequence for affected requirements, sending verbatim
updates before the revised brief or plan. The author sends the independent
record to the administrator, who stores it
alongside any agreed coverage in the [assignment register](#active-assignment-register).

## Release versioning

Use [Semantic Versioning 2.0.0](https://semver.org/) for the add-on. Its compatibility promises cover documented user-facing behavior, supported Anki Desktop releases, and any data formats the add-on persists.

- **During `0.x` development.** The public contract can change. Start at `0.1.0`. For this project, bump the minor version for new features or changes to compatibility, and bump the patch version for backward-compatible fixes.
- **From `1.0.0` onward.** Bump the major version for breaking changes, the minor version for backward-compatible features or deprecations, and the patch version for backward-compatible bug fixes.

Compare the full release candidate with the last released version and use the largest applicable bump. Reset the patch to zero on a minor bump and both the minor and patch to zero on a major bump. Set the canonical `__version__` in [the add-on package](anki_deck_preset_manager/__init__.py). Before releasing, verify that the candidate reports that version and that the README and any release tags or artifact names use the matching add-on version. Keep the contents of a released version fixed. Ship changes under a new version.

Follow the [release package checks](CI-GUIDELINES.md#release-packages) before
publishing.

## Review and repair

Use this protocol for every repository-changing assignment, including merge assignments.

1. **Request two reviews.** The author requests final review from two independent, read-only reviewers. Reuse the [behavior reviewer](coding-best-practices-for-agents.md#behavior-reviewer) who proposed coverage when available, or spawn one if needed. Spawn a [code reviewer](coding-best-practices-for-agents.md#code-reviewer). Follow [independent behavior review](#independent-behavior-review) before sharing final materials. Give both the same [verbatim requirements and clarifications](#align-the-request), identified brief version, any coverage table, exact commit or fixed draft, base and diff when applicable, and verification record, along with any scoped context they need. The behavior reviewer checks that the tests assert the independently derived outcomes as reconciled with the user requirements. The code reviewer checks that the tests exercise the relevant paths and would catch the defect or missing behavior. Keep their initial reviews independent. Each reports directly to the author.
2. **Collect findings.** Each reviewer identifies both the brief version and the exact commit or fixed draft examined in their findings or explicit sign-off. A blocking finding identifies the location, triggering condition, consequence, and expected behavior. Label suggestions and identify material verification gaps.
3. **Repair and recheck.** The author records the disposition of each finding, makes repairs, reruns affected checks, and follows [alignment](#align-the-request) for revisions before sending both reviewers the current brief version and exact commit or fixed draft, with the revised diff when applicable. If either the brief version or the content changes, each reviewer rechecks affected work or explicitly confirms that their earlier approval covers the updated pair. When work spans checkpoints, both reviewers reconcile prior approvals against the final revision. Check coverage across checkpoints, changes to approved work, and effects on dependents. Reopen affected work and confirm which approvals still apply.
4. **Resolve questions and disputed blockers.** Reviewers bring questions to the author. The author uses [intention alignment](#align-the-request) to escalate unresolved questions and disputed blocking findings. The author records the outcome and continues the review loop with both reviewers once the revised brief reaches the affected roles.
5. **Determine readiness.** Repeat repairs and rechecks until required checks pass, blocking findings are resolved, and both approvals cover the same final brief version and exact commit or fixed draft. A failed or unrun required check blocks integration, including application of a pre-commit draft. If a reviewer is unavailable, the author reports the blocker to the administrator and keeps the assignment open unless the user explicitly waives that review. Record any waiver and the review it covers.
6. **Hand off the result.** The author gives the administrator the final brief version, exact final content commit (the fixed draft before the first commit), verification record, and review outcomes, including any waiver. For a merge candidate, include any conflict resolutions.

## Audit existing work

The administrator defines what the audit should establish, records the exact baseline commit or fixed draft, and identifies the scope and any exclusions. Auditors inspect that version read-only and report what they examined, including any gaps, with enough evidence for the administrator to verify each finding.

For substantial software audits, assign two read-only auditors in fresh contexts with the same requirements, baseline revision, scope and exclusions. Each submits a separate report to the administrator before seeing the other’s findings.

- The behavior auditor derives expected outcomes from requirements and [native evidence](coding-best-practices-for-agents.md#native-anki-compatibility) where relevant, then compares them with observable behavior and test assertions.
- The implementation auditor traces entry points, callers, dependencies and failure paths, checking whether tests exercise those paths and detect defects.

The administrator verifies each report against the baseline, consolidates duplicates while retaining both reports’ references, and investigates disagreements against the requirements and evidence. Record the resolution or what evidence is still missing. Only verified findings proceed to repair.

Keep a dated audit record in the existing tracker or assignment record. Include the baseline, scope and coverage, evidence such as file and symbol locations or check results, and the administrator’s verification and disposition of each finding. Record unresolved questions and what would settle them. Close the audit after accounting for the full scope and recording every finding’s disposition. Use verified findings that require repair as inputs to the [assignment workflow](#align-the-request). Track repair and approval separately under the [review protocol](#review-and-repair).

For each repair, give the [alignment agent](#align-the-request) the audited revision, location, trigger, observed behavior and consequence, expected observable outcome and acceptance criteria, and known callers and dependencies.

Preserve the audited baseline and mark the affected scope for re-audit if later changes affect audited work or its substantive dependencies. Record any follow-up audit against the revision and scope actually examined.

## Integrate and deliver

Before integration, including application of a fixed draft, the administrator
checks the exact candidate and verification evidence against the original
wording and applicable clarifications, accounting for every requirement and
constraint in the coverage table when required. Resolve discrepancies through
[alignment](#align-the-request) before proceeding.

Advance the target only when integration is authorized under the agreed
delivery scope. This applies to both direct fast-forwards and dedicated merge
candidates.

Apply the [required local checks](CI-GUIDELINES.md#required-local-checks) to
the exact candidate before advancing the target, including for a local
fast-forward.

### Hold reviewed work

When work is ready and delivery stops at a local commit or awaits confirmation,
record it as **reviewed, held for integration** in the
[active assignment register](#active-assignment-register). Report the approved
commit and the condition for resuming integration. When that condition is met,
verify the recorded approval and current target before choosing an integration
path.

### Fast-forward an unchanged reviewed commit

The administrator may carry forward the source approvals when the exact final
source commit is ready under its workflow, the current target tip is the base
against which that commit was reviewed, the move is a fast-forward, and the
commit covers all work being integrated without any pending changes that require
joint reconciliation. Verify the brief version, required checks, and approvals
or applicable waivers against that exact commit.

When review records are committed after approval, the administrator may
fast-forward to a descendant of the approved commit after verifying that the
entire diff from the approved commit to that descendant only records approvals,
applicable waivers, check results, and the resulting review status for that
approved commit. Apply the same authorization and fast-forward conditions to
the descendant. Use the [review protocol](#review-and-repair) before integrating
a candidate with any other changes.

Advance the target to the verified destination with the recorded tip as a
precondition. Record and report the exact reviewed commit and the exact commit
that landed.

### Coordinate overlapping or changed integrations

After source handoff, use a dedicated merge assignment for integrations that
need a combined candidate or a new reviewed base. As soon as pending assignments
may affect the same behavior, shared files, or substantive dependencies,
identify a merge author and the independent reviewers required by the
[review protocol](#review-and-repair). Record the overlap and proposed merge
order and coordinate affected assignments before landing any of them. Changes
can interact even when Git combines them without a textual conflict.

1. Use [assignment setup](#set-up-the-assignment). Give the merge author the [verbatim requirements and clarifications](#align-the-request) for all affected assignments, the relevant briefs and any coverage tables, the target and its current tip, the verified source commits, their [dependency order](#prerequisites), and the known overlaps. Leave the target untouched while the team prepares and reviews the candidate.
2. The merge author prepares a single candidate in the merge worktree. Work with the source authors to reconcile conflicting edits and interactions, verify that the candidate preserves each assignment's approved outcome, and rerun required checks on the combined result. If integration changes software behavior, including a bug fix, apply [test-driven development](#test-driven-development) to that change.
3. The merge assignment's independent reviewers check the exact candidate under the [review protocol](#review-and-repair). Review the resolutions, affected dependencies, and evidence for the combined behavior. The administrator verifies the candidate, required checks, and approvals or applicable waivers before advancing the target with the recorded tip as a precondition.
4. If the target moves, pause the update and return to the dedicated merge assignment to reconcile, recheck, and review against the new tip. Use this path as well if the target moves during a direct fast-forward attempt.

After integration, delete merged assignment branches when active work no longer
needs them. Before deleting each branch, verify that its changes are in the
integration branch and that no worktree has it checked out. Reconcile the
delivered diff with the requested outcome and report the revision, checks,
review outcomes, and any outstanding limitations.

Throughout the request, give progress updates at meaningful milestones, especially when findings change the plan. Continue through recoverable failures and in-scope repairs. When blocked, report what remains and the information, access, or decision needed to resume.

## Active assignment register

The administrator keeps one durable entry per active assignment in the existing task tracker or assignment record. Otherwise, use the administrator’s persistent task record. Record the scope, author, worktree, branch, base commit, integration target, [prerequisites](#prerequisites), merge order where relevant, current revision, checks, review status, blockers, and next action.

Include [model and effort decisions and outcomes](AGENT-REASONING.md#record-and-evaluate)
for each role in this entry.

For work held for integration, keep the entry open with the exact approved commit and reviewed base, the brief version, check results, approvals or applicable waivers, and the release condition and next action. Update the entry at assignment, scope or dependency changes, handoffs, readiness decisions or reviews, and integration. On resumption, read the entry and verify the recorded branch, revision, and working tree before continuing in the assigned worktree. For a held assignment, also verify the release condition and target tip. Close the entry with the integration revision and any outstanding limitations.
