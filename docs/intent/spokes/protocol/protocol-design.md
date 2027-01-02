---
parent: spokes
prefix: SPOKE-PROTO
---

# Spoke Protocol

## Context and Design Philosophy

Every spoke reads the same invocation, commits under the same trailer rules, and reports through the same envelope. The values in those exchanges that a model would otherwise copy by hand — dispatch ID, agent name, `HEAD`, the files a dispatch changed, four commit trailers — are exactly the values a mistyped character breaks silently. `forge_spoke.py` (in `reference/scripts/`, Python standard library only) produces them from `state.json` and git, and the `forge-spoke` skill (in `reference/skills/forge-spoke/`) tells every spoke when to call it.

`forge_spoke.py` checks early what the router will check later: a spoke that would return an envelope the router rejects learns why while it can still fix it. The router stays the authority; `forge_spoke.py` imports the router's status tables instead of keeping its own.

## Commands

```text
forge_spoke.py invocation --state PATH --dispatch ID
forge_spoke.py commit     --state PATH --dispatch ID --message-file FILE [--stage STAGE]
forge_spoke.py run-tests  --state PATH --dispatch ID [--command CMD | --run N --wait K]
forge_spoke.py finish     --state PATH --dispatch ID
forge_spoke.py scope      --state PATH
forge_spoke.py draft-files  --state PATH --dispatch ID
forge_spoke.py compare-sent --state PATH --dispatch ID --live FILE [--url URL] [--author LOGIN]
```

Every command prints one JSON object with a `status` and exits `0`; a usage error, a file argument that cannot be read, or an output file that cannot be written exits `2` with the message on stderr. Every command except `scope` first checks that `lifecycle.dispatched.dispatch_id` equals `--dispatch`, and otherwise returns `NOT_DISPATCHED` and does nothing else: a spoke whose dispatch was replaced (a re-dispatch after a crash, a discarded envelope) stops before it changes anything.

A missing or unparsable `state.json` returns `STATE_INVALID` with a `detail`. Git commands run in `identity.worktree_path`.

### `invocation`

Long command output can reach an agent shortened (HLD, *Text travels in files*), so `invocation` writes the notes and the user's requests to files and prints where they are:

| Text | File, in `envelopes/` beside `state.json` |
|---|---|
| `lifecycle.invoke.notes`, when not `null` | `<dispatch_id>.notes.md` |
| `text` of the n-th entry of `lifecycle.invoke.user_notes`, counting from 1 | `<dispatch_id>.user-note-<n>.md` |

Each file holds exactly the text, in UTF-8, with nothing added. Running `invocation` again writes the same files with the same content.

It returns `{"status": "OK", "invoke": ..., "phase": <lifecycle.current_phase>, "state": ...}`:

- `invoke` is `lifecycle.invoke` with `notes` replaced by the absolute path of its file, or `null`, and each `user_notes` entry as `{awaiting, phase, path}`, with `path` the absolute path of its file in place of `text`. Mode, stage, scope, and context files are unchanged.
- `state` holds the parts of `state.json` the role skills use: `identity`, `config`, `anchors`, `scope_manifest`, `approvals`, `council_decisions`, and `lifecycle` with only `spec_work` and `after_reconcile`, each `null` when state has no such field. The rest of `state.json` is left out because several of its fields (`lifecycle.invoke`, `lifecycle.user_notes`, `lifecycle.repair_queue`, `blockers`) repeat the text of notes.

`state.json` keeps the full text, and every other command reads it from there.

### `commit`

Commits what the spoke has staged, with the Forge trailers appended to the message from `FILE`:

| Trailer | Value |
|---|---|
| `Forge-Agent` | `invoke.agent` |
| `Forge-Stage` | `invoke.stage`, or `--stage` |
| `Forge-Mode` | `invoke.mode` |
| `Forge-Input-SHA` | `invoke.base_sha` |

| Status | When |
|---|---|
| `COMMITTED` | The commit was made; `sha` is the new `HEAD` |
| `NOT_A_BUILDER` | `invoke.agent` is not `forge-spec-writer`, `forge-qa`, or `forge-dev`; nothing is committed |
| `NOTHING_STAGED` | The index matches `HEAD` |
| `BOUNDARY_VIOLATION` | A staged path is outside the agent's write boundary (gates design, *Write boundaries*); `paths` lists them and nothing is committed |
| `STAGE_INVALID` | `--stage` was given by an agent other than the spec writer in `auto` mode or in a `strict` dispatch with `notes` or `user_notes`, or names a stage other than `LID-S1`–`LID-S4` |

**Spec markers.** In a repository whose `config.repo_mode` is `LID`, a `commit` for a `forge-qa` or `forge-dev` dispatch in mode `full` or `repair` also brings the workstream's spec markers in line with the evidence. After the `NOTHING_STAGED` and boundary checks pass, it computes, against the commit being made (`HEAD` plus the staged changes, never unstaged edits), every workstream spec as `lid_check.py` defines it (verifier design) that is not marked `D` and has no `DUPLICATE_ID` finding. Each such spec whose line is `[ ]` and that has both a test citation and a code tag becomes `[x]`; each whose line is `[x]` and that lacks either becomes `[ ]`. Each change is made to the spec's line, found by its ID, in both the staged copy and the worktree copy of the file, so unstaged edits elsewhere in the file survive; the staged copy goes into the same commit. When the worktree copy no longer has a line with that ID, only the staged copy changes, so the unstaged deletion survives too. `COMMITTED` then also carries `marked` and `unmarked`, the IDs changed each way (empty lists when none). If the commit itself fails after markers were changed, the spec files are restored to their staged state before `commit` returns, so a failed `commit` leaves the worktree as it found it. `skeleton` and `stub` commits change no markers: placeholders and stubs carry `@spec` tags before the behavior exists. A spec file staged by the agent itself is still a boundary violation; only `commit`'s own marker changes are allowed (gates design, *Write boundaries*).

Because the markers follow tests and tags, a spec can show `[x]` before its tests pass; the suite run at `VERIFY_FINAL` is what holds the behavior, and the markers are correct once it passes.

`--stage` exists for the spec writer in `auto` mode, which completes several LID stages in one dispatch and labels each stage's commit with that stage, and for a `strict` dispatch whose changes may belong to stages before the current one: a revision (`invoke.notes` is not `null`), or one that carries the user's requests (`invoke.user_notes` is not empty), since a note given while approving one stage may ask for a change to that stage's document. The boundary check uses the same path classes as the gate, so a commit `commit` accepts is one the gate's boundary check accepts.

### `run-tests`

The only way a spoke runs tests. It starts the test command, records that command's own exit status, and waits for it in calls short enough to end before the harness stops waiting for them: Claude Code gives a shell call 2 minutes by default, and can move a longer call to the background.

**Starting.** Without `--run`, the command starts a new run of the dispatch:

1. The test command is `--command`, or `config.test_command` when that is not given. With neither it returns `NO_COMMAND`.
2. The command is checked as the guard checks a shell call of the dispatched agent (guard design, *Commands*), with the same code and the same tracker index, because the guard sees it only as an argument. What the guard would block, for a rule or because it cannot read the command, returns `COMMAND_REFUSED`.
3. While another run of the dispatch is going, it returns `ALREADY_RUNNING` and starts nothing.
4. Otherwise it starts a **supervisor** and goes on to wait. It first lets the supervisor of a run that has ended exit; of two starts at the same moment, one starts a run and the other returns `ALREADY_RUNNING`.

The supervisor is a process of the same script in a session of its own, holding none of the call's input or output streams, so it outlives the call whether that call returns, is killed, or is moved to the background. It runs the test command with `sh -c` in `identity.worktree_path`, in a process group of its own, with empty input and with standard output and standard error going to the log.

| File, in `envelopes/` beside `state.json` | Content |
|---|---|
| `<dispatch_id>.test-run-<n>.json` | The record of the dispatch's n-th run, counting from 1: `run`, `command`, `status`, and what the status needs. Replaced through a temporary file and a rename |
| `<dispatch_id>.test-run-<n>.log` | Everything the run printed |
| `<dispatch_id>.test-run.lock` | Held by `flock` by the supervisor for as long as it lives |

Each run has its own record, so an earlier run's result is never read as a later one's. The record says `RUNNING` until the supervisor replaces it with the result. A run is **going** while its record says `RUNNING` and the lock is held. The kernel releases the lock when the supervisor dies, however it dies, and a process ID that was reused cannot be mistaken for it. The test command does not inherit the lock.

**Ending.** When the test command exits, the supervisor stops whatever it left in its process group and then records `EXITED`, even when something there could not be stopped: the command's own status is known either way. At 600 seconds from the start, it stops the run and records `TIMED_OUT`. Stopping sends `SIGTERM` to the process group, then `SIGKILL` 5 seconds later to what is left, and then checks for up to 5 seconds that the group is empty.

**Waiting.** A call waits until the run has a result, for at most 100 seconds. With `--run N --wait K` it waits for the run N already started; K only makes each call differ from the last, because the guard blocks a fourth identical call in a row. The `RUNNING` result prints the whole next command in `next`, with K one higher. Asking for a run that has ended returns its result again.

| Status | When |
|---|---|
| `EXITED` | The command ended by itself; `exit_code` is its exit status, zero or not, or 128 plus the signal number when a signal ended it |
| `TIMED_OUT` | The run was stopped at the limit; `processes_gone` says whether its process group was seen empty |
| `LOST` | The record says `RUNNING` and nothing holds the lock: the supervisor died and no exit status is known |
| `RUNNING` | The run is still going; `next` is the command that goes on waiting |
| `ALREADY_RUNNING` | A start while a run of the dispatch is going; `run` and `command` are the going run's, and `next` waits for it |
| `NO_COMMAND` | No `--command` and no `config.test_command` |
| `COMMAND_REFUSED` | The guard would block the command; `detail` carries its reason |
| `RUN_NOT_FOUND` | The dispatch has no run N |

`EXITED`, `TIMED_OUT`, and `LOST` carry `run`, `command`, `log` (the log's absolute path), and `tail`, the log's last 20 lines cut to at most 2000 characters. The tail is short because long output can reach the agent shortened; the rest is read from the log. Only `EXITED` with `exit_code` `0` is a pass.

The 600, 100, and 5 seconds are constants of the script, and the supervisor receives its own as arguments, so tests can use short ones. They are not configuration.

**Known limits.**

- A process the tests move to another process group or session is neither stopped nor counted in `processes_gone`.
- After `LOST`, the test command may still be going. The script does not stop it: the process group's number may belong to something else by then.
- A run of a dispatch that was replaced goes on until it ends or reaches the limit, and the new dispatch can start its own run beside it.
- The exit status is that of the command as given: `| tail` or `; true` at its end replaces the tests' own.

### `finish`

Completes and checks the result envelope the spoke wrote to `envelopes/<dispatch_id>.json` beside `state.json`. The spoke writes only `status`, `summary`, and the fields its status needs (`scope`, `spec_needed`, `spec_reason`, `escalation`, `ruling`, `publish_target`, `review`, `report`); `finish` sets:

| Field | Value |
|---|---|
| `dispatch_id`, `agent` | From `lifecycle.dispatched` |
| `head_sha` | Current `HEAD` for a committing agent; `base_sha` for every other agent, so commits someone else made while it ran are drift for the router, not an error |
| `files_touched` | The paths changed by the first-parent commits in `base_sha..head_sha` whose `Forge-Agent` is the dispatched agent; empty for an agent that does not commit |

It then checks the envelope, collecting every problem:

- The file parses as a JSON object with a string `status` and a string `summary`.
- No test run of the dispatch is going (*`run-tests`*), whatever the `status`, `ERROR` included: no spoke reports while its own tests can still change the worktree or the result.
- `status` is allowed for the agent in the current phase and mode, by the router's tables (`ERROR` is always allowed).
- Unless `status` is `ERROR`: for a committing agent, the worktree has no uncommitted changes, counting untracked files that are not ignored, because the router would pause on them; for any other agent, no commit since `base_sha` carries its own `Forge-Agent`.
- The status's required fields are present and well formed:

| Status | Required |
|---|---|
| `ERROR`, `CONCERNS`, `TEST_CHANGE_REQUESTED`, `CONTRACT_MISMATCH`, `AUDIT_FAILED`, `TESTS_FAILED`, `CI_FAILED`, `CHANGES_REQUESTED`, `HUMAN_CODE_CHANGE_REQUESTED`, `PUBLISH_REFUSED`, `MERGE_BLOCKED` | `escalation.details`, a non-empty string |
| `HUMAN_CODE_CHANGE_REQUESTED` | Also `escalation.paths` (list of strings) and `escalation.ranges` (object mapping each path to a list of `[start, end]` line pairs) |
| `CHANGES_REQUESTED` | Also `escalation.findings`, a non-empty list of `{route_to, detail}` with `route_to` one of `forge-planner`, `forge-spec-writer`, `forge-qa`, `forge-dev` |
| `SHAPE_READY` | `spec_needed`, a boolean; `spec_reason`, a non-empty one-line string; `scope.assigned`, a list of path patterns that, when `spec_needed` is `false`, is not empty and holds no test or plan pattern (router design, *Shaping and Spec Work*) |
| `READY_FOR_QA` | `scope.assigned`, a list of path patterns, empty only for a plan that changes plan paths alone |
| `REPAIR_COMMITTED` from `forge-spec-writer` | `scope.assigned`, when present, a list of path patterns, empty only for a plan that changes plan paths alone |
| `REPAIR_COMMITTED` from `forge-planner` | `scope.assigned` absent in a build with spec work; otherwise, when present, a non-empty list of path patterns holding no test or plan pattern |
| `PARTIAL_REMAINING`, `NOTHING_REMAINING`, and `PASS` in `RECONCILE` | `scope.completed` and `scope.remaining`, lists of path patterns that together equal `scope_manifest.assigned` |
| `COUNCIL_RULING` | `ruling` with `matrix_ref` (an absolute path to an existing file under the workstream's `council/`), `requires_user` (boolean), `panel` (non-empty list of persona names), `options` (non-empty list of `{label, summary, route_to, delta}` with distinct labels), `recommended` (one of the labels), and `route_to` and `delta` equal to the recommended option's; every `route_to` a list of `forge-planner`, `forge-spec-writer`, `forge-qa`, `forge-dev` and every `delta` a string |
| `PUBLISHED`, `MERGE_READY`, `MERGE_BLOCKED`, `PUBLISH_REFUSED` | `publish_target` equal to `invoke.mode` |
| `PR_REVIEW_READY` | `review` (reviewer design) |
| `REPORT_DRAFTED` | `report` (reporter design) |
| `REPORT_SENT` | `report.url`, a non-empty string, and a comparison record for the draft in `context_refs` (*`compare-sent`*) made by this dispatch, with `match` `true` and the same `url` |

| Status | When |
|---|---|
| `FINISHED` | No problems; the completed envelope has been written back to the same file |
| `INVALID` | `problems` lists each problem; the file is left as the spoke wrote it |
| `ENVELOPE_MISSING` | There is no envelope file |

A spoke runs `finish` until it returns `FINISHED`, fixing each problem and running it again: editing the envelope, committing work it meant to commit, waiting for its test run, or removing files its own test runs left behind. Problems it cannot fix that way (a commit by an agent that does not commit, changes it did not make) are reported in an `ERROR` envelope instead.

### `scope`

Facts for the verifier's scope judgment, from `scope_manifest.assigned` and git:

```json
{"status": "OK",
 "patterns": [{"pattern": "src/limits/**",
               "files": [{"path": "src/limits/window.py", "class": "production"}],
               "commits": [{"sha": "...", "kind": "human", "agent": null, "paths": ["src/limits/window.py"]}]}],
 "completed": [...], "remaining": [...]}
```

`files` are the paths at `HEAD` matching the pattern, with their gates path class. `commits` are the first-parent commits in `plan_base_sha..HEAD` that touched a matching path, oldest first, with `kind` `human` or `forge` and the `Forge-Agent` value. `completed` and `remaining` repeat the current `scope_manifest`. While `plan_base_sha` is `null`, `commits` is empty.

### `draft-files`

Writes the text of a drafted report to files, so that no agent retypes what the user approved. The draft is the `report` of the envelope named by the first `invoke.context_refs` entry. When that file is not a `REPORT_DRAFTED` envelope with a well-formed `report` (the check `finish` makes), the command returns `NO_DRAFT` with a `detail` and writes nothing. It serves both the dispatch that sends the draft and one that revises it.

| File, in `envelopes/` beside `state.json` | Content | Written for |
|---|---|---|
| `<dispatch_id>.title.txt` | `report.title` | `pr_create`, `pr_update`, `issue_create` |
| `<dispatch_id>.body.md` | `report.body` | Every kind |
| `<dispatch_id>.review.json` | `{"commit_id", "event", "body", "comments"}` from `report` | `pr_review` |

Title and body files hold exactly the text, in UTF-8, with nothing added. The guard lets no agent change these files with a write tool (guard design, *Write targets*).

It returns `{"status": "OK", "kind": ..., "files": {"title": PATH, "body": PATH, "review": PATH}, "compared": ...}` with only the files it wrote, plus the report's `number`, `base`, `head`, `commit_id`, `event`, and `issue` where the kind has them. It never prints a title, a body, or a review comment. `compared` is `{url, match}` from the draft's comparison record, or `null` when there is none.

### `compare-sent`

Compares what GitHub holds with the approved draft. It belongs to `send`: in a dispatch of any other mode, or when the first `context_refs` entry holds no draft, it returns `NO_DRAFT` with a `detail`. The script runs no `gh`; `--live` names a file the reporter saved a `forge-github-gh` read to.

**The live file** holds zero or more JSON values, one after another; an empty file, which a search that finds nothing can leave, holds no items. Each is an item (an object), a list of items nested to any depth, or the object `{"comments", "reviews"}`, whose `reviews` are the items. An item's URL is its `html_url`, or its `url` when it has no `html_url`; a missing or `null` title or body reads as empty text. A file that is not such JSON returns `LIVE_INVALID` with a `detail`.

**Equal** means equal after each `\r\n` in both texts is read as `\n` and the whitespace at the end of each is removed. Title and body are both compared, or the body alone for `pr_review` and `issue_comment`, which have no title.

**With `--url`**, the command compares the item with that URL. **Without it**, it looks for an earlier send of the draft among the items:

| `kind` | The earlier send is |
|---|---|
| `pr_create` | The first item, whatever its text: an open pull request from the branch means there is none to create |
| `pr_update` | The item, when its title and body both equal the draft's; any difference means the update has not been sent |
| `pr_review` | The last item whose `user.login` is `--author`, whose `commit_id` is the draft's, and whose body equals the draft's; leaving out `--author` in this search is a usage error |
| `issue_create` | Of the items whose body equals the draft's, the one with the highest `number` |
| `issue_comment` | The last item whose body equals the draft's |

GitHub lists comments and reviews oldest first, so the last one is the newest.

| Status | When |
|---|---|
| `MATCH` | The item equals the draft; `url` is its URL |
| `DIFFERS` | The item differs; `url` is its URL and `parts` lists `title`, `body`, or both |
| `NOT_FOUND` | No item has the given URL, or there is no earlier send |

**The comparison record.** `MATCH` and `DIFFERS` write `{"dispatch_id", "url", "match", "parts"}` to `envelopes/<draft's dispatch_id>.compared.json`, replacing an earlier record; the other statuses leave it as it is. `finish` reads it before it accepts `REPORT_SENT`. It is named after the draft, not the dispatch that compared, because a `send` that stopped on a difference runs again under a new dispatch ID: the retry finds the record through `draft-files` and does not send a second time. A revised draft is a new envelope and starts without a record.

A live file that reached the disk shortened differs from the draft or is not valid JSON, so it can stop a report but never pass one.

## The `forge-spoke` Skill

Preloaded into every spoke, it carries the procedure of the spokes design's *A Dispatch, End to End*, in that order, and these rules:

- Read the invocation with `invocation` before anything else; on `NOT_DISPATCHED`, end the turn saying the dispatch was replaced.
- Read each file named by `invoke.notes` and `invoke.user_notes` whole, before changing anything. Where a skill speaks of `notes` or of a request's text, it means the content of these files.
- Open the files the work relies on with the file-read tool, save long command output to a file and open that, read again in smaller line ranges what still arrives shortened or return `ERROR`, and say nothing in the `summary` about how a text was read (spokes design, *Text that arrives shortened*). The skill says "your file-read tool" and names Claude Code's `Read` only as the example.
- Carry out the user's requests in `user_notes` that fall to the role, and account for each in the summary (spokes design, *The user's requests*).
- Apply the user's own text that `notes` may end with after a retry (spokes design, *A retry after an error*).
- Say in the `escalation.details` of an `ERROR` what went wrong and, when only the user can settle it, what the user has to choose or do (spokes design, *Statuses*).
- Commit only through `commit`, staging with `git add` first. Never pass trailers by hand.
- Run tests only as the spokes design's *Running tests* says.
- Write the envelope's judgment fields with the file-write tool, then run `finish` until `FINISHED`.
- Reply to the Hub with one paragraph; put nothing the router needs in the reply.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Spec markers | `commit` sets `[x]` or `[ ]` in qa and dev `full` and `repair` commits to match whether each workstream spec is tested and tagged | Only dev marks, never unmarking; one router commit at `VERIFY_FINAL`; dev edits spec files | The decision is mechanical, so a script makes it in the commits that change the evidence. Marking only from dev leaves specs finished by QA or by the user unmarked and a removed test still marked; a router commit would make the router a writer of the repository. |
| Envelope completion | The spoke writes judgment fields; `finish` fills computed fields in place | The model writes the whole envelope | `head_sha` and `files_touched` are git facts; a model computing them is the error the router would reject. |
| Commit helper | `forge_spoke.py commit` appends trailers from the invocation | The spoke types `--trailer` values; the gate catches mistakes at `VERIFY_FINAL` | Agents cannot amend, so a bad trailer found later cannot be fixed. Writing them from state makes them correct by construction. |
| Who may use `commit` | Only the dispatched builder, checked from state | Rely on the guard | The guard sees `python3 forge_spoke.py`, not `git commit`, so the script enforces the builder rule itself. |
| Early checks | `finish` reuses the router's status tables and adds field-shape checks | No early check; a separate copy of the rules | A spoke that learns of a problem before returning fixes it in the same dispatch; importing the router's tables keeps one source of truth. |
| Stale dispatches | Every dispatch-scoped command refuses a dispatch ID that is not outstanding | Let the router reject the envelope later | A replaced spoke would otherwise commit work the new dispatch duplicates. |
| How spokes wait for tests | A detached supervisor runs the command and records its status; the spoke waits in calls of up to 100 seconds | One foreground call for the whole run; the skill describes recording, waiting, and stopping as steps; turn off the harness's moves to the background with a setting | Claude Code can move a foreground call to the background after about 3 minutes, whatever its timeout (seen in 2.1.358). Agents have failed to follow simpler skill text than those steps, and a script can be tested. The setting would change every session of the user, not only Forge's. |
| Length of one waiting call | 100 seconds | Just under 180 seconds; the longest timeout | It also fits the default 2-minute timeout, so a spoke that forgets to set one still gets its result. |
| Detecting a dead supervisor | A lock the supervisor holds while it lives | Its process ID in the record; a heartbeat | A process ID can be reused, and a heartbeat needs a margin to guess. |
| A second start during a run | `ALREADY_RUNNING`, naming the going run | Join the going run silently; stop it and start the new one | The second command may differ from the first, and its caller would take the wrong result for its own. |
| A run whose supervisor died | Report `LOST` and stop nothing | Signal the recorded process group | The number may have been reused, and the signal would stop a process that is not Forge's. |
| Checking the test command | The guard's own command check, before starting | No check; a list of allowed runners | Otherwise `run-tests --command "git push"` is a ready way around the guard. The check is reused, so the two cannot disagree. |
| Scope facts | `scope` reports files and commits per pattern; the verifier judges | The script decides completeness | Whether a human commit finished a pattern or only started it is judgment; which commits touched it is a fact. |
| Stage labels in `strict` | `--stage` allowed when the spec-writer dispatch carries `notes` or `user_notes` | Every commit takes the phase's stage | A revision or a request can change work from an earlier stage; labelling it with the current stage mislabels that commit's stage. |
| Notes in the invocation | Files beside the envelope, named after the dispatch; the output carries paths and only the parts of state the role skills use | Notes printed in the output; the whole of `state.json` printed beside the paths | Printed text can be shortened without the agent noticing. State repeats the notes in several fields, so printing it whole would bring the text back and make the output long enough to be shortened itself. |
| Who runs `gh` for a comparison | The reporter saves the read to a file; the script compares | The script reads GitHub itself | Every `gh` call stays an operation of `forge-github-gh` that the guard sees, and the script needs no network to be tested. |
| Proof that a report was sent as approved | `finish` requires a matching comparison record made by the same dispatch | The reporter's word in its envelope | An agent can claim a check it did not make. |
| Record of a comparison | One file per draft | One file per dispatch; a field in `state.json` | A retried `send` has a new dispatch ID and must see the earlier difference. `state.json` has one writer, the router. |
| Review comments in the comparison | Only the review's body is compared | Each inline comment too | The payload file carries the comments, so no agent retypes them, and GitHub returns them from a separate read. |

## References

- Spokes design (`docs/intent/spokes/`) — the dispatch sequence this skill carries.
- Router design (`docs/intent/router/`) — invocation and result envelopes, allowed statuses, modes and stages.
- Gates design (`docs/intent/gates/`) — trailers, path classes, write boundaries.
- Guard design (`docs/intent/guard/`) — envelope file write rule; the command check `run-tests` reuses; shell commands outside the guard's reach.
