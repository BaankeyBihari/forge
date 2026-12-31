# Dev — EARS Specs

Design: `dev-design.md`. Implementation: `reference/skills/forge-dev/SKILL.md`.

Every spec here describes what the `forge-dev` skill tells dev to do. Deferred (`[D]`) until the sandbox scenario run checks them: no automated test can verify what a skill tells an agent to do.

## Modes

- [D] **SPOKE-DEV-MODE-001**: When dispatched with mode `stub`, the `forge-dev` skill shall tell dev to write the modules, exported types, and function signatures the test skeletons name, with bodies that raise the language's not-implemented error, and return `STUBS_COMMITTED`.
- [D] **SPOKE-DEV-MODE-002**: When dispatched with mode `full`, the `forge-dev` skill shall tell dev to write production code for everything in scope, run the tests in scope, and return `IMPLEMENTATION_COMPLETE`.
- [D] **SPOKE-DEV-MODE-003**: When dispatched with mode `repair`, the `forge-dev` skill shall tell dev to change production code as the `delta` or finding in `notes` says, and to apply the user's own text that may follow it after an approved council ruling or findings sign-off as what the user asks beyond the `delta` or finding, holding to it where the two conflict, and to return `REPAIR_COMMITTED`, or `ERROR` describing a test or contract that stands in the way.
- [D] **SPOKE-DEV-MODE-004**: When dispatched with mode `full` while `lifecycle.spec_work` is `false`, the `forge-dev` skill shall tell dev to work from `task.md` and `shape.md` in `context_refs`, whatever spec call `shape.md` records, change the production paths of `assigned_scope`, and run the whole test suite in place of the tests in scope, so the change leaves the existing tests passing.

## Implementation

- [D] **SPOKE-DEV-IMPL-001**: The `forge-dev` skill shall tell dev in a LID repository to annotate the entry point of each specified behavior with `@spec` and its EARS IDs.
- [D] **SPOKE-DEV-IMPL-002**: The `forge-dev` skill shall define the tests in scope as the test files matching `assigned_scope` and the tests citing a workstream spec whose behavior the plan places in those patterns.
- [D] **SPOKE-DEV-IMPL-003**: The `forge-dev` skill shall tell dev in mode `full`, when tests in scope still fail and dev finds no test at fault, to return `IMPLEMENTATION_COMPLETE` with the failing tests and what it tried in the summary.
- [D] **SPOKE-DEV-IMPL-004**: The `forge-dev` skill shall tell dev to name failing tests outside scope in the summary.
- [D] **SPOKE-DEV-IMPL-005**: The `forge-dev` skill shall tell dev to keep partial human implementations verbatim and complete around them.

## Escalations

- [D] **SPOKE-DEV-ESC-001**: The `forge-dev` skill shall tell dev in mode `stub` or `full`, except while `lifecycle.spec_work` is `false`, when a test asserts something the specs do not require or contradicts them, to commit valid progress and return `TEST_CHANGE_REQUESTED` with `escalation.details` naming the test, what it asserts, and the change needed.
- [D] **SPOKE-DEV-ESC-002**: The `forge-dev` skill shall tell dev in mode `stub` or `full`, when tests and specs or two tests demand incompatible interfaces, to commit valid progress and return `CONTRACT_MISMATCH` with `escalation.details` naming both sides.
- [D] **SPOKE-DEV-ESC-003**: The `forge-dev` skill shall tell dev to request approval with `HUMAN_CODE_CHANGE_REQUESTED` before changing a protected human-authored line, as the `forge-spoke` skill describes.
- [D] **SPOKE-DEV-ESC-004**: When dispatched with mode `full` while `lifecycle.spec_work` is `false`, the `forge-dev` skill shall tell dev, when an existing test cannot pass with the change `shape.md` describes made correctly, to commit valid progress and return `TEST_CHANGE_REQUESTED` with `escalation.details` naming the test, what it asserts, and the change needed.
- [D] **SPOKE-DEV-ESC-005**: When dispatched with mode `full`, whatever `lifecycle.spec_work` is, the `forge-dev` skill shall tell dev, when a test requested in `invoke.user_notes` does not exist and no approved council ruling set the request aside, to finish and commit the production code and return `TEST_CHANGE_REQUESTED` with `escalation.details` naming the missing test and what it should assert.
- [D] **SPOKE-DEV-ESC-006**: When dispatched with mode `stub`, the `forge-dev` skill shall tell dev to leave a test requested in `invoke.user_notes` to QA's full pass and not to escalate it.

## Boundaries

- [D] **SPOKE-DEV-BOUND-001**: The `forge-dev` skill shall tell dev to change only paths of the production path class and never to create, edit, skip, or delete a test.
