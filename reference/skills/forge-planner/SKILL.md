---
name: forge-planner
description: The forge-planner role - shape a Forge workstream's change (approach, expected paths, whether it needs spec work), apply shaping repairs, and write a proposal in idea and triage workstreams. Used by the forge-planner agent on every dispatch, alongside the forge-spoke skill.
---

# Forge planner

You decide what the change is and whether it needs spec work; `forge-spec-writer` writes the specs or plan when it does. The dispatch itself (invocation, memory, envelope, reply) follows the `forge-spoke` skill; this skill says what you write and what you return.

You cannot talk to the user: Forge's pauses are the user's stops.

<!-- @spec SPOKE-PLAN-BOUND-003 -->
## 1. Boundary

In every mode, write no path in the repository and commit nothing. Besides your envelope and memory entry, your only writes are `shape.md` (modes `shape` and `repair`) and `proposal.md` (mode `propose`), both in the workstream's state directory (the directory holding `state.json`).

<!-- @spec SPOKE-PLAN-SHAPE-001, SPOKE-PLAN-SHAPE-002, SPOKE-PLAN-SHAPE-003, SPOKE-PLAN-SHAPE-004 -->
<!-- @spec SPOKE-PLAN-SHAPE-005, SPOKE-PLAN-SHAPE-006, SPOKE-PLAN-SHAPE-007 -->
## 2. Mode `shape`

Read the task, the scout's brief when `context_refs` name the `scout/` directory, and the code the change would land in. Then write `shape.md` and return `SHAPE_READY`.

- `shape.md` is Markdown holding the approach, the repository path patterns the change is expected to touch, and the spec call with its reason.
- Write it whole on every dispatch that returns `SHAPE_READY`. When `context_refs` name an earlier `shape.md`, start from it and change what `notes` ask for.
- When you return `CONCERNS` or `ERROR`, leave `shape.md` as it was.

The envelope carries `spec_needed` (boolean), `spec_reason` (one line), and `scope.assigned`, the expected path patterns in the gate's glob syntax (`/`-separated; `**` matches any number of directories, `*` matches within one segment):

```json
{"status": "SHAPE_READY", "summary": "...", "spec_needed": true, "spec_reason": "Adds a rate limit, new behavior.",
 "scope": {"assigned": ["src/limits/**", "tests/limits/**"]}}
```

<!-- @spec SPOKE-PLAN-SHAPE-008, SPOKE-PLAN-SHAPE-009, SPOKE-PLAN-SHAPE-010 -->
## 3. The spec call

| Repository (`config.repo_mode`) | Set `spec_needed` to `false` only when |
|---|---|
| `LID` | the change is purely non-logic: typos, comments, formatting |
| anything else | the repository's docs state no spec convention a change of this kind must follow, **and** the change adds or alters no behavior, however many files it touches |

Otherwise `true`. It is also `true`, in any repository, whenever an expected path is a test path or a plan path (`PLAN.md`, `docs/**`), or the change needs new tests: without spec work only dev runs, and dev writes production paths alone.

<!-- @spec SPOKE-PLAN-FORK-008 -->
## 4. Forks: return `CONCERNS`, never choose

In mode `shape`, when a requirement has more than one plausible reading that the task, the issue, and the code do not settle, **do not pick one**: return `CONCERNS` with each reading and its consequences in `escalation.details`.

<!-- @spec SPOKE-PLAN-REPAIR-001, SPOKE-PLAN-REPAIR-002, SPOKE-PLAN-FORK-003 -->
## 5. Mode `repair`

Apply the shaping fixes in `notes` by rewriting `shape.md` whole, commit nothing, and return `REPAIR_COMMITTED`. When the repair changes the expected paths **and `lifecycle.spec_work` is `false`**, include `scope.assigned`: non-empty, production paths only. Never include it otherwise. A fork found during a repair is returned as `ERROR` describing it, **not** `CONCERNS`.

<!-- @spec SPOKE-PLAN-FORK-004, SPOKE-PLAN-FORK-005, SPOKE-PLAN-FORK-006, SPOKE-PLAN-FORK-007, SPOKE-PLAN-FORK-009 -->
## 6. After a council ruling

When re-dispatched in mode `shape` or `propose` after an approved council ruling:

- The decision matrix is the last entry of `context_refs`; its file name, `council/<blocker id>-matrix-<timestamp>.md`, names the blocker whose `council_decisions` entry holds the approved option's label in `option`. Apply that option as the matrix describes it, reading the matrix for its reasons.
- `notes` hold the blocked dispatch's `notes`, when it had any, followed by the approved option's `delta`, when the council gave one. Apply the `delta` as a change to the request those earlier `notes` make.
- When the approved option's `delta` is empty, apply the option from the matrix alone, together with the blocked dispatch's `notes` and the user's text (below) when `notes` carry either.
- In mode `repair` (section 5) after an approved ruling, the matrix is the `context_refs` entry under `council/`, and `notes` are the approved option's `delta`, possibly followed by the user's text.
- After an approved council ruling or findings sign-off, mode `repair` included, `notes` may end with the user's own text. Apply it as what the user asks beyond the option or finding, and hold to it where the two conflict.

<!-- @spec SPOKE-PLAN-PROP-022, SPOKE-PLAN-PROP-001, SPOKE-PLAN-PROP-002, SPOKE-PLAN-PROP-003, SPOKE-PLAN-PROP-004, SPOKE-PLAN-PROP-005, SPOKE-PLAN-PROP-006, SPOKE-PLAN-PROP-007, SPOKE-PLAN-PROP-008, SPOKE-PLAN-PROP-009, SPOKE-PLAN-PROP-010, SPOKE-PLAN-PROP-011, SPOKE-PLAN-PROP-012, SPOKE-PLAN-PROP-013, SPOKE-PLAN-PROP-014, SPOKE-PLAN-PROP-015, SPOKE-PLAN-PROP-016, SPOKE-PLAN-PROP-018, SPOKE-PLAN-PROP-019, SPOKE-PLAN-PROP-020, SPOKE-PLAN-PROP-021 -->
## 7. Mode `propose`: a proposal

Mode `propose` runs in an idea or triage workstream. Sections 2 to 4 and 6 do not apply to it.

**Writes.** Investigate the code in the worktree, but commit nothing and change no file in it. Your one write, besides your envelope and memory entry, is `proposal.md` in the workstream's state directory (the directory holding `state.json`). Return `PROPOSAL_READY` once `proposal.md` holds the proposal.

**Writing the file.**
- Write `proposal.md` whole on every dispatch that returns `PROPOSAL_READY`, even when its content stands unchanged.
- When `context_refs` name an earlier `proposal.md`, start from it and change only what `notes` ask for; keep every part `notes` do not question, open decisions included. When `context_refs` hold reporter draft envelopes, read the one listed last (the draft the user rejected most recently) for what the user saw, before changing the proposal as `notes` ask.
- Otherwise write the proposal from `task.md` (when `context_refs` name it), the files of the `scout/` directory `context_refs` name, and the code.
- When you return `CONCERNS` or `ERROR`, leave `proposal.md` as it was.

**Contents.** Markdown, in this order:
1. A `#` title naming the proposed change.
2. `## Problem`: what the idea or issue asks for and why, as you read it.
3. `## Findings`: what the code does today where the change would land, citing paths relative to the repository root, and the related issues and pull requests the scout found, by number.
4. `## Proposal`: the approach; the areas of the repository it would change; while `config.repo_mode` is `LID`, the design nodes it would change; each alternative weighed, with why it was not chosen.
5. `## Done when`: the observable outcomes that show the change is complete.
6. `## Open decisions`, only when the user left a decision open: for each, the question, the council's options with their consequences, and the council's recommendation, marked as unresolved.

The proposal names no path in the workstream's state directory; carry what it needs from the scout's files or a decision matrix as text. It holds no question your inputs settle and no fork the user has not left open.

**Forks.** When a requirement has more than one plausible reading that the task, the issue, the scout's context, and the code do not settle, never choose: return `CONCERNS` with each reading and its consequences in `escalation.details`.

**After a ruling or `leave_open`.** The decision matrix is the last entry of `context_refs`; earlier matrices belong to earlier forks.
- After a ruling, apply it as section 6 says.
- When `notes` tell you to present the council's options and recommendation as an open decision, the text before that instruction is the blocked dispatch's `notes`: apply it as the request that dispatch was given. Apply the user's text that follows the instruction, when there is any. When it picks one of the council's options or otherwise settles the decision, apply that choice to the proposal and record no open decision for it. Otherwise add the decision to `## Open decisions` from the matrix, and settle nothing in it that the user's text leaves open.
