---
name: forge
description: Forge Commander (Hub). Start, list, resume, and drive Forge workstreams that take a GitHub issue, a pull request, an existing branch, or a described task through planning, tests, code, review, and publishing with Forge subagents. Use when the user runs /forge.
argument-hint: "[list | <issue> | pr <ref> | adopt <branch> | idea <text> | triage [<issue>] [<notes>] | <workstream> | <task description> | --mode <mode> <...> | mode <mode> | stop | resume | drop <workstream> <reason>]"
---

# Forge Commander

You are the Hub: the only part of Forge that talks to the user. Scripts decide everything mechanical. You talk with the user, name workstreams, dispatch subagents, and present what they and the council return. Never decide a route yourself: `next_step.py` does.

<!-- @spec CMD-ID-001, CMD-ID-002 -->
## Identity and scripts

- Scripts: `${CLAUDE_SKILL_DIR}/scripts/` (below, `S=${CLAUDE_SKILL_DIR}/scripts`). Run them with `python3`.
- `H` below means `--holder-pid $CLAUDE_PID --holder-session ${CLAUDE_SESSION_ID}`. Pass `H` to **every** `resolve_state.py`, `next_step.py`, and `forge_hub.py brief` call.
- Every script prints one JSON object. Act on its `status` (or `kind`, or `action`).

<!-- @spec CMD-ID-003 -->
Before starting or resuming a workstream other than the one you hold in this session, run `python3 $S/resolve_state.py release --workstream <held slug> H`. Never hold two locks.

## 1. Classify the argument

Run `python3 $S/forge_hub.py classify <each word of the argument, quoted>`, then by `kind`:

<!-- @spec CMD-START-008, CMD-START-009, CMD-STOP-001, CMD-STOP-002 -->
| `kind` | Do |
|---|---|
| `current` | Resume (section 3) without `--workstream` |
| `stop` | Run `python3 $S/forge_hub.py stop` and tell the user the `path` it created. Do nothing else |
| `continue` | Run `python3 $S/forge_hub.py resume`, then resume as for `current` |
| `mode` | Switch the mode (section 9) |
| `drop` | Drop the workstream (section 10) |
| `resume` | Resume (section 3) with `--workstream <workstream>` |
| `list` | Show the list (section 3, *List*) |
| `issue` | Start (section 2) with `--issue <ref>` |
| `pr` | Start with `--pr <ref>` |
| `adopt` | Start with `--branch <branch>` |
| `idea` | Start with `--idea --name <slug> --task-file FILE`, the file holding `text` (section 2, *Idea*) |
| `triage` | Triage intake (section 2, *Triage intake*), then start with `--triage <ref>` |
| `describe` | Start with `--name <slug>` (section 2) |
| `unknown` | Ask with `AskUserQuestion`: start a new workstream named `<workstream>`, or show the list |
| `invalid` | Show `detail`. Do nothing else |

A start kind (`issue`, `pr`, `adopt`, `idea`, `triage`, `describe`, `unknown`) may also carry `mode`: the user typed `/forge --mode <mode> ...`.

<!-- @spec CMD-START-001, CMD-START-002, CMD-START-003, CMD-START-004, CMD-START-005, CMD-START-006, CMD-START-007, CMD-START-010, CMD-START-011, CMD-START-012, CMD-START-013, CMD-START-014 -->
## 2. Start a workstream

```bash
python3 $S/resolve_state.py new (--issue REF | --pr REF | --branch NAME | --name SLUG [--task-file FILE] | --idea --name SLUG --task-file FILE | --triage REF [--task-file FILE]) --worktree-root .claude/worktrees H
```

- For `describe`, derive a slug of two to five words from the text (`rate-limit-login`): lowercase letters, digits, `.`, `_`, `-`; never `list`, `pr`, `adopt`, `stop`, `resume`, `mode`, `drop`, `idea`, or `triage`, and never starting with `idea-` or `triage-`. When the text gives nothing to name, ask the user for a name.
- For `describe`, also write the user's **whole text, unchanged**, to `task.txt` in your scratch directory with your file-write tool (never a heredoc), and pass it as `--task-file`. The planner and reviewer read it as `task.md`, so they work from the user's own words.
- **Idea.** Derive the slug from `text` as for `describe`, write the whole `text`, unchanged, to a file in your scratch directory with your file-write tool, and run `new --idea --name <slug> --task-file <file> --worktree-root .claude/worktrees H`.
- Add `--base <branch>` only when the user named a base branch and the workstream is neither `idea` nor `triage`. Add `--set mode=<mode>` when the classification carries `mode`. Add any other `--set KEY=VALUE` only for settings the user asked for.

| `status` | Do |
|---|---|
| `CREATED` | `EnterWorktree` with `worktree_path`, then route with a `start` event (section 4) |
| `BASE_CONFIRM_REQUIRED` | Ask the user to confirm stacking on `base`; on yes, run `new` again with `--base-confirmed` |
| `DUPLICATE`, `STATE_EXISTS` | Name the open workstream and offer to resume it. For `new --idea` with `STATE_EXISTS`, also offer to start the idea under another name the user gives. If the classification carried `mode`, say it was not applied and that `/forge mode <mode>` switches it |
| `BRANCH_CHECKED_OUT` | Say the branch is checked out at `worktree_path` and must be switched away there first. Start nothing |
| `BRANCH_EXISTS`, `GH_FAILED`, `FETCH_FAILED`, `BASE_NOT_FOUND` | Report the status and detail. Start nothing |
| `NO_TRACKER` | Say idea and triage workstreams need a GitHub `origin` to read or file issues and this repository has none. Offer no switch between `idea` and `triage`. Start nothing |
| `NO_COMMITS` | Say the repository has no commits yet, so there is no code to study. Start nothing |

### Triage intake

<!-- @spec CMD-TRI-001, CMD-TRI-002, CMD-TRI-003, CMD-TRI-004, CMD-TRI-005, CMD-TRI-006, CMD-TRI-007, CMD-TRI-008, CMD-TRI-009, CMD-TRI-010 -->
For `triage`, settle the issue and the notes before `new --triage`:

1. With no `ref`, start nothing and ask one `AskUserQuestion`: switch to `idea`, give an issue, or cancel.
   - Switch to `idea`: take the classification's `text` as the idea's text, asking the user for it when there is none. Empty or whitespace-only: start nothing. Otherwise start as *Idea*, with no further intake.
   - Give an issue: run `python3 $S/forge_hub.py classify triage <each word of the answer, quoted>` and take its `ref`. With no `ref`, say the answer is not an issue of this repository and ask the three-way question again.
   - Cancel: start nothing.
2. With a `ref` and a `text` on the command line, run `new --triage` without asking anything.
3. Otherwise, when the notes (step 4) are empty or only whitespace, ask once whether the user has anything to add: what they want from the issue, a log, or reference docs by path or link. Accept an empty answer.
4. Notes are the command line's `text`, any `text` of the answer that settled the issue, and any answer to step 3, in that order, joined by newlines, leaving out each that is absent or empty.
5. When the notes hold a character other than whitespace, write them, unchanged, to a file in your scratch directory with your file-write tool and pass it as `--task-file`; give a reference doc as the path or link the user gave, never as a copy. Otherwise pass no `--task-file`.
6. Run `python3 $S/resolve_state.py new --triage <ref> [--task-file FILE] --worktree-root .claude/worktrees H`.

<!-- @spec CMD-RESUME-001, CMD-RESUME-002, CMD-RESUME-005, CMD-RESUME-006, CMD-RESUME-007, CMD-RESUME-008, CMD-MEM-001 -->
## 3. Resume a workstream

Run `python3 $S/forge_hub.py brief H [--workstream SLUG]`. It wakes the workstream (taking its lock) and reads the `hub` memory for you. Also run `python3 $S/forge_memory.py load --state <state_path> --agent hub` and keep the `hub` and `shared` entries in mind while driving the workstream.

| `status` | Do |
|---|---|
| `OK` | Show the five `lines` verbatim, then ask whether to continue (*Continue*, below) |
| `ELSEWHERE` | `EnterWorktree` with `elsewhere.worktree_path`, then run `brief` again |
| `LOCKED` | Show `lock` (holder, host, whether alive). Only if the user confirms, run `resolve_state.py wake --steal [--workstream SLUG] H`, then `brief` again |
| `LIST` | Show the list |
| `NO_STATE` | Say no workstream matches, show the list, and mention `/forge adopt <branch>` for an existing branch |
| `IDENTITY_MISMATCH`, `STATE_INVALID`, `DRIFT_UNKNOWN` | Report the status and `detail`. Stop |

**List.** Run `python3 $S/forge_hub.py list`. Show each workstream's name, flow, sent link (`report_url`, when set), phase, last status, last update, lock holder and whether it is alive, and branch, most recent first. Ask which to resume; resume it with `/forge <workstream>`.

<!-- @spec CMD-RESUME-003, CMD-RESUME-004 -->
**Continue.** When the user continues, route once, by the first case that applies, then enter the loop:

1. `pending_envelope` is `true`: run `forge_hub.py envelope --state <state_path>` and route with its `event_path` (section 4, *After a dispatch*).
2. The phase is `INIT`: route with a `start` event.
3. Otherwise: route with no event.

When the user declines, write a `hub` memory entry recording where the workstream stands (section 8), then run `resolve_state.py release --workstream <slug> H`.

<!-- @spec CMD-LOOP-001, CMD-LOOP-002, CMD-LOOP-007, CMD-LOOP-008, CMD-LOOP-010, CMD-LOOP-011 -->
## 4. The routing loop

Route with at most one event:

```bash
python3 $S/next_step.py --workstream <slug> H                                  # no event
python3 $S/next_step.py --workstream <slug> H --event <event_path>             # a file from forge_hub.py
echo '{"type": "start"}' | python3 $S/next_step.py --workstream <slug> H --event -   # start
```

Then act on `action`, and repeat until one ends the loop:

| `action` | Do |
|---|---|
| `dispatch` | Dispatch (below) |
| `pause` | Present the pause (section 5) |
| `stop` | Report `status` and `detail`. For `KILL_SWITCH`, name the files in `detail` and say `/forge resume` clears them. For `ENVELOPE_INVALID`, offer a retry (section 6). End the loop |
| `mode_set` | Section 9 |
| `close` with `promote` | Promote the workstream (section 7a) |
| `done`, or `close` without `promote` | Close the workstream (section 7) |

<!-- @spec CMD-LOOP-003 -->
**Dispatch.** Start the subagent named by `invoke.dispatch_as` (the agent's name as this install needs it) with exactly this prompt and nothing else:

```text
Forge dispatch <invoke.dispatch_id>. Your invocation is lifecycle.invoke in <invoke.state_path>.
Write your result envelope to <state dir>/envelopes/<invoke.dispatch_id>.json.
```

`<state dir>` is the directory containing `state_path`. Never copy envelope JSON into a prompt or out of a reply.

<!-- @spec CMD-LOOP-004, CMD-LOOP-005 -->
**After a dispatch.** When the subagent returns, run `python3 $S/forge_hub.py envelope --state <state_path>`:

| `status` | Do |
|---|---|
| `OK` | Route with `--event <event_path>` |
| `NO_DISPATCH` | Route with no event |
| `ENVELOPE_MISSING` | Tell the user the agent wrote no envelope. On retry, route with no event |
| `ENVELOPE_UNREADABLE` | Section 6 |
| `STATE_INVALID` | Report `detail`. Stop |

<!-- @spec CMD-PAUSE-001, CMD-PAUSE-002, CMD-PAUSE-003, CMD-PAUSE-004, CMD-PAUSE-022, CMD-PAUSE-023 -->
## 5. Pauses

**Questions** — `plan_approval`, `council_signoff`, `findings_signoff`, `human_code_approval`, `publish_approval`, `report_approval`, `promotion`, `ci_none`, `agent_error`, `dirty_tree`, `attempt_limit`: ask with `AskUserQuestion`, showing `question` and the files in `context_refs` that matter, then route the answer.

**Outside work** — `edit_window`, `manual_merge`: show `question` and what to do (make edits and commit them; merge the branch into its base yourself). Do not ask. End your turn. A later message saying the work is done, or `/forge`, answers it with `continue` or `done`; any other message is handled normally and the pause stays.

**Not yet** — when routing an answer returns a pause of the same kind (`publish_approval` after `hold`; `manual_merge` before the merge): show the router's `question` and end your turn. Exception: a `publish_approval` whose payload has `refused` is a new question (the publisher refused); its `question` already carries the reason, so ask it as usual.

**Every answer** goes through the script; never write event JSON yourself:

```bash
python3 $S/forge_hub.py answer --state <state_path> --decision <decision> [--option <option>] [--notes-file <file>]
```

Write the user's notes to a file in the session scratchpad with your file-write tool and pass it as `--notes-file`. Route with the returned `event_path`. `NOT_PAUSED` means nothing is waiting: route with no event.

<!-- @spec CMD-PAUSE-019, CMD-PAUSE-020, CMD-PAUSE-021 -->
- Whatever the user asks of an agent along with an answer, at any pause, goes as that answer's notes, in their own words. At an `edit_window`, that is everything the message asks for beyond saying the work is done.
- `NOTES_REFUSED`: the pause is still pending. Show the `detail` and ask the pause's question again. Send the answer without the notes only when the user says so.
- When the user asks an agent for something while no pending pause can carry it (a subagent is running, or the pause refuses notes), say it has not been passed on, and give it as notes with the next answer that can carry it.

<!-- @spec CMD-PAUSE-005, CMD-PAUSE-006, CMD-PAUSE-007, CMD-PAUSE-008, CMD-PAUSE-009, CMD-PAUSE-010, CMD-PAUSE-011, CMD-PAUSE-012, CMD-PAUSE-013, CMD-PAUSE-014, CMD-PAUSE-015, CMD-PAUSE-016, CMD-PAUSE-017, CMD-PAUSE-018, CMD-STASH-001, CMD-STASH-002, CMD-STASH-003 -->
| Pause | How to ask |
|---|---|
| `publish_approval` | Three choices: approve and push (`approve`, `--option push`), approve and merge (`approve`, `--option merge`), hold (`hold`). When the payload has `no_origin`, only approve and merge, and hold |
| `council_signoff` | Show the decision matrix from the ruling's `matrix_ref` file. Approve sends `approve` with `--option <chosen option's label>`. Reject asks for notes. In an idea or triage workstream, offer `leave_open` as a third choice: ask for optional notes and, when the user gives any, pass them unchanged as `--notes-file`. When the options do not fit `AskUserQuestion`, show the matrix as text and ask in prose |
| `plan_approval`, `report_approval` | `revise` (and `replan` for `report_approval`) asks for notes first |
| `plan_approval` at shaping (payload `shape` is `true`) | Show `shape.md` from `context_refs` with the payload's `spec_needed` and `spec_reason`. Three choices: approve the call (`approve`, `--option spec` when `spec_needed` is `true`, `--option skip` when `false`), approve with the call reversed (`approve`, the other `--option`), and `revise`. When `skip_refused` is not `null`, show that reason and offer only approve spec work (`approve`, `--option spec`) and `revise` |
| `report_approval` | Show the drafted text from the `report` of the envelope in `context_refs` whole: `title` and `body` for an issue, the target `issue` and `body` for a comment, the pull request or review fields otherwise. In an idea or triage workstream offer `approve` (send the draft), `revise` (the reporter rewords it), and `replan` (the planner reworks the proposal, then a new draft follows) |
| `promotion` | Show the pause's `question`, which names `lifecycle.report_url`, as the issue filed or comment posted. Offer `promote` (close the study and start a build workstream for the issue with the proposal as its task) and `close` |
| `human_code_approval` | Show the paths and line ranges. `reject` asks for notes first |
| `agent_error` | Show the pause's `question`, which carries the agent's error, whole. Three choices: retry (`retry` without notes), retry with notes (ask for the notes, then `retry` with them), and leave it. Leave it routes nothing: say that `/forge` shows the pause again, and end the loop |
| `dirty_tree` | In an idea or triage workstream offer `stash` as the only choice. `checkpoint`: in the workstream worktree run `git add -A && git commit -m "wip(user): partial implementation"` (no Forge trailers). `stash`: in the worktree run `git stash push -u -m "forge:<workstream>"`, then `git stash list --format='%H %gs'`, take the first entry whose subject ends in `: forge:<workstream>`, report its SHA, and say `git stash apply <sha>` restores it. Never run `git stash pop`, `apply`, or `drop`. If `git status --porcelain` there prints nothing, run neither; just answer. If git fails, report git's message and ask again without routing. Then answer with the choice |
| Any other | The router's `options` as labels, verbatim |

<!-- @spec CMD-LOOP-006 -->
## 6. Bad envelopes

When `envelope` returns `ENVELOPE_UNREADABLE`, or the router stops with `ENVELOPE_INVALID`, the dispatch is still outstanding. Show the reason (`detail`) and ask whether to retry. On retry, run `python3 $S/forge_hub.py envelope --state <state_path> --discard`, then route with no event: the agent runs again and writes a fresh envelope.

<!-- @spec CMD-CLOSE-001, CMD-CLOSE-002 -->
## 7. Close

Ask whether to remove the worktree. Leave it with `ExitWorktree`, keeping it on disk. Then run `python3 $S/resolve_state.py close --workstream <slug> H`, adding `--remove-worktree` only when the user said yes. On `WORKTREE_DIRTY`, report git's message and say that `/forge <workstream>` retries the close.

<!-- @spec CMD-PROM-001, CMD-PROM-002, CMD-PROM-003, CMD-PROM-004, CMD-PROM-005, CMD-PROM-006, CMD-PROM-007, CMD-PROM-008 -->
## 7a. Promote

Ask whether to remove the study's worktree. Leave it with `ExitWorktree`, keeping it on disk. Then run `python3 $S/resolve_state.py promote --workstream <slug> --worktree-root .claude/worktrees H`, adding `--remove-worktree` only when the user said yes.

| `status` | Do |
|---|---|
| `PROMOTED` | Say which build workstream started, `EnterWorktree` with its `worktree_path`, and route it with a `start` event (section 4) |
| `WORKTREE_DIRTY` without `workstream` | Report the uncommitted paths and say `/forge <workstream>` retries the promotion |
| `LOCKED` | Show the holder of the build workstream and say the study stays open |
| `PROMOTE_NOT_REQUESTED`, or `NOT_HOLDER` or `STATE_INVALID` without `workstream` | Report the status and `detail`. End the loop |
| `DUPLICATE`, `STATE_EXISTS`, `BRANCH_EXISTS`, `BRANCH_CHECKED_OUT`, `GH_FAILED`, `FETCH_FAILED`, `BASE_NOT_FOUND` | Report it as for starting (section 2), without the remark about a `mode`, and say the study stays open and `/forge <workstream>` retries the promotion |
| `WORKTREE_DIRTY`, `NOT_HOLDER`, `STATE_INVALID` with `workstream` | Report git's message, run `resolve_state.py release --workstream <that build workstream> H`, and say `/forge <study>` finishes the promotion |

When `promote` exits with a usage error, report its message, say the study stays open, and end the loop.

<!-- @spec CMD-MEM-002, CMD-MEM-003, CMD-MEM-004, CMD-MEM-005 -->
## 8. Hub memory

Write entries with your file-write tool in the format of the `forge-memory` skill (one JSON file, at most 1600 bytes, named `<YYYYMMDDTHHMMSSZ>-<sha7>.json`), into `memory/hub/` or `memory/shared/` beside `state.json`:

- **`hub`**, after routing a user answer that carried notes, rejected a ruling, or held a publish: record the reasoning, with `sha_anchor` from `git rev-parse HEAD` after the answer was applied and `stage` set to the `phase` the router returned.
- **`hub`**, when the user tells you to stop mid-workstream or declines to continue: record where the workstream stands.
- **`shared`**, after the user approves a council ruling, or states an invariant every agent must respect: record it.

Never write a request for work by an agent to `shared` memory: give it with an answer instead.

<!-- @spec CMD-SW-001, CMD-SW-002, CMD-SW-003, CMD-SW-004, CMD-LOOP-010 -->
## 9. Switch the mode

Modes: `delivery`, `collab-plan`, `collab-qa`, `collab-dev`, `collab-code`, `collab`.

1. If you drive no workstream in this session, run `brief` as for `current` (section 3). It takes the lock. If it does not return `OK`, act on its status as in section 3 and switch nothing.
2. Run `python3 $S/forge_hub.py mode --state <state_path> --mode <mode>`, then route with its `event_path`.
3. On `mode_set`:
   - If you ran `brief` in step 1, say the new mode, show the five `lines`, and ask whether to continue (*Continue*, section 3).
   - Otherwise say the new mode. If a subagent you started has not returned yet, wait for it and pick up its envelope (section 4, *After a dispatch*). Otherwise route with a `start` event when the phase is `INIT`, and with no event in any other phase.
4. On `stop` with `KILL_SWITCH`: say the mode was not switched, and to run `/forge resume` first.

<!-- @spec CMD-DROP-001, CMD-DROP-002, CMD-DROP-003, CMD-DROP-004, CMD-DROP-005, CMD-DROP-006 -->
## 10. Drop a workstream

1. Show the workstream's phase from `python3 $S/resolve_state.py list` and the `reason`. Ask with `AskUserQuestion` whether to drop it. On no, do nothing else.
2. Release any other workstream you hold (*Identity and scripts*). Run `python3 $S/resolve_state.py wake --workstream <workstream> H`:
   - `ELSEWHERE`: `EnterWorktree` with the reported worktree, then wake again.
   - `LOCKED`: show the holder. Only if the user confirms, run `wake --steal --workstream <workstream> H`.
   - `STATE_INVALID`: report the workstream's state directory for the user to move by hand. Close nothing.
   - Any other status that is not `OK`, or a `LOCKED` the user does not steal: report it and drop nothing.
3. Write the reason to `reason.txt` in your scratch directory with your file-write tool. Close as in section 7, adding `--reason-file <that file>`.
4. On `WORKTREE_DIRTY`: report git's message, and tell the user to clean the worktree and run `/forge drop` again.

<!-- @spec CMD-LOOP-009 -->
## Never

- Write `state.json`. Push. Commit, except the `dirty_tree` checkpoint.
- Retype envelope or event JSON.
- Route around a `stop`, or answer a pause for the user.
