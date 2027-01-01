---
parent: high-level-design
prefix: GUARD
---

# Guard

## Context and Design Philosophy

The gate checks commits after they exist; the guard stops a Forge agent's tool call before it happens. It is the layer that keeps `forge-dev` from opening a test file in an editor tool, a read-only spoke from writing anywhere, any spoke from pushing, and a confused agent from repeating the same call forever.

The guard splits into two parts:

- **`guard_core.py`** (`reference/scripts/`) — a CLI-neutral decision function: given the acting agent, the kind of call, the paths or command involved, and the session, return allow or block with a reason.
- **`guard_paths.py`** (`claude/hooks/`) — the Claude Code `PreToolUse` adapter: read the hook input, translate it into a guard call, and report a block the way Claude Code expects. The installer copies it into the Commander skill's `scripts/` directory beside `guard_core.py`.

The installer registers the hook in every Forge agent profile's frontmatter for a plain-files install, and as one plugin-wide hook for the plugin, where it fires on every tool call of every session that has the plugin enabled. Either way, its first duty is to do nothing at all unless the caller is a Forge agent.

The guard is best effort for shell commands. Write tools name their target path, so path rules on them are exact. A shell command can write anywhere in ways no parser fully understands, so the guard checks only the git and GitHub commands that publish, rewrite history, or act externally; anything a shell command does to files is caught afterward by the router's HEAD checks and the gate. Commands the guard cannot see through stay outside it: `eval`, `$(which git)`, scripts, and the user's own `gh` aliases and extensions, which `gh` expands to any command after the guard has read the words.

## Scope

A tool call is guarded only when the hook input's `agent_type` starts with `forge-`, or with `forge:forge-` as Claude Code names the agents of the Forge plugin. The adapter strips a leading `forge:` before anything else, so every rule, the circuit-breaker key, and the guard record see the bare name (`forge-dev`) whichever way Forge was installed. Without `agent_type` (the user's main session, which is also the Hub) or with any other value, the adapter exits `0` with no output before doing any other work, so non-Forge sessions see no effect and no measurable delay.

Hook input that does not parse as a JSON object cannot be attributed to any agent, so the adapter lets it through like any other unguarded call: Claude Code always sends valid input, and blocking would break the user's own sessions on a harness bug. Once a call is known to come from a Forge agent, any internal error — malformed tool input, an exception — blocks it. A guard that fails open there would silently drop every rule at the moment something unusual is happening.

## Active Workstream

Path rules depend on the workstream: its repository root, its test patterns, and its state directory. The guard finds the workstream through the lock: it scans `state/<org>/<repo>/*/lock.json` for the repository the call's `cwd` belongs to and picks the one whose `holder_session` equals the hook input's `session_id`. The Hub passes its own session ID when it takes the lock, and subagents run within the Hub's session.

A guarded call with no matching workstream is blocked with `NO_ACTIVE_WORKSTREAM`: a Forge agent running outside a workstream the Hub owns has no rules the guard can apply.

## Guard Record

Claude Code can skip the hook without any error: for a project-scope install, in `-p` sessions and in folders whose workspace trust was not accepted, since Claude Code runs a project agent's frontmatter hooks only once the folder is trusted and `-p` does not count; and for every install, under a managed policy that allows only managed hooks. Frontmatter hooks of user agents (`~/.claude/agents/`) and plugin hooks run under `-p`. The guard therefore leaves evidence that it ran, and the router refuses a spoke's result when the evidence is missing (`GUARD_INACTIVE`, router design).

When the workstream's `lifecycle.dispatched` is set, every guarded call adds its `agent_type` to `envelopes/<dispatch_id>.guard.json` beside `state.json`, as `{"agents": ["forge-dev", ...]}` with each agent listed once. The record is written whether or not a later check blocks the call: it shows that the guard ran, not that the call was allowed. The file is replaced through a temporary file and a rename, so a reader never sees it half written. Council personas run in parallel, so the guard holds an exclusive `flock` on `envelopes/<dispatch_id>.guard.lock` from reading the record to renaming the new one; without it, two calls could each add their agent to the same old list and one name would be lost. A call whose agent is already listed leaves the file untouched. A record that is not a JSON object with an `agents` list of strings is replaced by one listing only the current agent: the record is the guard's own evidence, and blocking on it would stop every later call of the dispatch until someone deletes the file.

Every spoke makes at least one tool call per dispatch, since it writes its result envelope with a file-write tool, so a dispatch whose agent is missing from the record had no guard. The record names agents, not subagent instances: a spoke left running from a replaced dispatch with the same agent name could add itself to the new record, which is accepted because ending the Hub's session ends its subagents.

## Checks

Checks run in this order — active-workstream lookup, guard record, kill switch, the `NO_ACTIVE_WORKSTREAM` block, circuit breaker, then the write-target check or, for a shell call, the background check and then the command check — and the first block wins. The record comes before the kill switch so that a call the kill switch blocks still shows the guard ran; otherwise a result routed after the kill switch is lifted would be refused as `GUARD_INACTIVE` instead of showing the real cause.

### 1. Kill switch

A file named `.STOP_FORGE` at the root of the main worktree, or at the root of the worktree containing the call's `cwd`, blocks every guarded call with `KILL_SWITCH`. Removing the file lifts it. The main worktree's file stops every workstream of the repository at once; a file in one workstream's worktree stops only that workstream.

### 2. Duplicate-call circuit breaker

The guard records each guarded call's fingerprint — tool name and a hash of the canonical JSON of its input — per (`session_id`, `agent_id`). When a call's fingerprint equals each of the previous three calls by the same agent, it is blocked with `DUPLICATE_CALL`: the fourth identical call in a row is a loop, not progress. Any different call resets the run.

Fingerprints live in `$FORGE_HOME/guard/<session_id>/<agent_id>.json`. Directories under `$FORGE_HOME/guard/` older than 24 hours are removed on the next guarded call.

### 3. Write targets

Write tools — Claude Code's `Write`, `Edit`, and `NotebookEdit` — are checked against the target path, resolved to an absolute real path (following symlinks) from the call's `cwd`. Every target falls into one of these places:

| Target | Allowed for |
|---|---|
| Inside the workstream's worktree, test path | `forge-qa` |
| Inside the workstream's worktree, plan path | `forge-spec-writer` |
| Inside the workstream's worktree, production path | `forge-dev` |
| The workstream's `memory/<partition>/` | The agent owning that partition: `forge-planner` → `planner`, `forge-spec-writer` → `spec-writer`, `forge-qa` → `qa`, `forge-dev` → `dev`, `forge-verifier` → `verifier`, `forge-reviewer` → `reviewer`, `forge-scout` → `scout` |
| The workstream's `scout/` | `forge-scout` |
| The workstream's `council/` | `forge-council` |
| The workstream's `envelopes/<dispatch_id>.json`, where `<dispatch_id>` is `lifecycle.dispatched.dispatch_id` | The agent named in `lifecycle.dispatched.agent` |
| The workstream's `proposal.md` | `forge-planner`, while `lifecycle.dispatched` is a `forge-planner` dispatch with mode `propose` |
| The workstream's `shape.md` | `forge-planner`, while `lifecycle.dispatched` is a `forge-planner` dispatch with mode `shape` or `repair` |
| The session's scratchpad directory (hook input `scratchpad_dir`) | Every Forge agent except council personas |
| Anywhere else | Nobody |

Path classes (test, plan, production) are the gate's classification, using the workstream's test patterns, so the guard and gate never disagree about a path. Council persona agents (`forge-council-*`) may write nowhere. A blocked write names the target and the class, with `BOUNDARY_VIOLATION`; for `forge-dev` on a test path the reason tells the agent to stop and return `TEST_CHANGE_REQUESTED`.

An idea or triage workstream changes nothing in the repository (HLD, *Investigating before building*), so while the workstream's `identity.flow` is `idea` or `triage`, no agent may write inside its worktree, whatever the path's class. The planner's proposal goes to `proposal.md` in the state directory instead, and only during a propose dispatch: the planner in any other mode, or a planner left running after its dispatch was replaced, has no business with it.

A commit in an idea or triage worktree is left to the router: the write tools cannot change a file there, and a commit made some other way moves `HEAD`, which the router stops on with `WORKTREE_MOVED` before it reads the result (router design). The worktree is detached, so the commit reaches no branch.

### 4. Background shell calls

A shell call the harness is asked to run in the background is blocked with `BACKGROUND_CALL`, for every Forge agent and every command. A spoke that ends its turn hands control back to the Hub, so it can return before the command has finished, with no result or while the command still changes the worktree. The reason tells the agent to make the call in the foreground, and to run tests with `forge_spoke.py run-tests`, which does its own waiting (protocol design).

The adapter passes the request as the neutral field `background`. The rule does not see:

- a call with no timeout set, or too short a one;
- a command the shell itself puts in the background (`&`, `nohup`);
- a foreground call the harness moves to the background while it runs.

### 5. Commands

A shell command is split into parts, and each part is tokenized with shell rules (*Splitting a command into parts*, below). Before the command word, the guard skips `VAR=value` assignments, an `env` command with its options and assignments, and the shell keywords a command can follow: `if`, `then`, `elif`, `else`, `while`, `until`, `do`, `{`, and `!`. They can come in any order and number, so `then FOO=1 git push` is checked as `git push`. A quoted keyword is skipped too: the shell would look for a command of that name, so this costs at most a false block. A keyword after the command word is an argument, so `echo then git push` is an `echo`. A part whose command word is `sh`, `bash`, or `zsh` with an option cluster containing `c` (`-c`, `-lc`, `-ec`) has its command-string argument checked as a command in its own right, by the same rules, up to a nesting limit (*Nesting limits*, below).

Command words — including `env`, `sh`, `bash`, and `zsh` — are compared by basename, so `/usr/bin/git` and `./bin/gh` match `git` and `gh`.

A part is checked when its command word is `git`, `gh`, or the first word of a write command in the tracker index (below). For `git`, the subcommand is the first word after git's global options: every word starting with `-`, plus the separate value of `-C`, `-c`, `--git-dir`, `--work-tree`, `--namespace`, `--exec-path`, and `--config-env` when written without `=`. So `git -C ../other push` is checked as `git push`.

For `gh`, the subcommand words are the first two words after `gh` (`pr create`), or the first word alone for `gh api`. `gh` accepts its flags anywhere, including between `gh` and the subcommand words (`gh -R x pr create`, `gh pr -R x create`), and which of them take a value differs per subcommand. Rather than parse them, the guard blocks a `gh` part whose first word after `gh` starts with `-`, or whose second word does when the first is not `api`. Forge's own `gh` commands always put flags after the subcommand words (forge-github-gh design, *Where to run, and which repository*), so the rule costs them nothing.

`gh` also ships built-in aliases for some subcommands. Three of them name a write: `gh issue new`, `gh pr new`, and `gh repo new` run `gh issue create`, `gh pr create`, and `gh repo create` (gh 2.106). The guard reads those words as their canonical form before any `gh` rule and before the tracker index match, so `gh issue new` is the reporter's like `gh issue create`. The other built-in aliases (`ls` for `list`, `pr co` for `pr checkout`) name commands no rule covers, so they need no mapping.

| Command | Allowed for |
|---|---|
| `git push` | `forge-publisher`, and never with an option starting with `--force` (including `--force-with-lease`), `-f` alone or in a group of short options such as `-fu`, `--mirror`, `--delete`, or a `+` refspec (`+` before the source or the destination) |
| `git commit` | `forge-spec-writer`, `forge-qa`, `forge-dev`, and never with `--amend` |
| `git merge`, `git checkout`, `git switch`, `git worktree`, `git rebase`, `git reset`, `git clean`, `git stash`, `git restore`, `git branch -D`/`-d`, `git tag -d`, `git update-ref`, `git filter-branch` | Nobody |
| `gh` with a flag before its subcommand words | Nobody |
| Every write command in the tracker index (for GitHub, `gh issue create` and `gh issue comment`) | `forge-reporter` |
| `gh pr create`, `gh pr edit`, `gh pr review`, `gh pr comment`, `gh api` with a non-`GET` method | `forge-reporter` |
| `gh run rerun` | `forge-scout` |
| `gh pr merge`, `gh repo` subcommands other than `view` and `clone`, `gh release` | Nobody |
| `gh issue edit`, `close`, `reopen`, `delete`, `transfer`, `lock`, `unlock`, `pin`, `unpin`, `develop`; every `gh issue artifact` command; `gh label create`, `edit`, `delete`, `clone` | Nobody |

A command no agent may run is blocked even when the tracker index lists it. Every other command is allowed. A blocked command is reported with `COMMAND_NOT_ALLOWED`, naming the part that matched.

The issue and label writes no Forge role carries out are blocked for everyone, like `gh pr merge`, rather than given to the reporter: the reporter's tracker writes are filing an issue and commenting on one, each with text the user approved, and editing, closing, or deleting an issue sends nothing the user saw. A role that comes to need one of them gets it as an operation in the tracker index, and the command leaves this list. `gh issue artifact` is blocked whole, reads included, since no Forge role uses it and its commands are in preview. The list names the commands `gh` has today; a write subcommand a later `gh` release adds is allowed until it is added here.

#### Splitting a command into parts

The guard reads a command as the shell does, so that text the shell runs is checked and text it ignores is not. It first scans the command once, tracking quotes, backslashes, and open brackets, to join continued lines and drop comments. It then tokenizes the result with `shlex`, whose own comment handling is turned off: `shlex` also starts a comment at a `#` inside a word (`a#b`).

- **Continued lines.** A backslash followed by a newline, outside single quotes, is removed, so the words on both sides belong to one command: `git \` followed by `push` on the next line is `git push`. This comes before looking for comments: in `a\` followed by `# b` on the next line, the `#` is inside the word `a#`. Inside a comment a trailing backslash does nothing, and the comment still ends at the newline.
- **Comments.** An unquoted, unescaped `#` that starts a word starts a comment, which is dropped up to but not including its newline. A word starts at the beginning of the command, or after an unescaped space, tab, newline, `;`, `&`, `|`, `(`, `<`, or `>`, after a `)` that closes a plain `(...)`, or after the `)` that ends a `case` pattern (`a)# note`). So `# first; git push` is allowed, and a `git push` on the line after a comment is checked. After an escaped character (`\ #b`), or after the `)` of a `$(...)`, a process substitution, an array assignment, or an extended pattern (`$(date)#b`), the word goes on and the `#` is part of it.
- **The `)` of a `case` pattern.** The scan does not follow `case` statements: it takes a `)` that closes no open bracket for the end of a pattern. That is wrong when an earlier `)` closed a `$(...)` too early in the scan and left the real closing `)` over. A `case` pattern inside the `$(...)` does this: in `echo $(case x in x) echo b;; esac)#b; git push` the `#b` is part of a word and the push runs. So does a lone `)` in a here-document body, which the scan reads as commands: `x=$(cat <<E`, newline, `1) first`, newline, `E`, newline, `)#b; git push`. A `#` that the scan and the shell read differently can do it too, through the brackets in the text after it. The leftover `)` can also match the `(` of a plain `(...)` around the `$(...)`, as in `(echo $(case x in x) echo;; esac)#b; git push)`, where the push runs too. So when a `#` directly follows a `)` that closes nothing or closes a plain `(...)`, and an earlier closed bracket other than a plain `(...)` held the text `case`, `<<`, or `#` once continued lines are joined, the scan raises an error, which blocks the call. This costs a false block for a comment directly after a `case` pattern (`a)# note`) or a plain `(...)` (`(cmd)# note`) later in a command with such a bracket; a space before the `#` avoids it.
- **Where a `#` is kept.** Comments are dropped at the top level and inside `(...)`, process substitutions, array assignments, and `$(...)`. While one of these is open at any depth, the `#` and the text after it stay: `${...}` (`${x/ #/}`), arithmetic (`$((...))`, `((...))`, `$[...]`), backquotes, extended patterns (`@( #b)`), and brackets in a `[[ ... ]]` pattern. In most of these a `#` is not a comment; in backquotes the comment can end before its newline, at the closing backquote.
- **Patterns in `[[ ... ]]`.** The word after `=~`, `==`, `=`, or `!=` in an open `[[ ... ]]` is a pattern, and a `(` in it opens a group where a `#` is an ordinary character: `[[ a =~ x(#b) ]]; git push` runs the push. The word goes on through its quotes and brackets, spaces inside them included, so both groups of `(b c)(#d)` are in it. The pattern can follow its operator with no space (`[[ a =~(b)(#d) ]]`); zsh's `=(...)` in a `[[ ... ]]`, as in `[[ -f =(ls) ]]`, is read that way too. A `]]` ends the `[[ ... ]]` only when no more brackets are open than at the `[[`, so the inner one in `[[ "$(echo ]])" =~ (b)(#d) ]]; git push` ends nothing and the push is checked. An operator or `]]` inside a bracket opened in a pattern, as in `(b $(test a = b))`, neither starts a new pattern nor ends the `[[ ... ]]`. After an unbalanced bracket the `[[` can stay open too long, which can cost a false block. Outside an open `[[` the same characters are no pattern: Python text in a here-document can hold `x = (  # it's`. A `#` in a group can still start a real comment: inside a `$(...)` or `=(...)` in the group, or in here-document text after a `[[`. Kept as text, a quote or bracket in that comment could hide the commands on later lines. A comment ends at a newline, so one with no newline after it has no later line to hide. The scan therefore raises an error, which blocks the call, when a `#` that starts a word or follows a `)` stands in an open group, `((`, or `$((`, with a `[[` anywhere before it and a newline anywhere after it. The group need not be in the `[[ ... ]]` itself. This costs a false block for a multi-line command holding a harmless `#` in a group, such as `[[ $l =~ ^(#|$) ]] && continue` in a loop; keeping the pattern in a variable (`re='^(#|$)'`) avoids it. A comment elsewhere in a `[[ ... ]]` that spans lines is dropped like any other.
- **Comments in a quoted `$(...)`.** Inside a `$(...)` within double quotes a comment is dropped too, so an apostrophe in it (`# don't`) opens no quote that could run past the closing double quote. Only what is open inside that `$(...)` can keep the `#`: in `"${x:-$(...)}"` the `${` around it does not. A comment there with no newline after it is kept: it would take the closing `)"` with it, and no shell runs such a command.
- **`$'...'` strings.** `$'...'` is a single-quoted string in which `\'` does not end the string, so the `#` in `$'it\'s # x'` is quoted. Outside double quotes, the guard removes its `$` and decodes the escapes bash and zsh read alike, so the string in `bash -c $'echo hi\ngit push'` is checked as the two lines the shell runs. A decoded character is quoted like the rest of the string: a decoded newline or `;` separates nothing in the command that holds the string. A decoded null character ends the string's text, as in bash. Any other escape stays as written.
- **`$"..."` strings.** Outside double quotes, the guard removes the `$` of `$"..."` and reads the rest as a double-quoted string, as bash does, so `bash -c $"git push"` is checked as `bash -c "git push"`. zsh keeps the `$` as text; reading it bash's way there costs at most a false block. The second `$` of `$$` starts neither kind of string.
- **Redirects.** A redirect may stand anywhere in a command, before or after the command word, and is no word of it: the shell runs `git >/dev/null push` as `git push`. The guard drops each unquoted redirect from its part before looking for the command word: the operator, a descriptor written directly before it (`2>`, `{fd}>`), and the target, which is the next word. A quoted or escaped `<` or `>` is an ordinary character, so `git commit -m ">" --amend` keeps its option. A separator still separates when a redirect operator touches it: `true;>log git push` holds two parts. The target is not checked, since path rules apply to write tools only.
- **Separators.** Parts are separated by any token made only of unquoted, unescaped `;`, `&`, `|`, `(`, `)`, and newlines, whatever their number or order. Adjacent separators come out of `shlex` as one token (`&&` at the end of a line, `);`, the newlines around a blank or comment line), so a fixed list of separators would miss some and hide the command after them. The `(` of a process substitution is a separator too, so `cat <(git push)` holds the parts `cat` and `git push`.
- **Unquoted expansions.** The shell runs an unquoted `$(...)` and puts the result into the command around it, so both commands count. Splitting at every separator finds the inner one (`x=$(git push)`) but cuts the outer one short. The guard therefore checks two more readings of a command that holds an unquoted `$(...)`, `${...}`, `$((...))`, or process substitution (`<(...)`, `>(...)`, or zsh's `=(...)`), and a block in any reading blocks the call:
  - the command with each outermost one replaced by `...`, so `git push $(echo origin) --force` is checked as `git push ... --force`. A block message for this reading shows the `...`;
  - the text inside each outermost one, checked as a command by all of these rules, so one nested in another is read the same way.

  The first split stays because an expansion can yield nothing and leave the next word as the command word: `$(true) git push` runs a push. Text in a `${...}` is rarely a command, so checking it can cost a false block (`${x:-;git push}`).
- **Quoted separators.** A quoted or escaped separator character is an ordinary character of its word, even when the word holds nothing else (`";"`, `'&&'`, `\;`). Read as a separator, it would end the command early and hide the options after it: `git commit -m ";" --amend` would pass as a commit without `--amend`. Everything between a pair of double quotes counts as quoted, including the text of a `$(...)` in them, as in `"$(echo ";")"`. `shlex` removes the quotes from its tokens, so the text of a token does not show whether it was quoted; that comes from the scan.
- **Quoted newlines.** A newline inside quotes stays part of its word and separates nothing, even when it is the whole word. The command string of `bash -c` therefore keeps its lines, and a comment line in it ends where the shell ends it.

Where the scan cannot tell whether a `#` starts a comment, it keeps the text. The usual cost is a false block: a command named in the kept text is checked, and an apostrophe in it can leave a quote open, an error that blocks the call like any other internal error.

Here-documents are read in one of two ways, depending on where they are:

- **Outside double quotes** their body lines are read as commands. That is right for `bash <<EOF`, which runs its body, and costs a false block when the body of another here-document has a line reading `git push`. A quote, backquote, or bracket opened in the body must also close in it. One still open at the end of the body raises an error, which blocks the call: read on, the apostrophe in a body line `don't` would pair with one in a later comment (`git push # it's`) and hide the lines between them, and a lone `(` would take the `)` of a `$(...)` around the here-document. This costs a false block for a body holding a single apostrophe or a lone opening bracket such as `:(`; passing the text in a file avoids it.
- **Inside a `$(...)` within double quotes** the body is opaque text. Agents write commit messages and pull request bodies this way (`git commit -m "$(cat <<'EOF' ... EOF`, newline, `)"`), and commands inside a quoted `$(...)` are not looked for anyway. No quote, backquote, bracket, `#`, or backslash in the body means anything to the scan, so two messages holding `don't` and `isn't` cannot join into one string that hides the commands between them, and one such message is not an unclosed quote. The body stays in its word, so `bash -c "$(cat <<'EOF' ...)"` still has it checked as a command string.

An opaque body starts after the first unquoted newline that follows the `<<` in the same substitution, and ends at the line equal to the delimiter. With `<<-`, leading tabs are ignored; with an unquoted delimiter, a line ending in an unescaped backslash is first joined to the next, as the shell does. Several here-documents on a line have their bodies in order. `<<<` and the shift in `$((1<<2))` start no here-document.

Outside double quotes the body's start and end are found the same way, to know where its quotes and brackets must be closed, with these differences:

- a `<<` is taken for a here-document only while nothing but `(...)`, `$(...)`, process substitutions, and array assignments is open around it, and not in the body of another here-document, where a `<<` is often plain text (`cout << x`);
- a body may start after the `$(...)` or `(...)` that holds its `<<` has closed, as in `(cat <<E)`;
- a body with no delimiter line runs to the end of the text and raises no error for that. The text inside an unquoted `$(...)` is checked on its own, and a lone `)` in a body (`1) first`) cuts that text short, before the delimiter line;
- the scan raises an error when the delimiter or a body line is one of the unclear forms listed below for double quotes, and when a backquote pair or a bracket other than a plain `(...)` opened after the `<<` is still open at the newline where the body would start. The shell starts the body there after `x=(`, but not inside `$(...)`, and the scan does not tell every such form apart.

Inside double quotes, the scan raises an error, which blocks the call, where a wrong guess about the end of a body or comment could hide a command:

- the body has no delimiter line, or its `$(...)` closes before the body starts (`"$(cat <<EOF)"`);
- a body line starts with the delimiter and holds a `)` later on (`EOF)"`): bash 5.3 ends the body there and zsh does not;
- the delimiter is empty and unquoted, starts with an unquoted `#`, or holds a `$`, backquote, backslash, or newline once its quotes are removed;
- a comment or here-document is inside both backquotes and double quotes, whichever is outermost;
- a `#` starts a word inside a `((` or `$((` within double quotes: the shell may read the parentheses as nested subshells and the `#` as a comment.

#### Nesting limits

Claude Code cancels a hook that runs too long and lets the tool call go on, so a command that is slow to check could run unguarded. Each unquoted `$(...)` is read again for every one around it, and `bash -c` strings nested inside them multiply that work. Three rules keep a check short:

- the scan raises an error when more than 20 double-quoted strings, backquote pairs, and brackets are open at once. `((` and `$((` count as two;
- each distinct command string is checked once per call, however many readings lead to it;
- a sixth `bash -c` nested inside five others raises an error, since checking stops at that depth and its command string would otherwise go unchecked.

Ordinary commands nest a few levels deep. With these rules the time grows with the length of the command: 100,000 characters inside 15 `$(...)` take under 3 seconds.

#### Known limits

The splitting leaves these known limits, where a command or option the shell uses is not checked:

- commands inside backquotes, or inside a `$(...)` within double quotes, are not looked for;
- unquoted backquotes, `$[...]`, or a pattern group that holds a separator character ends its command early, which hides the options after it: ``git push `a;b` --force``, `git push $[1|2] --force`, `git push origin (a|b) --force`;
- what an expansion yields is not known, so a command word or subcommand is missed when an expansion supplies it or stands before it: `$x git push` with `x` empty, `git $(true) push`;
- a command after a word that is neither a keyword skipped above nor a separator is not looked for: `function f { git push; }`, `coproc git push`, `time git push`, zsh's `repeat 2 git push` and `{ ls; } always { git push; }`. `f() { git push; }` is checked;
- in a comment the scan keeps (in backquotes or two subshells opened as `((`, both outside double quotes, or directly after the `)` of a `case` pattern in an unquoted `$(...)`), an apostrophe can pair with one in a later kept comment and hide the commands between them, and a trailing backslash joins the next line to the comment;
- in `$'...'`, an escape that bash and zsh read differently stays as written: `\cJ` is a newline in bash only, and zsh drops the backslash of an escape it does not know, so it runs `git $'pu\sh'` as `git push`;
- a group in a `[[ ... ]]` word that follows no separate operator is not read as a pattern, so zsh runs the push in `[[ a=~(#b) ]]; git push`;
- a contrived `[[ ... ]]` with a `#` and unbalanced brackets in a group that follows no operator can leave the scan with the wrong brackets open: it drops a bracket after the `#` as part of a comment, then takes a later `#` for a comment when the shell does not. zsh runs the push in `[[ a(#(`, newline, `))# ]];git push`;
- zsh's `>!` is read as bash reads it, with `!` as the target, so in `>! log git push` the guard takes `log` for the command word;
- outside double quotes, a here-document inside backquotes, `${...}`, an extended pattern, or two subshells opened as `((` is not followed, so an apostrophe in its body can pair with a later one and hide a command between them;
- a here-document started inside the body of another one outside double quotes (`bash <<E` holding `cat <<F`) is not followed either, so an apostrophe in the inner body can pair with a later one in the outer body;
- a here-document in two subshells opened as `((` or `$((` inside double quotes is taken for a shift, so quotes in its body can hide a command in the same way;
- macOS's bash 3.2 reads quotes and parentheses in the body of a here-document inside a quoted `$(...)` as part of the command, so a body written for it can close the `$(...)` early and run a command the guard takes for body text. With an unquoted delimiter, a body line ending in a backslash can do the same. The guard follows bash 5.3 and zsh;
- outside double quotes, a body line starting with `#` is dropped as a comment, though in a here-document with an unquoted delimiter the shell runs a `$(...)` on that line;
- a `case` pattern inside a quoted command substitution: in `echo "$(case x in x) echo "b # c";; esac)"; git push`, the pattern's lone `)` closes the `$(` early in the scan, so the `#` is taken for a comment and the push is allowed. In an unquoted `$(...)` such a pattern hides the options after the substitution: `git commit -m $(case x in x) echo b;; esac) --amend`.

### Tracker index

The tracker index, `reference/trackers.json`, holds one entry per tracker adapter (HLD, *Trackers*). The guard is its first script reader: every write command an entry lists is reporter-only. Pull request and CI commands are not tracker operations, so their rules stay in the table above, and so does the method parsing for `gh api`, a command whose arguments decide whether it reads or writes.

The file is a JSON object keyed by tracker name, the value `identity.tracker` takes:

```json
{
  "github": {
    "skill": "forge-github-gh",
    "operations": {
      "read_issue":     {"access": "read",  "commands": ["gh issue view", "gh api", "gh pr view"]},
      "search_related": {"access": "read",  "commands": ["gh issue list", "gh pr list"]},
      "file_issue":     {"access": "write", "commands": ["gh issue create"]},
      "comment_issue":  {"access": "write", "commands": ["gh issue comment"]}
    }
  }
}
```

`skill` names the adapter skill. Each operation has an `access` of `read` or `write` and the commands it runs, each written as its command word and subcommand words. A command part matches a write command when its command word (by basename) equals the command's first word and the words after it begin with the command's remaining words. A command whose arguments decide read or write, such as `gh api`, is never listed as a write command: listing it would make its reads reporter-only too.

The guard takes the write commands of every entry, not only the workstream's own tracker's: a tracker write is the reporter's whichever tracker the workstream uses, and `identity.tracker` is `null` in a workstream with no issue. It reads the file on each shell call, so an edited index applies at the next call. An index that is missing, is not valid JSON, or does not have the shape above blocks the shell call with `TRACKER_INDEX_INVALID`, naming the file: without it the guard cannot tell which commands are tracker writes, and allowing them would hand every agent the tracker.

The guard reads the index from its own directory, as the adapter finds `guard_core.py`, so an install never depends on the checkout. `reference/scripts/trackers.json` is a link to `reference/trackers.json`, so every copy of the scripts directory, the Commander skill's included, carries the index beside `guard_core.py` with no installer step of its own.

### 6. Everything else

Read tools, search tools, and other calls pass after checks 1 and 2.

## Adapter Contract

`guard_paths.py` reads the hook input JSON from stdin and maps it:

| Hook input | Guard input |
|---|---|
| `agent_type` | acting agent |
| `agent_id` | circuit-breaker key |
| `session_id` | workstream lookup and circuit-breaker key |
| `cwd` | path resolution and repository lookup |
| `scratchpad_dir` | scratchpad target |
| `tool_name` `Write`, `Edit` → `tool_input.file_path`; `NotebookEdit` → `tool_input.notebook_path` | write target |
| `tool_name` `Bash` → `tool_input.command` | command |
| `tool_name` `Bash` → `tool_input.run_in_background` | background: `true` unless the field is missing, `null`, or `false` |

On allow it exits `0` with no output. On block it writes the reason to stderr and exits `2`, which blocks the call and shows the reason to the agent.

The hook runs whichever `python3` is first on the session's `PATH`, which need not be the one that ran the installer. For a call by a Forge agent, when that Python is older than 3.11, the adapter blocks the call with `PYTHON_TOO_OLD` before importing `guard_core.py`. The scope check before it uses nothing newer than the oldest `python3` a machine is likely to have.

The adapter imports `guard_core.py` from its own directory, where the installer places both.

The installer registers the adapter under `PreToolUse` with no matcher, so every tool is covered by the kill switch and circuit breaker.

An adapter that cannot start, crashes, or runs past the hook timeout gives no answer. In a plain-files install the hook carries `onFailure: block`, so Claude Code 2.1.295 or later blocks the call. The plugin's hook does not: it fires in every session, and a missing `python3` would then block the user's own tool calls. There, the nesting limits keep a check short, and the router refuses the result of a dispatch in which the guard never ran; a single call whose check fails still goes through.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Who is guarded | Only `agent_type` starting with `forge-` | Every session | The plugin's hook fires in every session; guarding the user's own sessions would break their normal work. Frontmatter hooks fire only in Forge agents, and the check costs nothing there. |
| Evidence the guard ran | Each guarded call adds its agent to `envelopes/<dispatch_id>.guard.json` | A field in `state.json`; a bare marker file; a log of every call | `state.json` has one writer, the router. A list of agents lets the router check that the dispatched agent itself was guarded, not just some nested agent. A per-call log grows without bound for no extra check. |
| Concurrent record updates | `flock` on a lock file beside the record | Accept a lost persona name; one record file per agent | Parallel personas would otherwise race; a lock is a few lines of standard library, while per-agent files make the router list a directory. |
| Record before kill switch | Find the workstream and write the record, then check the kill switch | Kill switch first, as the cheapest check | A kill-switch block with no record surfaces later as `GUARD_INACTIVE`, hiding the real cause; the workstream scan costs little. |
| Python too old | Block Forge agents' calls with `PYTHON_TOO_OLD` | Let the import fail and block as an internal error; allow the call | A named reason tells the user what to fix; allowing would run the agent unguarded. |
| Finding `guard_core.py` | The adapter's own directory | A path into the Forge checkout | An install never depends on the checkout staying in place. |
| Failure mode | Block on internal error, for Forge agents only; unparseable input passes | Allow on error; block unparseable input | A guard that fails open removes every rule exactly when something is wrong. Input that cannot be parsed cannot be attributed to a Forge agent, and blocking it would stop the user's own sessions over a harness bug. |
| Finding the workstream | Match the hook's `session_id` to the lock's `holder_session` | `FORGE_WORKSTREAM` environment variable; current branch | The lock already records the owning session; environment variables cannot be set per subagent, and the branch does not identify an explicitly named workstream. |
| Circuit-breaker rule | Four identical calls in a row by one agent | Four identical calls in total | Agents legitimately repeat calls like `git status` across a task; consecutive repeats are the loop signal. |
| Background shell calls | Block every one by a Forge agent | Block only test commands; also block test calls without a long timeout | Whether a call asks for the background is a fact the guard can read exactly. Which command runs tests is not: spokes discover and narrow test commands. No Forge role needs a background call. |
| Branch movement | No Forge agent may check out, switch, merge, or add worktrees | Allow the publisher to merge | Moving HEAD to another branch breaks drift tracking for the workstream; a local merge into `main` is left to the user. |
| Wrapped and prefixed commands | Unwrap `env`, assignments, `sh`/`bash`/`zsh -c`, and git global options before matching, and compare command words by basename | Match only the first word as written; also unwrap `command`, `exec`, `nohup`, `time`, `xargs` | `git -C . push`, `env X=1 git push`, `bash -c "git push"`, and `/usr/bin/git push` are the obvious ways around a first-word match; handling them costs a few lines. The rarer wrappers, `$(which git)`, `eval`, scripts, and the user's `gh` aliases and extensions stay outside what a command parser can cover. |
| Shell command coverage | Only git and gh commands that publish, rewrite history, or act externally | Parse redirects and file-writing commands | No parser covers every way a shell can write a file; the router's HEAD checks and the gate catch file changes afterward, while outward and destructive actions cannot be undone afterward. |
| Shell syntax around a command | Skip keywords and redirects on the split words, and reuse the brackets the comment scan tracks | Teach the scan command positions and each shell construct; look for `git` and `gh` at every word; block any command holding a construct the guard does not read; a shell parser library | Most of this is about words, which need no more scan state. Looking at every word blocks `echo then git push` and `grep -rn git push`, and still misses `--amend` after a `$(...)`. Blocking unread constructs stops ordinary one-line `if`, `for`, and `$(...)` commands. A parser library breaks the HLD's standard-library rule and would have to follow zsh as well as bash; it is the one to revisit if such gaps keep turning up. |
| Unquoted expansions | Add readings to the split at every separator | Replace that split with the outer command and the inner text | With only the two new readings, `$(true) git push` would pass: its outer command starts with the placeholder. |
| `#` comments | Drop what the shell treats as a comment, found by a scan that tracks quotes and brackets | Turn off `shlex` comments and check comment text too; look only at the character before the `#`; a full shell parser | Checking comment text blocks harmless comments such as `# first; git push`, and an apostrophe in a comment (`# don't`) opens a quote that either blocks the call or, paired with one in a later comment, hides the commands between them. The character before the `#` cannot tell `${x/ #/}` from a comment, so the rest of that line would go unchecked. A full parser is a large dependency or a large amount of code for the few cases the scan misses. |
| A `#` the scan cannot place | Keep the text and check it | Drop it as a comment | A false block costs the agent a reworded command; a dropped command is a push or merge nobody checked. |
| A `#` after a `)` that closes nothing or a plain `(...)` | Read a comment, but block the call when an earlier `$(...)` or similar held `case`, `<<`, or `#` | Always read a comment; check for `case` only; track `case` statements and here-documents in the scan | Always reading a comment hides the push in `echo $(case x in x) echo b;; esac)#b; git push`. A lone `)` in a here-document body closes the `$(` early just as a `case` pattern does, and so can a `)` near a `#` the scan misreads, so checking for `case` only still hides pushes. Tracking them needs command positions and here-document bodies in the scan. The cost is a false block of `a)# note` or `(cmd)# note` after such a bracket, which a space before the `#` avoids. |
| A `#` in a `[[ ... ]]` pattern group that may be a real comment | Block the call when a newline follows the `#` anywhere | Keep the text; block unless the `[[ ... ]]` closes on the `#`'s line; block only when the rest of the `#`'s line holds an open quote; follow comments inside each `$(...)` of a pattern | Kept text lets an apostrophe in the comment hide a push on a later line. A `]]` on the line can itself be in the comment, as in `=(: # don't ) ]]`. Brackets in a comment mislead the scan as quotes do, so looking only for an open quote still hides pushes. Following the comments needs more scan state for a form that is rare. The newline test depends on none of these, and an agent avoids the block by keeping the pattern in a variable. |
| Where a `[[ ... ]]` ends | At a `]]` with no more brackets open than at the `[[` | At the next `]]`; ignore inner words only while a pattern is open | A `]]` inside a `$(...)` is an argument there. Taken for the end, it hides the push in `[[ "$(echo ]])" =~ (b)(#d) ]]; git push`, where it comes before any pattern. |
| Quoted or escaped separators | Ordinary words of their command | Split on every token whose text is a separator, quoted or not | Splitting there hides the options after the word (`git push ";" --force`) and blocks harmless text (`echo ';' git push`). |
| Redirects | Drop them wherever they stand in a command | Drop only those before the command word | `git >/dev/null push` runs a push just as `>/dev/null git push` does, and one rule for every position is no more code. |
| Escapes in `$'...'` | Decode those bash and zsh read alike | Leave every escape as written; follow one shell for the rest | An undecoded `\n` joins two commands into one and hides the second. Where the shells differ, either reading can hide a command the other runs, and such escapes are rare in a command. |
| Here-documents outside double quotes | Read body lines as commands, and block the call when a quote or bracket opened in the body is still open at its end | Skip the body; read body lines as commands with no check at the end; close what the body left open and go on | `bash <<EOF` runs its body, so it cannot be skipped. With no check, `don't` in a body and `it's` in a later comment hide a push between them. Going on after an unclosed quote leaves the body lines after that quote unchecked. The false blocks are cheap to work around: pass the text in a file. |
| Slow checks | Limit the nesting, and check each command string once | A time limit inside the guard; a higher limit alone | Time grows with nesting, and no ordinary command comes near 20 levels. A time limit makes the answer depend on the machine's load. A limit alone still lets `bash -c` strings inside `$(...)` multiply the work. |
| More than five nested `bash -c` | Block the call | Allow the innermost string unchecked; no limit | Left unchecked, `git push` inside six `bash -c` would pass. No ordinary command nests so many. |
| Here-documents in a quoted `$(...)` | Pass the body over as text up to its delimiter line | Read body lines like the rest of the substitution; treat every apostrophe inside a quoted `$(...)` as literal | Commit messages and pull request bodies are commonly written this way. Reading their quotes blocks a message holding one `don't`, and two such messages hide a push between them. Literal apostrophes everywhere would leave the bracket in `"$(grep '(' f)"` open. |
| A quoted here-document whose end is unclear | Block the call | Pick one shell's reading | bash 5.3 and zsh end some bodies at different lines, so either reading can hide a command from the guard that the other shell runs. An agent avoids the block by putting the delimiter alone on its line. |
| Bodies bash 3.2 reads differently | A known limit | Block every body holding a bracket, quote, or backslash; block only the shapes seen to end the `$(...)` early | The broad rule stops many ordinary commit messages and pull request bodies. The narrow one rests on observed behavior, so other shapes may remain. Either protects little, since commands inside a quoted `$(...)` are not looked for in any shell. Reopen it if Forge agents come to run commands under bash 3.2. |
| A guard hook that gives no answer | Block the call in plain-files installs only | Block in both install modes; block in neither | The plain-files hook runs only in Forge agents. The plugin's runs in every session, and the guard must not stop the user's own work. |
| Block mechanism | Exit `2` with the reason on stderr | JSON `permissionDecision: deny` | Both block; exit `2` keeps the adapter to a few lines. |
| Spoke memory writes | Each spoke writes only its own partition | Spokes write any partition | Enforces the memory partition rules at the point of writing. |
| Who may write `proposal.md` | `forge-planner` during a `forge-planner` dispatch with mode `propose` | `forge-planner` at any time; any agent in an idea or triage workstream | Only the propose dispatch produces a proposal; tying the write to it keeps a planner in another mode, or one whose dispatch was replaced, from changing the text the reporter will send. |
| Who may write `shape.md` | `forge-planner` during a `forge-planner` dispatch with mode `shape` or `repair` | `forge-planner` at any time; mode `shape` only | The shape dispatch writes the shaping the user approves, and a planner repair applies the shaping fixes a finding or ruling routes to the planner. Tying the write to those two keeps a propose dispatch, or a planner left running after its dispatch was replaced, from changing the shaping a build without spec work runs on; `shape` alone would leave a planner repair unable to apply its fix. |
| Worktree writes in idea and triage workstreams | Blocked for every agent while `identity.flow` is `idea` or `triage` | Blocked only during a propose dispatch | The HLD's promise is about the workstream, not one dispatch: keyed on the flow, it also holds between dispatches and for any agent, at the same cost. |
| Commits in idea and triage workstreams | Left to the router's `WORKTREE_MOVED` check | Block `git commit` in those flows | With worktree writes blocked there is nothing to commit, and a commit made anyway moves `HEAD`, which the router stops on before reading the result. A `git commit` rule would miss the other ways to make one (a script running git, `git cherry-pick`), so it would add a rule without closing the gap. |
| Issue and label writes no role uses | Nobody | `forge-reporter` only | Every reporter write sends text the user approved; these send nothing the user saw. A role that needs one gets it as a tracker index operation. |
| Tracker write rules | Every write command of every tracker index entry is reporter-only; pull request, CI, and `gh api` rules stay in code | All `gh` rules in code; only the workstream's own tracker entry | The HLD has the index entry state its tracker's rules, so a new adapter brings its writes as data. Pull requests and CI are GitHub-only and not tracker operations. A write is the reporter's whatever tracker the workstream uses, and many workstreams have none. |
| Where the guard finds the index | Its own directory, through a `reference/scripts/trackers.json` link | Moving the file into `reference/scripts/`; an installer step copying it; a path into the checkout | The link keeps the index at the `reference/` root where the HLD places it, and the installer's copy of the scripts directory already resolves links, so no install step changes. A checkout path breaks when the checkout moves. |
| Unreadable tracker index | Block the shell call with `TRACKER_INDEX_INVALID` | Fall back to built-in write commands; allow | A named reason tells the user what to fix; a built-in fallback would be the code-held list the index replaces, and allowing hands the tracker to every agent. |
| `gh` built-in aliases | Map `issue new`, `pr new`, `repo new` to `create` before every `gh` rule and the tracker index match (gh 2.106) | List the aliases as tracker index commands; no mapping | The mapping covers `gh pr new` and `gh repo new`, which are not tracker operations, and keeps commands the adapter never runs out of the index. The mapping is read from gh 2.106, so a built-in alias a later release adds is not mapped until it is listed. |
| User `gh` aliases and extensions | No rule | Block a `gh` part whose first word is not a built-in top-level command | An allowlist ties the guard to one `gh` release and blocks every extension until listed; a user alias is set up by the user on their own machine, the same class as `eval`. |
| `gh` flags before the subcommand words | Blocked | Skip `gh`'s global flags, as for `git` | `gh` accepts flags anywhere before the subcommand words, and which ones take a value depends on the subcommand, so a flag-skipping parser guesses wrong on some flag and reads its value as the subcommand. Forge's own commands never put a flag there. |

## Open Questions & Future Decisions

### Resolved
1. ✅ Hook input carries `agent_type` and `agent_id` inside subagents, and settings-level hooks fire inside subagents (Claude Code hooks documentation).
2. ✅ Plugin agents report `agent_type` as `forge:forge-<role>` (second sandbox probe).

### Deferred
1. `gh pr checkout` (and its built-in alias `gh pr co`) moves `HEAD` to a pull request's branch, as `git checkout` does, and no rule blocks it; the router's HEAD checks catch it afterward. A rule for it belongs beside the branch-movement rules.
2. The workstream lookup assumes a subagent's hook input carries the Hub's `session_id`, the same value the Hub reads from its environment and stores as `holder_session`. The first test of the adapter confirms this against a real session; if it does not hold, the lookup key changes before any other guard work lands.

## References

- `docs/high-level-design.md` — guardrails, *Scripts over prompts*, *Stop over guess*, *Trackers*, *Investigating before building*.
- forge-github-gh design (`docs/intent/forge-github-gh/`) — the `gh` commands Forge runs and where their flags go.
- Router design (`docs/intent/router/`) — `WORKTREE_MOVED` in idea and triage workstreams.
- Spoke protocol design (`docs/intent/spokes/protocol/`) — `run-tests`, which waits for tests and reuses the command check.
- Gates design (`docs/intent/gates/`) — path classes and test patterns.
- Workstream state design (`docs/intent/workstream-state/`) — lock fields and the state directory layout.
- Forge memory design (`docs/intent/forge-memory/`) — partition ownership.
- Installer design (`docs/intent/installer/`) — how each install mode registers the hook.
- Claude Code hooks documentation — `PreToolUse` input, `agent_type`, exit code `2`, timeouts, `onFailure`.
