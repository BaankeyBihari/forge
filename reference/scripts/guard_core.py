#!/usr/bin/env python3
"""CLI-neutral guard decisions for Forge agents' tool calls.

Design: docs/intent/guard/guard-design.md. Specs: docs/intent/guard/guard-specs.md.

decide(call) takes the acting agent and the call (agent_type, agent_id, session_id, cwd,
scratchpad_dir, tool_name, tool_input, plus `target` for write tools, or `command` and
`background` for shell calls) and returns {"allow": bool, "code": str | None, "reason": str}.
Each CLI adapter maps its own hook input onto this shape.
"""

import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import resolve_state  # noqa: E402
import verify_gate  # noqa: E402

WRITE_TOOLS = {"Write", "Edit", "NotebookEdit"}
BUILDERS = {"forge-spec-writer", "forge-qa", "forge-dev"}
CLASS_OWNER = {"test": "forge-qa", "plan": "forge-spec-writer", "production": "forge-dev"}
PARTITION_OWNER = {"planner": "forge-planner", "spec-writer": "forge-spec-writer",
                   "qa": "forge-qa", "dev": "forge-dev",
                   "verifier": "forge-verifier", "reviewer": "forge-reviewer", "scout": "forge-scout"}
PUNCTUATION = set(";&|()<>")
# Stand-ins for quoted or escaped punctuation, so shlex's tokens show which characters separate or redirect.
HIDE = str.maketrans({c: chr(0xE000 + i) for i, c in enumerate(";&|()\n<>")})
SHOW = str.maketrans({chr(0xE000 + i): c for i, c in enumerate(";&|()\n<>")})
# Reads a punctuation token as redirect operators (group 1) and single separator characters.
# `<(` and `>(` start a process substitution, so their `<` and `>` separate.
PIECE = re.compile(r"(&>>\||&>>|&>\||&>|>>\||>>&|>>|>&\||>&|>\||<<<|<<|<>|<&|<(?!\()|>(?!\())|.")
# `2>` and `{fd}>`: the descriptor belongs to the redirect when it is its whole word.
DESCRIPTOR = re.compile(r"(?:^|(?<=[\s;&|()<>]))(?<!\\[ \t])(?:\d+|\{[A-Za-z_]\w*\})(?=[<>])")
WORD_END = " \t\n;&|()<>"  # ends a word, for finding `[[`, `]]`, and pattern operators
SPECIAL = set(WORD_END) | set("\\#'\"`{}[]$=?*+@!")  # any other character only goes on a word
# The escapes of $'...' that bash and zsh read alike.
ESCAPE = re.compile(r"""\\(?:([abeEfnrtv\\'"?])|([0-7]{1,3})|x([0-9A-Fa-f]{1,2})|u([0-9A-Fa-f]{1,4})"""
                    r"""|U([0-9A-Fa-f]{1,8}))""")
ESCAPED = dict(zip("abeEfnrtv\\'\"?", "\a\b\x1b\x1b\f\n\r\t\v\\'\"?", strict=True))
KEYWORDS = {"if", "then", "elif", "else", "while", "until", "do", "{", "!"}
GIT_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
GIT_FORBIDDEN = {"merge", "checkout", "switch", "worktree", "rebase", "reset", "clean", "stash", "restore",
                 "update-ref", "filter-branch"}
PUSH_FORBIDDEN = {"--force", "-f", "--force-with-lease", "--mirror", "--delete"}
GH_REPORTER = {("pr", "create"), ("pr", "edit"), ("pr", "review"), ("pr", "comment")}
GH_FIELD_FLAGS = {"-f", "-F", "--field", "--raw-field", "--input"}
GH_NEVER = {("issue", a) for a in ("edit", "close", "reopen", "delete", "transfer", "lock", "unlock", "pin",
                                   "unpin", "develop", "artifact")} | \
    {("label", a) for a in ("create", "edit", "delete", "clone")}
GH_NEW = {"issue", "pr", "repo"}
FINGERPRINT_TTL = 24 * 3600
MAX_OPEN = 20  # quotes and brackets open at once
MAX_SHELLS = 5  # command strings checked inside one another
# @spec GUARD-TRK-004, GUARD-TRK-005, GUARD-TRK-006
TRACKER_INDEX = "trackers.json"


def allow():
    return {"allow": True, "code": None, "reason": ""}


def block(code, reason):
    return {"allow": False, "code": code, "reason": reason}


def _inside(path, root):
    return root is not None and (path == root or path.startswith(root.rstrip(os.sep) + os.sep))


def _real(path):
    return os.path.realpath(path) if path else None


# --------------------------------------------------------------- workstream


# @spec GUARD-WS-001
def find_workstream(checkout, session_id):
    """(state_dir, state) of the workstream whose lock holder is this session, or None."""
    base = checkout.repo_dir()
    if not base.is_dir():
        return None
    matches = []
    for lock_path in sorted(base.glob("*/lock.json")):
        lock = resolve_state.read_lock(lock_path.parent)
        if lock and lock.get("holder_session") == session_id:
            state, err = resolve_state.load_state(lock_path.parent / "state.json")
            if not err:
                matches.append((lock_path.parent, state))
    for sd, state in matches:  # prefer the workstream whose worktree contains cwd
        if _inside(checkout.root, _real((state.get("identity") or {}).get("worktree_path"))):
            return sd, state
    return matches[0] if matches else None


# ------------------------------------------------------------- guard record


# @spec GUARD-REC-001, GUARD-REC-003, GUARD-REC-004, GUARD-REC-005, GUARD-REC-006
def record_guard(agent, sd, state):
    """Adds agent to envelopes/<dispatch_id>.guard.json while a dispatch is out: evidence the guard ran."""
    d = (state.get("lifecycle") or {}).get("dispatched")
    if not d:
        return
    env = Path(sd) / "envelopes"
    env.mkdir(parents=True, exist_ok=True)
    path = env / f"{d.get('dispatch_id')}.guard.json"
    with open(env / f"{d.get('dispatch_id')}.guard.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # released when the file closes
        try:
            agents = json.loads(path.read_text()).get("agents")
        except (FileNotFoundError, ValueError, AttributeError):
            agents = None
        if not (isinstance(agents, list) and all(isinstance(a, str) for a in agents)):
            agents = []
        if agent not in agents:
            resolve_state.write_json_atomic(path, {"agents": agents + [agent]})


# ---------------------------------------------------------- circuit breaker


# @spec GUARD-DUP-001, GUARD-DUP-002, GUARD-DUP-003
def duplicate_check(call):
    guard_dir = resolve_state.forge_home() / "guard"
    now = time.time()
    if guard_dir.is_dir():
        for d in guard_dir.iterdir():
            if d.is_dir() and now - d.stat().st_mtime > FINGERPRINT_TTL:
                shutil.rmtree(d, ignore_errors=True)
    canonical = json.dumps(call.get("tool_input"), sort_keys=True, separators=(",", ":"))
    fingerprint = f"{call.get('tool_name')}:{hashlib.sha256(canonical.encode()).hexdigest()}"
    safe = lambda s: re.sub(r"[^A-Za-z0-9._-]", "_", str(s or "none"))  # noqa: E731
    path = guard_dir / safe(call.get("session_id")) / f"{safe(call.get('agent_id'))}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        history = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        history = []
    repeated = len(history) >= 3 and all(f == fingerprint for f in history[-3:])
    resolve_state.write_json_atomic(path, (history + [fingerprint])[-3:])
    if repeated:
        return block("DUPLICATE_CALL", "this is the fourth identical call in a row; change approach or stop")
    return None


# ------------------------------------------------------------- write targets


# @spec GUARD-WRITE-001, GUARD-WRITE-002, GUARD-WRITE-003, GUARD-WRITE-004, GUARD-WRITE-005
# @spec GUARD-WRITE-006, GUARD-WRITE-007, GUARD-WRITE-008, GUARD-WRITE-009, GUARD-WRITE-010, GUARD-WRITE-011
# @spec GUARD-WRITE-012
def check_write(agent, call, sd, state):
    target = _real(os.path.join(call.get("cwd") or ".", call["target"]))
    if agent.startswith("forge-council-"):
        return block("BOUNDARY_VIOLATION", f"council personas may not write files ({target})")
    worktree = _real((state.get("identity") or {}).get("worktree_path"))
    sd = _real(str(sd))
    d = (state.get("lifecycle") or {}).get("dispatched")
    if _inside(target, worktree):
        if (state.get("identity") or {}).get("flow") in ("idea", "triage"):
            return block("BOUNDARY_VIOLATION", f"{target}: idea and triage workstreams write nothing in the worktree")
        rel = os.path.relpath(target, worktree).replace(os.sep, "/")
        cls = verify_gate.classify_path(rel, (state.get("config") or {}).get("test_patterns"))
        if CLASS_OWNER[cls] == agent:
            return None
        reason = f"{target} is a {cls} path; only {CLASS_OWNER[cls]} may write it"
        if agent == "forge-dev" and cls == "test":
            reason += ". Stop and return TEST_CHANGE_REQUESTED with the change you need."
        return block("BOUNDARY_VIOLATION", reason)
    for part, owner in PARTITION_OWNER.items():
        if _inside(target, os.path.join(sd, "memory", part)):
            return None if agent == owner else block(
                "BOUNDARY_VIOLATION", f"memory/{part} belongs to {owner} ({target})")
    for sub, owner in (("scout", "forge-scout"), ("council", "forge-council")):
        if _inside(target, os.path.join(sd, sub)):
            return None if agent == owner else block("BOUNDARY_VIOLATION", f"{sub}/ belongs to {owner} ({target})")
    modes = {"proposal.md": ("propose",), "shape.md": ("shape", "repair")}
    for name, allowed in modes.items():
        if target == os.path.join(sd, name) and agent == "forge-planner" and d \
                and d.get("agent") == "forge-planner" and d.get("mode") in allowed:
            return None
    if d and agent == d.get("agent") and target == os.path.join(sd, "envelopes", f"{d.get('dispatch_id')}.json"):
        return None
    if _inside(target, _real(call.get("scratchpad_dir"))):
        return None
    return block("BOUNDARY_VIOLATION", f"{target} is outside every place {agent} may write")


# ------------------------------------------------------------------ commands


def _past_continuations(command, j):
    while command.startswith("\\\n", j):
        j += 2
    return j


def _delimiter(command, j):
    """(delimiter, strip_tabs, quoted) of the here-document whose `<<` ends before j."""
    j = _past_continuations(command, j)
    strip_tabs = command[j:j + 1] == "-"
    j = _past_continuations(command, j + strip_tabs)
    while command[j:j + 1] in (" ", "\t"):
        j = _past_continuations(command, j + 1)
    if command[j:j + 1] == "#":
        raise ValueError("here-document delimiter starts with #")
    word, quote, quoted = "", "", False
    while j < len(command):
        c = command[j]
        if not quote and c in " \t\n;&|<>()":
            break
        if c == quote:
            quote = ""
        elif not quote and c in "'\"":
            quote, quoted = c, True
        elif c == "\\" and quote != "'" and (not quote or command[j + 1:j + 2] in ("$", "`", '"', "\\", "\n")):
            if command[j + 1:j + 2] != "\n":
                word, quoted = word + command[j + 1:j + 2], True
            j += 1
        else:
            word += c
        j += 1
    if not (word or quoted) or set(word) & set("$`\\\n"):
        raise ValueError("here-document delimiter is not a plain word")
    return word, strip_tabs, quoted


def _body_end(command, i, delimiter, strip_tabs, quoted):
    """Index of the newline, or end of command, that ends the delimiter line of the body at i; None without one."""
    while i < len(command):
        line, end = "", i - 1
        while True:  # one line; an unquoted delimiter joins continued lines first
            start = end + 1
            end = command.find("\n", start)
            end = len(command) if end < 0 else end
            line += command[start:end]
            if quoted or end == len(command) or (len(line) - len(line.rstrip("\\"))) % 2 == 0:
                break
            line = line[:-1]
        if strip_tabs:
            line = line.lstrip("\t")
        if line == delimiter:
            return end
        if line.startswith(delimiter) and ")" in line[len(delimiter):]:
            raise ValueError("here-document body line starts with the delimiter and holds a )")
        i = end + 1
    return None


def _unescape(match):
    char, octal, *hexes = match.groups()
    if char:
        return ESCAPED[char]
    if octal:
        return chr(int(octal, 8) & 0xFF)
    code = int("".join(filter(None, hexes)), 16)
    return chr(code) if code <= sys.maxunicode else match[0]


def _scan(command, follow=True):
    """(command for shlex, spans of the unquoted expansions).

    For shlex, continued lines are joined, comments and descriptors dropped, quoted punctuation
    hidden, and $'...' and $"..." strings read. A span (start, body, end, follow) marks an outermost
    `$(...)`, `${...}`, or process substitution outside double quotes; its follow says whether
    here-documents outside double quotes are followed inside it.

    One pass that tracks quotes and open brackets. Every decision about an opener looks back at
    `prev`, never ahead, so a continued line cannot split a two-character opener such as `$(`.
    A here-document inside a quoted `$(...)` has its body passed over as text. Outside double quotes
    the body is read as commands, and what it opens must close by the end of its delimiter line.
    """
    out, spans = [], []
    # open constructs as [closer, kind, pending here-documents, body start, expansion start or
    # None]; kind is the closer for quotes, ${ and $[, else "sub" $(,
    # "paren" (, "proc" <( >( =(, "arith" ((, or "ext" @( and every other ( of a pattern
    stack = []
    # last unquoted, unescaped character; "w" inside a word; "" at the start; ")" after a plain (...); "))" after a `)`
    # that closes nothing
    prev = ""
    unsure = False  # a bracket other than a plain (...) that may have closed early was popped
    word_at = at = 0
    cond = False  # inside a [[ ]]
    cond_depth = 0  # open brackets at the [[
    operator = False  # the next word is a pattern
    pattern = None  # (open brackets at its start, its start)
    heres = []  # here-documents outside double quotes whose bodies have not started: (<<, delimiter)
    bodies = []  # (start, end) of their bodies still being read
    body_until = 0  # where the last of those bodies ends
    buried = set()  # body starts of the brackets opened inside one
    missing = set()  # here-documents with no delimiter line, so each is searched for only once
    i, n = 0, len(command)

    def check_open():
        if len(stack) > MAX_OPEN:
            raise ValueError("too many quotes and brackets open at once")
        while bodies and i >= bodies[0][1]:
            start, end = bodies.pop(0)
            # past the end: a single-quoted string ran out of the body
            if i > end or any(f[3] > start for f in stack):
                raise ValueError("a quote or bracket in a here-document body is still open at its end")

    while i < n:
        check_open()
        prev_at, at = at, i
        c = command[i]
        i += 1
        if c not in SPECIAL and not operator:  # the short way through most of a long command
            out.append(c)
            prev = "w"
            continue
        quoted = any(f[0] == '"' for f in stack)
        # inside double quotes, not counting ${ and $[ within them
        in_dq = next((f[0] for f in reversed(stack) if f[0] not in "}]"), None) == '"'
        top = stack[-1][0] if stack else None
        # the innermost $( that is inside double quotes
        first_dq = next((k for k, f in enumerate(stack) if f[0] == '"'), len(stack))
        qsub = next((k for k in range(len(stack) - 1, first_dq, -1) if stack[k][1] == "sub"), None)
        # kinds open since the innermost double quote, and whether backquotes and quotes are both open
        since_dq = {f[1] for f in stack[next((k for k in reversed(range(len(stack))) if stack[k][0] == '"'), 0):]}
        mixed = quoted and any(f[0] == "`" for f in stack) and not since_dq & {"}", "]", "arith", "ext"}
        if c in WORD_END and not in_dq:
            word = command[word_at:at].replace("\\\n", "")
            word_at = i
            if not pattern or len(stack) <= pattern[0]:  # words inside a pattern's brackets change nothing
                if word == "[[" and not cond:
                    cond, cond_depth = True, len(stack)
                elif word == "]]" and len(stack) <= cond_depth:
                    cond, operator, pattern = False, False, None
                elif word in ("=~", "==", "=", "!=") and cond:
                    operator = True
                if pattern and c in " \t\n":
                    pattern = None
        if operator and c not in " \t\n#" and not command.startswith("\\\n", at):
            operator, pattern = False, (len(stack), at)
        if c == "\\" and i < n:
            if command[i] != "\n":
                out.append(c + command[i].translate(HIDE))
                prev = "w"
            else:
                at = prev_at  # so prev_at looks past continued lines
            i += 1
            continue
        starts_word = prev in ("", " ", "\t", "\n", ";", "&", "|", "(", ")", "))", "<", ">")
        # a # in a pattern group or ((...)) after a [[ may be a real comment that hides a later line
        if c == "#" and not in_dq and (starts_word or command[prev_at:at].replace("\\\n", "") == ")") \
                and any(f[1] in ("ext", "arith") for f in stack[qsub or 0:]) \
                and "[[" in command[:at].replace("\\\n", "") and "\n" in command[i:]:
            raise ValueError("cannot tell whether a # in a [[ ]] pattern starts a comment")
        if c == "#" and not in_dq and starts_word:
            if mixed or (quoted and "arith" in since_dq):
                raise ValueError("cannot tell where a comment inside double quotes ends")
            end = command.find("\n", i)
            # in a quoted $( only what is open inside it keeps a comment; one with no newline stays
            inside = stack if qsub is None else stack[qsub:]
            if all(f[1] in ("sub", "paren", "proc") for f in inside):
                if prev in (")", "))") and unsure:
                    raise ValueError("cannot tell whether a # after this ) starts a comment")
                if qsub is None or (end >= 0 and all(f[0] != "`" for f in stack)):
                    i = n if end < 0 else end
                    continue
        if c == "'" and not in_dq:  # read the whole string; in $'...' a \' does not end it
            ansi, body = prev == "$", ""
            while i < n and command[i] != "'":
                step = 2 if ansi and command[i] == "\\" else 1
                body += command[i:i + step]
                i += step
            if ansi and not quoted:
                out.pop()  # the $
                body = ESCAPE.sub(_unescape, body).split("\0")[0]
            body = body.translate(HIDE)
            if quoted:  # within a shlex double-quoted string
                body = "'" + body.replace("\\", "\\\\").replace('"', '\\"')
            else:
                body = "'" + body.replace("'", "'\\''")
            out.append(body + command[i:i + 1])
            i += 1
            prev = "w"
            continue
        after = "w"
        if c == '"':
            if prev == "$" and not quoted:
                out.pop()  # $"..." reads as "..."
            if top == '"':
                stack.pop()
            else:
                stack.append(['"', '"', [], i, None])
            if quoted and (top != '"' or any(f[0] == '"' for f in stack)):
                c = '\\"'  # a nested quote must not end shlex's string
        elif c == "`":
            opened = next((k for k, f in enumerate(stack) if f[0] == "`"), None)
            if opened is None:
                stack.append(["`", "`", [], i, None])
            else:
                del stack[opened:]
        elif c == "(" and (not in_dq or prev == "$"):
            extended = prev != "" and prev in "?*+@!"
            kind = "ext" if extended else "sub" if prev == "$" else "proc" if prev in ("<", ">", "=") else "paren"
            if pattern is not None and prev != "$":
                kind = "ext"
            opener = prev == "$" or prev in ("<", ">", "=") and (not pattern or prev_at >= pattern[1])
            # the = of =( stays outside its span, so `x=(...)` is still read as an assignment
            start = (at if prev == "=" else prev_at) if opener and not quoted else None
            if prev == "(":  # (( reads as arithmetic, both parentheses
                kind = stack[-1][1] = "arith"
            if at < body_until:
                buried.add(i)
            stack.append([")", kind, [], i, start])
            after = "("
        elif c == "{" and prev == "$":
            stack.append(["}", "}", [], i, None if quoted else prev_at])
        elif c == "[" and (prev == "$" or top == "]"):
            stack.append(["]", "]", [], i, None])
        elif c in ")}]" and c == top:
            _, kind, pending, body_at, start = stack.pop()
            if pending:
                raise ValueError("$( closes before its here-document body starts")
            if start is not None:
                inside = follow and body_at not in buried \
                    and all(k in ("sub", "paren", "proc") for k in [kind, *(f[1] for f in stack)])
                spans.append((start, body_at, i, inside))
            if kind == "paren":
                after = ")"
            elif c == ")" and any(t in command[body_at:at].replace("\\\n", "") for t in ("case", "<<", "#")):
                unsure = True
        elif c == ")":
            after = "))"  # closes nothing, as at the end of a case pattern
        elif c == "$":
            after = "w" if prev == "$" else "$"  # $$ is a variable
        elif c == "<" and prev == "<" and not in_dq:
            j = _past_continuations(command, i)
            if command[j:j + 1] == "<":
                after = "w"  # <<<
            else:
                after = c
                if mixed:
                    raise ValueError("cannot tell where a here-document inside double quotes ends")
                # in arithmetic << is a shift, and in ${ } it is plain text
                if qsub is not None and not {f[1] for f in stack[qsub:]} & {"}", "]", "arith"}:
                    stack[qsub][2].append(_delimiter(command, i))
                elif follow and not quoted and at >= body_until and all(f[1] in ("sub", "paren", "proc") for f in stack):
                    heres.append((at, _delimiter(command, i)))
                if not quoted and command[j:j + 1] == "-":
                    i = j + 1  # <<- is one operator; shlex would give its - to the next word
        elif c in " \t\n;&|<>=?*+@!":
            after = c
        if quoted:
            out.append(c.translate(HIDE))
        else:
            out.append(" ; " if c == "\n" else c)
        prev = after
        if c == "\n" and not in_dq and heres:  # the bodies outside double quotes start here
            start = i
            for opened, here in heres:
                if any(f[3] > opened and f[1] != "paren" for f in stack):
                    raise ValueError("cannot tell where a here-document body starts")
                # after a backslash, an earlier search may have joined this line to the one before
                if here in missing and command[start - 2:start - 1] != "\\":
                    continue
                end = _body_end(command, start, *here)
                if end is None:  # perhaps a shift, as in a[1<<2]: later here-documents are still followed
                    missing.add(here)
                    continue
                bodies.append((start, end))
                body_until, start = end, end + 1
            heres.clear()
        # the newline that starts the bodies: unquoted, and in the substitution that holds the <<
        if c == "\n" and not in_dq and qsub is not None and stack[qsub][2] \
                and all(f[1] != "sub" for f in stack[qsub + 1:]):
            start = i
            for here in stack[qsub][2]:
                end = _body_end(command, start, *here)
                if end is None:
                    raise ValueError("here-document has no delimiter line")
                start = end + 1
            body = command[i:end].translate(HIDE)
            out.append(body.replace("\\", "\\\\").replace('"', '\\"'))
            stack[qsub][2].clear()
            i, prev = end, "w"
    check_open()
    if any(f[2] for f in stack):
        raise ValueError("here-document has no delimiter line")
    outermost = []
    for span in sorted(spans):
        if not outermost or span[0] >= outermost[-1][2]:
            outermost.append(span)
    return DESCRIPTOR.sub("", "".join(out)), outermost


def split_parts(scanned):
    """Words of each part of a scanned command, without its redirects."""
    lexer = shlex.shlex(scanned, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""  # _scan drops comments; shlex would also start one inside a word
    parts, current, target = [], [], False
    for token in lexer:
        if token and set(token) <= PUNCTUATION:
            for piece in PIECE.finditer(token):
                target = bool(piece[1])  # the word after a redirect operator is its target
                if not target and current:
                    parts.append(current)
                    current = []
        elif target:
            target = False
        else:
            current.append(token.translate(SHOW))
    if current:
        parts.append(current)
    return parts


def _readings(command, follow=True):
    """Parts of command as written and, with unquoted expansions, around and inside them."""
    scan = _scan if follow else lambda text: _scan(text, False)
    scanned, spans = scan(command)
    yield from split_parts(scanned)
    if not spans:
        return
    outer, end = "", 0
    for start, _, stop, _ in spans:
        outer, end = outer + command[end:start] + "...", stop
    yield from split_parts(scan(outer + command[end:])[0])
    for _, body, stop, inside in spans:
        yield from _readings(command[body:stop - 1], inside)


def _strip_prefixes(words):
    i = 0
    while i < len(words):
        if words[i] in KEYWORDS or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[i]):
            i += 1
        elif os.path.basename(words[i]) == "env":
            i += 1
            while i < len(words) and (words[i].startswith("-") or "=" in words[i]):
                i += 2 if words[i] in ("-u", "--unset", "-C", "--chdir", "-S", "--split-string") else 1
        else:
            break
    return words[i:]


def _check_git(agent, args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in GIT_VALUE_OPTIONS else 1
    if i >= len(args):
        return None
    sub, rest = args[i], args[i + 1:]
    if sub == "push":
        for a in rest:
            short_force = a.startswith("-") and not a.startswith("--") and "f" in a[1:]
            if a in PUSH_FORBIDDEN or a.startswith("--force") or short_force or a.startswith("+") \
                    or re.match(r"^[^-].*:\+", a):
                return "force, mirror, delete, and + refspec pushes are never allowed"
        if agent != "forge-publisher":
            return "only forge-publisher may push"
    elif sub == "commit":
        if agent not in BUILDERS:
            return "only forge-spec-writer, forge-qa, and forge-dev may commit"
        if "--amend" in rest:
            return "amending rewrites history and breaks drift tracking"
    elif sub in GIT_FORBIDDEN:
        return f"git {sub} is not allowed for Forge agents"
    elif sub == "branch" and any(a in ("-d", "-D", "--delete") or re.match(r"^-[a-zA-Z]*[dD]", a) for a in rest):
        return "deleting branches is not allowed"
    elif sub == "tag" and any(a in ("-d", "--delete") for a in rest):
        return "deleting tags is not allowed"
    return None


def _api_method(rest):
    for i, a in enumerate(rest):
        if a in ("-X", "--method") and i + 1 < len(rest):
            return rest[i + 1].upper()
        if a.startswith("--method="):
            return a.split("=", 1)[1].upper()
        if a.startswith("-X") and len(a) > 2:
            return a[2:].upper()
    return "POST" if any(a in GH_FIELD_FLAGS or a.split("=", 1)[0] in GH_FIELD_FLAGS for a in rest) else "GET"


def _check_gh(agent, args):
    if not args:
        return None
    if args[0].startswith("-") or (len(args) > 1 and args[1].startswith("-") and args[0] != "api"):
        return "gh flags before the subcommand words are not allowed"
    sub = args[0]
    action = args[1] if len(args) > 1 else None
    if (sub, action) in GH_NEVER:
        return f"gh {sub} {action} is not allowed for Forge agents"
    if (sub, action) in GH_REPORTER:
        return None if agent == "forge-reporter" else f"only forge-reporter may run gh {sub} {action}"
    if sub == "api":
        method = _api_method(args[1:])
        if method != "GET" and agent != "forge-reporter":
            return f"only forge-reporter may call gh api with {method}"
        return None
    if (sub, action) == ("run", "rerun"):
        return None if agent == "forge-scout" else "only forge-scout may re-run CI"
    if (sub, action) == ("pr", "merge") or sub == "release" or (sub == "repo" and action not in ("view", "clone")):
        return f"gh {sub} {action or ''} is not allowed for Forge agents".replace("  ", " ")
    return None


def _load_index():
    """Write commands of the tracker index as word lists; raises ValueError naming the file when invalid."""
    path = Path(__file__).parent / TRACKER_INDEX
    try:
        index = json.loads(path.read_text())
        writes = []
        if not isinstance(index, dict):
            raise ValueError
        for entry in index.values():
            if not (isinstance(entry.get("skill"), str) and isinstance(entry.get("operations"), dict)):
                raise ValueError
            for op in entry["operations"].values():
                if not (op.get("access") in ("read", "write") and isinstance(op.get("commands"), list)):
                    raise ValueError
                for c in op["commands"]:
                    if not (isinstance(c, str) and c.split()):
                        raise ValueError
                    if op["access"] == "write":
                        writes.append(c.split())
        return writes
    except (OSError, ValueError, AttributeError) as e:
        raise ValueError(f"tracker index {path} is missing or invalid ({type(e).__name__})") from e


def _check_words(agent, words, depth, writes, seen):
    words = _strip_prefixes(words)
    if not words:
        return None
    name = os.path.basename(words[0])
    if name in ("sh", "bash", "zsh"):
        i = 1
        has_c = False
        while i < len(words) and words[i].startswith("-") and words[i] != "--":
            if not words[i].startswith("--") and "c" in words[i][1:]:
                has_c = True
            i += 1
        if has_c and i < len(words):
            if words[i] in seen:
                return None
            if depth >= MAX_SHELLS:
                raise ValueError("too many nested shell command strings")
            seen.add(words[i])
            return check_command(agent, words[i], depth + 1, writes, seen)
        return None
    original = words
    if name == "gh" and len(words) > 2 and words[1] in GH_NEW and words[2] == "new":
        words = words[:2] + ["create"] + words[3:]
    problem = None
    if name == "git":
        problem = _check_git(agent, words[1:])
    elif name == "gh":
        problem = _check_gh(agent, words[1:])
    if not problem and agent != "forge-reporter" and any(
            name == os.path.basename(w[0]) and words[1:len(w)] == w[1:] and len(words) >= len(w) for w in writes):
        problem = "tracker write commands are for forge-reporter"
    words = original
    if problem:
        return block("COMMAND_NOT_ALLOWED", f"'{shlex.join(words)}': {problem}")
    return None


# @spec GUARD-CMD-001, GUARD-CMD-002, GUARD-CMD-003, GUARD-CMD-004, GUARD-CMD-005, GUARD-CMD-006
# @spec GUARD-CMD-007, GUARD-CMD-008, GUARD-CMD-009, GUARD-CMD-010, GUARD-CMD-011, GUARD-CMD-012
# @spec GUARD-CMD-013, GUARD-CMD-014, GUARD-CMD-015, GUARD-CMD-016, GUARD-TRK-001, GUARD-TRK-002, GUARD-TRK-003
# @spec GUARD-CMD-017, GUARD-CMD-018, GUARD-CMD-019, GUARD-CMD-020, GUARD-CMD-021, GUARD-CMD-022, GUARD-CMD-023
# @spec GUARD-CMD-024, GUARD-CMD-025, GUARD-CMD-026, GUARD-CMD-027, GUARD-CMD-028, GUARD-CMD-029
# @spec GUARD-CMD-030, GUARD-CMD-031, GUARD-CMD-032, GUARD-CMD-033, GUARD-CMD-034, GUARD-CMD-035
# @spec GUARD-CMD-036, GUARD-CMD-037, GUARD-CMD-038, GUARD-CMD-039, GUARD-CMD-040, GUARD-CMD-041
# @spec GUARD-CMD-042, GUARD-CMD-043, GUARD-CMD-044, GUARD-CMD-045, GUARD-CMD-046
def check_command(agent, command, depth=0, writes=(), seen=None):
    seen = set() if seen is None else seen  # command strings already checked in this call
    for words in _readings(command):
        found = _check_words(agent, words, depth, writes, seen)
        if found:
            return found
    return None


def command_block(agent, command):
    """The command check with the tracker index: the block decision, or None."""
    try:
        writes = _load_index()
    except ValueError as e:
        return block("TRACKER_INDEX_INVALID", str(e))
    return check_command(agent, command, 0, writes)


# --------------------------------------------------------------------- entry


# @spec GUARD-ORDER-001, GUARD-KILL-001, GUARD-WS-002, GUARD-REC-002, GUARD-BG-001
def decide(call):
    agent = call.get("agent_type") or ""
    try:
        checkout = resolve_state.Checkout(call.get("cwd") or ".")
    except resolve_state.GitError:
        checkout = None
    found = find_workstream(checkout, call.get("session_id")) if checkout else None
    if found:
        record_guard(agent, *found)  # before any block, so a blocked call still shows the guard ran
    if checkout:
        for root in (checkout.main_root(), checkout.root):
            if Path(root, ".STOP_FORGE").exists():
                return block("KILL_SWITCH", f"{Path(root, '.STOP_FORGE')} exists; Forge agents are stopped")
    if not found:
        return block("NO_ACTIVE_WORKSTREAM", "no Forge workstream in this repository is held by this session")
    sd, state = found
    dup = duplicate_check(call)
    if dup:
        return dup
    tool = call.get("tool_name")
    if tool in WRITE_TOOLS:
        return check_write(agent, call, sd, state) or allow()
    if tool == "Bash" and call.get("background"):
        return block("BACKGROUND_CALL", "Forge agents make every shell call in the foreground; run tests with "
                     "forge_spoke.py run-tests, which does its own waiting")
    if tool == "Bash" and call.get("command") is not None:
        return command_block(agent, call["command"]) or allow()
    return allow()
