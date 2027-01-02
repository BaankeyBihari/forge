#!/usr/bin/env python3
"""Forge router: the only place Forge decides what happens next.

Design: docs/intent/router/router-design.md. Specs: docs/intent/router/router-specs.md.

    next_step.py --holder-pid PID --holder-session ID [--workstream SLUG] [--event FILE|-] [--dry-run]

Each call: kill switch, wake, apply the event, handle drift, check for a dirty tree, dispatch.
Prints one JSON decision and exits 0; a non-zero exit is a usage error.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import lid_check  # noqa: E402
import resolve_state  # noqa: E402
import verify_gate  # noqa: E402

BUILDERS = ["forge-spec-writer", "forge-qa", "forge-dev"]  # the agents that commit
ROUTABLE = ["forge-planner", *BUILDERS]  # repair targets, in arrow order
MODES = resolve_state.MODES
STAGE_PAUSE_MODES = {"collab-plan", "collab"}  # plan approval after every stage; strict planner
TWO_PASS_MODES = {"collab-code", "collab"}  # skeleton/stub pass, with edit windows after both
POST_QA_WINDOW_MODES = {"collab-qa", "collab-code", "collab"}
DEV_FULL_WINDOW_MODES = {"collab-dev"}
NON_COMMITTING = {"forge-verifier", "forge-reviewer", "forge-scout", "forge-council", "forge-reporter",
                  "forge-publisher", "forge-planner"}
VERIFIER_PHASES = {"POST_PLAN", "PRE_QA", "PRE_DEV", "POST_QA", "VERIFY_FINAL", "RECONCILE"}
DIRTY_OK = {"forge-scout", "forge-reporter"}
PLAN_STAGES = [f"PLAN_S{n}" for n in range(1, 5)]
MUTATING = set(PLAN_STAGES) | {"PLAN", "QA_SKEL", "DEV_STUB", "QA_FULL", "DEV_FULL", "REPAIR"}

ALLOWED = {
    "RECON": {"OK"},
    "PROPOSE": {"PROPOSAL_READY", "CONCERNS"},
    "SHAPE": {"SHAPE_READY", "CONCERNS"},
    "PLAN": {"READY_FOR_QA", "CONCERNS"},
    "POST_PLAN": {"PASS", "AUDIT_FAILED"},
    "PRE_QA": {"PARTIAL_REMAINING", "NOTHING_REMAINING"},
    "PRE_DEV": {"PARTIAL_REMAINING", "NOTHING_REMAINING"},
    "QA_SKEL": {"SKELETON_COMMITTED", "CONTRACT_MISMATCH", "HUMAN_CODE_CHANGE_REQUESTED"},
    "DEV_STUB": {"STUBS_COMMITTED", "TEST_CHANGE_REQUESTED", "CONTRACT_MISMATCH", "HUMAN_CODE_CHANGE_REQUESTED"},
    "QA_FULL": {"TESTS_COMMITTED", "CONTRACT_MISMATCH", "HUMAN_CODE_CHANGE_REQUESTED"},
    "POST_QA": {"PASS", "AUDIT_FAILED"},
    "DEV_FULL": {"IMPLEMENTATION_COMPLETE", "TEST_CHANGE_REQUESTED", "CONTRACT_MISMATCH",
                 "HUMAN_CODE_CHANGE_REQUESTED"},
    "VERIFY_FINAL": {"PASS", "AUDIT_FAILED", "TESTS_FAILED"},
    "REVIEW_INTERNAL": {"REVIEW_APPROVED", "CHANGES_REQUESTED"},
    "PUBLISH": {"PUBLISHED", "MERGE_READY", "MERGE_BLOCKED", "PUBLISH_REFUSED"},
    "CI_WATCH": {"CI_GREEN", "CI_FAILED", "CI_NONE"},
    "REPORT": {"REPORT_DRAFTED", "REPORT_SENT"},
    "RECONCILE": {"PASS"},
    "COUNCIL": {"COUNCIL_RULING"},
    "REPAIR": {"REPAIR_COMMITTED", "CONTRACT_MISMATCH", "HUMAN_CODE_CHANGE_REQUESTED"},
    "PR_FETCH": {"OK"},
    "PR_REVIEW": {"PR_REVIEW_READY"},
}
for _stage in PLAN_STAGES:
    ALLOWED[_stage] = {"STAGE_COMPLETE", "READY_FOR_QA", "CONCERNS"}


# @spec ROUTE-ENV-012, ROUTE-ENV-014
def accepted_statuses(phase, agent, mode):
    """Statuses besides ERROR accepted from a dispatch of agent in mode; forge_spoke.py imports this."""
    excluded = set()
    if mode == "strict" and phase in PLAN_STAGES[:3]:
        excluded.add("READY_FOR_QA")
    if phase == "PLAN_S4" or mode == "auto":
        excluded.add("STAGE_COMPLETE")
    excluded |= {"draft": {"REPORT_SENT"}, "send": {"REPORT_DRAFTED"}}.get(mode, set())
    if agent in ("forge-planner", "forge-spec-writer"):
        excluded.add("HUMAN_CODE_CHANGE_REQUESTED")
    if phase == "REPAIR" and agent != "forge-qa":
        excluded.add("CONTRACT_MISMATCH")
    return ALLOWED.get(phase, set()) - excluded

PANELS = {
    "CONCERNS": ["pm", "architect", "critic"],
    "TEST_CHANGE_REQUESTED": ["senior-dev", "architect"],
    "CONTRACT_MISMATCH": ["senior-dev", "architect"],
    "AUDIT_FAILED": ["architect", "senior-dev"],
    "TESTS_FAILED": ["debugger", "senior-dev"],
    "CI_FAILED": ["debugger", "senior-dev"],
}
BLOCKER_KINDS = set(PANELS) | {"CHANGES_REQUESTED"}

PAUSES = {
    "plan_approval": (["approve", "revise"], "Approve the plan, or revise it with notes?"),
    "edit_window": (["continue"], "Make any edits you want, commit them, then continue."),
    "publish_approval": (["approve", "hold"], "Publish? Approve with option push or merge, or hold."),
    "manual_merge": (["done"], "Merge the branch into its base branch yourself, then answer done."),
    "report_approval": (["approve", "revise", "skip"], "Send this report, revise it, or skip it?"),
    "ci_none": (["approve", "wait"], "No CI runs found. Close the workstream, or wait and watch again?"),
    "council_signoff": (["approve", "reject"], "Approve one of the council's options, or reject with notes?"),
    "findings_signoff": (["approve"], "Review findings route to the planner or spec writer. Approve the repairs?"),
    "human_code_approval": (["approve", "reject"], "An agent asks to change human-authored lines. Approve?"),
    "dirty_tree": (["checkpoint", "stash"], "The working tree has uncommitted changes. Checkpoint or stash them."),
    "agent_error": (["retry"], "An agent returned ERROR. Retry?"),
    "attempt_limit": (["retry", "stop"], "This step has repeated three times. Retry or stop?"),
    "promotion": (["promote", "close"], "The report is filed. Promote the proposal to a build workstream, or close?"),
}
STUDY_FLOWS = ("idea", "triage")


# @spec ROUTE-IDEA-007, ROUTE-IDEA-008, ROUTE-IDEA-013, ROUTE-IDEA-014, ROUTE-DRIFT-011
def options_of(study, kind):
    """The answers a pause of this kind offers in this workstream's flow."""
    options = list(PAUSES[kind][0])
    if study:
        if kind == "report_approval":
            options = ["approve", "revise", "replan"]
        elif kind == "council_signoff":
            options.append("leave_open")
        elif kind == "dirty_tree":
            options = ["stash"]
    return options


def stop(status, detail="", write=True):
    return {"kind": "stop", "status": status, "detail": detail, "write": write}


def goto(phase, **opts):
    return {"kind": "dispatch", "phase": phase, "opts": opts}


def pause(kind, phase, payload=None, question=None, context_refs=None):
    return {"kind": "pause", "awaiting": kind, "phase": phase, "payload": payload or {},
            "question": question, "context_refs": context_refs or []}


def close(promote=None):
    return {"kind": "close", "promote": promote}


class Ctx:
    def __init__(self, cwd, report, state, dry_run):
        self.report = report
        self.state = state
        self.dry_run = dry_run
        self.sp = Path(report["state_path"])
        self.sd = self.sp.parent
        self.root = report["identity"]["worktree_path"]
        self.lc = state["lifecycle"]
        self.anchors = state["anchors"]
        self.prev_phase = self.lc.get("current_phase")
        self.accounted = set()
        self.extra_drift = []

    def git(self, *args, check=True):
        proc = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True)
        if check and proc.returncode != 0:
            raise resolve_state.GitError(f"git {' '.join(args)}: {proc.stderr.strip()}")
        return proc

    def head(self):
        return self.git("rev-parse", "HEAD").stdout.strip()

    def is_ancestor(self, a, b):
        return self.git("merge-base", "--is-ancestor", a, b, check=False).returncode == 0

    def config(self, key, default=None):
        return (self.state.get("config") or {}).get(key, default)

    @property
    def lid(self):
        return self.config("repo_mode") == "LID"

    @property
    def study(self):
        return self.state["identity"].get("flow") in STUDY_FLOWS

    @property
    def proposal(self):
        return self.sd / "proposal.md"

    @property
    def mode(self):
        return self.config("mode", "collab")


# ------------------------------------------------------------------- dispatch


# @spec ROUTE-SHAPE-004, ROUTE-SHAPE-010, ROUTE-BLK-029
def scope_problem(scope, patterns):
    """None when dev alone can build scope, else one line saying why not. Reads the pattern text only."""
    if not scope:
        return "the scope is empty"
    bad = [p for p in scope if verify_gate.classify_path(p, patterns) != "production"]
    return "test or plan paths are in the scope: " + ", ".join(bad) if bad else None


# @spec ROUTE-SHAPE-012, ROUTE-SHAPE-014, ROUTE-SHAPE-015
def apply_spec_call(ctx, spec_work, **opts):
    ctx.lc["spec_work"] = spec_work
    if spec_work:
        return goto("PLAN_S1" if ctx.lid else "PLAN", **opts)
    approve_plan(ctx)
    ctx.lc["two_pass"] = False
    return goto("DEV_FULL", **opts)


# @spec ROUTE-DISP-009, ROUTE-SHAPE-017, ROUTE-SHAPE-018, ROUTE-SHAPE-019, ROUTE-SHAPE-020
def leading_refs(ctx, agent, phase):
    """The context_refs every such dispatch starts with, in order."""
    task, shape = ctx.sd / "task.md", ctx.sd / "shape.md"
    no_spec = ctx.lc.get("spec_work") is False
    dev = agent == "forge-dev" and no_spec
    head = []
    if (agent in ("forge-planner", "forge-spec-writer") or phase == "REVIEW_INTERNAL" or dev
            or (phase == "RECON" and ctx.study)) and task.is_file():
        head.append(str(task))
    if agent == "forge-spec-writer" and "RECON" in ctx.lc.get("attempts", {}):
        head.append(str(ctx.sd / "scout"))
    if agent == "forge-spec-writer" or dev or (agent == "forge-planner" and ctx.lc.get("shaped")) \
            or (no_spec and phase in ("REVIEW_INTERNAL", "RECONCILE")):
        head.append(str(shape))
    return head


# @spec ROUTE-BUILD-003, ROUTE-MODE-008, ROUTE-SHAPE-001
def agent_and_mode(ctx, phase, opts):
    if phase in PLAN_STAGES:
        if opts.get("agent_mode"):
            return "forge-spec-writer", opts["agent_mode"]
        return "forge-spec-writer", "strict" if ctx.mode in STAGE_PAUSE_MODES else "auto"
    if phase == "RECON" and ctx.study:
        return "forge-scout", ctx.state["identity"]["flow"].upper()
    fixed = {
        "PROPOSE": ("forge-planner", "propose"), "RECON": ("forge-scout", "PRE_PLAN"),
        "SHAPE": ("forge-planner", "shape"), "PLAN": ("forge-spec-writer", "naive"),
        "QA_SKEL": ("forge-qa", "skeleton"), "DEV_STUB": ("forge-dev", "stub"),
        "QA_FULL": ("forge-qa", "full"), "DEV_FULL": ("forge-dev", "full"),
        "REVIEW_INTERNAL": ("forge-reviewer", "internal"), "PR_FETCH": ("forge-scout", "PR_FETCH"),
        "PR_REVIEW": ("forge-reviewer", "external_pr"),
    }
    if phase in fixed:
        return fixed[phase]
    if phase in VERIFIER_PHASES:
        return "forge-verifier", phase
    if phase == "PUBLISH":
        return "forge-publisher", opts.get("mode", "push")
    if phase == "CI_WATCH":
        return "forge-scout", opts.get("mode", "CI_WATCH")
    if phase == "REPORT":
        return "forge-reporter", opts.get("mode", "draft")
    if phase == "COUNCIL":
        return "forge-council", ctx.state["blockers"][-1]["kind"]
    if phase == "REPAIR":
        return ctx.lc["repair_queue"][0]["agent"], "repair"
    raise ValueError(f"no agent for phase {phase}")


# @spec ROUTE-DISP-003
def stage_for(ctx, phase):
    if phase in PLAN_STAGES:
        return f"LID-S{phase[-1]}"
    return {"PLAN": "NAIVE-PLAN", "QA_SKEL": "COLLAB-SKEL", "DEV_STUB": "COLLAB-STUB",
            "QA_FULL": "LID-S5" if ctx.lid else "NAIVE-TESTS", "DEV_FULL": "LID-S6" if ctx.lid else "NAIVE-IMPL",
            "REPAIR": "REPAIR"}.get(phase)


# @spec ROUTE-DISP-001, ROUTE-DISP-002, ROUTE-DISP-004, ROUTE-GUARD-001, ROUTE-GUARD-002, ROUTE-DRIFT-005
# @spec ROUTE-LIMIT-001, ROUTE-LIMIT-002, ROUTE-LIMIT-006, ROUTE-BLK-004, ROUTE-BLK-015
# @spec ROUTE-DISP-005, ROUTE-DISP-006, ROUTE-DISP-007, ROUTE-DRIFT-008, ROUTE-BUILD-033, ROUTE-BLK-021
# @spec ROUTE-DISP-009, ROUTE-IDEA-003, ROUTE-IDEA-005, ROUTE-IDEA-006, ROUTE-IDEA-024, ROUTE-IDEA-026
# @spec ROUTE-IDEA-025, ROUTE-IDEA-027, ROUTE-ERR-003
def dispatch(ctx, phase, opts):
    head = ctx.head()
    if phase == "REVIEW_INTERNAL" and ctx.anchors.get("verifier_pass_sha") != head:
        if opts.get("notes"):  # only a retry gives a review notes; keep them for what follows
            ctx.lc.setdefault("user_notes", []).append(
                {"awaiting": "agent_error", "phase": phase, "text": opts["notes"]})
        phase, opts = "VERIFY_FINAL", {k: v for k, v in opts.items() if k == "user_caused"}
    if phase == "PUBLISH" and not (ctx.anchors.get("verifier_pass_sha") == ctx.anchors.get("reviewer_pass_sha")
                                   == head):
        phase, opts = "VERIFY_FINAL", {k: v for k, v in opts.items() if k == "user_caused"}
    agent, mode = agent_and_mode(ctx, phase, opts)
    pending = {"phase": phase, "opts": opts}
    if ctx.report.get("dirty") and agent not in DIRTY_OK:
        why = " They may be the dispatched agent's unfinished work, or your own edits." \
            if opts.get("redispatch") else ""
        return pause("dirty_tree", phase, {"pending": pending}, context_refs=[],
                     question=PAUSES["dirty_tree"][1] + why + " Paths: " + ", ".join(ctx.report["dirty"]))
    attempts = ctx.lc.setdefault("attempts", {})
    if opts.get("user_caused") or opts.get("new_repair_item") or phase != ctx.prev_phase:
        count = 1
    elif attempts.get(phase, 0) >= 3:
        return pause("attempt_limit", phase, {"pending": pending, "phase": phase})
    else:
        count = attempts.get(phase, 0) + 1
    attempts[phase] = count

    if opts.get("redispatch") and phase == ctx.prev_phase and ctx.lc.get("invoke"):
        # Same invocation as the outstanding dispatch, under a fresh ID and the current HEAD.
        invoke = {**ctx.lc["invoke"], "dispatch_id": uuid.uuid4().hex, "base_sha": head,
                  "user_notes": list(ctx.lc.get("user_notes") or [])}
        kept = {k: v for k, v in (ctx.lc.get("dispatched") or {}).items() if k == "proposal_mtime_ns"}
        ctx.lc["dispatched"] = {"dispatch_id": invoke["dispatch_id"], "agent": agent, "mode": mode, "base_sha": head,
                                **kept}
        ctx.lc["invoke"] = invoke
        return {"kind": "dispatched", "phase": phase, "invoke": invoke}
    refs = list(opts.get("context_refs", []))
    notes = opts.get("notes")
    scope = []
    if phase in ("QA_SKEL", "DEV_STUB", "QA_FULL", "DEV_FULL"):
        scope = list(ctx.state["scope_manifest"].get("remaining", []))
    elif agent == "forge-verifier":
        scope = list(ctx.state["scope_manifest"].get("assigned", []))
    if phase == "REPAIR":
        item = ctx.lc["repair_queue"][0]
        item_refs = list(item.get("context_refs", []))
        notes, refs = item.get("notes"), item_refs + [x for x in refs if x not in item_refs]
    if agent == "forge-dev" and ctx.lc.get("plan_input") and ctx.lc["plan_input"] not in refs:
        refs.append(ctx.lc["plan_input"])  # @spec ROUTE-DISP-012
    if agent == "forge-reporter":
        refs = [ctx.lc.get("report_input")]
        if ctx.study and mode == "draft":
            refs.append(str(ctx.proposal))
    first = leading_refs(ctx, agent, phase)
    refs = first + [x for x in refs if x not in first]
    invoke = {"dispatch_id": uuid.uuid4().hex, "agent": agent, "mode": mode, "state_path": str(ctx.sp),
              "base_sha": head, "assigned_scope": scope, "context_refs": refs, "notes": notes,
              "user_notes": list(ctx.lc.get("user_notes") or [])}  # @spec ROUTE-NOTE-002, ROUTE-NOTE-003
    stage = stage_for(ctx, phase)
    if agent in BUILDERS:
        invoke["stage"] = stage
    if phase == "COUNCIL":
        blocker = ctx.state["blockers"][-1]
        invoke["panel"] = PANELS[blocker["kind"]]
        invoke["context_refs"] = [str(ctx.sd / "council" / f"{blocker['id']}.json")] \
            + blocker.get("context_refs", []) + refs
    invoke["context_refs"] = list(dict.fromkeys(invoke["context_refs"]))  # @spec ROUTE-REPEAT-003
    ctx.lc["dispatched"] = {"dispatch_id": invoke["dispatch_id"], "agent": agent, "mode": mode, "base_sha": head}
    if phase == "PROPOSE":
        ctx.lc["propose_context_refs"] = list(invoke["context_refs"])
        ctx.lc["dispatched"]["proposal_mtime_ns"] = ctx.proposal.stat().st_mtime_ns if ctx.proposal.exists() else None
    ctx.lc["invoke"] = invoke
    ctx.lc["current_phase"] = phase
    if not ctx.anchors.get("last_known_head_sha"):
        ctx.anchors["last_known_head_sha"] = head
    return {"kind": "dispatched", "phase": phase, "invoke": invoke}


# @spec ROUTE-REPEAT-001, ROUTE-DRIFT-012
def carried(phase, opts):
    """What of a dispatch's opts a repeat or a restore keeps; REPAIR takes notes and files from its queue."""
    keys = ("mode", "agent_mode") if phase == "REPAIR" else ("notes", "context_refs", "mode", "agent_mode")
    return {k: opts[k] for k in keys if k in opts}


def invocation_opts(phase, invoke):
    return carried(phase, {**invoke, "agent_mode": invoke.get("mode")})


# @spec ROUTE-REPEAT-001, ROUTE-REPEAT-002, ROUTE-REPEAT-004, ROUTE-REPEAT-005
def repeat(ctx, phase):
    """Run phase again as the latest invocation ran it, under a new ID."""
    invoke = ctx.lc.get("invoke")
    # A stop can leave another phase's invocation behind (attempt_limit answered stop).
    if invoke and invoke.get("agent") == agent_and_mode(ctx, phase, {})[0]:
        return goto(phase, **invocation_opts(phase, invoke))
    return goto(phase)


# ------------------------------------------------------------------- blockers


# @spec ROUTE-BLK-027, ROUTE-BUILD-047
# @spec ROUTE-BLK-001, ROUTE-BLK-002, ROUTE-BLK-003, ROUTE-BLK-013, ROUTE-BLK-014, ROUTE-LIMIT-003
# @spec ROUTE-LIMIT-004, ROUTE-BLK-025
def raise_blocker(ctx, kind, agent, phase, details, findings=None, force=False):
    counts = ctx.lc.setdefault("blocker_counts", {})
    if not force and counts.get(kind, 0) >= 3:
        return pause("attempt_limit", phase, {"blocker": {"kind": kind, "agent": agent, "phase": phase,
                                                          "details": details, "findings": findings}},
                     question=f"A fourth {kind} blocker was raised. Retry or stop?")
    counts[kind] = counts.get(kind, 0) + 1
    # context_refs and notes: the raising dispatch's, for the council dispatch and the ruling's repairs
    # (ROUTE-BLK-001).
    blocker = {"id": f"blk-{uuid.uuid4().hex[:8]}", "kind": kind, "agent": agent, "phase": phase,
               "details": details, "context_refs": list(ctx.lc["invoke"]["context_refs"]),
               "notes": ctx.lc["invoke"].get("notes")}
    ctx.state["blockers"].append(blocker)
    if phase != "REPAIR":
        ctx.lc["resume_phase"] = phase if kind in ("CONCERNS", "TEST_CHANGE_REQUESTED", "CONTRACT_MISMATCH",
                                                   "AUDIT_FAILED") else "VERIFY_FINAL"
    if kind == "CHANGES_REQUESTED":
        by_agent = {}
        for f in findings or []:
            by_agent.setdefault(f.get("route_to"), []).append(f)
        ctx.lc["repair_queue"] = [
            {"agent": a, "notes": "\n".join(str(f.get("detail", "")) for f in by_agent[a]),
             "context_refs": [], "findings": by_agent[a], "blocker_id": blocker["id"]}
            for a in ROUTABLE if a in by_agent
        ]
        intent = by_agent.get("forge-planner", []) + by_agent.get("forge-spec-writer", [])
        if intent:
            return pause("findings_signoff", "REPAIR", {},
                         question=PAUSES["findings_signoff"][1] + " Findings: "
                         + json.dumps([f.get("detail") for f in intent]))
        return goto("REPAIR", new_repair_item=True)
    if not ctx.dry_run:
        (ctx.sd / "council").mkdir(exist_ok=True)
        (ctx.sd / "council" / f"{blocker['id']}.json").write_text(json.dumps(blocker, indent=2))
    return goto("COUNCIL")


def join_notes(*parts):
    """@spec ROUTE-BLK-027: non-empty parts joined by a newline; None when none."""
    return "\n".join(p for p in parts if p) or None


def remove_blocker(ctx, blocker_id):
    ctx.state["blockers"] = [b for b in ctx.state["blockers"] if b["id"] != blocker_id]


# @spec ROUTE-BLK-009, ROUTE-BLK-010, ROUTE-BLK-011, ROUTE-BLK-012, ROUTE-BLK-017, ROUTE-BLK-019, ROUTE-BLK-020
# @spec ROUTE-BLK-023, ROUTE-BLK-025, ROUTE-BLK-026
def apply_ruling(ctx, blocker, ruling, option, approved_by, notes=None):
    """Apply option ({route_to, delta}, labelled option["label"]) of blocker's ruling."""
    ctx.state["council_decisions"].append({"id": f"cd-{uuid.uuid4().hex[:8]}", "blocker_id": blocker["id"],
                                           "panel": ruling.get("panel"), "option": option.get("label"),
                                           "approved_by": approved_by})
    user_caused = approved_by == "user"
    kind = blocker["kind"]
    matrix = [ruling["matrix_ref"]] if ruling.get("matrix_ref") else []
    blocked = blocker.get("context_refs", [])
    delta, route = option.get("delta"), option.get("route_to") or []
    if kind == "CONCERNS":
        remove_blocker(ctx, blocker["id"])
        return goto(blocker["phase"], context_refs=blocked + matrix,
                    notes=join_notes(blocker.get("notes"), delta, notes), user_caused=user_caused)
    if not route:
        remove_blocker(ctx, blocker["id"])
        if kind == "CI_FAILED":
            return goto("CI_WATCH", mode="CI_RERUN", user_caused=user_caused)
        if kind in ("TEST_CHANGE_REQUESTED", "CONTRACT_MISMATCH"):
            if blocker["phase"] == "REPAIR":  # re-run the interrupted item; REPAIR reads the queue head's notes
                head = ctx.lc["repair_queue"][0]
                head["notes"] = join_notes(head.get("notes"), delta, notes)
                return goto("REPAIR", user_caused=user_caused)
            return goto(blocker["phase"], notes=join_notes(blocker.get("notes"), delta, notes),
                        user_caused=user_caused)
        return goto(ctx.lc["resume_phase"], user_caused=user_caused)
    ctx.lc["repair_queue"] = [{"agent": a, "notes": join_notes(delta, notes), "context_refs": matrix + blocked,
                               "blocker_id": blocker["id"]} for a in route] + ctx.lc.get("repair_queue", [])
    return goto("REPAIR", new_repair_item=True, user_caused=user_caused)


# ------------------------------------------------------------- result events


# @spec ROUTE-ENV-001, ROUTE-ENV-002, ROUTE-ENV-003, ROUTE-ENV-004, ROUTE-ENV-005, ROUTE-ENV-012, ROUTE-IDEA-017
def validate_envelope(ctx, env):
    d = ctx.lc.get("dispatched")
    if not d or env.get("dispatch_id") != d["dispatch_id"] or env.get("agent") != d["agent"]:
        return "the envelope does not match the outstanding dispatch"
    phase = ctx.lc["current_phase"]
    allowed = accepted_statuses(phase, d["agent"], d.get("mode")) | {"ERROR"}
    if env.get("status") not in allowed:
        return f"status {env.get('status')} is not allowed for {d['agent']} in {phase}"
    head_sha = env.get("head_sha") or ""
    if ctx.git("cat-file", "-e", f"{head_sha}^{{commit}}", check=False).returncode != 0 \
            or not ctx.is_ancestor(head_sha, ctx.head()):
        return f"head_sha {head_sha} is not HEAD or an ancestor of it"
    if d["agent"] in NON_COMMITTING and head_sha != d["base_sha"]:
        return f"{d['agent']} does not commit, but head_sha differs from the dispatch's base_sha"
    if d["agent"] == "forge-council" and env.get("status") == "COUNCIL_RULING":
        ruling = env.get("ruling") or {}
        routes = [ruling.get("route_to") or []] + [o.get("route_to") or [] for o in ruling.get("options") or []]
        if any(a not in ROUTABLE for route in routes for a in route):
            return f"ruling routes to an agent outside {ROUTABLE}"
        if ctx.state["blockers"] and ctx.state["blockers"][-1]["phase"] == "PROPOSE" \
                and any(route not in ([], ["forge-planner"]) for route in routes):
            return "a ruling on a PROPOSE blocker may route only to forge-planner or to nobody"
    return shape_envelope_problem(ctx, env) or study_envelope_problem(ctx, env)


# @spec ROUTE-SHAPE-002, ROUTE-SHAPE-003, ROUTE-SHAPE-004, ROUTE-SHAPE-005, ROUTE-BLK-029
def shape_envelope_problem(ctx, env):
    status = env.get("status")
    scope = env.get("scope") if isinstance(env.get("scope"), dict) else {}
    patterns = ctx.config("test_patterns")
    assigned = scope.get("assigned")
    listed = isinstance(assigned, list) and all(isinstance(p, str) for p in assigned)
    if status == "SHAPE_READY":
        try:
            shaped = (ctx.sd / "shape.md").read_text().strip()
        except (OSError, ValueError):
            shaped = ""
        if not shaped:
            return "shape.md is missing or empty"
        problem = spec_call_problem(env, patterns)
        if problem:
            return problem
        if env.get("files_touched"):
            return "a SHAPE dispatch must not touch files"
    if status == "REPAIR_COMMITTED" and ctx.lc["dispatched"]["agent"] == "forge-planner" and "assigned" in scope:
        if ctx.lc.get("spec_work") is not False:
            return "a planner repair may set scope.assigned only in a build without spec work"
        if not listed:
            return "scope.assigned must be a list of strings"
        return scope_problem(assigned, patterns)
    return None


def spec_call_problem(env, patterns):
    """What is wrong with a SHAPE_READY envelope's spec call and scope, or None; forge_spoke.py imports this."""
    needed, reason = env.get("spec_needed"), env.get("spec_reason")
    scope = env.get("scope")
    assigned = scope.get("assigned") if isinstance(scope, dict) else None
    if not isinstance(needed, bool):
        return "spec_needed must be a boolean"
    if not (isinstance(reason, str) and reason.strip() and reason.splitlines() == [reason]):
        return "spec_reason must be a non-empty one-line string"
    if not (isinstance(assigned, list) and all(isinstance(p, str) for p in assigned)):
        return "scope.assigned must be a list of strings"
    return None if needed else scope_problem(assigned, patterns)


# @spec ROUTE-IDEA-019, ROUTE-IDEA-020, ROUTE-IDEA-021, ROUTE-IDEA-022, ROUTE-IDEA-023
def study_envelope_problem(ctx, env):
    status = env.get("status")
    if status == "PROPOSAL_READY":
        try:
            text, mtime = ctx.proposal.read_text(), ctx.proposal.stat().st_mtime_ns
        except OSError:
            return "proposal.md is missing"
        if not text.strip():
            return "proposal.md is empty"
        if env.get("files_touched"):
            return "a PROPOSE dispatch must not touch files"
        if mtime == ctx.lc["dispatched"].get("proposal_mtime_ns"):
            return "proposal.md was not rewritten during the dispatch"
    if status == "REPORT_SENT" and ctx.study:
        report = env.get("report")
        url = report.get("url") if isinstance(report, dict) else None
        if not isinstance(url, str) or not url:
            return "REPORT_SENT needs a report.url"
        if ctx.state["identity"].get("flow") == "idea" and not repo_issue_url(ctx, url):
            return f"report.url {url} is not an issue URL of this repository"
    return None


def repo_issue_url(ctx, url):
    m = re.fullmatch(r"https://([^/]+)/(.+)/issues/[0-9]+", url)
    if not m or "" in m.group(2).split("/"):
        return False
    parsed = resolve_state.parse_remote(f"https://{m.group(1)}/{m.group(2)}")
    ident = ctx.state["identity"]
    return bool(parsed) and (resolve_state.slug(parsed[0]), resolve_state.slug(parsed[1])) \
        == (ident.get("org"), ident.get("repo"))


# @spec ROUTE-ENV-015, ROUTE-ENV-016, ROUTE-ENV-017
def guard_inactive(ctx, d):
    """None when the dispatch's guard record lists the dispatched agent; otherwise the stop's detail."""
    path = ctx.sd / "envelopes" / f"{d['dispatch_id']}.guard.json"
    try:
        agents = json.loads(path.read_text()).get("agents")
    except (OSError, ValueError, AttributeError):
        agents = None
    if isinstance(agents, list) and d["agent"] in agents:
        return None
    detail = (f"the guard did not run for {d['agent']}: {path} does not list it. Known causes: a project-scope "
              "install in a -p session or in a folder whose workspace trust was not accepted, a managed policy that allows only managed hooks, "
              "or no python3 on PATH")
    if ctx.study:
        head = ctx.head()
        porcelain = ctx.git("status", "--porcelain").stdout.rstrip("\n")
        detail += (f". HEAD {head} " + (f"differs from the dispatch's base_sha {d['base_sha']}"
                                         if head != d["base_sha"] else f"equals the dispatch's base_sha {d['base_sha']}")
                   + ". git status --porcelain: " + (porcelain.replace("\n", "; ") or "clean"))
    return detail


def record_commits(ctx, env):
    """Mark the spoke's own commits as accounted for; anything else in or after its range is drift."""
    d = ctx.lc["dispatched"]
    head_sha, head = env["head_sha"], ctx.head()
    if head_sha != d["base_sha"]:
        for sha in ctx.git("rev-list", "--first-parent", f"{d['base_sha']}..{head_sha}").stdout.split():
            agent = ctx.git("show", "-s", "--format=%(trailers:key=Forge-Agent,valueonly)", sha).stdout.strip()
            (ctx.accounted.add if agent == d["agent"] else ctx.extra_drift.append)(sha)
    if head_sha != head:
        ctx.extra_drift += ctx.git("rev-list", f"{head_sha}..{head}").stdout.split()


def record_scope(ctx, env):
    scope = env.get("scope") or {}
    for key in ("completed", "remaining"):
        if key in scope:
            ctx.state["scope_manifest"][key] = scope[key]


# @spec ROUTE-ENV-006, ROUTE-ENV-007, ROUTE-ENV-008, ROUTE-ENV-009, ROUTE-ENV-010, ROUTE-BUILD-002
# @spec ROUTE-BUILD-004, ROUTE-BUILD-005, ROUTE-BUILD-007, ROUTE-BUILD-008, ROUTE-BUILD-009, ROUTE-BUILD-010
# @spec ROUTE-BUILD-011, ROUTE-BUILD-012, ROUTE-BUILD-013, ROUTE-BUILD-014, ROUTE-BUILD-015, ROUTE-BUILD-016
# @spec ROUTE-BUILD-017, ROUTE-BUILD-018, ROUTE-BUILD-019, ROUTE-BUILD-020, ROUTE-BUILD-021, ROUTE-BUILD-023
# @spec ROUTE-BUILD-024, ROUTE-BUILD-026, ROUTE-BUILD-027, ROUTE-BUILD-029, ROUTE-BUILD-030, ROUTE-BUILD-031
# @spec ROUTE-BUILD-032, ROUTE-PR-002, ROUTE-PR-003, ROUTE-BLK-005, ROUTE-BLK-006, ROUTE-BLK-016, ROUTE-HC-001
# @spec ROUTE-BLK-028, ROUTE-SHAPE-016
# @spec ROUTE-BLK-018, ROUTE-BLK-024, ROUTE-BUILD-034, ROUTE-BUILD-035, ROUTE-ENV-013, ROUTE-IDEA-002
# @spec ROUTE-ENV-018, ROUTE-ENV-019
# @spec ROUTE-IDEA-004, ROUTE-IDEA-010
def apply_result(ctx, env):
    d = ctx.lc.get("dispatched")
    if d and env.get("dispatch_id") == d["dispatch_id"] and env.get("agent") == d["agent"]:
        inactive = guard_inactive(ctx, d)
        if inactive:
            return stop("GUARD_INACTIVE", inactive, write=False)
        if ctx.study and ctx.head() != ctx.anchors.get("last_known_head_sha"):  # @spec ROUTE-IDEA-018
            return stop("WORKTREE_MOVED", "commits appeared in the idea or triage worktree", write=False)
    problem = validate_envelope(ctx, env)
    if problem:
        return stop("ENVELOPE_INVALID", problem, write=False)
    d = ctx.lc["dispatched"]
    phase, status, agent = ctx.lc["current_phase"], env["status"], d["agent"]
    ctx.lc["last_agent"], ctx.lc["last_status"] = agent, status
    escalation = env.get("escalation") or {}
    record_commits(ctx, env)
    ctx.lc["dispatched"] = None
    if status in ("PUBLISHED", "PR_REVIEW_READY", "PROPOSAL_READY", "REPORT_DRAFTED"):
        ctx.lc["report_input"] = str(ctx.sd / "envelopes" / f"{d['dispatch_id']}.json")
    if agent in BUILDERS:
        ctx.anchors["last_known_head_sha"] = env["head_sha"]
    if status == "ERROR":
        details = escalation.get("details")
        if not (isinstance(details, str) and details):
            details = env.get("summary", "")
        return pause("agent_error", phase, {"agent": agent, "mode": d.get("mode"), "details": details},
                     question=f"{agent} returned ERROR in {phase}. Retry, with notes if it needs any?\n{details}")
    pass_no = ctx.lc.get("pass")

    if status in BLOCKER_KINDS:
        return raise_blocker(ctx, status, agent, phase, escalation.get("details"), escalation.get("findings"))
    if status == "HUMAN_CODE_CHANGE_REQUESTED":
        payload = {"phase": phase, "agent": agent, "paths": escalation.get("paths", []),
                   "ranges": escalation.get("ranges", {}), "base_sha": env["head_sha"],
                   "details": escalation.get("details")}
        return pause("human_code_approval", phase, payload,
                     question=f"{agent} asks to change human-authored lines: "
                     f"{json.dumps(payload['ranges'] or payload['paths'])}. {escalation.get('details', '')}")
    if phase == "RECON":
        return goto("PROPOSE" if ctx.study else "SHAPE", context_refs=[str(ctx.sd / "scout")])
    if status == "SHAPE_READY":
        return shaped(ctx, env)
    if status == "PROPOSAL_READY":
        return goto("REPORT", mode="draft")
    if phase == "PR_FETCH":
        return goto("PR_REVIEW", context_refs=[str(ctx.sd / "scout")])
    if status == "STAGE_COMPLETE":
        nxt = f"PLAN_S{int(phase[-1]) + 1}"
        return pause("plan_approval", phase, {"next": nxt}) if ctx.mode in STAGE_PAUSE_MODES else goto(nxt)
    if status == "READY_FOR_QA":
        ctx.lc["plan_input"] = str(ctx.sd / "envelopes" / f"{d['dispatch_id']}.json")
        ctx.state["scope_manifest"]["assigned"] = (env.get("scope") or {}).get("assigned", [])
        if ctx.mode == "delivery":  # choosing delivery approved the plan in advance
            approve_plan(ctx)
            return goto("POST_PLAN")
        return pause("plan_approval", phase, {"next": "POST_PLAN", "set_plan_base": True})
    if phase == "POST_PLAN":
        if not ctx.state["scope_manifest"].get("assigned"):
            return goto("VERIFY_FINAL")
        if ctx.lc.get("two_pass") is None:
            ctx.lc["two_pass"] = ctx.mode in TWO_PASS_MODES
        if ctx.lc["two_pass"]:
            ctx.lc["pass"] = 1
            return goto("PRE_QA")
        return goto("QA_FULL")
    if phase == "PRE_QA":
        record_scope(ctx, env)
        if status == "PARTIAL_REMAINING":
            return goto("QA_SKEL" if pass_no == 1 else "QA_FULL")
        return goto("PRE_DEV")
    if phase == "PRE_DEV":
        record_scope(ctx, env)
        if status == "PARTIAL_REMAINING":
            return goto("DEV_STUB" if pass_no == 1 else "DEV_FULL")
        if pass_no == 1:
            ctx.lc["pass"] = 2
            return goto("PRE_QA")
        return goto("VERIFY_FINAL")
    if status == "SKELETON_COMMITTED":
        if ctx.mode in TWO_PASS_MODES:
            return pause("edit_window", phase, {"next": "PRE_DEV"})
        return goto("PRE_DEV")
    if status == "STUBS_COMMITTED":
        if ctx.mode in TWO_PASS_MODES:
            return pause("edit_window", phase, {"next": "PRE_QA", "set_pass": 2})
        ctx.lc["pass"] = 2
        return goto("PRE_QA")
    if status == "TESTS_COMMITTED":
        return goto("POST_QA")
    if phase == "POST_QA":
        nxt = "PRE_DEV" if ctx.lc.get("two_pass") else "DEV_FULL"
        return pause("edit_window", phase, {"next": nxt}) if ctx.mode in POST_QA_WINDOW_MODES else goto(nxt)
    if status == "IMPLEMENTATION_COMPLETE":
        if ctx.mode in DEV_FULL_WINDOW_MODES:
            return pause("edit_window", phase, {"next": "VERIFY_FINAL"})
        return goto("VERIFY_FINAL")
    if phase == "VERIFY_FINAL":
        base = ctx.anchors.get("workstream_base_sha")
        gate = verify_gate.check_commits(f"{base}..HEAD" if base else "HEAD", ctx.state, ctx.root)
        if not gate["ok"]:
            return gate_failed(ctx, phase, [f for f in gate["findings"] if f["severity"] == "error"])
        ctx.anchors["verifier_pass_sha"] = ctx.head()
        return goto("REVIEW_INTERNAL")
    if status == "REVIEW_APPROVED":
        ctx.anchors["reviewer_pass_sha"] = ctx.head()
        return publish_approval(ctx, phase)
    if status == "PUBLISHED":
        return goto("REPORT", mode="draft")
    if status == "MERGE_READY":
        return pause("manual_merge", phase)
    if status == "PUBLISH_REFUSED":
        return publish_approval(ctx, phase, refused=escalation.get("details") or env.get("summary", ""))
    if status == "MERGE_BLOCKED":
        return stop(status, escalation.get("details") or env.get("summary", ""))
    if status == "CI_GREEN":
        return close()
    if status == "CI_NONE":
        # @spec ROUTE-BUILD-048, ROUTE-BUILD-049
        reason = (env.get("summary") or "").strip()
        return pause("ci_none", phase,
                     question=f"{reason} Close the workstream, or wait and watch again?" if reason else None)
    if status == "REPORT_DRAFTED":
        return pause("report_approval", phase, context_refs=[ctx.lc["report_input"]])
    if status == "REPORT_SENT":
        if ctx.study:
            ctx.lc["report_url"] = env["report"]["url"]
            return pause("promotion", phase, question=f"The report is filed at {ctx.lc['report_url']}. "
                         "Promote the proposal to a build workstream, or close?")
        return report_done(ctx)
    if phase == "RECONCILE":
        record_scope(ctx, env)
        target = ctx.lc.get("after_reconcile") or "VERIFY_FINAL"
        opts = ctx.lc.get("after_reconcile_opts") or {}  # @spec ROUTE-DRIFT-013, ROUTE-DRIFT-016, ROUTE-DRIFT-017
        ctx.lc["after_reconcile"] = ctx.lc["after_reconcile_opts"] = None
        return goto(target, **opts)
    if status == "COUNCIL_RULING":
        blocker = ctx.state["blockers"][-1]
        blocker["ruling"] = env.get("ruling") or {}
        ruling = blocker["ruling"]
        if not auto_rules(ctx, blocker):
            return pause("council_signoff", phase, {"blocker_id": blocker["id"]},
                         context_refs=[ruling["matrix_ref"]] if ruling.get("matrix_ref") else [])
        return auto_apply(ctx, blocker)
    if status == "REPAIR_COMMITTED":
        sm = ctx.state["scope_manifest"]
        if agent in ("forge-planner", "forge-spec-writer") and "assigned" in (env.get("scope") or {}):
            sm["assigned"] = env["scope"]["assigned"]
            sm["completed"] = [p for p in sm["completed"] if p in sm["assigned"]]
            sm["remaining"] = [p for p in sm["assigned"] if p not in sm["completed"]]
            if agent == "forge-spec-writer":
                ctx.lc["resume_phase"] = "POST_PLAN"
        item = ctx.lc["repair_queue"].pop(0)
        if not any(i.get("blocker_id") == item.get("blocker_id") for i in ctx.lc["repair_queue"]):
            remove_blocker(ctx, item.get("blocker_id"))
        if ctx.lc["repair_queue"]:
            return goto("REPAIR", new_repair_item=True)
        return goto(ctx.lc.get("resume_phase") or "VERIFY_FINAL")
    if status == "PR_REVIEW_READY":
        return goto("REPORT", mode="draft")
    raise ValueError(f"no transition for {status} in {phase}")


# @spec ROUTE-SHAPE-006, ROUTE-SHAPE-007, ROUTE-SHAPE-008, ROUTE-SHAPE-021
def shaped(ctx, env):
    needed, reason = env["spec_needed"], env["spec_reason"]
    assigned = env["scope"]["assigned"]
    ctx.state["scope_manifest"]["assigned"] = assigned
    ctx.lc["shaped"] = True  # later planner dispatches read shape.md
    if ctx.mode == "delivery":
        return apply_spec_call(ctx, needed)
    refused = scope_problem(assigned, ctx.config("test_patterns"))
    work = "LID stages 1-4" if ctx.lid else "a PLAN.md"
    question = (f"The planner says this change {'needs' if needed else 'does not need'} spec work: {reason} "
                f"Spec work here means {work}. Approve the shaping, or revise it with notes?")
    if refused:
        question += f"\nSpec work cannot be skipped: {refused}."
    return pause("plan_approval", "SHAPE",
                 {"shape": True, "spec_needed": needed, "spec_reason": reason, "skip_refused": refused},
                 question=question, context_refs=[str(ctx.sd / "shape.md")])


def auto_rules(ctx, blocker):
    """Whether delivery applies this blocker's stored ruling without asking."""
    ruling = blocker.get("ruling") or {}
    return ctx.mode == "delivery" and blocker["kind"] != "CONCERNS" and ruling.get("requires_user") is False


def auto_apply(ctx, blocker):
    ruling = blocker["ruling"]
    option = {"label": ruling.get("recommended"), "route_to": ruling.get("route_to"), "delta": ruling.get("delta")}
    return apply_ruling(ctx, blocker, ruling, option, "auto")


# @spec ROUTE-BUILD-005, ROUTE-BUILD-041
def approve_plan(ctx):
    ctx.anchors["plan_base_sha"] = ctx.head()
    sm = ctx.state["scope_manifest"]
    sm["remaining"], sm["completed"] = list(sm["assigned"]), []


# @spec ROUTE-BUILD-020, ROUTE-BUILD-038
def gate_failed(ctx, phase, errors):
    if any(f["kind"] != "HUMAN_CODE_MODIFIED" for f in errors):
        return stop("GATE_UNREPAIRABLE", json.dumps(errors))
    shown = "; ".join(f"commit {f['commit']} {f['path']} lines {json.dumps(f.get('lines', []))}" for f in errors)
    return pause("human_code_approval", phase, {"gate_findings": errors},
                 question=f"Committed changes modify human-authored lines without approval: {shown}. "
                 "Approve them, or reject to stop?")


# @spec ROUTE-BUILD-039, ROUTE-BUILD-040, ROUTE-BUILD-042, ROUTE-BUILD-043, ROUTE-BUILD-045, ROUTE-BUILD-046
def publish_approval(ctx, phase, refused=None):
    result = lid_check.check(ctx.state) if ctx.lid else {}
    payload, question = {}, PAUSES["publish_approval"][1]
    if ctx.git("remote", "get-url", "origin", check=False).returncode != 0:
        payload["no_origin"] = True
        question += "\nThis repository has no origin remote: push is unavailable."
    for key, line in (("merged_specs", "Merged specs nobody in this workstream implements: "),
                      ("unmarked_specs", "Specs tested and tagged but still marked [ ]: ")):
        if result.get(key):
            payload[key] = result[key]
            question += "\n" + line + ", ".join(result[key])
    if refused:
        payload["refused"] = refused
        question += "\nThe publisher refused: " + refused
    return pause("publish_approval", phase, payload, question=question)


# @spec ROUTE-BUILD-028, ROUTE-PR-004
def report_done(ctx):
    if ctx.state["identity"].get("flow") == "pr_review":
        return close()
    return goto("CI_WATCH", mode="CI_WATCH")


# --------------------------------------------------------------- user events


def chosen_option(state, payload, label):
    """(the pending council_signoff's blocker, its ruling, the option labelled label or None)."""
    blocker = next((x for x in state.get("blockers") or [] if x.get("id") == payload.get("blocker_id")), {})
    ruling = blocker.get("ruling") or {}
    return blocker, ruling, next((o for o in ruling.get("options") or [] if o.get("label") == label), None)


# @spec ROUTE-PAUSE-002, ROUTE-BUILD-044, ROUTE-SHAPE-009, ROUTE-SHAPE-010, ROUTE-NOTE-012
def answer_problem(state, decision, option):
    """What is wrong with this answer to the pending pause, notes aside, or None."""
    awaiting = state["lifecycle"]["awaiting"]
    kind, payload = awaiting["kind"], awaiting.get("payload") or {}
    if decision not in options_of(state["identity"].get("flow") in STUDY_FLOWS, kind):
        return f"{decision} is not an option of {kind}"
    if kind == "publish_approval" and decision == "approve" and option not in ("push", "merge"):
        return "approve needs option push or merge"
    if kind == "publish_approval" and option == "push" and payload.get("no_origin"):
        return "push needs an origin remote"
    if kind == "plan_approval" and payload.get("shape") and decision == "approve":
        if option not in (None, "spec", "skip"):
            return f"{option} is not spec or skip"
        problem = option == "skip" and scope_problem(state["scope_manifest"].get("assigned"),
                                                     (state.get("config") or {}).get("test_patterns"))
        if problem:
            return f"spec work cannot be skipped: {problem}"
    if kind == "council_signoff" and decision == "approve" and chosen_option(state, payload, option)[2] is None:
        return f"{option} is not an option of the ruling"
    return None


# @spec ROUTE-NOTE-005, ROUTE-NOTE-006, ROUTE-NOTE-007, ROUTE-NOTE-008, ROUTE-NOTE-009, ROUTE-NOTE-010
# @spec ROUTE-NOTE-013, ROUTE-NOTE-014
def notes_refusal(state, decision, option=None):
    """The refusal message notes given with this answer to the pending pause would meet, or None."""
    awaiting = state["lifecycle"].get("awaiting")
    if not awaiting or answer_problem(state, decision, option):
        return None
    kind, payload = awaiting["kind"], awaiting.get("payload") or {}
    plain = f"Nothing after this {kind} answer can act on notes: answer without notes."
    if kind == "edit_window":
        if payload.get("next") == "VERIFY_FINAL":
            return "No agent that could act on notes runs next: make the edit, commit it, and continue without notes."
    elif kind == "plan_approval":
        if decision == "approve" and payload.get("set_plan_base") and not state["scope_manifest"].get("assigned"):
            return "The plan assigns no paths, so neither QA nor dev runs: use revise to give these notes."
    elif kind == "council_signoff":
        if decision == "approve":
            blocker, _, chosen = chosen_option(state, payload, option)
            if blocker["kind"] in ("AUDIT_FAILED", "TESTS_FAILED", "CI_FAILED") and not chosen.get("route_to"):
                return "This option runs no repair: use reject with the notes, or approve without them."
    elif kind == "report_approval":
        if decision in ("approve", "skip"):
            return f"{decision} cannot carry notes: use revise, or answer without notes."
    elif kind == "human_code_approval":
        if decision == "approve" and "gate_findings" in payload:
            return plain
    elif kind == "agent_error":  # these publish, send the approved draft, or watch
        if payload["agent"] == "forge-publisher" or (payload["agent"], payload["mode"]) in (
                ("forge-reporter", "send"), ("forge-scout", "CI_WATCH"), ("forge-scout", "CI_RERUN")):
            return plain
    elif kind != "findings_signoff":
        return plain
    return None


# @spec ROUTE-PAUSE-002, ROUTE-BUILD-006, ROUTE-BUILD-022, ROUTE-BUILD-025, ROUTE-BLK-007, ROUTE-BLK-008
# @spec ROUTE-HC-002, ROUTE-HC-003, ROUTE-DRIFT-006, ROUTE-LIMIT-005, ROUTE-DISP-008, ROUTE-BUILD-005
# @spec ROUTE-BUILD-036, ROUTE-BUILD-037, ROUTE-BLK-022, ROUTE-SHAPE-011, ROUTE-ERR-001, ROUTE-ERR-002
# @spec ROUTE-ERR-004
def apply_user(ctx, event):
    awaiting = ctx.lc.get("awaiting")
    if not awaiting or event.get("awaiting") != awaiting["kind"]:
        return stop("EVENT_INVALID", "the event does not answer the pending pause", write=False)
    kind, payload = awaiting["kind"], awaiting.get("payload") or {}
    decision, notes, option = event.get("decision"), event.get("notes"), event.get("option")
    if not str(notes or "").strip():  # @spec ROUTE-NOTE-004
        notes = None
    problem = answer_problem(ctx.state, decision, option) or (notes and notes_refusal(ctx.state, decision, option))
    if problem:  # @spec ROUTE-NOTE-011
        return stop("EVENT_INVALID", problem, write=False)
    phase = ctx.lc["current_phase"]
    if (kind == "plan_approval" and decision == "approve" or kind == "edit_window") and notes:
        ctx.lc.setdefault("user_notes", []).append(  # @spec ROUTE-NOTE-001
            {"awaiting": kind, "phase": phase, "text": notes})
    if kind == "plan_approval" and payload.get("shape") and decision == "approve":
        ctx.lc["awaiting"] = None
        return apply_spec_call(ctx, payload["spec_needed"] if option is None else option == "spec",
                               user_caused=True)
    if kind == "council_signoff" and decision == "approve":
        blocker, ruling, chosen = chosen_option(ctx.state, payload, option)
        ctx.lc["awaiting"] = None
        return apply_ruling(ctx, blocker, ruling, chosen, "user", notes)
    if kind == "council_signoff" and decision == "leave_open":
        return leave_open(ctx, payload, notes)
    ctx.lc["awaiting"] = None
    user = {"user_caused": True}
    prior_refs = list((ctx.lc.get("invoke") or {}).get("context_refs", []))

    if kind == "plan_approval":
        if decision == "revise":
            replaced = (ctx.lc.get("invoke") or {}).get("mode")
            return goto(phase, notes=notes, context_refs=prior_refs, agent_mode=replaced, **user)
        if payload.get("set_plan_base"):
            approve_plan(ctx)
        return goto(payload["next"], **user)
    if kind == "edit_window":
        if payload.get("set_pass"):
            ctx.lc["pass"] = payload["set_pass"]
        return goto(payload["next"], **user)
    if kind == "publish_approval":
        if decision == "hold":
            return publish_approval(ctx, phase)
        return goto("PUBLISH", mode=option, **user)
    if kind == "manual_merge":
        base = ctx.state["identity"].get("base_branch")
        merged = ctx.git("rev-parse", "--verify", "--quiet", f"refs/heads/{base}", check=False).returncode == 0 \
            and ctx.is_ancestor(ctx.head(), f"refs/heads/{base}")
        if merged:
            return close()
        return pause("manual_merge", phase, question=f"HEAD is not yet merged into {base}. "
                     + PAUSES["manual_merge"][1])
    if kind == "report_approval":
        if decision == "skip":
            return report_done(ctx)
        if decision == "replan":  # @spec ROUTE-IDEA-009
            held = list(ctx.lc.get("propose_context_refs") or [])
            refs = held + [x for x in (str(ctx.proposal), ctx.lc.get("report_input")) if x not in held]
            return goto("PROPOSE", notes=notes, context_refs=refs, **user)
        return goto("REPORT", mode="send" if decision == "approve" else "draft", notes=notes, **user)
    if kind == "promotion":  # @spec ROUTE-IDEA-011, ROUTE-IDEA-012
        if decision == "close":
            return close()
        issue = ctx.state["identity"].get("issue") if ctx.state["identity"]["flow"] == "triage" \
            else ctx.lc.get("report_url")
        ctx.lc["promote"] = {"issue": issue, "proposal": str(ctx.proposal)}
        return close(ctx.lc["promote"])
    if kind == "ci_none":
        return close() if decision == "approve" else goto("CI_WATCH", mode="CI_WATCH", **user)
    if kind == "council_signoff":  # reject; approve is applied above
        return goto("COUNCIL", notes=notes, **user)
    if kind == "findings_signoff":
        blocker_id = ctx.lc["repair_queue"][0]["blocker_id"]
        for item in ctx.lc["repair_queue"]:
            if item["blocker_id"] == blocker_id:
                item["notes"] = join_notes(item.get("notes"), notes)
        return goto("REPAIR", new_repair_item=True, **user)
    if kind == "human_code_approval" and "gate_findings" in payload:
        if decision == "reject":
            return stop("GATE_REJECTED", notes or "the user rejected the committed human-code changes")
        for f in payload["gate_findings"]:
            agent = ctx.git("show", "-s", "--format=%(trailers:key=Forge-Agent,valueonly)", f["commit"]).stdout
            ctx.state["approvals"].append({
                "id": f"apr-{uuid.uuid4().hex[:8]}", "agent": agent.strip(), "paths": [f["path"]],
                "ranges": {f["path"]: f.get("lines", [])},
                "base_sha": ctx.git("rev-parse", f"{f['commit']}^").stdout.strip(), "approved_by": "user"})
        return goto("VERIFY_FINAL", **user)
    if kind == "human_code_approval":
        if decision == "reject":
            added = notes
        else:
            approval = {"id": f"apr-{uuid.uuid4().hex[:8]}", "agent": payload["agent"], "paths": payload["paths"],
                        "ranges": payload["ranges"], "base_sha": payload["base_sha"], "approved_by": "user"}
            ctx.state["approvals"].append(approval)
            added = f"Approved human-code change {approval['id']}"
        # @spec ROUTE-HC-002
        new_notes = join_notes((ctx.lc.get("invoke") or {}).get("notes"), added,
                               notes if decision == "approve" else None) or ""
        if payload["phase"] == "REPAIR":
            ctx.lc["repair_queue"][0]["notes"] = new_notes  # the REPAIR dispatch reads the queue head's notes
        return goto(payload["phase"], notes=new_notes, context_refs=prior_refs, **user)
    if kind == "agent_error":
        if phase == "REPAIR":  # REPAIR reads the queue head's notes
            if notes:
                head = ctx.lc["repair_queue"][0]
                head["notes"] = join_notes(head.get("notes"), notes)
            return goto(phase, **user)
        opts = invocation_opts(phase, ctx.lc["invoke"])
        opts["notes"] = join_notes(opts.get("notes"), notes)
        return goto(phase, **opts, **user)
    if kind == "dirty_tree":
        pending = payload["pending"]
        return goto(pending["phase"], **{**pending["opts"], **user})
    if kind == "attempt_limit":
        if decision == "stop":
            return stop("ATTEMPT_LIMIT", f"stopped at {phase}")
        if "blocker" in payload:
            b = payload["blocker"]
            ctx.lc["blocker_counts"][b["kind"]] = 0
            return raise_blocker(ctx, b["kind"], b["agent"], b["phase"], b["details"], b.get("findings"))
        pending = payload["pending"]
        ctx.lc["attempts"][pending["phase"]] = 0
        return goto(pending["phase"], **{**pending["opts"], **user})
    raise ValueError(f"unhandled pause {kind}")


# @spec ROUTE-IDEA-015, ROUTE-IDEA-016
def leave_open(ctx, payload, notes):
    blocker = next(b for b in ctx.state["blockers"] if b["id"] == payload["blocker_id"])
    ruling = blocker.get("ruling") or {}
    ctx.lc["awaiting"] = None
    remove_blocker(ctx, blocker["id"])
    ctx.state["council_decisions"].append({"id": f"cd-{uuid.uuid4().hex[:8]}", "blocker_id": blocker["id"],
                                           "panel": ruling.get("panel"), "option": None, "approved_by": "user"})
    matrix = [ruling["matrix_ref"]] if ruling.get("matrix_ref") else []
    told = ("Present the council's options and its recommendation in the proposal as an open decision, "
            "left unresolved for the readers of the issue.")
    return goto("PROPOSE", context_refs=blocker.get("context_refs", []) + matrix,
                notes=join_notes(blocker.get("notes"), told, notes), user_caused=True)


# ------------------------------------------------------------------- routing


def unaccounted_drift(ctx):
    drift = ctx.report.get("drift") or {}
    new = [c["sha"] for c in drift.get("new_commits", []) if c["sha"] not in ctx.accounted]
    return new + list(drift.get("orphaned_commits", [])) + ctx.extra_drift


# @spec ROUTE-REDO-001, ROUTE-REDO-002, ROUTE-REDO-003, ROUTE-REDO-004, ROUTE-DRIFT-003, ROUTE-BUILD-001
# @spec ROUTE-BUILD-003, ROUTE-PR-001, ROUTE-DRIFT-008
def apply_event(ctx, event):
    if event is None:
        if ctx.lc.get("awaiting"):
            aw = ctx.lc["awaiting"]
            return {"kind": "repause", **pause_from_awaiting(ctx, aw)}
        if ctx.lc.get("dispatched"):
            if not unaccounted_drift(ctx):
                if ctx.report.get("dirty") and ctx.lc["dispatched"]["agent"] not in DIRTY_OK:
                    return goto(ctx.lc["current_phase"], redispatch=True)
                return {"kind": "dispatched", "phase": ctx.lc["current_phase"], "invoke": ctx.lc["invoke"],
                        "rederived": True}
            ctx.lc["dispatched"] = None  # drift while a spoke was out: account for it first
        phase = ctx.lc["current_phase"]
        if phase == "INIT":
            return stop("NOT_STARTED", "send a start event first", write=False)
        if phase == "DONE":
            return close(ctx.lc["promote"]) if ctx.lc.get("promote") else {"kind": "done"}  # @spec ROUTE-REDO-005
        queued = ctx.lc.pop("next_dispatch", None)
        if queued:  # what a pause answered by a mode switch leads to
            return goto(queued["phase"], **queued["opts"])
        return repeat(ctx, phase)
    etype = event.get("type")
    if etype == "start":
        if ctx.lc["current_phase"] != "INIT":
            return stop("EVENT_INVALID", "the workstream has already started", write=False)
        if ctx.state["identity"].get("flow") == "pr_review":
            return goto("PR_FETCH")
        if ctx.study:  # @spec ROUTE-IDEA-001
            return goto("RECON")
        return goto("RECON" if ctx.state["identity"].get("issue") else "SHAPE")
    if etype == "result":
        return apply_result(ctx, event.get("envelope") or {})
    if etype == "user":
        return apply_user(ctx, event)
    if etype == "mode":
        return apply_mode(ctx, event.get("mode"))
    return stop("EVENT_INVALID", f"unknown event type {etype}", write=False)


def lacks_pause(ctx, mode):
    """The answer to the pending pacing pause that mode would not have raised, or None."""
    aw = ctx.lc.get("awaiting") or {}
    kind, payload, phase = aw.get("kind"), aw.get("payload") or {}, ctx.lc.get("current_phase")
    if kind == "plan_approval":
        stage = str(payload.get("next", "")).startswith("PLAN_S")
        final = payload.get("set_plan_base") or payload.get("shape")  # @spec ROUTE-MODE-011
        if (stage and mode not in STAGE_PAUSE_MODES) or (final and mode == "delivery"):
            return "approve"
    if kind == "edit_window":
        keeps = {"QA_SKEL": TWO_PASS_MODES, "DEV_STUB": TWO_PASS_MODES, "POST_QA": POST_QA_WINDOW_MODES,
                 "DEV_FULL": DEV_FULL_WINDOW_MODES}.get(phase)
        if keeps is not None and mode not in keeps:
            return "continue"
    return None


# @spec ROUTE-MODE-001, ROUTE-MODE-002, ROUTE-MODE-003, ROUTE-MODE-004, ROUTE-MODE-005, ROUTE-MODE-006
# @spec ROUTE-MODE-009, ROUTE-SHAPE-013, ROUTE-ERR-005
def apply_mode(ctx, mode):
    if mode not in MODES or ctx.lc.get("current_phase") == "DONE":
        return stop("EVENT_INVALID", f"mode {mode!r} is not one of {', '.join(MODES)}"
                    if mode not in MODES else "the workstream is done", write=False)
    ctx.state["config"]["mode"] = mode
    aw = ctx.lc.get("awaiting") or {}
    answer = lacks_pause(ctx, mode)
    outcome = None
    if answer:
        outcome = apply_user(ctx, {"type": "user", "awaiting": aw["kind"], "decision": answer})
    elif aw.get("kind") == "council_signoff":
        blocker = next((b for b in ctx.state["blockers"] if b["id"] == (aw.get("payload") or {}).get("blocker_id")),
                       None)
        if blocker and auto_rules(ctx, blocker):
            ctx.lc["awaiting"] = None
            outcome = auto_apply(ctx, blocker)
    if outcome and outcome["kind"] == "dispatch":  # dispatched on the next call, which carries no event
        ctx.lc["next_dispatch"] = {"phase": outcome["phase"], "opts": outcome["opts"]}
    return {"kind": "mode_set", "mode": mode}


def pause_from_awaiting(ctx, aw):
    payload = aw.get("payload") or {}
    return {"awaiting": aw["kind"], "phase": ctx.lc["current_phase"], "payload": payload,
            "question": payload.get("_question"), "context_refs": payload.get("_context_refs", [])}


# @spec ROUTE-DRIFT-001, ROUTE-DRIFT-002, ROUTE-DRIFT-004, ROUTE-DRIFT-007, ROUTE-DRIFT-009, ROUTE-DRIFT-010
# @spec ROUTE-DRIFT-012, ROUTE-DRIFT-014, ROUTE-DRIFT-015
def handle_drift(ctx, outcome):
    if outcome["kind"] not in ("dispatch", "close"):
        return outcome
    if not unaccounted_drift(ctx):
        return outcome
    if ctx.state["identity"].get("flow") == "pr_review" or ctx.study:
        return stop("WORKTREE_MOVED", "commits appeared in the detached review or study worktree", write=False)
    ctx.anchors["verifier_pass_sha"] = None
    ctx.anchors["reviewer_pass_sha"] = None
    ctx.anchors["last_known_head_sha"] = ctx.head()
    target = outcome.get("phase", "VERIFY_FINAL")
    if outcome["kind"] == "dispatch" and target in VERIFIER_PHASES:
        return outcome
    opts = outcome.get("opts") or {}
    if opts.get("redispatch") and target == ctx.prev_phase and ctx.lc.get("invoke"):
        kept = invocation_opts(target, ctx.lc["invoke"])  # RECONCILE is about to replace the invocation
    else:
        kept = carried(target, opts)
    if outcome["kind"] == "close" or target in ("REPORT", "CI_WATCH"):
        if target == "REPORT" and kept.get("notes"):
            ctx.lc.setdefault("user_notes", []).append(
                {"awaiting": "report_approval", "phase": "REPORT", "text": kept["notes"]})
        target, kept = "VERIFY_FINAL", None
    ctx.lc["after_reconcile"], ctx.lc["after_reconcile_opts"] = target, kept
    return goto("RECONCILE")


# @spec ROUTE-KILL-001
def kill_switch(cwd):
    """The KILL_SWITCH stop when .STOP_FORGE sits at the main worktree's root or this worktree's, else None."""
    def out(*args):
        proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
        return proc.stdout.strip() if proc.returncode == 0 else ""
    roots = [out("worktree", "list", "--porcelain").split("\n", 1)[0].removeprefix("worktree "),
             out("rev-parse", "--show-toplevel")]
    found = []
    for root in roots:
        path = str(Path(root) / ".STOP_FORGE") if root else ""
        if path and path not in found and Path(path).is_file():
            found.append(path)
    if not found:
        return None
    return {"action": "stop", "phase": None, "status": "KILL_SWITCH", "detail": ", ".join(found),
            "summary": "Stopped: the kill switch is on"}


# @spec ROUTE-CLI-001, ROUTE-CLI-002, ROUTE-CLI-004, ROUTE-CLI-006, ROUTE-CLI-007, ROUTE-CLI-008, ROUTE-PAUSE-001
# @spec ROUTE-DISP-011
def install_prefix():
    """(agent prefix, None) from forge_install.json beside this script, or (None, problem)."""
    path = Path(__file__).resolve().parent / "forge_install.json"
    if not path.exists():
        return "", None
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        data = e
    if not isinstance(data, dict) or not isinstance(data.get("agent_prefix"), str):
        return None, f"{path} is not a JSON object with a string agent_prefix ({data!r}); reinstall Forge"
    return data["agent_prefix"], None


# @spec ROUTE-ENV-011, ROUTE-MODE-007, ROUTE-MODE-010, ROUTE-DISP-010, ROUTE-REDO-002
def route(cwd, workstream, pid, session, event, dry_run=False):
    killed = kill_switch(cwd)
    if killed:
        return killed
    prefix, problem = install_prefix()
    if problem:
        return {"action": "stop", "phase": None, "status": "INSTALL_INVALID", "detail": problem,
                "summary": "Stopped: INSTALL_INVALID"}
    report = resolve_state.wake(cwd, workstream, pid, session)
    if report["status"] != "OK":
        return {"action": "stop", "phase": None, "status": report["status"],
                "detail": report.get("detail", ""), "summary": f"wake returned {report['status']}"}
    state, _ = resolve_state.load_state(report["state_path"])
    config = state.get("config") or {}
    if "mode" in config and config["mode"] not in MODES:
        return {"action": "stop", "phase": state["lifecycle"].get("current_phase"), "status": "STATE_INVALID",
                "detail": f"config.mode {config['mode']!r} is not one of {', '.join(MODES)}",
                "summary": "Stopped: STATE_INVALID"}
    ctx = Ctx(cwd, report, state, dry_run)
    before = json.dumps(state, sort_keys=True)

    outcome = apply_event(ctx, event)
    if outcome["kind"] == "pause" and ctx.extra_drift:
        # Foreign commits inside the envelope's range: keep the anchor so the next call sees them.
        ctx.anchors["last_known_head_sha"] = json.loads(before)["anchors"].get("last_known_head_sha")
    outcome = handle_drift(ctx, outcome)
    if outcome["kind"] == "dispatch":
        outcome = dispatch(ctx, outcome["phase"], outcome["opts"])

    kind = outcome["kind"]
    if kind == "stop":
        decision = {"action": "stop", "phase": ctx.lc.get("current_phase"), "status": outcome["status"],
                    "detail": outcome["detail"], "summary": f"Stopped: {outcome['status']}"}
        if not outcome["write"]:
            return decision
    elif kind in ("pause", "repause"):
        options, default_q = options_of(ctx.study, outcome["awaiting"]), PAUSES[outcome["awaiting"]][1]
        question = outcome.get("question") or default_q
        if kind == "pause":
            payload = {**outcome["payload"], "_question": question, "_context_refs": outcome["context_refs"]}
            ctx.lc["awaiting"] = {"kind": outcome["awaiting"], "payload": payload}
            ctx.lc["current_phase"] = outcome["phase"]
        decision = {"action": "pause", "phase": ctx.lc["current_phase"], "awaiting": outcome["awaiting"],
                    "question": question, "options": options, "context_refs": outcome["context_refs"],
                    "summary": f"Waiting for the user: {outcome['awaiting']}"}
    elif kind == "dispatched":
        # Describe the current install, also on a re-derived or re-dispatched envelope.
        outcome["invoke"].update(agent_prefix=prefix, dispatch_as=prefix + outcome["invoke"]["agent"])
        decision = {"action": "dispatch", "phase": outcome["phase"], "invoke": outcome["invoke"],
                    "summary": f"Dispatch {outcome['invoke']['agent']} ({outcome['invoke']['mode']}) "
                               f"for {outcome['phase']}"}
    elif kind == "mode_set":
        decision = {"action": "mode_set", "phase": ctx.lc["current_phase"], "mode": outcome["mode"],
                    "summary": f"Mode set to {outcome['mode']}"}
    elif kind == "close":
        ctx.lc["current_phase"] = "DONE"
        decision = {"action": "close", "phase": "DONE", "summary": "Workstream finished; close it"}
        if outcome.get("promote"):
            decision["promote"] = outcome["promote"]
    else:
        decision = {"action": "done", "phase": "DONE", "summary": "Workstream already closed"}
    if not dry_run and json.dumps(state, sort_keys=True) != before:
        resolve_state.write_state(report["state_path"], state)
    return decision


def read_event(arg):
    if arg is None:
        return None
    text = sys.stdin.read() if arg == "-" else Path(arg).read_text()
    event = json.loads(text)
    if not isinstance(event, dict):
        raise ValueError("the event must be a JSON object")
    return event


# @spec ROUTE-CLI-003, ROUTE-CLI-005
def main(argv=None):
    parser = argparse.ArgumentParser(prog="next_step.py")
    parser.add_argument("--holder-pid", required=True, type=int)
    parser.add_argument("--holder-session", required=True)
    parser.add_argument("--workstream")
    parser.add_argument("--event")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    killed = kill_switch(os.getcwd())
    if killed:  # before the wake and before reading the event
        print(json.dumps(killed))
        return 0
    try:
        event = read_event(args.event)
        decision = route(os.getcwd(), args.workstream, args.holder_pid, args.holder_session, event, args.dry_run)
    except (ValueError, OSError) as e:
        print(f"next_step.py: {e}", file=sys.stderr)
        return 2
    except (resolve_state.UsageError, resolve_state.GitError, verify_gate.GitError) as e:
        print(f"next_step.py: {e}", file=sys.stderr)
        return 2
    print(json.dumps(decision))
    return 0


if __name__ == "__main__":
    sys.exit(main())
