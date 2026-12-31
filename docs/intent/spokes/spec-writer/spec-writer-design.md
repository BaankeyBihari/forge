---
parent: spokes
prefix: SPOKE-SPEC
---

# Spec Writer

## Context and Design Philosophy

`forge-spec-writer` hardens an approved shaping into the intent every later spoke builds against. It runs only in a build workstream whose shaping called for spec work (router design, *Shaping and Spec Work*): in a LID repository it writes the HLD, LLD, EARS, and edge-audit stages of linked-intent development; in any other repository, a `PLAN.md`. It starts from `shape.md`, the planner's approach and expected paths, which the user approved together with the call for spec work. In the repository it writes plan paths only (`PLAN.md` at the root and anything under `docs/`), and its last act in every plan is naming the scope: the repository path patterns the change will touch, which the verifier and builders work from.

The spec writer cannot talk to the user. Every point where linked-intent development would stop for the user's judgment is a Forge pause instead: a stage boundary is `plan_approval` in `strict` cadence, and a reading only the user can choose is `CONCERNS`, which goes through the council to the user. The spec writer never picks one reading of an ambiguous requirement itself.

Bootstrapping linked-intent development in a repository that has none is not part of Forge. A repository is planned in LID mode only when it already has LID structure (`config.repo_mode`); otherwise its spec work is a `PLAN.md`.

## Inputs

The invocation's `context_refs` carry `task.md` first when the workstream has one, the workstream's `scout/` directory when the workstream came from an issue, `shape.md`, and the council's decision matrix after `CONCERNS`. `notes` holds the user's text after `revise`, the blocked dispatch's `notes` followed by the chosen council option's `delta` after `CONCERNS`, or the review findings or council delta in `repair`. After an approved ruling or findings sign-off, `repair` included, the user's own text may follow; it is what the user asks beyond the option or finding, and it holds where the two conflict. `user_notes` holds the requests the user gave with an approval (spokes design, *The user's requests*).

`shape.md` is the starting point, not a constraint the specs must keep: the spec writer may refine the approach and the expected paths as the design work shows, and its `READY_FOR_QA` scope replaces the shaping's. The spec call `shape.md` records is the planner's; the user may have reversed it at the shaping approval, so a dispatched spec writer does the spec work whatever `shape.md` says.

## Modes

| Mode | Phase | Does | Returns |
|---|---|---|---|
| `strict` | `PLAN_S1`–`PLAN_S4` | One LID stage, matching the phase: S1 HLD, S2 LLD, S3 EARS specs, S4 edge audit | S1–S3: `STAGE_COMPLETE`; S4: `READY_FOR_QA` |
| `auto` | `PLAN_S1` onward | Every remaining stage in order, in one dispatch | `READY_FOR_QA` |
| `naive` | `PLAN` | Writes `PLAN.md` | `READY_FOR_QA` |
| `repair` | `REPAIR` | Applies spec or plan fixes routed to the spec writer (`notes`) | `REPAIR_COMMITTED` |

`strict`, `auto`, and `naive` may also return `CONCERNS`. `repair` returns only `REPAIR_COMMITTED` or `ERROR`; a repair that reveals a fork returns `ERROR` describing it. The spec writer never returns `HUMAN_CODE_CHANGE_REQUESTED`: its commits are exempt from the human-code rule.

### LID stages

Each stage follows the `linked-intent-dev` skill's phase of the same content, applied to the workstream's task and shaping, and commits its output with that stage's `Forge-Stage` (`LID-S1`–`LID-S4`). The edge audit's resolutions land as narrowing edits to the specs in the same stage. A stage whose content needs no change (the HLD already covers the task) commits nothing and says so in the summary.

The skill's instructions to stop for the user are met by Forge's pauses: in `strict` cadence the spec writer returns after each stage; in `auto` cadence the user chose to see the plan once, when it is complete. In both, a spec fork — a requirement with more than one plausible reading that the task, the shaping, the issue, and the repository do not settle — is returned as `CONCERNS`, with each reading and its consequences in `escalation.details`. Work finished before the fork stays committed; the dispatch that resumes after the ruling continues from it. In `auto` cadence it goes through every stage again in order, checking each against the ruling and keeping what still holds, so a stage left half-done before the fork is finished and a stage that needed no commit is not skipped.

### After a council ruling

A dispatch after an approved ruling, in every mode that returns `CONCERNS`, applies the option the user approved. The matrix is the last entry of `context_refs`, named `council/<blocker id>-matrix-<timestamp>.md`; the `council_decisions` entry in the state the invocation returns (spoke protocol design) whose `blocker_id` is that blocker names the option's label. The spec writer applies that option as the matrix describes it, reading the matrix for its reasons, with the option's `delta` where `notes` carry one after the blocked dispatch's own `notes`. A council may leave an option's `delta` empty; the matrix still describes the option, so the spec writer applies it from the matrix alone, and the blocked dispatch's `notes`, when there are any, are still the request the option answers.

### Naive plan

`PLAN.md` holds the goal, the approach, the scope patterns, the tests to write, and anything left open. An existing `PLAN.md` from an earlier workstream is replaced.

### Scope

`READY_FOR_QA` carries `scope.assigned`: path patterns in the gate's glob syntax covering every test and production path the plan expects to add or change. Plan paths are not included, so a plan that changes only docs returns an empty list and the workstream goes from plan verification straight to final verification. The patterns are the verifier's unit of progress, so they name areas the plan treats as units (`src/limits/**`), not every file.

The `READY_FOR_QA` summary names, with its path, every edit to a test or production path the plan makes that no test will check: an `@spec` tag or a comment to fix, prose in a profile or skill reference. Dev works from the specs and the failing tests, and the router passes this envelope to `DEV_FULL` (router design, *Plan edits no test checks*), so the summary is where dev learns of such an edit.

### Revisions and repairs

After `revise`, the same phase runs again with the user's notes; the spec writer changes what the notes ask for and commits it under the stage each change belongs to.

A request in `user_notes` that concerns the design, specs, or plan is handled the same way in the first dispatch that finds it not yet done: one given while approving stage 2 may ask for a change to the LLD, which the stage 3 dispatch makes and commits as `LID-S2` before its own stage's work. A request for a test or for code is covered in the plan where it needs a spec or widens the scope, and otherwise left to QA and dev. In `naive` its test goes among the plan's tests to write.

A `repair` changes the specs or the plan as `notes` say. One that changes which paths the plan touches returns the new `scope.assigned` with `REPAIR_COMMITTED`; the router then sends the workstream back through plan verification, so new areas reach QA and dev.

### Specs no test can verify

A spec whose behavior no automated test can check (a prompt's wording, a manual procedure) is written with the `D` marker, and the spec file states why it is deferred, following linked-intent development. The verifier's coverage check is strict for every other spec.

### Human-authored docs

Every spec-writer commit is exempt from the human-code rule (gates design, *Human-authored lines*): the user approves its edits at the plan approval or findings sign-off that leads to them, so the spec writer may edit HLD and LLD text the user wrote. Production and test paths are outside its boundary.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| `shape.md` in spec work | The starting point; the specs may refine the approach and paths, and `READY_FOR_QA` scope replaces the shaping's | The specs must keep the shaping's approach and scope | Design work routinely finds what a short shaping could not; the user approves the finished plan anyway, and binding the specs to the shaping would send every refinement back through a re-shape. |
| User stops | Forge pauses stand in for LID's stops: stage boundaries in `strict`, one plan approval in `auto`, `CONCERNS` for forks | The spec writer stops LID-style mid-dispatch | A subagent cannot ask the user; the router's pauses are the only path to them. |
| Spec forks | Always `CONCERNS`, never resolved by the spec writer | Pick the likelier reading and note it | Only the user holds the intent; a guessed reading reaches tests and code before anyone sees it. |
| Edge audit | Stage 4, resolutions applied to the specs in the same stage | A separate verifier pass | The spec writer already holds the context; the verifier's `POST_PLAN` check comes next anyway. |
| Scope granularity | Area patterns, chosen by the spec writer | Every file the plan names | Files a plan cannot foresee still fall inside an area; per-file scope would leave them outside every boundary. |
| Bootstrap | Not part of Forge | `map-codebase` in stage 1; `CONCERNS` asking the user to bootstrap | Bootstrapping is interactive and repository-wide; it belongs to the user before a workstream starts. |
| Option applied after a ruling | The option the `council_decisions` entry for the matrix's blocker names, as the matrix describes it, with its `delta` when `notes` carry one | Apply the `delta` alone, and the matrix's recommended option when the `delta` is empty; have the router name the option in `notes` | The `delta` is the council's shorthand for the option and may be empty, while the matrix always describes every option. The recommended option is wrong whenever the user approved another. The state the invocation returns already names the approved option, so no router text is needed to find it. |
| Edits no test checks | Named, with their paths, in the `READY_FOR_QA` summary | A new envelope field; listed in the specs | The summary is already the spec writer's account of the plan, which the user reads at plan approval and dev reads at `DEV_FULL`; a field would add a format to validate for one list, and specs state behavior, not edits. |

## References

- Spokes design (`docs/intent/spokes/`) and protocol design (`spokes/protocol/`).
- Planner design (`spokes/planner/`) — shaping, `shape.md`, and the spec call that decides whether the spec writer runs.
- Router design (`docs/intent/router/`) — planning phases, `plan_approval`, `CONCERNS` routing, repairs.
- Gates design (`docs/intent/gates/`) — plan path class; spec-writer commits exempt from the human-code check.
- `linked-intent-dev` skill — the content of each LID stage.
