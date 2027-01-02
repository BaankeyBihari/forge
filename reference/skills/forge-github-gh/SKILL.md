---
name: forge-github-gh
description: The gh commands Forge roles run against GitHub issues, pull requests, and CI checks, and the rules every gh call shares. Preloaded by roles that use GitHub.
---
<!-- @spec GH-LAYOUT-001, GH-LAYOUT-002 -->

# Forge GitHub `gh` commands

This skill says how to carry out a GitHub operation: the command, its fields, and what the output means. Your role skill says what to do with the result.

Before running any command of a reference file, read that file from the `references/` directory beside this `SKILL.md`. Read only the files your mode uses.

| Reference file | Used by | Modes |
|---|---|---|
| `references/issues.md` | `forge-scout` | `PRE_PLAN`, `TRIAGE`, `IDEA` |
| `references/issues.md` | `forge-reporter` | `send` in the idea and triage flows |
| `references/pulls.md` | `forge-scout` | `PR_FETCH` |
| `references/pulls.md` | `forge-reporter` | `draft` in the build flow; `send` in the build and PR review flows |
| `references/ci.md` | `forge-scout` | `CI_WATCH`, `CI_RERUN` |

<!-- @spec GH-RULE-001, GH-RULE-002, GH-RULE-003, GH-RULE-004, GH-RULE-005, GH-RULE-006, GH-RULE-007, GH-RULE-008, GH-RULE-009, GH-RULE-010, GH-RULE-011 -->
## Rules for every `gh` call

- **Where to run.** In `identity.worktree_path`.
- **Which repository.** A command about an issue or pull request known by its URL takes the repository from that URL: pass the URL, or, in a `gh api` path, the owner, repository, and number in it. Every other command acting on a repository passes `-R <org>/<repo>`, with `<org>`/`<repo>` from `identity.org`/`identity.repo`: a search, a bare issue or pull request number, and every workflow and workflow-run command. Put `-R` after the command's subcommand words (`gh run rerun <id> -R <org>/<repo>`), never between `gh` and them. `gh api user` names no repository.
- **Output.** Ask for JSON with named fields (`--json <fields>`) wherever the command offers it, never `gh`'s human-readable tables. An operation that has a text form turns those fields into plain text with `--jq` (**Text form** below).
- **Failure.** When a `gh` command exits non-zero, end the operation and return `ERROR` with `gh`'s message. Two exits of `gh pr checks` are results, not failures: exit 8 (checks are pending), and an exit whose message says `no checks reported` (an empty list). Every other non-zero exit of it is a failure. When `gh` says it is not authenticated, say in the `ERROR` that the user must run `gh auth login`. Never run `gh auth` yourself.
- **Reads stay reads.** For a read, pass `gh api` no method other than `GET` (`-X`) and none of `-f`, `-F`, `--raw-field`, `--field`, `--input` (they switch it to `POST`). Never call `gh api graphql`.
- **Text goes in files.** Text a command sends (a body, a comment, a review) comes from the file a script wrote for it (`--body-file`, `--input`), never inline and never from a file you wrote yourself.
- **Titles.** A title, which `gh pr create`, `gh pr edit`, and `gh issue create` take only inline (`--title`), comes from the file a script wrote for it, as `--title "$(<'<title file>')"`: never typed, and never through `cat`.
- **Saving a read.** A read whose text a script compares or you rely on (an issue, a pull request, a diff, a log) goes to a file in the session scratchpad with `>`, without printing the text. Open a file whose text you rely on with your file-read tool. Short results (a login, a SHA, a list of checks) and the output of the waiting commands are read as printed.
- **Text form.** Where an operation has a text form, use it for a read you rely on yourself, and the JSON form for a read `forge_spoke.py compare-sent` compares. Saved JSON is one long line, which cannot be read in line ranges; the text form keeps the original line breaks.
