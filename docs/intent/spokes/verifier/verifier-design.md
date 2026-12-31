---
parent: spokes
prefix: SPOKE-VER
---

# Verifier

## Context and Design Philosophy

`forge-verifier` is the mechanical gate between building steps. It changes nothing in the repository; it runs checks, runs the tests, and reports. What a script can decide, a script decides: `lid_check.py` for spec coverage and annotations, `verify_gate.py` for trailers and boundaries, `forge_spoke.py scope` for which commits touched which scope patterns. The verifier adds judgment only where no script can: whether the plan's specs say what its design says, whether a pattern's work is finished, whether the user's requests were carried out.

A verifier pass is a claim the router does not take on trust: at `VERIFY_FINAL` the router runs the commit gate itself before recording `verifier_pass_sha` (router design, *Commit gate*).

## `lid_check.py`

```text
lid_check.py --state PATH
```

In `reference/scripts/`, Python standard library only. Prints one JSON object and exits `0`; a usage error exits `2`. The same check is importable as `check(state)`, which the router calls before pausing `publish_approval` (router design, *Merged specs*). Runs in `identity.worktree_path`; returns `NOT_LID` when `config.repo_mode` is not `LID`, and `STATE_INVALID` for a missing or unparsable `state.json`.

**Specs.** A spec is a line of a `docs/intent/**/*-specs.md` file of the form `- [<marker>] **<ID>**: <text>`, where the marker is ` `, `x`, or `D`, and the ID is upper-case hyphen-separated segments ending in a three-digit number. Specs marked `D` (deferred) need no test and no code. A spec no automated test can verify — one checked only by a person or a manual scenario run — is marked `D`, with the reason for deferring stated in its spec file, so the check stays strict for every other spec (linked-intent development's deferral rule).

**Workstream specs.** A spec belongs to the workstream when its line was added or changed by a non-merge first-parent commit in `workstream_base_sha..HEAD` (every non-merge first-parent commit reachable from `HEAD` when `workstream_base_sha` is `null`). Coverage is checked only for them, so a repository's older gaps do not fail every workstream. Forge agents never make merge commits, so a merge on the first-parent chain is a human bringing in another branch, usually the base branch; the specs it brings belong to the work on that branch.

**Merged specs.** A spec that is not a workstream spec, whose line a merge on that chain added or changed, and that is not marked `D` and has no test citation is listed in `merged_specs`. It is not a finding: it does not fail the workstream, but it shows the user that the merge brought in unimplemented intent they may want to take up, here or in a workstream of its own.

**Unmarked specs.** A workstream spec not marked `D`, with no `DUPLICATE_ID` finding, whose line is `[ ]` while it has both a test citation and a code tag is listed in `unmarked_specs`. It is not a finding: the router names these specs in the publish question so the user sees intent the markers do not yet show, which happens when the last test or tag came from a commit that does not set markers (a human commit, or a spec-writer repair).

**Annotations.** An `@spec` annotation is the text `@spec` followed by one or more comma-separated tokens on the same line, each matching the spec ID syntax; text after `@spec` that does not match it (prose such as `@spec <ID>`) is not an annotation. One in a file of the test path class is a test citation; one in a file of the production class is a code tag (gates design, *Path Classes*).

| Finding | When |
|---|---|
| `DUPLICATE_ID` | Another spec line anywhere in the repository defines a workstream spec's ID; a spec that only mentions an ID in its text does not count |
| `UNKNOWN_ID` | An annotation in a file changed in the workstream's range cites an ID no spec line has |
| `UNTESTED` | A workstream spec not marked `D` has no test citation |
| `UNTAGGED` | A workstream spec not marked `D` has no code tag |

Output: `{"status": "OK", "workstream_specs": [IDs], "merged_specs": [IDs], "unmarked_specs": [IDs], "findings": [{kind, id, path?, line?, detail}]}`. Each finding names one ID; every finding is reported, and the verifier's mode decides which kinds fail it.

## Modes

| Mode | Checks | Returns |
|---|---|---|
| `POST_PLAN` | LID: `lid_check.py` has no `DUPLICATE_ID`; every LLD behavior the plan adds has a spec and every new spec traces to the LLD (judgment). Naive: `PLAN.md` exists and states goal, approach, scope, and tests. Both: `scope_manifest.assigned` is empty only when the plan changes nothing outside plan paths, and the plan meets the requests about it (judgment) | `PASS` or `AUDIT_FAILED` |
| `PRE_QA` | For each assigned pattern, whether its tests are complete, from `forge_spoke.py scope`, the tests in scope, and the requested tests (judgment) | `PARTIAL_REMAINING` or `NOTHING_REMAINING`, with `scope` |
| `PRE_DEV` | The same for production code and the requests about it | `PARTIAL_REMAINING` or `NOTHING_REMAINING`, with `scope` |
| `POST_QA` | LID: no `UNTESTED` or `UNKNOWN_ID`; the test suite loads without collection errors. Both: every requested test exists as an executable test (judgment). Tests are expected to fail here | `PASS` or `AUDIT_FAILED` |
| `VERIFY_FINAL` | The test suite passes; no assigned pattern is untouched; LID: no `lid_check.py` finding of any kind, and the changed code does what its specs say (judgment). Every request about the plan, the tests, or the code is met (judgment). The router runs the commit gate itself after a `PASS` | `PASS`, `AUDIT_FAILED`, or `TESTS_FAILED` |
| `RECONCILE` | Recomputes completed and remaining scope after drift: by the `PRE_QA` criterion when `lifecycle.after_reconcile` is `PRE_QA`, `QA_SKEL`, `QA_FULL`, or `POST_QA`; by the `PRE_DEV` criterion for every later phase; in a build without spec work, by whether the code already holds the changes `shape.md` describes; and with both lists empty while `scope_manifest.assigned` is empty | `PASS` with `scope` |

**Tests in scope** for a pattern are the test files matching it and the tests citing a workstream spec whose behavior the plan places in it. A pattern is **complete** for `PRE_QA` when every behavior the plan places in it has an executable test; a skipped or to-do placeholder is not a test. It is complete for `PRE_DEV` when its tests run and pass; a skipped test is not passing, and code that raises not-implemented is not an implementation. **The test suite** is `config.test_command` or the discovered command (spokes design) run in full; failures that existed before the workstream still fail `VERIFY_FINAL`, and a user who wants them ignored narrows `config.test_command`. In a build without spec work existing tests pass before dev changes anything, so passing tests do not show that a pattern is complete; `RECONCILE` there compares the code with `shape.md`. `completed` and `remaining` together equal `scope_manifest.assigned`. `NOTHING_REMAINING` is returned exactly when `remaining` is empty.

A pattern of `scope_manifest.assigned` is **untouched** when `forge_spoke.py scope` lists no commit for it: no commit since the plan was approved changed a path it matches. The plan named every pattern as an area it would change, so an untouched one at `VERIFY_FINAL` means a planned edit was skipped — typically one no test checks, since a skipped tested edit leaves a test failing — or the plan named an area it did not need. Either way it fails the audit, and the council routes the fix: the edit to dev, or a narrower scope to the spec writer (to the planner in a build without spec work, whose scope is the shaping's). A skipped edit inside a pattern other commits touched is not caught by this check.

`AUDIT_FAILED` and `TESTS_FAILED` carry the failing findings or tests in `escalation.details`, specific enough for the council to route a repair. `TESTS_FAILED` is returned only in `VERIFY_FINAL`, when tests fail; `AUDIT_FAILED` when they pass but a check does not. When both apply, `TESTS_FAILED` is returned, with the check findings also listed. In earlier phases failing tests are expected and never a status of their own.

### The user's requests

`invoke.user_notes` lists what the user asked for with an approval or at an edit pause (spokes design, *The user's requests*). The verifier reads the whole list and checks each request in the modes where it is due:

| Request about | Due at | When it is not met |
|---|---|---|
| The design, specs, or plan | `POST_PLAN`, `VERIFY_FINAL` | `AUDIT_FAILED` |
| Tests | `PRE_QA`; `POST_QA`, `VERIFY_FINAL` | `PRE_QA`: its pattern stays in `remaining`. Otherwise `AUDIT_FAILED` |
| Production code | `PRE_DEV`; `VERIFY_FINAL` | `PRE_DEV`: its pattern stays in `remaining`. `VERIFY_FINAL`: `AUDIT_FAILED` |
| Anything after the build, such as the pull request's text | Never | — |

A request given after the last phase of its kind has run is still caught: one for a test, given after `POST_QA`, fails `VERIFY_FINAL` if nobody added it. `RECONCILE` counts requests as the criterion it applies does, and in a build without spec work it counts those about production code. When no assigned pattern covers an unmet request at `PRE_QA`, `PRE_DEV`, or `RECONCILE`, the first assigned pattern stays in `remaining` for it, so the agent that can do the work is still dispatched and the lists still add up to `scope_manifest.assigned`.

The check reads the repository, not the agents' summaries. A reason an agent gave for leaving a request undone does not pass it; `escalation.details` quotes the request, says what is missing, and repeats the reason, and the council and the user decide. Three things are not failures: a note that asks for nothing that can be checked (a remark, a reason), a request that a later one replaced, and a request an approved ruling set aside, unless the user asked for it again in a later entry. The last is found from `council_decisions`: the entry's `blocker_id` names the blocker, whose newest `council/<blocker id>-matrix-<timestamp>.md` says under the option in `option` which requests that option sets aside. Without that exception the audit would fail the same request again after every ruling that dropped it.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Structural LID checks | `lid_check.py`, read-only | The verifier follows arrow-maintenance's audit checklist by hand; the planner runs arrow-maintenance's audit-and-update | *Scripts over prompts*: counting citations is mechanical. arrow-maintenance's pass writes `docs/arrows/`, which a read-only role cannot do and a user's repository may not want. |
| Coverage scope | Specs added or changed in the workstream, for every finding kind | Every spec in the repository | A brownfield repository's existing gaps or duplicate IDs would fail every workstream on work it did not touch. |
| Pre-existing test failures | Fail `VERIFY_FINAL`; the user narrows `config.test_command` | Run the suite at `workstream_base_sha` and ignore failures already there | One run, no extra worktree; a published branch with a red suite needs the user's explicit choice. |
| Spec markers | Read only for `D`; `forge_spoke.py commit` keeps `[ ]` and `[x]` in line with tests and tags (spoke protocol design), and `unmarked_specs` lists what no such commit caught | The planner flips markers after implementation; the verifier flips them | Flipping needs a write the verifier does not have, and a planning dispatch after the code lands costs a turn; the commits that change tests and tags already hold the evidence. |
| Scope completeness | Judgment over script-provided facts | A pattern is complete once any human commit touches it; pure judgment | A partial human commit touches a pattern without finishing it; facts keep the judgment grounded in what git shows. |
| Commit gate | Run by the router only, at `VERIFY_FINAL` | The verifier also runs it at `POST_QA` and `VERIFY_FINAL` | A gate error names a commit already in the branch, which no repair can clear; `forge_spoke.py commit` already prevents trailer and boundary errors when committing. |
| Specs brought in by a merge | Not workstream specs; untested ones listed in `merged_specs`, never a finding | Count them as workstream specs; a pause asking the user whether each belongs to this workstream or another | Counting fails a workstream for intent it never took on. A pause would need a re-planning path for adopted specs; listing them, and naming them in the `publish_approval` question, lets the user decide without one. |
| Specs no test can verify | Marked `D` with the reason in the spec file; `lid_check.py` stays strict | Findings become warnings the verifier rules on; a config list of untested spec prefixes | Linked-intent development defers what is not verified yet and records why; a strict mechanical check needs no model judgment or extra configuration. |
| Tests and checks both failing | `TESTS_FAILED`, with check findings listed | `AUDIT_FAILED` first | The debugger panel handles failing tests; listing the findings keeps them in the same repair. |
| Skipped plan edits | `VERIFY_FINAL` fails an assigned pattern no commit since plan approval touched, from `forge_spoke.py scope` | Fail only when the whole build changed no production path; judge from the planner's edit list; no check | An edit no test pins passes every other check when skipped. A per-pattern fact from git is mechanical and also catches a partial skip that leaves whole areas unchanged; the whole-build form misses those, and judging from the edit list puts a model's reading where a script fact serves. A pattern the plan did not need costs one planner repair. |
| Requests left undone | Fail the audit, whatever reason the agent gave; an approved ruling that sets the request aside settles it | Accept a stated reason; a required summary line checked by a script | Setting a request aside is the user's decision, and accepting a reason would settle it between two agents. A script can see that a line exists, not that a free-text request was met. |
| Requested tests at `PRE_DEV` | Not counted; `VERIFY_FINAL` catches a missing one | Keep a pattern in `remaining` for them | Dev cannot write tests. In the first pass QA's full pass is still to come, so counting them would run dev for nothing. |

## References

- Spokes design (`docs/intent/spokes/`) and protocol design (`spokes/protocol/`) — `forge_spoke.py scope`.
- Router design (`docs/intent/router/`) — verifier phases and their transitions, commit gate.
- Gates design (`docs/intent/gates/`) — path classes.
- `linked-intent-dev` skill — spec file layout, markers, `@spec` placement.
