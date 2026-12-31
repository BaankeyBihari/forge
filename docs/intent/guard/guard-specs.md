# Guard — EARS Specs

Design: `guard-design.md`. Implementation: `reference/scripts/guard_core.py` (decisions), `claude/hooks/guard_paths.py` (Claude Code adapter), and `reference/trackers.json` (tracker index).

## Scope

- [x] **GUARD-SCOPE-001**: When the hook input does not parse as a JSON object, has no `agent_type`, or an `agent_type` starting with neither `forge-` nor `forge:forge-`, `guard_paths.py` shall exit `0` with no output without running any check.
- [x] **GUARD-SCOPE-003**: When a guarded call's `agent_type` starts with `forge:`, `guard_paths.py` shall remove that prefix before passing `agent_type` to `guard_core.py`.
- [x] **GUARD-SCOPE-002**: If an internal error occurs while checking a call whose `agent_type` starts with `forge-`, then `guard_paths.py` shall block the call with the error as the reason.

## Active workstream

- [x] **GUARD-WS-001**: For a guarded call, `guard_core.py` shall take as the active workstream the workstream of the repository containing the call's `cwd` whose `lock.json` `holder_session` equals the hook input's `session_id`.
- [x] **GUARD-WS-002**: If no workstream matches per GUARD-WS-001, then `guard_core.py` shall block the call with `NO_ACTIVE_WORKSTREAM`.

## Guard record

- [x] **GUARD-REC-001**: While the active workstream's `lifecycle.dispatched` is set, when handling a guarded call, `guard_core.py` shall add the call's `agent_type` to the `agents` list of `envelopes/<dispatch_id>.guard.json` beside `state.json`, listing each agent once and creating the file and its directory when missing.
- [x] **GUARD-REC-002**: `guard_core.py` shall write the record per GUARD-REC-001 whether or not a later check blocks the call.
- [x] **GUARD-REC-003**: When writing the record, `guard_core.py` shall write a temporary file in the same directory and rename it over the record.
- [x] **GUARD-REC-004**: When the call's agent is already in the record's `agents` list, `guard_core.py` shall leave the record unchanged.
- [x] **GUARD-REC-005**: If the record is not a JSON object whose `agents` is a list of strings, then `guard_core.py` shall replace it with a record listing only the call's agent.
- [x] **GUARD-REC-006**: While reading and replacing the record, `guard_core.py` shall hold an exclusive `flock` on `envelopes/<dispatch_id>.guard.lock`.

## Kill switch

- [x] **GUARD-KILL-001**: While a file named `.STOP_FORGE` exists at the root of the main worktree of the repository containing the call's `cwd`, or at the root of the worktree containing the call's `cwd`, `guard_core.py` shall block every guarded call with `KILL_SWITCH`.

## Duplicate calls

- [x] **GUARD-DUP-001**: For each guarded call, `guard_core.py` shall record a fingerprint of the tool name and a hash of the canonical JSON of the tool input under `$FORGE_HOME/guard/<session_id>/<agent_id>.json`.
- [x] **GUARD-DUP-002**: If a guarded call's fingerprint equals the fingerprints of the same agent's previous three calls, then `guard_core.py` shall block it with `DUPLICATE_CALL`.
- [x] **GUARD-DUP-003**: When handling a guarded call, `guard_core.py` shall delete directories under `$FORGE_HOME/guard/` last modified more than 24 hours earlier.

## Write targets

- [x] **GUARD-WRITE-001**: For `Write`, `Edit`, and `NotebookEdit` calls, `guard_core.py` shall resolve the target path from the call's `cwd` to an absolute path with symlinks followed before checking it.
- [x] **GUARD-WRITE-002**: If a write target inside the active workstream's worktree is classified (by the gate's path classification and the workstream's test patterns) as a test path and the agent is not `forge-qa`, as a plan path and the agent is not `forge-spec-writer`, or as a production path and the agent is not `forge-dev`, then `guard_core.py` shall block it with `BOUNDARY_VIOLATION`.
- [x] **GUARD-WRITE-003**: When blocking a `forge-dev` write to a test path, `guard_core.py` shall state in the reason that the agent must stop and return `TEST_CHANGE_REQUESTED`.
- [x] **GUARD-WRITE-004**: `guard_core.py` shall allow a write under the active workstream's `memory/<partition>/` only to the agent owning that partition: `planner` to `forge-planner`, `spec-writer` to `forge-spec-writer`, `qa` to `forge-qa`, `dev` to `forge-dev`, `verifier` to `forge-verifier`, `reviewer` to `forge-reviewer`, and `scout` to `forge-scout`.
- [x] **GUARD-WRITE-005**: `guard_core.py` shall allow a write under the active workstream's `scout/` directory only to `forge-scout`, and under its `council/` directory only to `forge-council`.
- [x] **GUARD-WRITE-009**: `guard_core.py` shall allow a write to the active workstream's `envelopes/<dispatch_id>.json` only when `<dispatch_id>` equals `lifecycle.dispatched.dispatch_id` and the agent equals `lifecycle.dispatched.agent`.
- [x] **GUARD-WRITE-006**: `guard_core.py` shall allow a write under the hook input's `scratchpad_dir` to every Forge agent whose name does not start with `forge-council-`.
- [x] **GUARD-WRITE-010**: `guard_core.py` shall allow a write to the active workstream's `proposal.md` beside `state.json` only when the agent is `forge-planner`, `lifecycle.dispatched.agent` is `forge-planner`, and `lifecycle.dispatched.mode` is `propose`.
- [x] **GUARD-WRITE-012**: `guard_core.py` shall allow a write to the active workstream's `shape.md` beside `state.json` only when the agent is `forge-planner`, `lifecycle.dispatched.agent` is `forge-planner`, and `lifecycle.dispatched.mode` is `shape` or `repair`.
- [x] **GUARD-WRITE-011**: While the active workstream's `identity.flow` is `idea` or `triage`, if a write target is inside the active workstream's worktree, then `guard_core.py` shall block it with `BOUNDARY_VIOLATION` for every agent, whatever the target's path class.
- [x] **GUARD-WRITE-007**: If a write target is not covered by GUARD-WRITE-002 through GUARD-WRITE-006, GUARD-WRITE-009, GUARD-WRITE-010, or GUARD-WRITE-012, then `guard_core.py` shall block it with `BOUNDARY_VIOLATION`.
- [x] **GUARD-WRITE-008**: `guard_core.py` shall block every write by an agent whose name starts with `forge-council-`.

## Commands

- [x] **GUARD-CMD-001**: For `Bash` calls, `guard_core.py` shall split the command into parts at its separators (GUARD-CMD-020), tokenize each part with shell rules, skip leading `VAR=value` words and a leading `env` command with its options and assignments, and check each part whose command word is `git`, `gh`, or the first word of a write command in the tracker index, comparing every command word (including `env`, `sh`, `bash`, and `zsh`) by its basename.
- [x] **GUARD-CMD-017**: Before looking for comments (GUARD-CMD-018) in a `Bash` command, `guard_core.py` shall remove each unescaped backslash that is directly followed by a newline, together with that newline, wherever the pair is outside single quotes, outside a comment that GUARD-CMD-018 or GUARD-CMD-025 drops, and outside a here-document body that GUARD-CMD-024 covers, so that the text on both sides is joined.
- [x] **GUARD-CMD-018**: When a `#` in a `Bash` command is unquoted, is not escaped by a backslash, starts a word (it is the first character of the command, or directly follows an unescaped space, tab, newline, `;`, `&`, `|`, `(`, `<`, or `>`, or a `)` that closes a plain `(...)`: one whose `(` does not directly follow `$`, `<`, `>`, `=`, or the first character of an extended pattern, and is not part of a `((`), and has none of the constructs GUARD-CMD-019 lists open around it, `guard_core.py` shall drop the text from that `#` up to but not including the next newline, or to the end of the command when no newline follows, before splitting the command into parts.
- [x] **GUARD-CMD-019**: Except where GUARD-CMD-025 drops the comment or GUARD-CMD-027 or GUARD-CMD-029 raises an error, while a `${...}`, `$((...))`, `((...))` (any two adjacent opening parentheses, even where the shell reads them as nested subshells), `$[...]`, backquote pair, extended pattern (`?(...)`, `*(...)`, `+(...)`, `@(...)`, or `!(...)`), or `$(...)` inside double quotes is open at any depth around a `#` in a `Bash` command, `guard_core.py` shall not read that `#` as the start of a comment, so that the text after it is kept and checked like the rest of the command.
- [x] **GUARD-CMD-020**: `guard_core.py` shall treat as one separator between the parts of a `Bash` command each token made only of one or more of `;`, `&`, `|`, `(`, `)`, and newlines, whatever their number or order, when every one of those characters is unquoted and not escaped by a backslash; a word holding quoted or escaped separator characters, even one made only of them (`";"`, `'&&'`, `\;`, or `"$(echo ";")"`, where everything between the outer double quotes counts as quoted), shall stay an ordinary word of its command. The parentheses of a `$(...)` outside double quotes are unquoted, so they separate parts and the command inside is checked (`x=$(git push)`).
- [x] **GUARD-CMD-021**: `guard_core.py` shall read a newline inside quotes in a `Bash` command as a character of the word that contains it, not as a separator, even when the word holds nothing else.
- [x] **GUARD-CMD-022**: When a `Bash` command holds a here-document that is not inside a `$(...)` within double quotes, `guard_core.py` shall check the lines of its body as command lines, by the same rules as the lines outside it.
- [x] **GUARD-CMD-023**: When an unquoted, unescaped `$` in a `Bash` command is directly followed by `'`, `guard_core.py` shall read the text from that `'` to the next `'` not escaped by a backslash as one single-quoted string for GUARD-CMD-017 through GUARD-CMD-021, so that the `\'` in `$'it\'s # x'` does not end the string.
- [x] **GUARD-CMD-024**: When a here-document (`<<` or `<<-`, not `<<<` and not a shift inside arithmetic) in a `Bash` command is inside a `$(...)` within double quotes, `guard_core.py` shall keep its body, from after the first unquoted newline that follows the `<<` in the same substitution (or after the previous body, when several here-documents share the line) through its delimiter line, as literal text of the word that contains the `$(...)`, so that no quote, backquote, bracket, `#`, or backslash in the body opens, closes, or escapes anything outside it.
- [x] **GUARD-CMD-028**: `guard_core.py` shall take as the delimiter line of a GUARD-CMD-024 body the first line equal to the delimiter with its quotes and escaping backslashes removed, after removing the line's leading tabs when the operator is `<<-`, and after joining each line that ends in an unescaped backslash to the next when no part of the delimiter is quoted or escaped.
- [x] **GUARD-CMD-025**: When a `#` that is unquoted, unescaped, and starts a word per GUARD-CMD-018 is inside a `$(...)` within double quotes, a newline follows it anywhere later in the command, no backquote pair is open around it, and none of the other constructs GUARD-CMD-019 lists before its quoted `$(...)` is open between it and the innermost such `$(...)`, `guard_core.py` shall drop the text from that `#` up to but not including the next newline, so that an apostrophe in the comment (`# don't`) opens no quote.
- [x] **GUARD-CMD-026**: If a here-document inside a `$(...)` within double quotes has no delimiter line (GUARD-CMD-028), has its `$(...)` closed before its body starts, has a body line before the delimiter line that starts with the delimiter and holds a `)`, or has a delimiter that is empty and unquoted, starts with an unquoted `#`, or holds a `$`, backquote, backslash, or newline after its quotes are removed, then `guard_core.py` shall raise a `ValueError`, which blocks the call per GUARD-SCOPE-002.
- [x] **GUARD-CMD-027**: If a `#` that is unquoted, unescaped, and starts a word per GUARD-CMD-018, or a here-document's `<<`, is inside both a backquote pair and double quotes, whichever is outermost, with no `${...}`, arithmetic, or extended pattern open between it and the innermost open double quote, then `guard_core.py` shall raise a `ValueError`, which blocks the call per GUARD-SCOPE-002.
- [x] **GUARD-CMD-029**: If a `#` that is unquoted, unescaped, and starts a word per GUARD-CMD-018 is inside double quotes with a `((` or `$((` open between it and the innermost open double quote, then `guard_core.py` shall raise a `ValueError`, which blocks the call per GUARD-SCOPE-002.
- [ ] **GUARD-CMD-030**: Before identifying the command word of a `Bash` command part, `guard_core.py` shall drop from the part, wherever they stand in it, every redirect whose operator is unquoted and not escaped by a backslash: the operator (`<`, `>`, `>>`, `>|`, `<>`, `<&`, `>&`, `&>`, `&>>`, `<<`, `<<-`, `<<<`, or zsh's `>>|`, `>&|`, `&>|`, `&>>|`, `>>&`), the unquoted digits or `{name}` directly before the operator when they are the whole of their word, and the word after the operator, so that `git >/dev/null push` is checked as `git push`. A `<` or `>` directly followed by `(` starts a process substitution, not a redirect.
- [ ] **GUARD-CMD-031**: `guard_core.py` shall treat a quoted or escaped `<` or `>` in a `Bash` command as an ordinary character of its word, even when the word holds nothing else, so that `git commit -m ">" --amend` keeps its `--amend`.
- [ ] **GUARD-CMD-032**: When unquoted, unescaped separator characters (GUARD-CMD-020) directly precede a redirect operator (GUARD-CMD-030) in a `Bash` command, `guard_core.py` shall separate the parts there and read the operator as a redirect of the part that follows, so that `true;>log git push` is checked as `true` and `git push`.
- [ ] **GUARD-CMD-033**: When an unquoted, unescaped `$` that is not the second `$` of a `$$` is directly followed by `'` outside double quotes in a `Bash` command, `guard_core.py` shall remove that `$` from the word and replace these escapes in the string (as GUARD-CMD-023 delimits it) with the characters they stand for: `\a`, `\b`, `\e`, `\E`, `\f`, `\n`, `\r`, `\t`, `\v`, `\\`, `\'`, `\"`, `\?`, one to three octal digits after `\`, one or two hexadecimal digits after `\x`, one to four after `\u`, and one to eight after `\U`. It shall keep every other escape as written, backslash included.
- [ ] **GUARD-CMD-034**: `guard_core.py` shall treat each character decoded per GUARD-CMD-033 as quoted for GUARD-CMD-018, GUARD-CMD-020, GUARD-CMD-021, and GUARD-CMD-031, so that in `git commit -m $'a\n;' --amend` the `--amend` stays an option of the commit.
- [ ] **GUARD-CMD-035**: When an escape decoded per GUARD-CMD-033 stands for the null character, `guard_core.py` shall drop it and the rest of that `$'...'` string, and keep the text after the string's closing `'`.
- [ ] **GUARD-CMD-036**: When an unquoted, unescaped `$` that is not the second `$` of a `$$` is directly followed by `"` outside double quotes in a `Bash` command, `guard_core.py` shall remove that `$` from the word and read the text from that `"` as an ordinary double-quoted string, so that `bash -c $"git push"` is checked as `bash -c "git push"`.
- [x] **GUARD-CMD-010**: When a command part's command word is `sh`, `bash`, or `zsh` and it has an option cluster containing `c`, `guard_core.py` shall check that option's command-string argument as a command under every GUARD-CMD spec.
- [x] **GUARD-CMD-011**: When identifying a `git` subcommand, `guard_core.py` shall skip git's global options — every word starting with `-`, plus the following word after `-C`, `-c`, `--git-dir`, `--work-tree`, `--namespace`, `--exec-path`, or `--config-env` written without `=` — and take the next word as the subcommand.
- [x] **GUARD-CMD-002**: If a command part is `git push` and the agent is not `forge-publisher`, then `guard_core.py` shall block the call with `COMMAND_NOT_ALLOWED`.
- [x] **GUARD-CMD-003**: If a `git push` part contains an option starting with `--force`, a short-option group containing `f` (such as `-f` or `-fu`), `--mirror`, `--delete`, or a refspec with `+` before its source or its destination, then `guard_core.py` shall block the call with `COMMAND_NOT_ALLOWED` for every agent.
- [x] **GUARD-CMD-004**: If a command part is `git commit` and the agent is not `forge-spec-writer`, `forge-qa`, or `forge-dev`, or the part contains `--amend`, then `guard_core.py` shall block the call with `COMMAND_NOT_ALLOWED`.
- [x] **GUARD-CMD-005**: If a command part is `git merge`, `git checkout`, `git switch`, `git worktree`, `git rebase`, `git reset`, `git clean`, `git stash`, `git restore`, `git branch -d`, `git branch -D`, `git tag -d`, `git update-ref`, or `git filter-branch`, then `guard_core.py` shall block the call with `COMMAND_NOT_ALLOWED` for every agent.
- [x] **GUARD-CMD-006**: If a command part is `gh pr create`, `gh pr edit`, `gh pr review`, `gh pr comment`, or `gh api` with a method other than `GET`, and the agent is not `forge-reporter`, then `guard_core.py` shall block the call with `COMMAND_NOT_ALLOWED`.
- [x] **GUARD-CMD-007**: If a command part is `gh run rerun` and the agent is not `forge-scout`, then `guard_core.py` shall block the call with `COMMAND_NOT_ALLOWED`.
- [x] **GUARD-CMD-008**: If a command part is `gh pr merge`, `gh release`, or a `gh repo` subcommand other than `view` and `clone`, then `guard_core.py` shall block the call with `COMMAND_NOT_ALLOWED` for every agent.
- [x] **GUARD-CMD-012**: If the first word after `gh` in a `gh` command part starts with `-`, or its second word starts with `-` and its first word is not `api`, then `guard_core.py` shall block the call with `COMMAND_NOT_ALLOWED` for every agent.
- [x] **GUARD-CMD-016**: When a `gh` command part's first two words after `gh` are `issue new`, `pr new`, or `repo new`, `guard_core.py` shall read them as `issue create`, `pr create`, or `repo create` respectively for every GUARD-CMD spec and for the GUARD-TRK-003 match.
- [x] **GUARD-CMD-013**: If a command part matches a write command of any tracker index entry (GUARD-TRK-003), whatever the active workstream's `identity.tracker`, and the agent is not `forge-reporter`, then `guard_core.py` shall block the call with `COMMAND_NOT_ALLOWED`.
- [x] **GUARD-CMD-014**: If a command part is `gh issue edit`, `gh issue close`, `gh issue reopen`, `gh issue delete`, `gh issue transfer`, `gh issue lock`, `gh issue unlock`, `gh issue pin`, `gh issue unpin`, `gh issue develop`, `gh label create`, `gh label edit`, `gh label delete`, `gh label clone`, or `gh issue artifact` with or without further words, then `guard_core.py` shall block the call with `COMMAND_NOT_ALLOWED` for every agent.
- [x] **GUARD-CMD-015**: `guard_core.py` shall block a command part that GUARD-CMD-003, GUARD-CMD-005, GUARD-CMD-008, GUARD-CMD-012, or GUARD-CMD-014 blocks for every agent even when the part matches a write command in the tracker index.
- [x] **GUARD-CMD-009**: When blocking a command, `guard_core.py` shall name the command part that matched in the reason.

## Tracker index

- [x] **GUARD-TRK-001**: For each `Bash` call reaching the command check, `guard_core.py` shall read the tracker index from `trackers.json` in the directory containing `guard_core.py`.
- [x] **GUARD-TRK-002**: If the tracker index is missing, is not valid JSON, or is not a JSON object whose every value is an object with a string `skill` and an `operations` object whose every value is an object with an `access` of `read` or `write` and a `commands` list of strings each holding at least one word, then `guard_core.py` shall block the `Bash` call with `TRACKER_INDEX_INVALID`, naming the file, before checking any command part.
- [x] **GUARD-TRK-003**: `guard_core.py` shall treat a command part as matching a tracker index command when the part's command word, compared by basename, equals the command's first word and the part's following words begin with the command's remaining words.
- [x] **GUARD-TRK-004**: `reference/trackers.json` shall hold a `github` entry whose `skill` is `forge-github-gh` and whose only write operations are `file_issue` with the command `gh issue create` and `comment_issue` with the command `gh issue comment`.
- [x] **GUARD-TRK-005**: `reference/trackers.json`'s `github` entry shall hold the read operations `read_issue` with the commands `gh issue view`, `gh api`, and `gh pr view`, and `search_related` with the commands `gh issue list` and `gh pr list`.
- [x] **GUARD-TRK-006**: `reference/scripts/trackers.json` shall be a symbolic link to `../trackers.json`.

## Order

- [x] **GUARD-ORDER-001**: `guard_core.py` shall run the active-workstream lookup, then the guard record, then the kill switch, then the `NO_ACTIVE_WORKSTREAM` block, then the duplicate-call check, then the write-target or command check, and report the first block.

## Claude Code adapter

- [x] **GUARD-ADAPT-001**: `guard_paths.py` shall read the `PreToolUse` hook input JSON from stdin and pass `agent_type`, `agent_id`, `session_id`, `cwd`, `scratchpad_dir`, `tool_name`, and the write target or command to `guard_core.py`.
- [x] **GUARD-ADAPT-002**: `guard_paths.py` shall take the write target from `tool_input.file_path` for `Write` and `Edit`, and from `tool_input.notebook_path` for `NotebookEdit`.
- [x] **GUARD-ADAPT-003**: When `guard_core.py` allows a call, `guard_paths.py` shall exit `0` with no output.
- [x] **GUARD-ADAPT-004**: When `guard_core.py` blocks a call, `guard_paths.py` shall write the reason to stderr and exit `2`.
- [x] **GUARD-ADAPT-005**: If the Python running `guard_paths.py` is older than 3.11 and the call's `agent_type` starts with `forge-`, then `guard_paths.py` shall block the call with `PYTHON_TOO_OLD` in the reason before importing `guard_core.py`.
- [x] **GUARD-ADAPT-006**: `guard_paths.py` shall import `guard_core.py` from the directory containing `guard_paths.py`.
