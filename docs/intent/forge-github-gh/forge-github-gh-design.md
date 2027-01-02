---
parent: high-level-design
prefix: GH
---

# forge-github-gh

## Context and Design Philosophy

`forge-github-gh` (in `reference/skills/forge-github-gh/`) holds the `gh` commands Forge's roles run against GitHub: issues, pull requests, and CI checks. It is Forge's tracker adapter for GitHub (HLD, *Trackers*) and, because pull requests and CI are GitHub-only, also the home of every pull request and CI command.

The skill says *how* to carry out an operation: the command, the fields it asks for, and what its output means. The role skill that uses it says *what* to do with the result: which files to write, what to return. A role's skill names the operations it carries out; it does not repeat their commands.

Every GitHub write stays a raw `gh` command written out in the skill, because the guard decides on a command's words (guard design). Reads may go through helper scripts; the skill ships none while every read is one `gh` command or a short pipeline.

## Layout

```text
reference/skills/forge-github-gh/
  SKILL.md            # index and shared rules
  references/
    issues.md         # issues: read, search, file, comment
    pulls.md          # pull requests: read, create, edit, review
    ci.md             # CI: list and wait for checks, view and rerun runs
```

`claude/skills/forge-github-gh` links to it, as every other Forge skill is linked, so the installer copies it with the rest.

### `SKILL.md`

A short index, so a role that preloads the skill carries little context until it needs an operation:

| Reference file | Used by | Modes |
|---|---|---|
| `references/issues.md` | `forge-scout` | `PRE_PLAN`, `TRIAGE`, `IDEA` |
| `references/issues.md` | `forge-reporter` | `send` in the idea and triage flows |
| `references/pulls.md` | `forge-scout` | `PR_FETCH` |
| `references/pulls.md` | `forge-reporter` | `draft` in the build flow; `send` in the build and PR review flows |
| `references/ci.md` | `forge-scout` | `CI_WATCH`, `CI_RERUN` |

It tells the role to read a reference file, from the `references/` directory beside `SKILL.md`, before running any of its commands, and to read only the files its mode uses.

It also states the rules every `gh` call shares:

- **Where to run, and which repository.** In `identity.worktree_path`, so `gh` takes the host from the worktree's remotes. A command about an issue or pull request known by its URL takes the repository from that URL: it passes the URL, or, in a `gh api` path, the owner, repository, and number in it, so the read reaches the item even when it lives in another repository. Every other command acting on a repository passes `-R identity.org/identity.repo`: a search, a bare issue or pull request number, and every workflow and workflow-run command. `gh` otherwise picks a repository by its own remote order (an `upstream` remote first), which can differ from the `origin` the workstream is named from. `-R` goes after the command's subcommand words (`gh run rerun <id> -R <org>/<repo>`), because the guard reads the words right after `gh` to decide what a command is. `gh api user` names no repository.
- **Output.** Ask for JSON with named fields (`--json <fields>`), never `gh`'s human-readable tables. An operation that has a text form turns those fields into plain text with `--jq` (*Text form*, below).
- **Failure.** A `gh` command that exits non-zero ends the operation: the role returns `ERROR` with `gh`'s message. When the message says `gh` is not authenticated, the role says the user must run `gh auth login`; it never runs `gh auth` itself. One command has non-zero exits that are results: `gh pr checks` exits 8 when checks are pending, and exits non-zero saying `no checks reported` when there are none, which reads as an empty list. Any other non-zero exit from it is a failure like the rest.
- **Reads stay reads.** `gh api` reads pass no method other than `GET` (`-X`) and no field (`-f`, `-F`, `--raw-field`, `--field`, `--input`, which switch it to `POST`), and never call `gh api graphql`, which always sends a `POST`.
- **Text goes in files.** A command that sends text (a body, a comment, a review) takes it from the file a script wrote for it (`--body-file`, `--input`), never inline, so neither quoting nor an agent's copying can change it. A title, which `gh pr create`, `gh pr edit`, and `gh issue create` take only inline (`--title`), comes from its file through `--title "$(<'<title file>')"`: bash and zsh put the file's content there unchanged, whatever quotes or `$` it holds.
- **Saving a read.** A read whose text a script compares or the role relies on (an issue, a pull request, a diff, a log) goes to a file in the session scratchpad with `>`, so the text is never printed. What the role relies on it then opens with its file-read tool (spokes design, *Text that arrives shortened*). Short results, such as a login, a SHA, or a list of checks, and the output of the waiting commands are read as printed.

**Text form.** `gh` writes `--json` output to a file as one line, which cannot be read in line ranges. An operation whose result holds a body or comments that a role reads therefore has a text form: the same command with a `--jq` filter that prints the fields as plain text, with the line breaks of the original. The JSON form stays for a read a script compares, because `compare-sent` takes only JSON (protocol design, *`compare-sent`*).

### `references/issues.md`

- **Read an issue**: `gh issue view <ref> --json number,title,body,state,labels,comments,url`, with `-R <org>/<repo>` when `<ref>` is a bare number. Its text form prints the number and title, state, labels, and URL, one per line, then the body, then each comment under a line with its author and time:

  ```text
  --jq '"#\(.number) \(.title)", "state: \(.state)", "labels: \([.labels[].name] | join(", "))", "url: \(.url)", "", .body, (.comments[] | "", "--- comment by \(.author.login), \(.createdAt)", "", .body)'
  ```

- **An issue's timeline**: `gh api --paginate repos/<owner>/<repo>/issues/<number>/timeline`, with the owner, repository, and number from the issue's `url`, filtered to one line per `cross-referenced` or `connected` event with the event, the URL, and the title of the linked issue or pull request. A `cross-referenced` event holds the linked item in `source.issue`; a `connected` event holds it in `subject`, whose web URL is put together from its repository, type, and number:

  ```text
  --jq '.[] | select(.event == "cross-referenced" or .event == "connected") | .event as $event | (.source.issue // .subject) | "\($event) \(.html_url // "\(.repository.html_url)/\(if .type == "pull_request" then "pull" else "issues" end)/\(.number)") \(.title)"'
  ```

  Each linked item is read by its URL, an issue with *Read an issue* and a pull request with the operation below.
- **Read a linked or found pull request**: `gh pr view <url> --json number,title,body,state,url`, in text form only: the number and title, state, and URL, one per line, then the body:

  ```text
  --jq '"#\(.number) \(.title)", "state: \(.state)", "url: \(.url)", "", .body'
  ```

- **Search related issues and pull requests**: `gh issue list -R <org>/<repo> --search '<terms>' --state all --limit 20 --json number,title,state,url` for issues and `gh pr list -R <org>/<repo> --search '<terms>' --state all --limit 20 --json number,title,state,url` for pull requests, with `identity.org`/`identity.repo`. The terms hold no `'`, so the single quotes around them hold.
- **File an issue**: `gh issue create -R <org>/<repo> --title "$(<'<title file>')" --body-file <file>`, with `identity.org`/`identity.repo`. It prints the new issue's URL.
- **Comment on an issue**: `gh issue comment <url> --body-file <file>`, with the issue's URL. It prints the new comment's URL.
- **Find an issue filed with a marker**: `gh issue list -R <org>/<repo> --state all --limit 100 --json number,title,body,url --jq '[.[] | select((.body // "") | contains("<marker>"))]'`, with `identity.org`/`identity.repo`: of the repository's 100 latest issues, open or closed, those whose body holds `<marker>`. Without `--search`, `gh issue list` lists the repository's issues directly, so an issue filed a moment ago is among them.
- **Find a comment posted with a marker**: `gh api --paginate repos/<owner>/<repo>/issues/<number>/comments --jq '.[] | select((.body // "") | contains("<marker>")) | {body, html_url}'`, with the owner, repository, and number from the issue's URL: one JSON object per comment whose body holds `<marker>`.

`<marker>` holds no `'` or `"`, so the quotes around the filter hold. `(.body // "")` reads an issue or comment with no body as empty text, so `contains` does not fail on it. Filing an issue and commenting on one are the file's only writes.

### `references/pulls.md`

- **Read a pull request**: `gh pr view <ref> --json number,title,body,author,baseRefName,headRefName,headRefOid,files,url`, with `-R <org>/<repo>` when `<ref>` is a bare number. Its text form prints the number and title, author, base, head with the head commit, URL, and changed files, then the body:

  ```text
  --jq '"#\(.number) \(.title)", "author: \(.author.login)", "base: \(.baseRefName)", "head: \(.headRefName) \(.headRefOid)", "url: \(.url)", "files:", (.files[] | "  \(.path) +\(.additions) -\(.deletions)"), "", .body'
  ```

- **Its diff**: `gh pr diff <ref>`, with `-R <org>/<repo>` when `<ref>` is a bare number, sent with `>` straight to the file it is kept in.
- **Its review comments and reviews**: REST reads of `repos/<owner>/<repo>/pulls/<number>/comments` and `.../reviews` with `gh api --paginate --slurp`, the owner, repository, and number taken from the pull request's `url`, merged into one JSON object `{"comments": [...], "reviews": [...]}`.
- **The authenticated user**: `gh api user --jq .login`.
- **Find the open pull request from a branch**: `gh pr list -R <org>/<repo> --head <branch> --state open --json number,title,body,url`, with `identity.org`/`identity.repo`.
- **Create a pull request**: `gh pr create -R <org>/<repo> --base <base> --head <head> --title "$(<'<title file>')" --body-file <file>`, with `identity.org`/`identity.repo`. It prints the new pull request's URL.
- **Update a pull request**: `gh pr edit <number> -R <org>/<repo> --title "$(<'<title file>')" --body-file <file>`, with `identity.org`/`identity.repo`. It prints the pull request's URL.
- **Submit a review**: `gh api repos/<owner>/<repo>/pulls/<number>/reviews -X POST --input <file> --jq .html_url`, with the owner, repository, and number from the pull request's `url` and the file holding `{"commit_id", "event", "body", "comments"}`. It prints the review's `html_url`.

Creating, updating, and reviewing a pull request are the file's only writes.

### `references/ci.md`

- **Find a branch's pull request in any state**: `gh pr list -R <org>/<repo> --head <branch> --state all --json number,state,headRefOid,url`. `state` is `OPEN`, `MERGED`, or `CLOSED`.
- **List the active workflows**: `gh workflow list -R <org>/<repo> --json name`, which leaves out disabled workflows.
- **A branch's latest commit**: `gh api repos/<org>/<repo>/git/matching-refs/heads/<branch>`, filtered with `--jq` to the `object.sha` of the ref that is exactly `refs/heads/<branch>`. A branch GitHub does not have, such as an unpushed base, gives an empty result rather than a failure.
- **The latest merged pull request**: `gh pr list -R <org>/<repo> --state merged --limit 20 --json number,headRefOid,mergedAt`, taking the one with the latest `mergedAt` after leaving out a given number.
- **List the runs for a commit**: `gh run list -R <org>/<repo> --commit <sha> --limit 100 --json databaseId,name,status,conclusion,attempt,url`.
- **A pull request's checks**: `gh pr checks <number> -R <org>/<repo> --json name,state,bucket,link,description,workflow`. It lists check runs and commit statuses together. An Actions check has a `workflow`; an external one has an empty `workflow`. `bucket` is `pass`, `fail`, `pending`, `skipping`, or `cancel`.
- **The checks on a commit**: `gh api --paginate` reads of `repos/<org>/<repo>/commits/<sha>/check-runs` (`.check_runs[]`) and `repos/<org>/<repo>/commits/<sha>/status` (`.statuses[]`), printed as one list in the shape of *A pull request's checks*, so a role judges both alike. A check run is an Actions check when its `app.slug` is `github-actions`; every other check run and every status is external. The bucket follows `gh pr checks`:

  | `bucket` | Check run | Commit status |
  |---|---|---|
  | `pass` | `success` | `success` |
  | `skipping` | `skipped`, `neutral` | — |
  | `fail` | `failure`, `timed_out`, `startup_failure`, `action_required` | `failure`, `error` |
  | `cancel` | `cancelled` | — |
  | `pending` | Not completed, or `stale` | `pending` |

- **Wait for checks to appear**: one shell command that reads the pull request, the runs for the commit, and its other checks every 30 seconds for up to 5 minutes. It stops at the first poll where the commit has a check and none of the expected names is missing, or where the pull request is no longer open. The expected names come from a file in the session scratchpad, one per line, so quoting cannot change them; an empty file expects none.
- **Wait for checks to finish, in rounds**: one shell command per round that makes the same reads every 30 seconds for up to 9 minutes, within the shell call's 10-minute limit, and stops early when nothing is unfinished, a run is `waiting` or concluded `action_required`, or the pull request is no longer open. Its first line carries the round number, so no two rounds are identical and the guard's duplicate-call breaker never trips. It ends by printing the pull request's state, the runs, and the external checks.
- **A failed run's failures**: `gh run view <id> -R <org>/<repo> --json jobs`, keeping the failed jobs and their failed steps, and `gh run view <id> -R <org>/<repo> --log-failed`, trimmed to its last 300 lines and saved to a file in the session scratchpad.
- **Failed runs of a commit**: `gh run list -R <org>/<repo> --commit <sha> --limit 100 --json databaseId,conclusion`, filtered with `--jq` to the `databaseId` of each run concluded `failure`, `timed_out`, `startup_failure`, or `cancelled`, the conclusions the scout counts as failed (scout design, *CI_WATCH*). A run's conclusion is that of its latest attempt, so these are the runs whose latest attempt failed.
- **Re-run failed jobs**: `gh run rerun <id> -R <org>/<repo> --failed`, the only write in the file.

In both waiting commands a pull request takes part only while its head commit is the watched commit, an open one before a merged or closed one and then the newest; with none, the other checks come from *The checks on a commit*. Both check, before each poll, whether `.STOP_FORGE` exists at the main worktree's root (`dirname "$(git rev-parse --path-format=absolute --git-common-dir)"`) or at the workstream worktree's root, and exit printing `STOP_FORGE` when it does. A `gh` call in them that fails ends the command at once, non-zero and printing `gh`'s message, so a failure is never read as an empty or finished list; the two `gh pr checks` results the *Failure* rule excepts are read as results. How long to keep issuing rounds, which checks to expect, and what each conclusion or bucket counts as, is the role's to decide (scout design, *CI_WATCH*); the failed-runs filter carries the scout's list of failed conclusions and changes with it.

## How a Role Gets the Skill

A role that uses `forge-github-gh` preloads it through its agent profile's `skills:` list, so the index is in its context from the start and the skill's base directory is shown beside it; the role reads the reference files it needs from there. The skill is not picked per workstream: pull request and CI operations need it whatever the workstream's tracker, and it is the only tracker adapter Forge ships.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Delivery to a role | Preloaded through the agent profile's `skills:` list | The dispatch names the adapter skill from `identity.tracker` and its tracker index entry | Pull request and CI operations need the skill in every workstream, so a per-workstream pick would still have to deliver it always; with one adapter there is nothing to pick between. |
| Split between this skill and a role's skill | Commands and the meaning of their output here; what to write and return in the role skill | Whole procedures (files, statuses) here | Two roles carry out the same operation with different results to write; procedures here would mix every role's policy into a shared file. |
| CI waiting loops | In `references/ci.md`, with the stop-file check and round number | In the scout skill | The loops are `gh` polling, and their shape (one command within the shell's time limit, a distinct first line) is what any role waiting on checks needs. |
| `gh pr checks` exit codes | Exit 8 and `no checks reported` are results; every other non-zero exit is a failure | Every non-zero exit is a failure; ignore the exit code | A pull request with no check yet is an ordinary state while a role waits for one, and failing on it would end the wait. Ignoring the code would read an authentication or network failure as a pull request without checks. |
| Selecting failed runs to re-run | One `gh run list` whose `--jq` filter yields the failed runs' ids | The role filters the full run list itself | Re-running needs only the failed runs' ids, which one filter yields in one command, with nothing for the role to parse. |
| Searching related work | `gh issue list --search` and `gh pr list --search` | `gh search issues` and `gh search prs` | The `list` commands are scoped to one repository and return only issues or only pull requests; `gh search` searches all of GitHub, so a call that omits the repository would bring in unrelated work. |
| Repository each `gh` call names | An item known by its URL by that URL; every other command `-R identity.org/identity.repo` | `identity.org`/`identity.repo` in every call; the repository `gh` resolves (`{owner}/{repo}`, bare numbers, no `-R`) | `gh` resolves an `upstream` remote before `origin`, so a command naming no repository can reach the wrong one. Linked items can live in other repositories, so only an item's URL always names the item that was read. A command with no URL (a search, a bare number, a workflow run) concerns the workstream's repository, the one its issues are filed in and named from. |
| Helper scripts | None | A script that merges review comments and reviews, or waits for checks | Each read is one `gh` command or a short pipeline; a script would be one more thing to install and test for no check a script makes better. |
| Finding an issue a role filed earlier | `gh issue list` over the repository's latest 100 issues, filtered with `--jq` on the marker | `gh issue list --search` or `gh search issues` for the marker text | A search goes through GitHub's search index, which can trail behind an issue filed moments before, so the read meant to stop a second send would miss the first. An earlier send outside the latest 100 issues is not found; a send moments old always is. |
| Reading long text | A text form of the operation, saved to a file | The JSON saved to a file; the JSON printed; a helper script that formats it | Saved JSON is one long line, so an agent cannot read it in parts, and printed output can reach it shortened. A `--jq` filter needs no script to install. |
| Passing a title | `"$(<'<title file>')"`, from a file a script wrote | Typed inline in single quotes; `"$(cat <file>)"`; `gh api` with a JSON payload | `gh pr create`, `gh pr edit`, and `gh issue create` take a title only inline, and a typed title can differ from the approved one. A tool that rewrites shell commands can replace `cat` with a command that shortens its output; `$(<file)` runs no command. A `gh api` write would be a different command for the guard to classify, for one field. |

## Open Questions & Future Decisions

1. The tracker index (`reference/trackers.json`) does not exist yet. Its `github` entry names this skill; the guard, its first script reader, brings the file with the issue-write rules it checks.

## References

- HLD, *Trackers* — the tracker adapter and this skill's place in it.
- Scout design (`docs/intent/spokes/scout/`) and reporter design (`docs/intent/spokes/reporter/`) — the modes that use each reference file.
- Guard design (`docs/intent/guard/`) — the `gh` rules per agent.
- Installer design (`docs/intent/installer/`) — how `claude/skills/forge-*` links are copied.
