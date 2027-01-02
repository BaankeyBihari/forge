# Commander — EARS Specs

Design: `commander-design.md`. Implementation: `reference/scripts/forge_hub.py` and `claude/skills/forge/SKILL.md`.

Specs in the sections from *Identity* onward describe the Commander skill's procedure. Deferred (`[D]`) until the sandbox scenario run checks them: no automated test can verify what a skill tells an agent to do. The `forge_hub.py` specs before them are tested with pytest.

## forge_hub.py invocation

- [x] **CMD-CLI-001**: `forge_hub.py` shall provide the subcommands `classify`, `brief`, `list`, `envelope`, `answer`, `mode`, `stop`, and `resume`, print exactly one JSON object to stdout, and exit `0` for every status.
- [x] **CMD-CLI-002**: If `forge_hub.py` is called with an unknown subcommand or missing or invalid arguments, then it shall exit `2` with a message on stderr.
- [x] **CMD-CLI-003**: If `forge_hub.py classify`, `brief`, or `list` runs in a directory that is not inside a git repository, then it shall exit `1` with a message on stderr.

## Arguments

- [x] **CMD-ARG-001**: When `classify` is given no words, `forge_hub.py` shall return kind `current`.
- [x] **CMD-ARG-002**: When `classify` is given the single word `list`, `forge_hub.py` shall return kind `list`.
- [x] **CMD-ARG-011**: When `classify` is given the single word `stop`, `forge_hub.py` shall return kind `stop`.
- [x] **CMD-ARG-012**: When `classify` is given the single word `resume`, `forge_hub.py` shall return kind `continue`.
- [x] **CMD-ARG-013**: When `classify` is given exactly `mode` followed by one of `delivery`, `collab-plan`, `collab-qa`, `collab-dev`, `collab-code`, or `collab`, `forge_hub.py` shall return kind `mode` with `mode` set to that name.
- [x] **CMD-ARG-017**: If `classify` is given `mode` followed by exactly one word that is not a mode name, or `stop` or `resume` followed by any words, then `forge_hub.py` shall return kind `invalid` with a `detail` giving the expected form and, for `mode`, the six mode names.
- [x] **CMD-ARG-014**: When `classify` is given `drop`, then a word naming a workstream directory of the current repository's state directory, then at least one more word, `forge_hub.py` shall return kind `drop` with `workstream` set to that word and `reason` set to the remaining words joined by single spaces.
- [x] **CMD-ARG-015**: When `classify` is given `--mode` as its first word, followed by one of `delivery`, `collab-plan`, `collab-qa`, `collab-dev`, `collab-code`, or `collab` and further words that do not start with `--mode` and by themselves classify as `issue`, `pr`, `adopt`, `idea`, `triage`, `unknown`, or `describe`, `forge_hub.py` shall return that classification of the further words, with `mode` set to the name and any `text` holding only the further words.
- [x] **CMD-ARG-016**: If `classify` is given `--mode` as the first word and CMD-ARG-015 does not apply, then `forge_hub.py` shall return kind `invalid` with a `detail` giving the expected form, which names `idea` and `triage` among the forms that may follow the mode.
- [x] **CMD-ARG-018**: When `classify` is given `idea` as the first word followed by at least one word, `forge_hub.py` shall return kind `idea` with `text` set to the words after `idea` joined by single spaces.
- [x] **CMD-ARG-019**: If `classify` is given the single word `idea`, then `forge_hub.py` shall return kind `invalid` with a `detail` giving the expected form `/forge idea <text>`.
- [x] **CMD-ARG-020**: When `classify` is given `triage` as the first word followed by a word that is an issue reference of the current repository (CMD-ARG-022), `forge_hub.py` shall return kind `triage` with `ref` set to that word and, when further words follow it, `text` set to those further words joined by single spaces, whatever they look like.
- [x] **CMD-ARG-021**: When `classify` is given `triage` as the first word and CMD-ARG-020 does not apply, `forge_hub.py` shall return kind `triage` with no `ref` and, when words follow `triage`, `text` set to every word after `triage` joined by single spaces.
- [x] **CMD-ARG-022**: `forge_hub.py classify` shall treat a word as an issue reference of the current repository when it is `#<n>` or `<n>`, where `<n>` is a positive integer, or a GitHub issue URL of the form CMD-ARG-006 accepts whose `<owner>` and `<repo>`, each turned into a slug per WS-ID-003, equal the current repository's `<org>` and `<repo>`.
- [x] **CMD-ARG-003**: When `classify` is given `pr` followed by one word, or a single GitHub pull request URL (`https://github.com/<owner>/<repo>/pull/<n>`), `forge_hub.py` shall return kind `pr` with `ref` set to that word or URL.
- [x] **CMD-ARG-004**: When `classify` is given `adopt` followed by one word, `forge_hub.py` shall return kind `adopt` with `branch` set to that word.
- [x] **CMD-ARG-005**: If `classify` is given `pr` or `adopt` as the first word followed by other than exactly one word, then `forge_hub.py` shall return kind `invalid` with a `detail` giving the expected form.
- [x] **CMD-ARG-006**: When `classify` is given a single GitHub issue URL (`https://github.com/<owner>/<repo>/issues/<n>`), `#<n>`, or `<n>`, where `<n>` is a positive integer, `forge_hub.py` shall return kind `issue` with `ref` set to that word.
- [x] **CMD-ARG-007**: When `classify` is given a single word that is a valid workstream slug and names a workstream directory of the current repository's state directory, `forge_hub.py` shall return kind `resume` with `workstream` set to that word.
- [x] **CMD-ARG-008**: When `classify` is given a single word that is a valid workstream slug but names no workstream of the current repository, `forge_hub.py` shall return kind `unknown` with `workstream` set to that word.
- [x] **CMD-ARG-009**: When no other rule matches, `forge_hub.py classify` shall return kind `describe` with `text` set to the words joined by single spaces.
- [x] **CMD-ARG-010**: `forge_hub.py classify` shall apply CMD-ARG-001, CMD-ARG-002, CMD-ARG-011 through CMD-ARG-017, CMD-ARG-018 through CMD-ARG-021, and then CMD-ARG-003 through CMD-ARG-009, in that order, and return the first kind that matches.

## Workstream list

- [x] **CMD-LIST-001**: When `list` runs, `forge_hub.py` shall return the report of the workstream-state `list` (WS-LIST-001) with two fields added to each entry whose `status` is `OK`: `flow`, set to that workstream's `identity.flow`, and `report_url`, set to its `lifecycle.report_url`, or `null` when `lifecycle.report_url` is absent.
- [x] **CMD-LIST-002**: `forge_hub.py list` shall return every entry whose `status` is not `OK`, every field of the workstream-state `list` report, and the order of its entries unchanged.
- [x] **CMD-LIST-003**: `forge_hub.py list` shall change no file.

## Resume brief

- [x] **CMD-BRIEF-001**: When `brief` runs, `forge_hub.py` shall run the workstream-state wake with the given `--workstream`, `--holder-pid`, and `--holder-session`, and when the wake status is not `OK`, return the wake report unchanged.
- [x] **CMD-BRIEF-002**: When the wake status is `OK`, `forge_hub.py brief` shall return `status` `OK`, `lines` holding exactly five strings, and `pending_envelope`.
- [x] **CMD-BRIEF-003**: `forge_hub.py brief` shall make line 1 `Workstream: <org>/<repo>/<workstream> (<flow>, <repo_mode>, mode <mode>)` from `identity`, `identity.flow`, and `config`, using `collab` when `config` has no `mode`.
- [x] **CMD-BRIEF-004**: `forge_hub.py brief` shall make line 2 `Phase: <current_phase> (<last_agent> → <last_status>)`, or `Phase: <current_phase> (nothing run yet)` while `lifecycle.last_agent` is `null`.
- [x] **CMD-BRIEF-005**: While `identity.flow` is neither `idea` nor `triage`, `forge_hub.py brief` shall make line 3 `Progress: <completed count> of <assigned count> scope patterns complete; remaining: <remaining patterns joined by ", ", or none>`, or `Progress: no plan yet` while `scope_manifest.assigned` is empty, followed by `; open blockers: <n>` when `blockers` is not empty.
- [x] **CMD-BRIEF-012**: While `identity.flow` is `idea` or `triage`, `forge_hub.py brief` shall make line 3 `Progress: sent <lifecycle.report_url>` when `lifecycle.report_url` is a non-empty string, or `Progress: nothing sent yet` otherwise, followed by `; open blockers: <n>` when `blockers` is not empty.
- [x] **CMD-BRIEF-006**: `forge_hub.py brief` shall make line 4 `Hub context: ` followed by the first decision of the newest non-historical `hub` memory entry that has a decision, or `none recorded` when there is none.
- [x] **CMD-BRIEF-007**: While `lifecycle.dispatched` is set and `envelopes/<dispatch_id>.json` exists, `forge_hub.py brief` shall make line 5 `Next step: Apply the result <agent> left (<status>)`, using `(unreadable)` when the file is not a JSON object with a `status`, and set `pending_envelope` to `true`.
- [x] **CMD-BRIEF-008**: While CMD-BRIEF-007 does not apply and the phase is `INIT`, `forge_hub.py brief` shall make line 5 `Next step: Start routing (nothing has run yet)`.
- [x] **CMD-BRIEF-009**: While CMD-BRIEF-007 and CMD-BRIEF-008 do not apply, `forge_hub.py brief` shall make line 5 from the router's `--dry-run` decision: `Next step: Waiting for you: <question>` for a pause, `Next step: Stopped: <status>: <detail>` for a stop, and `Next step: <summary>` otherwise.
- [x] **CMD-BRIEF-010**: `forge_hub.py brief` shall set `pending_envelope` to `false` whenever CMD-BRIEF-007 does not apply.
- [x] **CMD-BRIEF-011**: `forge_hub.py brief` shall not change `state.json` other than through the wake.

## Envelope pickup

- [x] **CMD-ENV-001**: When `envelope` runs while `lifecycle.dispatched` is set and `envelopes/<dispatch_id>.json` holds a JSON object, `forge_hub.py` shall write `{"type": "result", "envelope": <that object>}` to `envelopes/<dispatch_id>.event.json` and return `status` `OK` with its absolute path in `event_path`.
- [x] **CMD-ENV-002**: If `envelope` runs while `lifecycle.dispatched` is `null`, then `forge_hub.py` shall return `status` `NO_DISPATCH`.
- [x] **CMD-ENV-003**: If `envelope` runs while `envelopes/<dispatch_id>.json` does not exist, then `forge_hub.py` shall return `status` `ENVELOPE_MISSING` with the expected path.
- [x] **CMD-ENV-004**: If `envelopes/<dispatch_id>.json` does not parse as a JSON object, then `forge_hub.py envelope` shall return `status` `ENVELOPE_UNREADABLE` with the parse error in `detail` and write no event.
- [x] **CMD-ENV-005**: When `envelope` is given `--discard` and `envelopes/<dispatch_id>.json` exists, `forge_hub.py` shall rename it to `<dispatch_id>.rejected-<YYYYMMDDTHHMMSSZ>.json` in the same directory and return `status` `DISCARDED` with the new path.
- [x] **CMD-ENV-006**: If the `--state` file of `envelope`, `answer`, or `mode` is missing or does not parse as a JSON object, then `forge_hub.py` shall return `status` `STATE_INVALID` with a `detail` saying which.
- [x] **CMD-ENV-007**: `forge_hub.py envelope` shall read the envelope from, and write the event to, the `envelopes/` directory beside the `--state` file, creating that directory when it is missing.

## Answer events

- [x] **CMD-ANS-001**: When `answer` runs while `lifecycle.awaiting` is set and CMD-ANS-004 does not apply, `forge_hub.py` shall write `{"type": "user", "awaiting": <lifecycle.awaiting.kind>, "decision": <--decision>}`, plus `option` when `--option` is given and `notes` (the file's text) when `--notes-file` is given and the file holds a character other than whitespace, to `envelopes/answer-<YYYYMMDDTHHMMSSZ>.event.json`, and return `status` `OK` with its absolute path in `event_path`.
- [x] **CMD-ANS-002**: If `answer` runs while `lifecycle.awaiting` is `null`, then `forge_hub.py` shall return `status` `NOT_PAUSED` and write nothing.
- [x] **CMD-ANS-003**: If `answer`'s `--notes-file` cannot be read, then `forge_hub.py` shall exit `2` with a message on stderr and write nothing.
- [x] **CMD-ANS-004**: If `answer` is given a `--notes-file` holding a character other than whitespace and the router's function of ROUTE-NOTE-013 returns a refusal message for the decision and option, then `forge_hub.py` shall return `status` `NOTES_REFUSED` with that message in `detail` and write nothing.
- [x] **CMD-ANS-005**: When `answer` is given notes with a decision or option that is not valid for the pending pause, `forge_hub.py` shall write the event per CMD-ANS-001 and leave the refusal to the router.

## Mode events

- [x] **CMD-MODE-001**: When `mode` runs with `--state PATH --mode MODE`, `forge_hub.py` shall write `{"type": "mode", "mode": MODE}` to `envelopes/mode-<YYYYMMDDTHHMMSSZ>.event.json` beside the `--state` file and return `status` `OK` with its absolute path in `event_path`, leaving the check of the name to the router.

## Kill switch

- [x] **CMD-KILL-001**: When `stop` runs, `forge_hub.py` shall create `.STOP_FORGE` at the root of the main worktree of the repository it runs in, found from git, and return `status` `STOPPED` with its absolute path in `path`.
- [x] **CMD-KILL-002**: When `resume` runs, `forge_hub.py` shall delete `.STOP_FORGE` at the root of every worktree of the repository it runs in and return `status` `CLEARED` with the absolute paths it deleted in `removed`, an empty list when there were none.
- [x] **CMD-KILL-003**: When `stop` runs while `.STOP_FORGE` already exists at the main worktree's root, `forge_hub.py` shall leave the file as it is and return `status` `STOPPED` with its path.
- [x] **CMD-KILL-004**: If `stop` or `resume` runs in a directory that is not inside a git repository, then `forge_hub.py` shall exit `1` with a message on stderr.

## Identity

- [D] **CMD-ID-001**: The Commander shall pass `--holder-pid $CLAUDE_PID --holder-session ${CLAUDE_SESSION_ID}` to every `resolve_state.py`, `next_step.py`, and `forge_hub.py brief` call.
- [D] **CMD-ID-002**: The Commander shall run Forge scripts from `${CLAUDE_SKILL_DIR}/scripts/`.
- [D] **CMD-ID-003**: Before starting or resuming a workstream other than the one it holds in this session, the Commander shall run `resolve_state.py release` for the held workstream.

## Starting a workstream

- [D] **CMD-START-001**: When `/forge` is classified `issue`, `pr`, or `adopt`, the Commander shall run `resolve_state.py new` with `--issue`, `--pr`, or `--branch` and the classified value, and `--worktree-root .claude/worktrees`.
- [D] **CMD-START-002**: When `/forge` is classified `describe`, the Commander shall derive a valid slug of two to five words from the text, other than `list`, `pr`, `adopt`, `stop`, `resume`, `mode`, `drop`, `idea`, and `triage` and not starting with `idea-` or `triage-`, and run `new --name` with it, or ask the user for a name when the text gives nothing to name; it shall also write the whole text, unchanged, to a file in its scratch directory with its file-write tool and pass that file to `new` as `--task-file`.
- [D] **CMD-START-003**: The Commander shall pass `--base` only when the user named a base branch and the workstream is neither `idea` nor `triage`, `--set mode=<mode>` when the classification carries a `mode`, and other `--set` values only for settings the user asked for.
- [D] **CMD-START-010**: When `/forge` is classified `idea`, the Commander shall derive a slug from `text` as CMD-START-002 does for a description, write the whole `text`, unchanged, to a file in its scratch directory with its file-write tool, and run `resolve_state.py new --idea --name <slug> --task-file <file> --worktree-root .claude/worktrees`.
- [D] **CMD-START-011**: When `/forge` is classified `triage` and triage intake (CMD-TRI-*) settles an issue, the Commander shall run `resolve_state.py new --triage <ref> --worktree-root .claude/worktrees`, adding `--task-file` per CMD-TRI-008.
- [D] **CMD-START-004**: When `new` returns `CREATED`, the Commander shall move the session into `worktree_path` with `EnterWorktree` and route with a `start` event.
- [D] **CMD-START-005**: When `new` returns `BASE_CONFIRM_REQUIRED`, the Commander shall ask the user to confirm the base and, on confirmation, run `new` again with `--base-confirmed`.
- [D] **CMD-START-006**: When `new` returns `DUPLICATE` or `STATE_EXISTS`, the Commander shall name the open workstream and offer to resume it, and when the classification carried a `mode`, say that it was not applied and that `/forge mode` switches it.
- [D] **CMD-START-012**: When `new --idea` returns `STATE_EXISTS`, the Commander shall also offer to start the idea under another name the user gives.
- [D] **CMD-START-007**: When `new` returns `BRANCH_CHECKED_OUT`, `BRANCH_EXISTS`, `GH_FAILED`, `FETCH_FAILED`, or `BASE_NOT_FOUND`, the Commander shall report the status and its detail and start nothing.
- [D] **CMD-START-013**: When `new` returns `NO_TRACKER`, the Commander shall say that idea and triage workstreams need a GitHub `origin` to read or file issues and that this repository has none, offer no switch between `idea` and `triage`, and start nothing.
- [D] **CMD-START-014**: When `new` returns `NO_COMMITS`, the Commander shall say that the repository has no commits yet, so there is no code to study, and start nothing.
- [D] **CMD-START-008**: When `/forge` is classified `unknown`, the Commander shall ask whether to start a new workstream with that name or show the list.
- [D] **CMD-START-009**: When `/forge` is classified `invalid`, the Commander shall show the detail and do nothing else.

## Triage intake

- [D] **CMD-TRI-001**: When `/forge` is classified `triage` with no `ref`, the Commander shall start nothing and ask with one `AskUserQuestion` whether to switch to `idea`, give an issue, or cancel.
- [D] **CMD-TRI-002**: When the user chooses to switch to `idea`, the Commander shall take the classification's `text` as the idea's text, asking the user for it when there is none, and start per CMD-START-010 with no further triage intake.
- [D] **CMD-TRI-003**: If the user's answer to the question for the idea's text is empty or only whitespace, then the Commander shall start nothing.
- [D] **CMD-TRI-004**: When the user chooses to give an issue, the Commander shall run `forge_hub.py classify triage` followed by the words of the user's answer, and take the result's `ref` as the issue when it has one.
- [D] **CMD-TRI-005**: If the classification of the user's answer per CMD-TRI-004 has no `ref`, then the Commander shall say that the answer is not an issue of this repository and ask the three-way question of CMD-TRI-001 again.
- [D] **CMD-TRI-006**: When the user chooses to cancel, the Commander shall start nothing.
- [D] **CMD-TRI-007**: When the triage's issue is settled and the notes are empty or only whitespace, the Commander shall ask once whether the user has anything to add, such as what they want from the issue, a log, or reference docs by path or link, and accept an empty answer.
- [D] **CMD-TRI-008**: When the notes hold a character other than whitespace, the Commander shall write them, unchanged, to a file in its scratch directory with its file-write tool and pass it to `new --triage` as `--task-file`, giving a reference doc as the path or link the user gave and never as a copy of the doc; with notes that are empty or only whitespace it shall pass no `--task-file`.
- [D] **CMD-TRI-009**: The Commander shall take as the triage's notes the command line's `text`, any `text` of the answer that settled the issue per CMD-TRI-004, and any answer to CMD-TRI-007, in that order, joined by newlines and leaving out each that is absent or empty.
- [D] **CMD-TRI-010**: While `/forge` is classified `triage` with a `ref` and a `text`, the Commander shall run `new --triage` without asking the user anything.

## Resuming

- [D] **CMD-RESUME-001**: When `/forge` is classified `current` or `resume`, the Commander shall run `forge_hub.py brief`, with `--workstream` for `resume`.
- [D] **CMD-RESUME-002**: When `brief` returns `OK`, the Commander shall show the five lines and ask whether to continue before routing.
- [D] **CMD-RESUME-003**: When the user continues, the Commander shall route once with the event from `forge_hub.py envelope` when `pending_envelope` is `true`, with a `start` event when the phase is `INIT`, and with no event otherwise, then enter the routing loop.
- [D] **CMD-RESUME-004**: When the user declines to continue, the Commander shall write a `hub` memory entry recording where the workstream stands and run `resolve_state.py release`.
- [D] **CMD-RESUME-005**: When `brief` returns `ELSEWHERE`, the Commander shall move the session into the reported worktree with `EnterWorktree` and run `brief` again.
- [D] **CMD-RESUME-006**: When `brief` returns `LOCKED`, the Commander shall show the holder and, only on the user's confirmation, run `resolve_state.py wake --steal` and then `brief` again.
- [D] **CMD-RESUME-007**: When `brief` returns `LIST` or `NO_STATE`, or `/forge` is classified `list`, the Commander shall show the repository's workstreams from `forge_hub.py list` with name, flow, phase, last status, last update, lock holder and liveness, and branch, and for an idea or triage workstream its `report_url` when it is not `null`, and ask which to resume; for `NO_STATE` it shall also mention `/forge adopt <branch>`.
- [D] **CMD-RESUME-008**: When `brief` returns `IDENTITY_MISMATCH`, `STATE_INVALID`, or `DRIFT_UNKNOWN`, the Commander shall report the status and its detail and stop.

## Routing loop

- [D] **CMD-LOOP-001**: While routing, the Commander shall call `next_step.py` with at most one event and act on each decision until a decision ends the loop.
- [D] **CMD-LOOP-002**: When the router stops with `KILL_SWITCH`, the Commander shall name the files in its `detail`, say that `/forge resume` clears them, and end the loop.
- [D] **CMD-LOOP-003**: When the router returns `dispatch`, the Commander shall start the subagent named by `invoke.dispatch_as` with a prompt giving only the `dispatch_id`, the `state_path`, and the envelope path `<state dir>/envelopes/<dispatch_id>.json`.
- [D] **CMD-LOOP-004**: When a dispatched subagent returns, the Commander shall run `forge_hub.py envelope` and route with `--event <event_path>` on `OK`, or with no event on `NO_DISPATCH`.
- [D] **CMD-LOOP-005**: When `envelope` returns `ENVELOPE_MISSING`, the Commander shall tell the user and, on retry, route with no event.
- [D] **CMD-LOOP-006**: When `envelope` returns `ENVELOPE_UNREADABLE` or the router stops with `ENVELOPE_INVALID`, the Commander shall show the reason and, on retry, run `forge_hub.py envelope --discard` and route with no event.
- [D] **CMD-LOOP-009**: When the router stops with `GUARD_INACTIVE`, the Commander shall show the `detail`, ask the user to fix the cause, and, on retry, run `forge_hub.py envelope --discard` and route with no event.
- [D] **CMD-LOOP-007**: When the router returns `stop`, the Commander shall report the status and detail and end the loop.
- [D] **CMD-LOOP-008**: When the router returns `done`, or `close` without `promote`, the Commander shall close the workstream per CMD-CLOSE-001.
- [D] **CMD-LOOP-011**: When the router returns `close` with `promote`, the Commander shall promote the workstream per CMD-PROM-001.
- [D] **CMD-LOOP-010**: When the router returns `mode_set` and CMD-SW-003 does not apply, the Commander shall report the new mode and then, when a subagent it started has not returned, wait for it and pick up its envelope per CMD-LOOP-004; otherwise it shall route with a `start` event when the phase is `INIT` and with no event in any other phase.
- [D] **CMD-LOOP-009**: The Commander shall not write `state.json`, push, or commit other than the `dirty_tree` checkpoint.

## Stop, resume, and mode

- [D] **CMD-STOP-001**: When `/forge` is classified `stop`, the Commander shall run `forge_hub.py stop` and tell the user the path of the file it created.
- [D] **CMD-STOP-002**: When `/forge` is classified `continue`, the Commander shall run `forge_hub.py resume` and then resume as for `current`.
- [D] **CMD-SW-001**: When `/forge` is classified `mode` while the Commander drives no workstream in this session, it shall first run `forge_hub.py brief` as for `current`, and when `brief` does not return `OK` act on its status per CMD-RESUME-005 through CMD-RESUME-008 and switch nothing.
- [D] **CMD-SW-002**: When `/forge` is classified `mode` and the Commander holds the workstream's lock, it shall run `forge_hub.py mode` with the classified mode and route with the returned event.
- [D] **CMD-SW-003**: When the Commander ran `brief` per CMD-SW-001, which takes the workstream's lock through the wake, and the router returns `mode_set`, it shall report the new mode, show the five lines, and ask whether to continue, per CMD-RESUME-003 and CMD-RESUME-004.
- [D] **CMD-SW-004**: When routing a `mode` event returns `stop` with `KILL_SWITCH`, the Commander shall tell the user the mode was not switched and to run `/forge resume` first.

## Dropping a workstream

- [D] **CMD-DROP-001**: When `/forge` is classified `drop`, the Commander shall ask the user to confirm dropping that workstream, showing its phase from `resolve_state.py list` and the reason, and do nothing else on no.
- [D] **CMD-DROP-002**: When the user confirms a drop, the Commander shall release any other workstream it holds per CMD-ID-003 and run `resolve_state.py wake --workstream <slug>`, moving into the reported worktree and waking again on `ELSEWHERE`, and running `wake --steal` on `LOCKED` only on the user's confirmation.
- [D] **CMD-DROP-006**: When the wake for a drop returns a status other than `OK` and `ELSEWHERE`, or `LOCKED` that the user does not confirm stealing, the Commander shall report the status and drop nothing.
- [D] **CMD-DROP-003**: When the Commander holds the lock of the workstream being dropped, it shall write the reason to a file in its scratch directory with its file-write tool and close per CMD-CLOSE-001 with `--reason-file` and that file added.
- [D] **CMD-DROP-004**: When `close` returns `WORKTREE_DIRTY` during a drop, the Commander shall report git's message and tell the user to clean the worktree and run `/forge drop` again.
- [D] **CMD-DROP-005**: When the wake for a drop returns `STATE_INVALID`, the Commander shall report the workstream's state directory for the user to move by hand and close nothing.

## Pauses

- [D] **CMD-PAUSE-001**: When the router pauses with `plan_approval`, `council_signoff`, `findings_signoff`, `human_code_approval`, `publish_approval`, `report_approval`, `promotion`, `ci_none`, `agent_error`, `dirty_tree`, or `attempt_limit`, the Commander shall ask the user with `AskUserQuestion` and route the answer.
- [D] **CMD-PAUSE-002**: When the router pauses with `edit_window` or `manual_merge`, the Commander shall show the question and what the user should do, and end its turn without asking.
- [D] **CMD-PAUSE-003**: When routing an answer returns a pause of the same kind, other than a `publish_approval` whose payload has `refused`, the Commander shall show the router's question and end its turn.
- [D] **CMD-PAUSE-004**: The Commander shall route every answer as the event written by `forge_hub.py answer`, writing any notes to a file with the file-write tool and passing it as `--notes-file`.
- [D] **CMD-PAUSE-005**: When presenting `publish_approval`, the Commander shall, unless CMD-PAUSE-010 applies, offer approve and push, approve and merge, and hold, sending `approve` with `option` `push` or `merge` for the first two.
- [D] **CMD-PAUSE-010**: When presenting a `publish_approval` whose payload has `no_origin`, the Commander shall offer two choices, approve and merge, and hold, and not approve and push.
- [D] **CMD-PAUSE-011**: When the router pauses `publish_approval` with `refused` in the payload, the Commander shall show the router's question, which carries the refusal reason, and ask the user per CMD-PAUSE-005 and CMD-PAUSE-010 instead of ending its turn.
- [D] **CMD-PAUSE-006**: When presenting `council_signoff`, the Commander shall show the ruling's decision matrix and send `approve` with the chosen option's label, asking for notes on `reject`.
- [D] **CMD-PAUSE-012**: When presenting `council_signoff` in an idea or triage workstream, the Commander shall offer `leave_open` as a third choice and, on `leave_open`, ask for optional notes and pass the user's text, unchanged, as `--notes-file` when the user gives any.
- [D] **CMD-PAUSE-017**: When presenting a `plan_approval` whose payload has `shape` `true`, the Commander shall show `shape.md` from the pause's `context_refs` with the payload's `spec_needed` and `spec_reason`, and offer three choices: approve the call, sending `approve` with `option` `spec` when `spec_needed` is `true` and `skip` when it is `false`; approve with the call reversed, sending `approve` with the other `option`; and `revise`.
- [D] **CMD-PAUSE-018**: When presenting a `plan_approval` whose payload has `shape` `true` and a `skip_refused` that is not `null`, the Commander shall show that reason and offer only two of the choices of CMD-PAUSE-017: `approve` with `option` `spec`, and `revise`.
- [D] **CMD-PAUSE-007**: When the user answers `revise` to `plan_approval` or `report_approval`, `replan` to `report_approval`, or `reject` to `human_code_approval` or `council_signoff`, the Commander shall ask for notes before routing the answer.
- [D] **CMD-PAUSE-019**: When the user asks an agent for something along with an answer at any pause, the Commander shall pass the request, in the user's own words, as that answer's notes, at an `edit_window` taking as notes everything the message asks for beyond saying the work is done.
- [D] **CMD-PAUSE-020**: When `forge_hub.py answer` returns `NOTES_REFUSED`, the Commander shall show the `detail` and ask the pause's question again, and send the answer without the notes only when the user says so.
- [D] **CMD-PAUSE-021**: When the user asks an agent for something while no pending pause can carry it, the Commander shall say that the request has not been passed on and give it as notes with the next answer that can carry it.
- [D] **CMD-PAUSE-022**: When presenting `agent_error`, the Commander shall show the router's question whole and offer three choices: retry, sending `retry` without notes; retry with notes, asking for the notes and sending `retry` with them; and leave it.
- [D] **CMD-PAUSE-023**: When the user chooses to leave an `agent_error` pause, the Commander shall route nothing, say that `/forge` shows the pause again, and end the loop.
- [D] **CMD-PAUSE-013**: When presenting `report_approval`, the Commander shall show the drafted text from the `report` of the envelope in the pause's `context_refs` whole: `title` and `body` for an issue, the target `issue` and `body` for a comment, and the pull request or review fields otherwise.
- [D] **CMD-PAUSE-014**: When presenting `report_approval` in an idea or triage workstream, the Commander shall offer `approve` (send the draft), `revise` (the reporter rewords the draft), and `replan` (the planner reworks the proposal, then a new draft follows).
- [D] **CMD-PAUSE-015**: When presenting `promotion`, the Commander shall show the pause's question, which names `lifecycle.report_url`, as the issue filed or the comment posted and offer `promote` (close the study and start a build workstream for the issue with the proposal as its task) and `close`.
- [D] **CMD-PAUSE-016**: When presenting `dirty_tree` in an idea or triage workstream, the Commander shall offer `stash` as the only choice.
- [D] **CMD-PAUSE-008**: When the user answers `dirty_tree` with `checkpoint`, the Commander shall commit every change as `wip(user): partial implementation` with no Forge trailers; with `stash`, it shall stash per CMD-STASH-001; and when the git command fails, it shall report git's message and ask again without routing.

## Stashing

- [D] **CMD-STASH-001**: When stashing for a `dirty_tree` answer, the Commander shall run `git stash push -u -m "forge:<workstream>"` in the workstream worktree.
- [D] **CMD-STASH-002**: After CMD-STASH-001 succeeds, the Commander shall run `git stash list --format='%H %gs'`, take the first entry whose subject ends in `: forge:<workstream>`, report that entry's SHA, and say that `git stash apply <sha>` restores it.
- [D] **CMD-STASH-003**: The Commander shall not run `git stash pop`, `git stash apply`, or `git stash drop`.
- [D] **CMD-PAUSE-009**: When the user answers `dirty_tree` and `git status --porcelain` in the workstream worktree prints nothing, the Commander shall route the answer without running `git commit` or `git stash`.

## Close

- [D] **CMD-CLOSE-001**: When closing a workstream, the Commander shall ask whether to remove the worktree, leave the worktree with `ExitWorktree` keeping it, and run `resolve_state.py close --workstream <slug>`, adding `--remove-worktree` only when the user said yes.
- [D] **CMD-CLOSE-002**: When `close` returns `WORKTREE_DIRTY`, the Commander shall report git's message and tell the user that `/forge <workstream>` retries the close.

## Promotion

- [D] **CMD-PROM-001**: When promoting a workstream, the Commander shall ask whether to remove the study's worktree, leave the worktree with `ExitWorktree` keeping it, and run `resolve_state.py promote --workstream <slug> --worktree-root .claude/worktrees`, adding `--remove-worktree` only when the user said yes.
- [D] **CMD-PROM-002**: When `promote` returns `PROMOTED`, the Commander shall say which build workstream started, move the session into its `worktree_path` with `EnterWorktree`, and route it with a `start` event.
- [D] **CMD-PROM-003**: When `promote` returns `WORKTREE_DIRTY` without `workstream`, the Commander shall report the uncommitted paths and tell the user that `/forge <workstream>` retries the promotion.
- [D] **CMD-PROM-004**: When `promote` returns `LOCKED`, the Commander shall show the holder of the build workstream and say that the study stays open.
- [D] **CMD-PROM-005**: When `promote` returns `PROMOTE_NOT_REQUESTED`, or `NOT_HOLDER` or `STATE_INVALID` without `workstream`, the Commander shall report the status and its detail and end the loop.
- [D] **CMD-PROM-006**: When `promote` returns `DUPLICATE`, `STATE_EXISTS`, `BRANCH_EXISTS`, `BRANCH_CHECKED_OUT`, `GH_FAILED`, `FETCH_FAILED`, or `BASE_NOT_FOUND`, the Commander shall report it as CMD-START-006 and CMD-START-007 do for starting, without CMD-START-006's remark about a `mode`, and say that the study stays open and that `/forge <workstream>` retries the promotion.
- [D] **CMD-PROM-008**: If `promote` exits with a usage error, then the Commander shall report its message, say that the study stays open, and end the loop.
- [D] **CMD-PROM-007**: When `promote` returns `WORKTREE_DIRTY`, `NOT_HOLDER`, or `STATE_INVALID` with `workstream`, the Commander shall report git's message, run `resolve_state.py release` for the build workstream that status names, and say that `/forge <study>` finishes the promotion.

## Hub memory

- [D] **CMD-MEM-001**: When resuming a workstream, the Commander shall load `hub` and `shared` memory with `forge_memory.py load --agent hub`.
- [D] **CMD-MEM-002**: After routing a user answer that carried notes, rejected a ruling, or held a publish, the Commander shall write a `hub` entry anchored to `HEAD` after the answer was applied, with `stage` set to the phase the router returned.
- [D] **CMD-MEM-003**: When the user tells the Commander to stop mid-workstream, the Commander shall write a `hub` entry recording where the workstream stands.
- [D] **CMD-MEM-004**: After the user approves a council ruling, or states an invariant every agent must respect, the Commander shall write a `shared` entry recording it.
- [D] **CMD-MEM-005**: The Commander shall never write a request for work by an agent to `shared` memory.
