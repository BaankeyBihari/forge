---
parent: high-level-design
prefix: ROUTE
---

# Router

## Context and Design Philosophy

`next_step.py` is the only place Forge decides what happens next. Given a workstream's `state.json`, the repository's current condition, and at most one new event, it returns exactly one decision — dispatch a spoke, pause for the user, stop, close, or finish — and persists the state that decision implies. The Hub carries decisions out; it never chooses a phase, an agent, or a mode itself.

Three properties follow from the HLD tenets:

- **One writer.** Apart from the identity, config, `anchors.stale_shas`, and `dropped` written by `resolve_state.py`, every field of `state.json` is written here, along with `config.mode` when the user switches it. Spokes return envelopes; they never touch state.
- **Pure decision, testable.** The decision is a function of state, repository condition, and event. The whole transition table runs under pytest against temporary git repositories.
- **Stop over guess.** Any input the router cannot account for — an envelope from an agent it did not dispatch, a HEAD it did not expect, a status not allowed in the current phase — produces a stop with a named reason and leaves state unchanged.

## Invocation

```text
next_step.py --holder-pid PID --holder-session ID [--workstream SLUG] [--event FILE|-] [--dry-run]
```

After the kill-switch check, every call runs the workstream-state wake (same identity, lock, and drift logic as `resolve_state.py wake`, imported, not shelled out). If the wake status is anything but `OK`, the router returns `stop` with that status and does nothing else.

The optional event is one JSON object:

| Event `type` | Sent when | Payload |
|---|---|---|
| `start` | The Hub begins routing a newly created workstream at `INIT` | None: the flow, issue, and pull request come from `identity` |
| `result` | A dispatched spoke returned | The spoke's result envelope |
| `user` | The user answered a pause | `awaiting` (the pause kind being answered), `decision`, optional `option`, optional `notes` (*Notes with an Answer*) |
| `mode` | The user switched the workstream's mode | `mode`, one of the six workstream modes |

With no event, the router re-derives the decision from state: a pending pause is returned again, an outstanding dispatch returns the stored invocation envelope (`lifecycle.invoke`) unchanged except for `agent_prefix` and `dispatch_as`, which describe the current install and are read again, and drift or a dirty tree is handled as described below. At `INIT` a no-event call stops with `NOT_STARTED`, because only a `start` event begins routing; at `DONE` it returns `done`, or, when `lifecycle.promote` is set, the same `close` with `promote` again, since the state directory still existing means the promotion did not finish. This makes calling the router after a crash or on resume always safe.

`--dry-run` computes the decision without writing state. The Hub uses it to build the resume brief's next step.

Each call runs these steps in order and returns at the first one that yields a stop or a pause:

1. Kill switch: when `.STOP_FORGE` exists at the main worktree's root or at the root of the worktree the router runs in (both found from git), stop with `KILL_SWITCH` without waking, taking the lock, reading or writing state, or applying the event; `detail` lists every such file and `phase` is `null`.
2. Wake.
3. Apply the event, if any. A `mode` event returns `mode_set` here.
4. Handle drift (see *Drift and Dirty Trees*).
5. Check for a dirty tree.
6. Dispatch, applying the entry guards and the attempt limit first.

Output is one JSON decision on stdout with exit `0`; a non-zero exit means a usage error.

## Decision Shape

| `action` | Fields | Hub does |
|---|---|---|
| `dispatch` | `invoke` (the invocation envelope) | Starts the named subagent with the envelope |
| `pause` | `awaiting`, `question`, `options`, `context_refs` | Asks the user, then calls the router with a `user` event |
| `stop` | `status`, `detail` | Reports the problem to the user; no further routing until it is resolved |
| `close` | `promote` (idea and triage only, when the user chose to promote): `{issue, proposal}` | Runs `resolve_state.py close` and reports the workstream finished; with `promote`, runs `resolve_state.py promote` instead, which starts a build workstream for `issue` with `proposal` as its task description and then closes this one |
| `done` | — | Nothing further; the workstream is already closed |
| `mode_set` | `mode` | Reports the switch; routes again with no event once no subagent is running |

Every decision also carries `phase` (the phase after the decision) and `summary` (one line for the resume brief).

### Invocation envelope

| Field | Meaning |
|---|---|
| `dispatch_id` | Unique per dispatch; the result envelope must echo it |
| `agent` | `forge-planner`, `forge-spec-writer`, `forge-qa`, `forge-dev`, `forge-verifier`, `forge-reviewer`, `forge-scout`, `forge-publisher`, `forge-reporter`, or `forge-council` |
| `agent_prefix` | The prefix the harness needs before every Forge agent name: `forge:` for the Claude Code plugin, `""` otherwise |
| `dispatch_as` | `agent_prefix` followed by `agent`: the name the Hub starts the subagent by |
| `mode` | The agent's mode for this dispatch (see *Agent modes*) |
| `stage` | The value the spoke writes into its commits' `Forge-Stage` trailer; omitted for agents that do not commit, `forge-planner` among them |
| `state_path` | Absolute path of `state.json` (read-only for the spoke) |
| `base_sha` | `HEAD` at dispatch; the value of the `Forge-Input-SHA` trailer |
| `assigned_scope` | Repository path patterns, in the gate's glob syntax, the spoke works on: `scope_manifest.remaining` for qa and dev build phases, `scope_manifest.assigned` for the verifier |
| `context_refs` | Files the spoke must read: the task description, specs, scout briefs, council rulings, review findings |
| `notes` | User or council notes carried into this dispatch alone, if any |
| `user_notes` | The user's requests that stay with the workstream, oldest first, each `{awaiting, phase, text}`; `[]` when there are none (*Notes with an Answer*) |
| `panel` | Council only: the persona names the council convenes for this blocker |

The router reads `agent_prefix` from `forge_install.json` in its own directory, which only a plugin install writes; with no such file the prefix is `""`, and a file that does not parse as a JSON object with a string `agent_prefix` stops with `INSTALL_INVALID`. Every other field, `lifecycle.dispatched.agent` included, keeps the bare name.

### Result envelope

| Field | Meaning |
|---|---|
| `dispatch_id` | Echoed from the invocation |
| `agent` | Must equal the dispatched agent |
| `status` | One of the statuses the transition table allows for this agent in this phase |
| `head_sha` | `HEAD` when the spoke finished |
| `files_touched` | Paths changed by the spoke's commits |
| `scope` | Optional: `assigned` (spec writer: the patterns the plan changes; planner: the patterns the shaping expects the change to touch), or `completed` and `remaining` (verifier). Every scope list holds repository path patterns in the gate's glob syntax |
| `spec_needed`, `spec_reason` | Planner `SHAPE_READY` only: whether the change needs spec work (boolean), and why, in one line (*Shaping and Spec Work*) |
| `summary` | One paragraph for the user |
| `escalation` | Required with a blocker status: `details`; for `HUMAN_CODE_CHANGE_REQUESTED`, also the `paths` and line ranges the spoke needs to change; for `CHANGES_REQUESTED`, also `findings`, a list of `{route_to, detail}` with `route_to` one of `forge-planner`, `forge-spec-writer`, `forge-qa`, `forge-dev` |
| `ruling` | Council only: `matrix_ref`, `requires_user`, `panel` (the personas convened), `options` (list of `{label, summary, route_to, delta}`), `recommended` (a label), and `route_to` and `delta` copied from the recommended option; every `route_to` is a list of `forge-planner`, `forge-spec-writer`, `forge-qa`, `forge-dev` |
| `publish_target` | Publisher only: `push` or `merge`, echoing the mode |
| `review` | Reviewer `external_pr` only: the review to submit (reviewer design) |
| `report` | Reporter only: the drafted or sent report (reporter design) |

### Envelope validation

A `user` event is accepted only when its `awaiting` matches the pending pause and its `decision` is one of that pause's options, and it carries no notes that the answer refuses (*Notes with an Answer*); otherwise the router returns `stop` with `EVENT_INVALID` and changes nothing.

A `mode` event is accepted in any phase but `DONE` when its `mode` is one of the six workstream modes; otherwise the router returns `stop` with `EVENT_INVALID` and changes nothing. Applying it sets `config.mode` (a no-op when it already holds that mode), answers any pacing pause the new mode lacks (*Modes*), and returns `mode_set` without handling drift, checking the tree, or dispatching: a switch can arrive while a subagent is still running, and the Hub routes again once nothing is outstanding. At `INIT` the Hub's next call carries the `start` event. In a `pr_review`, `idea`, or `triage` workstream the mode is stored but changes nothing, since those flows have no pacing pauses; a build workstream promoted from an idea or triage workstream starts in that stored mode.

A `result` event is accepted only when all of these hold; otherwise the router returns `stop` with `ENVELOPE_INVALID` and changes nothing:

- `dispatch_id` and `agent` match `lifecycle.dispatched`.
- `status` is allowed for that agent in the current phase and mode (*Statuses by mode*, below).
- `head_sha` is the current `HEAD` or an ancestor of it. Commits after `head_sha` were made by someone else while the spoke ran; they are drift, handled after the envelope is applied.
- For an agent that does not commit (`forge-verifier`, `forge-reviewer`, `forge-scout`, `forge-council`, `forge-reporter`, `forge-publisher`, and `forge-planner`), `head_sha` equals the dispatch's `base_sha`.
- For a committing agent, every first-parent commit between `base_sha` and `head_sha` carries `Forge-Agent` equal to the dispatched agent. Any other commit in that range is drift (see *Drift and Dirty Trees*), not an envelope error: the envelope is applied, then the drift is handled.

Once `dispatch_id` and `agent` match, and before the other checks, the router reads the guard record `envelopes/<dispatch_id>.guard.json` beside `state.json` (guard design). When the file is missing, is not a JSON object whose `agents` is a list, or does not list the dispatched agent, the guard did not run for that spoke, and the router returns `stop` with `GUARD_INACTIVE` and changes nothing. The `detail` names the record's path and the known causes: a project-scope install in a `-p` session or in a folder whose workspace trust was not accepted, a managed policy that allows only managed hooks, and no `python3` on `PATH`. The dispatch stays outstanding. Once the guard runs again, the Commander discards the envelope and starts the spoke again with the stored invocation; any commits the unguarded spoke made stay, and the commit gate at `VERIFY_FINAL` checks them like every other Forge commit. An idea or triage workstream never reaches that gate, so there the `detail` also states whether `HEAD` differs from the dispatch's `base_sha` and lists any uncommitted paths; the restarted dispatch then meets the `WORKTREE_MOVED` stop or the `dirty_tree` pause, and a restarted reporter `send` finds an earlier send before sending again (reporter design).

In an `idea` or `triage` workstream, once the guard record is found, a `result` event arriving while `HEAD` differs from `last_known_head_sha` stops with `WORKTREE_MOVED` and changes nothing, whatever `head_sha` the envelope reports: a commit in the study's worktree is the same fault whoever made it.

## Lifecycle State

The router owns these `lifecycle` fields:

| Field | Meaning |
|---|---|
| `current_phase` | One of the phases below |
| `pass` | `1` or `2` in a two-pass build; `null` otherwise |
| `two_pass` | `true` or `false`, set at the first `POST_PLAN` `PASS` from the mode, or `false` when the spec call skips spec work, and kept for the rest of the workstream; `null` before that |
| `spec_work` | Build only: `true` or `false`, the spec call applied after shaping (*Shaping and Spec Work*), kept for the rest of the workstream; `null` before. Only `false` changes routing: `null` and a missing field route as spec work |
| `next_dispatch` | `{phase, opts}` a mode switch's answer to a pending pause leads to, with the answer's notes and agent mode; the next call without an event dispatches it and clears the field |
| `dispatched` | `{dispatch_id, agent, mode, base_sha}` while a spoke is out; `null` otherwise. A `PROPOSE` dispatch also carries `proposal_mtime_ns`, the `st_mtime_ns` of `proposal.md` in the workstream's state directory when the stored `PROPOSE` invocation was first dispatched, or `null` when that file was absent; other dispatches omit it |
| `invoke` | The complete invocation envelope of the latest dispatch, so a dispatch that is re-derived or repeated carries the same notes, context files, and agent mode |
| `user_notes` | `[{awaiting, phase, text}]`: the user's requests that stay with the workstream, with the pause and phase each was given at. Entries are only appended; a missing field counts as empty (*Notes with an Answer*) |
| `awaiting` | `{kind, payload}` while paused; `null` otherwise |
| `resume_phase` | Phase to return to after a council or repair detour |
| `after_reconcile` | Phase to return to after a drift-caused `RECONCILE`; `null` otherwise. Kept apart from `resume_phase` so drift during a council or repair detour does not lose where that detour returns |
| `after_reconcile_opts` | What the dispatch `after_reconcile` stands for was to carry: its notes, context files, and agent mode. Set and cleared together with `after_reconcile` (*Repeated Dispatches*) |
| `repair_queue` | Ordered `[{agent, notes, context_refs, blocker_id}]` of repair dispatches still to run; `blocker_id` names the blocker the repair resolves |
| `attempts` | Dispatch count per phase since that phase was last entered |
| `blocker_counts` | Blockers raised per kind over the workstream's life |
| `last_agent`, `last_status` | From the most recently applied envelope |
| `report_input` | Absolute path of the envelope file the next report is built from: set when a `PUBLISHED`, `PR_REVIEW_READY`, `PROPOSAL_READY`, or `REPORT_DRAFTED` envelope is applied, to `envelopes/<dispatch_id>.json` beside `state.json` |
| `plan_input` | Build only: absolute path of the spec writer's latest `READY_FOR_QA` envelope, `envelopes/<dispatch_id>.json` beside `state.json`, set when that envelope is applied; `null` before |
| `report_url` | Idea and triage only: `report.url` of the applied `REPORT_SENT` envelope — the filed issue, or the comment on the triaged issue; `null` before |
| `propose_context_refs` | Idea and triage only: the `context_refs` of the latest `PROPOSE` dispatch, kept so a `replan` from `report_approval` reads what the planner read; `null` before the first |
| `promote` | Idea and triage only: the `{issue, proposal}` of a `close` decision that promotes, set when that decision is returned; `null` otherwise |

It also writes `anchors` (except `stale_shas`), `scope_manifest`, `blockers`, `council_decisions`, and `approvals`.

## Modes

`config.mode` decides where a workstream stops for the user. The router reads it each time it decides a transition or builds a dispatch, so a switched mode governs every step decided after the switch and nothing already decided.

| Mode | Spec-writer mode | Plan approval | Build flow | Edit windows | Council rulings with `requires_user` `false` |
|---|---|---|---|---|---|
| `delivery` | `auto` | None; the planner's spec call stands | Single pass | None | Applied without asking |
| `collab-plan` | `strict` | After shaping and after every stage | Single pass | None | Signed off by the user |
| `collab-qa` | `auto` | After shaping, then once on the finished plan | Single pass | After `POST_QA` | Signed off by the user |
| `collab-dev` | `auto` | After shaping, then once on the finished plan | Single pass | After `DEV_FULL` | Signed off by the user |
| `collab-code` | `auto` | After shaping, then once on the finished plan | Two-pass | After `QA_SKEL`, `DEV_STUB`, and `POST_QA` | Signed off by the user |
| `collab` | `strict` | After shaping and after every stage | Two-pass | After `QA_SKEL`, `DEV_STUB`, and `POST_QA` | Signed off by the user |

A workstream whose `config` has no `mode` is routed as `collab`. In a naive repository the spec-writer mode is always `naive`; plan approval follows the table. The spec-writer mode of a planning dispatch comes from the current mode, so after a switch planning continues from the next stage in the new mode's spec-writer mode (an `auto` spec writer may start at any stage and chains to the end); a `revise` re-dispatch keeps the spec-writer mode of the dispatch it replaces. **Single pass** is `QA_FULL` → `POST_QA` → `DEV_FULL`. **Two-pass** adds a first pass of QA skeletons and dev stubs, with the verifier recomputing remaining scope before each QA and dev phase. The build flow is chosen once, at the first `POST_PLAN` `PASS`, and recorded in `lifecycle.two_pass`; re-entering `POST_PLAN` keeps it. A build without spec work is `DEV_FULL` alone whatever the mode (*Shaping and Spec Work*), so only the modes' edit window after `DEV_FULL` applies to it. Switching mode afterwards changes only which edit windows and approvals still come. Statuses are checked against the agent mode recorded on the dispatch that returns them (`lifecycle.dispatched.mode`), so a dispatch made before a switch is never rejected for it; the transition is then decided with the current workstream mode.

A switch made while a pacing pause is pending answers that pause when the new mode would not have made it: a `plan_approval` raised after a stage (`STAGE_COMPLETE`) is answered `approve` when the new mode does not stop after every stage, a `plan_approval` on the shaping or on the finished plan is answered `approve` when the new mode is `delivery` (at shaping, with no `option`, so the planner's spec call stands), an `edit_window` is answered `continue` when the new mode has no edit window after the phase that raised it, and a switch to `delivery` applies a pending `council_signoff` ruling that `delivery` would have applied without asking. A stored `config.mode` that is not one of the six names stops the router with `STATE_INVALID`. The answer has the same effect as the user's, without dispatching; the Hub's next call dispatches. Every other pause stays until the user answers it.

Every mode keeps the pauses that guard against harm rather than pace the work: `publish_approval`, `manual_merge`, `human_code_approval`, `findings_signoff`, `agent_error`, `dirty_tree`, `attempt_limit`, `ci_none`, `report_approval`, `promotion`, `council_signoff` for `CONCERNS` and for rulings that need the user, and every stop.

## Shaping and Spec Work

Every build workstream plans in two steps: `SHAPE`, where the planner decides whether the change needs spec work, then spec work, by `forge-spec-writer`, only when it does. The repository kind is `config.repo_mode`, which `resolve_state.py new` sets from `detect_repo_mode()`; the planner applies the matching criterion (planner design, *Shaping*) and returns its call, and the router turns the call into the flow.

**The shaping dispatch.** `SHAPE` dispatches `forge-planner` in mode `shape`. The planner writes `shape.md` in the workstream's state directory and commits nothing. A `SHAPE_READY` envelope is accepted only when, besides the general checks, all of these hold; otherwise `ENVELOPE_INVALID` and nothing changes:

- `shape.md` exists in the workstream's state directory and holds more than whitespace.
- `spec_needed` is a boolean and `spec_reason` a non-empty string of one line.
- `scope.assigned` is a list of path patterns; when `spec_needed` is `false`, it is a scope dev can build (below).
- `files_touched` is empty.

Applying it records `scope.assigned` in `scope_manifest.assigned`. A later `READY_FOR_QA` replaces it with the plan's own scope.

**A scope dev can build.** A build without spec work runs only `forge-dev`, which writes production paths alone. Its scope must therefore be non-empty and hold no pattern that the gate's `classify_path` (gates design), given the pattern's text and the workstream's `config.test_patterns`, classes as a test or plan path. The rule holds wherever such a scope is set: a `SHAPE_READY` with `spec_needed` `false`, the user's `skip`, and a planner repair's `scope.assigned`. The router never drops a pattern to make a scope pass.

The check reads the pattern's text, not the files it matches, so it is a filter and not a guarantee: `**`, `**/*.md`, a bare `docs`, or `src/**` over tests kept beside the code all class as production. An edit such a pattern hides is still refused by dev's write boundary, and a pattern left untouched fails at `VERIFY_FINAL`.

**The shaping approval.** In `delivery` the router applies the planner's call at once. In every other mode it pauses `plan_approval` with payload `{shape: true, spec_needed, spec_reason, skip_refused}`, `shape.md` in `context_refs`, and a question stating the call, its reason, and which spec work the call means in this repository (LID stages 1–4, or a `PLAN.md`). `skip_refused` is `null` when the user may skip spec work; otherwise it is one line saying why not, naming the test and plan patterns or saying the scope is empty, and the question states it too. The options are `approve` and `revise`:

- `approve` applies the call. Its optional `option` sets the call instead: `spec` for spec work, `skip` for none, whatever the planner said; with no `option` the planner's call stands. Any other `option` is `EVENT_INVALID`, and so is `skip` while `scope_manifest.assigned` is not a scope dev can build, with the reason in `detail`; the pause stays, and the user approves spec work or revises the shaping.
- `revise` re-dispatches `SHAPE` in mode `shape` with the user's `notes` and `shape.md` added to `context_refs`.

**Applying the call** sets `lifecycle.spec_work`, once, and the mode switches that follow do not change it:

- Spec work (`true`): the first planning phase, `PLAN_S1` in a LID repository and `PLAN` in a naive one, each dispatching `forge-spec-writer`. Planning, plan approval, and the build run as the rest of this design describes.
- No spec work (`false`): `plan_base_sha = HEAD`, `scope_manifest.remaining = assigned`, `completed = []`, `two_pass = false`, and `DEV_FULL`. There is no `POST_PLAN`, `QA_FULL`, or `POST_QA` and no plan approval beyond the shaping; `DEV_FULL` runs against the existing tests, and its edit window (`collab-dev`) still applies.

**Context.** Every `forge-planner` dispatch after the first `SHAPE_READY` of a build — `SHAPE` re-dispatches and planner repairs — lists `shape.md` once in `context_refs`, after `task.md`. Every `forge-spec-writer` dispatch lists `task.md` when present, then the workstream's `scout/` directory when `RECON` ran, then `shape.md`, each once, since the spec writer did not read what the planner shaped from. In a build without spec work, where no `plan_input` exists, every `forge-dev` dispatch lists `task.md`, when present, and `shape.md` instead, since they are dev's only account of the change. There the internal reviewer and a `RECONCILE` verifier also get `shape.md`: with no specs or plan, it is what the change is reviewed against and what says whether a pattern's work is done.

A dispatch interrupted during shaping is re-derived like any other (*Invocation*), and the re-dispatched planner writes `shape.md` whole. A pending shaping approval is returned again until answered.

## Phases

| Phase | Flow | Agent and mode |
|---|---|---|
| `INIT` | all | — (awaits `start`) |
| `RECON` | build, triage, idea | `forge-scout` `PRE_PLAN` (build), `TRIAGE` (triage), or `IDEA` (idea) |
| `PROPOSE` | idea, triage | `forge-planner` `propose` |
| `SHAPE` | build | `forge-planner` `shape` |
| `PLAN_S1` … `PLAN_S4` | build, LID repo, spec work | `forge-spec-writer` `strict` or `auto`, by mode |
| `PLAN` | build, naive repo, spec work | `forge-spec-writer` `naive` |
| `POST_PLAN` | build, spec work | `forge-verifier` `POST_PLAN` |
| `PRE_QA` | build, two-pass | `forge-verifier` `PRE_QA` |
| `QA_SKEL` | build, two-pass, pass 1 | `forge-qa` `skeleton` |
| `PRE_DEV` | build, two-pass | `forge-verifier` `PRE_DEV` |
| `DEV_STUB` | build, two-pass, pass 1 | `forge-dev` `stub` |
| `QA_FULL` | build, spec work | `forge-qa` `full` |
| `POST_QA` | build, spec work | `forge-verifier` `POST_QA` |
| `DEV_FULL` | build | `forge-dev` `full` |
| `VERIFY_FINAL` | build | `forge-verifier` `VERIFY_FINAL` |
| `REVIEW_INTERNAL` | build | `forge-reviewer` `internal` |
| `PUBLISH` | build | `forge-publisher` `push` or `merge` |
| `CI_WATCH` | build, after `push` | `forge-scout` `CI_WATCH` or `CI_RERUN` |
| `PR_FETCH` | pr_review | `forge-scout` `PR_FETCH` |
| `PR_REVIEW` | pr_review | `forge-reviewer` `external_pr` |
| `REPORT` | all | `forge-reporter` `draft`, then `send` |
| `RECONCILE` | build | `forge-verifier` `RECONCILE` |
| `COUNCIL` | build; idea and triage for `CONCERNS` | `forge-council` (mode = blocker kind) |
| `REPAIR` | build | head of `repair_queue`, mode `repair` |
| `DONE` | all | — |

`Forge-Stage` values carried in `stage`: `LID-S1` … `LID-S4`, `NAIVE-PLAN`, `COLLAB-SKEL`, `COLLAB-STUB`, `LID-S5` (QA full), `LID-S6` (dev full), `REPAIR`. In a naive repository QA full and dev full use `NAIVE-TESTS` and `NAIVE-IMPL`.

## Transition Table — Build Flow

A row applies when the current phase and the accepted envelope status match. Pauses are listed with the user decisions they accept.

| Phase | Status | Next |
|---|---|---|
| `INIT` | `start` event | `RECON` if `identity.issue` is set; else `SHAPE` |
| `RECON` | `OK` | `SHAPE`; the workstream's `scout/` directory, which holds the scout's brief, joins the planner's `context_refs` |
| `SHAPE` | `SHAPE_READY` | Record `scope_manifest.assigned`. `delivery`: apply the planner's call. Any other mode: pause `plan_approval` → `approve` (optional `option` `spec` or `skip`): apply the call; `revise`: re-dispatch `SHAPE` with `notes` (*Shaping and Spec Work*) |
| `PLAN_Sn` | `STAGE_COMPLETE` | Mode with approval after every stage: pause `plan_approval` → `approve`: `PLAN_S(n+1)`; `revise`: re-dispatch `PLAN_Sn` with `notes`. Any other mode: `PLAN_S(n+1)` |
| `PLAN_Sn` / `PLAN` | `READY_FOR_QA` | Record `scope_manifest.assigned` (empty when the plan changes only plan paths) and `plan_input`. Mode with a plan approval: pause `plan_approval` → `approve`: set `plan_base_sha = HEAD`, `scope_manifest.remaining = assigned`, `completed = []`, go to `POST_PLAN`; `revise`: re-dispatch the current planning phase with `notes`. `delivery`: the same as `approve`, without pausing |
| `SHAPE` / `PLAN_Sn` / `PLAN` | `CONCERNS` | Blocker `CONCERNS` |
| `POST_PLAN` | `PASS` | `scope_manifest.assigned` empty: `VERIFY_FINAL`. Otherwise two-pass: `pass = 1`, `PRE_QA`; single pass: `QA_FULL` |
| `POST_PLAN` | `AUDIT_FAILED` | Blocker `AUDIT_FAILED` |
| `PRE_QA` | `PARTIAL_REMAINING` | Record scope; pass 1: `QA_SKEL`; pass 2: `QA_FULL` |
| `PRE_QA` | `NOTHING_REMAINING` | Record scope; pass 1: `PRE_DEV`; pass 2: `PRE_DEV` |
| `QA_SKEL` | `SKELETON_COMMITTED` | Mode with an edit window after `QA_SKEL`: pause `edit_window` → `continue`: `PRE_DEV`. Otherwise `PRE_DEV` |
| `PRE_DEV` | `PARTIAL_REMAINING` | Record scope; pass 1: `DEV_STUB`; pass 2: `DEV_FULL` |
| `PRE_DEV` | `NOTHING_REMAINING` | Record scope; pass 1: `pass = 2`, `PRE_QA`; pass 2: `VERIFY_FINAL` |
| `DEV_STUB` | `STUBS_COMMITTED` | Mode with an edit window after `DEV_STUB`: pause `edit_window` → `continue`: `pass = 2`, `PRE_QA`. Otherwise `pass = 2`, `PRE_QA` |
| `QA_FULL` | `TESTS_COMMITTED` | `POST_QA` |
| `POST_QA` | `PASS` | Next is `PRE_DEV` in a two-pass build, `DEV_FULL` in a single pass. Mode with an edit window after `POST_QA`: pause `edit_window` → `continue`: next. Otherwise next |
| `POST_QA` | `AUDIT_FAILED` | Blocker `AUDIT_FAILED` |
| `DEV_STUB` / `DEV_FULL` | `TEST_CHANGE_REQUESTED` or `CONTRACT_MISMATCH` | Blocker of that kind |
| `DEV_FULL` | `IMPLEMENTATION_COMPLETE` | Mode with an edit window after `DEV_FULL`: pause `edit_window` → `continue`: `VERIFY_FINAL`. Otherwise `VERIFY_FINAL` |
| `VERIFY_FINAL` | `PASS` | Run the commit gate (below); on success set `verifier_pass_sha = HEAD`, go to `REVIEW_INTERNAL`; on failure see *Commit gate* |
| `VERIFY_FINAL` | `AUDIT_FAILED` or `TESTS_FAILED` | Blocker of that kind |
| `REVIEW_INTERNAL` | `REVIEW_APPROVED` | Set `reviewer_pass_sha = HEAD`; pause `publish_approval`, naming any merged specs (*Merged specs*, below) and, when the repository has no `origin` remote, that push is unavailable (*Publish without an origin*, below) → `approve` with `option` `push` or `merge` (`merge` only, without an `origin`): `PUBLISH`; `hold`: stay paused |
| `REVIEW_INTERNAL` | `CHANGES_REQUESTED` | Blocker `CHANGES_REQUESTED` |
| `PUBLISH` | `PUBLISHED` | `REPORT` (push target only) |
| `PUBLISH` | `MERGE_READY` | Pause `manual_merge`: the user merges the branch into `identity.base_branch` themselves → `done`: `close` when `HEAD` is an ancestor of the base branch, otherwise pause again with that finding |
| `PUBLISH` | `MERGE_BLOCKED` | Stop `MERGE_BLOCKED` with the gate's findings |
| `PUBLISH` | `PUBLISH_REFUSED` | Pause `publish_approval` again, with the publisher's reason added to the question (*Publish without an origin*, below) |
| `CI_WATCH` | `CI_GREEN` | `close` |
| `CI_WATCH` | `CI_FAILED` | Blocker `CI_FAILED` |
| `CI_WATCH` | `CI_NONE` | Pause `ci_none`, giving the scout's reason in the question (*No CI verdict*, below) → `approve`: `close`; `wait`: re-dispatch `CI_WATCH` |
| `REPORT` | `REPORT_DRAFTED` | Pause `report_approval`, with `report_input` (the draft) in `context_refs` → `approve`: re-dispatch reporter `send`; `revise`: re-dispatch reporter `draft` with `notes`; `skip`: as for `REPORT_SENT` |
| `REPORT` | `REPORT_SENT` | `CI_WATCH` |
| `RECONCILE` | `PASS` | Replace `scope_manifest.completed` and `remaining` with the envelope's scope; go to `after_reconcile` with `after_reconcile_opts`, and clear both |
| `COUNCIL` | `COUNCIL_RULING` | See *Blockers and Council* |
| `REPAIR` | `REPAIR_COMMITTED` | When the agent is `forge-spec-writer` and the envelope carries `scope.assigned`, replace `scope_manifest.assigned` with it and return through `POST_PLAN`. When the agent is `forge-planner` and the envelope carries `scope.assigned`, replace `scope_manifest.assigned` with it, keep in `completed` only patterns still assigned, put the rest in `remaining`, and keep `resume_phase`; accepted only in a build without spec work (`lifecycle.spec_work` `false`) and only when it is a scope dev can build (*Shaping and Spec Work*), otherwise `ENVELOPE_INVALID`. Pop the queue head; next queue item, or `resume_phase` when empty |
| `QA_SKEL` / `QA_FULL` / `REPAIR` (qa) | `CONTRACT_MISMATCH` | Blocker `CONTRACT_MISMATCH` |
| any phase dispatching `forge-qa` or `forge-dev` | `HUMAN_CODE_CHANGE_REQUESTED` | See *Human-Code Approvals*. The planner and the spec writer never return it: the planner commits nothing, and spec-writer commits are exempt from the human-code rule (gates design) |

In the build and PR review flows, every `REPORT` dispatch carries exactly one `context_refs` entry, `report_input`: the publisher's `PUBLISHED` envelope, the reviewer's `PR_REVIEW_READY` envelope, or the reporter's own latest `REPORT_DRAFTED` envelope when it sends or revises that draft. The reporter sends exactly the draft the user saw.

Every `forge-dev` dispatch — `DEV_STUB`, `DEV_FULL`, and every dev repair — lists `plan_input`, when set, once in `context_refs` (in a build without spec work, `task.md` and `shape.md` instead: *Shaping and Spec Work*). That envelope's summary names the edits the plan makes that no test checks — an `@spec` tag, a comment, prose in a profile or skill reference (spec writer design, *Scope*) — and the envelope is the only place they are written down, so dev reads the plan's full edit list and not only what the failing tests demand. A dev that still skips one is caught at `VERIFY_FINAL`, where an assigned pattern no commit touched fails the audit (verifier design). The dev repair that failure queues reads the same list, so the repairing dev learns which edit the plan asked for at that pattern, not only the pattern's name.

A `push` publish creates or updates the pull request before CI is watched, because many repositories run CI only on pull requests. Forge never merges into the base branch itself. The `merge` target only confirms the merge is possible and hands it to the user; once the branch is merged there is no remote branch for CI or a pull request, so the workstream closes. After a `MERGE_BLOCKED` stop, the user typically merges `main` into the branch; the next call sees that as drift and the branch goes back through verification and review before publishing again.

### Agent errors

Any agent may return `ERROR` with `escalation.details` when it cannot do its job at all (a tool is missing, authentication failed, the test runner cannot start) or when it cannot go on without a choice its mode gives it no other way to ask for (a repair that reveals a fork). In every phase and flow, an accepted `ERROR` pauses `agent_error` in the current phase. The payload is `{agent, mode, details}`, from the failed dispatch and the envelope's `escalation.details` (its `summary` when it gives no details), and the question names the agent and the phase and gives the details whole.

The only option is `retry`, with optional `notes`. It runs the failed dispatch again, with the notes added to those it had (*Repeated Dispatches*). There is no option that stops: the pause is the stop, a call with no event returns it again, and a user who does not want to go on leaves it unanswered or drops the workstream.

The agent's own commits are accounted for as with any other envelope (*Drift and Dirty Trees*, step 3), so they cost no `RECONCILE`. `scope_manifest` stays as it was: a retried builder may be given paths its first attempt finished and finds that work in the branch, and a retried repair runs its item again. `VERIFY_FINAL` checks the result either way.

### Entry guards

Before dispatching, the router enforces:

- `REVIEW_INTERNAL` requires `verifier_pass_sha == HEAD`; otherwise it goes to `VERIFY_FINAL`. Any `notes` the dropped dispatch held, which only a retry after a reviewer's error gives it, move to `lifecycle.user_notes`, with `awaiting` `agent_error` and `phase` `REVIEW_INTERNAL`, so the verifier and the review that follows get them.
- `PUBLISH` requires `verifier_pass_sha == reviewer_pass_sha == HEAD` and a clean tree; otherwise it goes to `VERIFY_FINAL` (SHA mismatch) or pauses `dirty_tree`.

### Commit gate

On a `VERIFY_FINAL` `PASS`, the router itself runs the gate checks (`verify_gate.py` trailer, boundary, and human-code checks over `workstream_base_sha..HEAD`, or over every first-parent commit reachable from `HEAD` when `workstream_base_sha` is `null`). The range starts at the workstream's base so the spec writer's commits are checked too; the gate exempts spec-writer commits from the human-code check. The verifier spoke's own claim is not enough to set `verifier_pass_sha`: the checks that can be computed are computed here.

A gate error names a commit already in the branch, and agents cannot rewrite history, so no repair dispatch can clear it:

- When every error finding is `HUMAN_CODE_MODIFIED`, the router pauses `human_code_approval` presenting each finding's commit, path, and lines. `approve` appends one approval per finding — `{id, agent: the commit's Forge-Agent, paths: [path], ranges: {path: lines}, base_sha: the commit's parent, approved_by: "user"}` — and re-dispatches `VERIFY_FINAL`; `reject` stops with `GATE_REJECTED`.
- Otherwise the router stops with `GATE_UNREPAIRABLE` and the error findings. The user rewrites the branch themselves; the next call sees that as drift and verifies again.

### Merged specs

A merge from another branch can bring in specs nobody has implemented yet; they are not the workstream's (verifier design, *Merged specs*), but the user decides whether to take them up. In a LID repository, before pausing `publish_approval`, the router calls `lid_check.py`'s importable check on the workstream's state and, when its `merged_specs` is not empty, records the IDs in the pause's `merged_specs` and adds a line naming them to the question. In the same way, a non-empty `unmarked_specs` (specs tested and tagged but still `[ ]`, verifier design) is recorded in the pause's `unmarked_specs` with a line naming them, so the user can mark them before merging. Publishing is the last step the user approves before the branch leaves the worktree, so every workstream that publishes shows the list at each `publish_approval`, computed by a script on every entry to the pause, including one raised again after `hold` or a refusal.

### Publish without an origin

A repository can have no `origin` remote: a local-only project, or a sandbox. On every entry to `publish_approval`, including one raised again after `hold` or a refusal, the router runs `git remote get-url origin` in the worktree. When it fails, the pause's payload carries `no_origin: true` and the question gains a line saying push is unavailable; the options stay `approve` and `hold`, but `approve` with `option` `push` is `EVENT_INVALID` ("push needs an origin remote") and only `merge` is accepted. `no_origin` is meaningful only at `publish_approval`; it is recomputed at each entry, so a remote added or removed while paused is seen at the next entry. A user who cannot push then reaches `manual_merge`, and `done` closes the workstream without a `dropped` record.

When `forge-publisher` returns `PUBLISH_REFUSED`, for any reason (no `origin` found late, a failed gate, a rejected push), the router pauses `publish_approval` again with `refused` set to the publisher's reason in the payload and the reason added to the question. The user chooses `merge` or `hold`, or `push` when an origin exists; `hold` is always offered, so the loop always ends. `hold` returns the pause without `refused`. A refusal is not counted by `attempt_limit`: each one passes through the user, whose answer starts a fresh count (*Attempt Limits*). `MERGE_BLOCKED` remains a stop: it names a conflict or missing base the user fixes outside Forge. The publisher keeps its own `origin` check as a backstop for a remote removed after the pause.

### No CI verdict

`CI_NONE` means the scout has no verdict to act on: nothing ran and nothing will, or the pull request was merged or closed before its checks all passed (scout design, *CI_WATCH*). Whether to close depends on which, so the `ci_none` question is the envelope's `summary`, which states the reason, followed by the choice to close the workstream or wait and watch again. When the `summary` is empty or only whitespace, the question says that no CI runs were found and offers the same choice.

## Transition Table — PR Review Flow

| Phase | Status | Next |
|---|---|---|
| `INIT` | `start` event | `PR_FETCH` |
| `PR_FETCH` | `OK` | `PR_REVIEW`, with the fetched diff and threads in `context_refs` |
| `PR_REVIEW` | `PR_REVIEW_READY` | `REPORT` (reporter drafts the review submission) |
| `REPORT` | `REPORT_DRAFTED` | As in the build flow |
| `REPORT` | `REPORT_SENT` | `close` |

## Transition Table — Idea and Triage Flows

Both flows study a change without making it: nothing commits, and the only outward action is the issue (idea) or issue comment (triage) the user approves.

| Phase | Status | Next |
|---|---|---|
| `INIT` | `start` event | `RECON` |
| `RECON` | `OK` | `PROPOSE`; the workstream's `scout/` directory joins the planner's `context_refs` |
| `PROPOSE` | `PROPOSAL_READY` | `REPORT` (reporter `draft`) |
| `PROPOSE` | `CONCERNS` | Blocker `CONCERNS`, as in the build flow: the council drafts options, the user signs off, and `PROPOSE` is dispatched again with the matrix in `context_refs` and, in `notes`, the blocked dispatch's `notes` followed by the chosen option's `delta`. `council_signoff` here also offers `leave_open` (below) |
| `REPORT` | `REPORT_DRAFTED` | Pause `report_approval`, with `report_input` (the draft) in `context_refs` → `approve`: re-dispatch reporter `send`; `revise`: re-dispatch reporter `draft` with `notes`; `replan`: dispatch `PROPOSE` with `notes` and with `propose_context_refs` followed by `proposal.md` and the rejected draft (`report_input`) as `context_refs` |
| `REPORT` | `REPORT_SENT` | Set `report_url`; pause `promotion`, naming `report_url` → `promote`: set `lifecycle.promote` and `close` with `promote` `{issue, proposal}`; `close`: `close` |
| `COUNCIL` | `COUNCIL_RULING` | As for `CONCERNS` in *Blockers and Council*; `council_signoff` always pauses |

Every `PROPOSE` dispatch records its `context_refs` in `lifecycle.propose_context_refs`. The reporter's `context_refs` in these flows are exact, never carried forward from the dispatch they replace: a `draft` after `PROPOSAL_READY` carries `report_input` (the planner's `PROPOSAL_READY` envelope) followed by `proposal.md` in the workstream's state directory, which the planner wrote; a revised `draft` carries `report_input` (the reporter's latest `REPORT_DRAFTED` envelope) followed by `proposal.md`; `send` carries only that `report_input`, so it sends exactly the draft the user saw. `replan` and the `promotion` pause exist only in these flows: `replan` at a `report_approval` of another flow is `EVENT_INVALID`. `skip` is not offered at their `report_approval`, since sending is the point of the flow; a user who wants nothing sent drops the workstream.

Three envelope checks apply only in these flows; each failure is `ENVELOPE_INVALID` and changes nothing:

- `PROPOSAL_READY` requires `proposal.md` in the workstream's state directory, not empty and rewritten during the dispatch (its `st_mtime_ns` is not `null` and differs from `lifecycle.dispatched.proposal_mtime_ns`), and an empty `files_touched`. A `PROPOSE` planner therefore always rewrites `proposal.md`, even when the proposal stands.
- `REPORT_SENT` requires `report.url`. In an idea workstream it must be an issue URL of the workstream's repository, in the form `resolve_state.py new --issue` accepts, since promotion passes it there.
- A `COUNCIL_RULING` on a `PROPOSE` blocker may route only to `forge-planner` or to nobody: every `route_to`, top-level and per option, is `[]` or `["forge-planner"]`. Either way the blocker is resolved and `PROPOSE` runs again; `reject` re-dispatches the council once, as in the build flow.

**Leaving a fork open.** A proposal need not settle every choice: the user may accept none of the council's options and leave the decision to whoever reads the issue. At a `council_signoff` in these flows, `leave_open` (with optional `notes`) resolves the blocker, records a `council_decisions` entry with `option` `null` and `approved_by` `"user"`, and dispatches `PROPOSE` again with the matrix in `context_refs` and, in `notes`, the blocked dispatch's `notes`, then an instruction to present the council's options and its recommendation as an open decision, unresolved, then the user's notes. The entry records only that the user approved none of the council's options. Whether the decision stays open is recorded in `proposal.md` alone: the user's notes may settle it after all (planner design, *Proposal*), and a later `replan` may settle or reopen it. The draft that follows goes through `report_approval` as usual. `leave_open` at a `council_signoff` in the build flow is `EVENT_INVALID`, because building needs one answer.

In `promote`, `issue` is `identity.issue` for a triage workstream and `report_url` for an idea workstream; `proposal` is the absolute path of `proposal.md`. The Hub carries it out with one `resolve_state.py promote` call (workstream-state design), which creates the build workstream before closing this one. A failure before the close leaves this one open and unchanged. When only the close fails, the build workstream stays open with its lock held by the caller and this one stays open; a repeated `promote` takes that build workstream through its `identity.promoted_from` instead of creating another, and finishes the close. Until a `promote` call succeeds the state directory remains at `DONE` with `lifecycle.promote` set, so the next call returns the same `close` and the study is never lost.

The worktree is detached at the default branch and nothing should commit there. `new` sets `last_known_head_sha` to `workstream_base_sha`, so even a commit made before the first dispatch is drift. `RECONCILE` and `REPAIR` are never reached in these flows: any drift stops with `WORKTREE_MOVED` (*Drift and Dirty Trees*). A dirty tree before a `PROPOSE` or `COUNCIL` dispatch pauses `dirty_tree` with `stash` as the only option, since a checkpoint would commit on the detached `HEAD`.

## Blockers and Council

A blocker status appends `{id, kind, agent, phase, details, context_refs, notes}` to `blockers`, sets `resume_phase`, and routes by kind. The blocker's `context_refs` and `notes` are those of the dispatch that raised it, so the council and the repairs its ruling queues read what the blocked spoke read, and the council sees what the blocked spoke was asked. A blocker raised while in `REPAIR` keeps the existing `resume_phase`, and the repairs its ruling queues go to the front of `repair_queue`, so the interrupted repair runs after them and the detour still returns where it began.

| Kind | Raised by | Council panel | User sign-off | After approval |
|---|---|---|---|---|
| `CONCERNS` | planner, in `SHAPE` or `PROPOSE`; spec writer, in a planning phase | `pm`, `architect`, `critic` | Always | Re-dispatch the blocked phase (`SHAPE`, the planning phase, or `PROPOSE`) with the ruling's matrix in `context_refs` and the blocked dispatch's notes followed by the chosen option's `delta` in `notes` |
| `TEST_CHANGE_REQUESTED`, `CONTRACT_MISMATCH` | dev, or qa for `CONTRACT_MISMATCH` | `senior-dev`, `architect` | Unless auto-resolve applies | Queue the ruling's `route_to` agents with its delta; resume the blocked phase. An empty `route_to` resolves the blocker and runs the blocked phase again (in `REPAIR`, the interrupted item, with the delta added to its notes) with the blocked dispatch's notes followed by the delta in `notes` |
| `AUDIT_FAILED` | verifier | `architect`, `senior-dev` | Unless auto-resolve applies | Queue the ruling's `route_to` agents with its delta; resume the failed verifier phase |
| `TESTS_FAILED` | verifier, in `VERIFY_FINAL` only | `debugger`, `senior-dev` | Unless auto-resolve applies | Queue the ruling's `route_to` agents with its delta; resume `VERIFY_FINAL` |
| `CI_FAILED` | scout | `debugger`, `senior-dev` | Unless auto-resolve applies | Queue the ruling's `route_to` agents with its delta; resume `VERIFY_FINAL`. An empty `route_to` (a flaky failure) resolves the blocker and goes to `CI_WATCH` with mode `CI_RERUN`, which re-runs the failed jobs and watches again |
| `CHANGES_REQUESTED` | reviewer | none | Only when a finding routes to the planner or the spec writer (pause `findings_signoff`) | Queue repairs for each `route_to` agent in arrow order (planner, spec writer, qa, dev); resume `VERIFY_FINAL` |

**Auto-resolve applies** when the mode applies council rulings without asking (`delivery`) and the ruling's `requires_user` is `false`. Otherwise the router pauses `council_signoff`, presenting the ruling's options; `approve` (with the chosen `option`, which must be one of the ruling's option labels, otherwise `EVENT_INVALID`) records a `council_decisions` entry `{id, blocker_id, panel, option, approved_by: "user"}`, where `panel` is the ruling's `panel` (the personas actually convened) and applies the "after approval" column using that option's `route_to` and `delta`, with any notes the user gave placed after the `delta` wherever it goes (*Notes with an Answer*); auto-resolve applies the recommended option's and records the entry with `approved_by: "auto"`; `reject` with `notes` re-dispatches the council once with those notes.

Before dispatching the council, the router writes the blocker to `council/<blocker id>.json` in the workstream's state directory and puts that file first in `context_refs`, followed by the `context_refs` of the dispatch that raised the blocker. The returned ruling is stored on the blocker as `ruling`, so a `council_signoff` answered in a later session applies exactly the ruling the user was shown. A ruling for `AUDIT_FAILED` or `TESTS_FAILED` with an empty `route_to` needs no repair: the blocker is resolved and the failed phase runs again. The applied option's `route_to` limits which agents the queue may contain; a ruling whose top-level or option `route_to` names an agent outside `forge-planner`, `forge-spec-writer`, `forge-qa`, `forge-dev` is an envelope error.

Whenever a ruling runs the blocked dispatch again — `SHAPE`, the planning phase, or `PROPOSE` after `CONCERNS` (approved or left open), or the blocked phase after an empty `route_to` for `TEST_CHANGE_REQUESTED` or `CONTRACT_MISMATCH` — its `notes` are the blocker's `notes` followed by the ruling's text and then the user's notes given with the approval, each on its own line and each left out when empty, and `null` when all are. What the user asked of the blocked dispatch therefore survives the fork, and the ruling's text reads as a change to it. An empty `delta` adds no line; the planner or spec writer then applies the chosen option as the matrix describes it (planner and spec writer designs, *After a council ruling*).

Resolving a blocker removes it from `blockers`. Each repair-queue item names its blocker in `blocker_id` and carries the applied option's `delta`, followed by the user's notes given with the approval, as `notes` and the ruling's matrix followed by the blocked dispatch's `context_refs` as `context_refs`; a `forge-dev` item is dispatched with `plan_input` added (*Transition Table — Build Flow*), since a blocked verifier or reviewer dispatch never read it. When an item completes and no remaining item names the same blocker, that blocker is removed, so a blocker raised during a repair is removed when its own repairs finish, not with the outer one.

`lifecycle.blocker_counts` counts blockers raised per kind over the workstream's life. Raising a fourth blocker of the same kind pauses `attempt_limit` instead of routing it, with the same `retry` (resets that kind's count) and `stop` options as the per-phase limit. This bounds loops that re-enter phases — review, repair, verify, review — which the per-phase count alone resets.

## Human-Code Approvals

`HUMAN_CODE_CHANGE_REQUESTED` pauses `human_code_approval`, presenting the paths and line ranges from the escalation. `approve` appends `{id, agent, paths, ranges, base_sha, approved_by: "user"}` to `approvals`, with `base_sha` set to the escalating envelope's `head_sha` (the commit whose lines the user was shown), and re-dispatches the same phase with the approval ID, then any notes the user gave, appended to the replaced dispatch's `notes`; `reject` re-dispatches the same phase with the user's notes appended to the replaced dispatch's `notes`. In `REPAIR`, the replaced dispatch's notes are the queue item's, so its delta is kept either way. The gate component treats an approval as covering only the listed ranges as they stood at `base_sha`.

## Drift and Dirty Trees

On every call, after any event is applied, a workstream whose worktree is detached (`pr_review`, `idea`, or `triage`) stops with `WORKTREE_MOVED` on any drift, and steps 1, 2, 3, and 5 do not apply; nothing should commit there, so there is nothing to reconcile. The stop leaves state unchanged and repeats on every call until `HEAD` is back at `last_known_head_sha` (the user resets the worktree, for example `git checkout --detach <sha>`) or the user drops the workstream. In a build workstream:

1. **Drift `ahead` with human commits, `behind`, or `diverged`:** set `verifier_pass_sha` and `reviewer_pass_sha` to `null`. If the next phase is already a verifier phase (`PRE_QA`, `PRE_DEV`, `POST_QA`, `VERIFY_FINAL`, `RECONCILE`), continue to it. Otherwise set `after_reconcile` to the next phase — or to `VERIFY_FINAL` when the next phase is `REPORT` or `CI_WATCH`, whose commits were never verified, reviewed, or pushed — save what that dispatch was to carry in `after_reconcile_opts` (*Repeated Dispatches*), and go to `RECONCILE`. In both cases set `last_known_head_sha = HEAD`.
2. **Drift `ahead` with only Forge commits** from a dispatch whose envelope never arrived (the session ended while the spoke ran): treated as in step 1, so the verifier accounts for the work before the phase is retried.
3. **Applied envelope from a committing agent, `ERROR` included:** set `last_known_head_sha = head_sha`. When the envelope's range also holds commits from someone else and the envelope leads to a pause, `last_known_head_sha` keeps its value from before the call, so those commits are still reported as drift when the pause is answered rather than absorbed into the anchor.
4. **Outstanding dispatch on a dirty tree:** returning an outstanding dispatch again counts as dispatching, so a dirty tree pauses `dirty_tree` as in step 7. The changes may be the unfinished work of a spoke whose session ended, or the user's own edits; the question says so, because only the user can tell which, and a `checkpoint` records them as human-authored.
5. **Workstream about to close:** drift found on a call that would return `close` goes to `RECONCILE` with `after_reconcile = VERIFY_FINAL`, so the new commits are verified and reviewed before the workstream finishes.
6. **First dispatch:** when `last_known_head_sha` is still `null`, dispatching sets it to `HEAD`, so commits made before the first spoke commit are still seen as drift. (Idea and triage workstreams never reach this: `new` sets the anchor.)
7. **Dirty tree:** before dispatching any agent except `forge-scout` and `forge-reporter`, pause `dirty_tree` with options `checkpoint` (the Hub commits the changes as `wip(user): partial implementation`, without Forge trailers) and `stash`. In an `idea` or `triage` workstream `stash` is the only option. For `stash` the Hub runs `git stash push -u -m "forge:<workstream>"`, reports the stash it made, and never restores it; the stash is the user's to apply. The answer clears the pause; the next call re-checks the tree.

A pause that is waiting for the user is not disturbed by drift: drift is handled when the pause is answered.

## Attempt Limits

Each dispatch into a phase increments `attempts[phase]`; entering a phase from another phase resets its count, and so does dispatching the next item of the repair queue, so in `REPAIR` the limit counts retries of one repair rather than the length of the queue. A phase about to be dispatched for the fourth time pauses `attempt_limit` instead, with options `retry` (resets the count) and `stop`. This bounds automatic loops: repeated verifier failures, repeated council rulings that do not resolve a blocker, and crash–retry loops.

A dispatch made while applying a user event — `revise`, `reject`, `wait`, an approval that re-dispatches the same phase, or `retry` at `agent_error` or `attempt_limit` — sets that phase's count to `1` and is never paused by the limit. The user's answer is new input, so the automatic retries after it start a fresh count; loops that pass through the user each time remain bounded by the per-kind blocker count, or, for an agent that fails on every retry, by the user, who answers each error.

## Statuses by Phase

Besides `ERROR`, which every dispatch may return, the router accepts exactly these statuses:

| Phase | Accepted |
|---|---|
| `RECON`, `PR_FETCH` | `OK` |
| `PROPOSE` | `PROPOSAL_READY`, `CONCERNS` |
| `SHAPE` | `SHAPE_READY`, `CONCERNS` |
| `PLAN_S1`–`PLAN_S4` | `STAGE_COMPLETE`, `READY_FOR_QA`, `CONCERNS` |
| `PLAN` | `READY_FOR_QA`, `CONCERNS` |
| `POST_PLAN`, `POST_QA` | `PASS`, `AUDIT_FAILED` |
| `PRE_QA`, `PRE_DEV` | `PARTIAL_REMAINING`, `NOTHING_REMAINING` |
| `QA_SKEL` | `SKELETON_COMMITTED`, `CONTRACT_MISMATCH`, `HUMAN_CODE_CHANGE_REQUESTED` |
| `QA_FULL` | `TESTS_COMMITTED`, `CONTRACT_MISMATCH`, `HUMAN_CODE_CHANGE_REQUESTED` |
| `DEV_STUB` | `STUBS_COMMITTED`, `TEST_CHANGE_REQUESTED`, `CONTRACT_MISMATCH`, `HUMAN_CODE_CHANGE_REQUESTED` |
| `DEV_FULL` | `IMPLEMENTATION_COMPLETE`, `TEST_CHANGE_REQUESTED`, `CONTRACT_MISMATCH`, `HUMAN_CODE_CHANGE_REQUESTED` |
| `VERIFY_FINAL` | `PASS`, `AUDIT_FAILED`, `TESTS_FAILED` |
| `REVIEW_INTERNAL` | `REVIEW_APPROVED`, `CHANGES_REQUESTED` |
| `PUBLISH` | `PUBLISHED`, `MERGE_READY`, `MERGE_BLOCKED`, `PUBLISH_REFUSED` |
| `CI_WATCH` | `CI_GREEN`, `CI_FAILED`, `CI_NONE` |
| `REPORT` | `REPORT_DRAFTED`, `REPORT_SENT` |
| `RECONCILE` | `PASS` |
| `COUNCIL` | `COUNCIL_RULING` |
| `REPAIR` | `REPAIR_COMMITTED`, `CONTRACT_MISMATCH`, `HUMAN_CODE_CHANGE_REQUESTED` |
| `PR_REVIEW` | `PR_REVIEW_READY` |

`TESTS_FAILED` is accepted only in `VERIFY_FINAL`: earlier verifier phases expect red tests, so failing tests there are not a blocker.

## Statuses by Mode

The transition table lists which statuses each phase accepts. Within a phase, the mode narrows them further:

| Phase and mode | Not accepted |
|---|---|
| `PLAN_S1`–`PLAN_S3`, spec-writer mode `strict` | `READY_FOR_QA` (strict planning finishes only at stage 4) |
| `PLAN_S4`, spec-writer mode `strict`; any planning phase, spec-writer mode `auto` | `STAGE_COMPLETE` |
| `REPORT`, `draft` | `REPORT_SENT` |
| `REPORT`, `send` | `REPORT_DRAFTED` |
| Any `forge-planner` or `forge-spec-writer` dispatch | `HUMAN_CODE_CHANGE_REQUESTED` |
| `REPAIR`, any agent | Every status but `REPAIR_COMMITTED`, `ERROR`, `HUMAN_CODE_CHANGE_REQUESTED` (except from `forge-planner` and `forge-spec-writer`), and, for `forge-qa`, `CONTRACT_MISMATCH` |

## Context Carried into Re-dispatches

A dispatch of the same phase caused by a user answer (`revise`, `reject` of a human-code change, approval of a human-code change) keeps every `context_refs` entry of the dispatch it replaces and appends the new ones, so a spec writer revising stage 2 still has the scout's brief. `REPORT` dispatches are the exception: their `context_refs` are exactly those listed for each flow.

When the workstream directory holds `task.md` (the user's task description, written by `new --task-file`), every `forge-planner` and `forge-spec-writer` dispatch, every `forge-reviewer` dispatch in `REVIEW_INTERNAL`, and every `RECON` dispatch in an idea or triage workstream lists it first in `context_refs`, once, so the planner shapes, the spec writer plans, the reviewer reviews, and the scout searches against the user's own words.

## Notes with an Answer

The user can add notes to any answer. Each answer either passes them to an agent that can act on them or refuses them; none drops them silently. Notes holding only whitespace count as no notes.

| Pause and answer | Notes |
|---|---|
| `plan_approval` `approve` (shaping, a stage, or the finished plan); `edit_window` `continue` | Appended to `lifecycle.user_notes`, except where refused below |
| `council_signoff` `approve` | Placed after the chosen option's `delta`, in every repair item the ruling queues or in the dispatch it runs again |
| `findings_signoff` `approve` | Placed after the `notes` of every repair item the findings queued |
| `human_code_approval` `approve`, raised by an agent | Placed after the approval ID |
| `agent_error` `retry` | Placed after the failed dispatch's `notes`; in `REPAIR`, after the `notes` of the item at the head of `repair_queue`. Except where refused below |
| `revise`, `replan`, `leave_open`, and every `reject` | As each is described where its pause is |
| Every other answer | Refused |

**The user's requests.** Notes given with an approval or at an edit pause ask for something from the rest of the build, and the next dispatch is often not the one they are for: a test requested after the skeletons is for `forge-qa` in `QA_FULL`, and `forge-dev` runs in between. The router cannot tell from free text which role a note is for, so every later dispatch of the workstream carries the whole list in `user_notes`, and each agent finds what falls to it (spokes design, *The user's requests*). Entries stay to the end of the workstream; where two conflict, the later one holds. A pause that a mode switch answers adds none.

**Refused notes.** Notes are refused where no agent that could act on them follows the answer:

| Answer | What the message tells the user to do |
|---|---|
| `edit_window` `continue` when the next phase is `VERIFY_FINAL` | Make the edit and commit it, then continue without notes |
| `plan_approval` `approve` of the finished plan while `scope_manifest.assigned` is empty, so neither QA nor dev runs | Use `revise` |
| `council_signoff` `approve` of an option with an empty `route_to` on `AUDIT_FAILED`, `TESTS_FAILED`, or `CI_FAILED` | Use `reject` with the notes, or approve without them |
| `report_approval` `approve` or `skip` | Use `revise`; or answer without notes |
| `agent_error` `retry` when the failed dispatch was `forge-publisher` in either mode, `forge-reporter` in `send`, or `forge-scout` in `CI_WATCH` or `CI_RERUN`, which publish, send the approved draft, or watch and can do nothing else | Answer without notes |
| `human_code_approval` `approve` of gate findings; every answer to `publish_approval`, `manual_merge`, `ci_none`, `promotion`, `dirty_tree`, and `attempt_limit` | Answer without notes |

One function decides from the state, the decision, and the option whether the answer refuses its notes, and returns the message. The router stops with `EVENT_INVALID` and that message in `detail`, changing nothing, so the pause stays. `forge_hub.py answer` calls the same function before it writes an event (Commander design, *Pauses*). An answer that is invalid for another reason, such as an unknown decision or option, is not judged here; the router reports it.

## Repeated Dispatches

A dispatch that has to run again carries the `notes`, `context_refs`, and agent mode of the one it stands in for, read from `lifecycle.invoke`. It is a new dispatch: it gets a new `dispatch_id`, and `base_sha`, `assigned_scope`, and `user_notes` come from the current state, since a failed agent may have committed progress. Three cases repeat a dispatch:

- **The user answers `agent_error` with `retry`.** The repeat carries the failed dispatch's `notes` followed by the user's, each on its own line and each left out when empty, and `null` when both are. A `dirty_tree` pause in between keeps them.
- **A call with no event finds nothing outstanding**, and runs the current phase again, after a stop that leaves the phase in place, such as `MERGE_BLOCKED`. The same holds when drift is found while an agent is out, which ends that dispatch.
- **Drift sends the workstream through `RECONCILE` first.** What the next dispatch was to carry is saved in `after_reconcile_opts` and given to it when `RECONCILE` passes, whether it came from a user's answer, a ruling, a mode switch, or a repeat. When the next dispatch would have been the stored invocation under a new ID (after a `dirty_tree` pause over an outstanding dispatch), the notes, context files, and mode of that invocation are what is saved, because dispatching `RECONCILE` replaces it. A planning dispatch that had not started, and whose mode no `revise` fixed, takes its mode from `config.mode` when it finally runs, so a mode the user switches to during `RECONCILE` holds for it.

An agent mode is therefore kept where the phase alone does not give it: a failed reporter `send` runs again as `send`, a publisher `merge` as `merge`, a scout `CI_RERUN` as `CI_RERUN`, and a spec writer in the mode it had, as after `revise`. `context_refs` list each file once, although `COUNCIL` and `forge-dev` dispatches add files of their own that the stored list already holds. `REPAIR` takes its notes from the head of `repair_queue`, which keeps them until the repair completes, so the notes of a `retry` are added there, after the `delta` or finding. A repeat counts toward the attempt limit like any dispatch, except a `retry`, which is the user's answer (*Attempt Limits*).

`lifecycle.invoke` always belongs to the phase being repeated: `current_phase` moves without a dispatch only at a pause, and the answer to a pause brings its own notes and mode, except at `agent_error`, which is pending in the phase of the invocation it repeats.

When drift turns a `REPORT` or `CI_WATCH` target into `VERIFY_FINAL`, the dispatch it would have been is dropped, because the draft or the CI run describes commits that are no longer the end of the branch. Any `notes` a dropped `REPORT` dispatch held move to `lifecycle.user_notes`, with `awaiting` `report_approval` and `phase` `REPORT`, so the draft written after the new review follows them.

## Agent Modes

| Agent | Modes |
|---|---|
| `forge-planner` | `shape`, `repair`, `propose` |
| `forge-spec-writer` | `strict`, `auto`, `naive`, `repair` |
| `forge-qa` | `skeleton`, `full`, `repair` |
| `forge-dev` | `stub`, `full`, `repair` |
| `forge-verifier` | `POST_PLAN`, `PRE_QA`, `PRE_DEV`, `POST_QA`, `VERIFY_FINAL`, `RECONCILE` |
| `forge-reviewer` | `internal`, `external_pr` |
| `forge-scout` | `PRE_PLAN`, `TRIAGE`, `IDEA`, `PR_FETCH`, `CI_WATCH`, `CI_RERUN` |
| `forge-publisher` | `push`, `merge` |
| `forge-reporter` | `draft`, `send` |
| `forge-council` | the blocker kind |

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Router reads repository condition itself | Imports the wake logic and runs it on every call | Hub passes a wake report in | One call per step for the Hub, and the router can never act on a stale report. |
| Re-derivable decisions | No-event calls return the pending pause or the outstanding dispatch | Hub remembers what it was doing | The Hub's memory does not survive a session; state does. |
| Plan approval | Every mode but `delivery` pauses before any test or code: at shaping, and with spec work also on the finished plan | No pause until review in every mode | Planning output decides everything downstream; one approval is cheap compared with rebuilding against a wrong plan. `delivery` is for a user who hands the change over and approves only its publishing. |
| Pacing | One `config.mode`, read at each decision | Separate `plan_mode`, `collaborative`, and `council_auto_resolve` settings | The user picks and switches one name; every pause is derived from it, so no stored combination falls outside the six modes. |
| Build flow after a mode switch | Fixed at `POST_PLAN`; only edit windows and approvals follow the new mode | Re-derived at each phase | Switching mid-pass from two-pass to single pass would strand skeletons and stubs without their full counterparts; keeping the flow and dropping its pauses finishes the work cleanly. |
| Shaping approval | `plan_approval`, with `shape: true` in its payload and an `option` on `approve` that sets the spec call | A pause kind of its own; separate decisions for each call | The question is the same as at every plan approval — accept the planning output or revise it — so the Commander's handling and the mode-switch rule for `plan_approval` carry over; an `option` on `approve` already carries a choice at `publish_approval`. A new kind would repeat both for one extra choice. |
| Repository kind for the spec call | `config.repo_mode`, set from `detect_repo_mode()` when the workstream is created | Call `detect_repo_mode()` on the worktree when `SHAPE_READY` arrives | The planner's criterion and the router's choice of planning phase already read `config.repo_mode`; detecting again could disagree with both partway through a workstream. |
| Build without spec work | Straight to `DEV_FULL` after the shaping approval, with `plan_base_sha` set there and the shaping's scope as the build's scope | Through `POST_PLAN`; through `QA_FULL` with nothing to write | `POST_PLAN` audits specs or a `PLAN.md`, and none exist. Setting the plan anchors at the shaping approval lets `VERIFY_FINAL`'s untouched-pattern check, the scope facts, and the commit gate work unchanged. |
| Spec call after a mode switch | Fixed once applied | Re-decided by the new mode | The planning phases have run or been skipped by then; only a re-shaped workstream could change the call, and the user can drop and restart instead. |
| No spec work with an empty scope, or one holding test or plan patterns | Refused: `EVENT_INVALID` for the user's `skip`, `ENVELOPE_INVALID` for a planner's `SHAPE_READY` or repair | Accept any non-empty scope; drop the test and plan patterns and build the rest | Only the spec writer and QA may write docs and tests, so dev would leave those patterns untouched and `VERIFY_FINAL` would fail a build that could never finish. Dropping them loses requested work and leaves `shape.md` disagreeing with the scope. Accepted cost: a mixed change needs `revise` before it can skip spec work, a change to docs or tests alone always gets spec work, and a build already running without spec work cannot take on such a path through a planner repair. |
| `shape.md` freshness | Exists and holds more than whitespace | The `st_mtime_ns` comparison `PROPOSAL_READY` uses | The call the user approves travels in the envelope, not in `shape.md`, and an initial shaping has no earlier file. Accepted risk: after `revise` or an interrupted dispatch, a planner that returns without rewriting `shape.md` shows the user the earlier approach at the approval. |
| Who receives a fix | Specs and plan to `forge-spec-writer`; the shaping to `forge-planner`; tests to `forge-qa`; production code to `forge-dev` | Every intent fix to one agent | Each fix goes to the agent whose boundary holds what is wrong; the planner owns `shape.md`, which a build without spec work runs on, and the spec writer owns the plan paths. |
| Scope from a planner repair | Accepted only in a build without spec work, replacing the scope and keeping `resume_phase` | Accept it in every build; send the workstream back through a phase | With spec work the plan's scope governs and a shaping change cannot alter it. Without spec work there is no plan to verify again; a widened scope needs dev, which the same finding or ruling queues after the planner in arrow order, and `VERIFY_FINAL` fails a pattern no commit touched. |
| Repairs in a build without spec work | Routed as in any build: a council ruling may queue `forge-qa` | Forbid `forge-qa` repairs there | A change can break an existing test the user wants adjusted; the ruling still passes through the user outside `delivery`. Writing new tests for new behavior is what spec work is for, and the planner's criterion sends such changes there. |
| Kill switch | Checked by the router before anything else | Checked by the Hub before each router call | A script check cannot be skipped or mistyped, and it needs no shell command the harness may refuse in a worktree session. The guard still blocks every spoke tool call. |
| Reviewer findings | Routed straight to repairs; council not involved | Council (`senior-dev`, `critic`) triages findings first | Review findings are already specific and tagged with an owner; a council round adds cost without new information. A finding for the planner or the spec writer still needs the user's sign-off. |
| Publish approval | Always paused for the user, who chooses `push` or `merge` | Publish automatically after review | Pushing and merging are outward-facing and hard to undo. |
| Refused or unavailable push | `publish_approval` offers only `merge` and `hold` without an `origin`, and returns after `PUBLISH_REFUSED` | Offer push regardless and stop on refusal; only return after refusal | A refusal that stops leaves a user who has no remote, or a rejected push, with no way to choose `merge`; they would merge by hand and close the workstream as dropped, so the archive misstates it. Not offering an impossible push avoids the refusal in the common case. |
| Local merge | Forge checks the merge is possible; the user performs it | Forge merges into `main` | Changing `main` is the user's call; Forge stops at proving it would succeed. |
| Reason in the `ci_none` question | The scout's `summary`, with a fixed text when it is empty | A fixed question; a separate status and pause for a finished pull request | A fixed question saying that no CI runs were found is false when checks exist but had not finished or had failed, and the user would close on wrong information. A second pause would offer the same two answers. |
| Commit gate at `VERIFY_FINAL` | The router runs the computable checks before recording `verifier_pass_sha` | Trust the verifier's `PASS` | *Scripts over prompts*: a model's claim does not stand in for a check a script can make. |
| Where merged specs reach the user | Named in the `publish_approval` question, computed by the router | The Commander relays each spoke's summary; a separate pause | The router already runs scripted checks and the user already answers this pause; a summary relay would have a model copy IDs, and a pause of its own would interrupt every workstream a merge touched. |
| Empty-route ruling on a blocker raised in `REPAIR` | Re-run the interrupted repair item with the delta added to its notes | Jump to `resume_phase` | Jumping skips the interrupted item, which then stays in the queue unrun; re-running it keeps every queued repair. |
| Notes across a fork | The blocker keeps the raising dispatch's `notes`; the dispatch the ruling runs again gets them followed by the ruling's text | Only the ruling's text; the raising agent restates its `notes` in the `CONCERNS` details for the council to carry into each `delta` | Dropping them loses the user's `revise` or `replan` request, or a human-code approval ID, at every fork. A restatement depends on the model and covers only `CONCERNS`, and a `delta` that repeats the request duplicates it once the router keeps the notes. The council reads them in the blocker file. |
| Commit gate range | `workstream_base_sha..HEAD`, with planning commits exempt from the human-code check | `plan_base_sha..HEAD`; a separate gate run at plan approval | Starting at `plan_base_sha` leaves the spec writer's commits unchecked for trailers and boundaries. One range at one call site covers every Forge commit; the exemption reflects that the user approved the planning commits with the plan. |
| Guard-ran check | Refuse a result whose dispatch's guard record lacks the dispatched agent, with `GUARD_INACTIVE`, before the other envelope checks | Trust the installed guard; check at the verifier's phases only; report `ENVELOPE_INVALID` | Claude Code skips hooks silently in several cases, and a script check on every result catches all of them. Checking it first stops the Commander from offering an envelope retry that cannot fix an inactive guard; a code of its own names the real cause. |
| Envelope `head_sha` | `HEAD` or an ancestor of it; later commits are drift | Must equal `HEAD` | A user who commits while a spoke runs would otherwise make every envelope invalid; treating the extra commits as drift sends them through reconciliation instead. |
| Approval `base_sha` | The escalating envelope's `head_sha` | The dispatch's `base_sha` | The spoke may commit before escalating; the line ranges it reports refer to its own `head_sha`. |
| Repair mechanism | One `REPAIR` phase draining `repair_queue`, then `resume_phase` | A dedicated repair phase per blocker kind | Every blocker resolves the same way — run some fixes, then resume — so one mechanism covers them all. |
| Attempt limit | 3 automatic dispatches per phase, then ask; a dispatch caused by the user's answer restarts the count at `1` | Unbounded retries; a configurable limit; counting user-caused dispatches; not counting them without a reset | Bounds automatic loops with one rule. Counting the user's own re-dispatches would ask them to confirm an answer they just gave; restarting the count gives the new input a full set of retries. |
| An agent's `ERROR` | Every one pauses `agent_error`, answered only by `retry` with optional notes | A stop that the next call repeats; a pause for `REPAIR` errors alone; a field the agent sets in the envelope to mark an error that needs a choice; a `stop` option beside `retry` | After a stop, the user's choice has no way to reach the agent, which runs again with the notes it failed on. Errors outside `REPAIR` can need a choice too, such as work that cannot be done without human-authored lines the user refused to open. A field fails whenever a model forgets to set it, and no router test can show that. Answering `stop` would clear the pause, and the next call would repeat the phase with the old notes. Accepted cost: an error that needs no choice, such as `gh` not signed in, takes an explicit `retry`. |
| Commits made before an `ERROR` | Recorded like those of any envelope | Left to be found as drift on the next call | They carry the agent's own trailers, so the router can account for them without a `RECONCILE` dispatch. Accepted cost: `scope_manifest.remaining` is not recomputed, so a retried builder may be given paths it already finished. |
| Drift during a pause | Handled when the pause is answered | Interrupt the pause | During an edit window, human commits are the expected outcome, not a surprise. |
| Re-derived dispatch | Return the stored envelope (`lifecycle.invoke`) | Rebuild the envelope from state | Notes and context files come from the event that caused the dispatch (the user's notes, a council ruling); state alone cannot rebuild them. |
| Notes given with an approval or at an edit pause | Kept in `lifecycle.user_notes` and carried by every later dispatch, in a field of its own | Deliver them to the next dispatch, or to the next builder, only; add them to `notes` | The next dispatch is often a verifier and the next builder often the wrong one, and only the agents can tell whom free text is for. `notes` is copied into blockers and joined again on each re-dispatch, so standing text there would be duplicated; the council reads `notes` as what the user said about its blocker, and `forge_spoke.py commit` reads them as a revision. |
| Notes no agent could act on | Refused with a message, by one function the router and `forge_hub.py answer` share | Accept them and warn; let only `answer` refuse | A warning after the pause is gone leaves the user nowhere to put the request. The router decides what follows an answer, so the rule lives beside that decision, and an event that did not come from `answer` meets it too. |
| Dispatch repeated after an error or drift | A new invocation with the `notes`, `context_refs`, and agent mode of the one it stands in for | The stored invocation under a new ID; notes only | A failed agent may have committed progress, so the stored `base_sha` and scope can be stale. With the notes alone, a failed `send` would run as `draft` and a `merge` as `push`, which is not what the user approved. |
| What drift saves | `after_reconcile_opts`, beside a plain phase name in `after_reconcile` | One field holding both | The verifier reads `after_reconcile` as a phase name to choose its `RECONCILE` criterion. |
| Other commits inside an envelope that ends in a pause | The anchor keeps its value; the commits are handled as drift when the pause is answered | Advance the anchor to the envelope's `head_sha` | Advancing would absorb the other commits without reconciliation. |
| Report handoff | The router passes the most recently applied envelope file to `REPORT` dispatches and the `report_approval` pause | A directory the reporter writes drafts to; the reporter drafts again before sending | The envelope files already persist; the user approves the exact text `send` submits, with no new write rule. |
| Council option applied | The option the user chose, each option carrying its own `route_to` and `delta` | Always the recommended option's repair | A user who picks another option must get that option's repair. |
| Status checks | By phase and mode | By phase only | A strict stage-2 spec writer returning `READY_FOR_QA` would skip stages 3 and 4; a `PLAN_S4` `STAGE_COMPLETE` would route to a stage that does not exist. |
| Council routing for test disputes | The ruling's `route_to`, like every other kind | Always `forge-qa` | The council may find the code, not the test, at fault; forcing QA would repair the wrong side. |
| Unrepairable gate errors | Human-code findings get a retroactive approval pause; anything else stops for the user | Raise `AUDIT_FAILED` and let the council route repairs | A repair adds commits after the bad one, which stays in the range; agents cannot rewrite history, so the loop would only end at the attempt limit. |
| Drift return | `after_reconcile`, separate from `resume_phase` | One shared field | Drift during a council or repair detour would overwrite where the detour returns. |
| Drift after publishing | Back to `VERIFY_FINAL` | Back to the interrupted phase | `REPORT` and `CI_WATCH` would describe and watch commits nobody verified, reviewed, or pushed. |
| Docs-only plans | Empty scope allowed; `POST_PLAN` goes straight to `VERIFY_FINAL` | Require a scope | A plan that changes only docs has no tests or code for QA and dev to write. |
| Read-only agents and dirty trees | Scout and reporter may run on a dirty tree; every other agent waits | Block all dispatch | Scout and reporter read remote state or committed receipts only; the verifier and reviewer would otherwise certify a HEAD that differs from the files on disk. |
| Approval before an idea or triage sends | One `report_approval` on the reporter's draft, offering `approve`, `revise` (reword), and `replan` (rework the proposal) | Approve the proposal, then the draft; send `proposal.md` as written | The user approves the exact text the tracker receives, in one question, and can still send the planner back. A second pause would mostly repeat the first; sending the proposal as written drops the step that shapes it for the tracker. |
| Forks in a proposal | `CONCERNS` to the council and the user, then `PROPOSE` again; the user may `leave_open`, filing the council's options and recommendation as an open decision | The planner lists open questions in the proposal without a council; the user must pick an option | A fork the planner cannot settle gets a considered set of options before anything is filed, but the user may disagree with every option, or the decision may belong to the people who read the issue; an issue can carry an open decision where a build cannot. |
| Record of `leave_open` | A `council_decisions` entry with `option` `null`: the user approved none of the options; `proposal.md` alone records whether the decision stays open | Mark the entry `left_open`; set that mark from the planner's next `PROPOSAL_READY` envelope | The user's notes with `leave_open` may settle the decision, and only the planner reads them, so a mark set at the answer can contradict the proposal. Setting it from the envelope needs a new envelope field and an update on every later `PROPOSE`, since a `replan` can settle or reopen the decision; nothing reads the mark. |
| Promotion | A `promotion` pause after sending; `close` carries `promote`, kept in `lifecycle.promote` until one `resolve_state.py promote` call creates the build workstream and then closes this one | The router creates the build workstream; the Commander closes, then runs `new`; a separate command | Creating a workstream is `resolve_state.py`'s job and needs a worktree the router never makes. Closing first archives the proposal and loses the study when `new` then fails; one script call that creates before it closes never loses the study, and when only the close fails, a repeated call finishes the close on the build workstream it already created. Asking at the end of the flow is when the user knows whether the change is worth building. |
| Proposal freshness | Record `proposal.md`'s `st_mtime_ns` on the `PROPOSE` dispatch (`null` when absent); `PROPOSAL_READY` needs a current value that is not `null` and differs from it | Record a dispatch start time and require a later file mtime; compare with the guard record's mtime; check only that `proposal.md` is not empty | Comparing two timestamps of the same file needs no wall clock, so a filesystem with coarse timestamps cannot refuse a quick valid rewrite; only a rewrite within the same timestamp tick goes unseen. The guard record is rewritten whenever a subagent joins, so it postdates valid proposals. Without a freshness check, a replan or council re-run that leaves `proposal.md` untouched passes the stale proposal to the reporter. |
| `proposal_mtime_ns` on a re-sent `PROPOSE` | Kept at the value recorded when the stored invocation was first dispatched, on every re-send: the unchanged re-send of an outstanding dispatch, and the re-dispatch under a new `dispatch_id` after a `dirty_tree` pause | Re-read `proposal.md`'s `st_mtime_ns` on every re-send; re-read it only on the `dirty_tree` re-dispatch | `proposal.md` lives in the workstream's state directory, outside the worktree, so a stash leaves it as the earlier attempt wrote it, and every re-send continues that same logical attempt, whose baseline is the file as it stood before the attempt began. Re-reading on an unchanged re-send would record the attempt's own rewrite as the baseline and reject its finished envelope with `ENVELOPE_INVALID`; re-reading after `dirty_tree` would make the resumed planner rewrite a proposal the earlier attempt may already have finished. Accepted risk: when the earlier attempt left `proposal.md` half-written, a re-dispatched planner that returns `PROPOSAL_READY` without rewriting it passes the freshness check, and the reporter drafts from the partial proposal; the user still sees the draft at `report_approval` before anything is sent. |
| Drift in a detached worktree | One stop, `WORKTREE_MOVED`, for `pr_review`, `idea`, and `triage`, cleared only by restoring `HEAD`; in idea and triage also checked before a result is applied | Reconcile as in the build flow; a stop code per flow; check only after applying | Nothing should commit in these worktrees and no later gate would check a commit, so reconciling has nothing to verify against. Checking before applying gives a stray commit one stop code, whatever `head_sha` the spoke reports, and leaves state as it was. |
| Task description in dispatches | `task.md` first in every planner, spec-writer, and internal review dispatch | Planner only; every dispatch | The planner and spec writer turn the task into a shaping and a plan, and the reviewer checks the change against it; builders and auditors work from the plan and specs those produce. |
| Plan edits no test checks | The spec writer's `READY_FOR_QA` envelope (`plan_input`) in every `forge-dev` dispatch's `context_refs`, repairs included; the verifier's untouched-pattern check at `VERIFY_FINAL` as the backstop | The envelope's summary copied into `notes`; the verifier check alone; the envelope in `DEV_FULL` only; the envelope of every spec-writer dispatch, repairs included | Dev otherwise sees only specs and tests, so an edit no test pins is skipped and the empty change passes verification. A file reference keeps `notes` for the user's and the council's text. The check alone finds the skip but leaves dev without the list. `DEV_FULL` alone has the same gap one step later: the dev repair a `VERIFY_FINAL` failure queues carries the verifier's `context_refs`, which lack the envelope, so the repairing dev would see the pattern's name but not the edit the plan asked for there. Accepted limit: after a spec-writer repair that changes scope, dev dispatches still carry the earlier `READY_FOR_QA` envelope, so an untested edit only the repair names is not in dev's list, and the check catches its skip only when no commit touched its pattern. |

## Open Questions & Future Decisions

### Deferred
1. Stacked workstreams whose base branch changes after creation — the parent receives review fixes, or merges into the default branch (often squashed). Agents cannot rebase, so the user must; detecting the change (scout, or drift against `identity.base_branch`) and pausing with instructions is designed with the scout and Commander.

## References

- `docs/high-level-design.md` — scripts own routing; tenets *Scripts over prompts*, *Stop over guess*.
- Workstream state design (`docs/intent/workstream-state/`) — wake, drift kinds, `stale_shas`, `close`.
- Gates design (`docs/intent/gates/`) — the commit gate the router runs at `VERIFY_FINAL` and the approval semantics it enforces.
- Guard design (`docs/intent/guard/`) — the per-dispatch guard record the guard-ran check reads.
