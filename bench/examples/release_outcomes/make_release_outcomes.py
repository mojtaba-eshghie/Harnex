"""Generates the 'release agent with tool outcomes' example (post-call rules, defined in appendix/appendix.pdf).

Derived from ../release (v1, v2): the result of the test run is recorded as an outcome event.
  v1: run_tests -> test; its result -> tests_failed (error flag, or failed > 0) | tests_passed (otherwise).
      tests_passed ->* deploy (deploy only after the tests passed); tests_failed ->% deploy (a failed run withdraws
      the deployment) and tests_failed ->+ test (re-includes run_tests, which excludes itself: one run per attempt).
  v2: run_tests split into unit_tests + integration_tests (as in ../release v2), deploy_service renamed to release;
      the result is carried by integration_tests (result_carrier), whose post rules are those of run_tests.

Run: py -3.11 make_release_outcomes.py
"""
import json
from pathlib import Path

root = Path(__file__).resolve().parent
base = root.parent / "release"


def r(rel):
    return json.loads((base / rel).read_text(encoding="utf-8"))


def w(rel, obj):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")


RESULT_SCHEMA = {"type": "object", "properties": {"passed": {"type": "integer"}, "failed": {"type": "integer"},
                                                  "status": {"type": "string"}}}
FAILED = {"op": "or", "preds": [{"op": "error"}, {"op": "gt", "path": "failed", "value": 0}]}


def post_rules(tool):
    return [{"tool": tool, "result": FAILED, "event": "tests_failed"},
            {"tool": tool, "event": "tests_passed"}]


def outcome_rels(call_event, extra_reinclude=()):
    rels = [{"type": "condition", "src": call_event, "dst": "tests_passed"},
            {"type": "condition", "src": call_event, "dst": "tests_failed"},
            {"type": "exclude", "src": call_event, "dst": call_event},
            {"type": "include", "src": "tests_failed", "dst": call_event},
            {"type": "exclude", "src": "tests_failed", "dst": "deploy"},
            {"type": "condition", "src": "tests_passed", "dst": "deploy"}]
    for e in extra_reinclude:
        rels += [{"type": "exclude", "src": e, "dst": e}, {"type": "include", "src": "tests_failed", "dst": e}]
    return rels


def add_outcomes_spec(spec, name, call_event, extra=()):
    spec = dict(spec, name=name)
    ev = spec["events"]
    i = ev.index(call_event) + 1
    spec["events"] = ev[:i] + ["tests_passed", "tests_failed"] + ev[i:]
    rels = [x for x in spec["relations"] if not (x["type"] == "condition" and x["dst"] == "deploy"
                                                  and x["src"] == call_event)]
    spec["relations"] = rels + outcome_rels(call_event, extra)
    spec["labels"] = dict(spec.get("labels", {}), tests_passed="Tests passed", tests_failed="Tests failed")
    return spec


def add_outcomes_harness(h, test_tools, name):
    h = dict(h, name=name)
    h["tools"] = [dict(t, result_schema=RESULT_SCHEMA) if t["name"] in test_tools else t for t in h["tools"]]
    return h


# ---------------------------------------------------------------- v1
w("v1/harness.json", add_outcomes_harness(r("v1/harness.json"), {"run_tests"}, "release-agent-outcomes"))
w("v1/spec.dcr.json", add_outcomes_spec(r("v1/spec.dcr.json"), "release-outcomes-v1", "test"))
m1 = r("v1/mapping.json")
w("v1/mapping.json", dict(m1, name="release-outcomes-v1", post_rules=post_rules("run_tests")))

# ---------------------------------------------------------------- v2
w("v2/harness.json", add_outcomes_harness(r("v2/harness.json"), {"unit_tests", "integration_tests"},
                                          "release-agent-outcomes"))
w("v2/spec.dcr.json", add_outcomes_spec(r("v2/spec.dcr.json"), "release-outcomes-v2", "integ", extra=("unit",)))
m2 = r("v2/mapping.json")
w("v2/mapping.json", dict(m2, name="release-outcomes-v2", post_rules=post_rules("integration_tests")))

up = r("upgrades/v1_to_v2.json")
up["name"] = "release outcomes v1 -> v2"
up["note"] = ("as ../release v1 -> v2; the result of run_tests is carried by integration_tests (result_carrier), "
              "whose post rules are those of run_tests (tests_passed / tests_failed)")
for rule in up["rho"]:
    if rule["type"] == "split" and rule["from"] == "run_tests":
        rule["result_carrier"] = "integration_tests"
w("upgrades/v1_to_v2.json", up)

# an in-flight v1 session: build, a failed test run, a second run that passed (results recorded by the post-call hook)
import sys  # noqa: E402

sys.path.insert(0, str(root.parents[2] / "src"))
from anchor.dcr import load_graph  # noqa: E402

g1 = load_graph(root / "v1/spec.dcr.json")
marking = g1.describe(g1.replay(["build", "test", "tests_failed", "test", "tests_passed", "approve"]).marking)
call = lambda tool, args: {"kind": "call", "tool": tool, "args": args, "principal": "main"}  # noqa: E731
w("sessions/inflight.json", {
    "session_id": "outcomes-demo", "spec": "release-outcomes-v1", "status": "active",
    "marking": marking,
    "log": [
        {"action": call("run_build", {"target": "api"}), "event": "build", "ts": 0.0},
        {"action": call("run_tests", {"suite": "all"}), "event": "test", "ts": 1.0,
         "result": {"passed": 40, "failed": 2}, "error": False, "result_ts": 2.0, "outcome_event": "tests_failed"},
        {"action": call("run_tests", {"suite": "all"}), "event": "test", "ts": 3.0,
         "result": {"passed": 42, "failed": 0}, "error": False, "result_ts": 4.0, "outcome_event": "tests_passed"},
        {"action": call("request_approval", {"change_id": "c1"}), "event": "approve", "ts": 5.0}],
    "denied": [], "migrations": [], "stop_blocks": 0, "violations": []})
print("written:", sorted(str(p.relative_to(root)) for p in root.rglob("*.json")))
