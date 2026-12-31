# Planner — EARS Specs

Design: `planner-design.md`. Implementation: `reference/skills/forge-planner/SKILL.md`.

Every spec here describes what the `forge-planner` skill tells the planner to do. Deferred (`[D]`) until the sandbox scenario run checks them: no automated test can verify what a skill tells an agent to do.

## Shaping

- [D] **SPOKE-PLAN-SHAPE-001**: When dispatched with mode `shape`, the `forge-planner` skill shall tell the planner to read the task, the scout's brief when `context_refs` name the `scout/` directory, and the code the change would land in, then write `shape.md` in the workstream's state directory and return `SHAPE_READY`.
- [D] **SPOKE-PLAN-SHAPE-002**: The `forge-planner` skill shall tell the planner in mode `shape` to commit nothing and change no file in the worktree.
- [D] **SPOKE-PLAN-SHAPE-003**: The `forge-planner` skill shall tell the planner in mode `shape` to write `shape.md` as Markdown holding the approach, the repository path patterns the change is expected to touch, and the spec call with its reason.
- [D] **SPOKE-PLAN-SHAPE-004**: The `forge-planner` skill shall tell the planner in mode `shape` to write `shape.md` whole on every dispatch that returns `SHAPE_READY`.
- [D] **SPOKE-PLAN-SHAPE-005**: The `forge-planner` skill shall tell the planner in mode `shape`, when `context_refs` name an earlier `shape.md`, to start from it and change what `notes` ask for.
- [D] **SPOKE-PLAN-SHAPE-006**: The `forge-planner` skill shall tell the planner in mode `shape` to leave `shape.md` as it was when returning `CONCERNS` or `ERROR`.
- [D] **SPOKE-PLAN-SHAPE-007**: The `forge-planner` skill shall tell the planner to return with `SHAPE_READY` a boolean `spec_needed`, a one-line `spec_reason`, and a `scope.assigned` of the expected path patterns in the gate's glob syntax.
- [D] **SPOKE-PLAN-SHAPE-008**: The `forge-planner` skill shall tell the planner in mode `shape`, while `config.repo_mode` is `LID`, to set `spec_needed` to `false` only when the change is purely non-logic (typos, comments, formatting) and to `true` otherwise.
- [D] **SPOKE-PLAN-SHAPE-009**: The `forge-planner` skill shall tell the planner in mode `shape`, while `config.repo_mode` is not `LID`, to set `spec_needed` to `false` only when the repository's docs state no spec convention a change of this kind must follow and the change adds or alters no behavior, however many files it touches, and to `true` otherwise.
- [D] **SPOKE-PLAN-SHAPE-010**: The `forge-planner` skill shall tell the planner in mode `shape` to set `spec_needed` to `true` whenever an expected path is a test path or a plan path, or the change needs new tests, whatever the repository kind.

## Repairs

- [D] **SPOKE-PLAN-REPAIR-001**: When dispatched with mode `repair`, the `forge-planner` skill shall tell the planner to apply the shaping fixes in `notes` by rewriting `shape.md` whole, to commit nothing, and to return `REPAIR_COMMITTED`.
- [D] **SPOKE-PLAN-REPAIR-002**: The `forge-planner` skill shall tell the planner in mode `repair` to return a non-empty `scope.assigned` of production paths only with `REPAIR_COMMITTED` when the repair changes the expected paths while `lifecycle.spec_work` is `false`, and never while `lifecycle.spec_work` is not `false`.

## Forks

- [D] **SPOKE-PLAN-FORK-008**: The `forge-planner` skill shall tell the planner in mode `shape`, when a requirement has more than one plausible reading that the task, the issue, and the code do not settle, to return `CONCERNS` with each reading and its consequences in `escalation.details`, and never to choose a reading itself.
- [D] **SPOKE-PLAN-FORK-003**: The `forge-planner` skill shall tell the planner in mode `repair` to return `ERROR` describing a fork it finds, instead of `CONCERNS`.
- [D] **SPOKE-PLAN-FORK-004**: When re-dispatched in mode `shape` or `propose` after an approved council ruling, the `forge-planner` skill shall tell the planner to apply the option whose label the `council_decisions` entry for the ruling's blocker holds in `option`, as the decision matrix describes that option, reading the matrix for its reasons.
- [D] **SPOKE-PLAN-FORK-005**: When re-dispatched in mode `shape` or `propose` after an approved council ruling, the `forge-planner` skill shall tell the planner that the decision matrix of that ruling is the last entry of `context_refs`, and that its file name, `council/<blocker id>-matrix-<timestamp>.md`, names the blocker whose `council_decisions` entry holds the approved option.
- [D] **SPOKE-PLAN-FORK-006**: The `forge-planner` skill shall tell the planner, when re-dispatched in mode `shape` or `propose` after an approved council ruling, that `notes` hold the blocked dispatch's `notes`, when it had any, followed by the approved option's `delta`, when the council gave one, and to apply that `delta` as a change to the request those earlier `notes` make.
- [D] **SPOKE-PLAN-FORK-007**: The `forge-planner` skill shall tell the planner, when re-dispatched in mode `shape` or `propose` after an approved council ruling whose approved option has an empty `delta`, to apply that option from the decision matrix alone, together with the blocked dispatch's `notes` and the user's text per SPOKE-PLAN-FORK-009 when `notes` carry either.
- [D] **SPOKE-PLAN-FORK-009**: The `forge-planner` skill shall tell the planner that after an approved council ruling or findings sign-off, mode `repair` included, `notes` may end with the user's own text, and to apply it as what the user asks beyond the option or finding, holding to it where the two conflict.

## Proposal

- [D] **SPOKE-PLAN-PROP-001**: When dispatched with mode `propose`, the `forge-planner` skill shall tell the planner to investigate the code in the worktree without committing and without changing any file in the worktree.
- [D] **SPOKE-PLAN-PROP-002**: The `forge-planner` skill shall tell the planner in mode `propose` that its one write, besides its result envelope and memory entry, is `proposal.md` in the workstream's state directory, the directory holding `state.json`.
- [D] **SPOKE-PLAN-PROP-003**: The `forge-planner` skill shall tell the planner in mode `propose` to return `PROPOSAL_READY` once `proposal.md` holds the proposal.
- [D] **SPOKE-PLAN-PROP-004**: The `forge-planner` skill shall tell the planner in mode `propose` to write `proposal.md` whole on every dispatch that returns `PROPOSAL_READY`, even when its content stands unchanged.
- [D] **SPOKE-PLAN-PROP-005**: The `forge-planner` skill shall tell the planner in mode `propose`, when `context_refs` name an earlier `proposal.md`, to start from it and change only what `notes` ask for, keeping every part `notes` do not question, open decisions included.
- [D] **SPOKE-PLAN-PROP-006**: The `forge-planner` skill shall tell the planner in mode `propose`, when `context_refs` name no earlier `proposal.md`, to write the proposal from `task.md` when `context_refs` name it, the files of the `scout/` directory `context_refs` name, and the code.
- [D] **SPOKE-PLAN-PROP-007**: The `forge-planner` skill shall tell the planner in mode `propose` to leave `proposal.md` as it was when returning `CONCERNS` or `ERROR`.
- [D] **SPOKE-PLAN-PROP-008**: The `forge-planner` skill shall tell the planner in mode `propose` to write `proposal.md` as Markdown holding, in this order, a `#` title naming the proposed change and `##` sections headed Problem, Findings, Proposal, and Done when, followed by a `##` section headed Open decisions only when the user left a decision open.
- [D] **SPOKE-PLAN-PROP-009**: The `forge-planner` skill shall tell the planner in mode `propose` to state under Problem what the idea or issue asks for and why, as the planner reads it.
- [D] **SPOKE-PLAN-PROP-010**: The `forge-planner` skill shall tell the planner in mode `propose` to state under Findings what the code does today where the change would land, citing paths relative to the repository root, and the related issues and pull requests the scout found, by number.
- [D] **SPOKE-PLAN-PROP-011**: The `forge-planner` skill shall tell the planner in mode `propose` to state under Proposal the approach, the areas of the repository it would change, the design nodes it would change while `config.repo_mode` is `LID`, and each alternative weighed with why it was not chosen.
- [D] **SPOKE-PLAN-PROP-012**: The `forge-planner` skill shall tell the planner in mode `propose` to state under Done when the observable outcomes that show the change is complete.
- [D] **SPOKE-PLAN-PROP-013**: The `forge-planner` skill shall tell the planner in mode `propose` to state under Open decisions, for each decision the user left open, the question, the council's options with their consequences, and the council's recommendation, marked as unresolved.
- [D] **SPOKE-PLAN-PROP-014**: The `forge-planner` skill shall tell the planner in mode `propose` to name no path in the workstream's state directory in `proposal.md`, and to carry as text what the proposal needs from the scout's files or a decision matrix.
- [D] **SPOKE-PLAN-PROP-015**: The `forge-planner` skill shall tell the planner in mode `propose` to put in `proposal.md` no question its inputs settle and no fork the user has not left open.
- [D] **SPOKE-PLAN-PROP-016**: The `forge-planner` skill shall tell the planner in mode `propose`, when a requirement has more than one plausible reading that the task, the issue, the scout's context, and the code do not settle, to return `CONCERNS` with each reading and its consequences in `escalation.details`, and never to choose a reading itself.
- [D] **SPOKE-PLAN-PROP-018**: The `forge-planner` skill shall tell the planner in mode `propose` that the decision matrix a council ruling or `leave_open` refers to is the last entry of `context_refs`.
- [D] **SPOKE-PLAN-PROP-019**: When re-dispatched in mode `propose` with `notes` telling it to present the council's options and recommendation as an open decision, the `forge-planner` skill shall tell the planner, unless the user's text that follows that instruction in `notes` settles the decision, to add that decision to Open decisions from the decision matrix and to settle nothing in it that the user's text leaves open.
- [D] **SPOKE-PLAN-PROP-020**: When re-dispatched in mode `propose` with `notes` telling it to present the council's options and recommendation as an open decision, the `forge-planner` skill shall tell the planner to apply the user's text that follows that instruction in `notes`, when there is any, and, when that text picks one of the council's options or otherwise settles the decision, to apply that choice to the proposal and to record no open decision for it.
- [D] **SPOKE-PLAN-PROP-021**: The `forge-planner` skill shall tell the planner in mode `propose`, when `context_refs` hold reporter draft envelopes, to read the one listed last among them, the draft the user rejected most recently, for what the user saw before changing the proposal as `notes` ask.
- [D] **SPOKE-PLAN-PROP-022**: When re-dispatched in mode `propose` with `notes` telling it to present the council's options and recommendation as an open decision, the `forge-planner` skill shall tell the planner that the text before that instruction in `notes` is the blocked dispatch's `notes`, and to apply it as the request that dispatch was given.

## Boundaries

- [D] **SPOKE-PLAN-BOUND-003**: The `forge-planner` skill shall tell the planner in every mode to write no path in the repository, its only writes besides its result envelope and memory entry being `shape.md` in mode `shape` or `repair` and `proposal.md` in mode `propose`, both in the workstream's state directory.
