# CI checks

`<main>` is the main worktree's root: `dirname "$(git rev-parse --path-format=absolute --git-common-dir)"`. `<worktree>` is `identity.worktree_path`. `<sha>` is `git rev-parse HEAD`. `<org>`/`<repo>`/`<branch>` are `identity.org`/`identity.repo`/`identity.branch`. `<scratchpad>` is the session scratchpad directory.

<!-- @spec GH-CI-009 -->
- **Find a branch's pull request in any state**: `gh pr list -R <org>/<repo> --head <branch> --state all --json number,state,headRefOid,url`. `state` is `OPEN`, `MERGED`, or `CLOSED`.

<!-- @spec GH-CI-010 -->
- **List the active workflows**: `gh workflow list -R <org>/<repo> --json name`. Disabled workflows are left out.

<!-- @spec GH-CI-011 -->
- **A branch's latest commit**: `gh api repos/<org>/<repo>/git/matching-refs/heads/<branch> --jq '.[] | select(.ref == "refs/heads/<branch>") | .object.sha'`. An empty result means GitHub does not have the branch.

<!-- @spec GH-CI-012 -->
- **The latest merged pull request**: its head commit, leaving out pull request `<number>` (`0` to leave out none): `gh pr list -R <org>/<repo> --state merged --limit 20 --json number,headRefOid,mergedAt --jq '[.[] | select(.number != <number>)] | max_by(.mergedAt) | .headRefOid // empty'`.

<!-- @spec GH-CI-001 -->
- **List the runs for a commit**: `gh run list -R <org>/<repo> --commit <sha> --limit 100 --json databaseId,name,status,conclusion,attempt,url`.

<!-- @spec GH-CI-013 -->
- **A pull request's checks**: `gh pr checks <number> -R <org>/<repo> --json name,state,bucket,link,description,workflow`. Check runs and commit statuses in one list. A check with an empty `workflow` is external; any other is an Actions check. `bucket` is `pass`, `fail`, `pending`, `skipping`, or `cancel`.

## Shared definitions

The reads and waits below are shell commands that begin with this block, written where they say `<definitions>`.

<!-- @spec GH-CI-014, GH-CI-015, GH-CI-016, GH-CI-004, GH-CI-007 -->

```bash
# one line per check: "<external|actions> <bucket>", name, JSON; tab-separated
commit_checks() {
  gh api --paginate repos/<org>/<repo>/commits/$1/check-runs --jq '.check_runs[] | {name, state: (.conclusion // .status | ascii_upcase), bucket: (if .status != "completed" then "pending" else ({success: "pass", skipped: "skipping", neutral: "skipping", cancelled: "cancel", stale: "pending"}[.conclusion] // "fail") end), link: (.details_url // .html_url // ""), description: (.output.title // ""), workflow: (if .app.slug == "github-actions" then "github-actions" else "" end)} | "\(if .workflow == "" then "external" else "actions" end) \(.bucket)\t\(.name)\t\(tojson)"' &&
  gh api --paginate repos/<org>/<repo>/commits/$1/status --jq '.statuses[] | {name: .context, state: (.state | ascii_upcase), bucket: ({success: "pass", pending: "pending"}[.state] // "fail"), link: (.target_url // ""), description: (.description // ""), workflow: ""} | "external \(.bucket)\t\(.name)\t\(tojson)"'
}
read_ci() {
  pr=$(gh pr list -R <org>/<repo> --head <branch> --state all --json number,state,headRefOid,url --jq '[.[] | select(.headRefOid == "<sha>")] | sort_by(.state == "OPEN", .number) | last // empty | "\(.number) \(.state)"') || return 1
  runs=$(gh run list -R <org>/<repo> --commit <sha> --limit 100 --json databaseId,name,status,conclusion,attempt,url --jq '.[] | "\(.status) \(tojson)"') || return 1
  if [ -z "$pr" ]; then
    checks=$(commit_checks <sha>) || return 1
    return 0
  fi
  checks=$(gh pr checks ${pr%% *} -R <org>/<repo> --json name,state,bucket,link,description,workflow --jq '.[] | "\(if .workflow == "" then "external" else "actions" end) \(.bucket)\t\(.name)\t\(tojson)"' 2>"<scratchpad>/pr-checks.err")
  rc=$?
  [ "$rc" = 0 ] || [ "$rc" = 8 ] && return 0
  checks=
  grep -q 'no checks reported' "<scratchpad>/pr-checks.err" && return 0
  cat "<scratchpad>/pr-checks.err"
  return 1
}
missing() { printf '%s\n' "$checks" | cut -f2 | grep -Fxvf - "<scratchpad>/expected-checks.txt" | grep .; }
show() {
  printf 'pull request: %s\n' "${pr:-none}"
  echo 'runs:'; printf '%s\n' "$runs" | cut -d' ' -f2-
  echo 'external checks:'; printf '%s\n' "$checks" | grep '^external ' | cut -f3
  echo 'missing known checks:'; missing
  return 0
}
stop_forge() { [ -e "<main>/.STOP_FORGE" ] || [ -e "<worktree>/.STOP_FORGE" ]; }
```

- **The checks on a commit**: check runs and commit statuses (not check suites), in the shape of *A pull request's checks*; the names are the second field.

  ```bash
  <definitions>
  out=$(commit_checks <commit>) || exit 1
  printf '%s\n' "$out"
  ```

- **Read what is there now**: `<definitions>`, then `read_ci || exit 1; show`. It takes the pull request only while its head commit is `<sha>` (an open one first, then the newest), and reads the other checks from it, or from the commit when there is none. `show` prints that pull request's number and state, the runs, the external checks, and the expected names with no check.

The expected check names are in `<scratchpad>/expected-checks.txt`, one per line, written with your file-write tool before reading; an empty file expects none.

<!-- @spec GH-CI-002, GH-CI-017 -->
- **Wait for checks to appear**: one shell command, run with a 600000 ms timeout, polling every 30 seconds for up to 5 minutes. It stops once the commit has a check and no expected name is missing, or the pull request is merged or closed. A `gh` failure ends it at once, non-zero.

  ```bash
  : forge-scout appear
  <definitions>
  end=$(( $(date +%s) + 300 ))
  while :; do
    stop_forge && { echo STOP_FORGE; exit 0; }
    read_ci || exit 1
    case $pr in *MERGED|*CLOSED) break ;; esac
    [ -n "$runs$checks" ] && [ -z "$(missing)" ] && break
    [ "$(date +%s)" -ge "$end" ] && break
    sleep 30
  done
  show
  ```

<!-- @spec GH-CI-003 -->
- **Wait for checks to finish, in rounds**: one shell command per round, run with a 600000 ms timeout, polling every 30 seconds for up to 9 minutes. It stops early when no run or external check is unfinished, a run is `waiting` or concluded `action_required`, or the pull request is merged or closed. Number the rounds `1`, `2`, ... in the first line, so no two rounds are identical. A `gh` failure ends it at once, non-zero.

  ```bash
  : forge-scout round <n>
  <definitions>
  end=$(( $(date +%s) + 540 ))
  while :; do
    stop_forge && { echo STOP_FORGE; exit 0; }
    read_ci || exit 1
    case $pr in *MERGED|*CLOSED) break ;; esac
    printf '%s\n' "$runs" | grep -Eq '^waiting |"conclusion":"action_required"' && break
    left=$(printf '%s\n' "$runs" | grep . | grep -v '^completed '; printf '%s\n' "$checks" | grep '^external pending')
    [ -z "$left" ] && break
    [ "$(date +%s)" -ge "$end" ] && break
    sleep 30
  done
  show
  ```

<!-- @spec GH-CI-005 -->
- **A failed run's failures**: `gh run view <id> -R <org>/<repo> --json jobs`, keeping the failed jobs and their failed steps (`--jq '.jobs[] | select(.conclusion == "failure") | {name, steps: [.steps[] | select(.conclusion == "failure") | .name]}'`), and `gh run view <id> -R <org>/<repo> --log-failed | tail -n 300 > <scratchpad>/run-<id>.log`, which saves the log without printing it.

<!-- @spec GH-CI-008 -->
- **Failed runs of a commit**: `gh run list -R <org>/<repo> --commit <sha> --limit 100 --json databaseId,conclusion --jq '.[] | select(.conclusion | IN("failure","timed_out","startup_failure","cancelled")) | .databaseId'`.

<!-- @spec GH-CI-006 -->
- **Re-run failed jobs**: `gh run rerun <id> -R <org>/<repo> --failed`. The only command in this file that changes anything on GitHub.

How long to keep issuing rounds, which checks to expect, and what each conclusion or bucket counts as, is your role's to decide.
