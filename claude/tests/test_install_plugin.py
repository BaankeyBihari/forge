"""Tests for the installer's plugin mode and Forge's version (docs/intent/installer/installer-specs.md:
INST-PLUG, INST-UNI-004, INST-SRC-008 to INST-SRC-014). Black box: each test runs claude/installer.sh
with a PATH holding a fake `claude` (install_fixtures.FAKE_CLAUDE) that logs every call and edits
the plugin records the way Claude Code does.
"""

import json
import os
import re
import shlex
import shutil
from pathlib import Path

import pytest
from install_fixtures import (  # noqa: F401  (fixtures)
    VERSION,
    build_checkout,
    claude_calls,
    config_key,
    git,
    home,
    init_repo,
    install,
    read_record,
    record_path,
    repo,
    run_installer,
    tool_path,
)

AGENTS_DIR = "agents"


@pytest.fixture
def checkout(tmp_path):
    """The shared checkout, its one commit carrying the release tag VERSION."""
    path = build_checkout(tmp_path / "forge")
    git(path, "tag", VERSION)
    return path


@pytest.fixture
def plugin(install, tmp_path):
    """Callable: plugin(*args, with_claude=True, **env) runs the installer with the fake claude on PATH."""
    log = tmp_path / "claude-calls.jsonl"

    def _run(*args, with_claude=True, **env):
        path = tool_path(tmp_path / ("bin" if with_claude else "bin-noclaude"), with_claude)
        return install(*args, PATH=path, FAKE_CLAUDE_LOG=log, **env)
    _run.log = log
    return _run


def ok(proc):
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return proc


def refused(proc, code):
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert re.search(rf"^forge-installer: {code}: \S", proc.stderr, re.M), proc.stderr
    return proc


def cfg(home):
    return config_key(home / ".claude")


def build(home):
    return os.path.realpath(home / ".forge") + "/plugin"


def known(home, entries):
    path = home / ".claude/plugins/known_marketplaces.json"
    path.write_text(json.dumps(entries))


def frontmatter(text):
    lines = text.split("\n")
    return lines[1:lines.index("---", 1)]


# --- build ---------------------------------------------------------------------------------

# @spec INST-PLUG-001
def test_plugin_build_is_a_local_marketplace(plugin, checkout, home):
    ok(plugin("--plugin"))
    root = build(home)
    market = json.loads(Path(f"{root}/.claude-plugin/marketplace.json").read_text())
    assert market["name"] == "forge-local"
    assert market["plugins"] == [{"name": "forge", "source": "./forge"}]
    for skill in (p.name for p in (checkout / "claude/skills").iterdir()):
        assert os.path.isfile(f"{root}/forge/skills/{skill}/SKILL.md"), skill
    for agent in (p.name for p in (checkout / "claude/agents").glob("*.md")):
        assert os.path.isfile(f"{root}/forge/{AGENTS_DIR}/{agent}"), agent
    assert not os.path.exists(home / ".claude/agents/forge-dev.md")
    assert not os.path.exists(home / ".claude/skills/forge")


# @spec INST-PLUG-002
def test_plugin_manifest_names_forge_and_version(plugin, home):
    ok(plugin("--plugin"))
    assert json.loads(Path(f"{build(home)}/forge/.claude-plugin/plugin.json").read_text()) == \
        {"name": "forge", "version": VERSION}


def hook_command(home):
    hooks = json.loads(Path(f"{build(home)}/forge/hooks/hooks.json").read_text())["hooks"]
    assert list(hooks) == ["PreToolUse"], hooks
    (group,) = hooks["PreToolUse"]
    assert "matcher" not in group, group
    (hook,) = group["hooks"]
    assert hook["type"] == "command", hook
    return hook["command"]


# @spec INST-PLUG-003
def test_plugin_hook_runs_installed_guard(plugin, home):
    ok(plugin("--plugin"))
    command = hook_command(home)
    assert command.endswith(' python3 "${CLAUDE_PLUGIN_ROOT}"/skills/forge/scripts/guard_paths.py'), command
    assert shlex.split(command)[0] == f"FORGE_HOME={os.path.realpath(home / '.forge')}"
    assert os.path.isfile(f"{build(home)}/forge/skills/forge/scripts/guard_paths.py")


# @spec INST-PLUG-003
def test_plugin_hook_quotes_state_dir(plugin, home, tmp_path):
    state = tmp_path / "state with 'quote"
    ok(plugin("--plugin", FORGE_HOME=state))
    command = json.loads(Path(f"{os.path.realpath(state)}/plugin/forge/hooks/hooks.json").read_text()) \
        ["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert shlex.split(command)[0] == f"FORGE_HOME={os.path.realpath(state)}"


# @spec INST-PLUG-004
def test_plugin_profiles_carry_model_but_no_hooks(plugin, home):
    ok(plugin("--plugin"))
    for profile in (home / ".forge/plugin/forge" / AGENTS_DIR).glob("*.md"):
        fm = frontmatter(profile.read_text())
        assert not any(line.startswith("hooks:") for line in fm), profile
        assert sum(line.startswith("model:") for line in fm) == 1, profile


# @spec INST-PLUG-005
def test_plugin_without_claude_refused(plugin, home):
    refused(plugin("--plugin", with_claude=False), "CLAUDE_MISSING")
    assert not record_path(home).exists()
    assert not os.path.exists(build(home))


# @spec INST-PLUG-006
def test_forge_local_elsewhere_refused(plugin, home, tmp_path):
    known(home, {"forge-local": {"source": {"source": "directory", "path": str(tmp_path)},
                                 "installLocation": str(tmp_path)}})
    refused(plugin("--plugin"), "MARKETPLACE_CONFLICT")
    assert claude_calls(plugin.log) == []
    assert not os.path.exists(build(home))


# @spec INST-PLUG-007
def test_plugin_registers_marketplace_then_installs(plugin, home):
    ok(plugin("--plugin"))
    assert claude_calls(plugin.log) == [["plugin", "marketplace", "add", build(home)],
                                        ["plugin", "install", "forge@forge-local"]]


# @spec INST-PLUG-007
def test_plugin_reinstall_skips_marketplace_add(plugin, home):
    ok(plugin("--plugin"))
    plugin.log.unlink()
    ok(plugin("--plugin"))
    assert claude_calls(plugin.log) == [["plugin", "install", "forge@forge-local"]]


# @spec INST-PLUG-007
def test_failed_claude_command_stops_with_step_failed(plugin, home):
    proc = plugin("--plugin", FAKE_CLAUDE_FAIL="install")
    refused(proc, "STEP_FAILED")
    assert read_record(home)["installs"][cfg(home)]["complete"] is False


# @spec INST-PLUG-007
def test_settings_keep_claude_entries_and_forge_grants(plugin, home):
    ok(plugin("--plugin"))
    settings = json.loads((home / ".claude/settings.json").read_text())
    assert settings["enabledPlugins"] == {"forge@forge-local": True}
    assert "forge-local" in settings["extraKnownMarketplaces"]
    assert settings["env"]["FORGE_HOME"] == os.path.realpath(home / ".forge")


# @spec INST-PLUG-008
def test_plugin_record_entry(plugin, home):
    ok(plugin("--plugin"))
    e = read_record(home)["installs"][cfg(home)]
    assert (e["scope"], e["agent_prefix"], e["repo"], e["complete"]) == ("plugin", "forge:", None, True)
    assert all(path.startswith(build(home) + "/") for path in e["files"]), e["files"]


# @spec INST-PLUG-008
def test_plain_record_has_empty_prefix(plugin, home):
    ok(plugin())
    assert read_record(home)["installs"][cfg(home)]["agent_prefix"] == ""


# @spec INST-PLUG-009
def test_plugin_writes_forge_install_json(plugin, home):
    ok(plugin("--plugin"))
    path = f"{build(home)}/forge/skills/forge/scripts/forge_install.json"
    assert json.loads(Path(path).read_text()) == {"agent_prefix": "forge:"}
    assert path in read_record(home)["installs"][cfg(home)]["files"]


# @spec INST-OUT-002
def test_plugin_summary_line(plugin, home):
    line = ok(plugin("--plugin")).stdout.strip().splitlines()[-1]
    assert line.startswith(f"forge-installer: installed plugin plugin {cfg(home)} models=balanced files="), line


# --- uninstall -----------------------------------------------------------------------------

# @spec INST-UNI-004
def test_plugin_uninstall_runs_claude_and_removes_build(plugin, home):
    ok(plugin("--plugin"))
    plugin.log.unlink()
    ok(plugin("--uninstall"))
    assert claude_calls(plugin.log) == [["plugin", "uninstall", "forge@forge-local"],
                                        ["plugin", "marketplace", "remove", "forge-local"]]
    assert not os.path.exists(build(home))
    assert not record_path(home).exists()


# @spec INST-UNI-004
def test_plugin_uninstall_skips_entries_already_gone(plugin, home):
    ok(plugin("--plugin"))
    (home / ".claude/plugins/installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": {}}))
    known(home, {})
    plugin.log.unlink()
    ok(plugin("--uninstall"))
    assert claude_calls(plugin.log) == []
    assert not os.path.exists(build(home))


# @spec INST-PLAIN-011
def test_plugin_uninstall_removes_build_holding_pycache(plugin, home):
    ok(plugin("--plugin"))
    for name in ("forge", "forge-spoke"):
        cache = os.path.join(build(home), "forge", "skills", name, "scripts", "__pycache__")
        os.makedirs(cache)
        with open(os.path.join(cache, "next_step.cpython-314.pyc"), "wb") as f:
            f.write(b"\0")
    ok(plugin("--uninstall"))
    assert not os.path.exists(build(home))


# --- source: the version from release tags --------------------------------------------------

def commit(checkout, message="more"):
    git(checkout, "commit", "-q", "--allow-empty", "-m", message)


def short_head(checkout):
    return git(checkout, "rev-parse", "--short", "HEAD")


def retag(checkout, *names):
    """Replace the fixture's release tag with lightweight tags `names` on HEAD."""
    git(checkout, "tag", "-d", VERSION)
    for name in names:
        git(checkout, "tag", name)


def installed_version(proc, home):
    ok(proc)
    return read_record(home)["installs"][cfg(home)]["version"]


def version_warnings(proc):
    return [line for line in proc.stderr.splitlines()
            if line.startswith("forge-installer: warning: ") and re.search("version", line, re.I)]


def assert_unknown(proc, home):
    assert installed_version(proc, home) == "unknown"
    assert version_warnings(proc), proc.stdout + proc.stderr


# @spec INST-SRC-009
@pytest.mark.parametrize("flags", [[], ["-a", "-m", "release"]], ids=["lightweight", "annotated"])
def test_tagged_head_records_the_tag(checkout, install, home, flags):
    commit(checkout)
    git(checkout, "tag", *flags, "2027.3.12")
    (checkout / "VERSION").write_text("2099.1.1\n")  # a file is not a version source
    proc = install()
    assert installed_version(proc, home) == "2027.3.12"
    assert not version_warnings(proc), proc.stderr


# @spec INST-SRC-010
def test_no_release_tag_installs_as_unknown(checkout, install, home):
    retag(checkout)
    assert_unknown(install(), home)


# @spec INST-SRC-010
def test_unreachable_release_tag_is_unknown(checkout, install, home):
    retag(checkout)
    git(checkout, "checkout", "-q", "-b", "side")
    commit(checkout)
    git(checkout, "tag", "2026.12.1")
    git(checkout, "checkout", "-q", "main")
    assert_unknown(install(), home)


# @spec INST-SRC-010
def test_shallow_clone_without_the_tag_is_unknown(tmp_path, checkout, home):
    commit(checkout)
    clone = tmp_path / "shallow"
    git(tmp_path, "clone", "-q", "--depth", "1", checkout.as_uri(), str(clone))
    assert_unknown(run_installer(clone, home), home)


# @spec INST-SRC-010
def test_source_archive_is_unknown(checkout, install, home):
    shutil.rmtree(checkout / ".git")
    assert_unknown(install(), home)


# @spec INST-SRC-010
def test_copy_inside_another_repository_ignores_its_tags(tmp_path, home):
    outer = init_repo(tmp_path / "outer")
    inner = build_checkout(outer / "forge")
    shutil.rmtree(inner / ".git")
    git(outer, "add", "-A")
    commit(outer)
    git(outer, "tag", "2027.1.1")
    assert_unknown(run_installer(inner, home), home)


# @spec INST-SRC-010
def test_checkout_without_a_commit_is_unknown(checkout, install, home):
    shutil.rmtree(checkout / ".git")
    git(checkout, "init", "-q")
    assert_unknown(install(), home)


# @spec INST-SRC-010
def test_refused_ownership_is_unknown(install, home):
    assert_unknown(install(GIT_TEST_ASSUME_DIFFERENT_OWNER="1"), home)


# @spec INST-SRC-010
def test_failing_tag_lookup_is_unknown(tmp_path, checkout, install, home):
    """rev-parse and status work; every command that lists tags or counts commits fails."""
    commit(checkout)
    fake = tmp_path / "fakegit" / "git"
    fake.parent.mkdir()
    fake.write_text('#!/bin/sh\nfor a in "$@"; do case "$a" in\n'
                    '  describe|tag|for-each-ref|show-ref|log|rev-list|name-rev) echo "fatal: broken" >&2; exit 128;;\n'
                    f'esac; done\nexec {shlex.quote(shutil.which("git"))} "$@"\n')
    fake.chmod(0o755)
    assert_unknown(install(PATH=f"{fake.parent}{os.pathsep}{os.environ['PATH']}"), home)


NOT_RELEASE_TAGS = ["v2026.11.2", "nightly", "2026.11.02", "2026.011.2", "2026.13.1", "2026.11.0",
                    "26.11.2", "2026.11", "2026.11.2-rc1", "2026.11.2.1", "release/2026.11.2"]


# @spec INST-SRC-011
def test_other_tags_are_ignored_even_when_nearer(checkout, install, home):
    commit(checkout)
    for name in NOT_RELEASE_TAGS:
        git(checkout, "tag", name)
    git(checkout, "branch", "2027.1.1")  # a branch is not a tag
    assert installed_version(install(), home) == f"{VERSION}-1-g{short_head(checkout)}"


# @spec INST-SRC-011
def test_only_other_tags_is_unknown(checkout, install, home):
    retag(checkout, *NOT_RELEASE_TAGS)
    assert_unknown(install(), home)


# @spec INST-SRC-012
@pytest.mark.parametrize("flags", [[], ["-a", "-m", "release"]], ids=["lightweight", "annotated"])
def test_past_a_release_records_tag_count_and_commit(checkout, install, home, flags):
    retag(checkout)
    git(checkout, "tag", *flags, VERSION)
    commit(checkout)
    commit(checkout)
    proc = install()
    assert installed_version(proc, home) == f"{VERSION}-2-g{short_head(checkout)}"
    assert not version_warnings(proc), proc.stderr


# @spec INST-SRC-012
def test_nearest_tag_wins_over_a_higher_one(checkout, install, home):
    retag(checkout, "2026.12.1")
    commit(checkout)
    git(checkout, "tag", "2026.11.2")
    commit(checkout)
    assert installed_version(install(), home) == f"2026.11.2-1-g{short_head(checkout)}"


def merge_side(checkout, side_tag, main_tag=None, main_commits=1):
    """Merge into main a one-commit branch tagged side_tag, main having its own commits."""
    git(checkout, "checkout", "-q", "-b", "side")
    commit(checkout, "side")
    git(checkout, "tag", side_tag)
    git(checkout, "checkout", "-q", "main")
    for i in range(main_commits):
        commit(checkout, f"main {i}")
    if main_tag:
        git(checkout, "tag", main_tag)
    git(checkout, "merge", "-q", "--no-ff", "-m", "merge", "side")


# @spec INST-SRC-012
def test_distance_counts_commits_not_reachable_from_the_tag(checkout, install, home):
    merge_side(checkout, "2026.11.2", main_commits=3)
    # not in 2026.11.2: 3 main commits and the merge (4); not in the base tag: those and "side" (5)
    assert installed_version(install(), home) == f"2026.11.2-4-g{short_head(checkout)}"


HIGHEST = [(["2026.11.10", "2026.11.9"], "2026.11.10"), (["2026.9.30", "2026.10.1"], "2026.10.1"),
           (["2025.12.99", "2026.1.1"], "2026.1.1")]


# @spec INST-SRC-013
@pytest.mark.parametrize("names,highest", HIGHEST)
def test_several_tags_on_head_take_the_highest(checkout, install, home, names, highest):
    retag(checkout, *names)
    assert installed_version(install(), home) == highest


# @spec INST-SRC-013
@pytest.mark.parametrize("names,highest", HIGHEST)
def test_tags_on_one_earlier_commit_take_the_highest(checkout, install, home, names, highest):
    retag(checkout, *names)
    commit(checkout)
    assert installed_version(install(), home) == f"{highest}-1-g{short_head(checkout)}"


# @spec INST-SRC-013
@pytest.mark.parametrize("side,main", [("2026.11.10", "2026.11.9"), ("2026.11.9", "2026.11.10")])
def test_equally_near_tags_on_two_branches_take_the_highest(checkout, install, home, side, main):
    merge_side(checkout, side, main_tag=main)
    assert installed_version(install(), home) == f"2026.11.10-2-g{short_head(checkout)}"


# @spec INST-SRC-014
@pytest.mark.parametrize("past", [False, True], ids=["tagged", "past-tag"])
def test_uncommitted_changes_do_not_alter_the_version(checkout, install, home, past):
    if past:
        commit(checkout)
    expected = f"{VERSION}-1-g{short_head(checkout)}" if past else VERSION
    with open(checkout / "claude/agents/forge-dev.md", "a") as f:
        f.write("\nlocal edit\n")
    (checkout / "reference/scripts/new.txt").write_text("new\n")
    assert installed_version(install(), home) == expected


# @spec INST-PLUG-002
@pytest.mark.parametrize("tagged", [True, False], ids=["past-tag", "no-tag"])
def test_plugin_manifest_carries_the_recorded_version(plugin, checkout, home, tagged):
    if not tagged:
        retag(checkout)
    commit(checkout)
    expected = f"{VERSION}-1-g{short_head(checkout)}" if tagged else "unknown"
    assert installed_version(plugin("--plugin"), home) == expected
    manifest = json.loads(Path(f"{build(home)}/forge/.claude-plugin/plugin.json").read_text())
    assert manifest["version"] == expected


# --- source: forge_install.json --------------------------------------------------------------

# @spec INST-SRC-008
def test_forge_install_json_in_source_refused(plugin, checkout):
    (checkout / "reference/scripts/forge_install.json").write_text('{"agent_prefix": "forge:"}\n')
    refused(plugin(), "SOURCE_INVALID")


# --- overlap with plain files (unchanged rule, now reachable) -------------------------------

# @spec INST-OVL-005
def test_plain_install_refused_over_real_plugin_install(plugin, home):
    ok(plugin("--plugin"))
    refused(plugin(), "INSTALL_OVERLAP")


# @spec INST-PLUG-003
def test_plugin_hook_sets_no_on_failure(plugin, home):
    ok(plugin("--plugin"))
    assert "onFailure" not in Path(f"{build(home)}/forge/hooks/hooks.json").read_text()
