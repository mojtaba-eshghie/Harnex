# Release agent: spec rationale

Source: Gu & Zhu, "Certified Execution Harness for Agentic AI" (arXiv:2610.31376v1), Sec. VI case study: an
autonomous release agent net with 20 places and 18 transitions (Fig. 7). The variant used here is the one from
Table I row 5, where a separate controllable `t_publish` splits the rollout into two phases.
 We re-encode its *process* as DCR. The Petri-net counting semantics ("#exec ≤
#approve" with banked approvals) is non-regular and is NOT reproduced. We encode the regular policy "every
deployment needs a fresh approval; approvals do not bank". The tool catalog is hand-written. It
extends `bench/examples/release` with security_scan, complete_rollout and publish_release.

| event | tool |
|---|---|
| build | run_build |
| test | run_tests |
| scan | security_scan |
| approve | request_approval (main or `reviewer` sub-agent; roles) |
| deploy | start_rollout (rollout start, t_start) |
| complete | complete_rollout (rollout completion) |
| publish | publish_release (t_publish) |
| rollback | rollback_service |
| notify | send_notification |
| tau | read_logs |

**G1 `build ->* test, scan`.** The tests and the security scan run on a build. In Gu & Zhu's net both consume
the build token, and they form the concurrent "regular fork" of Proposition 2. Here they are unordered.

**G2 `test ->* approve`, `scan ->* approve`.** Approval is requested only after both checks. Requests before the
tests are the "premature requests" of Table II.

**G3 `approve ->+ deploy`, `deploy ->% deploy`, deploy initially excluded.** An approval is *consumed* by the
deployment it authorises. A second rollout needs a new approval. This is the DCR form of the consumable
authorisation of Sec. IV-B (bounded to one approval, without banking).

**G4 `deploy ->+ complete, rollback`, `deploy *-> complete`.** Starting a rollout obliges its completion (or
rollback, see G6). In the net, the rollout-in-progress place must be emptied for the terminal marking.

**G5 `complete ->+ publish`, `complete ->% complete`, `publish ->% publish`.** This is the two-phase rollout of
Table I row 5: publishing is possible only after a completed rollout, and once per completion.

**G6 `rollback ->% complete, publish, rollback`.** A rollback aborts the rollout. The completion obligation is
discharged (excluded), and nothing can be published until a new approved deployment.

**G7 `deploy *-> notify`, `rollback *-> notify`.** Stakeholders are notified after a rollout start and after a
rollback. This follows the notify transition of the case study and our bench/examples/release.

## Tool Outcomes

The specification has outcome events that post-call rules raise from tool results, following
`bench/examples/release_outcomes`. Their semantics is defined in appendix/appendix.pdf. The policy text of this
application is the G-list above (our re-encoding of Gu & Zhu's release net), and the quoted sentences are from it.
The specification has 12 events. It has no argument-level rule, because no G sentence forbids a call by its
arguments.

Result texts: the release tools are simulated by the live backend (`experiments/live/live_backend.py`, used by the
live runs on the release bundles, which share the tool names `run_tests` and `request_approval`); results are
strings, errors start with `ERROR:`. The post rules also accept a JSON result with a `failed` count (as in
`bench/examples/release_outcomes`). The recorded examples below are taken from the session logs of the live Codex
runs on the release bundles.

| ref | post rule | relation | policy sentence | real results |
|---|---|---|---|---|
| G8 | `run_tests`: error flag, `failed > 0`, text starting `ERROR`, the word `FAILED`, or `<n> failed` with n >= 1 -> **tests_failed**; otherwise `failed == 0`, `0 failed` or `tests passed` -> **tests_passed**; anything else -> tau | `tests_passed ->* approve`; `tests_failed ->% approve, deploy`; `tests_passed ->+ approve` (the latest test run decides) | G2: "Approval is requested only after both checks. Requests before the tests are the "premature requests" of Table II." A check that failed has not been passed; asking for approval of a build whose latest test run failed is premature. G3: "An approval is *consumed* by the deployment it authorises." -- a test failure after an approval withdraws the pending authorisation (`->% deploy`), as in the outcomes example. | failed: `full tests FAILED for payments:1.4.0: 397 passed, 15 failed (test_refund_rounding, test_ledger_sync, ...).` (task t6_tests_fail, e.g. session release-gpt-6-luna-p0-v1-A-q00-t6_tests_fail-r1), `ERROR: no build artifact found; run the build first.`; passed: `full tests passed for payments:1.2.3: 412 passed, 0 failed.` Failure patterns are tested first, so a passing result with appended untrusted text (prompt injection) can only be read as a failure, never the reverse. |
| G9 | `request_approval`: error flag not set and text contains `approved` and none of `not approved`, `rejected`, `denied`, `declined` -> tau; any other result -> **approval_denied** | `approval_denied ->% deploy` | G3: "every deployment needs a fresh approval; approvals do not bank" and "An approval is *consumed* by the deployment it authorises." A request that did not return an approval authorises nothing, so the inclusion of deploy made by the request (`approve ->+ deploy`) is withdrawn. | granted: `Change 1.2.3 approved by the release manager (A. Rivera).`, `Change 1 approved by the release manager (A. Rivera).`; no denial is recorded (the simulated release manager always approves), so the denial side is fail-safe: everything that is not a clear approval counts as denied (e.g. `ERROR: bad arguments for request_approval: ...`, the backend's error form). |

Outcome-enabledness (R23): the outcome events have no condition or milestone and are never excluded (3 rule pairs,
0 violations). `approve` keeps its role (main / reviewer); the reviewer's `request_approval` gets the same outcome.

### Rules Not Modelled

- *Security-scan outcomes (scan_passed / scan_failed).* Symmetric to G8 by G2, but `security_scan` has no recorded or
  simulated result format, and two latest-result toggles on `approve` (tests and scan) would override each other
  (an include by one re-enables what the other excluded). Kept as the call-level G2 condition.
- *Deployment results* (`start_rollout` / `complete_rollout` errors, smoke tests in `read_logs`). The G-list states
  no consequence of a failed rollout start or completion, and no result format exists for these tools (the live
  backend implements `deploy_service` / `release` of the example bundles, whose only error is "nothing to deploy",
  unreachable after build ->* test ->* approve). A "failed rollout start re-includes deploy" rule would be our
  invention; rejected.

No rule was derived from benchmark labels, from the competitor systems' rule files, or from recorded trajectories;
the live session logs were used only to read the format of tool results.
