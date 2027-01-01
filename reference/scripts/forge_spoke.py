#!/usr/bin/env python3
"""Forge spoke helper: the values a spoke would otherwise copy by hand, from state.json and git.

Design: docs/intent/spokes/protocol/protocol-design.md. Specs: docs/intent/spokes/protocol/protocol-specs.md.

    forge_spoke.py invocation --state PATH --dispatch ID
    forge_spoke.py commit     --state PATH --dispatch ID --message-file FILE [--stage STAGE]
    forge_spoke.py finish     --state PATH --dispatch ID
    forge_spoke.py scope      --state PATH
    forge_spoke.py draft-files  --state PATH --dispatch ID
    forge_spoke.py compare-sent --state PATH --dispatch ID --live FILE [--url URL] [--author LOGIN]

Prints one JSON object with a status and exits 0; a usage error, a file argument that cannot be read, or an
output file that cannot be written exits 2 with the message on stderr.
"""

# @spec SPOKE-PROTO-CLI-006
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import lid_check  # noqa: E402
import next_step  # noqa: E402
import verify_gate  # noqa: E402
from verify_gate import BOUNDARY, classify_path, matches  # noqa: E402

BUILDERS = next_step.BUILDERS
ROUTABLE = next_step.ROUTABLE
AUTO_STAGES = ["LID-S1", "LID-S2", "LID-S3", "LID-S4"]
ESCALATING = {"ERROR", "CONCERNS", "TEST_CHANGE_REQUESTED", "CONTRACT_MISMATCH", "AUDIT_FAILED", "TESTS_FAILED",
              "CI_FAILED", "CHANGES_REQUESTED", "HUMAN_CODE_CHANGE_REQUESTED", "PUBLISH_REFUSED", "MERGE_BLOCKED"}
PUBLISHING = {"PUBLISHED", "MERGE_READY", "MERGE_BLOCKED", "PUBLISH_REFUSED"}
REPORT_FIELDS = {
    "pr_create": {"title": str, "body": str, "base": str, "head": str},
    "pr_update": {"number": int, "title": str, "body": str},
    "pr_review": {"number": int, "commit_id": str, "body": str},
    "issue_create": {"title": str, "body": str},
    "issue_comment": {"issue": str, "body": str},
}


def load_state(path):
    """(state, None) or (None, detail saying why it is unusable)."""
    try:
        text = Path(path).read_text()
    except OSError as e:
        return None, f"state file {path} cannot be read: {e.strerror}"
    try:
        state = json.loads(text)
    except ValueError:
        state = None
    if not isinstance(state, dict):
        return None, f"state file {path} is not a JSON object"
    return state, None


def first_parent_commits(repo, rev_range):
    """[(sha, Forge-Agent or None, [changed paths])] for the first-parent commits in rev_range, oldest first."""
    fmt = "%x1e%H%x1f%(trailers:key=Forge-Agent,valueonly,separator=%x1f)"
    out = repo.out("log", "--first-parent", "--diff-merges=first-parent", "--reverse", "--no-renames",
                   "--name-only", f"--format={fmt}", rev_range)
    commits = []
    for chunk in out.split("\x1e")[1:]:
        header, _, rest = chunk.partition("\n")
        sha, *agents = header.split("\x1f")
        agents = [a.strip() for a in agents if a.strip()]
        commits.append((sha, agents[0] if agents else None, [p for p in rest.splitlines() if p]))
    return commits


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def str_list(v):
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def text(v):
    return isinstance(v, str) and v != ""


def line_pairs(v):
    return isinstance(v, list) and all(isinstance(p, list) and len(p) == 2 and all(map(is_int, p)) for p in v)


def route_list(v):
    return isinstance(v, list) and all(a in ROUTABLE for a in v)


def review_ok(r):
    return (isinstance(r, dict) and r.get("verdict") in ("approve", "request_changes", "comment")
            and isinstance(r.get("body"), str) and isinstance(r.get("comments"), list)
            and all(isinstance(c, dict) and isinstance(c.get("path"), str) and is_int(c.get("line"))
                    and c["line"] > 0 and isinstance(c.get("body"), str) for c in r["comments"]))


def report_ok(r):
    if not isinstance(r, dict) or not isinstance(r.get("kind"), str) or r["kind"] not in REPORT_FIELDS:
        return False
    if not all(is_int(r.get(k)) if t is int else isinstance(r.get(k), t) for k, t in REPORT_FIELDS[r["kind"]].items()):
        return False
    return r["kind"] != "pr_review" or (
        r.get("event") in ("APPROVE", "REQUEST_CHANGES", "COMMENT") and isinstance(r.get("comments"), list)
        and all(isinstance(c, dict) and {"path", "line", "side", "body"} <= c.keys() for c in r["comments"]))


def ruling_problems(ruling, council):
    if not isinstance(ruling, dict):
        return ["ruling must be an object"]
    problems = []
    ref = ruling.get("matrix_ref")
    if not (isinstance(ref, str) and os.path.isabs(ref) and Path(ref).is_file()
            and Path(ref).resolve().is_relative_to(council.resolve())):
        problems.append(f"ruling.matrix_ref must be the absolute path of an existing file under {council}")
    if not isinstance(ruling.get("requires_user"), bool):
        problems.append("ruling.requires_user must be a boolean")
    if not (str_list(ruling.get("panel")) and ruling["panel"]):
        problems.append("ruling.panel must be a non-empty list of strings")
    options = ruling.get("options")
    if not (isinstance(options, list) and options and all(
            isinstance(o, dict) and isinstance(o.get("label"), str) and isinstance(o.get("summary"), str)
            and isinstance(o.get("delta"), str) and route_list(o.get("route_to")) for o in options)):
        problems.append("ruling.options must be a non-empty list of {label, summary, route_to, delta} with string "
                        "label, summary, and delta, and route_to a list of " + ", ".join(ROUTABLE))
        return problems
    labels = [o["label"] for o in options]
    if len(set(labels)) != len(labels):
        problems.append("ruling.options labels must be distinct")
    recommended = next((o for o in options if o["label"] == ruling.get("recommended")), None)
    if recommended is None:
        problems.append("ruling.recommended must be one option's label")
    elif ruling.get("route_to") != recommended["route_to"] or ruling.get("delta") != recommended["delta"]:
        problems.append("ruling.route_to and ruling.delta must equal the recommended option's")
    return problems


# --------------------------------------------------------------------- commands


def envelope_file(sd, name):
    return sd / "envelopes" / name


def write_text(path, value):
    """Write exactly value, in UTF-8 with its line endings unchanged; returns the path as a string."""
    path.write_bytes(value.encode("utf-8"))
    return str(path)


# @spec SPOKE-PROTO-INV-001, SPOKE-PROTO-INV-002, SPOKE-PROTO-INV-003, SPOKE-PROTO-INV-004
# @spec SPOKE-PROTO-INV-005, SPOKE-PROTO-INV-006, SPOKE-PROTO-INV-007
def invocation(state, sd):
    lc = state["lifecycle"]
    invoke, dispatch = lc.get("invoke"), lc["dispatched"]["dispatch_id"]
    if invoke is not None:
        invoke = dict(invoke)
        if invoke.get("notes") is not None:
            invoke["notes"] = write_text(envelope_file(sd, f"{dispatch}.notes.md"), invoke["notes"])
        invoke["user_notes"] = [
            {"awaiting": e.get("awaiting"), "phase": e.get("phase"),
             "path": write_text(envelope_file(sd, f"{dispatch}.user-note-{n}.md"), e["text"])}
            for n, e in enumerate(invoke.get("user_notes") or [], 1)]
    # the rest of state repeats the text of the notes, and long output can be shortened
    shown = {k: state.get(k) for k in ("identity", "config", "anchors", "scope_manifest", "approvals",
                                       "council_decisions")}
    shown["lifecycle"] = {k: lc.get(k) for k in ("spec_work", "after_reconcile")}
    return {"status": "OK", "invoke": invoke, "phase": lc.get("current_phase"), "state": shown}


def _git_in(repo, args, data):
    proc = subprocess.run(["git", *args], cwd=repo.root, input=data, capture_output=True)
    if proc.returncode != 0:
        raise verify_gate.GitError(f"git {' '.join(args)}: {proc.stderr.decode(errors='replace').strip()}")
    return proc.stdout.decode().strip()


def _flip(lines, spec_id, marker):
    """Set spec_id's leading marker in lines (keepends) to marker; False when no line carries the ID."""
    for i, line in enumerate(lines):
        m = lid_check.SPEC_LINE.match(line)
        if m and m.group(2) == spec_id:
            lines[i] = f"- [{marker}]" + line[5:]
            return True
    return False


# @spec SPOKE-PROTO-MARK-001, SPOKE-PROTO-MARK-002, SPOKE-PROTO-MARK-003, SPOKE-PROTO-MARK-006
# @spec SPOKE-PROTO-MARK-007
def _sync_markers(state, repo):
    """Flip workstream spec markers to match the evidence in HEAD plus the index.

    Returns (marked, unmarked, saved) where saved maps each changed spec path to its index entry and
    worktree bytes before the change, for restoring after a failed commit.
    """
    tree = repo.out("write-tree").strip()
    parent = ["-p", "HEAD"] if repo.resolves("HEAD") else []
    probe = repo.out("commit-tree", tree, *parent, "-m", "forge marker probe").strip()
    to_mark, to_unmark = lid_check.marker_changes(state, probe)
    wanted = {**{i: "x" for i in to_mark}, **{i: " " for i in to_unmark}}
    saved = {}
    if not wanted:
        return [], [], saved
    for path in repo.out("ls-files", "-z").split("\0"):
        if not path or not matches(path, lid_check.SPEC_FILES):
            continue
        staged = repo.run("show", f":{path}").stdout.splitlines(keepends=True)
        ids = [i for i in wanted if any(_flip([line], i, wanted[i]) for line in staged)]
        if not ids:
            continue
        mode, sha = repo.out("ls-files", "-s", "--", path).split()[:2]
        file = Path(repo.root) / path
        before = file.read_bytes() if file.exists() else None
        saved[path] = (mode, sha, before)
        for i in ids:
            _flip(staged, i, wanted[i])
        blob = _git_in(repo, ["hash-object", "-w", "--stdin", "--path", path], "".join(staged).encode())
        repo.run("update-index", "--cacheinfo", f"{mode},{blob},{path}")
        if before is not None:
            work = before.decode().splitlines(keepends=True)
            if any([_flip(work, i, wanted[i]) for i in ids]):
                file.write_bytes("".join(work).encode())
    return sorted(to_mark), sorted(to_unmark), saved


def _restore(repo, saved):
    for path, (mode, sha, before) in saved.items():
        repo.run("update-index", "--cacheinfo", f"{mode},{sha},{path}")
        if before is not None:
            (Path(repo.root) / path).write_bytes(before)


# @spec SPOKE-PROTO-COMMIT-001, SPOKE-PROTO-COMMIT-002, SPOKE-PROTO-COMMIT-003, SPOKE-PROTO-COMMIT-004
# @spec SPOKE-PROTO-COMMIT-005, SPOKE-PROTO-COMMIT-007, SPOKE-PROTO-MARK-004, SPOKE-PROTO-MARK-005
def commit(state, repo, message, stage):
    invoke = state["lifecycle"]["invoke"]
    agent = invoke.get("agent")
    if agent not in BUILDERS:
        return {"status": "NOT_A_BUILDER", "detail": f"{agent} does not commit"}
    # strict with notes or user_notes: a revision or a request, whose changes may belong to earlier stages
    labels_stages = invoke.get("mode") == "auto" or (invoke.get("mode") == "strict"
                                                     and (invoke.get("notes") or invoke.get("user_notes")))
    if stage is not None and not (agent == "forge-spec-writer" and labels_stages and stage in AUTO_STAGES):
        return {"status": "STAGE_INVALID",
                "detail": "--stage is for forge-spec-writer in auto mode, or strict mode with notes or user_notes, and names one of "
                + ", ".join(AUTO_STAGES)}
    if repo.run("diff", "--cached", "--quiet", check=False).returncode == 0:
        return {"status": "NOTHING_STAGED"}
    patterns = (state.get("config") or {}).get("test_patterns")
    staged = [p for p in repo.out("diff", "--cached", "--no-renames", "--name-only").splitlines() if p]
    outside = [p for p in staged if classify_path(p, patterns) != BOUNDARY[agent]]
    if outside:
        return {"status": "BOUNDARY_VIOLATION", "paths": outside,
                "detail": f"{agent} may change {BOUNDARY[agent]} paths only"}
    trailers = {"Forge-Agent": agent, "Forge-Stage": stage or invoke.get("stage"), "Forge-Mode": invoke.get("mode"),
                "Forge-Input-SHA": invoke.get("base_sha")}
    args = [arg for key, value in trailers.items() for arg in ("--trailer", f"{key}: {value}")]
    marking = (agent in ("forge-qa", "forge-dev") and invoke.get("mode") in ("full", "repair")
               and (state.get("config") or {}).get("repo_mode") == "LID")
    marked, unmarked, saved = _sync_markers(state, repo) if marking else ([], [], {})
    try:
        repo.run("commit", "-q", "-m", message, *args)
    except verify_gate.GitError:
        _restore(repo, saved)
        raise
    result = {"status": "COMMITTED", "sha": repo.out("rev-parse", "HEAD").strip()}
    if marking:
        result.update(marked=marked, unmarked=unmarked)
    return result


# @spec SPOKE-PROTO-FIN-005, SPOKE-PROTO-FIN-006, SPOKE-PROTO-FIN-007, SPOKE-PROTO-FIN-008, SPOKE-PROTO-FIN-009
# @spec SPOKE-PROTO-FIN-010, SPOKE-PROTO-FIN-011, SPOKE-PROTO-FIN-012, SPOKE-PROTO-FIN-013, SPOKE-PROTO-FIN-014
# @spec SPOKE-PROTO-FIN-015, SPOKE-PROTO-FIN-016, SPOKE-PROTO-FIN-017, SPOKE-PROTO-FIN-018
# @spec SPOKE-PROTO-FIN-023
def envelope_problems(env, state, repo, sd):
    lc = state["lifecycle"]
    d, phase = lc["dispatched"], lc.get("current_phase")
    agent = d.get("agent")
    problems = []
    if not (isinstance(env, dict) and isinstance(env.get("status"), str) and isinstance(env.get("summary"), str)):
        problems.append("the envelope must be a JSON object with a string status and a string summary")
    env = env if isinstance(env, dict) else {}
    status = env["status"] if isinstance(env.get("status"), str) else None

    if status is not None and status != "ERROR" and status not in next_step.accepted_statuses(phase, agent, d.get("mode")):
        problems.append(f"status {status} is not allowed for {agent} in {phase} mode {d.get('mode')}")
    if status != "ERROR":
        if agent in BUILDERS:
            dirty = repo.out("status", "--porcelain", "--untracked-files=normal").strip()
            if dirty:
                problems.append("the worktree has uncommitted changes or untracked files: " + dirty)
        else:
            log = repo.out("log", "--format=%(trailers:key=Forge-Agent,valueonly,separator=%x0a)",
                           f"{d['base_sha']}..HEAD")
            if agent in [a.strip() for a in log.splitlines()]:
                problems.append(f"a commit since {d['base_sha']} carries Forge-Agent {agent}, which does not commit")

    esc = env.get("escalation") if isinstance(env.get("escalation"), dict) else {}
    if status in ESCALATING and not text(esc.get("details")):
        problems.append(f"{status} needs escalation.details, a non-empty string")
    if status == "HUMAN_CODE_CHANGE_REQUESTED":
        paths, ranges = esc.get("paths"), esc.get("ranges")
        if not str_list(paths):
            problems.append("escalation.paths must be a list of strings")
        elif not (isinstance(ranges, dict) and all(line_pairs(ranges.get(p)) for p in paths)):
            problems.append("escalation.ranges must map each listed path to a list of [start, end] integer pairs")
    if status == "CHANGES_REQUESTED":
        findings = esc.get("findings")
        if not (isinstance(findings, list) and findings and all(
                isinstance(f, dict) and f.get("route_to") in ROUTABLE and text(f.get("detail")) for f in findings)):
            problems.append("escalation.findings must be a non-empty list of {route_to, detail} with route_to one "
                            "of " + ", ".join(ROUTABLE) + " and a non-empty string detail")

    scope = env.get("scope") if isinstance(env.get("scope"), dict) else {}
    repair_scope = status == "REPAIR_COMMITTED" and "assigned" in scope
    if (status == "READY_FOR_QA" or (repair_scope and agent in ("forge-planner", "forge-spec-writer"))) \
            and not str_list(scope.get("assigned")):
        problems.append("scope.assigned must be a list of strings")
    patterns = (state.get("config") or {}).get("test_patterns")
    if repair_scope and agent == "forge-planner":  # @spec SPOKE-PROTO-FIN-022
        if lc.get("spec_work") is not False:
            problems.append("scope.assigned is for a planner repair in a build without spec work only")
        elif str_list(scope.get("assigned")) and next_step.scope_problem(scope["assigned"], patterns):
            problems.append(next_step.scope_problem(scope["assigned"], patterns))
    if status == "SHAPE_READY":  # @spec SPOKE-PROTO-FIN-021
        problem = next_step.spec_call_problem(env, patterns)
        if problem:
            problems.append(problem)
    if status in ("PARTIAL_REMAINING", "NOTHING_REMAINING") or (status == "PASS" and phase == "RECONCILE"):
        assigned = (state.get("scope_manifest") or {}).get("assigned") or []
        done, left = scope.get("completed"), scope.get("remaining")
        if not (str_list(done) and str_list(left) and sorted(done + left) == sorted(set(assigned))):
            problems.append("scope.completed and scope.remaining must be lists of strings that together hold each "
                            "pattern of scope_manifest.assigned exactly once")

    if status == "COUNCIL_RULING":
        problems += ruling_problems(env.get("ruling"), sd / "council")
    if status in PUBLISHING and env.get("publish_target") != lc["invoke"].get("mode"):
        problems.append(f"publish_target must be {lc['invoke'].get('mode')}")
    if status == "PR_REVIEW_READY" and not review_ok(env.get("review")):
        problems.append("review must be {verdict, body, comments} with verdict approve, request_changes, or "
                        "comment, a string body, and comments a list of {path, line, body}")
    if status == "REPORT_DRAFTED" and not report_ok(env.get("report")):
        problems.append("report must be a well-formed pr_create, pr_update, or pr_review draft")
    report = env.get("report") if isinstance(env.get("report"), dict) else {}
    if status == "REPORT_SENT" and not text(report.get("url")):
        problems.append("report.url must be a non-empty string")
    if status == "REPORT_SENT":
        draft_id = drafted_report(state)[0]
        rec = comparison_record(sd, draft_id) if draft_id else None
        if not (rec and rec.get("dispatch_id") == d.get("dispatch_id") and rec.get("match") is True
                and rec.get("url") == report.get("url")):
            problems.append("REPORT_SENT needs compare-sent to have returned MATCH for report.url in this dispatch")
    return problems


# @spec SPOKE-PROTO-FIN-001, SPOKE-PROTO-FIN-002, SPOKE-PROTO-FIN-003, SPOKE-PROTO-FIN-004
# @spec SPOKE-PROTO-FIN-019, SPOKE-PROTO-FIN-020
def finish(state, repo, sd):
    d = state["lifecycle"]["dispatched"]
    path = sd / "envelopes" / f"{d['dispatch_id']}.json"
    if not path.is_file():
        return {"status": "ENVELOPE_MISSING", "path": str(path)}
    try:
        env = json.loads(path.read_text())
    except ValueError:
        env = None
    problems = envelope_problems(env, state, repo, sd)
    if problems:
        return {"status": "INVALID", "problems": problems}
    agent, base = d["agent"], d["base_sha"]
    if agent in BUILDERS:
        head_sha = repo.out("rev-parse", "HEAD").strip()
        touched = sorted({p for _, a, paths in first_parent_commits(repo, f"{base}..{head_sha}") if a == agent
                          for p in paths})
    else:
        head_sha, touched = base, []
    env.update(dispatch_id=d["dispatch_id"], agent=agent, head_sha=head_sha, files_touched=touched)
    path.write_text(json.dumps(env, indent=2) + "\n")
    return {"status": "FINISHED"}


# @spec SPOKE-PROTO-SCOPE-001, SPOKE-PROTO-SCOPE-002, SPOKE-PROTO-SCOPE-003, SPOKE-PROTO-SCOPE-004
# @spec SPOKE-PROTO-SCOPE-005
def scope(state, repo):
    manifest = state.get("scope_manifest") or {}
    patterns = (state.get("config") or {}).get("test_patterns")
    plan_base = (state.get("anchors") or {}).get("plan_base_sha")
    tracked = repo.out("ls-tree", "-r", "--name-only", "HEAD").splitlines()
    commits = first_parent_commits(repo, f"{plan_base}..HEAD") if plan_base else []
    entries = []
    for pattern in manifest.get("assigned") or []:
        hits = []
        for sha, agent, paths in commits:
            matching = [p for p in paths if matches(p, pattern)]
            if matching:
                hits.append({"sha": sha, "kind": "forge" if agent else "human", "agent": agent, "paths": matching})
        entries.append({"pattern": pattern,
                        "files": [{"path": p, "class": classify_path(p, patterns)} for p in tracked
                                  if matches(p, pattern)],
                        "commits": hits})
    return {"status": "OK", "patterns": entries, "completed": manifest.get("completed"),
            "remaining": manifest.get("remaining")}


# @spec SPOKE-PROTO-FILES-001
def drafted_report(state):
    """(draft's dispatch ID, report, None), or (None, None, detail saying why there is no draft)."""
    refs = (state["lifecycle"].get("invoke") or {}).get("context_refs") or []
    if not refs:
        return None, None, "context_refs is empty"
    try:
        env = json.loads(Path(refs[0]).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, None, f"{refs[0]} cannot be read as JSON: {e}"
    if not (isinstance(env, dict) and env.get("status") == "REPORT_DRAFTED" and report_ok(env.get("report"))):
        return None, None, f"{refs[0]} is not a REPORT_DRAFTED envelope with a well-formed report"
    return env.get("dispatch_id") or Path(refs[0]).stem, env["report"], None


def record_file(sd, draft_id):
    return envelope_file(sd, f"{draft_id}.compared.json")


def comparison_record(sd, draft_id):
    try:
        rec = json.loads(record_file(sd, draft_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


# @spec SPOKE-PROTO-FILES-002, SPOKE-PROTO-FILES-003, SPOKE-PROTO-FILES-004, SPOKE-PROTO-FILES-005
# @spec SPOKE-PROTO-FILES-006, SPOKE-PROTO-FILES-007, SPOKE-PROTO-FILES-008, SPOKE-PROTO-FILES-009
def draft_files(state, sd):
    draft_id, report, detail = drafted_report(state)
    if report is None:
        return {"status": "NO_DRAFT", "detail": detail}
    dispatch, kind = state["lifecycle"]["dispatched"]["dispatch_id"], report["kind"]
    contents = {}
    if "title" in REPORT_FIELDS[kind]:
        contents["title"] = ("title.txt", report["title"])
    contents["body"] = ("body.md", report["body"])
    if kind == "pr_review":
        payload = {k: report[k] for k in ("commit_id", "event", "body", "comments")}
        contents["review"] = ("review.json", json.dumps(payload))
    files = {key: write_text(envelope_file(sd, f"{dispatch}.{name}"), value)
             for key, (name, value) in contents.items()}
    rec = comparison_record(sd, draft_id)
    # event is checked by report_ok but is not one of REPORT_FIELDS
    has = [*REPORT_FIELDS[kind], *(["event"] if kind == "pr_review" else [])]
    return {"status": "OK", "kind": kind, "files": files,
            "compared": None if rec is None else {"url": rec.get("url"), "match": rec.get("match")},
            **{k: report[k] for k in ("number", "base", "head", "commit_id", "event", "issue") if k in has}}


def _items(value):
    """The live items of one JSON value; ValueError for anything but objects and lists of them."""
    if isinstance(value, list):
        for v in value:
            yield from _items(v)
    elif not isinstance(value, dict):
        raise ValueError(f"expected an object or a list, found {type(value).__name__}")
    elif isinstance(value.get("reviews"), list):
        yield from _items(value["reviews"])
    else:
        yield value


# @spec SPOKE-PROTO-SENT-002, SPOKE-PROTO-SENT-003
def live_items(data):
    """The items of zero or more JSON values written one after another; ValueError when data is not that."""
    rest, items, decoder = data.decode("utf-8").strip(), [], json.JSONDecoder()
    while rest:
        value, end = decoder.raw_decode(rest)
        items += _items(value)
        rest = rest[end:].lstrip()
    return items


# @spec SPOKE-PROTO-SENT-004
def _live_url(item):
    return item.get("html_url") or item.get("url")


# @spec SPOKE-PROTO-SENT-005
def _same(live, drafted):
    def norm(v):
        return str("" if v is None else v).replace("\r\n", "\n").rstrip()

    return norm(live) == norm(drafted)


# @spec SPOKE-PROTO-SENT-007, SPOKE-PROTO-SENT-008, SPOKE-PROTO-SENT-009, SPOKE-PROTO-SENT-011
# @spec SPOKE-PROTO-SENT-012
def _earlier_send(items, report, author):
    kind = report["kind"]
    if kind == "pr_create":
        return next(iter(items), None)
    if kind == "pr_update":
        return next((i for i in items if all(_same(i.get(k), report[k]) for k in ("title", "body"))), None)
    hits = [i for i in items if _same(i.get("body"), report["body"])]
    if kind == "pr_review":
        hits = [i for i in hits if (i.get("user") or {}).get("login") == author
                and i.get("commit_id") == report["commit_id"]]
    if kind == "issue_create":
        return max(hits, key=lambda i: i.get("number") or 0, default=None)
    return hits[-1] if hits else None


# @spec SPOKE-PROTO-SENT-001, SPOKE-PROTO-SENT-006, SPOKE-PROTO-SENT-010, SPOKE-PROTO-SENT-013
# @spec SPOKE-PROTO-SENT-014, SPOKE-PROTO-SENT-015, SPOKE-PROTO-SENT-016, SPOKE-PROTO-SENT-017
def compare_sent(state, sd, live, url, author):
    if (state["lifecycle"].get("invoke") or {}).get("mode") != "send":
        return {"status": "NO_DRAFT", "detail": "compare-sent is for a send dispatch"}
    draft_id, report, detail = drafted_report(state)
    if report is None:
        return {"status": "NO_DRAFT", "detail": detail}
    if url is None and author is None and report["kind"] == "pr_review":
        raise ValueError("--author is required to search for an earlier pr_review send")
    data = Path(live).read_bytes()
    try:
        items = live_items(data)
    except (ValueError, RecursionError) as e:
        return {"status": "LIVE_INVALID", "detail": f"{live}: {e}"}
    if url is None:
        item = _earlier_send(items, report, author)
    else:
        item = next((i for i in items if _live_url(i) == url), None)
    if item is None:
        return {"status": "NOT_FOUND"}
    compared = ("title", "body") if "title" in REPORT_FIELDS[report["kind"]] else ("body",)
    parts = [k for k in compared if not _same(item.get(k), report[k])]
    record = {"dispatch_id": state["lifecycle"]["dispatched"]["dispatch_id"], "url": _live_url(item),
              "match": not parts, "parts": parts}
    write_text(record_file(sd, draft_id), json.dumps(record))
    result = {"status": "DIFFERS" if parts else "MATCH", "url": record["url"]}
    if parts:
        result["parts"] = parts
    return result


# --------------------------------------------------------------------------- CLI


# @spec SPOKE-PROTO-CLI-001, SPOKE-PROTO-CLI-002, SPOKE-PROTO-CLI-003, SPOKE-PROTO-CLI-004, SPOKE-PROTO-CLI-005
# @spec SPOKE-PROTO-CLI-007
# @spec SPOKE-PROTO-COMMIT-006
def main(argv=None):
    parser = argparse.ArgumentParser(prog="forge_spoke.py")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("invocation", "commit", "finish", "scope", "draft-files", "compare-sent"):
        p = sub.add_parser(name)
        p.add_argument("--state", required=True)
        if name != "scope":
            p.add_argument("--dispatch", required=True)
        if name == "commit":
            p.add_argument("--message-file", required=True)
            p.add_argument("--stage")
        if name == "compare-sent":
            p.add_argument("--live", required=True)
            p.add_argument("--url")
            p.add_argument("--author")
    args = parser.parse_args(argv)  # exits 2 on usage errors
    message = None
    if args.command == "commit":
        try:
            message = Path(args.message_file).read_text()
        except (OSError, ValueError) as e:
            parser.error(f"cannot read --message-file {args.message_file}: {e}")
        if not message.strip():
            parser.error(f"--message-file {args.message_file} is empty")

    state, detail = load_state(args.state)
    if state is None:
        result = {"status": "STATE_INVALID", "detail": detail}
    elif args.command != "scope" and (((state.get("lifecycle") or {}).get("dispatched") or {})
                                      .get("dispatch_id") != args.dispatch):
        result = {"status": "NOT_DISPATCHED", "detail": f"dispatch {args.dispatch} is not outstanding"}
    else:
        sd = Path(args.state).resolve().parent
        try:
            if args.command == "invocation":
                result = invocation(state, sd)
            elif args.command == "draft-files":
                result = draft_files(state, sd)
            elif args.command == "compare-sent":
                result = compare_sent(state, sd, args.live, args.url, args.author)
            else:
                repo = verify_gate.Repo(state["identity"]["worktree_path"])
                if args.command == "commit":
                    result = commit(state, repo, message, args.stage)
                elif args.command == "finish":
                    result = finish(state, repo, sd)
                else:
                    result = scope(state, repo)
        except (verify_gate.GitError, OSError, ValueError) as e:
            print(f"forge_spoke.py: {e}", file=sys.stderr)
            return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
