---
parent: high-level-design
prefix: CMD
---

# Commander

## Context and Design Philosophy

The Commander is the Hub: the `/forge` skill running in the user's main Claude Code session. It is the only part of Forge that talks to the user. It turns the user's request into a workstream, then runs a loop — ask the router what happens next, carry that out, report the outcome back to the router — until the router pauses, stops, or closes the workstream.

The Commander decides nothing the router or `resolve_state.py` can decide. Its judgment is limited to talking with the user, naming a workstream from a task description, and presenting what spokes and the council return.

Two parts:

- **`forge_hub.py`** (in `reference/scripts/`, Python standard library only) does the Commander's mechanical work: classifying the `/forge` argument, composing the resume brief and the workstream list, picking up a spoke's result envelope, and building the event for a user's answer. It has no Claude-specific content, so another CLI's Commander can reuse it.
- **`claude/skills/forge/SKILL.md`** is the Claude Code procedure: which tool to call for each status and decision the scripts return. Its behaviors are checked by running a workstream in the vendored sandbox, not by pytest.

Every `forge_hub.py` subcommand prints one JSON object on stdout and exits `0`; a usage error exits `2`, and `classify`, `brief`, or `list` run outside a git repository exits `1`, each with the message on stderr.

The Commander drives every flow the router runs: `build`, `pr_review`, `idea`, and `triage` (`identity.flow`). An idea or triage workstream studies a change without making it: its worktree is detached at the default branch, nothing commits there, and it ends by filing an issue or commenting on one, then closing or promoting into a build workstream.

## Identity Passed to Every Script

Every `resolve_state.py`, `next_step.py`, and `forge_hub.py brief` call carries `--holder-pid $CLAUDE_PID --holder-session ${CLAUDE_SESSION_ID}`. `${CLAUDE_SESSION_ID}` is substituted into the skill text by Claude Code; `CLAUDE_PID` is the `claude` process's ID in the environment of Bash commands. The guard matches the lock's `holder_session` against the `session_id` in each spoke's hook input, so the two must be the same identifier; when they are not, every spoke call is blocked with `NO_ACTIVE_WORKSTREAM`, which the first sandbox run reveals.

The skill finds the scripts at `${CLAUDE_SKILL_DIR}/scripts/`, a relative symlink in the repository from `claude/skills/forge/scripts` to `reference/scripts`.

## Arguments

```text
forge_hub.py classify [WORD ...]
```

The words of `/forge`'s argument, joined by single spaces, are classified by the first rule that matches:

| Argument | `kind` | Commander does |
|---|---|---|
| empty | `current` | Resume, waking without `--workstream` (resolves from `FORGE_WORKSTREAM`, then the current branch) |
| `list` | `list` | List the repository's workstreams |
| `stop` | `stop` | Set the kill switch (see *Stop and resume*) |
| `resume` | `continue` | Clear the kill switch, then as for `current` |
| `mode` and one of the six mode names, and nothing else | `mode` | Switch the current workstream's mode (see *Switching mode*) |
| `drop`, a word naming a workstream directory of this repository, and at least one more word | `drop` | Abandon that workstream (see *Dropping a workstream*) |
| `--mode <mode>` followed by an argument that does not start with `--mode` and classifies as `issue`, `pr`, `adopt`, `idea`, `triage`, `unknown`, or `describe` | that kind, with `mode` | Start the workstream in that mode |
| `--mode` followed by anything else | `invalid` | Show the expected form |
| `idea` followed by at least one word | `idea` | Start an `idea` workstream with `new --idea` |
| `triage` followed by a word that is `#<n>`, `<n>`, or a GitHub issue URL of this repository, then any number of further words | `triage`, with `ref` | Run triage intake (see *Triage intake*), then start a `triage` workstream with `new --triage <ref>` |
| `triage` alone, or followed by a word that is not such an issue reference | `triage`, without `ref` | Start nothing; ask whether to switch to `idea`, give an issue, or cancel (see *Triage intake*) |
| `idea` alone | `invalid` | Show the expected form |
| `pr <ref>`, or a GitHub pull request URL | `pr` | Start a `pr_review` workstream with `new --pr <ref>` |
| `adopt <branch>` | `adopt` | Start a workstream on that existing branch with `new --branch <branch>` |
| `pr` or `adopt` followed by anything but one word | `invalid` | Show the expected form |
| A GitHub issue URL, `#<n>`, or `<n>` | `issue` | Start a workstream with `new --issue <ref>` |
| One word naming a workstream directory of this repository | `resume` | Resume with `--workstream <word>` |
| One word that is a valid workstream slug but names no workstream | `unknown` | Ask whether to start a new workstream with that name or show the list |
| Anything else | `describe` | Name a workstream from the text and start it with `new --name` |

Output is `{"kind": ..., "ref"?: ..., "branch"?: ..., "workstream"?: ..., "text"?: ..., "mode"?: ..., "reason"?: ..., "detail"?: ...}`. For `drop`, `workstream` is the first word after `drop` and `reason` the rest, joined by single spaces. `mode` followed by one word that is not a mode name, and `stop` or `resume` followed by anything, are `invalid`: they are almost always typos, never task descriptions. Text that starts with `drop` but does not fit its row ("drop support for Python 2") falls through to the later rules, so it starts a workstream like any description. `--mode` counts only as the first word, and the task text passed on excludes it. The `unknown` kind keeps a mistyped workstream name from silently starting a new workstream.

For `idea`, `text` is the words after `idea`, joined by single spaces; for `triage`, `ref` is the word after `triage` when it is an issue reference, and `text` the words after `ref` (or, without `ref`, every word after `triage`), joined by single spaces, present only when there are any. Words after the reference are the user's own notes about the issue, whatever they look like: `/forge triage 42 43` and `/forge triage 42 --mode auto` carry the text `43` and `--mode auto`. An issue URL is of this repository when its owner and repository, passed through the workstream slug rule, equal the current repository's `<org>` and `<repo>` (workstream-state design), so a triage never comments on another repository's issue. Only the keyword as the first word starts these flows: text that merely mentions an idea, or starts with any other word, is a build task as before. A mode given with `--mode` before `idea` or `triage` is accepted: the router stores it and paces nothing with it, and a build workstream promoted from the study starts in it.

## Starting a Workstream

For `issue`, `pr`, and `adopt`, the Commander runs `new` with the reference. For `describe`, it derives a slug of two to five words from the description (`rate-limit-login`), never one of the command words `list`, `pr`, `adopt`, `stop`, `resume`, `mode`, `drop`, `idea`, or `triage`, and never starting with `idea-` or `triage-`, the names `new` gives studies, and passes `--name`; when the description gives nothing to name, it asks the user for a name. It also writes the whole description, unchanged, to a file in its scratch directory with its file-write tool and passes that file as `--task-file`, so the planner works from the user's own words. It passes `--base` only when the user named a base branch, `--set mode=<mode>` when `classify` returned a `mode`, and other `--set` values only for settings the user asked for. The worktree root is `.claude/worktrees`, which `resolve_state.py` resolves against the main worktree's root wherever the session is.

For `idea`, the Commander derives the slug from the idea's text the same way and passes it as `--name` (the workstream becomes `idea-<slug>`), writes the idea's whole text, unchanged, to a scratch file passed as `--task-file`, and runs `new --idea`. For `triage`, it first runs triage intake (below), then, unless the user switched to `idea` there, `new --triage <ref>`, passing the user's notes as `--task-file` when there are any. Neither takes `--base`: the study's worktree is always detached at the default branch. It passes `--set mode=<mode>` when `classify` returned a `mode`, as for every start kind.

Before starting or resuming a different workstream, the Commander releases the lock of the one it was driving in this session (`resolve_state.py release`), so the session never holds two locks.

| `new` status | Commander does |
|---|---|
| `CREATED` | Move the session into `worktree_path`, then route with a `start` event |
| `DUPLICATE` | Name the open workstream that already tracks the issue and offer to resume it instead |
| `BASE_CONFIRM_REQUIRED` | Ask the user to confirm stacking on that base; on yes, run `new` again with `--base-confirmed` |
| `BRANCH_CHECKED_OUT` | Tell the user the branch is checked out at the reported path and must be switched away there first |
| `STATE_EXISTS` | Offer to resume the named workstream; for `idea`, also offer to start under another name the user gives |
| `NO_TRACKER` | Say that idea and triage workstreams need a GitHub `origin` to read or file issues, and this repository has none |
| `NO_COMMITS` | Say that the repository has no commits yet, so there is no code to study |
| `BRANCH_EXISTS`, `GH_FAILED`, `FETCH_FAILED`, `BASE_NOT_FOUND` | Report the status and its detail |

Every status but `CREATED` starts nothing. A slug derived for `idea` names the idea, not an existing workstream, so a `STATE_EXISTS` there is more often a coincidence of names than a request to resume; the user chooses.

Moving the session uses Claude Code's `EnterWorktree` with the worktree path, which changes the session's working directory without changing any checkout.

### Triage intake

Before `new --triage` runs, the Commander settles which issue the triage studies and what the user has to say about it. It asks only for what the command line left out, so `/forge triage 42 <notes>` starts at once with no question. Each question is one `AskUserQuestion`, whose free-text answer carries a reference or notes.

1. **The issue.** When `classify` returned no `ref`, the Commander starts nothing and asks with three choices:
   - **Switch to idea**: study it as an idea, which files its proposal as a new issue. The idea's text is the `text` `classify` returned; when there is none (a bare `/forge triage`), the Commander asks for it, and an empty answer starts nothing. It then proposes the slug and runs `new --idea` exactly as for a typed `/forge idea`, with no triage intake.
   - **Give an issue**: the user answers with a number or an issue URL of this repository. The Commander checks the answer with `forge_hub.py classify triage <answer>`: a result with a `ref` settles the issue; for any other result the Commander says the answer is not an issue of this repository and asks the three-choice question again, so switching and cancelling stay open. The notes are the command line's `text` followed, on a new line, by any `text` of the answer.
   - **Cancel**: nothing starts.
2. **The context.** When the issue is settled and the notes are empty, the Commander asks once whether the user has anything to add: what they want from the issue, a log, or reference docs by path or link. The answer may be empty.

The notes, from the command line or from an answer, are written unchanged to a scratch file passed as `--task-file`; a reference doc goes in as the path or link the user gave, never as a copy of the doc. `--task-file` is the only channel below the Commander, and the scout and planner read the file from the first dispatch. With no notes, or notes of only whitespace (which `new` refuses as a task file), `new --triage <ref>` runs without `--task-file`; parts of the notes that are empty are left out rather than joined as blank lines.

A study with no issue is an `idea`: there is no issue to comment on, so its one outward action is filing a new issue, which is what the `idea` flow does from the user's text. The Commander never switches on its own, because the two flows end differently: `idea` files a new issue and `triage` comments on an existing one. `NO_TRACKER` from either `new` is explained as in the table below and offers no switch, since both flows need a GitHub `origin`.

## Resuming a Workstream

The Commander runs `brief`, which wakes the workstream, and acts on the status:

| Status | Commander does |
|---|---|
| `OK` | Show the five lines and ask whether to continue (see *Continuing*) |
| `ELSEWHERE` | Move the session into the reported worktree and run `brief` again |
| `LIST` | Show the list (the session is on `main` or `master` with no state) |
| `NO_STATE` | Say no workstream matches, show the list, and mention `/forge adopt <branch>` for starting on an existing branch |
| `LOCKED` | Show the holder; on the user's confirmation, wake with `--steal` and run `brief` again |
| `IDENTITY_MISMATCH`, `STATE_INVALID`, `DRIFT_UNKNOWN` | Report the status and its detail and stop |

`list` shows each workstream's name, flow, phase, last status, last update, lock holder (and whether it is alive), and branch, and for an idea or triage workstream the sent issue or comment link, most recent first, and asks which to resume.

```text
forge_hub.py list
```

`list` returns `resolve_state.py list`'s report with two fields added to each entry whose `status` is `OK`: `flow` (`identity.flow`) and `report_url` (`lifecycle.report_url`, `null` when absent or not yet sent). It reads `state.json` and changes nothing.

### Resume brief

```text
forge_hub.py brief --holder-pid PID --holder-session ID [--workstream SLUG]
```

`brief` wakes the workstream, asks the router for its next decision with `--dry-run`, loads the `hub` memory partition, and returns `{"status": "OK", "lines": [...], "pending_envelope": bool}`:

```text
Workstream: acme/widgets/feat-rate-limit (build, LID, mode collab)
Phase: PRE_DEV (forge-verifier → PARTIAL_REMAINING)
Progress: 1 of 3 scope patterns complete; remaining: src/limits/**, src/api/**
Hub context: User wants per-IP limits only; account limits are a follow-up.
Next step: Dispatch forge-dev (stub) for DEV_STUB
```

| Line | Source |
|---|---|
| Workstream | `identity` org, repo, workstream; `identity.flow`; `config.repo_mode`; `config.mode` |
| Phase | `lifecycle.current_phase`, with `last_agent → last_status`, or `nothing run yet` |
| Progress | Build and `pr_review`: counts of `scope_manifest.completed` and `assigned`, then the `remaining` patterns; `no plan yet` while `assigned` is empty. Idea and triage, which have no scope: `sent <lifecycle.report_url>` once it is set, otherwise `nothing sent yet`. Either way, the number of open blockers when there are any |
| Hub context | The first decision of the newest non-historical `hub` entry that has one, or `none recorded` |
| Next step | See below |

The next-step line, by the first case that applies:

| Case | Line |
|---|---|
| A dispatch is outstanding and its envelope file exists | `Apply the result <agent> left (<status>)`; `pending_envelope` is `true` |
| Phase is `INIT` | `Start routing (nothing has run yet)` |
| The dry-run decision is a pause | `Waiting for you:` and the pause's question |
| The dry-run decision is a stop | `Stopped: <status>` and its detail |
| Otherwise | The dry-run decision's `summary` |

When the wake status is not `OK`, `brief` returns that wake report unchanged instead of lines.

### Continuing

When the user continues, the Commander routes once, by the first case that applies: with the picked-up envelope (`envelope`, below) when `pending_envelope` is `true`; with a `start` event at `INIT`; otherwise with no event. Then it enters the routing loop. When the user declines, it writes a `hub` memory entry recording where the workstream stands and releases the lock.

## The Routing Loop

Each step calls `next_step.py` with at most one event and acts on its decision:

| Decision | Commander does |
|---|---|
| `dispatch` | Dispatch the subagent; pick up its envelope; route with it |
| `pause` | Present the pause (see *Pauses*) |
| `stop` | Report the status and detail; for `ENVELOPE_INVALID`, offer a retry (see *Bad envelopes*); for `KILL_SWITCH`, name the file and say `/forge resume` clears it; end the loop |
| `mode_set` | Report the new mode. When a subagent this session started has not returned yet, wait for it and pick up its envelope as usual; otherwise route with no event |
| `close` | Close the workstream (see *Close*) |
| `done` | Close the workstream: the router finished it but the state directory still exists, so an earlier close did not complete |

### Kill switch

The router checks for `.STOP_FORGE` at the main worktree's root and at the workstream worktree's root before anything else on every call, and stops with `KILL_SWITCH` (router design). Because that check comes first, a `.STOP_FORGE` in the worktree never surfaces as a `dirty_tree` pause whose `checkpoint` would commit it. The guard blocks every spoke call under the same rule.

### Stop and resume

```text
forge_hub.py stop
forge_hub.py resume
```

`stop` creates `.STOP_FORGE` at the main worktree's root and returns `{"status": "STOPPED", "path": ...}`. `resume` deletes `.STOP_FORGE` at the root of every worktree of the repository, and returns `{"status": "CLEARED", "removed": [...]}`, listing the paths it deleted (none when there was no file). The scripts find both roots from git, so the Commander runs no git command of its own for them.

`/forge stop` runs `stop` and tells the user where the file is. A subagent already running is blocked by the guard at its next tool call and returns without finishing; the next `/forge` sees its dispatch outstanding as usual. `/forge resume` runs `resume` and then resumes as `/forge` does.

### Switching mode

```text
forge_hub.py mode --state PATH --mode MODE
```

`mode` writes `{"type": "mode", "mode": MODE}` to `<state dir>/envelopes/mode-<YYYYMMDDTHHMMSSZ>.event.json` and returns `{"status": "OK", "event_path": ...}`; the router validates the name. `/forge mode <mode>` acts on the workstream this session is driving; when it drives none, the Commander first runs `brief` (as for `current`) to take the workstream's lock; when `brief` does not return `OK`, it acts on the status as when resuming and switches nothing. It then routes with the event and, if it ran `brief` for this, shows the five lines and asks whether to continue. The router answers `mode_set` without dispatching, so switching mode while a subagent runs never starts a second one. When the router stops with `KILL_SWITCH` instead, the mode was not switched, and the Commander says to run `/forge resume` first.

### Dropping a workstream

`/forge drop <workstream> <reason>` abandons a workstream before it finishes. The Commander first asks the user to confirm dropping it, showing its phase and the reason; on no it does nothing. On yes it releases the lock of any other workstream it drives, wakes the named one with `resolve_state.py wake --workstream <slug>` to take its lock (moving the session into the reported worktree and waking again on `ELSEWHERE`, offering `--steal` on `LOCKED`, as when resuming), writes the reason to a scratch file, and closes as in *Close* with `--reason-file` added. The archived state records the reason; the branch is kept. After `WORKTREE_DIRTY`, the user cleans the worktree and runs `/forge drop` again. A workstream whose state does not parse cannot be locked, so it cannot be dropped this way; the Commander reports its state directory for the user to move by hand.

### Dispatch

The Commander starts the subagent named by `invoke.dispatch_as` (the agent's name with any harness prefix, router design) with a prompt that carries only the dispatch ID and two paths:

```text
Forge dispatch <dispatch_id>. Your invocation is lifecycle.invoke in <state_path>.
Write your result envelope to <state dir>/envelopes/<dispatch_id>.json.
```

The spoke reads the full invocation envelope from `state.json` (the router stores it in `lifecycle.invoke`) and writes its result envelope to the named file, which the guard allows for that agent and dispatch only. Neither envelope passes through the Commander's own words, so no JSON is retyped by a model. The spoke side of this contract is designed with the spokes.

When the subagent returns:

```text
forge_hub.py envelope --state PATH [--discard]
```

`envelope` reads `lifecycle.dispatched`, loads `<state dir>/envelopes/<dispatch_id>.json`, wraps it as a `result` event, and writes the event to `<state dir>/envelopes/<dispatch_id>.event.json`. The Commander then routes with `--event <event_path>`. The router validates everything about the envelope itself.

| `envelope` status | Meaning | Commander does |
|---|---|---|
| `OK` | Event written; `event_path` names it | Route with it |
| `NO_DISPATCH` | No dispatch is outstanding | Route with no event |
| `ENVELOPE_MISSING` | The spoke wrote no envelope | Tell the user; on retry, route with no event: the router returns the same dispatch, or reconciliation when the spoke committed before failing |
| `ENVELOPE_UNREADABLE` | The file is not a JSON object; `detail` has the parse error | As for a bad envelope, below |
| `STATE_INVALID` | `state.json` is missing or does not parse | Report it and stop |

### Bad envelopes

When the router stops with `ENVELOPE_INVALID`, or `envelope` returns `ENVELOPE_UNREADABLE`, the dispatch is still outstanding and the file would be rejected again. The Commander shows the reason and asks whether to retry. On retry it runs `envelope --discard`, which renames the file to `<dispatch_id>.rejected-<YYYYMMDDTHHMMSSZ>.json` and returns `DISCARDED` (or `ENVELOPE_MISSING` when there is no file), then routes with no event, so the spoke runs again and writes a fresh envelope.

When the router stops with `GUARD_INACTIVE`, the spoke ran without the guard, so its envelope cannot be trusted and a retry under the same conditions fails again. The Commander shows the `detail`, which names the likely causes, and asks the user to fix the one that applies before retrying. On retry it discards the envelope and routes with no event, as for a bad envelope.

### Pauses

Pauses fall into three groups:

| Group | Pauses | Commander does |
|---|---|---|
| Questions | `plan_approval`, `council_signoff`, `findings_signoff`, `human_code_approval`, `publish_approval`, `report_approval`, `promotion`, `ci_none`, `agent_error`, `dirty_tree`, `attempt_limit` | Asks with `AskUserQuestion`, then routes the answer |
| Outside work | `edit_window`, `manual_merge` | Shows the question and what to do (edit and commit; merge the branch), then ends its turn. A later message saying the work is done, or `/forge`, answers it; any other message is handled normally and the pause stays |
| Not yet | Any pause that routing an answer returns again with the same kind (`publish_approval` after `hold`, which carries no `refused`; `manual_merge` before the merge), except `publish_approval` whose payload has `refused` | Shows the router's question and ends its turn |
| Refused publish | `publish_approval` whose payload has `refused` (the publisher's reason) | Asks it like any `publish_approval`, showing the reason; the choices follow the pause's `no_origin` |

Each answer becomes an event built by the script, not typed by the model:

```text
forge_hub.py answer --state PATH --decision DECISION [--option OPTION] [--notes-file FILE]
```

`answer` reads `lifecycle.awaiting.kind`, builds `{"type": "user", "awaiting", "decision", "option"?, "notes"?}` with the notes read from the file, writes it to `<state dir>/envelopes/answer-<YYYYMMDDTHHMMSSZ>.event.json`, and returns `{"status": "OK", "event_path": ...}`, `NOT_PAUSED` when nothing is awaiting, or `NOTES_REFUSED` with a `detail` when the answer cannot carry the notes. It asks the router's own function (router design, *Notes with an Answer*) and writes no event when notes are refused. Notes holding only whitespace are left out of the event. The Commander writes notes with its file-write tool, so the user's text needs no quoting. `answer` does not check the decision; the router does.

**Notes with an answer.** Whatever the user asks for along with an answer goes with it as `notes`, in the user's own words, at every pause and not only where the table below asks for notes. At an `edit_window`, that is anything the message asks for beyond saying the work is done. On `NOTES_REFUSED` the pause is still pending: the Commander shows the `detail` and asks again. It never sends the answer without the notes unless the user says so.

When the user asks an agent for something while no pause can carry it (a subagent is running, or the pause refuses notes), the Commander says that it has not been passed on and gives it with the next answer that can carry it. It never writes a request into `shared` memory in place of sending it (forge-memory design, *Background, not work*).

| Pause | How the answer is gathered |
|---|---|
| `publish_approval` | Three choices: approve and push, approve and merge, hold; approve carries `option` `push` or `merge`. When the pause's payload has `no_origin`, two: approve and merge, hold |
| `council_signoff` | The ruling's decision matrix (its `matrix_ref` file) is shown; approve carries the chosen option's label; reject asks for notes. In an idea or triage workstream a third choice, `leave_open`, files the decision unresolved with the council's options and recommendation; it asks for optional notes and passes the user's text as `notes` unchanged, since that text may settle the decision after all. When the options do not fit the question tool, the matrix is shown as text and the choice asked in prose |
| `plan_approval` | `revise` asks for notes. At shaping (the payload has `shape: true`), `shape.md` from `context_refs` is shown with the planner's spec call and `spec_reason`, and there are three choices: approve the call (`option` `spec` when `spec_needed` is `true`, `skip` when `false`), approve with the call reversed (the other `option`), and revise. When the payload's `skip_refused` is not `null`, skipping spec work is not offered and that reason is shown, which leaves two: approve spec work, and revise |
| `report_approval` | The drafted text from the `report` of the envelope in `context_refs` is shown whole: `title` and `body` for an issue, the target `issue` and `body` for a comment, the pull request or review fields otherwise. `revise` asks for notes. In an idea or triage workstream the choices are `approve` (send it), `revise` (the reporter rewords the draft), and `replan` (the planner reworks the proposal, then a new draft follows); `replan` asks for notes too |
| `promotion` | Shows the pause's question, which names `lifecycle.report_url`, the issue filed or the comment posted. Two choices: `promote` (close this study and start a build workstream for the issue with the proposal as its task) and `close` |
| `human_code_approval` | The paths and line ranges are shown; reject asks for notes |
| `dirty_tree` | `checkpoint`: the Commander commits every change as `wip(user): partial implementation` with no Forge trailers; `stash`: see *Stashing*. When `git status --porcelain` in the workstream worktree prints nothing at answer time, it runs neither command and routes the answer; the router re-checks the tree on the same call. When the git command fails, it reports git's message and asks again without routing. In an idea or triage workstream `stash` is the only choice, since a checkpoint would commit on the detached `HEAD` |
| `agent_error` | The pause's question, which carries the agent's error, is shown whole. Three choices: retry; retry with notes, which asks for the notes; and leave it. The first two send `retry`. Leave it routes nothing: the Commander says that `/forge` shows the pause again and ends the loop |
| Any other | The router's options, as labels, verbatim |

### Stashing

The git stash stack is shared by every worktree of the repository, and other sessions may push to it at the same moment. In the workstream worktree the Commander runs `git stash push -u -m "forge:<workstream>"`, then `git stash list --format='%H %gs'` and takes the first (newest) entry whose subject ends in `: forge:<workstream>` (git records the message as `On <branch>: <message>`): only the session holding the workstream's lock stashes under that tag, so that entry is the one it made. It reports that entry's SHA and says `git stash apply <sha>` restores it. It never runs `git stash pop`, `apply`, or `drop`: the stash is the user's.

### Close

To close, the Commander asks whether to remove the worktree. It leaves the worktree with `ExitWorktree` (keeping it on disk), then runs `resolve_state.py close --workstream <slug>`, adding `--remove-worktree` when the user said yes (and `--reason-file` when dropping). `WORKTREE_DIRTY` is reported with git's message; `/forge <workstream>` later moves back into the worktree, the router returns `done`, and the close runs again. A `close` without `promote` closes an idea or triage workstream the same way.

### Promotion

A `close` decision carrying `promote` turns the study into a build workstream. The Commander asks whether to remove the study's worktree, leaves it with `ExitWorktree`, and runs:

```text
resolve_state.py promote --workstream <slug> --worktree-root .claude/worktrees --holder-pid PID --holder-session ID [--remove-worktree]
```

| `promote` status | Commander does |
|---|---|
| `PROMOTED` | Says which build workstream started, moves the session into its `worktree_path` with `EnterWorktree`, and routes it with a `start` event; the caller already holds its lock and the study's lock is gone with its archive, so the session still holds one lock |
| `WORKTREE_DIRTY` without `workstream` | Reports the uncommitted paths; nothing was created. `/forge <workstream>` later retries, since the router returns the same `close` |
| `LOCKED` | Shows the holder of the build workstream an earlier `promote` created; the study stays open |
| `PROMOTE_NOT_REQUESTED`; `NOT_HOLDER` or `STATE_INVALID` without `workstream` | Reports the status and its detail and stops |
| A `new` status: `DUPLICATE`, `STATE_EXISTS`, `BRANCH_EXISTS`, `BRANCH_CHECKED_OUT`, `GH_FAILED`, `FETCH_FAILED`, `BASE_NOT_FOUND` | Reports it as when starting, with no remark about a mode, since none was classified; the study stays open and `/forge <workstream>` retries. `promote` passes no `--base` and the study already has a GitHub `origin` and commits, so `BASE_CONFIRM_REQUIRED`, `NO_TRACKER`, and `NO_COMMITS` do not arise |
| A usage error (exit `2`, such as a `proposal.md` that cannot be read) | Reports the message; the study stays open; stops |
| `WORKTREE_DIRTY`, `NOT_HOLDER`, or `STATE_INVALID` with `workstream`: the build workstream was created, the study's close failed | Reports git's message, releases the build workstream's lock so the session never holds two, and says `/forge <study>` finishes the promotion. `DUPLICATE` and `STATE_EXISTS` also carry `workstream`, naming the open workstream; they are `new` statuses, above |

Stops in these flows, such as `WORKTREE_MOVED` (a commit in the detached worktree), are reported with their detail like any other stop, and an agent's `ERROR` is asked as `agent_error`, as in any other flow.

### Memory

The Commander writes `hub` and `shared` memory entries at the points the forge-memory design names. It never writes `state.json`, never commits except the `dirty_tree` checkpoint, and never pushes.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Commander shape | Thin skill plus `forge_hub.py` for the mechanical steps | Everything in skill prose | *Scripts over prompts* and *Shared first*: argument classification, the brief, envelope pickup, and answer events are testable with pytest and reusable by another CLI's Commander. |
| Envelope transport | Spokes write `envelopes/<dispatch_id>.json`; the spoke reads its invocation from `lifecycle.invoke` | The Commander copies JSON between its context and the subagent's prompt and reply | A model retyping JSON can change it silently. Files keep both envelopes byte-for-byte. |
| User answer events | Built by `forge_hub.py answer`, notes read from a file | The model writes the JSON in a heredoc | The same reason: free-text notes with quotes and newlines are where hand-written JSON breaks. |
| Notes an answer cannot carry | `answer` returns `NOTES_REFUSED` before an event is written | Let the router's `EVENT_INVALID` report it; have the skill list the pauses that take notes | The Commander learns of it while the question is still open and with nothing to clean up. The rule depends on state such as the next phase or the chosen option's `route_to`, which a script reads reliably and a list in prose would copy and let drift. |
| Lock holder identity | `${CLAUDE_SESSION_ID}` and `$CLAUDE_PID` | Guard matches the workstream by worktree and ignores the session | Keeps the rule that only the session holding the lock may drive agents. A wrong identifier fails closed and loudly on the first sandbox run. |
| One lock per session | Release before switching workstreams and when the user declines to continue | Hold every lock until the session ends | The guard identifies the active workstream by the session's lock; two locks make that ambiguous. |
| Resume confirmation | Show the brief and ask before routing | Route immediately | Resuming may come days later; the user should see where things stand before an agent runs. |
| Envelope left by a crashed session | Applied on resume before anything else | Route with no event, which re-dispatches the spoke | The spoke's work is done and its envelope on disk; re-dispatching repeats it. |
| Pauses that wait on outside work | End the turn; the next message answers | Keep the session blocked in a question until the user is done | The user edits code or merges a branch outside the conversation; a blocked question invites answering before the work is done, and a "not yet" answer would otherwise be asked again at once. |
| Choices at `agent_error` | Retry, retry with notes, and leave it, where leaving sends nothing | The router's one option alone; a `stop` answer sent to the router | The question tool needs at least two choices, and the user may have to fix something first, such as signing in to `gh`. The router keeps the pause until it is answered, so leaving it needs no event. |
| Kill switch location | Main worktree root or the workstream worktree root | The worktree root only | Users create the file where they work, usually the main checkout; one file there stops every workstream. |
| Kill switch timing | Checked by the router first on every call | Checked by the Commander before each router call; checked before each dispatch | Stopping before any question means one rule covers every path, including the dirty-tree pause the file itself causes; in a script it needs no shell command the harness may refuse in a worktree session. |
| Typed stop and resume | `forge_hub.py stop` and `resume` manage the kill-switch file | The user creates and deletes the file by hand | The user does not need to know the path, and the scripts find the main worktree's root without a shell command the harness may refuse. |
| Drop classification | `drop` only when the next word names an existing workstream, and always confirmed | Any `drop <slug> <words>`; no confirmation | A task description that begins with "drop" must not archive a workstream that happens to share a word with it. |
| Mode switch result | The router returns `mode_set` and dispatches nothing | Continue as a no-event call | A switch made while a subagent runs would otherwise return that same dispatch, and the Commander would start it a second time. |
| Brief's hub context line | Taken from the newest `hub` memory entry by the script | Written by the Commander each time | The brief stays fully mechanical, so it is the same in every session. |
| Task description handoff | The Commander writes the description to a file and passes `new --task-file` | Keep only the derived slug; pass the text as `start` event notes | The slug loses every decision the user stated; event notes are gone after the first dispatch and on resume. |
| Starting a study | `idea` and `triage` only as the first word | Detect an idea from the wording of free text | Free text has always meant a build task; a keyword is the one form that cannot start a study by accident. |
| Triage issue URL | Only an issue URL of the current repository is a triage `ref` | Any GitHub issue URL, leaving the check to `gh` | A triage ends by commenting on the issue; one from another repository would post where this repository's study does not belong, and the classifier catches it before anything is created. |
| Words after the triage reference | The user's notes about the issue, written to a scratch file passed as `new --triage <ref> --task-file` | `invalid`, as for `pr` and `adopt` followed by more than one word | `new --triage` takes an optional task file of the user's own words, read at RECON, and the command line is the only way to supply it before the scout runs. The cost is that a stray word (`42 43`) is read as notes instead of refused, and the notes are the words rejoined by single spaces rather than the typed bytes. |
| `triage` with no issue reference | Start nothing and ask: switch to `idea` with the user's words as its text, give an issue, or cancel | `invalid`; switch to `idea` without asking | A study that starts from a description, log, or doc no issue tracks has nothing to comment on, so `idea` is the flow that fits, and no flow below the Commander changes. Refusing would make the user retype the same words under another keyword. Switching unasked would file a new public issue when the user may have meant to comment on one whose number they mistyped. |
| Context question in triage intake | One question, only when the issue is settled and the notes are empty | No question; a multi-question interview at intake | The user's framing and reference docs reach the scout only through the task file, so the one question that collects them comes before the first dispatch. A complete command line asks nothing. An interview would add turns to every start, and probing the user's plan is theirs to do before `/forge`. |
| `--mode` before `idea` or `triage` | Accepted and passed to `new` | `invalid`, since the study's flow has no pacing pauses | The router stores the mode and a promoted build workstream starts in it, so the user can choose the build's pacing when starting the study. |
| `list` with flow and sent link | `forge_hub.py list` adds `flow` and `report_url` to `resolve_state.py list`'s entries | Add the fields to `resolve_state.py list` | Showing a list is the Commander's concern; the workstream-state `list` stays the record of locks and phases, and the change stays in one segment. |
| Brief for a study | Five lines kept; flow on line 1, the sent link on line 3 | A sixth line for the link | Idea and triage workstreams have no scope patterns, so line 3 is free for the one progress fact they have, and every brief keeps the same shape. |
| Identifying a stash | The newest entry tagged `forge:<workstream>` | `stash@{0}` after the push; a timestamped tag | Another session may push between the push and the read, so `stash@{0}` can be someone else's; the workstream's lock already makes the tag unique to this session. |
| Promotion that creates but cannot close | Release the new build workstream's lock and leave the retry to `/forge <study>` | Keep both locks until the retry | The guard finds the active workstream by the session's single lock; the retry re-takes the build workstream's lock through `promoted_from`. |

## Open Questions & Future Decisions

### Unverified
1. `CLAUDE_PID` and `CLAUDE_CODE_SESSION_ID` appear in the environment of Bash commands but are not documented; `${CLAUDE_SESSION_ID}` is. Whether a subagent's hook input carries the main session's `session_id` is not documented either. The first sandbox run checks both.
2. `EnterWorktree` documents switching into an existing worktree under `.claude/worktrees/` by path; whether the tool accepts the switch when the instruction comes from a skill rather than the user is checked in the sandbox.

### Deferred
1. Cross-repository `/forge list`.

## References

- `docs/high-level-design.md` — *Hub and spokes*, *Listing and resuming*.
- Router design (`docs/intent/router/`) — decisions, pauses, events, `lifecycle.invoke`.
- Workstream state design (`docs/intent/workstream-state/`) — `wake`, `new`, `list`, `release`, `close` and their statuses.
- Forge memory design (`docs/intent/forge-memory/`) — `hub` and `shared` partitions, when the Hub writes them.
- Guard design (`docs/intent/guard/`) — envelope file write rule, kill switch.
- Reporter design (`docs/intent/spokes/reporter/`) — the `report` a draft carries.
