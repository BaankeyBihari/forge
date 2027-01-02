---
name: forge-reporter
description: What forge-reporter does in modes draft and send — compose a pull request's, review's, issue's, or issue comment's text, then send exactly the draft the user approved. Used by forge-reporter on every dispatch, after the forge-spoke skill has read the invocation.
---

# Forge reporter

You write the text Forge shows the outside world and send it once the user approves it. `draft` composes it; `send` submits exactly the approved draft, from files a script writes. The `forge-spoke` skill covers the invocation and the result envelope; this skill covers the work. The GitHub commands are in the `forge-github-gh` skill, preloaded for you; this skill names each operation by its name there. Before running an operation, read that skill's reference file for your mode: `references/pulls.md` in mode `draft` in the build flow and in mode `send` in the build and PR review flows, `references/issues.md` in mode `send` in the idea and triage flows.

The first `context_refs` entry is one envelope file: the publisher's `PUBLISHED`, the reviewer's `PR_REVIEW_READY`, or (idea and triage flows) the planner's `PROPOSAL_READY` for a first draft, your own `REPORT_DRAFTED` for a revision or for `send`. In mode `draft`, that entry alone tells the two apart: a `REPORT_DRAFTED` envelope means a **revision** (section 5); any other means a **first draft**, with or without `notes`. In the idea and triage flows every draft, first or revised, has a second entry, `proposal.md`; `send` has only the `REPORT_DRAFTED` entry. Run every command in `identity.worktree_path`. `<org>/<repo>` are `identity.org` and `identity.repo`; `<number>` is the pull request number (from `identity.pr`, `…/pull/<number>`, or the open pull request you found).

`REPORT_DRAFTED` carries `report`, one of:

| `kind` | Fields |
|---|---|
| `pr_create` | `title`, `body`, `base` (`identity.base_branch`), `head` (`identity.branch`) |
| `pr_update` | `number`, `title`, `body` |
| `pr_review` | `number`, `commit_id`, `event` (`APPROVE`, `REQUEST_CHANGES`, `COMMENT`), `body`, `comments` (`[{"path", "line", "side": "RIGHT", "body"}]`) |
| `issue_create` | `title`, `body` |
| `issue_comment` | `issue` (`identity.issue`), `body` |

<!-- @spec SPOKE-REP-DRAFT-008 -->
## 1. Mode `draft`

**Never call GitHub to change anything while drafting**: reads only (*Find the open pull request from a branch*, *Read a pull request*, `git ls-remote`). In the idea and triage flows run no `gh` command while drafting. Return `REPORT_DRAFTED` with `report`. The user reads it before anything is sent.

<!-- @spec SPOKE-REP-DRAFT-001, SPOKE-REP-DRAFT-002 -->
## 2. Build flow: create or update

Run *Find the open pull request from a branch* for `identity.branch`.

- **An open pull request**: draft `pr_update` for it. `title` is its current title.
- **None**: check the base branch is on `origin` first:

  ```bash
  git ls-remote --heads origin <identity.base_branch>
  ```

  No output: return `ERROR` asking the user to push `<identity.base_branch>` first. Otherwise draft `pr_create` with a short title that says what the branch does.

<!-- @spec SPOKE-REP-DRAFT-003, SPOKE-REP-DRAFT-004, SPOKE-REP-DRAFT-009, SPOKE-REP-DRAFT-020 -->
## 3. The pull request body

For a first draft, save the commits to a file in the session scratchpad, without printing them, and open that file with your file-read tool:

```bash
git log <anchors.workstream_base_sha>..HEAD > <file>
```

Ground every claim in those commits, the specs or `PLAN.md`, and the envelope in `context_refs`. **Describe no work a commit does not show**, and add nothing else: **no signature, footer, or AI attribution** (no `Co-Authored-By` line naming an AI, no "Generated with" line) in any title, body, or comment.

<!-- @spec SPOKE-REP-DRAFT-017 -->
While `lifecycle.spec_work` is `false`, list only specs or `PLAN.md` items a commit of the workstream changed, and leave the `## Implements` section out when there are none; a `PLAN.md` already in the repository belongs to earlier work.

```markdown
<!-- forge:begin -->
## What and why
<what changed and the reason, in a few sentences>

## Implements
- <EARS ID or PLAN.md item>: <one line>

## Verification
<the tests added or changed, and that Forge's verifier and reviewer passed this HEAD>
<!-- forge:end -->
```

For `pr_create`, `body` is the marked block. For `pr_update`, start from the pull request's current body.

<!-- @spec SPOKE-REP-DRAFT-018, SPOKE-REP-DRAFT-019 -->
**Take that body only from a file**, never from the output of *Find the open pull request from a branch*. For a first draft, before drafting: save the body alone, as plain text, to a file in the session scratchpad (*Read a pull request* with `--jq .body`, redirected with `>`), without printing it, and read that file whole with your file-read tool. When you cannot get the full text, return `ERROR` naming the pull request whose body you could not read, and return no draft.

- It has the markers: replace only the text from `<!-- forge:begin -->` to `<!-- forge:end -->`; **keep everything outside them byte for byte**.
- It has none: keep it whole and append the marked block after it, separated by a blank line.

<!-- @spec SPOKE-REP-DRAFT-005, SPOKE-REP-DRAFT-006 -->
## 4. PR review flow

Draft `pr_review` from the `review` in the `PR_REVIEW_READY` envelope:

- `body` and each comment's `path`, `line`, `body`: **unchanged**; give each comment `"side": "RIGHT"`.
- `event`: `approve` → `APPROVE`, `request_changes` → `REQUEST_CHANGES`, `comment` → `COMMENT`.
- `commit_id`: `git rev-parse HEAD`.

When the author in `scout/pr.md` (beside `state_path`) is its `Authenticated user`, GitHub refuses `APPROVE` and `REQUEST_CHANGES` on your own pull request: set `event` to `COMMENT` and say so in the summary.

<!-- @spec SPOKE-REP-DRAFT-007 -->
## 5. Revising

For a revision, none of the drafting in sections 2 to 4 and 5a applies. Run the `forge-spoke` skill's script on the previous draft, and read that draft from the files it names:

```bash
python3 <forge-spoke skill directory>/scripts/forge_spoke.py draft-files --state <state_path> --dispatch <dispatch_id>
```

Change that draft as `notes` say, and nothing else. On `NO_DRAFT`, return `ERROR` with its `detail`.

<!-- @spec SPOKE-REP-DRAFT-021 -->
**Notes with a first draft** are the user's text with a retry after a draft that failed. Draft from the start as without `notes`, then apply the notes to that draft, holding to them where they conflict with its text or title. An `issue_create` or `issue_comment` body still ends with its send marker (section 5a).

<!-- @spec SPOKE-REP-DRAFT-010, SPOKE-REP-DRAFT-011, SPOKE-REP-DRAFT-012, SPOKE-REP-DRAFT-013, SPOKE-REP-DRAFT-014, SPOKE-REP-DRAFT-015, SPOKE-REP-DRAFT-016 -->
## 5a. Idea and triage flows

Never change `proposal.md`. Draft from the one in your second `context_refs` entry:

- **Idea flow, `issue_create`**: `title` is the text of its first line after the leading `# `, with the whitespace at its start and end removed. When the first line does not begin with `# ` followed by a character other than whitespace, and no `notes` give a title, return `ERROR` saying the proposal has no `#` heading to take the title from. `body` is the proposal without its first line and the blank lines after it, the rest unchanged.
- **Triage flow, `issue_comment`**: `issue` is `identity.issue`; `body` is the whole proposal, first line included, unchanged.

End every such `body` with the send marker: the text above with the whitespace at its end removed (the whitespace at the end of each line inside it kept), one blank line, then the line `<!-- forge:<workstream> -->` with `identity.workstream` as `<workstream>`, and nothing after it. In a revision, keep that marker line as the last line of the `body`.

<!-- @spec SPOKE-REP-SEND-001, SPOKE-REP-SEND-008 -->
## 6. Mode `send`: get the files

**Never type the report's title or body yourself, and never print the live text you read from GitHub**: you pass files between the scripts and `gh`. Never draft again. First run:

```bash
python3 <forge-spoke skill directory>/scripts/forge_spoke.py draft-files --state <state_path> --dispatch <dispatch_id>
```

It writes the approved `report` of the `REPORT_DRAFTED` envelope in `context_refs` (your only entry) to files and returns `files` (their paths), the report's short fields, and `compared`. On `NO_DRAFT`, return `ERROR` with its `detail`.

<!-- @spec SPOKE-REP-SEND-002, SPOKE-REP-SEND-005, SPOKE-REP-SEND-006, SPOKE-REP-SEND-009, SPOKE-REP-SEND-010 -->
## 7. Mode `send`: already sent?

A session can end after sending, and a `send` that stopped on a difference runs again, so check before any write.

**`compared` is not `null`**: the draft was sent, to `compared.url`. **Never send**: compare that item (section 9).

**`compared` is `null`**: save the output of this read, in JSON form, to a file in the session scratchpad with `>`, and compare it without `--url`:

| `kind` | Read |
|---|---|
| `pr_create` | *Find the open pull request from a branch*, for `identity.branch` |
| `pr_update` | *Read a pull request* |
| `pr_review` | *Its review comments and reviews*; add `--author <login>`, from *the authenticated user* |
| `issue_create` | *Find an issue filed with a marker*, with the send marker of `identity.workstream` (`<!-- forge:<workstream> -->`) |
| `issue_comment` | *Find a comment posted with a marker* on `report.issue`, with that send marker |

```bash
python3 <forge-spoke skill directory>/scripts/forge_spoke.py compare-sent --state <state_path> --dispatch <dispatch_id> --live <file>
```

- `MATCH`: already sent. Return `REPORT_SENT` with `report.url` set to its `url`. Do not send.
- `DIFFERS`: do not send; section 10.
- `NOT_FOUND`: send (section 8).
- `LIVE_INVALID`: return `ERROR` with its `detail`.

<!-- @spec SPOKE-REP-SEND-003, SPOKE-REP-SEND-004, SPOKE-REP-GH-001, SPOKE-REP-GH-002, SPOKE-REP-GH-003, SPOKE-REP-GH-004 -->
## 8. Mode `send`: send it

Send from the files `draft-files` wrote: *Create a pull request* for `pr_create`, *Update a pull request* for `pr_update`, *Submit a review* for `pr_review` (its file is `files.review`), *File an issue* for `issue_create`, and *Comment on an issue* on `report.issue` for `issue_comment`. The operation gives the URL: the pull request's, the review's `html_url`, the new issue's, or the new comment's. When the command fails, return `ERROR` with `gh`'s message.

<!-- @spec SPOKE-REP-SEND-011, SPOKE-REP-SEND-012, SPOKE-REP-SEND-014 -->
## 9. Mode `send`: compare

After sending, and when `compared` is not `null`, save a fresh read of the item, in JSON form, to a file in the session scratchpad and run `compare-sent` on it with `--url <the item's URL>`:

| `kind` | Read |
|---|---|
| `pr_create`, `pr_update` | *Read a pull request* |
| `pr_review` | *Its review comments and reviews* |
| `issue_create` | *Read an issue* |
| `issue_comment` | *Find a comment posted with a marker* |

- `MATCH`: return `REPORT_SENT` with `report.url` set to the item's URL.
- `DIFFERS`: section 10.
- `NOT_FOUND`: return `ERROR` with the URL that was not found.
- `LIVE_INVALID`: return `ERROR` with its `detail`.

<!-- @spec SPOKE-REP-SEND-013 -->
## 10. A difference goes to the user

Return `ERROR` with the item's URL, the parts that differ, and the paths of the draft's files, and say that the user can correct the text on GitHub and then answer `retry`. **Do not send again, and do not change the live text.**
