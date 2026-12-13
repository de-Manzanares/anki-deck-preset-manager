# Agent model and reasoning effort

Use GPT-6.3 Astra where the [workflow](AGENTS.md#choose-a-workflow) allows
delegation. This policy grants no additional authority to delegate.

For each fresh agent, set `fork_turns: "none"` and explicitly pass
`model: "gpt-6.3-astra"` and the selected `reasoning_effort` where supported.
For example, use `reasoning_effort: "high"` for an ordinary software author.
If a setting is unavailable, record the limitation and the actual setting
if known. The surrounding session determines the running administrator’s
model and effort. Repository instructions cannot reliably change them.

## Role defaults

Use `high` for unlisted responsibilities. When one agent combines duties,
use the highest effort required by its active duties.

| Responsibility | Default | Elevated |
| --- | --- | --- |
| Ordinary administration and parallel coordination | `high` | `xhigh` |
| Intention alignment and dedicated merge authorship | `xhigh` | `max` |
| Routine records, check scheduling and documentation-only authorship | `medium` | `high` |
| Software authors, behavior and code reviewers, including both merge reviewers | `high` | `xhigh` |
| Both auditors and the administrator coordinating a [substantial software audit](AGENTS.md#audit-existing-work) | `xhigh` | `max` |

Reserve `low` for purely mechanical lookups and status reports.

## When to change effort

Apply these rules at dispatch and when the work changes. Raise effort for
the affected decision only. Return to the role default as soon as the blocker
clears or the next ordinary task begins.

- Raise routine work to `high` when it requires judgment. If the task becomes
  design, review or adjudication, use the applicable role’s default.
- Use at least `xhigh` for interacting dependencies, ambiguous requirements
  or scope, a new representation with its first substantive use, and
  reviewer disagreements. Apply the same threshold to software architecture
  and interfaces, optimization, migrations, concurrency and changes to
  regression infrastructure.
- Only roles marked for `max` may use it. Reserve it for exceptional decisions
  involving subtle interactions between shared components or a dispute that
  remains unresolved after checking the source. Follow the existing
  [alignment](AGENTS.md#align-the-request) and
  [review](AGENTS.md#review-and-repair) rules throughout.
- No standing role uses `ultra` or `persistent`. Reserve `ultra` for specially
  designated parallel work and `persistent` for separately authorized
  long-running work. Neither is an automatic next step after `max`.

## Changing agents

If the session cannot change an existing agent’s effort, use a fresh agent
when a change is required. The assigning session manages each handoff.

1. Pause the outgoing agent and establish a single owner before work resumes.
   Record the scope, brief version, worktree, branch, exact revision, pending
   edits, source and prerequisite approvals, checks, open findings, repair
   rounds and next action in the [assignment register](AGENTS.md#active-assignment-register).
2. Start the replacement at the selected effort. Give it only the inputs
   allowed for its role and stage under [alignment](AGENTS.md#align-the-request).
   A replacement behavior reviewer repeats the
   [independent pass](AGENTS.md#independent-behavior-review) before receiving
   the brief or other withheld material. Preserve earlier evidence separately.
   Keep [auditors’ reports](AGENTS.md#audit-existing-work) and initial
   [reviews](AGENTS.md#review-and-repair) independent across replacements.
3. Verify the resume point and outstanding prerequisites. Preserve the scope,
   evidence requirements, checks, reviews and stopping rules.

## Record and evaluate

In the [assignment register](AGENTS.md#active-assignment-register), record
each role’s model, initial effort and reason, then each change of agent or
effort, its reason and outcome. Distinguish requested settings from confirmed
ones. Include the blocker and whether escalation resolved it.

Compare similar assignments by role and scope. Track first-pass approval,
blocking findings, repair rounds, defects discovered after approval, elapsed
time and usage where available. Report time and usage per approved assignment,
including the cost of retries, how often assignments required escalation and
what fraction of escalations resolved the blocker.
