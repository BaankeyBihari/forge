"""Tests for guard_core.py (docs/intent/guard/guard-specs.md).

ASSUMPTION: guard_core exposes decide(call) -> {"allow": bool, "code": str | None, "reason": str},
where call carries the adapter's mapped fields: agent_type, agent_id, session_id, cwd,
scratchpad_dir, tool_name, tool_input, and `target` (write tools) or `command` (Bash).
"""

import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from conftest import HOLDER_SESSION, load_module

AGENTS = ["forge-planner", "forge-spec-writer", "forge-qa", "forge-dev", "forge-verifier", "forge-reviewer",
          "forge-scout", "forge-publisher", "forge-reporter", "forge-council"]


@pytest.fixture
def guard():
    return load_module("guard_core")


@pytest.fixture
def ctx(workstream, tmp_path, guard):
    """Returns a call(agent, **fields) helper bound to the demo workstream."""
    scratch = tmp_path / "scratchpad"
    scratch.mkdir()
    counter = {"n": 0}

    def call(agent, tool_name="Read", target=None, command=None, session=HOLDER_SESSION,
             cwd=None, agent_id=None, tool_input=None, unique=True, background=None):
        if tool_input is None:
            tool_input = {}
            if target is not None:
                tool_input = {"file_path": str(target), "content": "x"}
            if command is not None:
                tool_input = {"command": command}
            if unique:  # keep the circuit breaker out of tests that are not about it
                counter["n"] += 1
                tool_input["_n"] = counter["n"]
        payload = {
            "agent_type": agent,
            "agent_id": agent_id or f"id-{agent}",
            "session_id": session,
            "cwd": str(cwd or workstream["worktree"]),
            "scratchpad_dir": str(scratch),
            "tool_name": tool_name,
            "tool_input": tool_input,
        }
        if target is not None:
            payload["target"] = str(target)
        if command is not None:
            payload["command"] = command
        if background is not None:
            payload["background"] = background
        return call.guard.decide(payload)

    call.guard = guard
    call.ws = workstream
    call.scratch = scratch
    call.sd = workstream["state_path"].parent
    return call


def write(ctx, agent, path):
    return ctx(agent, tool_name="Write", target=path)


def bash(ctx, agent, command):
    return ctx(agent, tool_name="Bash", command=command)


def blocked(decision, code):
    return decision["allow"] is False and decision["code"] == code


# ------------------------------------------------------------ active workstream


# @spec GUARD-WS-001
def test_matching_session_finds_workstream(ctx):
    assert write(ctx, "forge-dev", ctx.ws["worktree"] / "src/a.py")["allow"] is True


# @spec GUARD-WS-002
def test_other_session_has_no_workstream(ctx):
    d = ctx("forge-dev", tool_name="Write", target=ctx.ws["worktree"] / "src/a.py", session="stranger")
    assert blocked(d, "NO_ACTIVE_WORKSTREAM")


# @spec GUARD-WS-002
def test_cwd_outside_repository(ctx, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    assert blocked(ctx("forge-dev", cwd=outside), "NO_ACTIVE_WORKSTREAM")


# ------------------------------------------------------------------ kill switch


# @spec GUARD-KILL-001
def test_kill_switch_blocks_everything(ctx):
    (ctx.ws["worktree"] / ".STOP_FORGE").write_text("")
    assert blocked(ctx("forge-verifier", tool_name="Read"), "KILL_SWITCH")
    assert blocked(write(ctx, "forge-dev", ctx.ws["worktree"] / "src/a.py"), "KILL_SWITCH")
    (ctx.ws["worktree"] / ".STOP_FORGE").unlink()
    assert ctx("forge-verifier", tool_name="Read")["allow"] is True


# @spec GUARD-KILL-001
def test_kill_switch_in_main_worktree_stops_workstreams(ctx):
    (ctx.ws["repo"] / ".STOP_FORGE").write_text("")
    assert blocked(ctx("forge-verifier", tool_name="Read"), "KILL_SWITCH")
    (ctx.ws["repo"] / ".STOP_FORGE").unlink()
    assert ctx("forge-verifier", tool_name="Read")["allow"] is True


def dispatched(ctx, agent, dispatch_id="d-123"):
    state = json.loads(ctx.ws["state_path"].read_text())
    state["lifecycle"]["dispatched"] = {"dispatch_id": dispatch_id, "agent": agent, "mode": "full",
                                        "base_sha": "0" * 40}
    ctx.ws["state_path"].write_text(json.dumps(state))
    return ctx.sd / "envelopes"


# @spec GUARD-WRITE-009
def test_dispatched_agent_writes_its_envelope(ctx):
    env = dispatched(ctx, "forge-dev")
    assert write(ctx, "forge-dev", env / "d-123.json")["allow"] is True


# @spec GUARD-WRITE-009
@pytest.mark.parametrize("agent, name", [("forge-qa", "d-123.json"), ("forge-dev", "d-999.json"),
                                         ("forge-dev", "d-123.event.json"), ("forge-council-critic", "d-123.json")])
def test_other_envelope_writes_blocked(ctx, agent, name):
    env = dispatched(ctx, "forge-dev")
    assert blocked(write(ctx, agent, env / name), "BOUNDARY_VIOLATION")


# @spec GUARD-WRITE-009
def test_no_envelope_write_without_dispatch(ctx):
    assert blocked(write(ctx, "forge-dev", ctx.sd / "envelopes" / "d-123.json"), "BOUNDARY_VIOLATION")


# ----------------------------------------------------------------- guard record


def agents(env, dispatch_id="d-123"):
    return json.loads((env / f"{dispatch_id}.guard.json").read_text())["agents"]


# @spec GUARD-REC-001
def test_record_lists_each_guarded_agent_once(ctx):
    env = dispatched(ctx, "forge-council")
    ctx("forge-council", tool_name="Read")
    ctx("forge-council-critic", tool_name="Read")
    ctx("forge-council", tool_name="Grep")
    assert agents(env) == ["forge-council", "forge-council-critic"]


# @spec GUARD-REC-001
def test_no_record_without_dispatch(ctx):
    ctx("forge-dev", tool_name="Read")
    assert not (ctx.sd / "envelopes").exists() or not list((ctx.sd / "envelopes").glob("*.guard.json"))


# @spec GUARD-REC-002
def test_blocked_calls_are_recorded(ctx):
    env = dispatched(ctx, "forge-dev")
    assert blocked(write(ctx, "forge-dev", ctx.ws["worktree"] / "tests/test_a.py"), "BOUNDARY_VIOLATION")
    assert blocked(bash(ctx, "forge-qa", "git push"), "COMMAND_NOT_ALLOWED")
    assert agents(env) == ["forge-dev", "forge-qa"]


# @spec GUARD-REC-003
def test_record_replaced_by_rename(ctx, monkeypatch):
    env = dispatched(ctx, "forge-dev")
    renames = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (renames.append((Path(a).parent, Path(b))), real(a, b))[1])
    ctx("forge-dev", tool_name="Read")
    assert (env, env / "d-123.guard.json") in renames
    assert sorted(p.name for p in env.iterdir() if p.name.startswith(".")) == []


# @spec GUARD-REC-004
def test_listed_agent_leaves_record_untouched(ctx):
    env = dispatched(ctx, "forge-dev")
    ctx("forge-dev", tool_name="Read")
    record = env / "d-123.guard.json"
    os.utime(record, ns=(1_000_000_000, 1_000_000_000))
    ctx("forge-dev", tool_name="Grep")
    assert record.stat().st_mtime_ns == 1_000_000_000


# @spec GUARD-REC-005
@pytest.mark.parametrize("content", ["{not json", "[]", '{"agents": "forge-qa"}', '{"agents": [1]}', "{}"])
def test_unreadable_record_is_replaced(ctx, content):
    env = dispatched(ctx, "forge-dev")
    env.mkdir(exist_ok=True)
    (env / "d-123.guard.json").write_text(content)
    assert ctx("forge-dev", tool_name="Read")["allow"] is True
    assert agents(env) == ["forge-dev"]


# @spec GUARD-REC-006
def test_record_update_waits_for_the_lock(ctx):
    env = dispatched(ctx, "forge-council")
    env.mkdir(exist_ok=True)
    with open(env / "d-123.guard.lock", "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        worker = threading.Thread(target=ctx, args=("forge-council",), kwargs={"tool_name": "Read"})
        worker.start()
        worker.join(0.5)
        assert worker.is_alive()
        assert not (env / "d-123.guard.json").exists()
        fcntl.flock(held, fcntl.LOCK_UN)
    worker.join(5)
    assert not worker.is_alive()
    assert agents(env) == ["forge-council"]


# -------------------------------------------------------------- duplicate calls


# @spec GUARD-DUP-001
def test_fingerprint_file(ctx, forge_home):
    ctx("forge-dev", tool_name="Read", tool_input={"file_path": "x"}, agent_id="agent-1")
    assert (forge_home / "guard" / HOLDER_SESSION / "agent-1.json").is_file()


# @spec GUARD-DUP-002
def test_fourth_identical_call_is_blocked(ctx):
    same = dict(tool_name="Read", tool_input={"file_path": "x"}, agent_id="a1")
    for _ in range(3):
        assert ctx("forge-dev", **same)["allow"] is True
    assert blocked(ctx("forge-dev", **same), "DUPLICATE_CALL")


# @spec GUARD-DUP-002
def test_different_call_resets_the_run(ctx):
    same = dict(tool_name="Read", tool_input={"file_path": "x"}, agent_id="a1")
    for _ in range(3):
        ctx("forge-dev", **same)
    ctx("forge-dev", tool_name="Read", tool_input={"file_path": "y"}, agent_id="a1")
    assert ctx("forge-dev", **same)["allow"] is True


# @spec GUARD-DUP-002
def test_runs_are_per_agent(ctx):
    same = dict(tool_name="Read", tool_input={"file_path": "x"})
    for _ in range(3):
        ctx("forge-dev", agent_id="a1", **same)
    assert ctx("forge-dev", agent_id="a2", **same)["allow"] is True


# @spec GUARD-DUP-002
def test_fingerprint_uses_canonical_json(ctx):
    for i in range(3):
        ctx("forge-dev", tool_name="Read", agent_id="a1", tool_input={"a": 1, "b": 2})
    assert blocked(ctx("forge-dev", tool_name="Read", agent_id="a1", tool_input={"b": 2, "a": 1}),
                   "DUPLICATE_CALL")


# @spec GUARD-DUP-003
def test_old_fingerprint_dirs_are_pruned(ctx, forge_home):
    old = forge_home / "guard" / "old-session"
    recent = forge_home / "guard" / "recent-session"
    for d in (old, recent):
        d.mkdir(parents=True)
        (d / "a.json").write_text("[]")
    stale = time.time() - 25 * 3600
    os.utime(old, (stale, stale))
    ctx("forge-dev", tool_name="Read")
    assert not old.exists() and recent.exists()


# ---------------------------------------------------------------- write targets


# @spec GUARD-WRITE-001
def test_relative_and_symlinked_targets_are_resolved(ctx):
    wt = ctx.ws["worktree"]
    (wt / "tests").mkdir()
    (wt / "tests/t.py").write_text("")
    (wt / "src").mkdir()
    (wt / "src/alias.py").symlink_to(wt / "tests/t.py")
    assert blocked(write(ctx, "forge-dev", "src/alias.py"), "BOUNDARY_VIOLATION")
    assert write(ctx, "forge-qa", "src/alias.py")["allow"] is True
    assert write(ctx, "forge-dev", "src/real.py")["allow"] is True


# @spec GUARD-WRITE-002
@pytest.mark.parametrize(
    "path, owner",
    [("tests/test_a.py", "forge-qa"), ("docs/design.md", "forge-spec-writer"), ("PLAN.md", "forge-spec-writer"),
     ("src/a.py", "forge-dev")],
)
def test_worktree_path_classes(ctx, path, owner):
    for agent in AGENTS:
        d = write(ctx, agent, ctx.ws["worktree"] / path)
        if agent == owner:
            assert d["allow"] is True, agent
        else:
            assert blocked(d, "BOUNDARY_VIOLATION"), agent


# @spec GUARD-WRITE-002
def test_worktree_uses_workstream_test_patterns(ctx):
    from conftest import read_state, write_state
    state = read_state(ctx.ws["state_path"])
    state["config"]["test_patterns"] = ["spec/**"]
    write_state(ctx.ws["state_path"], state)
    assert write(ctx, "forge-qa", ctx.ws["worktree"] / "spec/a_spec.rb")["allow"] is True
    assert write(ctx, "forge-dev", ctx.ws["worktree"] / "tests/test_a.py")["allow"] is True


# @spec GUARD-WRITE-003
def test_dev_on_test_path_is_told_to_escalate(ctx):
    d = write(ctx, "forge-dev", ctx.ws["worktree"] / "tests/test_a.py")
    assert blocked(d, "BOUNDARY_VIOLATION")
    assert "TEST_CHANGE_REQUESTED" in d["reason"]


# @spec GUARD-WRITE-004
@pytest.mark.parametrize(
    "partition, owner",
    [("planner", "forge-planner"), ("spec-writer", "forge-spec-writer"), ("qa", "forge-qa"), ("dev", "forge-dev"), ("verifier", "forge-verifier"),
     ("reviewer", "forge-reviewer"), ("scout", "forge-scout"), ("hub", None), ("shared", None)],
)
def test_memory_partitions(ctx, partition, owner):
    target = ctx.sd / "memory" / partition / "note.md"
    for agent in AGENTS:
        d = write(ctx, agent, target)
        assert d["allow"] is (agent == owner), (agent, partition)


# @spec GUARD-WRITE-005
@pytest.mark.parametrize("subdir, owner", [("scout", "forge-scout"), ("council", "forge-council")])
def test_scout_and_council_dirs(ctx, subdir, owner):
    for agent in AGENTS:
        assert write(ctx, agent, ctx.sd / subdir / "brief.md")["allow"] is (agent == owner), agent


# @spec GUARD-WRITE-006
def test_scratchpad(ctx):
    for agent in AGENTS:
        assert write(ctx, agent, ctx.scratch / "tmp.txt")["allow"] is True, agent


# @spec GUARD-WRITE-007
def test_everything_else_is_blocked(ctx, tmp_path):
    for target in [tmp_path / "random.txt", ctx.ws["repo"] / "src/a.py", ctx.sd / "state.json",
                   ctx.sd / "lock.json", ctx.sd / "shape.md"]:
        for agent in AGENTS:
            assert blocked(write(ctx, agent, target), "BOUNDARY_VIOLATION"), (agent, target)


# @spec GUARD-WRITE-008
def test_council_personas_write_nowhere(ctx):
    for target in [ctx.scratch / "x.txt", ctx.sd / "council/x.md", ctx.ws["worktree"] / "docs/x.md"]:
        assert blocked(write(ctx, "forge-council-architect", target), "BOUNDARY_VIOLATION")


# @spec GUARD-WRITE-001, GUARD-WRITE-002
@pytest.mark.parametrize("tool", ["Edit", "NotebookEdit"])
def test_other_write_tools(ctx, tool):
    d = ctx("forge-dev", tool_name=tool, target=ctx.ws["worktree"] / "tests/nb.ipynb")
    assert blocked(d, "BOUNDARY_VIOLATION")


# --------------------------------------------------------------------- commands


# @spec GUARD-CMD-001
@pytest.mark.parametrize(
    "command",
    ["echo hi && git push", "git status; git push", "true || git push", "git log | git push",
     "echo a\ngit push", "FOO=1 BAR=2 git push", "env FOO=1 git push", "env -i PATH=/bin git push",
     "/usr/bin/git push", "./bin/git push"],
)
def test_command_parts_are_found(ctx, command):
    assert blocked(bash(ctx, "forge-dev", command), "COMMAND_NOT_ALLOWED")


# @spec GUARD-CMD-001
@pytest.mark.parametrize("command", ["echo 'git push'", "git status | cat", "ls; pwd", "grep -r 'git push' ."])
def test_harmless_commands_pass(ctx, command):
    assert bash(ctx, "forge-dev", command)["allow"] is True


# @spec GUARD-CMD-001
def test_gh_by_basename(ctx):
    assert blocked(bash(ctx, "forge-dev", "/opt/homebrew/bin/gh pr merge 3"), "COMMAND_NOT_ALLOWED")


# @spec GUARD-CMD-002
def test_push_only_by_publisher(ctx):
    assert bash(ctx, "forge-publisher", "git push origin feat/demo")["allow"] is True
    for agent in AGENTS:
        if agent != "forge-publisher":
            assert blocked(bash(ctx, agent, "git push origin feat/demo"), "COMMAND_NOT_ALLOWED"), agent


# @spec GUARD-CMD-003
@pytest.mark.parametrize("flags", ["--force", "-f", "-fu origin feat/demo", "--force-with-lease",
                                   "--force-if-includes", "--mirror", "--delete",
                                   "origin +feat/demo", "origin +HEAD:feat/demo", "origin HEAD:+feat/demo"])
def test_destructive_push_blocked_for_everyone(ctx, flags):
    assert blocked(bash(ctx, "forge-publisher", f"git push {flags}"), "COMMAND_NOT_ALLOWED")


# @spec GUARD-CMD-004
def test_commit_rules(ctx):
    for agent in ["forge-spec-writer", "forge-qa", "forge-dev"]:
        assert bash(ctx, agent, "git commit -m 'x'")["allow"] is True, agent
        assert blocked(bash(ctx, agent, "git commit --amend --no-edit"), "COMMAND_NOT_ALLOWED"), agent
    for agent in ["forge-planner", "forge-verifier", "forge-reviewer", "forge-scout", "forge-publisher",
                  "forge-reporter", "forge-council"]:
        assert blocked(bash(ctx, agent, "git commit -m 'x'"), "COMMAND_NOT_ALLOWED"), agent


# @spec GUARD-CMD-005
@pytest.mark.parametrize(
    "command",
    ["git merge main", "git checkout main", "git checkout -- file", "git switch main", "git worktree add x",
     "git rebase main", "git reset --hard", "git clean -fd", "git stash", "git restore f", "git branch -d x",
     "git branch -D x", "git tag -d v1", "git update-ref refs/heads/x HEAD", "git filter-branch"],
)
def test_history_and_branch_commands_blocked_for_everyone(ctx, command):
    for agent in ["forge-publisher", "forge-dev", "forge-reporter"]:
        assert blocked(bash(ctx, agent, command), "COMMAND_NOT_ALLOWED"), agent


# @spec GUARD-CMD-005
def test_plain_branch_listing_allowed(ctx):
    assert bash(ctx, "forge-dev", "git branch --list")["allow"] is True


# @spec GUARD-CMD-006
@pytest.mark.parametrize(
    "command",
    ["gh pr create --fill", "gh pr edit 3 --title x", "gh pr review 3 --approve", "gh pr comment 3 -b hi",
     "gh issue comment 3 -b hi", "gh api -X POST repos/a/b/issues", "gh api --method PATCH repos/a/b",
     "gh api repos/a/b/issues -f title=x"],  # ASSUMPTION: -f/-F imply POST, as in gh itself
)
def test_outward_gh_only_by_reporter(ctx, command):
    assert bash(ctx, "forge-reporter", command)["allow"] is True
    assert blocked(bash(ctx, "forge-scout", command), "COMMAND_NOT_ALLOWED")


# @spec GUARD-CMD-006
@pytest.mark.parametrize("command", ["gh api repos/a/b/pulls", "gh api --method GET repos/a/b", "gh pr view 3"])
def test_read_only_gh_allowed(ctx, command):
    assert bash(ctx, "forge-scout", command)["allow"] is True


# @spec GUARD-CMD-007
def test_run_rerun_only_by_scout(ctx):
    assert bash(ctx, "forge-scout", "gh run rerun 123 --failed")["allow"] is True
    assert blocked(bash(ctx, "forge-reporter", "gh run rerun 123"), "COMMAND_NOT_ALLOWED")


# @spec GUARD-CMD-008
@pytest.mark.parametrize("command", ["gh pr merge 3", "gh release create v1", "gh repo delete a/b",
                                     "gh repo edit --visibility public"])
def test_gh_blocked_for_everyone(ctx, command):
    for agent in ["forge-reporter", "forge-publisher", "forge-scout"]:
        assert blocked(bash(ctx, agent, command), "COMMAND_NOT_ALLOWED"), agent


# @spec GUARD-CMD-008
@pytest.mark.parametrize("command", ["gh repo view", "gh repo clone a/b"])
def test_gh_repo_view_and_clone_allowed(ctx, command):
    assert bash(ctx, "forge-scout", command)["allow"] is True


# @spec GUARD-CMD-009
def test_reason_names_the_part(ctx):
    d = bash(ctx, "forge-dev", "make build && git push origin x")
    assert "git push origin x" in d["reason"]


def assert_blocked(ctx, commands, agent="forge-dev"):
    for command in commands:
        assert blocked(bash(ctx, agent, command), "COMMAND_NOT_ALLOWED"), repr(command)


def assert_allowed(ctx, commands, agent="forge-dev"):
    for command in commands:
        assert bash(ctx, agent, command)["allow"] is True, repr(command)


# @spec GUARD-CMD-017
def test_continued_lines_are_joined(ctx):
    assert_blocked(ctx, [
        "git \\\npush",
        "git pu\\\nsh",
        'git "pu\\\nsh"',
        "git commit -m x \\\n--amend",
        "a\\\n# b; git push",  # joined first, so the # is inside the word a#
    ])


# @spec GUARD-CMD-017
def test_backslash_newline_is_kept_in_single_quotes_and_comments(ctx):
    assert_allowed(ctx, ["git 'pu\\\nsh'"])
    assert_blocked(ctx, [
        "# c \\\ngit push",
        "ls # c \\\ngit push",
        "echo a\\\\\ngit push",  # the backslash is itself escaped
    ])


# @spec GUARD-CMD-018
def test_comment_text_is_dropped(ctx):
    assert_allowed(ctx, [
        "# first; git push",
        "ls #; git push",
        "git status # && git push",
        "ls\t# ; git push",
        "ls;# ; git push",
        "ls &# ; git push",
        "ls |# ; git push\ncat",
        "(# ; git push\nls)",
        "(ls)# ; git push",
        "echo $(ls # ; git push\n)",
        "diff <(ls # ; git push\n) x",
        "a=(1 # ; git push\n2)",
        "ls # don't\n# won't",
        "git commit -m x # --amend",
    ])


# @spec GUARD-CMD-018
def test_command_after_a_comment_line_is_checked(ctx):
    assert_blocked(ctx, [
        "# c\ngit push",
        "ls # c\ngit push",
        "ls\n\n# c\n# d\n\ngit push",
        "# don't\ngit push\n# won't",
    ])


# @spec GUARD-CMD-018
def test_hash_that_does_not_start_a_word_is_kept(ctx):
    assert_blocked(ctx, [
        "echo a#b; git push",
        "echo ''#; git push",
        "echo $#; git push",
        "echo '# x'; git push",
        'echo "# x"; git push',
        "echo \\#; git push",
        "echo \\ #b; git push",
        "echo \\(#b; git push",
        "echo $(date)#b; git push",
        "cat <(ls)#b; git push",
        "a=(1)#b; git push",
        "echo @(a)#b; git push",
    ])


# @spec GUARD-CMD-019
def test_hash_inside_an_open_construct_is_kept(ctx):
    assert_blocked(ctx, [
        "echo ${x/ #/}; git push",
        "echo ${x:-a #b}; git push",
        "echo $(( 2 #1 )); git push",
        "(( x = 1 #2 )); git push",
        "((echo a) # ; git push\n)",
        "echo $[ 1 #2 ]; git push",
        "echo `ls #`; git push",
        "echo ?( #b); git push",
        "echo *( #b); git push",
        "echo +( #b); git push",
        "echo @( #b); git push",
        "echo !( #b); git push",
        'echo "$(ls # x)"; git push',
        "echo ${x:-$(ls # ; git push\n)}",  # open at an outer depth
    ])
    # once the construct is closed, a # starts a comment again
    assert_allowed(ctx, [
        "echo ${x} # ; git push",
        "echo $((1)) # ; git push",
        "(( 1 )) # ; git push",
        "echo `ls` # ; git push",
        'echo "$(ls)" # ; git push',
    ])


# @spec GUARD-CMD-020
def test_any_run_of_separator_characters_splits_the_command(ctx):
    assert_blocked(ctx, [
        "true &&\ngit push",
        "(ls);git push",
        "(ls)\ngit push",
        "ls;;\n\ngit push",
        "ls;\n# c\n\ngit push",
        "ls &\ngit push",
        "ls |& git push",
        "ls&&(git push)",
        "ls;\n(git push)",
    ])


# @spec GUARD-CMD-020
def test_quoted_or_escaped_separators_stay_in_their_word(ctx):
    assert_blocked(ctx, [
        'git commit -m ";" --amend',
        "git commit -m '&&' --amend",
        "git commit -m '|' --amend",
        'git commit -m "(" --amend',
        "git commit -m \\; --amend",
        'git commit -m "$(echo ";")" --amend',
    ])
    assert_blocked(ctx, ['git push ";" --force'], agent="forge-publisher")
    assert_allowed(ctx, ["echo ';' git push", 'echo "&&" git push', "echo \\; git push"])


# @spec GUARD-CMD-020
def test_command_in_unquoted_substitution_is_checked(ctx):
    assert_blocked(ctx, ["x=$(git push)", "echo $(git push)"])


# @spec GUARD-CMD-021
def test_quoted_newline_is_part_of_its_word(ctx):
    assert_allowed(ctx, [
        'echo "\n" git push',
        "echo 'a\ngit push'",
        "bash -c 'ls # ; git push'",
    ])
    assert_blocked(ctx, [
        'git commit -m "\n" --amend',
        "bash -c '# c\ngit push'",
        "bash -c 'ls # c\ngit push'",
    ])


# @spec GUARD-CMD-022
def test_heredoc_body_lines_are_checked(ctx):
    assert_blocked(ctx, [
        "bash <<EOF\ngit push\nEOF",
        "cat <<EOF\ngit push\nEOF",
        "cat <<'EOF'\n  git push\nEOF",
    ])
    assert_allowed(ctx, ["python3 - <<'EOF'\nx = (  # it's\n 1)\nEOF"])


# @spec GUARD-CMD-024
def test_quoted_substitution_heredoc_bodies_do_not_hide_a_push(ctx):
    commit = 'git commit -m "$(cat <<\'EOF\'\nFix: don\'t drop\nEOF\n)"'
    assert_blocked(ctx, [
        commit + ' && git push && gh pr create --body "$(cat <<\'EOF\'\nIt isn\'t done\nEOF\n)"',
        'git commit -m "$(cat <<\'EOF\'\nFix: a ` drop\nEOF\n)" && git push && '
        'gh pr create --body "$(cat <<\'EOF\'\nOne ` left\nEOF\n)"',
    ])
    assert_allowed(ctx, [commit])


# @spec GUARD-CMD-025
def test_apostrophes_in_quoted_substitution_comments_do_not_hide_a_push(ctx):
    assert_blocked(ctx, ['x="$(\n# don\'t\nls\n)"; git push; y="$(\n# isn\'t\nls\n)"'])


def assert_raises(ctx, message, commands):
    for command in commands:
        with pytest.raises(ValueError, match=message):
            bash(ctx, "forge-dev", command)


# @spec GUARD-CMD-026
@pytest.mark.parametrize("message, commands", [
    ("has no delimiter line", [
        'x="$(cat <<EOF\nbody\n)"',
        'x="$(cat <<EOF\nbody EOF\n EOF\nEOFx"',
        'x="$(cat <<EOF',
    ]),
    (r"\$\( closes before its here-document body starts", [
        'x="$(cat <<EOF)"\nbody\nEOF',
        'x="$( (cat <<EOF) )"\nEOF',
    ]),
    (r"starts with the delimiter and holds a \)", [
        'x="$(cat <<EOF\nEOF)\nEOF\n)"',
        'x="$(cat <<EOF\nEOF x)\nEOF\n)"',
    ]),
    ("is not a plain word", [  # empty and unquoted, or holds $, backquote, backslash, or newline
        'x="$(cat <<\n)"',
        'x="$(cat << ;)"',
        'x="$(cat <<$X\n$X\n)"',
        "x=\"$(cat <<'$X'\n$X\n)\"",
        'x="$(cat <<a`b`\n)"',
        "x=\"$(cat <<'a`b'\na`b\n)\"",
        "x=\"$(cat <<'a\\b'\na\\b\n)\"",
        'x="$(cat <<a\\\\b\na\\b\n)"',
        "x=\"$(cat <<'a\nb'\na\nb\n)\"",
    ]),
    ("delimiter starts with #", [
        'x="$(cat <<#x\n#x\n)"',
        'x="$(cat << #EOF\n#EOF\n)"',
    ]),
])
def test_unreadable_quoted_substitution_heredoc_raises(ctx, message, commands):
    assert_raises(ctx, message, commands)


# @spec GUARD-CMD-026
def test_paren_inside_the_delimiter_of_a_delimiter_prefix_line_is_allowed(ctx):
    assert_allowed(ctx, ['echo "$(cat <<\'E)\'\nE)x\nE)\n)"'])


# @spec GUARD-CMD-027
def test_hash_or_heredoc_inside_backquotes_and_double_quotes_raises(ctx):
    assert_raises(ctx, "cannot tell where a comment inside double quotes ends", [
        'echo "`ls # x`"',  # double quotes outermost
        'echo `echo "$(ls # x\n)"`',  # backquotes outermost
    ])
    assert_raises(ctx, "cannot tell where a here-document inside double quotes ends", [
        'echo "`cat <<EOF\nbody\nEOF\n`"',
        'echo `echo "$(cat <<EOF\nbody\nEOF\n)"`',
    ])
    # ${ }, arithmetic, or an extended pattern open inside the double quotes: no error
    assert_blocked(ctx, [
        'echo "`echo ${x:- #}`"; git push',
        'echo "`echo $[ 1 #2 ]`"; git push',
        'echo "`echo @( #)`"; git push',
    ])


DELIMITER_LINE_CASES = [
    # quotes and escaping backslashes are removed from the delimiter
    ("<<EOF", "don't\nEOF"),
    ("<<'EOF'", "don't\nEOF"),
    ('<<"EOF"', "don't\nEOF"),
    ("<<\\EOF", "don't\nEOF"),
    ('<<E"O"F', "don't\nEOF"),
    ("<<'a b'", "don't\na b"),
    # only a line equal to the delimiter ends the body
    ("<<EOF", "EOFx\n EOF\nx EOF\ndon't\nEOF"),
    # <<- removes leading tabs, << does not
    ("<<-EOF", "don't\n\t\tEOF"),
    ("<<-'EOF'", "don't\n\tEOF"),
    ("<<EOF", "\tEOF\ndon't\nEOF"),
    # an unquoted delimiter joins a line ending in an unescaped backslash to the next
    ("<<EOF", "don't\nEO\\\nF"),
    ("<<EOF", "x\\\nEOF\ndon't\nEOF"),
    ("<<EOF", "don't\nx\\\\\nEOF"),  # an escaped backslash does not join
    # a quoted or escaped delimiter does not
    ("<<'EOF'", "don't\nx\\\nEOF"),
    ("<<\\EOF", "don't\nx\\\nEOF"),
    ('<<E"O"F', "don't\nx\\\nEOF"),
    ("<<'EOF'", "EO\\\nF\ndon't\nEOF"),
]


# @spec GUARD-CMD-028
@pytest.mark.parametrize("operator, body", DELIMITER_LINE_CASES)
def test_heredoc_body_ends_at_its_delimiter_line(ctx, operator, body):
    assert_blocked(ctx, [f'x="$(cat {operator}\n{body}\n)"; git push'])


# @spec GUARD-CMD-029
def test_hash_inside_quoted_double_parentheses_raises(ctx):
    assert_raises(ctx, "cannot tell where a comment inside double quotes ends", [
        'echo "$((1 #2))"',
        'echo "$( ((1 #2)) )"',
        'echo "$(\n((ls) # x\n)\n)"',
        'echo "$(( $(ls # x\n) ))"',  # open further out, still inside the quotes
    ])


# @spec GUARD-CMD-023
def test_escaped_quote_does_not_end_a_dollar_quoted_string(ctx):
    assert_blocked(ctx, ["echo $'it\\'s # x'; git push"])
    assert_allowed(ctx, [
        "echo $'it\\'s' # ; git push",
        "echo $'a\\';b' git push",
        "echo \\$'a\\' # ; git push",  # an escaped $ leaves an ordinary single-quoted string
    ])


# @spec GUARD-CMD-010
@pytest.mark.parametrize("command", ["bash -c 'git push'", "sh -lc \"git rebase main\"", "zsh -ec 'gh pr merge 1'",
                                     "/bin/bash -c 'echo && git push'", "bash -c 'bash -c \"git push\"'"])
def test_shell_wrappers_are_unwrapped(ctx, command):
    assert blocked(bash(ctx, "forge-dev", command), "COMMAND_NOT_ALLOWED")


# @spec GUARD-CMD-010
def test_shell_without_c_is_not_unwrapped(ctx):
    assert bash(ctx, "forge-dev", "bash ./scripts/build.sh")["allow"] is True


# @spec GUARD-CMD-011
@pytest.mark.parametrize("command", ["git -C .. push", "git -c user.name=x push", "git --git-dir=.git push",
                                     "git --git-dir .git push", "git --no-pager push", "git -C . -c a=b rebase x",
                                     "git --work-tree . --namespace n push"])
def test_git_global_options_are_skipped(ctx, command):
    assert blocked(bash(ctx, "forge-dev", command), "COMMAND_NOT_ALLOWED")


# @spec GUARD-CMD-011
def test_global_options_do_not_hide_allowed_commands(ctx):
    assert bash(ctx, "forge-dev", "git -C . status")["allow"] is True
    assert bash(ctx, "forge-dev", "git --no-pager log -1")["allow"] is True


# ------------------------------------------------------------ idea / triage flows


def set_flow(ctx, flow):
    from conftest import read_state, write_state
    state = read_state(ctx.ws["state_path"])
    state["identity"]["flow"] = flow
    write_state(ctx.ws["state_path"], state)


def dispatch_planner(ctx, mode):
    from conftest import read_state, write_state
    state = read_state(ctx.ws["state_path"])
    state["lifecycle"]["dispatched"] = {"dispatch_id": "d-123", "agent": "forge-planner", "mode": mode,
                                        "base_sha": "0" * 40}
    write_state(ctx.ws["state_path"], state)


# @spec GUARD-WRITE-010
def test_planner_in_propose_mode_writes_proposal(ctx):
    dispatch_planner(ctx, "propose")
    assert write(ctx, "forge-planner", ctx.sd / "proposal.md")["allow"] is True


# @spec GUARD-WRITE-010
@pytest.mark.parametrize("agent", [a for a in AGENTS if a != "forge-planner"])
def test_proposal_blocked_for_other_agents(ctx, agent):
    dispatch_planner(ctx, "propose")
    assert blocked(write(ctx, agent, ctx.sd / "proposal.md"), "BOUNDARY_VIOLATION")


# @spec GUARD-WRITE-010
def test_proposal_blocked_for_planner_in_other_modes(ctx):
    dispatch_planner(ctx, "auto")
    assert blocked(write(ctx, "forge-planner", ctx.sd / "proposal.md"), "BOUNDARY_VIOLATION")


# @spec GUARD-WRITE-010
def test_proposal_blocked_when_another_agent_is_dispatched(ctx):
    dispatched(ctx, "forge-dev")
    assert blocked(write(ctx, "forge-planner", ctx.sd / "proposal.md"), "BOUNDARY_VIOLATION")


# @spec GUARD-WRITE-010
def test_proposal_blocked_without_dispatch(ctx):
    assert blocked(write(ctx, "forge-planner", ctx.sd / "proposal.md"), "BOUNDARY_VIOLATION")


# @spec GUARD-WRITE-010
def test_only_proposal_md_beside_state_is_allowed(ctx):
    dispatch_planner(ctx, "propose")
    for target in [ctx.sd / "other.md", ctx.sd / "sub/proposal.md", ctx.ws["repo"] / "proposal.md"]:
        assert blocked(write(ctx, "forge-planner", target), "BOUNDARY_VIOLATION"), target


# @spec GUARD-WRITE-011
@pytest.mark.parametrize("flow", ["idea", "triage"])
@pytest.mark.parametrize("path", ["tests/test_a.py", "docs/design.md", "PLAN.md", "src/a.py", "README.md"])
def test_idea_and_triage_flows_block_worktree_writes(ctx, flow, path):
    set_flow(ctx, flow)
    for agent in AGENTS:
        assert blocked(write(ctx, agent, ctx.ws["worktree"] / path), "BOUNDARY_VIOLATION"), (agent, path)


# @spec GUARD-WRITE-011
@pytest.mark.parametrize("flow", ["idea", "triage"])
def test_idea_flow_still_allows_proposal_and_scratchpad(ctx, flow):
    set_flow(ctx, flow)
    dispatch_planner(ctx, "propose")
    assert write(ctx, "forge-planner", ctx.sd / "proposal.md")["allow"] is True
    assert write(ctx, "forge-dev", ctx.scratch / "t.txt")["allow"] is True


# @spec GUARD-WRITE-011
def test_build_flow_worktree_writes_unchanged(ctx):
    assert write(ctx, "forge-dev", ctx.ws["worktree"] / "src/a.py")["allow"] is True


# @spec GUARD-WRITE-007
def test_write_outside_every_rule_still_blocked_with_proposal_rule(ctx, tmp_path):
    dispatch_planner(ctx, "propose")
    assert blocked(write(ctx, "forge-planner", tmp_path / "random.txt"), "BOUNDARY_VIOLATION")


# ---------------------------------------------------------------- tracker index

REPO_REFERENCE = Path(__file__).resolve().parents[2]


def use_index(ctx, tmp_path, index):
    """Points ctx at a copy of guard_core.py whose directory holds `index` as trackers.json.

    `index` is a dict (written as JSON), a str (written verbatim), or None (no file).
    """
    import importlib.util
    import shutil
    d = tmp_path / f"guardcopy{len(list(tmp_path.glob('guardcopy*')))}"
    d.mkdir()
    for p in Path(ctx.guard.__file__).parent.glob("*.py"):
        shutil.copy(p, d / p.name)
    if index is not None:
        (d / "trackers.json").write_text(index if isinstance(index, str) else json.dumps(index))
    spec = importlib.util.spec_from_file_location("guard_core_copy", d / "guard_core.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ctx.guard = module
    return d / "trackers.json"


def tracker(write_cmds=(), read_cmds=()):
    ops = {}
    if write_cmds:
        ops["file"] = {"access": "write", "commands": list(write_cmds)}
    if read_cmds:
        ops["read"] = {"access": "read", "commands": list(read_cmds)}
    return {"jira": {"skill": "forge-jira", "operations": ops}}


def one_op(op):
    return json.dumps({"jira": {"skill": "s", "operations": {"o": op}}})


# @spec GUARD-TRK-001
def test_index_is_read_on_each_bash_call(ctx, tmp_path):
    path = use_index(ctx, tmp_path, tracker(["jira issue create"]))
    assert blocked(bash(ctx, "forge-dev", "jira issue create"), "COMMAND_NOT_ALLOWED")
    path.write_text(json.dumps(tracker(["jira ticket make"])))
    assert bash(ctx, "forge-dev", "jira issue create")["allow"] is True
    assert blocked(bash(ctx, "forge-dev", "jira ticket make"), "COMMAND_NOT_ALLOWED")


# @spec GUARD-TRK-001
def test_index_not_read_for_non_bash_calls(ctx, tmp_path):
    use_index(ctx, tmp_path, None)
    assert ctx("forge-dev", tool_name="Read")["allow"] is True
    assert write(ctx, "forge-dev", ctx.ws["worktree"] / "src/a.py")["allow"] is True


GOOD_OP = {"access": "write", "commands": ["jira issue create"]}
BAD_INDEXES = {
    "not-json": "{not json",
    "list": "[]",
    "string": '"x"',
    "value-not-object": json.dumps({"jira": "x"}),
    "skill-missing": json.dumps({"jira": {"operations": {"o": GOOD_OP}}}),
    "skill-not-string": json.dumps({"jira": {"skill": 3, "operations": {"o": GOOD_OP}}}),
    "operations-missing": json.dumps({"jira": {"skill": "s"}}),
    "operations-not-object": json.dumps({"jira": {"skill": "s", "operations": []}}),
    "op-not-object": one_op("x"),
    "access-missing": one_op({"commands": ["a b"]}),
    "access-invalid": one_op({"access": "admin", "commands": ["a b"]}),
    "commands-missing": one_op({"access": "read"}),
    "commands-not-list": one_op({"access": "read", "commands": "a b"}),
    "command-not-string": one_op({"access": "read", "commands": [3]}),
    "command-empty": one_op({"access": "read", "commands": [""]}),
    "command-blank": one_op({"access": "read", "commands": ["  "]}),
    "second-entry-bad": json.dumps({"jira": {"skill": "s", "operations": {"o": GOOD_OP}}, "bad": 1}),
}


# @spec GUARD-TRK-002
@pytest.mark.parametrize("name", sorted(BAD_INDEXES))
def test_invalid_index_blocks_bash(ctx, tmp_path, name):
    use_index(ctx, tmp_path, BAD_INDEXES[name])
    d = bash(ctx, "forge-reporter", "ls")
    assert blocked(d, "TRACKER_INDEX_INVALID")
    assert "trackers.json" in d["reason"]


# @spec GUARD-TRK-002
@pytest.mark.parametrize("name", ["skill-missing", "access-invalid", "command-blank"])
def test_invalid_index_is_rejected_when_python_strips_asserts(ctx, tmp_path, name):
    d = use_index(ctx, tmp_path, BAD_INDEXES[name]).parent
    child = ("import guard_core\n"
             "try:\n    guard_core._load_index()\n"
             "except ValueError:\n    print('rejected')\n"
             "else:\n    print('accepted')\n")
    run = subprocess.run([sys.executable, "-O", "-c", child], cwd=d, capture_output=True, text=True, check=True)
    assert run.stdout.strip() == "rejected"


# @spec GUARD-TRK-002
def test_missing_index_blocks_bash(ctx, tmp_path):
    use_index(ctx, tmp_path, None)
    d = bash(ctx, "forge-reporter", "ls")
    assert blocked(d, "TRACKER_INDEX_INVALID")
    assert "trackers.json" in d["reason"]


# @spec GUARD-TRK-002
def test_invalid_index_blocks_before_any_command_part(ctx, tmp_path):
    use_index(ctx, tmp_path, "{bad")
    assert blocked(bash(ctx, "forge-dev", "git push"), "TRACKER_INDEX_INVALID")


# @spec GUARD-TRK-002
def test_empty_index_object_is_valid(ctx, tmp_path):
    use_index(ctx, tmp_path, {})
    assert bash(ctx, "forge-dev", "ls")["allow"] is True


# @spec GUARD-TRK-003
def test_command_match_is_a_word_prefix(ctx, tmp_path):
    use_index(ctx, tmp_path, tracker(["jira issue create"]))
    assert blocked(bash(ctx, "forge-dev", "jira issue create"), "COMMAND_NOT_ALLOWED")
    assert blocked(bash(ctx, "forge-dev", "jira issue create --title x"), "COMMAND_NOT_ALLOWED")
    assert bash(ctx, "forge-dev", "jira issue created")["allow"] is True
    assert bash(ctx, "forge-dev", "jira issue")["allow"] is True
    assert bash(ctx, "forge-dev", "jira issue view 3")["allow"] is True
    assert bash(ctx, "forge-dev", "echo jira issue create")["allow"] is True


# @spec GUARD-TRK-003
def test_command_word_is_compared_by_basename(ctx, tmp_path):
    use_index(ctx, tmp_path, tracker(["jira issue create"]))
    assert blocked(bash(ctx, "forge-dev", "/usr/local/bin/jira issue create"), "COMMAND_NOT_ALLOWED")


# @spec GUARD-TRK-003
def test_single_word_command_matches_any_arguments(ctx, tmp_path):
    use_index(ctx, tmp_path, tracker(["jiractl"]))
    assert blocked(bash(ctx, "forge-dev", "jiractl anything at all"), "COMMAND_NOT_ALLOWED")


# @spec GUARD-CMD-001
@pytest.mark.parametrize("command", ["echo hi && jira issue create", "ls; jira issue create", "FOO=1 jira issue create",
                                     "env -i X=1 jira issue create", "bash -c 'jira issue create'",
                                     "true || jira issue create", "ls | jira issue create"])
def test_index_write_command_words_are_checked(ctx, tmp_path, command):
    use_index(ctx, tmp_path, tracker(["jira issue create"]))
    assert blocked(bash(ctx, "forge-dev", command), "COMMAND_NOT_ALLOWED")


# @spec GUARD-CMD-013
@pytest.mark.parametrize("tracker_name", [None, "github", "jira"])
def test_index_write_commands_only_by_reporter(ctx, tmp_path, tracker_name):
    from conftest import read_state, write_state
    use_index(ctx, tmp_path, tracker(["jira issue create"]) | {
        "github": {"skill": "forge-github-gh",
                   "operations": {"f": {"access": "write", "commands": ["gh issue create"]}}}})
    state = read_state(ctx.ws["state_path"])
    state["identity"]["tracker"] = tracker_name
    write_state(ctx.ws["state_path"], state)
    for command in ["jira issue create", "gh issue create --title x"]:
        assert bash(ctx, "forge-reporter", command)["allow"] is True, command
        for agent in AGENTS:
            if agent != "forge-reporter":
                assert blocked(bash(ctx, agent, command), "COMMAND_NOT_ALLOWED"), (agent, command)


# @spec GUARD-CMD-013
def test_index_read_commands_are_open_to_everyone(ctx, tmp_path):
    use_index(ctx, tmp_path, tracker(["jira issue create"], ["jira issue view"]))
    for agent in AGENTS:
        assert bash(ctx, agent, "jira issue view 3")["allow"] is True, agent


# @spec GUARD-CMD-013
def test_real_index_gh_issue_create_and_comment_only_by_reporter(ctx):
    for command in ["gh issue create --title x", "gh issue comment 3 -b hi"]:
        assert bash(ctx, "forge-reporter", command)["allow"] is True, command
        for agent in AGENTS:
            if agent != "forge-reporter":
                assert blocked(bash(ctx, agent, command), "COMMAND_NOT_ALLOWED"), (agent, command)


# @spec GUARD-CMD-006
def test_issue_comment_is_not_in_the_fixed_gh_list(ctx, tmp_path):
    use_index(ctx, tmp_path, {})  # no write commands in the index: the fixed list alone decides
    assert bash(ctx, "forge-scout", "gh issue comment 3 -b hi")["allow"] is True
    assert blocked(bash(ctx, "forge-scout", "gh pr comment 3 -b hi"), "COMMAND_NOT_ALLOWED")


# @spec GUARD-CMD-012
@pytest.mark.parametrize("command", ["gh --repo a/b issue create", "gh -R a/b issue view 3", "gh --version",
                                     "gh issue --repo a/b create", "gh issue -R a/b comment 3",
                                     "gh pr -R a/b view 3", "gh repo --help"])
def test_gh_flags_before_the_subcommand_are_blocked(ctx, command):
    for agent in ["forge-reporter", "forge-scout", "forge-dev"]:
        assert blocked(bash(ctx, agent, command), "COMMAND_NOT_ALLOWED"), (agent, command)


# @spec GUARD-CMD-012
@pytest.mark.parametrize("command", ["gh api -X GET repos/a/b", "gh api --method GET repos/a/b",
                                     "gh issue view 3 --repo a/b", "gh pr view 3 -R a/b", "gh issue list --json number"])
def test_gh_flags_after_the_subcommand_pass(ctx, command):
    assert bash(ctx, "forge-scout", command)["allow"] is True


# @spec GUARD-CMD-012
def test_gh_flag_check_applies_through_wrappers(ctx):
    assert blocked(bash(ctx, "forge-reporter", "bash -c 'gh -R a/b issue create'"), "COMMAND_NOT_ALLOWED")


# @spec GUARD-CMD-016
@pytest.mark.parametrize("command, reporter_ok", [("gh issue new --title x", True), ("gh pr new --fill", True),
                                                  ("gh repo new x", False)])
def test_new_is_read_as_create(ctx, command, reporter_ok):
    assert bash(ctx, "forge-reporter", command)["allow"] is reporter_ok
    assert blocked(bash(ctx, "forge-scout", command), "COMMAND_NOT_ALLOWED")
    assert blocked(bash(ctx, "forge-dev", command), "COMMAND_NOT_ALLOWED")


# @spec GUARD-CMD-016
def test_issue_new_matches_the_index_as_create(ctx, tmp_path):
    use_index(ctx, tmp_path, {"github": {"skill": "s", "operations": {
        "f": {"access": "write", "commands": ["gh issue create"]}}}})
    assert blocked(bash(ctx, "forge-scout", "gh issue new"), "COMMAND_NOT_ALLOWED")
    assert bash(ctx, "forge-reporter", "gh issue new")["allow"] is True


# @spec GUARD-CMD-014
@pytest.mark.parametrize("sub", ["issue edit", "issue close", "issue reopen", "issue delete", "issue transfer",
                                 "issue lock", "issue unlock", "issue pin", "issue unpin", "issue develop",
                                 "label create", "label edit", "label delete", "label clone", "issue artifact"])
@pytest.mark.parametrize("tail", ["", " 3", " 3 --reason x"])
def test_gh_issue_and_label_mutations_blocked_for_everyone(ctx, sub, tail):
    for agent in ["forge-reporter", "forge-publisher", "forge-scout", "forge-dev"]:
        assert blocked(bash(ctx, agent, f"gh {sub}{tail}"), "COMMAND_NOT_ALLOWED"), (agent, sub, tail)


# @spec GUARD-CMD-014
def test_gh_issue_and_label_reads_allowed(ctx):
    for command in ["gh issue view 3", "gh issue list", "gh label list"]:
        assert bash(ctx, "forge-scout", command)["allow"] is True, command


# @spec GUARD-CMD-015
@pytest.mark.parametrize("command", ["gh issue edit 3", "gh issue artifact", "gh label delete x", "gh repo delete a/b",
                                     "gh pr merge 3", "gh release create v1", "gh --repo a/b issue create",
                                     "git reset --hard", "git rebase main", "git push --force",
                                     "git push --mirror"])
def test_index_write_match_does_not_allow_always_blocked_commands(ctx, tmp_path, command):
    words = command.split()
    prefixes = [" ".join(words[:2]), " ".join(words[:3]), words[0]]
    use_index(ctx, tmp_path, {"t": {"skill": "s", "operations": {
        "w": {"access": "write", "commands": prefixes}}}})
    for agent in ["forge-reporter", "forge-publisher"]:
        assert blocked(bash(ctx, agent, command), "COMMAND_NOT_ALLOWED"), (agent, command)


# @spec GUARD-TRK-004, GUARD-TRK-005
def test_reference_index_github_entry():
    index = json.loads((REPO_REFERENCE / "trackers.json").read_text())
    gh = index["github"]
    assert gh["skill"] == "forge-github-gh"
    ops = gh["operations"]
    writes = {k: v["commands"] for k, v in ops.items() if v["access"] == "write"}
    assert writes == {"file_issue": ["gh issue create"], "comment_issue": ["gh issue comment"]}
    assert ops["read_issue"]["access"] == "read"
    assert ops["read_issue"]["commands"] == ["gh issue view", "gh api", "gh pr view"]
    assert ops["search_related"]["access"] == "read"
    assert ops["search_related"]["commands"] == ["gh issue list", "gh pr list"]


# @spec GUARD-TRK-006
def test_scripts_index_is_a_symlink_to_the_reference_index():
    link = REPO_REFERENCE / "scripts" / "trackers.json"
    assert link.is_symlink()
    assert os.readlink(link) == "../trackers.json"
    assert link.resolve() == (REPO_REFERENCE / "trackers.json").resolve()


# ------------------------------------------------------------ background calls


def background(ctx, agent, command, **kw):
    return ctx(agent, tool_name="Bash", command=command, background=True, **kw)


# @spec GUARD-BG-001
@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize("command", ["ls", "uvx pytest -q", "git status"])
def test_background_shell_calls_are_blocked_for_every_agent(ctx, agent, command):
    d = background(ctx, agent, command)
    assert blocked(d, "BACKGROUND_CALL")
    assert "foreground" in d["reason"]
    assert "forge_spoke.py run-tests" in d["reason"]


# @spec GUARD-BG-001
def test_foreground_shell_calls_pass_the_background_check(ctx):
    assert ctx("forge-dev", tool_name="Bash", command="ls", background=False)["allow"] is True
    assert bash(ctx, "forge-dev", "ls")["allow"] is True


# @spec GUARD-ORDER-001
def test_background_check_comes_before_the_command_check(ctx):
    assert blocked(background(ctx, "forge-dev", "git push"), "BACKGROUND_CALL")
    assert blocked(background(ctx, "forge-dev", "echo 'unclosed"), "BACKGROUND_CALL")


# @spec GUARD-ORDER-001
def test_earlier_checks_come_before_the_background_check(ctx):
    assert blocked(background(ctx, "forge-dev", "ls", session="stranger"), "NO_ACTIVE_WORKSTREAM")
    same = dict(tool_input={"command": "ls", "run_in_background": True}, agent_id="a1")
    for _ in range(3):
        assert blocked(background(ctx, "forge-dev", "ls", **same), "BACKGROUND_CALL")
    assert blocked(background(ctx, "forge-dev", "ls", **same), "DUPLICATE_CALL")
    (ctx.ws["worktree"] / ".STOP_FORGE").write_text("")
    assert blocked(background(ctx, "forge-dev", "ls"), "KILL_SWITCH")


# ------------------------------------------------------------------------ order


# @spec GUARD-ORDER-001
def test_record_written_before_kill_switch(ctx):
    env = dispatched(ctx, "forge-dev")
    (ctx.ws["worktree"] / ".STOP_FORGE").write_text("")
    assert blocked(ctx("forge-dev", tool_name="Read"), "KILL_SWITCH")
    assert agents(env) == ["forge-dev"]


# @spec GUARD-ORDER-001
def test_kill_switch_before_workstream_lookup(ctx):
    (ctx.ws["worktree"] / ".STOP_FORGE").write_text("")
    assert blocked(ctx("forge-dev", session="stranger"), "KILL_SWITCH")


# @spec GUARD-ORDER-001
def test_workstream_lookup_before_duplicates(ctx):
    same = dict(tool_name="Read", tool_input={"file_path": "x"}, agent_id="a1", session="stranger")
    for _ in range(4):
        d = ctx("forge-dev", **same)
    assert blocked(d, "NO_ACTIVE_WORKSTREAM")


# @spec GUARD-ORDER-001
def test_duplicates_before_write_check(ctx):
    target = ctx.ws["worktree"] / "tests/t.py"
    same = dict(tool_name="Write", target=target, agent_id="a1",
                tool_input={"file_path": str(target), "content": "x"})
    for _ in range(3):
        assert blocked(ctx("forge-dev", **same), "BOUNDARY_VIOLATION")
    assert blocked(ctx("forge-dev", **same), "DUPLICATE_CALL")


# @spec GUARD-ORDER-001
def test_other_tools_pass_after_early_checks(ctx):
    for tool in ["Read", "Grep", "Glob", "WebFetch"]:
        assert ctx("forge-council-critic", tool_name=tool)["allow"] is True


# @spec GUARD-WRITE-012
@pytest.mark.parametrize("dispatched_agent, mode, allowed", [
    ("forge-planner", "shape", True), ("forge-planner", "repair", True), ("forge-planner", "propose", False),
    ("forge-spec-writer", "repair", False), (None, None, False),
])
def test_shape_md_is_written_only_by_the_dispatched_planner_in_shape_or_repair(ctx, dispatched_agent, mode, allowed):
    from conftest import read_state, write_state
    state = read_state(ctx.ws["state_path"])
    state["lifecycle"]["dispatched"] = dispatched_agent and {
        "dispatch_id": "d-123", "agent": dispatched_agent, "mode": mode, "base_sha": "0" * 40}
    write_state(ctx.ws["state_path"], state)
    for agent in AGENTS:
        d = write(ctx, agent, ctx.sd / "shape.md")
        assert d["allow"] is (allowed and agent == "forge-planner"), agent


# @spec GUARD-CMD-001, GUARD-CMD-018, GUARD-CMD-020
def test_ci_wait_commands_are_read_whole_and_allowed_for_scout(ctx):
    ci = REPO_REFERENCE / "skills/forge-github-gh/references/ci.md"
    blocks = [textwrap.dedent(b) for b in re.findall(r"^ *```bash\n(.*?)^ *```", ci.read_text(), re.M | re.S)]
    definitions = next(b for b in blocks if "read_ci()" in b)
    commands = [re.sub(r"<[a-z]+>", "x", b.replace("<definitions>\n", definitions)) for b in blocks]
    assert len(commands) == 4
    assert_allowed(ctx, commands, agent="forge-scout")
    assert_blocked(ctx, [c + "git push\n" for c in commands], agent="forge-scout")


# -------------------------------------- keywords, redirects, expansions, patterns


def assert_value_error(ctx, commands):
    for command in commands:
        with pytest.raises(ValueError):
            bash(ctx, "forge-dev", command)


# @spec GUARD-CMD-001
def test_keywords_and_repeated_env_before_the_command_word_are_skipped(ctx):
    assert_blocked(ctx, [
        "if git push; then :; fi",
        "if true; then git push; fi",
        "if a; then :; elif git push; then :; fi",
        "if a; then :; else git push; fi",
        "while git push; do :; done",
        "until git push; do :; done",
        "for x in 1; do git push; done",
        "{ git push; }",
        "f() { git push; }",
        "! git push",
        "'then' git push",
        "\\do git push",
        "then FOO=1 git push",
        "! if FOO=1 then git push",
        "env A=1 env -i B=2 git push",
        "do env A=1 git push",
        "for i in 1; do git push; done",
    ])
    assert_allowed(ctx, [
        "echo then git push",
        "echo { git push",
        "grep -rn git push",
        "if true; then git commit -m x; fi",
    ])


# @spec GUARD-CMD-018
def test_comment_after_a_case_pattern_paren_is_dropped(ctx):
    assert_allowed(ctx, [
        "case x in a)# ; git push\n;; esac",
        "case x in\n a)# don't\n ls;; esac",
        "case x in a) ls;; b)# ; git push\n;; esac",
        "case b in\na)# don't\nls;;\nesac",
    ])
    assert_blocked(ctx, [
        "case x in a)# c\ngit push;; esac",
        "case b in\na)# don't\nls;;\nb) git push;;\nc)# isn't\nls;;\nesac",
    ])


# @spec GUARD-CMD-019
def test_hash_in_a_double_bracket_pattern_group_is_kept(ctx):
    assert_blocked(ctx, [
        "[[ a =~ x(#b) ]]; git push",
        "[[ a == (#i)A ]]; git push",
        "[[ a = ( #b) ]]; git push",
        "[[ a != (b|(#c)) ]]; git push",
        "[[ a =~ (b) ]]; git push",
        "[[ a =~ (#b) ]]; git push",
        "[[ a =~ (b|#c) ]]; git push",
        "[[ a == (#b)a ]]; git push",
        "[[ a =~ '(#b)' ]]; git push",
    ])
    assert_allowed(ctx, [
        "[[ $l =~ ^(#|$) ]] && echo c",
        "[[ a =~ (b) ]] # ; git push",
    ])


# @spec GUARD-CMD-020
def test_command_in_a_process_substitution_is_checked(ctx):
    assert_blocked(ctx, ["cat <(git push)", "diff <(ls) <(git push)", "echo >(git push)", "tee >(git push)"])


# @spec GUARD-CMD-023
def test_second_dollar_of_a_double_dollar_starts_no_dollar_quoted_string(ctx):
    assert_allowed(ctx, ["echo $$'a\\' # ; git push"])
    assert_blocked(ctx, ["echo $$'a\\'; git push"])


# @spec GUARD-CMD-026
def test_delimiter_prefix_line_raises_only_for_a_paren_after_the_delimiter(ctx):
    assert_blocked(ctx, ['x="$(cat <<\'a)\'\na)b\na)\n)"; git push'])
    assert_raises(ctx, r"starts with the delimiter and holds a \)", [
        'x="$(cat <<\'a)\'\na) )\na)\n)"',
    ])


# @spec GUARD-CMD-030
@pytest.mark.parametrize("operator", ["<", ">", ">>", ">|", "<>", "<&", ">&", "&>", "&>>", "<<", "<<-", "<<<",
                                      ">>|", ">&|", "&>|", "&>>|", ">>&"])
def test_redirects_are_dropped_wherever_they_stand(ctx, operator):
    assert_blocked(ctx, [
        f"git {operator} f push",
        f"git {operator}f push",
        f"{operator} f git push",
        f"git commit -m x {operator} f --amend",
    ])


# @spec GUARD-CMD-030
def test_redirect_descriptors_and_targets_are_dropped_with_the_operator(ctx):
    assert_blocked(ctx, [
        "git >/dev/null push",
        "git 2>&1 push",
        "git 2>/dev/null push",
        "git {fd}>log push",
        "env >f git push",
        "then >f git push",
        "echo >\ngit push",  # a separator before the target: it is no target
        "cat < <(git push)",  # <( starts a process substitution
        ">/dev/null git push",
        "</dev/null git push",
        "2>&1 git push",
        "git push >/dev/null",
    ])
    assert_blocked(ctx, ["git push >log --force"], agent="forge-publisher")
    assert_allowed(ctx, [
        "git a2>f push",  # the digits are not the whole word
        "git 2 >f push",  # nor directly before the operator
        "git status >log 2>&1",
        "echo > git push",
    ])


# @spec GUARD-CMD-031
def test_quoted_or_escaped_redirect_characters_stay_in_their_word(ctx):
    assert_blocked(ctx, [
        'git commit -m ">" --amend',
        "git commit -m '<' --amend",
        "git commit -m \\> --amend",
        'git commit -m "2>" --amend',
        "git commit -m '>&' --amend",
    ])
    assert_blocked(ctx, ['git push ">" --force'], agent="forge-publisher")
    assert_allowed(ctx, ["git '>' push", "git \\> push"])


# @spec GUARD-CMD-032
def test_separators_before_a_redirect_still_split_the_command(ctx):
    assert_blocked(ctx, [
        "true;>log git push",
        "true&&>log git push",
        "true|>log git push",
        "true\n>log git push",
        "(>log git push)",
        "true;&>log git push",
    ])
    assert_allowed(ctx, ["true&>log git push", "true &>>log git push"])


# @spec GUARD-CMD-033
def test_dollar_quoted_escapes_are_decoded(ctx):
    assert_blocked(ctx, [
        "git $'push'",
        "$'git' push",
        "git $'\\x70ush'",
        "git $'\\160ush'",
        "git $'\\u0070ush'",
        "git pu$'\\163'h",
        "git $'\\U00000070ush'",
        "bash -c $'echo hi\\ngit push'",
        "bash -c $'git\\tpush'",
        "bash -c $'bash -c \\'git push\\''",
        "bash -c $'bash -c \\\"git push\\\"'",
        "bash -c $'git pu\\\\sh'",  # \\ is one backslash, which the inner shell removes
        "bash -c $'git push'",
    ])
    assert_allowed(ctx, [
        "git $'pu\\sh'",  # an unknown escape stays as written
        "bash -c $'echo hi\\cJgit push'",
        "git \"$'push'\"",  # inside double quotes
    ])


# @spec GUARD-CMD-034
def test_decoded_characters_count_as_quoted(ctx):
    assert_blocked(ctx, [
        "git commit -m $'a\\n;' --amend",
        "git commit -m $'\\x3b' --amend",
        "git commit -m $'\\n' --amend",
        "git commit -m $'\\x3e' --amend",
        "echo $'\\x23' ; git push",
    ])
    assert_allowed(ctx, ["echo $'\\x3b' git push", "echo $'a\\n' git push"])


# @spec GUARD-CMD-035
def test_decoded_null_ends_the_dollar_quoted_string_text(ctx):
    assert_blocked(ctx, [
        "git $'push\\0junk'",
        "git $'pu\\x00zz'sh",
        "git $'pu\\u0000zz'sh",
        "git $'\\0'push",
    ])


# @spec GUARD-CMD-036
def test_dollar_double_quoted_string_is_read_as_double_quoted(ctx):
    assert_blocked(ctx, [
        'bash -c $"git push"',
        'git $"push"',
        '$"git" push',
        'git commit -m $";" --amend',
        'echo "$"; git push',
    ])
    assert_allowed(ctx, ['echo $"a" # ; git push', 'bash -c $$"git push"'])


# @spec GUARD-CMD-037
def test_hash_after_an_unmatched_paren_following_a_bracketed_case_raises(ctx):
    assert_value_error(ctx, [
        "echo $(case x in x) echo b;; esac)#b; git push",
        "x=$(case x in x) ls;; esac)#b; git push",
        "cat <(case x in x) ls;; esac)#b; git push",
        "x=$(cat <<E\n1) first\nE\n)#b; git push",
        "x=$(cat <\\\n<E\n1) first\nE\n)#b; git push",  # << split over two lines
        "echo $(ca\\\nse x in x) echo b;; esac)#b; git push",  # case split over two lines
        ": <(( : x=1 #)\n))#d|git push",
        "$( ()#(\n))#|git push",
    ])
    assert_allowed(ctx, [
        "echo $(case x in x) echo b;; esac) #b; git push",  # a space: a comment
        "echo $(ls))# ; git push",  # no case in the closed bracket
        "(echo case); a)# ; git push",  # a plain (...) does not count
        "d=$(date)\ncase $1 in\n  a)# note\n  ls;;\nesac",
    ])


# @spec GUARD-CMD-038
def test_double_bracket_pattern_groups_hide_no_later_command(ctx):
    assert_blocked(ctx, [
        "[[ a =~ (b c)(#d) ]]; git push",
        "[[ a == x(b|c)(#d) ]]; git push",
        "[[ a != (b)#d ]]; git push",
        "[[ a = (b)#d ]]; git push",
        "[[ a =~ (b)#d; git push",  # no ]] follows
    ])
    assert_allowed(ctx, [
        "[[ -n x ]] && echo == (a)# ; git push",  # after ]]
        "echo =~ (a)# ; git push",  # no [[
    ])


# @spec GUARD-CMD-038, GUARD-CMD-041
def test_push_after_a_double_bracket_pattern_on_the_line_after_the_operator_is_blocked(ctx):
    assert_blocked(ctx, ["[[ a ==\n(b)#d ]]; git push", "[[ a ==\n(#b)a ]]; git push"])


# @spec GUARD-CMD-039
def test_command_around_an_unquoted_expansion_is_checked_whole(ctx):
    assert_blocked(ctx, [
        "git commit -m $(date) --amend",
        "git commit -m ${MSG} --amend",
        "git commit -m ${x:-a b} --amend",
        "git commit -m $((1 + 2)) --amend",
        "git commit -F <(cat m) --amend",
        "git commit -F >(cat) --amend",
        "git commit -F =(cat m) --amend",
        "git commit -m $(echo $(date)) --amend",
        "$(true) git push",  # the command as written is still checked
        "git commit -m ${x:-;} --amend",
        "git commit -m $((1|2)) --amend",
        'git commit -m "$(date)" --amend',
    ])
    assert_blocked(ctx, [
        "git push $(echo origin) --force",
        "git push x=(a b) --force",
    ], agent="forge-publisher")
    assert "git push ... --force" in bash(ctx, "forge-publisher", "git push $(echo origin) --force")["reason"]
    assert_allowed(ctx, ["git commit -m $(date)", "echo ${x} git push"])


# @spec GUARD-CMD-040
def test_text_inside_an_unquoted_expansion_is_checked_as_a_command(ctx):
    assert_blocked(ctx, [
        "echo $(git commit -m $(date) --amend)",
        "cat <(git commit -m ${x} --amend)",
        "echo ${y:-$(git commit -F <(ls) --amend)}",
        "echo $(git commit -m \";\" $(date) --amend)",
        "echo ${x:-;git push}",
        "x=${ git push; }",
    ])
    assert_blocked(ctx, ["echo $(git push $(echo origin) --force)"], agent="forge-publisher")


# @spec GUARD-CMD-041
def test_unclear_comment_in_a_double_bracket_pattern_raises(ctx):
    assert_value_error(ctx, [
        # an apostrophe in the comment would pair with a later one and hide the push
        "[[ a =~ (b $(echo b # don't\n)) ]]\ngit push\necho 'x'",
        "[[ a =~ (b #c\n) ]]; git push",  # a newline follows the #
    ])
    assert_blocked(ctx, [
        # no newline follows the #, so there is no later line to hide
        "[[ -n x &&\na =~ (#b) ]]; git push",
        "[[ a =~ (#b); git push",
        "[[ a =~ $(ls)(#b) ]]; git push",
        "[[ a == <(ls)(#b) ]]; git push",
        "[[ a =~ ((\n#b)) ]]; git push",
        "[[ a =~ ((#b)) ]]; git push",
        "[[ -n a && # don't\n-n b ]]\ngit push",  # a comment outside any pattern
        "[[ a =~ (b)\n]]; git push",
        "[[ a =~\nx(a#b) ]]; git push",  # the # starts no word
    ])


# @spec GUARD-CMD-041
def test_hash_after_an_escaped_paren_in_a_double_bracket_pattern_starts_no_comment(ctx):
    assert_allowed(ctx, ["[[ -n x &&\na =~ (x\\)#) ]]; ls"])
    assert_blocked(ctx, ["[[ -n x &&\na =~ (x\\)#) ]]; git push"])
    assert_value_error(ctx, ["[[ -n x &&\na =~ ((x\\\\)#) ]]; ls\nls"])  # the backslash is escaped, not the )
    # continued lines between ) and # do not hide the ) from the check
    assert_value_error(ctx, [
        "[[ a =~ (b $( (:)\\\n# don't\n)) ]]\ngit push\n# it's",
        "[[ a =~ (b $( (:)\\\n\\\n# don't\n)) ]]\ngit push\n# it's",
    ])
    assert_allowed(ctx, ["[[ -n x &&\na =~ (x\\)\\\n#) ]]; ls"])


# @spec GUARD-CMD-038, GUARD-CMD-041
def test_words_inside_a_double_bracket_pattern_end_neither_it_nor_the_double_bracket(ctx):
    assert_value_error(ctx, [
        "[[ a =~ (b $(test a = b # don't ) ]]\n)) ]]\ngit push\n# it's",
        "[[ a =~ (b $(echo ]] # don't ) ]]\n)) ]]\ngit push\n# it's",
        "[[ a =~ (b $([[ x ]]; echo # don't ) ]]\n)) ]]\ngit push\n# it's",
        "[[ a == (b $(x == y # don't ) ]]\n)) ]]\ngit push\n# it's",
        "[[ a =~ (b $(echo = b # don't ) ]]\n)) ]]\ngit push\n# it's",
        # zsh's =(...) directly after an operator or a word of the [[ ]]
        "! [[ a =~ =(: # don't ) ]]\n) ]]\ngit push\n# it's",
        "! [[ a = =(: # don't ) ]]\n) ]]\ngit push\n# it's",
        "! [[ =(: # don't ) ]]\n) ]]\ngit push\n# it's",
        "! [[ -f =(: # don't ) ]]\n) ]]\ngit push\n# it's",
        "! [[ -n x && =(: # don't ) ]]\n) ]]\ngit push\n# it's",
        "! [\\\n[ a =~ =(: # don't ) ]]\n) ]]\ngit push\n# it's",  # [[ split
    ])
    assert_blocked(ctx, [
        "[[ a =~(b)(#d) ]]; git push",
        '[[ "$(echo ]])" =~ (b)(#d) ]]; git push',
        '[[ "$(echo ]])" == (#b)a ]]; git push',
    ])


# @spec GUARD-CMD-039
def test_continued_line_inside_a_substitution_opener_keeps_the_command_whole(ctx):
    assert_blocked(ctx, ["git commit -F <\\\n(cat m) --amend"])


# ---------------------------------- here-documents outside double quotes, nesting limits


# @spec GUARD-CMD-042
def test_quote_or_bracket_left_open_in_an_unquoted_context_heredoc_body_raises(ctx):
    assert_value_error(ctx, [
        "cat <<E\ndon't\nE\ngit push # it's",
        "cat <<'E'\ndon't\nE\ngit push # it's",
        'cat <<E\nsay "a\nE\ngit push # "',
        "cat <<E\na ` b\nE\ngit push # `",
        "cat <<E\n:(\nE\ngit status",
        "cat <<E\n$(\nE\ngit status",
        "cat <<E\n${x\nE\ngit status",
        "cat <<E\n$[1\nE\ngit status",
        "x=$(cat <<E\n:(\nE\n)\ngit push",
        # the <<, with only (...), $(...), process substitutions, and array assignments around it
        "x=$(cat <<E\ndon't\nE\n)\ngit push # it's",
        "(cat <<E\ndon't\nE\n)\ngit push # it's",
        "cat <(cat <<E\ndon't\nE\n)\ngit push # it's",
        # the body starts after the bracket that holds the << has closed
        "(cat <<E)\ndon't\nE\ngit push # it's",
        "x=$(cat <<E)\ndon't\nE\ngit push # it's",
        # several here-documents on a line: each body on its own
        "cat <<A <<B\nx\nA\ndon't\nB\ngit push # it's",
        "cat <<A <<B\ndon't\nA\nit's\nB\nls",
        # an earlier << with no delimiter line
        "a[1<<2]=3\ncat <<E\ndon't\nE\ngit push # it's",
    ])


# @spec GUARD-CMD-042
def test_heredoc_body_that_closes_what_it_opens_is_allowed(ctx):
    assert_allowed(ctx, [
        "cat <<E\necho \"a (b)\" 'c' `d` $(e) ${f}\nE\nls # it's",
        "cat <<E\n# don't\nE\nls # it's",
        "x=$(cat <<E\n1) first\nE\n)\nls",  # a lone ) opens nothing
        "cat <<E\nbody (",  # no delimiter line
        "cat <<E; echo '('",  # no newline after the <<
        "cat <<A <<B\n(x)\nA\n'y'\nB\nls",
        "a[1<<2]=3\nls",
    ])


# @spec GUARD-CMD-042, GUARD-CMD-043
def test_text_that_starts_no_followed_heredoc_raises_nothing(ctx):
    assert_allowed(ctx, [
        "cat <<E\ncout <<$x\nE\nls",  # in the body of another here-document
        "echo $((1<<2))\nls",
        "(( x = 1 << $y ))\nls",
        "echo ${x:-<<$y}\nls",
        "echo `cat <<$X`\nls",
        "echo '<<$x'\nls",
        "ls # <<$x\nls",
        "cat <<<$x\nls",
    ])


# @spec GUARD-CMD-028, GUARD-CMD-042
@pytest.mark.parametrize("operator, body", DELIMITER_LINE_CASES)
def test_unquoted_context_heredoc_body_ends_at_its_delimiter_line(ctx, operator, body):
    assert_value_error(ctx, [f"cat {operator}\n{body}\ngit push # it's"])


# @spec GUARD-CMD-028, GUARD-CMD-042
def test_a_line_that_is_not_the_delimiter_does_not_end_the_body_outside_quotes(ctx):
    assert_allowed(ctx, [
        "cat <<EOF\ndon't\n EOF\ndon't\nEOF\nls",
        "cat <<EOF\ndon't\n\tEOF\ndon't\nEOF\nls",
        "cat <<'EOF'\ndon't\nEO\\\nF\ndon't\nEOF\nls",
    ])


# @spec GUARD-CMD-043
@pytest.mark.parametrize("command", [
    # a delimiter that is not a plain word
    "cat <<\nls",
    "cat << ;\nls",
    "cat <<#x\n#x",
    "cat << #EOF\n#EOF",
    "cat <<$X\n$X",
    "cat <<'$X'\n$X",
    "cat <<a`b`\nls",
    "cat <<'a`b'\na`b",
    "cat <<'a\\b'\na\\b",
    "cat <<a\\\\b\na\\b",
    "cat <<'a\nb'\na\nb",
    # a body line that starts with the delimiter and holds a )
    "cat <<EOF\nEOF)\nEOF",
    "cat <<EOF\nEOF x)\nEOF",
    "cat <<EOF\nEOF)\ngit status",  # no delimiter line follows
    # opened after the << and still open where the body would start
    "cat <<E `echo\n`\nE",
    "cat <<E $(echo\n)\nE",
    "cat <<E ${x\n}\nE",
    "cat <<E $((1 +\n2))\nE",
    "cat <<E $[1 +\n2]\nE",
    "cat <<E <(echo\n)\nE",
    "cat <<E; x=(\n)\nE",
])
def test_unreadable_heredoc_outside_double_quotes_raises(ctx, command):
    assert_value_error(ctx, [command])


# @spec GUARD-CMD-043
def test_readable_heredoc_outside_double_quotes_is_allowed(ctx):
    assert_allowed(ctx, [
        "cat <<'E)'\nE)x\nE)\nls",
        "cat <<E `echo x` $(date) ${y}\nbody\nE",  # closed before the body starts
        "cat <<E; (\nbody\nE\n)",  # a plain (...) may stay open
        "x=$(cat <<E\nbody\nE\n)",  # opened before the <<
    ])


def nested_shell(command, times):
    for _ in range(times):
        command = f"bash -c {shlex.quote(command)}"
    return command


# @spec GUARD-CMD-010, GUARD-CMD-046
def test_five_nested_shells_are_checked_and_a_sixth_raises(ctx):
    assert_blocked(ctx, [nested_shell("git push", 5)])
    assert_allowed(ctx, [nested_shell("ls", 5)])
    assert_value_error(ctx, [nested_shell("git push", 6), nested_shell("ls", 6), nested_shell("ls", 7),
                             f"echo $({nested_shell('ls', 6)})"])


# @spec GUARD-CMD-045, GUARD-CMD-046
def test_sixth_nested_string_already_checked_raises_nothing(ctx):
    assert_allowed(ctx, ["bash -c ls; " + nested_shell("ls", 6)])


# @spec GUARD-CMD-045
@pytest.mark.parametrize("command", [
    "bash -c 'ls marker'; sh -c 'ls marker'; zsh -c 'ls marker'",
    "echo $(bash -c 'ls marker')",  # as written and inside the expansion
    "bash -c 'ls marker' $(date)",  # as written and around the expansion
    "bash -c \"bash -c 'ls marker'\"; bash -c 'ls marker'",
])
def test_each_command_string_is_checked_once_per_call(ctx, monkeypatch, command):
    seen = []
    scan = ctx.guard._scan
    monkeypatch.setattr(ctx.guard, "_scan", lambda text: seen.append(text) or scan(text))
    assert_allowed(ctx, [command])
    assert seen.count("ls marker") == 1, seen
    assert_allowed(ctx, [command])  # the next call checks it again
    assert seen.count("ls marker") == 2, seen


# @spec GUARD-CMD-045
def test_checked_strings_are_not_remembered_across_calls(ctx):
    assert_allowed(ctx, ["bash -c 'git push'"], agent="forge-publisher")
    assert_blocked(ctx, ["bash -c 'git push'"])


def wrapped(opener, inner, closer, times):
    return opener * times + inner + closer * times


# @spec GUARD-CMD-044
@pytest.mark.parametrize("build, limit", [
    (lambda n: wrapped("( ", "ls", " )", n), 20),
    (lambda n: "echo " + wrapped("$(echo ", "a", ")", n), 20),
    (lambda n: "echo " + wrapped("${x:-", "a", "}", n), 20),
    (lambda n: "echo " + wrapped("$[ ", "1", " ]", n), 20),
    (lambda n: "echo " + wrapped("@(", "a", ")", n), 20),
    (lambda n: "cat " + wrapped("<(cat ", "a", ")", n), 20),
    (lambda n: "echo " + wrapped('"$(echo ', "a", ')"', n), 10),  # a quote and a bracket each
    (lambda n: wrapped("( ", "echo `ls`", " )", n), 19),
    (lambda n: wrapped("( ", "(( 1 ))", " )", n), 18),
    (lambda n: wrapped("( ", "echo $((1))", " )", n), 18),
], ids=["paren", "substitution", "parameter", "bracket", "pattern", "process", "quoted", "backquote",
        "double-paren", "arithmetic"])
def test_more_than_twenty_open_constructs_raise(ctx, build, limit):
    assert_allowed(ctx, [build(limit)])
    assert_value_error(ctx, [build(limit + 1)])


# @spec GUARD-CMD-044
def test_literal_and_closed_brackets_do_not_count_toward_the_limit(ctx):
    brackets = "(" * 30
    assert_allowed(ctx, [
        f"echo '{brackets}'",
        f'echo "{brackets}"',
        "echo " + "\\(" * 30,
        f"ls # {brackets}",
        f"x=\"$(cat <<'E'\n{brackets}\nE\n)\"",
        "( ls ); " * 30,
    ])


# @spec GUARD-CMD-037
def test_hash_after_a_plain_paren_following_a_bracketed_case_raises(ctx):
    assert_value_error(ctx, [
        "(echo $(case x in x) echo;; esac)#b; git push)",
        "(echo $(cat <<E\n1) first\nE\n)#b; git push)",
        "x=$(case x in x) ls;; esac); (ls)# note",
    ])
    assert_allowed(ctx, [
        "x=$(case x in x) ls;; esac); (ls) # git push",  # a space: a comment
        "(ls)# ; git push",  # no earlier bracket
        "(echo $(ls))# ; git push",  # no case in the closed bracket
        "(echo case); (a)# ; git push",  # a plain (...) does not count
    ])
