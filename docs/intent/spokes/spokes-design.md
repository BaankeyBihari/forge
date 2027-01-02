---
parent: high-level-design
prefix: SPOKE
---

# Spokes

## Context and Design Philosophy

A spoke is a Claude Code subagent with one role. The Hub starts it with a dispatch ID and the path of `state.json`; the spoke does its work inside its write boundary and leaves a result envelope; the router decides what happens next. Spokes never talk to the user, to each other, or to the router directly.

Every spoke shares one contract — how a dispatch starts, how work is committed, how the result is reported — and that contract is the same whichever role runs it. What differs between spokes is the judgment they apply and the statuses they may return. This node holds the shared contract and the parts of every spoke that are alike; each child leaf holds one role.

Two tenets shape every spoke:

- **Scripts over prompts.** Every value a script can compute — the dispatch ID, `HEAD`, the files touched, commit trailers, structural spec coverage, the publish gate — is computed by `forge_spoke.py`, `lid_check.py`, or `verify_gate.py`. The spoke writes only its judgment.
- **Stop over guess.** A spoke that cannot do its job returns `ERROR`; a spoke that finds the plan, a test, or human-authored code in its way returns the escalation status for that case. It never works around a boundary.

## Children

| Leaf | Prefix | Owns |
|---|---|---|
| `protocol/` | `SPOKE-PROTO` | `forge_spoke.py` and the shared `forge-spoke` skill: reading the invocation, committing with trailers, running tests, finishing the envelope, scope facts, writing a draft to files, comparing what was sent with it |
| `planner/` | `SPOKE-PLAN` | `forge-planner`: shaping and the spec call; a proposal in idea and triage workstreams |
| `spec-writer/` | `SPOKE-SPEC` | `forge-spec-writer`: LID stages 1–4 or a `PLAN.md`, and spec repairs |
| `qa/` | `SPOKE-QA` | `forge-qa`: test skeletons, full tests, test repairs |
| `dev/` | `SPOKE-DEV` | `forge-dev`: stubs, implementation, production repairs |
| `verifier/` | `SPOKE-VER` | `forge-verifier` and `lid_check.py`: mechanical checks and the scope delta |
| `reviewer/` | `SPOKE-REV` | `forge-reviewer`: internal review and external pull request review |
| `scout/` | `SPOKE-SCOUT` | `forge-scout`: issue, related-work, and pull request recon, CI watching |
| `publisher/` | `SPOKE-PUB` | `forge-publisher`: push, or confirm a merge is possible |
| `reporter/` | `SPOKE-REP` | `forge-reporter`: pull request text, review submissions, new issues, and issue comments |
| `council/` | `SPOKE-COUNCIL` | `forge-council` and its six personas |

## A Dispatch, End to End

1. The Hub starts `forge-<role>` with the dispatch ID, `state_path`, and the envelope path (Commander design, *Dispatch*).
2. The spoke runs `forge_spoke.py invocation`, which checks that the dispatch ID is still outstanding, writes the notes and the user's requests to files, and prints the invocation with the paths of those files and the parts of `state.json` a spoke uses. Spokes read state only this way and never write it.
3. It loads its memory with `forge_memory.py load` (forge-memory design).
4. It reads every notes file and every file in `context_refs` whole, with its file-read tool (*Text that arrives shortened*), works on `assigned_scope` and on the user's requests that fall to it (*The user's requests*), and, if it commits, commits only with `forge_spoke.py commit`.
5. If it has a memory partition, it saves at most one memory entry.
6. It writes the judgment part of its result envelope to `envelopes/<dispatch_id>.json` with its file-write tool, then runs `forge_spoke.py finish`, which fills in the computed fields and checks the result. It fixes what `finish` reports and runs it again until it passes.
7. It ends its turn with a one-paragraph reply for the Hub. The reply carries no data the router needs.

## What Every Spoke Shares

### Boundaries

The guard (guard design) confines every spoke's file writes and shell commands; agent profile tool lists narrow them further. Write boundaries come from the gates design's path classes: `forge-spec-writer` writes plan paths, `forge-qa` test paths, `forge-dev` production paths, and nobody else writes the repository. In idea and triage workstreams nobody writes the repository. The planner writes no repository path in any workstream: it writes `shape.md` in the workstream's state directory in a build workstream, and `proposal.md` there in an idea or triage workstream. Every spoke may write its envelope file and the session scratchpad, and each spoke that has a memory partition (forge-memory design) may write that partition; the scout also writes the workstream's `scout/` directory and the council its `council/` directory.

### Human-authored code

Before changing an existing file, `forge-qa` and `forge-dev` run `verify_gate.py human-lines --agent <self>` on it. When the change needs protected human-authored lines, the spoke does not make it: it commits any valid progress, runs `human-lines` again at that `HEAD`, and returns `HUMAN_CODE_CHANGE_REQUESTED` with the paths and line ranges as they stand at its own final `HEAD`, which is the `head_sha` the approval is recorded against. After the user approves, the same phase is dispatched again with the approval ID in `notes`, and `human-lines` no longer reports the approved lines. After the user rejects, the phase is dispatched again with the user's notes; when the work cannot be done without those lines, the spoke returns `ERROR` saying so, and the workstream pauses for the user.

The spec writer needs no such check: its commits are exempt from the human-code rule (gates design). The planner commits nothing.

### Text that arrives shortened

A proxy between Claude Code and the model can drop words from long command output or put a marker in place of it, while the result of the file-read tool arrives whole by default (HLD, *Text travels in files*). Every spoke has that tool (`Read` in Claude Code), so it is the first way to read a text the work relies on, not a fallback:

- **Files.** A spoke opens every notes file, request, finding, draft, and file in `context_refs` with the file-read tool, never with `cat` or another shell command. It reads a long file in successive line ranges to its end. Where `context_refs` names a directory, it opens each file in it.
- **Command output.** Long output the work relies on, such as an issue, a commit log, or a diff, goes to a file in the session scratchpad with `>`, without being printed, and the spoke opens that file with the file-read tool. Short results (a status, a SHA, the JSON a script prints) are read as printed.

When a text still arrives shortened (words dropped, or a marker in place of text), the spoke reads it again with the file-read tool in smaller line ranges, before it drafts, changes, commits, or sends anything. Output that was printed first goes to a file, by running the command again when that changes nothing. When the text is still shortened, the spoke returns `ERROR` naming it.

A spoke that finds only after doing work from a text that the text was shortened reads it in full, compares it with that work, committed or not, corrects what is wrong, and only then writes its envelope.

The `summary` reports the work and says nothing about how a text was read: not that it was shortened, retrieved, or read whole. Nobody needs that sentence, and a spoke that does not write it cannot write it falsely. An `ERROR` returned because a text stayed shortened does name that text, in its `escalation.details` and optionally its `summary`; neither its `escalation.details` nor the reply to the Hub claims a read that did not happen. All of this is instruction: no script can check what an agent read.

### The user's requests

`invoke.user_notes` lists, as one file per request, what the user asked for with an approval or at an edit pause (router design, *Notes with an Answer*). Every dispatch carries the whole list, because only the agents can tell whom each request is for. In every mode but `repair`, whose work is exactly its `notes`, a spoke:

- carries out each request that names its role, or that its role and mode are the ones to do, within its write boundary, even when the request lies outside `assigned_scope`;
- leaves a request that is another role's, or a later mode's, to that dispatch;
- follows the later entry where two conflict;
- treats a request as settled, and leaves it undone, when an approved council ruling set it aside (council design, *The ruling*), unless the user asked for it again in a later entry;
- says in its `summary`, for each request that falls to it, that it is done, or that it is not and why.

A request gives no right to cross a boundary: one that needs human-authored lines or another role's files goes through the same escalation as any other work. The summary line is for the user and no script reads it. Whether a request was met is the verifier's judgment (verifier design, *The user's requests*).

### Test commands

A spoke that runs tests uses `config.test_command` when it is set. Otherwise it determines the command from the repository (its build files, CI configuration, and README) and records it in its memory partition as a tooling quirk, so later dispatches reuse it. When it cannot determine a command that runs, it returns `ERROR`. A spoke removes files its test runs leave untracked in the worktree (caches, reports) unless the repository ignores them, because an untracked file makes the tree dirty.

### Running tests

A spoke runs tests only with `forge_spoke.py run-tests` (protocol design), whichever role it has and however small the run. The script starts the command, records its exit status, waits, and stops a run that reaches 10 minutes; the skill describes none of these as steps to do by hand.

- The command is given plain: no pipe, no `;` or `||` after it, no `&`. Each of these replaces the tests' exit status.
- While the result is `RUNNING`, the spoke runs the printed `next` command, until the result is final. After `ALREADY_RUNNING`, the result belongs to the `command` shown; when that is not the command the spoke gave, it starts its own once that run has ended.
- Each call is made in the foreground with the longest timeout the shell call allows (for example, 600000 ms in Claude Code). Nothing is run in the background, and the spoke does not sleep or poll in any other way.
- A spoke says nothing about whether tests pass unless it saw the command's exit status in this dispatch. Only `EXITED` carries one.

A run stopped at the limit (`TIMED_OUT`) has no verdict:

| The run | The spoke |
|---|---|
| The one its mode defines as the whole suite | Returns `ERROR` asking the user for a narrower `config.test_command` |
| Tests in scope | May run a narrower command, and names in its `summary` the tests it did not run |
| Either, with `processes_gone` `false` | Returns `ERROR` naming the log: the old run may still change the worktree |

A suite is never split into parts to fit the limit: the parts' results are not the suite's. `LOST` also returns `ERROR` naming the log, because the tests may still be going with nothing left to stop them.

No Forge command changes `config.test_command` during a workstream, so after the `ERROR` the user edits it in `state.json` by hand and then answers `retry`.

### Statuses

Each leaf lists the statuses its role returns. Every spoke may also return `ERROR` with `escalation.details` when it cannot do its job at all. The router pauses on it and shows the user the details, so they say what went wrong and, when only the user can settle it, what the user has to choose or do.

### A retry after an error

When the user answers `retry`, the same role and mode is dispatched again with the failed dispatch's `notes`, which may now end with the user's own text (router design, *Repeated Dispatches*). Whatever its role and mode, the spoke applies that text beyond the notes before it, and holds to it where the two conflict. The text gives no right to cross a write boundary, to change protected human-authored lines, or to report as passed a check that failed. Commits the failed dispatch made are in the branch, and the spoke builds on them.

## Agent Profiles

Each spoke has a Claude Code agent profile, `claude/agents/forge-<role>.md`:

| Agent | Model | Tools | Preloaded skills |
|---|---|---|---|
| `forge-planner` | `opus` | Read, Grep, Glob, Bash, Write, Edit | `forge-spoke`, `forge-memory`, `forge-planner` |
| `forge-spec-writer` | `opus` | Read, Grep, Glob, Bash, Write, Edit | `forge-spoke`, `forge-memory`, `forge-spec-writer`, `linked-intent-dev` |
| `forge-qa` | `sonnet` | Read, Grep, Glob, Bash, Write, Edit | `forge-spoke`, `forge-memory`, `forge-qa` |
| `forge-dev` | `sonnet` | Read, Grep, Glob, Bash, Write, Edit | `forge-spoke`, `forge-memory`, `forge-dev` |
| `forge-verifier` | `sonnet` | Read, Grep, Glob, Bash, Write | `forge-spoke`, `forge-memory`, `forge-verifier` |
| `forge-reviewer` | `opus` | Read, Grep, Glob, Bash, Write | `forge-spoke`, `forge-memory`, `forge-reviewer` |
| `forge-scout` | `haiku` | Read, Grep, Glob, Bash, Write | `forge-spoke`, `forge-memory`, `forge-scout`, `forge-github-gh` |
| `forge-publisher` | `haiku` | Read, Bash, Write | `forge-spoke`, `forge-memory`, `forge-publisher` |
| `forge-reporter` | `haiku` | Read, Grep, Glob, Bash, Write | `forge-spoke`, `forge-memory`, `forge-reporter`, `forge-github-gh` |
| `forge-council` | `sonnet` | Read, Grep, Glob, Bash, Write, Agent | `forge-spoke`, `forge-memory`, `forge-council` |
| `forge-council-<persona>` | `opus` | Read, Grep, Glob | `forge-council` persona text for that persona |

The profile's body is short: "You are `forge-<role>`. Follow the `forge-spoke` skill for the dispatch you receive." The role's procedure lives in its skill under `reference/skills/forge-<role>/`, so another CLI can reuse it.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Shared contract location | One `protocol` leaf owning `forge_spoke.py` and a `forge-spoke` skill preloaded into every spoke | Repeat the procedure in each spoke skill; a `PROTOCOL.md` reference file | One copy of the procedure cannot drift between roles. A skill is preloaded by the agent profile; a reference file has to be found and read on every dispatch. |
| Spoke tree shape | A sub-HLD over one leaf per role plus council | One LLD for all spokes; leaves grouped by kind (builders, auditors, outbound) | Each role has its own statuses, boundary, and failure cases; a grouped leaf mixes them. The shared contract is real intent, so the parent carries it. |
| Read-only spokes get the Write tool | Yes, confined by the guard | No Write tool for verifier, reviewer, scout, publisher, reporter | They must write their envelope file and memory entry; the guard already limits writes to exactly those places. |
| Models | `opus` for shaping, spec writing, review, and council personas; `sonnet` for building, verifying, and the council orchestrator; `haiku` for scout, publisher, reporter | One model for all; per-workstream model config | Matches the reasoning each role needs to its cost; aliases track current models (HLD). A config knob is added when a user needs one. |
| Test command | `config.test_command`, else discovered and remembered | Always discovered; always configured | Most repositories reveal their test command; a fixed value overrides discovery when it guesses wrong. |
| A suite that takes more than 10 minutes | `ERROR`, asking for a narrower `config.test_command` | Split the suite into parts; run without a limit | Parts can pass where the whole fails, and a run without a limit never returns when a test hangs. The cost is that a narrower command proves less at `VERIFY_FINAL`, which the user decides. |
| Claude Code's 600000 ms in the shared skill | Named as an example | Neutral wording only, with the value in the Claude agent profiles | An agent acts on a number more surely than on "the longest allowed", and three profiles can drift apart. It is an accepted exception to the HLD's rule that `reference/` holds no Claude-specific content. |
| How a spoke reads text it relies on | The file-read tool, with long command output saved to a file first | Any command, then fetch the full text when it arrives shortened; a proxy's own retrieval tool in the profiles; a script that prints a file in small parts | The file-read tool is in every profile and its result arrives whole by default. An agent can miss that a text was shortened, a retrieval tool ties Forge to one proxy, and a script's output is shell output that can be shortened too. |
| Claims about reading | None in the `summary` | A ban on false claims only; `finish` checking the transcript, or the words of the `summary` | Agents have broken a ban on false claims while trying to account for a read. A transcript does not show what reached the agent, and matching words is guesswork. |
| Where the rule for a retry's notes is | Once, in the shared contract | In each role's skill | Any role in any mode can fail, and the rule is the same for all of them. |
| Which spoke acts on a request | Each spoke judges it from the text, its role, and its mode, and reports what it did | The router or the Hub addresses each request to a role; a required envelope field per request | Free text rarely names a role, and an address chosen wrongly hides the request from the agent it is for. A field shows only that a line was written, not that the request was met, which the verifier checks from the repository. |

## Open Questions & Future Decisions

### Resolved
1. ✅ A subagent's preloaded skill finds `scripts/` beside its own `SKILL.md`: Claude Code shows the skill's base directory when it preloads the skill, and spokes run `forge_spoke.py` from there by absolute path, for project skills and for plugin skills alike (sandbox runs 1 to 4, second sandbox probe).

### Deferred
1. Bootstrapping LID in a repository that has none is not part of Forge; the user does it with their own tools before starting a workstream.

## References

- `docs/high-level-design.md` — *Hub and spokes*, *Human-authored code*, tenets.
- Router design (`docs/intent/router/`) — phases, modes, statuses, invocation and result envelopes.
- Gates design (`docs/intent/gates/`) — path classes, trailers, human-line query, publish check.
- Guard design (`docs/intent/guard/`) — write and command rules every spoke runs under.
- Forge memory design (`docs/intent/forge-memory/`) — loading and saving at each dispatch.
- Commander design (`docs/intent/commander/`) — how the Hub dispatches and picks up envelopes.
