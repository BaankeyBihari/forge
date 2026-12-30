---
parent: spokes
prefix: SPOKE-REP
---

# Reporter

## Context and Design Philosophy

`forge-reporter` writes the text Forge shows the outside world — a pull request's title and body, a review submission, a new issue, or a comment on an issue — and sends it after the user approves it. It works in two dispatches: `draft` composes and returns the text without calling GitHub to change anything; `send` submits exactly the approved draft. What the user approved and what GitHub receives are the same bytes, because `send` reads the draft from the envelope file the user was shown rather than writing it again.

The reporter grounds every claim in committed artifacts and receipts: the commits, the specs or `PLAN.md`, the planner's `proposal.md`, and the envelope that led to the report. It does not describe work no commit shows. It adds no signature, footer, or AI attribution (no `Co-Authored-By` line naming an AI, no "Generated with" line) to anything it drafts: the text reads as the user's own.

The `forge-reporter` skill says what each mode drafts, checks, and returns. The `gh` commands it runs are in the `forge-github-gh` skill (forge-github-gh design), which the reporter's profile preloads. This design names each operation by its name in that skill, in italics, and leaves the command to the skill. The build and PR review flows carry out operations of `references/pulls.md`; `send` in the idea and triage flows carries out operations of `references/issues.md`. A `draft` in the idea and triage flows runs no `gh` command.

## Inputs

The first `context_refs` entry is `report_input` (router design): the publisher's `PUBLISHED` envelope, the reviewer's `PR_REVIEW_READY` envelope, the planner's `PROPOSAL_READY` envelope, or — for `send` and for a revised draft — the reporter's own latest `REPORT_DRAFTED` envelope. In the build and PR review flows, and in `send` of every flow, it is the only entry. A `draft` in the idea and triage flows also carries `proposal.md` from the workstream's state directory as the second entry.

## The `report` field

`REPORT_DRAFTED` carries `report`:

| `kind` | Flow | Fields | Sent with |
|---|---|---|---|
| `pr_create` | build | `title`, `body`, `base` (`identity.base_branch`), `head` (`identity.branch`) | *Create a pull request* |
| `pr_update` | build | `number`, `title`, `body` | *Update a pull request* |
| `pr_review` | PR review | `number`, `commit_id`, `event` (`APPROVE`, `REQUEST_CHANGES`, `COMMENT`), `body`, `comments` (`[{path, line, side: "RIGHT", body}]`) | *Submit a review* |
| `issue_create` | idea | `title`, `body` | *File an issue*, in `identity.org`/`identity.repo` |
| `issue_comment` | triage | `issue` (`identity.issue`, the issue's URL), `body` | *Comment on an issue* |

## Modes

### `draft`

- **Build flow:** looks for an open pull request from `identity.branch` (*Find the open pull request from a branch*). None: drafts `pr_create`, after checking that `identity.base_branch` exists on `origin` (`git ls-remote --heads origin <base>`); when it does not — a stacked workstream whose parent branch is unpushed — it returns `ERROR` asking the user to push the parent first. One exists: drafts `pr_update`. The body says what changed and why, lists the specs or plan items it implements, and states how it was verified. A build without spec work has no such list unless a commit of the workstream changed specs or `PLAN.md`; a `PLAN.md` already in the repository belongs to earlier work.
- **Forge's part of a pull request body** sits between `<!-- forge:begin -->` and `<!-- forge:end -->`. `pr_update` replaces only that block and keeps everything outside it, which is what the user added; an existing body with no markers is kept whole, and the block is appended after it.
- **PR review flow:** turns the reviewer's `review` into `pr_review`, keeping its body and comment texts unchanged, mapping the verdict to GitHub's event (`approve` to `APPROVE`, `request_changes` to `REQUEST_CHANGES`, `comment` to `COMMENT`) and giving every comment `side: "RIGHT"`; `commit_id` is the pull request head the review was made at (`HEAD` of the detached worktree). When the pull request's author is the authenticated user (from the scout's `pr.md`), GitHub refuses `APPROVE` and `REQUEST_CHANGES`, so `event` is `COMMENT` and the summary says why.
- **Idea flow:** drafts `issue_create` from `proposal.md`. `title` is the text of the proposal's `#` heading, its first line, trimmed. `body` is the rest of `proposal.md`, unchanged, without that heading and the blank lines after it, since GitHub shows the title above the body. When the first line of `proposal.md` is not a `#` heading with text there is no title to take, and the reporter returns `ERROR` saying so.
- **Triage flow:** drafts `issue_comment` on `identity.issue`; `body` is `proposal.md` whole and unchanged, heading included, since a comment has no title.
- **The send marker.** An `issue_create` or `issue_comment` body is the text taken from `proposal.md` with the whitespace at its end removed, then a blank line and the line `<!-- forge:<workstream> -->`, with `identity.workstream` as `<workstream>`. GitHub renders it as nothing; `send` searches for it to find an earlier send.
- With `notes` (after `revise`), it changes the previous draft as the notes say and nothing else; an `issue_create` or `issue_comment` body keeps its send marker as its last line. `proposal.md` itself is the planner's: a change to the proposal is `replan`, not `revise`.

Returns `REPORT_DRAFTED`.

### `send`

Reads `report` from the `REPORT_DRAFTED` envelope in `context_refs` and first checks whether it was already sent, since a session can end after sending and before the envelope is applied:

| `kind` | Already sent when |
|---|---|
| `pr_create` | *Find the open pull request from a branch* finds one from `identity.branch` |
| `pr_update` | *Read a pull request* gives a body equal to `report.body` |
| `pr_review` | *Its review comments and reviews* holds a review by *the authenticated user* on `report.commit_id` with a body equal to `report.body` |
| `issue_create` | *Find an issue filed with a marker*, with the send marker, gives an issue whose body equals `report.body` |
| `issue_comment` | *Find a comment posted with a marker*, on `report.issue` with the send marker, gives a comment whose body equals `report.body` |

For an issue or comment the marker narrows the search and the whole body decides: a workstream name recurs once an earlier workstream of that name has closed (a second `triage-<number>` for the same issue), and that workstream's send carries the same marker. When several match, the most recently created is the earlier send.

Every body comparison above, for a pull request, review, issue, or comment, reads each `\r\n` in both bodies as `\n` and ignores the whitespace at the end of each.

Already sent: `REPORT_SENT` with that pull request's, review's, issue's, or comment's URL. Otherwise it writes the body or review payload to a file in the session scratchpad and carries out the operation for its `kind`. Returns `REPORT_SENT` with `report.url`: the URL the operation gives — the pull request's, the review's `html_url`, the new issue's, or the new comment's. A failing `gh` command returns `ERROR` with its message.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Draft handoff | `send` reads the approved draft from its envelope file, passed by the router | A `reports/` directory the reporter writes; `send` drafts again | The user approves a specific text; re-drafting could send something else, and a new directory needs new guard and state rules for no gain. |
| Existing pull request | Update it, keeping user-added text | Always create; overwrite the body | Each publish of a branch after review fixes targets the same pull request; the user may have edited it. |
| External review content | The reviewer's verdict and comments, unchanged | The reporter rewrites them | The review is the reviewer's judgment; the reporter only shapes it for GitHub. |
| Review submission | One `POST` to the reviews endpoint with all comments | One comment per call | One review groups the comments and notifies the author once. |
| Idea issue title | The text of `proposal.md`'s `#` heading, with the heading left out of the body | A title the reporter writes, with the heading kept in the body; the heading as title and also kept in the body | The heading already names the proposed change (planner design, *Proposal*); the user sees it in the draft and can reword it with `revise`. A second title written by the reporter is one more text that can drift from the proposal, and a heading kept in the body repeats the title GitHub shows above it. |
| Issue and comment body | `proposal.md` unchanged, apart from the idea heading becoming the title and the send marker | The reporter rewrites or condenses the proposal | The proposal is written for the issue's readers already (planner design, *Proposal*); rewording it unasked could change what the planner found. `revise` rewords on request, and `replan` changes the proposal. |
| Finding an earlier issue or comment send | A hidden marker naming the workstream narrows the search; a body equal to the draft decides | The marker alone; pausing for the user before any retried send | Workstream names recur after a workstream closes, so the marker alone can take an earlier workstream's send for this one's and send nothing. A pause asks the user something one read answers. |
| Comparing an earlier send's body | Each `\r\n` read as `\n`, whitespace at the end ignored | Byte-for-byte equality | The file `send` writes can end in a newline the draft lacks, and line endings can come back from GitHub as `\r\n`; a byte comparison would then miss the earlier send and send a second time — a second review on the pull request, a second issue, or a second comment — which is what the check exists to prevent. |
| Where the `gh` commands live | In `forge-github-gh`'s reference files; the reporter skill and this design name the operations | Inline in the reporter skill | The scout runs the same pull request and issue reads; one skill states each command and the rules every `gh` call shares once (forge-github-gh design). |
| How the reporter gets `forge-github-gh` | Preloaded through the reporter profile's `skills:` list | The dispatch names the adapter skill from `identity.tracker` | Pull request operations need the skill whatever the workstream's tracker, since pull requests are GitHub-only, and Forge ships one tracker adapter. |

## References

- Spokes design (`docs/intent/spokes/`) and protocol design (`spokes/protocol/`).
- Router design (`docs/intent/router/`) — `REPORT` transitions, `report_approval`, envelope handoff, and the reporter's `context_refs` in each flow.
- Planner design (`spokes/planner/`) — `proposal.md` and its parts.
- Reviewer design (`spokes/reviewer/`) — the `review` field.
- forge-github-gh design (`docs/intent/forge-github-gh/`) — the `gh` command of each operation.
- Guard design (`docs/intent/guard/`) — `gh` write commands allowed only to the reporter.
