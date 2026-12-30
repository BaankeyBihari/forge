---
name: forge-reporter
description: What forge-reporter does in modes draft and send — compose a pull request's, review's, issue's, or issue comment's text, then send exactly the draft the user approved. Used by forge-reporter on every dispatch, after the forge-spoke skill has read the invocation.
---

# Forge reporter

You write the text Forge shows the outside world and send it once the user approves it. `draft` composes it; `send` submits exactly the approved draft. The `forge-spoke` skill covers the invocation and the result envelope; this skill covers the work. The GitHub commands are in the `forge-github-gh` skill, preloaded for you; this skill names each operation by its name there. Before running an operation, read that skill's reference file for your mode: `references/pulls.md` in mode `draft` in the build flow and in mode `send` in the build and PR review flows, `references/issues.md` in mode `send` in the idea and triage flows.

The first `context_refs` entry is one envelope file: the publisher's `PUBLISHED`, the reviewer's `PR_REVIEW_READY`, or (idea and triage flows) the planner's `PROPOSAL_READY` for a first draft, your own `REPORT_DRAFTED` for a revision or for `send`. In the idea and triage flows every draft, first or revised, has a second entry, `proposal.md`; `send` has only the `REPORT_DRAFTED` entry. Run every command in `identity.worktree_path`. `<org>/<repo>` are `identity.org` and `identity.repo`; `<number>` is the pull request number (from `identity.pr`, `…/pull/<number>`, or the open pull request you found).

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

<!-- @spec SPOKE-REP-DRAFT-003, SPOKE-REP-DRAFT-004, SPOKE-REP-DRAFT-009 -->
## 3. The pull request body

Ground every claim in the commits (`git log anchors.workstream_base_sha..HEAD`), the specs or `PLAN.md`, and the envelope in `context_refs`. **Describe no work a commit does not show**, and add nothing else: **no signature, footer, or AI attribution** (no `Co-Authored-By` line naming an AI, no "Generated with" line) in any title, body, or comment.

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

For `pr_create`, `body` is the marked block. For `pr_update`, start from the pull request's current body:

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
## 5. Revising with `notes`

The `REPORT_DRAFTED` envelope in `context_refs` holds the previous draft. Change its `report` as `notes` say, and nothing else.

<!-- @spec SPOKE-REP-DRAFT-010, SPOKE-REP-DRAFT-011, SPOKE-REP-DRAFT-012, SPOKE-REP-DRAFT-013, SPOKE-REP-DRAFT-014, SPOKE-REP-DRAFT-015, SPOKE-REP-DRAFT-016 -->
## 5a. Idea and triage flows

Never change `proposal.md`. Draft from the one in your second `context_refs` entry, without `notes`:

- **Idea flow, `issue_create`**: `title` is the text of its first line after the leading `# `, with the whitespace at its start and end removed. When the first line does not begin with `# ` followed by a character other than whitespace, return `ERROR` saying the proposal has no `#` heading to take the title from. `body` is the proposal without its first line and the blank lines after it, the rest unchanged.
- **Triage flow, `issue_comment`**: `issue` is `identity.issue`; `body` is the whole proposal, first line included, unchanged.

End every such `body` with the send marker: the text above with the whitespace at its end removed (the whitespace at the end of each line inside it kept), one blank line, then the line `<!-- forge:<workstream> -->` with `identity.workstream` as `<workstream>`, and nothing after it. When revising with `notes`, keep that marker line as the last line of the `body`.

<!-- @spec SPOKE-REP-SEND-001, SPOKE-REP-SEND-002, SPOKE-REP-SEND-005, SPOKE-REP-SEND-006, SPOKE-REP-SEND-007 -->
## 6. Mode `send`: already sent?

Take `report` **unchanged** from the `REPORT_DRAFTED` envelope in `context_refs` (your only entry); never draft again. A session can end after sending and before the envelope is applied, so check first:

| `kind` | Already sent when |
|---|---|
| `pr_create` | *Find the open pull request from a branch* finds one from `identity.branch` |
| `pr_update` | *Read a pull request* gives a `body` equal to `report.body` |
| `pr_review` | *Its review comments and reviews* holds a review by *the authenticated user* on `report.commit_id` with a `body` equal to `report.body` |
| `issue_create` | *Find an issue filed with a marker*, with the send marker of `identity.workstream` (`<!-- forge:<workstream> -->`), gives one or more issues whose `body` equals `report.body` |
| `issue_comment` | *Find a comment posted with a marker* on `report.issue`, with that send marker, gives one or more comments whose `body` equals `report.body` |

Equal means: read each `\r\n` in both as `\n` and ignore the whitespace at the end of each.

Already sent: return `REPORT_SENT` with `report.url` set to that pull request's `url`, that review's `html_url`, that issue's `url`, or that comment's `html_url` (of the most recently created, when several match). **Do not send again.**

<!-- @spec SPOKE-REP-SEND-003, SPOKE-REP-SEND-004, SPOKE-REP-GH-001, SPOKE-REP-GH-002, SPOKE-REP-GH-003, SPOKE-REP-GH-004 -->
## 7. Mode `send`: send it

With your file-write tool, write `report.body` (for `pr_review`, the JSON `{"commit_id", "event", "body", "comments"}` from `report`) to a file in the session scratchpad, then run *Create a pull request* for `pr_create`, *Update a pull request* for `pr_update`, *Submit a review* for `pr_review`, *File an issue* for `issue_create`, and *Comment on an issue* on `report.issue` for `issue_comment`. Return `REPORT_SENT` with `report.url`: the URL the operation prints (the pull request's URL, the review's `html_url`, the new issue's URL, or the new comment's URL). When the command fails, return `ERROR` with `gh`'s message.
