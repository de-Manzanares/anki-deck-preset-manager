# Coding best practices for AI authors and reviewers

Use these standards to implement and evaluate the change requested by the user. Match the depth of design and verification to the size of the change and the cost of failure. The [software development workflow](AGENTS.md) governs assignments, handoffs, and review decisions.

Apply the [agent model and reasoning policy](AGENT-REASONING.md) when
assigning authors and behavior or code reviewers, including for merges.

## Author

- [ ] **Check fidelity and repository context.** Before editing, compare the brief and any coverage table with the original task wording and applicable clarifications. Resolve discrepancies through [alignment](AGENTS.md#align-the-request). Compare the agreed brief, including its acceptance criteria, with applicable repository instructions, implementation, callers, and tests. Identify behavior that callers rely on and any performance, reliability, or usability requirements that affect the design.
- [ ] **Choose the smallest design that meets the requirements.** Identify the component that owns the behavior and how callers reach it through the normal entry point. Reuse existing language, interfaces, abstractions, and tested components where they fit. Justify each new dependency or extension point with a concrete requirement.
- [ ] **Keep feature UI together.** Keep feature-specific UI and form validation in the feature. Keep Anki hooks and collection open and close handling in session coordination.
- [ ] **Share identical Anki operations.** Reuse native API request construction or failed Undo cleanup when callers need the same behavior. Keep each caller's validation, transaction boundaries, and the conditions that trigger cleanup explicit.
- [ ] **Preserve caller contracts.** Trace affected interfaces and data assumptions. Preserve behavior outside the requested change. Where an operation can fail partway, be retried, or run concurrently, check that the resulting state remains valid.
- [ ] **Make the code readable in context.** Use descriptive names, local conventions, and direct control flow. Explain non-obvious decisions and invariants in comments. Use the existing configuration mechanism for environment-specific values. Follow the [documentation impact check](#documentation-impact) before handoff.
- [ ] **Choose checks that demonstrate the change.** Plan verification before editing. Follow the [test-driven development workflow](AGENTS.md#test-driven-development) for new or changed software behavior, including bug fixes. For a pure refactor, exercise the behavior callers rely on and add or update tests for concrete gaps in regression coverage. For documentation-only changes, run applicable documentation checks.
- [ ] **Produce a verification record.** Follow the [verification workflow](AGENTS.md#implement-and-verify) to identify required checks. Use the documented toolchain for required and additional checks. Use the [verification workspace](#verification-workspace) for the final required checks. Record each check’s command, whether it is required, and whether it passed, failed, or could not run. Note why a check could not run. Inspect warnings even when checks succeed. Fix warnings introduced by the change and rerun affected checks, or record any remaining warning with its location and rationale. Distinguish failures introduced by the change from baseline failures and setup blockers.
- [ ] **Check release impact when applicable.** Keep installation artifacts minimal and deployment automation repeatable. For incremental updates, verify the expected starting version. Verify in a production-like environment, stage higher-risk changes, and document rollback, including data and configuration implications.

## Documentation impact

Check and update only the guidance affected by the change.

- For user-facing changes, check the [README](README.md) and [unreleased notes](RELEASE-GUIDELINES.md#unreleased-changes).
- For setup or verification changes, check the [developer guide](DEVELOPMENT.md) and [CI guidelines](CI-GUIDELINES.md).
- For Anki API or behavior changes, check the [Anki development reference](ANKI-DEVELOPMENT.md).
- For workflow or engineering standards changes, check the [agent workflow](AGENTS.md) and [author and reviewer standards](#coding-best-practices-for-ai-authors-and-reviewers).

## Native Anki compatibility

Support claims about native behavior with Anki documentation, upstream source or a controlled native experiment for the exact Anki release in question. Add-on code and tests alone cannot establish parity. Mark unsupported claims as unverified.

For substantial compatibility work, record the release, source references or experiment setup, expected native behavior, intentional exceptions, observed discrepancies, remaining uncertainty, and checks and results in the [verification record](AGENTS.md#implement-and-verify) or [audit record](AGENTS.md#audit-existing-work).

## Testing

Use the normal entry point and check observable outcomes. Choose representative inputs, meaningful boundaries, and relevant failure paths. For a bug fix, include the triggering condition so the test distinguishes the defect from the corrected behavior. Use the existing test harness and fixtures where they fit. Prefer a fast, isolated test when it can observe the required behavior. Add an integration check when the outcome depends on components working together.

For new or changed software behavior, including bug fixes, repeat this cycle for each agreed behavior:

1. **Red.** Write a focused automated test and run it against the baseline for that behavior, before changing the production code. Confirm the failure comes from the missing or incorrect behavior. Resolve unrelated setup errors before counting a failure as evidence. If the test passes on the baseline, verify that it exercises the intended behavior and that its assertions would detect an incorrect outcome. If the test shows the behavior already exists, record that result and leave production code unchanged. If the test is weak, strengthen it and rerun it against the baseline.
2. **Green.** Make the smallest correct change that satisfies the tested behavior. Rerun the new test and any focused checks needed to verify the change.
3. **Refactor.** Clean up implementation and test code as needed while preserving behavior. Rerun focused checks for the code affected by each refactor.

Record the commands and observed results for the red and green runs and any checks run after refactoring in the verification record. The [verification workflow](AGENTS.md#implement-and-verify) sets the final check requirement before handoff.

An expected baseline failure shows that the test detects the defect or missing behavior, and passing the required checks on the final version remains a condition of readiness.

## Verification workspace

For [final verification](AGENTS.md#implement-and-verify), use a clean checkout of the exact commit or a clean copy of the fixed draft. Start without unrelated edits or stale generated outputs. Use the documented toolchain and any toolchain or dependency versions pinned by the repository.

Reviewers run checks that write files from a scratch copy of the exact reviewed version. Direct generated outputs and caches there when the tool allows it. Avoid shared writable paths that point back into the author’s worktree or the reviewed files.

For either workspace, record the revision and any setup difference that affects the result in the verification record.

## Behavior reviewer

1. **Derive expected behavior independently.** Follow [independent behavior review](AGENTS.md#independent-behavior-review). From the original wording and clarifications, record ordinary cases, material boundaries, failure conditions and expected results, including any bug trigger. Identify uncertainties explicitly.
2. **Check the brief.** Compare the independent record and verbatim requirements with the brief, criteria and any coverage table. Flag omissions, weakened constraints, unsupported additions and material ambiguities through [alignment](AGENTS.md#align-the-request). Retain the original record when documenting resolutions.
3. **Compare observed and expected behavior.** Exercise the change through its normal entry point where feasible. Check whether the tests assert the expected outcomes, including the edge cases that matter to callers.

## Code reviewer

1. **Trace correctness and compatibility.** Read the diff, affected callers, and dependencies against the original task wording and applicable clarifications. Check the brief and any coverage table against those requirements and report discrepancies through [alignment](AGENTS.md#align-the-request). Inspect the data and control flow through relevant failure paths. Identify regressions the change could introduce and determine whether the tests would detect them.
2. **Assess design and maintenance cost.** Use the [author standards](#author) to evaluate implementation choices. Look for avoidable complexity, duplicate behavior, misleading names or comments, and hidden environment assumptions. Judge portability and capacity against supported platforms and expected workloads. For release changes, inspect version assumptions, the verification environment, and rollback.
3. **Verify the highest-risk claims independently.** Check whether the tests exercise the relevant paths and would catch the defect or missing behavior. Look for assertions coupled to implementation details, excessive mocking, and fragile setup. Run focused checks where possible. Distinguish observations from conclusions drawn by reading the code.

The coding guidance draws on Wikipedia’s [Coding best practices](https://en.wikipedia.org/w/index.php?title=Coding_best_practices&oldid=1383227035) and [Test-driven development](https://en.wikipedia.org/wiki/Test-driven_development).
