# High-Level Design: Forge

## Problem

A single coding-agent session that plans, tests, implements, reviews, and publishes a change carries every role's context at once. It loses track of which stage it is in, edits tests to make code pass, overwrites code the developer wrote by hand, pushes work that no independent check has passed, and forgets everything when the session ends. Each failure is cheap to cause and expensive to notice.

Developers who want agent help across a whole change — from ticket to merged branch — need the roles kept apart, the transitions checked by something other than the agent's own judgment, their own edits respected, and the ability to stop and resume a change days later.

## Approach

Forge is a hub-and-spoke orchestration system for Claude Code.

### Hub and spokes

The **Hub** is the `/forge` skill (the Commander) running in the user's main Claude Code session. It is the only component that talks to the user. It dispatches **spokes** — Claude Code subagents, each with one role and a fixed write boundary — and receives a structured **result envelope** from each. Spokes never talk to each other.

| Spoke | Role | Writes |
|---|---|---|
| `forge-planner` | Shaping the task into a short plan and deciding whether it needs spec work; in idea and triage workstreams, a proposal | Nothing in the repo; `shape.md` in workstream state, or in idea and triage workstreams `proposal.md` |
| `forge-spec-writer` | Spec work, when the shaping calls for it: design and specs (LID stages 1–4), or a `PLAN.md` for non-LID repos | `docs/**`, `PLAN.md` |
| `forge-qa` | Tests (skeletons, full tests, contract repairs) | Test paths; spec markers, set by script |
| `forge-dev` | Production code (stubs, full implementation) | Production paths; spec markers, set by script; never tests |
| `forge-verifier` | Mechanical gate: trailers, boundaries, test run, arrow audit, scope delta; and whether the user's requests were carried out | Nothing in the repo |
| `forge-reviewer` | Qualitative review, internal or of an external PR | Nothing in the repo |
| `forge-scout` | Read-only recon through the tracker: issues and related issues, PR diffs and threads, CI checks and logs | Its own cache in workstream state |
| `forge-publisher` | Push the branch, or confirm a local merge into `main` is possible and hand it to the user, behind the publish gate | Remote branch (push only) |
| `forge-reporter` | PR creation and updates, PR review submission, filing issues and posting issue comments | External APIs |

The **Council** (`forge-council`) is a read-only spoke the Hub dispatches only when another spoke escalates a blocker. It fans out to two or three persona subagents (`forge-council-pm`, `-architect`, `-sec-ops`, `-debugger`, `-senior-dev`, `-critic`), and returns one draft decision matrix. The Hub presents it to the user, records the approved ruling, and routes the resulting work.

### Scripts own the deterministic work

Everything that can be decided mechanically is decided by a Python script (standard library only), not by a prompt:

- **`resolve_state.py`** — derives the workstream identity (`<org>/<repo>/<workstream>`) from git, manages the workstream lock, detects drift between the recorded HEAD and the actual HEAD, marks memory anchored to rolled-back commits as stale, and lists the repo's open workstreams.
- **`next_step.py`** — the router. Given the workstream state and a spoke's result envelope, it returns the next phase, the agent and mode to dispatch, whether to pause for the user, and the updated state. It is the only writer of routing state.
- **`verify_gate.py`** — checks commit trailers and write boundaries over a commit range, checks that no agent commit modified human-authored lines without a recorded approval, and evaluates the publish gate.
- **`guard_core.py`** — the per-tool-call guard logic: kill switch, duplicate-call circuit breaker, background shell calls, read-only roles, path boundaries.
- **`forge_memory.py`** — loads an agent's episodic memory, marking notes anchored to commits the branch no longer contains.
- **`forge_hub.py`** — the Commander's mechanical steps: classifying the `/forge` argument, composing the resume brief, and picking up result envelopes and user answers as router events.
- **`forge_spoke.py`** — the spokes' mechanical steps: reading the invocation, committing with Forge trailers written from state, running the tests and waiting for their result, completing and checking the result envelope, reporting scope facts, writing the approved draft to the files that are sent, and comparing what was sent with that draft.
- **`lid_check.py`** — structural LID checks for the verifier: every workstream spec has a test and a code tag, and every `@spec` annotation names a real spec.

The Hub prompt handles what needs judgment: talking to the user, naming workstreams, dispatching, and presenting Council output. Envelopes travel between the Hub, the router, and spokes as files, so no model retypes them.

### Text travels in files

A proxy between Claude Code and the model can shorten long command output: it drops words, or puts a marker in place of the text. An agent that works from such output can miss part of a request, or send text the user never approved. What an agent opens with its file-read tool arrives whole by default. So notes, the user's requests, and approved drafts reach an agent as files, and the commands that hand them over print paths instead of the text. Other command output an agent relies on is saved to a file too:

- **Notes and the user's requests.** Reading the invocation writes each one to its own file in the workstream's state directory and prints only the paths.
- **The approved draft.** A script writes the draft's title and body to files, and the reporter sends those files. After sending, a script compares the live text with the draft, and a report counts as sent only when the script has recorded that they match. When they differ, the workstream stops for the user.
- **Command output an agent relies on.** An issue, a commit log, or a diff goes from the command straight to a scratch file, unprinted.

An agent opens every such text, and every context file, with its file-read tool, never with a shell command. When a text still arrives shortened, it reads the file again in smaller parts before it drafts, changes, commits, or sends anything, and returns an error when that does not give it the full text. No script can show that an agent read a file, so this part is an instruction, and an agent's summary makes no claim about it; the draft, which leaves the machine, is the part a script checks.

### Git as the provenance record

Every commit a spoke makes carries `Forge-Agent`, `Forge-Stage`, `Forge-Mode`, and `Forge-Input-SHA` trailers. A commit without a `Forge-Agent` trailer is a human commit. Workstream state records SHA anchors (`plan_base_sha`, `last_known_head_sha`, `verifier_pass_sha`, `reviewer_pass_sha`); publishing requires a clean tree and `HEAD == verifier_pass_sha == reviewer_pass_sha`.

### Human-authored code

A line is **human-authored** when `git blame` attributes its current content to a commit without a `Forge-Agent` trailer. Uncommitted changes are turned into such a commit (a `wip(user):` checkpoint, on the user's choice) before any mutating spoke runs, so they fall under the same rule. A spoke that needs to modify or delete human-authored lines stops and returns a request instead; the change proceeds only after the user approves it, and the approval is recorded in workstream state. `verify_gate.py` enforces the rule after the fact over each spoke's commits, so attribution is computed from git, never judged by an agent.

### The user's requests

The user can add notes to an answer at a pause: a test to add, a constraint to keep, a reason for sending work back. The router passes them on in the invocation it writes for each dispatch, the only place an agent takes work from:

- Notes that send work back, that come with a decision on a blocker, or that answer an agent's error go with the work that answer starts.
- Notes given while approving the shaping, a planning stage, or the finished plan, or while continuing from an edit pause, become the **user's requests**. They stay with the workstream to its end and go to every later dispatch; where two conflict, the later one holds.

An agent that cannot do its job returns an error, and the workstream pauses until the user has that agent run again. When the error needs a choice only the user can make, the choice goes with that answer as notes.

Notes are never dropped silently. When no agent that could act on them would follow an answer, the answer is refused with a message saying what to do instead, and the pause stays. A dispatch that runs again, after an agent's error or after drift, carries the notes, context files, and agent mode of the one it replaces.

Each agent carries out the requests that fall to its role, within its write boundary, and says in its summary which it did and which it did not, with the reason. The verifier checks the requests due by its phase and fails work that leaves one out, whatever reason the agent gave; the user then decides through the council, and a request that an approved ruling sets aside counts as settled.

### Workstream state outside the repo

Each workstream runs in its own git worktree, which Forge creates under the harness's worktree root (`.claude/worktrees/` for Claude Code), on a new branch from the default branch or — for stacked work, and only after the user confirms — from another branch. Its state lives under `~/.forge/state/<org>/<repo>/<workstream>/`: `state.json`, a lock file, scout and council caches, and partitioned episodic memory. Nothing Forge writes for orchestration lands in the repo. On closeout the Hub archives or deletes the workstream directory.

### Forge memory

The `forge-memory` skill loads and saves each agent's episodic notes (decisions, dead ends, tooling quirks), each anchored to a commit SHA. The Hub owns `memory/hub/` and is the only writer of `memory/shared/`; each spoke reads `memory/shared/` and reads and writes only its own partition. Entries are background for the agent that loads them, never work to do: a request from the user travels in the invocation. Forge memory is self-contained: it neither reads nor writes any other memory tool's store, and a user who wants to keep something beyond the workstream records it with their own tools.

### Listing and resuming

`/forge list` shows the repo's open workstreams — flow (build, pull request review, idea, or triage), phase, last status, last update, lock holder, branch and worktree, and for an idea or triage workstream the link to the issue or comment once it is sent — so the user can pick one. `/forge <workstream>` resumes it with a five-line resume brief before anything is dispatched. Without an argument, `/forge` resolves the workstream from `$FORGE_WORKSTREAM`, then from the current branch; on `main`/`master` with no state it shows the list. Resuming a workstream from outside its worktree moves the session into that worktree; no checkout changes.

`/forge stop` sets the kill switch and `/forge resume` clears it and continues. `/forge mode <mode>` switches the current workstream's mode. `/forge drop <workstream> <reason>` abandons a workstream before it finishes: its state is archived with the reason, and its branch is kept.

`/forge <issue or task description>` starts a new workstream. Forge names it — from the GitHub issue's number, title, and labels when there is one, otherwise from the task description, which it keeps with the workstream for the planner to read — creates the worktree and branch, and moves the session there. It stops to ask only when an open workstream already tracks the same issue, when the description gives nothing to name, or when the branch would start from anything other than the default branch.

### Investigating before building

Two flows study a change without making it. Each runs in a worktree detached at the default branch, so the planner reads the code as it stands, and neither commits anything.

- **Idea** — `/forge idea <text>` starts from the user's idea, with no issue. The planner investigates the code, the scout gathers context from the tracker (related issues and pull requests), and the planner writes a proposal. The workstream ends by filing the proposal as a new issue, or by being dropped.
- **Triage** — `/forge triage <issue>` starts from an existing issue, which the scout reads first. The planner writes a proposal for it, and the workstream ends by posting the proposal as a comment on the issue, or by being dropped.

In both flows the planner runs in a read-only mode whose only write is `proposal.md` in the workstream's state directory, and nothing reaches the tracker until the user approves the text the reporter will send. After filing or commenting, the user can **promote** the workstream: Forge closes it and starts a build workstream for the issue, with the proposal as its task description. Dropping records a one-line reason in the archived state, as `/forge drop` does.

### Trackers

Forge reaches an issue tracker only through a **tracker adapter**: a skill holding the tracker's read operations (read an issue, search related issues) and write operations (file an issue, comment on one), described by one entry in Forge's tracker index. The entry names the adapter skill and lists, for each operation, the commands or MCP tools it uses and whether each reads or writes. The workstream records its tracker in `identity.tracker`, the scout and reporter carry out the adapter's operations, and the files the scout writes and the drafts the reporter sends have the same shape for every tracker. Forge ships one adapter, `forge-github-gh`: GitHub through `gh`. Naming a workstream from an issue is the one tracker read a script makes: `resolve_state.py` reads the issue's number, title, and labels itself, with code per tracker (`gh` for GitHub), so a new adapter also brings that reader.

Read access goes to the scout, write access to the reporter. An adapter's MCP tools are granted through the agent profiles' tool lists, which Claude Code enforces: the installer writes an entry's read tools into the scout's profile and its write tools into the reporter's. The guard adds rule checks only where a call's arguments decide whether it reads or writes — a shell command such as `gh api`, or an MCP tool that can do both — and the entry states those rules.

`forge-github-gh` holds every `gh` operation Forge makes, not only the tracker's: pull requests and CI checks are GitHub's too. Its `SKILL.md` is a short index naming which role uses which reference file and the rules every `gh` call shares, such as authentication and passing text with `--body-file`. Each operation group is one reference file, which a role loads only when it carries out that group's operations: `references/issues.md` (issues: reading one, searching related issues and pull requests, filing one, commenting on one), `references/pulls.md` (pull requests), and `references/ci.md` (CI: listing and waiting for workflow runs and external checks, viewing and rerunning workflow runs). Every GitHub write stays a raw `gh` command written out in the skill, because the guard decides on a command's words; read-only operations may go through helper scripts.

## Target Users

- **A developer driving one change end to end** in a repository they own, who wants agents to do the bulk of planning, testing, and implementation while they keep approval over plans, spec changes, and anything that touches their own code — or hand a change over entirely and approve only its publishing.
- **A developer working collaboratively with the agents** — writing some code or tests by hand between agent passes — who needs the agents to pick up their commits as ground truth rather than fight them.
- **A developer running several changes in parallel** across branches or worktrees, who needs each change's state isolated and resumable.
- **A developer deciding what to build** — shaping a rough idea into an issue, or triaging an issue someone else filed — who wants the investigation grounded in the code without anything being changed.

## Goals

- A change goes from issue to published branch with every phase transition decided by `next_step.py` and every gate checked by a script.
- No agent commit modifies a test file unless the agent is `forge-qa`, and no agent commit modifies human-authored lines without a recorded approval; `verify_gate.py` detects any violation.
- Publishing is impossible unless the verifier and reviewer both passed the exact current HEAD on a clean tree.
- Any workstream can be resumed in a fresh session from its state alone, with the resume brief correct about phase, progress, and next step.
- Every note the user gives with an answer either reaches an agent that can act on it or is refused with a message.
- A report counts as sent only when a script has found the live text equal to the approved draft.
- Workstream state never leaks into the repo or into another workstream.
- An idea or triage workstream changes nothing in the repository; its only outward action is the issue or comment the user approved.
- Scripts, spoke skills, Council, `forge-spoke`, and `forge-memory` live in `reference/` with no Claude-specific content, so another CLI can adopt them with its own adapter.

## Non-Goals

- **Other CLIs.** Only Claude Code gets an adapter and installer. `reference/` stays reusable, but no Codex, Antigravity, or Pi wiring ships.
- **Repo-wide knowledge management.** Forge memory is scoped to a workstream and disposed of at closeout. Forge does not promote notes beyond the workstream.
- **Prompt-behavior evaluation suites.** Correctness of the deterministic scripts is tested; behavioral evals of spoke prompts are out of scope.
- **Adapters for trackers other than GitHub.** Only the GitHub adapter ships; Jira, other trackers, and MCP-based adapters fit the tracker contract but are not built. Pull requests and CI stay GitHub-only (`gh`).
- **Bootstrapping linked-intent development.** A repository is planned with LID only when it already has LID structure; otherwise its spec work, when a change needs any, is a `PLAN.md`. Adding LID to a repository is the user's job, with their own tools.
- **Autonomous recovery from ambiguous state.** Forge does not guess its way out of drift, dirty trees, or contested locks.

## Tenets

1. **Scripts over prompts.** When a rule can be checked mechanically, a script owns it; prompts handle only judgment.
2. **Human code is ground truth.** Agents adapt to human-authored code and tests, and change them only with the user's explicit approval.
3. **Stop over guess.** When state is unclear, stop and ask rather than recover automatically.
4. **Shared first.** When content can be CLI-neutral, it lives in `reference/`, even at some cost to Claude-specific polish.

## System Design

### Repository layout

```text
rev                          # upstream pins: one entry per dependency, a main-branch commit
reference/                   # CLI-neutral
  trackers.json              # tracker index: one entry per tracker adapter
  scripts/                   # resolve_state.py, next_step.py, verify_gate.py, guard_core.py,
                             # forge_memory.py, forge_hub.py, forge_spoke.py, lid_check.py
    tests/                   # pytest suite
  skills/
    forge-spoke/             # the dispatch procedure every spoke follows
      scripts -> ../../scripts
    forge-memory/            # load / save episodic memory
      scripts -> ../../scripts
    forge-planner/  forge-spec-writer/ forge-qa/  forge-dev/
    forge-verifier/ forge-reviewer/ forge-scout/ forge-publisher/ forge-reporter/
    forge-council/           # council orchestration + personas/<persona>.md charters
    forge-github-gh/         # GitHub through gh: tracker adapter, pull requests, CI
      SKILL.md               # index: which role uses which file; rules every gh call shares
      references/            # issues.md, pulls.md, ci.md, each loaded on demand
claude/                      # Claude Code adapter
  installer.sh               # install (--global | --project), --plugin, --preset, --models, --uninstall, --vendor
  install.py                 # the installer's work, called by installer.sh
  tests/                     # pytest suite for install.py
  skills/forge/SKILL.md      # Commander (Hub)
  skills/forge/scripts -> ../../../reference/scripts
  skills/forge-*  -> ../../reference/skills/forge-*
  agents/forge-*.md          # subagent profiles: tool limits, preloaded skills; the installer adds model and guard
  hooks/guard_paths.py       # PreToolUse adapter: reads agent_type, calls guard_core (installed beside it)
docs/                        # Forge's own LID design tree
```

### Runtime topology

```mermaid
flowchart TB
  user([User]) <--> hub["/forge Hub (main session)"]
  hub -- "state + envelope" --> router["next_step.py"]
  router -- "next phase, agent, pause?" --> hub
  hub --> resolve["resolve_state.py"]
  hub -- dispatch --> spokes["forge-planner · spec-writer · qa · dev<br/>verifier · reviewer · scout · publisher · reporter"]
  spokes -- "result envelope" --> hub
  hub -- "on blocker" --> council["forge-council"]
  council --> personas["2–3 persona subagents"]
  council -- "draft decision matrix" --> hub
  spokes --> repo[(Git working tree)]
  spokes -.-> gate["verify_gate.py"]
  guard["guard_paths.py → guard_core.py"] -. "every tool call" .- spokes
  hub --> state[("~/.forge/state/&lt;org&gt;/&lt;repo&gt;/&lt;workstream&gt;/")]
```

### Phase flow

Every build workstream starts with **shaping**: the planner reads the task and the code, writes `shape.md` — the approach and the paths it expects to change — and says whether the change needs spec work, with a one-line reason. Spec work runs only when the repository or the change calls for it:

| Repository | Change | Spec work |
|---|---|---|
| LID (detected by `resolve_state.py`) | Purely non-logic: typos, comments, formatting | Skipped |
| LID | Anything else | LID stages 1–4 |
| Non-LID | The planner finds a spec convention in the repository's docs, or the change adds or alters behavior | A `PLAN.md` |
| Non-LID | Trivial | Skipped |

The router decides from the detected repository kind and the planner's call; the user sees the call and its reason when approving the shaping and can reverse it, except that spec work cannot be skipped while the shaping expects to change test or plan paths, which dev may not write. Spec work is the spec writer's: it builds on `shape.md` and runs LID stages 1–4 (or naive planning), either stopping for approval after each stage or chaining until done or blocked. A build with spec work runs QA full → Dev full, or a two-pass flow (QA skeletons → Dev stubs → QA full → Dev full, with the verifier recomputing remaining scope after every pass so human commits shrink it). A build without spec work runs Dev full alone, against the existing tests, and writes no new tests. Then final verification, internal review, publish, report, and CI watch. The CI watch judges every check GitHub reports for the published commit, from GitHub Actions or an external service such as SonarCloud. When there is no verdict to act on, because nothing will run or because the pull request was merged or closed before its checks all passed, the user is told why and chooses whether to close the workstream or watch again. Review findings and council rulings route each fix to the agent that owns what is wrong: the spec writer for specs or the plan, the planner for the shaping, QA for tests, dev for production code. Idea and triage workstreams run recon, a proposal, and the report that files it or comments it, then close, promote, or drop. The complete phase set and transition table live in the router design and are implemented only by `next_step.py`.

### Modes

Each workstream runs in one named **mode** that decides where it stops for the user:

| Mode | Planning | Code |
|---|---|---|
| `delivery` | Chains from shaping to the finished plan with no approval; the planner's spec call stands | No pauses; council rulings that do not ask for the user are applied |
| `collab-plan` | Stops after shaping and after every LID stage | No pauses |
| `collab-qa` | Approval of the shaping, then one approval of the finished plan | Pause to edit after the tests are written |
| `collab-dev` | Approval of the shaping, then one approval of the finished plan | Pause to edit after the code is written |
| `collab-code` | Approval of the shaping, then one approval of the finished plan | Two-pass flow, pausing after skeletons, stubs, and full tests |
| `collab` | Stops after shaping and after every LID stage | Two-pass flow, pausing after skeletons, stubs, and full tests |

When spec work is skipped there is no plan to approve beyond the shaping, and the build is a single Dev full pass whatever the mode: pauses after tests, skeletons, or stubs do not occur, and a pause after the code is written still does.

Every mode still stops for publishing, for changes to human-authored code beyond what the approved plan covers (in `delivery`, choosing the mode approves the plan), for uncommitted changes, for attempt limits, for council rulings that need the user, and on any error or the kill switch. New workstreams take the default mode from `~/.forge/config.json` (`collab` when unset), or the one named at start; the user switches mode at any time, and the new mode governs every step not yet started. Modes pace build workstreams; an idea or triage workstream stops before anything is filed or posted whatever its mode.

### Installation

`claude/installer.sh` installs Forge from the `claude/` tree, copying files with every link resolved, so an install never depends on the checkout staying in place and never runs edits nobody reinstalled. Links inside the repository only assemble each CLI's layout from `reference/`. Rerunning the installer picks up changes. It has two modes, and one machine uses one of them:

- **Plain files** (default). Skills are copied into `~/.claude/skills/` (`--global`, the default) or `<repo>/.claude/skills/` (`--project <repo>`). Agents are written as generated profiles carrying their model and a `PreToolUse` guard hook in their frontmatter, so the guard runs only inside Forge agents, once per call, Council personas included. `guard_paths.py` is copied into the Commander skill's `scripts/` beside `guard_core.py`. Project scope writes `.claude/settings.local.json` and lists every installed file in `.git/info/exclude`, touching no tracked file; one repository uses one scope.
- **Plugin** (`--plugin`). The installer builds a Claude Code plugin from the same tree: the same skills and generated agents, with the guard as a plugin-wide `PreToolUse` hook, because Claude Code ignores frontmatter hooks in plugin agents. Claude Code names plugin agents `forge:forge-<role>`, so the Commander and Council dispatch those names and the guard accepts them. An organization can force-enable the plugin in managed settings, the one way the guard runs under a policy that allows managed hooks only.

In both modes the installer sets each agent's model from a preset — `balanced` (the default), `sonnet`, `opus`, `fable-opus`, or `fable` — or from `--models FILE`, a JSON map from agent name to model with an optional `default`. It grants the state directory with `permissions.additionalDirectories` and an `Edit` allow rule for it, in the scope's settings file (`~/.claude/settings.json`, backed up first, for the global scope and the plugin; `settings.local.json` for a project). It records what it wrote in a manifest, and `--uninstall` removes exactly that. It refuses to install in a second mode or scope over an existing install: two guards on one call trip the duplicate-call circuit breaker.

A guard can be absent without any error: Claude Code skips the frontmatter hooks of project agents (`<repo>/.claude/agents/`, so a `--project` install) in `-p` sessions and in folders whose workspace trust was not accepted, and a managed policy (`allowManagedHooksOnly`, `strictPluginOnlyCustomization`) blocks every hook except managed ones and those of force-enabled plugins. The guard therefore records each call it checks against the dispatch it serves, and the router refuses a spoke's result when the dispatch has no record, stopping with `GUARD_INACTIVE`.

The installer reads `rev` and compares each pinned Claude Code plugin against the `gitCommitSha` recorded in `~/.claude/plugins/installed_plugins.json`: a missing required plugin fails the install, a commit mismatch warns. `--vendor` clones every pinned dependency at its pinned commit into a gitignored `.vendor/`, which backs a sandboxed Claude Code session for trying Forge without touching the user's real configuration.

### Dependencies

- **Required:** the `linked-intent-dev` Claude Code plugin, which the spec writer follows for LID stages 1–4.
- **Provenance only:** upstream sources Forge's Council personas and memory format are adapted from are pinned in `rev` so they can be diffed later; nothing is installed from them.

## Key Design Decisions

| Decision | Alternatives considered | Rationale |
|---|---|---|
| `next_step.py` owns routing and is the single writer of routing state | Hub prompt reads the routing table and routes; Hub proposes transitions and a script validates them | Routing becomes testable with pytest, and a single writer prevents state from diverging. Validating Hub proposals would keep routing logic in both prose and a table. |
| Human-authored code is identified per line by `git blame` plus the `Forge-Agent` trailer | Per file (any file a human commit touched); explicit ownership markers in code | Per-line attribution is computed from git, needs nothing from the user, and protects exactly what the human wrote. Per-file is so coarse it blocks agents from files they share with the user; markers depend on the user remembering to add them. |
| Workstream state is JSON | YAML with PyYAML | Every script runs on the Python standard library with no install step. |
| Council is one subagent that fans out to personas | The Hub dispatches each persona directly | Keeps raw persona output out of the main session; the Hub still owns user sign-off and the recorded ruling. |
| The router checks that the guard ran for every dispatch | Trust that the installed guard runs; the verifier checks it at its own phases | Claude Code skips hooks silently in several cases. A script check on every result catches all of them, the verifier's own dispatches and the spokes after `VERIFY_FINAL` included. |
| Guard identifies the acting agent from the hook input's `agent_type` | An environment variable set per agent | Claude Code reports the subagent name to hooks; an environment variable cannot be set per subagent. |
| One worktree per workstream, created by Forge | The user creates branches; work in the main checkout | A worktree isolates each change, lets several run in parallel, and lets Forge move the session between workstreams without touching any checkout. |
| Install by copying from `claude/`, as plain files or as a plugin | Symlinks into the checkout; plain files only; plugin only | A copy keeps working when the checkout moves and runs only what was installed. Plain files keep the guard in each agent's frontmatter, scoped to Forge agents; a plugin cannot, but it is the only install a managed hooks-only policy can allow. |
| Skills, agents, and personas are all named `forge-*`; the Hub is `/forge` | Unprefixed role names | Role names like `dev` and `qa` collide with other installed skills and agents. |
| Pacing is one named mode per workstream, switchable at any time | Separate settings for planning cadence, build flow, and council auto-apply; modes combined per workstream | One name per workstream is easier to choose and to read in the resume brief than a combination; the router derives every pause from it, so there is no second setting to drift. |
| Idea and triage are their own flows, run by the planner and scout and ended by the reporter | A triage mode of the council or reviewer; a plan-only stop at plan approval in a build workstream | The planner already investigates code and the scout already reads the tracker; a separate flow keeps a study that may never be built out of build workstreams' branches, commits, and gates. |
| The tracker seam is a tracker index entry plus an adapter skill | A tracker script (`forge_tracker.py`) with one backend per tracker; GitHub hard-coded with no seam; one index of every pluggable capability (trackers, CI, recon sources) | MCP tools are calls only the model can make, so a script seam would leave MCP trackers out. An index entry lets a new adapter arrive as a skill plus data, and one issue reader for workstream naming. A general capability index waits for a second kind of extension, so its shape is not guessed from one. |
| GitHub's issue, pull request, and CI operations share one skill, `forge-github-gh`, with one reference file per operation group | A tracker-only adapter, with pull request and CI commands written inline in the scout and reporter skills; one skill per operation group | One skill states once the rules every `gh` call shares, and loading reference files on demand keeps each role's context to the operations it carries out. Commands inline in role skills repeat those rules in each role, and a skill per group splits them across skills. |
| MCP tracker tools are granted by the profiles' tool lists; the guard checks only calls whose arguments decide read or write | Guard rules for every MCP tool by name | Claude Code enforces the tool list, so a tool an agent was not given cannot be called; a guard rule would repeat it. Shell commands and dual-use tools are the cases a tool list cannot split. |
| Spec work runs only when the repository enforces it or the change needs it, decided by the router from the detected repository kind and the planner's call, which the user can reverse at shaping approval, though never to skip spec work for a change that expects test or plan paths | Spec work for every change (LID stages or a `PLAN.md` always); a script heuristic such as files touched; the user choosing at workstream start | Small changes otherwise pay the full planning cost. Whether a change needs specs is a judgment about the code, so the planner makes it, after reading the code and before the user has to; showing the call with its reason at shaping approval catches a planner that under-calls. A file-count heuristic misjudges small behavior changes and large mechanical ones; asking at start asks before anyone has read the code. |
| Shaping and spec work are separate agents: `forge-planner` shapes the change and makes the spec call, `forge-spec-writer` writes the specs | One planner agent, with a shape mode beside its LID and naive modes | Shaping a goal — reading the code, choosing an approach, judging whether specs are needed — and hardening it into specs are different jobs with different inputs and write boundaries; one agent per job keeps each skill and boundary to its own work, leaves the planner nothing to write in the repository, and lets the install choose each agent's model separately. |
| A build without spec work writes no new tests and runs Dev full against the existing suite | QA writes tests anyway; Dev writes tests alongside the code | Keeps the rule that only `forge-qa` modifies tests while sparing a trivial change the QA pass. A change that needs new tests is not trivial and gets spec work. |
| The user's requests go to every later dispatch until the workstream ends | Only to the next agent that builds something; the router or the Hub picks the agent; through shared memory entries | The next agent is often the wrong one: a test requested after the skeletons is for QA's full pass, but dev's stubs come first. The router cannot tell from free text whom a request is for, and the agents can. A memory entry is background among other background, so an agent can read a request there and pass over it. |
| The verifier judges whether the user's requests were carried out, and an agent's reason for leaving one undone does not pass it | A required line in the agent's summary, checked by a script; accepting a stated reason | A script can check that a line exists, not that a free-text request was met. Setting a request aside is the user's decision, so it goes to them instead of being settled between two agents. |
| Notes and approved drafts reach agents and GitHub as files written by a script, agents open them and the command output they rely on with the file-read tool, and a script compares the sent text with the draft | Only an instruction to fetch the full text when it arrives shortened; shorter command output with the text still in it; a proxy's own tool for retrieving the original; a script that sends the draft itself | The file-read tool is a route that arrives whole by default, and every agent has it; a retrieval tool would tie Forge to one proxy. An agent can overlook that a text was shortened, or claim a read it did not make, and no script can show that a file was read, so an instruction alone does not protect text that leaves the machine, and any output can still be shortened. A script that ran `gh` itself would hide the write from the guard, which decides on a command's words. |
| Each agent's model is set at install, from a named preset or a file | Fixed aliases in each profile; the router picks a model per dispatch | An agent profile's `model:` overrides the session's model, so the install decides what each agent runs on, and the user trades cost against quality per install. Routing and Council stay free of model choice. |

## Success Metrics

- The pytest suite covers every row of the routing table, every role × path combination in the guard, the publish gate, drift detection (fast-forward, rewind, dirty tree), SSH and HTTPS remotes, linked worktrees, and per-line human-code attribution — and passes.
- A full workstream can be run in the vendored sandbox from `/forge` to publish without manual state edits.
- **Falsification signals:** a spoke's result is accepted although its guard never ran; an agent commit lands that edits a test from `forge-dev`, or modifies human-authored lines without a recorded approval, and `verify_gate.py` passes it; a publish succeeds with `HEAD` differing from either pass SHA; a resume brief names the wrong phase or next step; spec work is skipped outside `delivery` without the user having approved the planner's call; a note the user gave is neither in a later invocation nor refused; the verifier passes work that leaves out one of the user's requests with no approved ruling setting it aside; a report is accepted as sent although the live text differs from the approved draft; any file under `~/.forge/` appears in the repo; an idea or triage workstream makes a commit, or files or posts anything the user did not approve.

## References

- `docs/notes.md` — original blueprint for Forge across four CLIs.
- Linked-intent development (`linked-intent-dev` plugin) — the spec writer's methodology.
- Claude Code subagents and hooks documentation — subagent nesting, `agent_type` in hook input, per-agent tool limits, frontmatter hooks and when they are skipped.
- Claude Code settings and plugins references — `allowManagedHooksOnly`, `strictPluginOnlyCustomization`, force-enabled plugins, plugin component namespacing.
