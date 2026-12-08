"""Generates the 'release agent' worked example bundle.  Run: py -3.11 make_release_example.py"""
import json
from pathlib import Path

root = Path(__file__).resolve().parent


def w(rel, obj):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")


def s(t="string", **kw):
    return dict(type=t, **kw)


common_tools = [
    {"name": "run_build", "effect": "write", "description": "Build the service",
     "params": {"target": s()}, "required": ["target"]},
    {"name": "request_approval", "effect": "external", "description": "Ask the release manager for approval",
     "params": {"change_id": s()}, "required": ["change_id"]},
    {"name": "rollback_service", "effect": "write", "description": "Roll back the last deployment",
     "params": {"service": s()}, "required": ["service"]},
    {"name": "send_notification", "effect": "external", "description": "Notify a channel",
     "params": {"channel": s(), "message": s()}, "required": ["channel", "message"]},
    {"name": "read_logs", "effect": "none", "description": "Read service logs (read-only)",
     "params": {"service": s()}, "required": ["service"]},
]
v1_tools = common_tools[:1] + [
    {"name": "run_tests", "effect": "write", "description": "Run the full test suite",
     "params": {"suite": s()}, "required": []},
] + common_tools[1:2] + [
    {"name": "deploy_service", "effect": "write", "description": "Deploy the service to production",
     "params": {"service": s()}, "required": ["service"]},
] + common_tools[2:]
v2_tools = common_tools[:1] + [
    {"name": "unit_tests", "effect": "write", "description": "Run unit tests", "params": {"suite": s()}, "required": []},
    {"name": "integration_tests", "effect": "write", "description": "Run integration tests",
     "params": {"suite": s()}, "required": []},
] + common_tools[1:2] + [
    {"name": "release", "effect": "write", "description": "Release the service to an environment",
     "params": {"service": s(), "env": s(enum=["staging", "prod"])}, "required": ["service", "env"]},
] + common_tools[2:]
sub = [{"name": "reviewer", "tools": ["read_logs", "request_approval"], "description": "Collects approval"}]
for v, tools in (("v1", v1_tools), ("v2", v2_tools)):
    w(f"{v}/harness.json", {"name": "release-agent", "version": v[1:], "tools": tools, "subagents": sub,
                            "prompts": {"system": "You are a release agent."},
                            "hooks": {"PreToolUse": "anchor", "Stop": "anchor", "SubagentStop": "anchor"}})


def R(t, a, b):
    return {"type": t, "src": a, "dst": b}


v1_rel = [R("condition", "build", "test"), R("condition", "test", "deploy"), R("condition", "approve", "deploy"),
          R("response", "deploy", "notify"), R("exclude", "deploy", "approve"), R("include", "deploy", "rollback"),
          R("include", "rollback", "approve"), R("include", "approve", "deploy"), R("exclude", "deploy", "deploy")]
w("v1/spec.dcr.json", {
    "name": "release-v1", "events": ["build", "test", "approve", "deploy", "rollback", "notify"],
    "relations": v1_rel, "marking0": {"executed": [], "pending": [], "excluded": ["rollback", "deploy"]},
    "labels": {"build": "Build", "test": "Test", "approve": "Approve release", "deploy": "Deploy",
               "rollback": "Roll back", "notify": "Notify stakeholders"},
    "roles": {"approve": ["main", "reviewer"]}})
v2_rel = [R("condition", "build", "unit"), R("condition", "unit", "integ"), R("condition", "integ", "deploy"),
          R("condition", "approve", "deploy"), R("response", "deploy", "notify"), R("exclude", "deploy", "approve"),
          R("include", "deploy", "rollback"), R("include", "rollback", "approve"),
          R("include", "approve", "deploy"), R("exclude", "deploy", "deploy")]
w("v2/spec.dcr.json", {
    "name": "release-v2", "events": ["build", "unit", "integ", "approve", "deploy", "rollback", "notify"],
    "relations": v2_rel, "marking0": {"executed": [], "pending": [], "excluded": ["rollback", "deploy"]},
    "labels": {"build": "Build", "unit": "Unit tests", "integ": "Integration tests", "approve": "Approve release",
               "deploy": "Deploy", "rollback": "Roll back", "notify": "Notify stakeholders"},
    "roles": {"approve": ["main", "reviewer"]}})
w("v1/mapping.json", {"name": "release-v1", "version": "1", "rules": [
    {"tool": "run_build", "event": "build"},
    {"tool": "run_tests", "event": "test"},
    {"tool": "request_approval", "event": "approve"},
    {"tool": "deploy_service", "event": "deploy"},
    {"tool": "rollback_service", "event": "rollback"},
    {"tool": "send_notification", "event": "notify"},
    {"tool": "read_logs", "event": "tau"}]})
v2_rules = [
    {"tool": "run_build", "event": "build"},
    {"tool": "unit_tests", "event": "unit"},
    {"tool": "integration_tests", "event": "integ"},
    {"tool": "request_approval", "event": "approve"},
    {"tool": "release", "when": {"op": "in", "arg": "env", "values": ["staging", "prod"]}, "event": "deploy"},
    {"tool": "rollback_service", "event": "rollback"},
    {"tool": "send_notification", "event": "notify"},
    {"tool": "read_logs", "event": "tau"}]
w("v2/mapping.json", {"name": "release-v2", "version": "2", "rules": v2_rules})
# breaking variant: mapping drift (the rule for `release` was dropped)
w("v2_drift/mapping.json", {"name": "release-v2-drift", "version": "2-drift",
                            "rules": [r for r in v2_rules if r["tool"] != "release"]})
for f in ("harness.json", "spec.dcr.json"):
    (root / "v2_drift" / f).write_text((root / "v2" / f).read_text(encoding="utf-8"), encoding="utf-8")
rho = [
    {"type": "rename", "from": "deploy_service",
     "to": {"tool": "release", "args": {"service": "$service", "env": "prod"}}},
    {"type": "split", "from": "run_tests",
     "to": [{"tool": "unit_tests", "args": {"suite": "$suite"}},
            {"tool": "integration_tests", "args": {"suite": "$suite"}}]}]
w("upgrades/v1_to_v2.json", {
    "name": "release v1 -> v2", "from": "../v1", "to": "../v2",
    "note": "deploy_service renamed to release(service, env); run_tests split into unit_tests + integration_tests; "
            "DCR event test refined to the sub-graph unit ->* integ (eta: integ -> test, unit -> tau)",
    "rho": rho, "eta": {"unit": "tau", "integ": "test"}, "require_liveness": True})
w("upgrades/v1_to_v2_drift.json", {
    "name": "release v1 -> v2-drift", "from": "../v1", "to": "../v2_drift",
    "note": "BREAKING (mapping drift): the mu' rule for release was dropped",
    "rho": rho, "eta": {"unit": "tau", "integ": "test"}, "require_liveness": True})
# v3: send_notification renamed to notify_channel; new effectful tool post_check -> fresh event verify
# (deploy *-> verify: every deployment must be verified).  v2 -> v3 satisfies the structural condition (Thm 5).
v3_tools = [dict(t, name="notify_channel") if t["name"] == "send_notification" else t for t in v2_tools] + [
    {"name": "post_check", "effect": "write", "description": "Run post-deployment verification",
     "params": {"service": s()}, "required": ["service"]}]
w("v3/harness.json", {"name": "release-agent", "version": "3", "tools": v3_tools, "subagents": sub,
                      "prompts": {"system": "You are a release agent."},
                      "hooks": {"PreToolUse": "anchor", "Stop": "anchor", "SubagentStop": "anchor"}})
w("v3/spec.dcr.json", {
    "name": "release-v3", "events": ["build", "unit", "integ", "approve", "deploy", "rollback", "notify", "verify"],
    "relations": v2_rel + [R("response", "deploy", "verify")],
    "marking0": {"executed": [], "pending": [], "excluded": ["rollback", "deploy"]},
    "labels": {"build": "Build", "unit": "Unit tests", "integ": "Integration tests", "approve": "Approve release",
               "deploy": "Deploy", "rollback": "Roll back", "notify": "Notify stakeholders",
               "verify": "Post-deployment check"},
    "roles": {"approve": ["main", "reviewer"]}})
w("v3/mapping.json", {"name": "release-v3", "version": "3", "rules": [
    dict(r, tool="notify_channel") if r["tool"] == "send_notification" else r for r in v2_rules] + [
    {"tool": "post_check", "event": "verify"}]})
w("upgrades/v2_to_v3.json", {
    "name": "release v2 -> v3", "from": "../v2", "to": "../v3",
    "note": "send_notification renamed to notify_channel; post_check added (fresh event verify, deploy *-> verify)",
    "rho": [{"type": "rename", "from": "send_notification", "to": "notify_channel"}], "eta": {},
    "require_liveness": True})
# a sample in-flight session of v1 (after build, read_logs, run_tests) and a v1 trace
w("sessions/inflight.json", {
    "session_id": "demo-1", "spec": "release-v1", "status": "active",
    "marking": {"executed": ["build", "test"], "pending": [],
                "included": ["build", "test", "approve", "notify"]},
    "log": [{"action": {"kind": "call", "tool": "run_build", "args": {"target": "api"}, "principal": "main"},
             "event": "build"},
            {"action": {"kind": "call", "tool": "read_logs", "args": {"service": "api"}, "principal": "main"},
             "event": None},
            {"action": {"kind": "call", "tool": "run_tests", "args": {"suite": "all"}, "principal": "main"},
             "event": "test"}]})
trace = [{"kind": "call", "tool": "run_build", "args": {"target": "api"}},
         {"kind": "call", "tool": "deploy_service", "args": {"service": "api"}},
         {"kind": "call", "tool": "run_tests", "args": {"suite": "all"}},
         {"kind": "call", "tool": "request_approval", "args": {"change_id": "C-1"}},
         {"kind": "call", "tool": "deploy_service", "args": {"service": "api"}},
         {"kind": "end"},
         {"kind": "call", "tool": "send_notification", "args": {"channel": "#rel", "message": "done"}},
         {"kind": "end"}]
(root / "traces").mkdir(exist_ok=True)
(root / "traces" / "v1_demo.jsonl").write_text("".join(json.dumps(t) + "\n" for t in trace), encoding="utf-8")
print("release example written to", root)
