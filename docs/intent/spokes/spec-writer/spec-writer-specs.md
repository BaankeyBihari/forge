# Spec Writer — EARS Specs

Design: `spec-writer-design.md`. Implementation: `reference/skills/forge-spec-writer/SKILL.md`.

Every spec here describes what the `forge-spec-writer` skill tells the spec writer to do. Deferred (`[D]`) until the sandbox scenario run checks them: no automated test can verify what a skill tells an agent to do.

## Inputs

- [D] **SPOKE-SPEC-INPUT-001**: The `forge-spec-writer` skill shall tell the spec writer to start its plan from `shape.md` in `context_refs`, refining its approach and expected paths where the design work shows they need it.
- [D] **SPOKE-SPEC-INPUT-002**: The `forge-spec-writer` skill shall tell the spec writer to do its mode's spec work even when `shape.md` records that none is needed, since the user may reverse the planner's call without `shape.md` changing.

## Modes

- [D] **SPOKE-SPEC-MODE-001**: When dispatched with mode `strict`, the `forge-spec-writer` skill shall tell the spec writer to complete exactly the LID stage its phase names — `PLAN_S1` the HLD, `PLAN_S2` the LLDs, `PLAN_S3` the EARS specs, `PLAN_S4` the edge audit — following the `linked-intent-dev` skill's phase of the same content.
- [D] **SPOKE-SPEC-MODE-002**: The `forge-spec-writer` skill shall tell the spec writer in mode `strict` to return `STAGE_COMPLETE` from `PLAN_S1` through `PLAN_S3` and `READY_FOR_QA` from `PLAN_S4`.
- [D] **SPOKE-SPEC-MODE-003**: When dispatched with mode `auto`, the `forge-spec-writer` skill shall tell the spec writer to complete every remaining LID stage in order in one dispatch and return `READY_FOR_QA`.
- [D] **SPOKE-SPEC-MODE-004**: The `forge-spec-writer` skill shall tell the spec writer in mode `auto`, when re-dispatched after a council ruling, to go through every LID stage again in order, keeping what still holds under the ruling and completing or changing the rest.
- [D] **SPOKE-SPEC-MODE-005**: When dispatched with mode `naive`, the `forge-spec-writer` skill shall tell the spec writer to write `PLAN.md` at the repository root with the goal, the approach, the scope patterns, the tests to write, and open items, replacing any existing `PLAN.md`, and to return `READY_FOR_QA`.
- [D] **SPOKE-SPEC-MODE-006**: When dispatched with mode `repair`, the `forge-spec-writer` skill shall tell the spec writer to change the specs or the plan as the findings or `delta` in `notes` say and return `REPAIR_COMMITTED`, with `scope.assigned` when the change alters which paths the plan touches.

## Stages

- [D] **SPOKE-SPEC-STAGE-001**: The `forge-spec-writer` skill shall tell the spec writer to commit each LID stage's output separately with that stage's `Forge-Stage`, using `forge_spoke.py commit --stage` in mode `auto`.
- [D] **SPOKE-SPEC-STAGE-002**: The `forge-spec-writer` skill shall tell the spec writer, when a stage needs no change, to commit nothing for it and say so in the summary.
- [D] **SPOKE-SPEC-STAGE-003**: The `forge-spec-writer` skill shall tell the spec writer to land the edge audit's resolutions as narrowing edits to the EARS specs within stage 4.

## Forks

- [D] **SPOKE-SPEC-FORK-001**: The `forge-spec-writer` skill shall tell the spec writer in modes `strict`, `auto`, and `naive`, when a requirement has more than one plausible reading that the task, the shaping, the issue, and the repository do not settle, to return `CONCERNS` with each reading and its consequences in `escalation.details`, and never to choose a reading itself.
- [D] **SPOKE-SPEC-FORK-002**: The `forge-spec-writer` skill shall tell the spec writer in modes `strict`, `auto`, and `naive` to commit the work finished before a fork, before returning `CONCERNS`.
- [D] **SPOKE-SPEC-FORK-003**: The `forge-spec-writer` skill shall tell the spec writer in mode `repair` to return `ERROR` describing a fork it finds, instead of `CONCERNS`.
- [D] **SPOKE-SPEC-FORK-004**: When re-dispatched in mode `strict`, `auto`, or `naive` after an approved council ruling, the `forge-spec-writer` skill shall tell the spec writer to apply the option whose label the `council_decisions` entry for the ruling's blocker holds in `option`, as the decision matrix describes that option, reading the matrix for its reasons.
- [D] **SPOKE-SPEC-FORK-005**: When re-dispatched in mode `strict`, `auto`, or `naive` after an approved council ruling, the `forge-spec-writer` skill shall tell the spec writer that the decision matrix of that ruling is the last entry of `context_refs`, and that its file name, `council/<blocker id>-matrix-<timestamp>.md`, names the blocker whose `council_decisions` entry holds the approved option.
- [D] **SPOKE-SPEC-FORK-006**: The `forge-spec-writer` skill shall tell the spec writer, when re-dispatched in mode `strict`, `auto`, or `naive` after an approved council ruling, that `notes` hold the blocked dispatch's `notes`, when it had any, followed by the approved option's `delta`, when the council gave one, and to apply that `delta` as a change to the request those earlier `notes` make.
- [D] **SPOKE-SPEC-FORK-007**: The `forge-spec-writer` skill shall tell the spec writer, when re-dispatched in mode `strict`, `auto`, or `naive` after an approved council ruling whose approved option has an empty `delta`, to apply that option from the decision matrix alone, together with the blocked dispatch's `notes` and the user's text per SPOKE-SPEC-FORK-008 when `notes` carry either.
- [D] **SPOKE-SPEC-FORK-008**: The `forge-spec-writer` skill shall tell the spec writer that after an approved council ruling or findings sign-off, mode `repair` included, `notes` may end with the user's own text, and to apply it as what the user asks beyond the option or finding, holding to it where the two conflict.

## Scope and revisions

- [D] **SPOKE-SPEC-SCOPE-001**: The `forge-spec-writer` skill shall tell the spec writer to return with `READY_FOR_QA` a `scope.assigned` of path patterns, in the gate's glob syntax, naming the areas the plan expects to change and covering every test and production path it expects to add or change, without plan paths, and to return an empty list when the plan changes only plan paths.
- [D] **SPOKE-SPEC-SCOPE-002**: The `forge-spec-writer` skill shall tell the spec writer to name in the summary of a `READY_FOR_QA` envelope, with its path, every edit to a test or production path the plan as a whole makes that no test will check, not only those the current dispatch added, such as an `@spec` tag, a comment, or prose in a profile or skill reference.
- [D] **SPOKE-SPEC-REV-001**: When re-dispatched after `revise`, the `forge-spec-writer` skill shall tell the spec writer to change what the user's `notes` ask for and commit each change under the stage it belongs to.
- [D] **SPOKE-SPEC-DEFER-001**: The `forge-spec-writer` skill shall tell the spec writer to mark with `D` each spec whose behavior no automated test can verify, and to state in that spec file why it is deferred.

## The user's requests

- [D] **SPOKE-SPEC-REQ-001**: The `forge-spec-writer` skill shall tell the spec writer in modes `strict` and `auto` to make the change a request in `invoke.user_notes` asks of the design, the specs, or the plan in the first dispatch that finds the change not yet made, a repeat after an `ERROR` included, before that dispatch's own stage's work, and to commit it with `--stage` naming the stage it belongs to.
- [D] **SPOKE-SPEC-REQ-002**: The `forge-spec-writer` skill shall tell the spec writer to cover a request in `invoke.user_notes` for a test or for production code in the plan where it needs a spec or widens the scope, and otherwise to leave it to QA and dev.
- [D] **SPOKE-SPEC-REQ-003**: The `forge-spec-writer` skill shall tell the spec writer in mode `naive` to put a test requested in `invoke.user_notes` among the tests to write in `PLAN.md`.

## Boundaries

- [D] **SPOKE-SPEC-BOUND-001**: The `forge-spec-writer` skill shall tell the spec writer to change only `PLAN.md` at the repository root and paths under `docs/`.
- [D] **SPOKE-SPEC-BOUND-002**: The `forge-spec-writer` skill shall tell the spec writer to plan with LID stages only while `config.repo_mode` is `LID`, and never to add LID structure to a repository that has none.
