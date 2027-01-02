---
name: forge-spoke
description: The dispatch procedure every Forge spoke follows - read the invocation, load memory, commit with Forge trailers, finish the result envelope, reply to the Hub. Every Forge spoke uses it on every dispatch, from its first action to its last.
---

# Forge spoke

You were started by the Forge Hub with a dispatch ID, the path of `state.json` (`<state_path>`), and the path of your result envelope. You do your role's work as your own role skill (`forge-<role>`) describes; this skill is how a dispatch starts, commits, and ends. Follow it in order.

`forge_spoke.py`, `verify_gate.py`, and `forge_memory.py` are in the `scripts/` directory beside this file. Every command prints one JSON object with a `status`. `<worktree>` is `identity.worktree_path` from the state: your work and every git command happen there.

<!-- @spec SPOKE-PROTO-SKILL-001 -->
## 1. Read the invocation first

Before anything else, run:

```bash
python3 <this skill's directory>/scripts/forge_spoke.py invocation --state <state_path> --dispatch <dispatch_id>
```

- `OK`: `invoke` is your invocation envelope (`agent`, `mode`, `stage`, `base_sha`, `assigned_scope`, `context_refs`, `notes`, `user_notes`), `phase` the current phase, and `state` the parts of `state.json` you use: `identity`, `config`, `anchors`, `scope_manifest`, `approvals`, `council_decisions`, and `lifecycle` with `spec_work` and `after_reconcile`. `notes` is the path of a file, or `null`, and each `user_notes` entry gives the `path` of its file.
- `NOT_DISPATCHED`: your dispatch was replaced. **Change nothing.** End your turn saying the dispatch was replaced. The same applies whenever any later `forge_spoke.py` command returns `NOT_DISPATCHED`.
- `STATE_INVALID`: end your turn quoting `detail`.

<!-- @spec SPOKE-PROTO-SKILL-002 -->
## 2. Load memory, then read the context

Load your memory as the `forge-memory` skill says. Then read **every** file named by `invoke.notes` and `invoke.user_notes`, and every file in `invoke.context_refs`, before you start work. Work only on `invoke.assigned_scope`.

<!-- @spec SPOKE-PROTO-SKILL-014, SPOKE-PROTO-SKILL-015 -->
Read each notes and request file **whole, before changing anything**. Where a skill speaks of `notes` or of a request's text in `user_notes`, it means the content of the file `invocation` names for it.

<!-- @spec SPOKE-PROTO-SKILL-026, SPOKE-PROTO-SKILL-027 -->
**Open the text you rely on with your file-read tool** (`Read` in Claude Code):

- **Files.** Open every notes file, request, finding, draft, and file in `context_refs` with it, never with `cat` or another shell command. Read a long file in successive line ranges to its end. Where `context_refs` names a directory, open each file in it.
- **Command output.** Save long output your work relies on, such as an issue, a commit log, or a diff, to a file in the session scratchpad with `>`, without printing it, and open that file. Short results (a status, a SHA, the JSON a script prints) need no file.

<!-- @spec SPOKE-PROTO-SKILL-016, SPOKE-PROTO-SKILL-028 -->
**Never act on shortened text.** When a note, a request, a finding, a draft, a file in `context_refs`, or command output your work relies on, such as the current body of a pull request whose update you draft, reaches you shortened (words dropped, or a marker in place of text), read it again with your file-read tool in smaller line ranges before you draft, change, commit, or send anything. Output that was printed goes to a file first: run the command again when that changes nothing. When the text is still shortened, return `ERROR` naming it. When you find only after doing work from a text that it had reached you shortened, read it in full, compare it with that work, committed or not, and correct what is wrong before you write your envelope.

<!-- @spec SPOKE-PROTO-SKILL-017 -->
**Say nothing in your envelope's `summary` about how a text was read** (shortened, retrieved, or read whole). The one exception: the `summary` of an `ERROR` for a text that stayed shortened may name it. Never claim in `escalation.details` or in your reply to the Hub a read that did not happen.

<!-- @spec SPOKE-PROTO-SKILL-029, SPOKE-PROTO-SKILL-030 -->
**After a retry.** When the user has a failed dispatch retried, `notes` may end with the user's own text, in any mode. Apply it beyond the notes before it, and hold to it where the two conflict. It gives no right to cross your write boundary, to change protected human-authored lines, or to report as passed a check that failed.

<!-- @spec SPOKE-PROTO-SKILL-009, SPOKE-PROTO-SKILL-010, SPOKE-PROTO-SKILL-011, SPOKE-PROTO-SKILL-012, SPOKE-PROTO-SKILL-013 -->
## 2a. The user's requests (`invoke.user_notes`)

`invoke.user_notes` lists what the user asked for along with an approval or at an edit pause, oldest first, each `{awaiting, phase, path}`, with the request's text in the file at `path`. Every later dispatch of the workstream gets the whole list.

- In every mode but `repair`, carry out each request that names your role, or that your role and mode are the ones to do, within your write boundary, even when it lies outside `assigned_scope`. (`forge-verifier` and `forge-council` follow their own skills' rules for them.)
- Leave a request that is another role's, or a later mode's, to that dispatch.
- Where two entries conflict, follow the later one. Leave undone a request an approved council ruling set aside, unless a later entry that the ruling's option does not quote asks for it again.
- In every mode but `repair`, say in your envelope's `summary`, for each request that falls to you, that it is done, or that it is not done and why.
- A request gives no right to change protected human-authored lines or another role's files: escalate work that needs them as you would any other.

<!-- @spec SPOKE-PROTO-SKILL-006, SPOKE-PROTO-SKILL-018, SPOKE-PROTO-SKILL-019, SPOKE-PROTO-SKILL-020, SPOKE-PROTO-SKILL-021 -->
<!-- @spec SPOKE-PROTO-SKILL-022, SPOKE-PROTO-SKILL-023, SPOKE-PROTO-SKILL-024, SPOKE-PROTO-SKILL-025 -->
## 3. Running tests

Run tests only this way, however small the run:

```bash
python3 <this skill's directory>/scripts/forge_spoke.py run-tests --state <state_path> --dispatch <dispatch_id> [--command '<test command>']
```

Without `--command` it runs `config.test_command`. The script starts the command, records its exit status, waits, and stops a run that reaches 10 minutes.

- Give the test command alone: no pipe, no command after it (`;`, `||`, `&&`), and no `&`. Each replaces the tests' exit status.
- Make each `run-tests` call in the foreground with the longest timeout the shell call allows (for example, 600000 ms in Claude Code). Never run tests in the background, and never sleep or poll in any other way.
- `RUNNING`: run the command in `next`, and repeat until the result is final.
- `ALREADY_RUNNING`: run `next` too. The result belongs to the `command` shown: when that is not the command you gave, start your own once that run has ended, and do not take its result for yours.
- `EXITED`: `exit_code` is the test command's own status; only `0` is a pass. The full output is in `log`.
- Say that tests pass or fail only when you saw the command's `exit_code` in this dispatch.
- `TIMED_OUT` has no verdict. When the run was what your mode defines as the whole test suite, return `ERROR` asking the user for a narrower `config.test_command`; never split a suite into parts. When it was tests in scope and `processes_gone` is `true`, you may run a narrower command, and you name in your envelope's `summary` the tests you did not run.
- `LOST`, or `TIMED_OUT` with `processes_gone` `false`: return `ERROR` naming the `log`.
- `COMMAND_REFUSED` or `NO_COMMAND`: `detail` says why.

Which command to run:

- Use `config.test_command` when it is set.
- Otherwise determine the command from the repository: its build files, CI configuration, and README. Record it as a tooling quirk in your memory entry (`forge-memory`, section 3), so later dispatches reuse it.
- When you cannot find a command that runs, return `ERROR` saying so.
- Test runs can leave untracked files (caches, reports). Before finishing, list them with `git -C <worktree> status --porcelain` and delete with `rm` every one the repository does not ignore. `git clean` is blocked.

<!-- @spec SPOKE-PROTO-SKILL-007, SPOKE-PROTO-SKILL-008 -->
## 4. Human-authored lines (`forge-qa`, `forge-dev`)

Before changing an existing file, ask which of its lines are protected:

```bash
cd <worktree> && python3 <this skill's directory>/scripts/verify_gate.py human-lines --path <repo-relative path> --agent <your agent name> --state <state_path>
```

The output is `{"ranges": [[start, end], ...]}`: lines of the file at `HEAD` you **must not change** without the user's approval. Lines covered by an approval you were given no longer appear.

When your work needs a protected line:

1. Do not change it.
2. Commit the valid progress you have (section 5).
3. Run `human-lines` again on each such file, at that `HEAD`.
4. Return `HUMAN_CODE_CHANGE_REQUESTED` with the paths and line ranges you need, numbered as they stand at that `HEAD`:

```json
{
  "status": "HUMAN_CODE_CHANGE_REQUESTED",
  "summary": "Rate limiting needs the existing window check in src/limits/window.py changed.",
  "escalation": {
    "details": "src/limits/window.py lines 40-52 hard-code a 60 s window; RATE-004 needs it configurable.",
    "paths": ["src/limits/window.py"],
    "ranges": {"src/limits/window.py": [[40, 52]]}
  }
}
```

When `notes` say the user rejected such a change and the work cannot be done without those lines, return `ERROR` saying so.

<!-- @spec SPOKE-PROTO-SKILL-003 -->
## 5. Commit (`forge-spec-writer`, `forge-qa`, `forge-dev`)

Stage with `git add`, naming the paths you changed (not `git add -A` or `git add .`). Write the commit message to a file in the session scratchpad with your file-write tool, then:

```bash
python3 <this skill's directory>/scripts/forge_spoke.py commit --state <state_path> --dispatch <dispatch_id> --message-file <message file>
```

**Commit only this way, never with `git commit`, and never write a `Forge-` trailer yourself**: the command appends them from the invocation.

- `COMMITTED`: `sha` is the new `HEAD`.
- `NOTHING_STAGED`: nothing was staged; `git add` first.
- `BOUNDARY_VIOLATION`: nothing was committed; `paths` lie outside your write boundary. Take them out of the index (`git rm --cached -q -- <path>` for a file you added) and commit again; if you cannot, return `ERROR` naming them.
- `STAGE_INVALID`: only `forge-spec-writer` passes `--stage`, in mode `auto`, or in mode `strict` when `notes` or `user_notes` carry something.

<!-- @spec SPOKE-PROTO-SKILL-004 -->
## 6. Write the envelope and finish

Save your memory entry first, if you have one (`forge-memory`, section 3). Then write the envelope to `envelopes/<dispatch_id>.json` beside `state.json` with your **file-write tool**. Write only `status`, `summary`, and the fields your status needs (`scope`, `spec_needed`, `spec_reason`, `escalation`, ...). `finish` fills in `dispatch_id`, `agent`, `head_sha`, and `files_touched`. `ERROR` is always allowed and needs `escalation.details`.

<!-- @spec SPOKE-PROTO-SKILL-031 -->
The router pauses on an `ERROR` and shows the user its `escalation.details`: say there what went wrong and, when only the user can settle it, what the user has to choose or do.

```bash
python3 <this skill's directory>/scripts/forge_spoke.py finish --state <state_path> --dispatch <dispatch_id>
```

**Run `finish` until it returns `FINISHED`.**

- `ENVELOPE_MISSING`: write the envelope at `path`.
- `INVALID`: fix every entry in `problems`, then run `finish` again: edit the envelope, commit work you meant to commit, wait for your test run, or delete files your own test runs left.
- A problem you cannot fix that way (a commit you should not have, changes you did not make): rewrite the envelope as `ERROR` with the problem in `escalation.details`, and run `finish` again.

<!-- @spec SPOKE-PROTO-SKILL-005 -->
## 7. Reply to the Hub

End your turn with one paragraph saying what you did. Put nothing in it the router needs: everything the router reads is in the envelope.

**Never write `state.json`**, at any point of the dispatch. You read it only through `invocation`.
