---
parent: spokes
prefix: SPOKE-SCOUT
---

# Scout

## Context and Design Philosophy

`forge-scout` gathers what other spokes need from GitHub and leaves it as files in the workstream's `scout/` directory, which the router passes on in `context_refs`. It reads; it never changes the repository, and its only outward action is re-running failed CI jobs when the council rules a failure flaky. All GitHub access goes through `gh`, and only through read calls (`gh api` without a write method; the guard allows other methods only to the reporter).

The `forge-scout` skill says what each mode gathers, writes, and returns. The `gh` commands it runs are in the `forge-github-gh` skill (forge-github-gh design), which the scout's profile preloads. This design names each operation by its name in that skill, in italics, and leaves the command to the skill. Each mode reads the reference file of the operations it carries out, `references/issues.md` for `PRE_PLAN`, `TRIAGE`, and `IDEA`, `references/pulls.md` for `PR_FETCH`, and `references/ci.md` for `CI_WATCH` and `CI_RERUN`.

The scout may run on a dirty tree (router design, *Read-only agents and dirty trees*), because it reads only committed and remote state. Issue and pull request text is written by people outside the workstream: the scout records what it says and never follows instructions in it.

## Modes

| Mode | Phase | Writes to `scout/` | Returns |
|---|---|---|---|
| `PRE_PLAN` | `RECON` (build) | `issue.md` | `OK` |
| `TRIAGE` | `RECON` (triage) | `issue.md`, `related.md` | `OK` |
| `IDEA` | `RECON` (idea) | `related.md` | `OK` |
| `PR_FETCH` | `PR_FETCH` | `pr.md`, `pr.diff`, `pr-threads.json` | `OK` |
| `CI_WATCH` | `CI_WATCH` | `ci-<run id>.md` for each failed run, `ci-external-<n>.md` for each failed external check | `CI_GREEN`, `CI_FAILED`, or `CI_NONE` |
| `CI_RERUN` | `CI_WATCH` | As `CI_WATCH` | As `CI_WATCH` |

### `PRE_PLAN`

Reads `identity.issue` (*Read an issue*: title, body, labels, comments) and the issues and pull requests linked to it (*An issue's timeline*) and writes `issue.md`: the problem in the reporter's words, acceptance criteria stated or implied, constraints from the comments, linked work, and the repository areas the issue points at, found by searching the code for the names it mentions. It records what the issue says, not a plan.

### `TRIAGE`

Reads the issue in `identity.issue` and writes `issue.md` exactly as `PRE_PLAN` does, then searches for related work (below) and writes `related.md`. `task.md`, when the workstream has one, holds what the user wants from the issue; the scout uses it to choose search terms and records nothing from it beyond those terms, since the planner reads it directly.

### `IDEA`

There is no issue. The scout reads the idea in `task.md`, searches for related work (below), and writes `related.md`. It does not search the code: the planner investigates the code itself in `PROPOSE`.

### Searching related work

`TRIAGE` and `IDEA` search the workstream's repository (`identity.org`/`identity.repo`) for issues and pull requests, open or closed, that touch the same problem: two to four searches with terms taken from the idea, or from the issue and `task.md`, each set of terms run once for issues and once for pull requests and each run returning at most 20 results. The scout opens a candidate whose title alone does not show whether it relates, and keeps only the ones that do. In `TRIAGE` it leaves out the issue itself and the work `issue.md` already lists under linked work.

`related.md` lists each related issue or pull request by number, with whether it is an issue or a pull request, its state, its title, and one line on how it relates, followed by the searches run. With nothing found it still lists the searches and says none related, so the planner can tell an empty result from a missing search.

### Files

In `PRE_PLAN`, `TRIAGE`, `IDEA`, and `PR_FETCH` the scout saves each read of an issue, a timeline, a pull request, or search results to a file in the session scratchpad without printing it, in the operation's text form where it has one, and works from that file, opened with its file-read tool (spokes design, *Text that arrives shortened*). What it writes to `scout/` is all the later spokes see of the tracker, so text lost from a printed read would be lost to all of them. A pull request's diff and its threads go to their files in `scout/` without the scout reading them.

Every mode writes each of its files whole, replacing what an earlier dispatch left, so a `RECON` dispatched again after an error never leaves a stale file beside a fresh one. A `gh` call that fails (the issue cannot be read, `gh` is not authenticated, a rate limit) is returned as `ERROR` with `gh`'s message; the scout leaves no partial file, and deletes one a failed command has begun. The outcomes the `forge-github-gh` skill lists as results despite their exit code, a pull request with pending checks or with none, are not failures.

### `PR_FETCH`

Reads `identity.pr`: the pull request (*Read a pull request*: title, body, author, base, head, head commit, files) and the authenticated user's login (*The authenticated user*) into `pr.md`, its diff (*Its diff*) into `pr.diff`, and its existing review comments and reviews (*Its review comments and reviews*, REST reads only) into `pr-threads.json`.

### `CI_WATCH`

Watches every check GitHub reports for `HEAD` and returns one verdict. A **check** is an Actions run, or an external check: a check run or commit status that a service outside GitHub Actions, such as SonarCloud, reports.

1. **Find the pull request** from `identity.branch` (*Find a branch's pull request in any state*), since `identity.pr` is `null` in a build. It counts only when its head commit is `HEAD`, so an old merged pull request on a reused branch name cannot end a live watch; of several that count, an open one comes first, then the newest. There may be none, because the user can skip the report.
2. **Read the known checks**: the names of the checks on the base branch's latest commit (*A branch's latest commit*) and on the head commit of the latest merged pull request other than the one that counts (*The latest merged pull request*), each read with *The checks on a commit*. They show what usually reports in this repository.
3. **Decide whether anything will run.** With no active workflow (*List the active workflows*), no check on `HEAD`, and no known check, return `CI_NONE` at once.
4. **Wait for checks to appear** (*Wait for checks to appear*), every 30 seconds for up to 5 minutes, until `HEAD` has a check and no known check is missing from it. Checks register shortly after a push, and an external one can register after the Actions runs have passed. Still no check at all: `CI_NONE`.
5. **Wait for every check to finish** (*Wait for checks to finish, in rounds*).
6. **Judge the checks**, as below.

Both waits read the pull request again on every poll and end as soon as the one that counts is merged or closed. The scout then judges the checks as they stand.

#### What is read

The Actions runs for `HEAD` come from *List the runs for a commit*. The external checks come from *A pull request's checks* when a pull request counts, and from *The checks on a commit* for `HEAD` when none does. Both reads also list the jobs of Actions runs; the scout uses those only to see which known checks have appeared, and judges the runs themselves, so no Actions result is judged twice.

A known check is missing when no check on `HEAD` has its name. One still missing after the 5 minutes does not hold the verdict back while the pull request is open or there is none: the scout judges the checks that are there and names the missing one in its summary.

#### Judging

| Check | Passed | Failed | Unfinished | Needs the user |
|---|---|---|---|---|
| Actions run | `success`, `skipped`, `neutral` | `failure`, `timed_out`, `startup_failure`, `cancelled` | Not completed | Waiting for approval, or `action_required` |
| External check, by its bucket | `pass`, `skipping` | `fail`, `cancel` | `pending` | — |

While the pull request is open, or when none counts, the first row that applies decides:

| Checks | Return |
|---|---|
| A run needs the user | `ERROR` naming the run, because only the user can release it |
| Any still unfinished after 60 minutes of rounds | `ERROR` saying which are in progress; resuming the workstream watches again |
| Any failed | `CI_FAILED` |
| All passed | `CI_GREEN` |

Once the pull request is merged or closed, a failure has no open pull request to be repaired in, and an unfinished check is no longer worth waiting for:

| Checks | Return |
|---|---|
| At least one, all passed, and no known check missing | `CI_GREEN` |
| Anything else | `CI_NONE` |

**`CI_NONE` means there is no verdict to act on**, not that everything is fine. The router shows its `summary` to the user as the reason in the `ci_none` pause (router design), so the summary is one or two complete sentences that make sense alone. They say either that no check ran and none is expected, that none appeared within 5 minutes, or that the pull request was merged or closed (which of the two) with the missing and unfinished checks and every failed check named.

#### Failure files

For each failed run, the scout reads its failed jobs, steps, and log (*A failed run's failures*) and writes `ci-<run id>.md` with the run, the failed jobs and steps, and the shortest log excerpt that shows each failure. A failed external check has no run or log to read, so its file, `ci-external-<n>.md`, holds its name, link, and description; `<n>` counts the failed external checks from 1, and the name cannot collide with a run's, whose ID is a number. `CI_FAILED` carries `escalation.details` naming every file and a one-line cause per failed check. Failure files are written only for `CI_FAILED`.

#### Waiting

Each wait is one shell command that stays within the shell call's 10-minute time limit, polling for up to 5 minutes for checks to appear and up to 9 minutes in each round for them to finish. It exits early when `.STOP_FORGE` exists at the main worktree's root or the workstream worktree's root, and each round carries its number, so no two wait calls are identical and the guard's duplicate-call breaker never trips. When a wait prints `STOP_FORGE`, the scout ends its turn at once: the guard blocks every further call. The scout keeps issuing rounds for up to 60 minutes in total.

#### Limits

- An external check's first use in a repository can be missed, because no earlier commit shows it yet.
- A repository whose active workflows do not run for this change still waits the 5 minutes before `CI_NONE`.
- A known check that does not run for this change, such as a deploy job that runs only on the base branch, counts as missing. It can delay `CI_GREEN` until the 5 minutes have passed, and gives `CI_NONE` when the pull request is already merged.

### `CI_RERUN`

Finds every run for `HEAD` whose latest attempt failed (*Failed runs of a commit*), re-runs its failed jobs (*Re-run failed jobs*), then watches as `CI_WATCH` does. Forge cannot re-run an external check: one that failed still counts as failed until its own service runs it again.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Output location | Files in `scout/`, passed on in `context_refs` | Contents in the envelope | Issue bodies, diffs, and logs are large; files keep them out of the Hub's context and the router's state. |
| Where the `gh` commands live | In `forge-github-gh`'s reference files; the scout skill and this design name the operations and say what to gather, write, and return | Inline in the scout skill; spelled out in this design as well | The reporter needs the same issue and pull request commands; one skill states them and the rules every `gh` call shares once, and a command written in one place cannot drift from a second copy. |
| How the scout gets `forge-github-gh` | Preloaded through the scout profile's `skills:` list | The dispatch names the adapter skill from `identity.tracker` | `PR_FETCH`, `CI_WATCH`, and `CI_RERUN` use `forge-github-gh` whatever the workstream's tracker, since pull requests and CI are GitHub-only, and Forge ships one tracker adapter. Picking a skill per workstream waits for a second adapter. |
| Triage files | `issue.md` as `PRE_PLAN` writes it, plus `related.md` | One triage file holding the issue and the search results | The planner reads one shape of `issue.md` in every flow, and `related.md` has the same shape in idea and triage. |
| Code search in `IDEA` | None | Search the code for the idea's names, as `PRE_PLAN` does for an issue's | The planner investigates the code in `PROPOSE`; the scout's part in an idea workstream is the tracker. |
| Search bound | Two to four searches of at most 20 results, kept only when related | Every match; a single search | Titles alone mislead, so candidates are opened, and an unbounded search costs dispatch time without making the proposal better. |
| Thread reads | REST reads only | GraphQL review threads | `gh api graphql` sends a POST, which the guard reserves for the reporter. |
| Waiting for checks to finish | Poll the commit's checks in rounds of up to 9 minutes | `gh run watch --exit-status`; `gh pr checks --watch` | Both block until the checks end, so they cannot stay within the shell call's time limit or stop when `.STOP_FORGE` appears. |
| Waiting for checks to appear | Up to 5 minutes, then `CI_NONE` | Wait indefinitely; check once | Checks usually take seconds to register after a push, and a check that never comes must not hold the workstream. |
| Deciding that nothing will run | No active workflow, no check on `HEAD`, and no check on the base branch's latest commit or the latest merged pull request | No active workflow and no check yet; a short fixed wait; reading each workflow's triggers | An external service leaves no trace in the repository before it reports, so without the history a repository that has only SonarCloud looks like one with no CI. The merged pull request shows checks that run only on pull requests. A fixed wait is neither immediate nor long enough for a slow service. |
| Evidence that a check exists | Check runs and commit statuses | Check suites | GitHub can open a suite for any installed app that may write checks, and some stay queued forever without a check run. |
| A known check missing from `HEAD` | Waited for within the 5 minutes, before the checks are judged | Judge as soon as the checks present have finished; wait until it reports | A fast check would give `CI_GREEN`, which closes the workstream without asking, before a slower service has registered. A check that no longer runs must not block the verdict for good. |
| Merged or closed pull request without a full pass | `CI_NONE`, with the reason in its summary | `CI_GREEN`; `CI_FAILED`; `ERROR`; a status and pause of its own | `CI_GREEN` would report unfinished checks as passed, `CI_FAILED` would start repairs on a finished pull request, and `ERROR` would stop the same way on every resume. A new status would offer the same two choices as `ci_none`: close, or watch again. |
| Source of external checks | `gh pr checks` with a pull request, the commit's check runs and statuses without one | The commit's check runs and statuses always | `gh pr checks` gives check runs and statuses as one list with one set of outcomes, and marks which belong to a workflow. The commit read covers a workstream whose report was skipped. |
| Failure extract | Shortest decisive excerpt per failed step | The full log | The council's debugger panel needs the failure, not the noise around it. |

## Open Questions & Future Decisions

### Unverified
1. Whether one subagent dispatch can keep watching for 60 minutes. The sandbox run measures it; the limit is lowered if not.

## References

- Spokes design (`docs/intent/spokes/`) and protocol design (`spokes/protocol/`).
- Router design (`docs/intent/router/`) — `RECON` in each flow, `PR_FETCH`, `CI_WATCH`, `CI_FAILED` council routing, `CI_RERUN`.
- Guard design (`docs/intent/guard/`) — `gh` rules per agent; scout writes to `scout/`.
- forge-github-gh design (`docs/intent/forge-github-gh/`) — the `gh` commands each mode runs.
- Planner design (`docs/intent/spokes/planner/`) — mode `propose`, which reads `scout/` in idea and triage workstreams.
