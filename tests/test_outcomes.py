"""Tool outcomes (appendix/appendix.pdf, items R22-R27): post-call rules with
result predicates, alpha over (call, result) pairs, Enforcer.post_call and model errors, lint --outcomes, O2 with
results and result_carrier, structural clause (O), checked replay with results, PostToolUse hooks for Claude Code
and Codex, and the oracle cross-checks.  Example bundle: bench/examples/release_outcomes."""
import copy
import json
import random
import tomllib
from pathlib import Path

import pytest

from anchor.cli import main as cli_main, render_codex_config, render_settings
from anchor.dcr import Graph, Relation, graph_from_json, liveness
from anchor.enforcer import Enforcer, Session, migrate_bundle
from anchor.harness import Call, Correspondence, ToolResult, harness_from_json, result_of_record
from anchor.hooks import claude_code, codex
from anchor.hooks.common import result_from_payload
from anchor.mapping import (Mapping, MappingError, eval_result_pred, outcome_lint, outcome_rule_pairs,
                            validate_result_pred)
from anchor.refine import language_inclusion_bounded, normalize_eta, reference_alpha, reference_outcome_lint, refines
from anchor.upgrade import Bundle, Upgrade, check_consistency, check_structural, check_upgrade, load_bundle, \
    load_upgrade

from conftest import G

ROOT = Path(__file__).resolve().parents[1]
RO = ROOT / "bench" / "examples" / "release_outcomes"
RELEASE = ROOT / "bench" / "examples" / "release"
FAILED = {"op": "or", "preds": [{"op": "error"}, {"op": "gt", "path": "failed", "value": 0}]}


def ro(version="v1"):
    return load_bundle(RO / version)


def rt(c):
    return Call("run_tests", {"suite": "all"}) if c is None else c


# ------------------------------------------------------------------ 1. result predicates
def R(v=None, e=False):
    return ToolResult(v, e)


def test_result_predicates():
    ev = eval_result_pred
    assert ev({"op": "error"}, R("x", True)) and not ev({"op": "error"}, R("x"))
    assert ev({"op": "error", "value": False}, R("x"))
    # status: top-level field of a JSON object result; undefined otherwise -> false
    assert ev({"op": "status", "values": [200, 201]}, R({"status": 200}))
    assert not ev({"op": "status", "values": [200]}, R({"status": "200"}))      # kinds differ
    assert not ev({"op": "status", "values": [200]}, R({"body": {"status": 200}}))
    assert not ev({"op": "status", "values": [200]}, R("status 200"))
    # path comparisons (as argument predicates, over the result value); absent path -> false, also neq
    assert ev({"op": "gt", "path": "summary.failed", "value": 0}, R({"summary": {"failed": 3}}))
    assert ev({"op": "eq", "path": "$.items.0.ok", "value": True}, R({"items": [{"ok": True}]}))
    assert not ev({"op": "neq", "path": "failed", "value": 0}, R({"passed": 1}))
    assert ev({"op": "not", "pred": {"op": "neq", "path": "failed", "value": 0}}, R({"passed": 1}))
    assert ev({"op": "in", "path": "state", "values": ["ok", "done"]}, R({"state": "done"}))
    assert ev({"op": "exists", "path": "error_code"}, R({"error_code": None}))
    assert ev({"op": "prefix", "path": "", "value": "OK"}, R("OK: 3 passed"))      # whole value
    # text: substring regex search over the text, or the canonical JSON serialisation
    assert ev({"op": "text", "regex": "FAIL(ED)?"}, R("3 passed, 1 FAILED"))
    assert ev({"op": "text", "regex": '"failed":2'}, R({"passed": 1, "failed": 2}))
    assert not ev({"op": "text", "regex": "^FAIL"}, R("1 FAILED"))
    assert ev({"op": "and", "preds": [{"op": "error", "value": False}, True]}, R(1)) and not ev(False, R(1))


def test_result_predicate_validation_and_mapping_schema():
    for bad in ({"op": "eq", "arg": "x", "value": 1}, {"op": "status"}, {"op": "text", "regex": "("},
                {"op": "error", "value": 1}, {"op": "bogus"}, {"op": "gt", "path": 3, "value": 1}):
        with pytest.raises(MappingError):
            validate_result_pred(bad)
    base = {"rules": [{"tool": "t", "event": "a"}]}
    with pytest.raises(MappingError):        # a result cannot be refused
        Mapping.from_json(dict(base, post_rules=[{"tool": "t", "event": "deny"}]))
    with pytest.raises(MappingError):        # call and outcome events disjoint (R22)
        Mapping.from_json(dict(base, post_rules=[{"tool": "t", "event": "a"}]))
    with pytest.raises(MappingError):        # no mixing with the legacy phase: post form
        Mapping.from_json({"rules": [{"tool": "t", "event": "a"}, {"tool": "t", "event": "b", "phase": "post"}],
                           "post_rules": [{"tool": "t", "event": "c"}]})
    m = Mapping.from_json(json.loads((RO / "v1" / "mapping.json").read_text(encoding="utf-8")))
    assert Mapping.from_json(m.to_json()).to_json() == m.to_json()
    assert m.outcome_events() == {"tests_passed", "tests_failed"} and "post_rules" in m.to_json()
    assert "post_rules" not in Mapping.from_json(base).to_json()               # old format unchanged
    h = harness_from_json(json.loads((RO / "v1" / "harness.json").read_text(encoding="utf-8")))
    assert h.tools["run_tests"].result_schema["properties"]["failed"] == {"type": "integer"}
    assert "result_schema" not in h.tools["run_build"].to_json()


def test_interpret_result_first_match_no_match_tau():
    m = ro().mapping
    c = rt(None)
    assert m.interpret_result(c, R({"failed": 2})) == "tests_failed"
    assert m.interpret_result(c, R("boom", True)) == "tests_failed"
    assert m.interpret_result(c, R({"failed": 0, "passed": 5})) == "tests_passed"
    assert m.interpret_result(c, None) is None                                  # no result: no outcome step
    assert m.interpret_result(Call("run_build", {"target": "x"}), R({})) is None  # no post rule: tau
    m2 = Mapping.from_json({"rules": [], "post_rules": [{"tool": "t", "result": {"op": "error"}, "event": "x"}]})
    assert m2.post_mu(Call("t", {}), R("ok")).kind == "tau"                     # never forbidden


# ------------------------------------------------------------------ 2. alpha over (call, result) pairs
def test_alpha_with_and_without_results():
    b = ro()
    w = [Call("run_build", {"target": "api"}), rt(None), rt(None), Call("read_logs", {"service": "api"})]
    assert b.mapping.alpha(w, b.harness).events == ["build", "test", "test"]                 # no results
    res = [None, R({"failed": 1}), R({"failed": 0}), R("log text")]
    a = b.mapping.alpha(w, b.harness, res)
    assert a.events == ["build", "test", "tests_failed", "test", "tests_passed"]
    assert a.positions == [0, 1, 1, 2, 2] and a.outcome == [False, False, True, False, True]
    # bundles without post rules ignore results (backwards compatible)
    old = load_bundle(RELEASE / "v1")
    assert old.mapping.alpha(w, old.harness, res).events == ["build", "test", "test"]


def test_records_with_and_without_results():
    assert result_of_record({"action": {}, "event": "a"}) is None                    # old record
    assert result_of_record({"result": {"failed": 0}}) == R({"failed": 0})
    assert result_of_record({"result_summary": "ok", "error": True}) == R("ok", True)
    # the fullest available field wins
    assert result_of_record({"result_summary": "1 fail…", "result_text": "1 failed: test_x", "error": False}) \
        == R("1 failed: test_x")
    assert result_of_record({"error": True}) == R(None, True)
    s = Session.from_json(json.loads((RO / "sessions" / "inflight.json").read_text(encoding="utf-8")),
                          ro().graph)
    assert [r is not None for r in s.results()] == [False, True, True, False]


# ------------------------------------------------------------------ 3. Enforcer.post_call
def test_post_call_tests_failed_excludes_deploy_and_reincludes_tests():
    b = ro()
    enf = Enforcer(b.graph, b.mapping, b.harness)
    assert enf.pre_tool_use("s", Call("run_build", {"target": "api"})).allow
    assert enf.post_call("s", Call("run_build", {"target": "api"}), R("built")).event is None
    assert enf.pre_tool_use("s", rt(None)).allow
    assert not enf.pre_tool_use("s", rt(None)).allow                   # one run per attempt (test excludes itself)
    d = enf.post_call("s", rt(None), R({"passed": 3, "failed": 1}))
    assert d.event == "tests_failed" and not d.model_error and "recorded" in d.reason
    assert enf.pre_tool_use("s", Call("request_approval", {"change_id": "c"})).allow
    enf.post_call("s", Call("request_approval", {"change_id": "c"}), R("approved"))
    assert not enf.pre_tool_use("s", Call("deploy_service", {"service": "api"})).allow  # tests did not pass
    assert enf.pre_tool_use("s", rt(None)).allow                       # re-included by tests_failed
    assert enf.post_call("s", rt(None), R({"passed": 4, "failed": 0})).event == "tests_passed"
    assert enf.pre_tool_use("s", Call("request_approval", {"change_id": "c"})).allow     # re-include deploy
    enf.post_call("s", Call("request_approval", {"change_id": "c"}), R("ok"))
    assert enf.pre_tool_use("s", Call("deploy_service", {"service": "api"})).allow
    s = enf.session("s")
    e = [x for x in s.log if x["action"]["tool"] == "run_tests"]
    assert [x["outcome_event"] for x in e] == ["tests_failed", "tests_passed"]
    assert e[0]["result"] == {"passed": 3, "failed": 1} and e[0]["error"] is False and "result_ts" in e[0]
    assert not s.model_errors and not s.violations


def test_post_call_model_error_applies_effect():
    # outcome event 'failed' guarded by a milestone: not enabled -> model error, effect applied anyway (exec!)
    g = G(["call", "failed", "next", "p"], ["call ->* failed", "p -><> failed", "failed ->% next"], pending=["p"])
    m = Mapping.from_json({"rules": [{"tool": "t", "event": "call"}, {"tool": "n", "event": "next"},
                                     {"tool": "q", "event": "p"}],
                           "post_rules": [{"tool": "t", "result": {"op": "error"}, "event": "failed"}]})
    enf = Enforcer(g, m)
    assert enf.pre_tool_use("s", Call("t", {})).allow
    d = enf.post_call("s", Call("t", {}), R("crash", True))
    assert d.allow and d.model_error and d.event == "failed" and "model error" in d.reason
    assert d.to_json()["model_error"] is True
    s = enf.session("s")
    assert [x["kind"] for x in s.model_errors] == ["outcome_not_enabled"] and not s.violations
    assert "failed" in g.describe(s.marking)["executed"] and "next" not in g.describe(s.marking)["included"]
    assert not enf.pre_tool_use("s", Call("n", {})).allow           # the withdrawn permission is kept
    # result without an open call, and a second call while one is open (mediation of results violated)
    assert enf.post_call("s", Call("t", {}), R("x")).model_error
    enf.pre_tool_use("s", Call("q", {}))
    enf.pre_tool_use("s", Call("t", {}))
    assert [x["kind"] for x in enf.session("s").model_errors][-2:] == ["result_without_open_call",
                                                                       "result_not_mediated"]
    # persisted only when present
    assert "model_errors" in enf.session("s").to_json(g)
    assert "model_errors" not in Session("x", g.m0).to_json(g)
    assert Session.from_json(enf.session("s").to_json(g), g).model_errors == enf.session("s").model_errors


def test_post_call_tool_use_id_matching_and_legacy_fallback(tmp_path):
    b = ro()
    enf = Enforcer(b.graph, b.mapping, b.harness, tmp_path)
    enf.pre_tool_use("s", Call("run_build", {"target": "a"}), tool_use_id="u1")
    assert enf.session("s").log[0]["open"] is True and enf.session("s").log[0]["tool_use_id"] == "u1"
    enf.post_call("s", Call("run_build", {"target": "a"}), "ok", tool_use_id="u1")
    assert "open" not in enf.session("s").log[0]
    # bundles without post rules: post_call is the legacy post_tool_use (no state change, no 'open' marks)
    old = load_bundle(RELEASE / "v1")
    e2 = Enforcer(old.graph, old.mapping, old.harness)
    e2.pre_tool_use("s", Call("run_build", {"target": "a"}))
    d = e2.post_call("s", Call("run_build", {"target": "a"}), R("ok"))
    assert d.kind == "post" and d.event is None and "open" not in e2.session("s").log[0]
    assert "result" not in e2.session("s").log[0]


def test_post_call_timed_steps_outcome_adds_no_time():
    g = Graph(["c", "o", "x"], [Relation("condition", "c", "o"), Relation("response", "c", "x", deadline=1)],
              time_source="steps")
    m = Mapping.from_json({"rules": [{"tool": "t", "event": "c"}, {"tool": "u", "event": "x"}],
                           "post_rules": [{"tool": "t", "event": "o"}]})
    enf = Enforcer(g, m, clock=lambda: 0.0)
    enf.pre_tool_use("s", Call("t", {}))                    # one unit passes after the call event
    assert g.describe(enf.session("s").marking)["deadlines"] == {"x": 0}
    enf.post_call("s", Call("t", {}), R("r"))               # the outcome event adds no time step
    assert g.describe(enf.session("s").marking)["deadlines"] == {"x": 0} and not enf.session("s").violations


# ------------------------------------------------------------------ 4. lint --outcomes
def test_lint_outcomes_positive_and_cli(capsys):
    for v in ("v1", "v2"):
        b = ro(v)
        res = outcome_lint(b.mapping, b.harness, b.graph)
        assert res["ok"] and len(res["pairs"]) == 2 and res["reach_size"] > 0
    assert cli_main(["lint", "--outcomes", str(RO / "v1")]) == 0
    assert json.loads(capsys.readouterr().out)["ok"]
    # without post rules the lint is vacuous
    old = load_bundle(RELEASE / "v1")
    assert outcome_lint(old.mapping, old.harness, old.graph) == {"ok": True, "pairs": [], "violations": [],
                                                                 "warnings": [], "reach_size": 0,
                                                                 "truncated": False}


def _variant(extra_rels=(), post=None, rules=None, tools=None):
    """release_outcomes v1 with extra relations / rules (in memory)."""
    b = ro()
    spec = json.loads((RO / "v1" / "spec.dcr.json").read_text(encoding="utf-8"))
    spec["relations"] += [dict(zip(("type", "src", "dst"), r)) for r in extra_rels]
    mj = json.loads((RO / "v1" / "mapping.json").read_text(encoding="utf-8"))
    if post is not None:
        mj["post_rules"] = post
    if rules is not None:
        mj["rules"] = rules
    h = b.harness
    if tools is not None:
        hj = json.loads((RO / "v1" / "harness.json").read_text(encoding="utf-8"))
        hj["tools"] += tools
        h = harness_from_json(hj)
    return Bundle(h, graph_from_json(spec), Mapping.from_json(mj))


def test_lint_outcomes_negative(tmp_path, capsys):
    # a condition from another event blocks the outcome
    b = _variant([("condition", "approve", "tests_passed")])
    res = outcome_lint(b.mapping, b.harness, b.graph)
    assert not res["ok"]
    (v,) = res["violations"]
    assert (v["pre_event"], v["outcome_event"]) == ("test", "tests_passed") and v["tools"] == ["run_tests"]
    assert v["witness"] == ["build", "test"] and v["blocking"]["missing_conditions"] == ["approve"]
    # excluding an outcome event while its call can still be admitted
    b = _variant([("exclude", "approve", "tests_failed")])
    assert [(x["pre_event"], x["outcome_event"]) for x in outcome_lint(b.mapping, b.harness, b.graph)
            ["violations"]] == [("test", "tests_failed")]
    # an internal (tau) call with an outcome event: must be enabled in every reachable marking
    post = json.loads((RO / "v1" / "mapping.json").read_text(encoding="utf-8"))["post_rules"]
    post += [{"tool": "read_logs", "result": {"op": "text", "regex": "ERROR"}, "event": "errors_seen"}]
    spec = json.loads((RO / "v1" / "spec.dcr.json").read_text(encoding="utf-8"))
    spec["events"].append("errors_seen")
    spec["relations"].append({"type": "condition", "src": "build", "dst": "errors_seen"})
    b2 = Bundle(ro().harness, graph_from_json(spec),
                Mapping.from_json(dict(json.loads((RO / "v1" / "mapping.json").read_text(encoding="utf-8")),
                                       post_rules=post)))
    res = outcome_lint(b2.mapping, b2.harness, b2.graph)
    assert [(x["pre_event"], x["outcome_event"], x["witness"]) for x in res["violations"]] == \
        [(None, "errors_seen", [])]
    # rule pairs are argument-insensitive: every pre rule x post rule of the same tool and principal
    m = Mapping.from_json({"rules": [{"tool": "t", "when": {"op": "eq", "arg": "k", "value": 1}, "event": "a"},
                                     {"tool": "t", "event": "b"}],
                           "post_rules": [{"tool": "t", "when": {"op": "eq", "arg": "k", "value": 2},
                                           "event": "o"}]})
    h = harness_from_json({"tools": [{"name": "t", "params": {"k": {"type": "integer"}}}]})
    # ... except syntactically contradictory `when`s (k == 1 vs k == 2): only (b, o)
    assert sorted((p["pre_event"], p["outcome_event"]) for p in outcome_rule_pairs(m, h)) == [("b", "o")]
    m = Mapping.from_json({"rules": [{"tool": "t", "when": {"op": "lt", "arg": "k", "value": 1}, "event": "a"},
                                     {"tool": "t", "event": "b"}],
                           "post_rules": [{"tool": "t", "when": {"op": "eq", "arg": "k", "value": 2},
                                           "event": "o"}]})
    assert sorted((p["pre_event"], p["outcome_event"]) for p in outcome_rule_pairs(m, h)) == [("a", "o"),
                                                                                             ("b", "o")]
    # CLI exit code
    d = tmp_path / "bad"
    d.mkdir()
    bad = _variant([("condition", "approve", "tests_passed")])
    (d / "spec.dcr.json").write_text(json.dumps(bad.graph.to_json()), encoding="utf-8")
    (d / "mapping.json").write_text(json.dumps(bad.mapping.to_json()), encoding="utf-8")
    (d / "harness.json").write_text(json.dumps(bad.harness.to_json()), encoding="utf-8")
    assert cli_main(["lint", "--outcomes", str(d)]) == 1
    assert json.loads(capsys.readouterr().out)["violations"][0]["outcome_event"] == "tests_passed"


# ------------------------------------------------------------------ 5. O2 with results, result_carrier
def test_upgrade_v1_to_v2_conformant_exact():
    up = load_upgrade(RO / "upgrades" / "v1_to_v2.json")
    rep = check_upgrade(ro("v1"), ro("v2"), up)
    assert rep.classification == "conformant", rep.reason
    assert rep.o2.ok and rep.o2.exhaustive                      # post rules agree syntactically: exact
    assert rep.to_json()["outcomes_lint"]["ok"]
    assert up.rho.rules[1].result_carrier == "integration_tests" and up.rho.rules[1].carrier_index() == 1
    assert up.rho.to_json()[1]["result_carrier"] == "integration_tests"


def test_o2_dropped_outcome_rule_refused_with_outcome_witness():
    up = load_upgrade(RO / "upgrades" / "v1_to_v2.json")
    new = ro("v2")
    mj = new.mapping.to_json()
    mj["post_rules"] = mj["post_rules"][1:]                     # tests_failed rule dropped (OUTCOME_RULE_DROPPED)
    new2 = Bundle(new.harness, new.graph, Mapping.from_json(mj), new.path)
    rep = check_upgrade(ro("v1"), new2, up)
    assert rep.classification == "refused" and rep.reason.startswith("O2")
    v = rep.o2.violations[0]
    assert v["outcome_old"] == ["tests_failed"] and v["outcome_new"] == ["tests_passed"]
    assert "tests_failed" in v["violation"] and v["result_carriers"] == ["integration_tests"]
    assert not rep.o2.exhaustive                                # decided on sampled results


def _carrier_bundles(carrier):
    """v1 -> split run_tests into [integration_tests, smoke_tests] (smoke read-only, tau); post rules on
    integration_tests only."""
    old = ro()
    hj = json.loads((RO / "v1" / "harness.json").read_text(encoding="utf-8"))
    hj["tools"] = [t for t in hj["tools"] if t["name"] != "run_tests"] + [
        {"name": "integration_tests", "effect": "write", "params": {"suite": {"type": "string"}}},
        {"name": "smoke_tests", "effect": "none", "params": {"suite": {"type": "string"}}}]
    mj = old.mapping.to_json()
    for r in mj["rules"]:
        if r["tool"] == "run_tests":
            r["tool"] = "integration_tests"
    for r in mj["post_rules"]:
        r["tool"] = "integration_tests"
    new = Bundle(harness_from_json(hj), old.graph, Mapping.from_json(mj))
    rule = {"type": "split", "from": "run_tests", "to": [{"tool": "integration_tests"}, {"tool": "smoke_tests"}]}
    if carrier is not None:
        rule["result_carrier"] = carrier
    return old, new, Upgrade("carrier", Correspondence.from_json([rule]), {})


def test_o2_result_carrier():
    old, new, up = _carrier_bundles(None)                       # default: the last call (smoke_tests) carries it
    rep = check_consistency(old, new, up.rho, normalize_eta(new.graph, old.graph, up.eta))
    assert not rep.ok and "tests_" in rep.violations[0]["violation"]
    assert rep.violations[0]["result_carriers"] == ["smoke_tests"]
    for c in ("integration_tests", 0):
        old, new, up = _carrier_bundles(c)
        rep = check_consistency(old, new, up.rho, normalize_eta(new.graph, old.graph, up.eta))
        assert rep.ok and rep.exhaustive, rep.violations[:1]
    old, new, up = _carrier_bundles("none")
    assert not check_consistency(old, new, up.rho, normalize_eta(new.graph, old.graph, up.eta)).ok
    with pytest.raises(ValueError):
        Correspondence.from_json([{"type": "split", "from": "a", "to": ["b", "c"], "result_carrier": "zz"}])
    # translate_results: carriers in splits and merges
    rho = Correspondence.from_json([
        {"type": "split", "from": "a", "to": ["b", "c"], "result_carrier": "b"},
        {"type": "merge", "from": ["x", "y"], "to": "z", "result_carrier": "x"}])
    tr, res = rho.translate_results([Call("a"), Call("x"), Call("y"), Call("q")], ["ra", "rx", "ry", "rq"])
    assert [c.tool for c in tr.actions] == ["b", "c", "z", "q"] and res == ["ra", None, "rx", "rq"]


def test_o2_semantically_equal_but_not_syntactic_is_sampled():
    up = load_upgrade(RO / "upgrades" / "v1_to_v2.json")
    new = ro("v2")
    mj = new.mapping.to_json()
    # same meaning, different form: not (error or failed > 0) -> passed, else failed
    mj["post_rules"] = [{"tool": "integration_tests", "result": {"op": "not", "pred": FAILED},
                         "event": "tests_passed"},
                        {"tool": "integration_tests", "event": "tests_failed"}]
    new2 = Bundle(new.harness, new.graph, Mapping.from_json(mj), new.path)
    rep = check_upgrade(ro("v1"), new2, up)
    assert rep.classification == "conformant_sampled" and rep.o2.ok and not rep.o2.exhaustive
    assert any("sampled results" in w for w in rep.o2.warnings)


def test_eta_must_respect_kinds():
    up = load_upgrade(RO / "upgrades" / "v1_to_v2.json")
    up2 = Upgrade(up.name, up.rho, dict(up.eta, tests_passed="approve"))
    rep = check_upgrade(ro("v1"), ro("v2"), up2)
    assert rep.classification == "refused"
    assert any("respect kinds" in v["violation"] for v in rep.o2.violations)


def _lint_failing_v2():
    new = ro("v2")
    spec = new.graph.to_json()
    spec["relations"].append({"type": "condition", "src": "approve", "dst": "tests_passed"})
    return Bundle(new.harness, graph_from_json(spec), new.mapping, new.path)


def test_outcome_lint_refuses_upgrade_unless_waived():
    up = load_upgrade(RO / "upgrades" / "v1_to_v2.json")
    assert up.require_outcome_lint and "require_outcome_lint" not in up.to_json()
    rep = check_upgrade(ro("v1"), _lint_failing_v2(), up)
    assert rep.classification == "refused" and rep.reason.startswith("outcome lint:"), rep.reason
    assert "tests_passed" in rep.reason and not rep.outcomes["ok"] and rep.outcomes["required"]
    assert "outcome lint(G') FAIL" in rep.to_text()
    waived = Upgrade.from_json(dict(json.loads((RO / "upgrades" / "v1_to_v2.json").read_text(encoding="utf-8")),
                                    require_outcome_lint=False), RO / "upgrades")
    assert waived.to_json()["require_outcome_lint"] is False
    rep = check_upgrade(ro("v1"), _lint_failing_v2(), waived)
    assert rep.classification != "refused" or not rep.reason.startswith("outcome lint")
    assert any("waived" in w for w in rep.warnings) and "waived" in rep.to_text()
    # bundles without post rules: the lint is vacuous
    old_rep = check_upgrade(load_bundle(RELEASE / "v1"), load_bundle(RELEASE / "v2"),
                            load_upgrade(RELEASE / "upgrades" / "v1_to_v2.json"))
    assert old_rep.outcomes == {} and "outcomes_lint" not in old_rep.to_json()


def test_gate_applies_outcome_lint(tmp_path):
    from anchor.upgrade import gate
    d = tmp_path / "v2bad"
    d.mkdir()
    bad = _lint_failing_v2()
    for f in ("harness.json", "mapping.json"):
        (d / f).write_text((RO / "v2" / f).read_text(encoding="utf-8"), encoding="utf-8")
    (d / "spec.dcr.json").write_text(json.dumps(bad.graph.to_json()), encoding="utf-8")
    upj = json.loads((RO / "upgrades" / "v1_to_v2.json").read_text(encoding="utf-8"))
    upj.update({"from": str(RO / "v1"), "to": str(d)})
    for req, refused in ((True, True), (False, False)):
        upj["require_outcome_lint"] = req
        (tmp_path / "up.json").write_text(json.dumps(upj), encoding="utf-8")
        up = load_upgrade(tmp_path / "up.json")
        rep = check_upgrade(ro("v1"), load_bundle(d), up, certificate=True)
        cert = rep.o3.certificate
        assert cert is not None
        res = gate(RO / "v1", d, tmp_path / "up.json", cert)
        assert any(r.startswith("outcome lint fails") for r in res.reasons) is refused
        assert res.details["outcomes_lint"]["ok"] is False


# ------------------------------------------------------------------ 6. structural clause (O)
def _rename_upgrade(post_new=None, carrier=None, with_rho=True):
    old = ro()
    hj = json.loads((RO / "v1" / "harness.json").read_text(encoding="utf-8"))
    for t in hj["tools"]:
        if t["name"] == "run_tests":
            t["name"] = "run_suite"
    mj = old.mapping.to_json()
    for r in mj["rules"] + mj["post_rules"]:
        if r["tool"] == "run_tests":
            r["tool"] = "run_suite"
    if post_new is not None:
        mj["post_rules"] = post_new
    new = Bundle(harness_from_json(hj), old.graph, Mapping.from_json(mj))
    rule = {"type": "rename", "from": "run_tests", "to": "run_suite"}
    if carrier is not None:
        rule["result_carrier"] = carrier
    return old, new, Upgrade("ren", Correspondence.from_json([rule] if with_rho else []), {})


def test_structural_outcome_clause():
    old, new, up = _rename_upgrade()
    assert check_structural(old, new, up) == (True, "G' is a structural extension of G")
    rep = check_upgrade(old, new, up)
    assert rep.fast_path == "structural" and rep.classification == "conformant"
    # the last call does not carry the old outcome rules
    old, new, up = _rename_upgrade(post_new=[{"tool": "run_suite", "event": "tests_passed"}])
    ok, why = check_structural(old, new, up)
    assert not ok and why.startswith("(O)")
    assert check_upgrade(old, new, up).classification == "refused"
    # an old outcome event becomes a call event (kinds)
    old, new, up = _rename_upgrade(post_new=[{"tool": "run_suite", "result": FAILED, "event": "tests_failed"},
                                             {"tool": "run_suite", "event": "tests_passed"}])
    assert check_structural(old, new, up)[0]
    # a non-default carrier is outside (O)
    old, new, up = _rename_upgrade(carrier="none")
    ok, why = check_structural(old, new, up)
    assert not ok and "default result carrier" in why
    # identity-translated tools are covered too: run_build gets an outcome rule targeting an old call event
    old = ro()
    mj = old.mapping.to_json()
    mj["post_rules"].append({"tool": "run_build", "event": "tests_passed"})
    new = Bundle(old.harness, old.graph, Mapping.from_json(mj))
    ok, why = check_structural(old, new, Upgrade("id", Correspondence.from_json([]), {}))
    assert not ok and "identity" in why


# ------------------------------------------------------------------ 7. checked replay with results
def _inflight():
    return Session.from_json(json.loads((RO / "sessions" / "inflight.json").read_text(encoding="utf-8")),
                             ro().graph)


def test_migration_replays_outcome_events():
    up = load_upgrade(RO / "upgrades" / "v1_to_v2.json")
    r = migrate_bundle(_inflight(), ro("v1"), ro("v2"), up, "S2")
    assert r.status == "migrated", r.reason
    assert r.abstract_old == ["build", "test", "tests_failed", "test", "tests_passed", "approve"]
    assert r.abstract_new == ["build", "unit", "integ", "tests_failed", "unit", "integ", "tests_passed",
                              "approve"]
    log = r.session.log
    carried = [x for x in log if "result" in x]
    assert [x["action"]["tool"] for x in carried] == ["integration_tests", "integration_tests"]
    assert [x["outcome_event"] for x in carried] == ["tests_failed", "tests_passed"]
    assert carried[0]["result_ts"] == 2.0
    # the migrated session continues: deploy (release) is now possible
    b2 = ro("v2")
    enf = Enforcer(b2.graph, b2.mapping, b2.harness)
    enf.put_session(r.session)
    assert enf.pre_tool_use(r.session.session_id, Call("release", {"service": "api", "env": "prod"})).allow


def test_migration_fails_on_non_enabled_outcome_event_and_open_call():
    up = load_upgrade(RO / "upgrades" / "v1_to_v2.json")
    new = ro("v2")
    spec = new.graph.to_json()
    spec["relations"].append({"type": "condition", "src": "approve", "dst": "tests_failed"})
    bad = Bundle(new.harness, graph_from_json(spec), new.mapping, new.path)
    r = migrate_bundle(_inflight(), ro("v1"), bad, up, "S2")
    assert r.status == "non_migratable" and "tests_failed" in r.reason and "(outcome event)" in r.reason
    assert r.replayable is False
    s = _inflight()
    s.log.append({"action": {"kind": "call", "tool": "run_tests", "args": {}, "principal": "main"},
                  "event": "test", "ts": 6.0, "open": True})
    r = migrate_bundle(s, ro("v1"), ro("v2"), up, "S2")
    assert r.status == "non_migratable" and "open call" in r.reason


def test_migration_timed_result_timestamps():
    # outcome events take the time of their result: ticks between the call and its result are replayed
    g1 = Graph(["c", "o"], [Relation("condition", "c", "o"), Relation("response", "c", "o", deadline=5)])
    m = Mapping.from_json({"rules": [{"tool": "t", "event": "c"}], "post_rules": [{"tool": "t", "event": "o"}]})
    h = harness_from_json({"tools": [{"name": "t"}]})
    b = Bundle(h, g1, m)
    s = Session("s", g1.m0, [{"action": {"kind": "call", "tool": "t", "args": {}, "principal": "main"},
                              "event": "c", "ts": 0.0, "result": "r", "error": False, "result_ts": 3.0}])
    r = migrate_bundle(s, b, b, Upgrade("id", Correspondence.from_json([]), {}), "S2")
    assert r.status == "migrated" and r.timed_word == ["c", "tick", "tick", "tick", "o"]
    s.log[0]["result_ts"] = 7.0                                   # the result came after the deadline
    r = migrate_bundle(s, b, b, Upgrade("id", Correspondence.from_json([]), {}), "S2")
    assert r.status == "non_migratable"


def test_cli_replay_with_results(tmp_path, capsys):
    tr = tmp_path / "t.jsonl"
    recs = [{"kind": "call", "tool": "run_build", "args": {"target": "a"}},
            {"kind": "call", "tool": "run_tests", "args": {}, "result": {"failed": 1}},
            {"kind": "call", "tool": "request_approval", "args": {"change_id": "c"}},
            {"hook_event_name": "PreToolUse", "tool_name": "run_tests", "tool_input": {}, "tool_use_id": "u"},
            {"hook_event_name": "PostToolUse", "tool_name": "run_tests", "tool_input": {}, "tool_use_id": "u",
             "tool_response": {"failed": 0}},
            {"kind": "call", "tool": "deploy_service", "args": {"service": "api"}}]
    tr.write_text("\n".join(json.dumps(x) for x in recs) + "\n", encoding="utf-8")
    b = RO / "v1"
    rc = cli_main(["replay", str(tr), "--spec", str(b / "spec.dcr.json"), "--mapping", str(b / "mapping.json"),
                   "--harness", str(b / "harness.json")])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0                                   # approve after the failure re-included deploy; tests passed
    assert [s.get("outcome_event") for s in out["steps"]][:5] == [None, "tests_failed", None, None, "tests_passed"]
    assert out["steps"][-1]["allow"] is True and "model_errors" not in out
    # without the second (passing) run the deploy is denied: deploy only after the tests passed
    tr.write_text("\n".join(json.dumps(x) for x in recs[:3] + recs[5:]) + "\n", encoding="utf-8")
    assert cli_main(["replay", str(tr), "--spec", str(b / "spec.dcr.json"), "--mapping", str(b / "mapping.json"),
                     "--harness", str(b / "harness.json")]) == 1
    assert "tests_passed" in json.loads(capsys.readouterr().out)["steps"][-1]["reason"]


# ------------------------------------------------------------------ 8. hooks: PostToolUse (Claude Code, Codex)
def test_result_from_payload_both_platforms():
    p = {"hook_event_name": "PostToolUse", "tool_name": "run_tests", "tool_input": {},
         "tool_response": {"failed": 2}}
    assert result_from_payload(p) == R({"failed": 2})
    assert result_from_payload(dict(p, tool_response='{"failed": 0}')) == R({"failed": 0})    # JSON text decoded
    assert result_from_payload(dict(p, tool_response="plain text")) == R("plain text")
    assert result_from_payload(dict(p, tool_response={"content": [], "isError": True})).error
    assert result_from_payload({"hook_event_name": "PostToolUseFailure", "tool_name": "x",
                                "error": "Command failed"}) == R("Command failed", True)


def _claude_env(tmp_path, version="v1"):
    return {"ANCHOR_BUNDLE": str(RO / version), "ANCHOR_STATE_DIR": str(tmp_path / "state")}


def test_claude_posttooluse_records_outcome(tmp_path):
    env = _claude_env(tmp_path)
    base = {"session_id": "C1", "cwd": "/tmp", "tool_input": {"suite": "all"}}
    claude_code.handle(dict(base, hook_event_name="PreToolUse", tool_name="run_build", tool_input={"target": "a"},
                            tool_use_id="b1"), env)
    claude_code.handle(dict(base, hook_event_name="PostToolUse", tool_name="run_build", tool_input={"target": "a"},
                            tool_use_id="b1", tool_response={"ok": True}), env)
    o, rec = claude_code.handle(dict(base, hook_event_name="PreToolUse", tool_name="run_tests", tool_use_id="t1"),
                                env)
    assert o["hookSpecificOutput"]["permissionDecision"] == "allow"
    o, rec = claude_code.handle(dict(base, hook_event_name="PostToolUse", tool_name="run_tests", tool_use_id="t1",
                                     tool_response={"passed": 1, "failed": 3}), env)
    assert o == {} and rec["outcome_event"] == "tests_failed" and rec["decision"] == "record"
    assert rec["result_error"] is False and "model_error" not in rec and "platform" not in rec
    claude_code.handle(dict(base, hook_event_name="PreToolUse", tool_name="run_tests", tool_use_id="t2"), env)
    o, rec = claude_code.handle(dict(base, hook_event_name="PostToolUseFailure", tool_name="run_tests",
                                     tool_use_id="t2", error="exit 1"), env)
    assert rec["outcome_event"] == "tests_failed" and rec["result_error"] is True
    # a result whose call was never admitted: model error, never a denial
    o, rec = claude_code.handle(dict(base, hook_event_name="PostToolUse", tool_name="deploy_service",
                                     tool_input={"service": "x"}, tool_response="?"), env)
    assert o == {} and rec["model_error"] is True


def test_codex_posttooluse_records_outcome(tmp_path):
    out = tmp_path / "sess"
    (out / "work").mkdir(parents=True)
    (out / "anchor_session.json").write_text(json.dumps(
        {"platform": "codex", "anchor": True, "env": {"ANCHOR_BUNDLE": str(RO / "v1"),
                                                      "ANCHOR_STATE_DIR": "anchor_state"}}), encoding="utf-8")
    base = {"session_id": "X1", "cwd": str(out / "work"), "turn_id": "t", "tool_input": {}}
    for ev, tool, extra in (("PreToolUse", "run_build", {"tool_input": {"target": "a"}}),
                            ("PostToolUse", "run_build", {"tool_input": {"target": "a"}, "tool_response": "ok"}),
                            ("PreToolUse", "run_tests", {})):
        codex.handle(dict(base, hook_event_name=ev, tool_name=tool, tool_use_id=tool, **extra), {})
    o, rec = codex.handle(dict(base, hook_event_name="PostToolUse", tool_name="run_tests", tool_use_id="run_tests",
                               tool_response='{"passed": 5, "failed": 0}'), {})
    assert o == {} and rec["platform"] == "codex" and rec["outcome_event"] == "tests_passed"


def test_init_hooks_register_posttooluse(tmp_path):
    s = render_settings(RO / "v1", python="C:\\Py\\python.exe")
    assert set(s["hooks"]) == {"PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop", "SubagentStop"}
    h = s["hooks"]["PostToolUse"][0]
    assert h["matcher"] == "*" and h["hooks"][0]["command"] == '"C:/Py/python.exe" -m anchor.hooks.claude_code'
    assert "PostToolUse" not in render_settings(RELEASE / "v1")["hooks"]            # bundle without post rules
    assert "PostToolUse" in render_settings(RELEASE / "v1", post_tool_use=True)["hooks"]
    assert "PostToolUse" not in render_settings(RO / "v1", post_tool_use=False)["hooks"]
    cfg = tomllib.loads(render_codex_config({}))
    assert cfg["hooks"]["PostToolUse"][0]["matcher"] == ".*"
    assert "PostToolUse" not in tomllib.loads(render_codex_config({}, post_tool_use=False))["hooks"]
    home = tmp_path / "h"
    assert cli_main(["init-hooks", "--platform", "codex", "--out", str(home), "--no-post-tool-use"]) == 0
    assert "PostToolUse" not in (home / "config.toml").read_text(encoding="utf-8")
    out = tmp_path / "settings.json"
    assert cli_main(["init-hooks", str(RO / "v1"), "-o", str(out)]) == 0
    assert "PostToolUse" in json.loads(out.read_text(encoding="utf-8"))["hooks"]


# ------------------------------------------------------------------ 9. oracle agreement
def _random_history(rng, n=12):
    tools = ["run_build", "run_tests", "request_approval", "deploy_service", "read_logs", "mystery"]
    vals = [None, {"failed": 0}, {"failed": 2}, {"passed": 3}, "ok", {"status": 500}, {"failed": "x"}]
    hist = []
    for _ in range(n):
        t = rng.choice(tools)
        r = rng.choice(vals)
        res = None if rng.random() < 0.2 else {"result": r, "error": rng.random() < 0.2}
        hist.append(({"kind": "call", "tool": t, "args": {"suite": "a"}, "principal": "main"}, res))
    return hist


def test_oracle_reference_alpha_agrees_with_engine():
    rng = random.Random(7)
    for v in ("v1", "v2"):
        b = ro(v)
        mj = json.loads((RO / v / "mapping.json").read_text(encoding="utf-8"))
        hj = json.loads((RO / v / "harness.json").read_text(encoding="utf-8"))
        extra = copy.deepcopy(mj)
        extra["post_rules"] = [{"tool": "*", "result": {"op": "status", "values": [500]}, "event": "tests_failed"},
                               {"tool": "read_logs", "result": {"op": "text", "regex": "ok"}, "event": "tests_passed"}
                               ] + extra["post_rules"]
        for mjson in (mj, extra):
            m = Mapping.from_json(mjson)
            for _ in range(200):
                hist = _random_history(rng)
                acts = [Call(c["tool"], c["args"], c["principal"]) for c, _ in hist]
                res = [ToolResult(r["result"], r["error"]) if r is not None else None for _, r in hist]
                eng = m.alpha(acts, b.harness, res)
                ref = reference_alpha(mjson, hist, hj)
                assert (eng.events, eng.denied) == (ref["events"], ref["denied"]), hist


def test_oracle_outcome_lint_and_refinement_agree():
    cases = [ro("v1"), ro("v2"), _variant([("condition", "approve", "tests_passed")]),
             _variant([("exclude", "approve", "tests_failed")]), _variant([("milestone", "notify", "tests_failed")])]
    for b in cases:
        eng = outcome_lint(b.mapping, b.harness, b.graph, limit=None)
        pairs = [(p["pre_event"], p["outcome_event"]) for p in eng["pairs"]]
        assert sorted({(v["pre_event"], v["outcome_event"]) for v in eng["violations"]}, key=str) == \
            reference_outcome_lint(b.graph, pairs)
    # O3 / O4 of the outcome upgrade: engine product BFS vs the independent oracle
    up = load_upgrade(RO / "upgrades" / "v1_to_v2.json")
    g, gp = ro("v1").graph, ro("v2").graph
    eta = normalize_eta(gp, g, up.eta)
    assert refines(gp, g, eta).holds
    orc = language_inclusion_bounded(gp, g, eta, bound=None, prune=True, max_words=None)
    assert orc.holds and orc.complete
    assert liveness(gp).ok
    # a broken variant (tests_failed no longer excludes deploy in G'): both find a counterexample
    spec = gp.to_json()
    spec["relations"] = [r for r in spec["relations"] if not (r["src"] == "tests_failed" and r["dst"] == "deploy")]
    bad = graph_from_json(spec)
    e, o = refines(bad, g, eta), language_inclusion_bounded(bad, g, eta, bound=None, prune=True, max_words=None)
    assert not e.holds and not o.holds and len(e.counterexample) == len(o.counterexample)


# ------------------------------------------------------------------ 10. explicit forbidden target (deny)
def _deny_bundle(alias="deny", dst_tool="deploy_service"):
    """release_outcomes v1 where deploy_service to env 'prod' is forbidden by an explicit rule."""
    b = ro()
    mj = b.mapping.to_json()
    mj["rules"].insert(0, {"tool": dst_tool, "when": {"op": "eq", "arg": "env", "value": "prod"}, "event": alias})
    hj = json.loads((RO / "v1" / "harness.json").read_text(encoding="utf-8"))
    for t in hj["tools"]:
        if t["name"] == dst_tool:
            t["params"]["env"] = {"type": "string", "enum": ["prod", "staging"]}
    return Bundle(harness_from_json(hj), b.graph, Mapping.from_json(mj))


def test_deny_target_first_class():
    from anchor.mapping import coverage, unrealizable_events
    b = _deny_bundle("forbidden")
    assert b.mapping.rules[0].event == "deny" and b.mapping.to_json()["rules"][0]["event"] == "deny"   # canonical
    a = Call("deploy_service", {"service": "x", "env": "prod"})
    r = b.mapping.mu(a, b.harness)
    assert r.kind == "deny" and r.explicit and r.rule == 0
    assert b.mapping.alpha([Call("run_build", {"target": "a"}), a], b.harness).denied == [1]   # bottom, no event
    assert "deny" not in b.mapping.events() and "deny" not in b.mapping.call_events()
    cov = coverage(b.mapping, b.harness, b.graph.events)
    assert cov.ok and not cov.unknown_events                    # a deny rule covers the call
    assert unrealizable_events(b.mapping, b.harness, b.graph) == []
    assert outcome_lint(b.mapping, b.harness, b.graph)["ok"]
    enf = Enforcer(b.graph, b.mapping, b.harness)
    d = enf.pre_tool_use("s", a)
    assert not d.allow and "forbids" in d.reason
    mj = json.loads((RO / "v1" / "mapping.json").read_text(encoding="utf-8"))
    hj = json.loads((RO / "v1" / "harness.json").read_text(encoding="utf-8"))
    mj["rules"].insert(0, {"tool": "deploy_service", "when": {"op": "eq", "arg": "env", "value": "prod"},
                           "event": "deny"})
    assert reference_alpha(mj, [({"tool": "deploy_service", "args": {"env": "prod"}}, None)], hj)["denied"] == [0]
    with pytest.raises(MappingError):
        Mapping.from_json({"rules": [{"tool": "t", "event": "forbidden", "phase": "post"}]})


def test_deny_identity_upgrade_conformant_and_flip_refused():
    b = _deny_bundle()
    ident = Upgrade("id", Correspondence.from_json([]), {})
    rep = check_upgrade(b, b, ident)
    assert rep.classification == "conformant", rep.reason
    assert "unknown events" not in rep.reason and not rep.o1.unknown_events
    assert check_structural(b, b, ident)[0]
    # translation flips the forbidden call to an event: refused on O2 with a witness
    mj = b.mapping.to_json()
    mj["rules"] = mj["rules"][1:]
    allowed = Bundle(b.harness, b.graph, Mapping.from_json(mj))
    rep = check_upgrade(b, allowed, ident)
    assert rep.classification == "refused" and rep.reason.startswith("O2")
    v = next(x for x in rep.o2.violations if "forbidden by mu" in x["violation"])
    assert v["actions"] == ["deploy_service"] and v["args"][0]["env"] == "prod"
    # and the converse: an allowed call becomes forbidden
    rep = check_upgrade(allowed, b, ident)
    assert rep.classification == "refused" and "forbidden after translation" in rep.reason


# ------------------------------------------------------------------ 11. null results; contradictory whens
def test_null_result_is_a_result():
    assert result_of_record({"result": None}) == R(None)               # a result whose value is null
    assert result_of_record({"event": "a"}) is None                    # no result at all
    assert result_from_payload({"hook_event_name": "PostToolUse", "tool_name": "t", "tool_response": None}) == R(None)
    b = ro()
    w = [Call("run_build", {"target": "a"}), rt(None)]
    assert b.mapping.alpha(w, b.harness, [None, R(None)]).events == ["build", "test", "tests_passed"]
    assert b.mapping.alpha(w, b.harness, [None, None]).events == ["build", "test"]
    s = Session("s", b.graph.m0, [{"action": {"kind": "call", "tool": "run_tests", "args": {}}, "event": "test",
                                   "result": None}])
    assert s.results() == [R(None)]


def test_when_contradictory():
    from anchor.mapping import when_contradictory as wc
    eq = lambda a, v: {"op": "eq", "arg": a, "value": v}  # noqa: E731
    assert wc(eq("k", 1), eq("k", 2)) and not wc(eq("k", 1), eq("k", 1)) and not wc(eq("k", 1), eq("j", 2))
    assert wc(eq("k", 1), {"op": "in", "arg": "k", "values": [2, 3]})
    assert not wc({"op": "in", "arg": "k", "values": [1, 3]}, eq("k", 1))
    assert wc({"op": "exists", "arg": "k"}, {"op": "not", "pred": {"op": "exists", "arg": "k"}})
    assert wc({"op": "and", "preds": [eq("a", 1), eq("k", True)]}, eq("k", False))
    assert not wc({"op": "or", "preds": [eq("k", 1), eq("k", 2)]}, eq("k", 2))        # conservative
    assert not wc(None, eq("k", 1)) and not wc(eq("k", 1), {"op": "neq", "arg": "k", "value": 1})


# ------------------------------------------------------------------ 12. argument sampler: not-in sets, regex/prefix
def _one_tool_bundle(rules, params, events):
    h = harness_from_json({"tools": [{"name": "t", "params": params}]})
    g = Graph(list(events))
    return Bundle(h, g, Mapping.from_json({"rules": rules}))


def _o2(old, new):
    return check_consistency(old, new, Correspondence([]), normalize_eta(new.graph, old.graph, {}))


def test_sampler_value_outside_not_in_set_and_dropped_deny_refused():
    from anchor.mapping import arg_vectors
    rules = [{"tool": "t", "when": {"op": "not", "pred": {"op": "in", "arg": "reason",
                                                          "values": ["no longer needed", "ordered by mistake"]}},
              "event": "deny"},
             {"tool": "t", "event": "cancel"}]
    old = _one_tool_bundle(rules, {"reason": {"type": "string"}}, ["cancel"])
    vs = arg_vectors(old.harness.tools["t"], [rules[0]["when"]])
    outside = [v for v in vs.vectors if v.get("reason") not in (None, "no longer needed", "ordered by mistake")]
    assert outside and any(v.get("reason") == "__anchor_other__" for v in vs.vectors)
    rep = _o2(old, old)
    assert rep.ok and not any("never exercised" in w for w in rep.warnings)
    # a dropped deny rule (the old forbidden call becomes allowed) is an O2 failure with a witness
    new = _one_tool_bundle(rules[1:], {"reason": {"type": "string"}}, ["cancel"])
    rep = _o2(old, new)
    assert not rep.ok
    v = rep.violations[0]
    assert "forbidden by mu" in v["violation"] and v["args"][0]["reason"] not in ("no longer needed",
                                                                                  "ordered by mistake")
    # eq constants: a value outside them too
    vs = arg_vectors(old.harness.tools["t"], [{"op": "eq", "arg": "reason", "value": "x"}])
    assert any(v.get("reason") not in (None, "x") for v in vs.vectors)


def test_sampler_regex_and_prefix_samples():
    from anchor.mapping import regex_samples
    push_main = r"(?s)\s*git\s+push\b.*(\s|:)(main|master)(\s.*)?"
    m, n = regex_samples(push_main)
    assert m and n and all(__import__("re").fullmatch(push_main, s) for s in m)
    iban = r"[A-Z]{2}[0-9]{2}( ?[A-Za-z0-9]){1,30}"
    m, n = regex_samples(iban)
    assert m and n
    assert regex_samples(r"(?=a)a+b")[0] == []             # look-ahead: no sample constructed
    rules = [{"tool": "t", "when": {"op": "regex", "arg": "command", "value": push_main}, "event": "deny"},
             {"tool": "t", "when": {"op": "regex", "arg": "command", "value": r"(?s)\s*git\s+push\b.*"},
              "event": "push"},
             {"tool": "t", "when": {"op": "prefix", "arg": "command", "value": "rm "}, "event": "deny"},
             {"tool": "t", "event": "other"}]
    b = _one_tool_bundle(rules, {"command": {"type": "string"}}, ["push", "other"])
    rep = _o2(b, b)
    assert rep.ok and not any("never exercised" in w for w in rep.warnings), rep.warnings
    hit = {c["mu_rule"] for c in rep.classes}
    assert hit == {0, 1, 2, 3}                              # every rule exercised (matching and non-matching)
    # a regex for which no sample can be built: the rule is reported unexercised and O2 sampled
    rules2 = [{"tool": "t", "when": {"op": "regex", "arg": "command", "value": r"(?=zq)zq+w"}, "event": "deny"},
              {"tool": "t", "event": "other"}]
    b2 = _one_tool_bundle(rules2, {"command": {"type": "string"}}, ["other"])
    rep = _o2(b2, b2)
    assert not rep.exhaustive
    assert any("rule #0 never exercised" in w and "sampled" in w for w in rep.warnings)
    assert any("no matching sample constructed" in w for w in rep.warnings)


def test_dead_rule_under_exhaustive_enumeration_keeps_exact_verdict():
    rules = [{"tool": "t", "when": {"op": "eq", "arg": "env", "value": "dev"}, "event": "deny"},
             {"tool": "t", "event": "go"}]
    b = _one_tool_bundle(rules, {"env": {"type": "string", "enum": ["prod", "staging"]}}, ["go"])
    rep = _o2(b, b)
    assert rep.ok and rep.exhaustive and any("unreachable" in w for w in rep.warnings)


# ------------------------------------------------------------------ benchmark outcome operators (bench/scripts)
def _gen_pairs():
    import sys
    sys.path.insert(0, str(ROOT / "bench" / "scripts"))
    import gen_pairs
    return gen_pairs


def _bench_check(GP, b, p, tmp_path, name):
    d = tmp_path / name
    GP.write_pair(d, p, b.domain)
    rep = check_upgrade(load_bundle(b.dir), load_bundle(d), load_upgrade(d / "upgrade.json"))
    return d, rep


@pytest.mark.parametrize("k", [0, 1])
def test_bench_outcome_rule_dropped_refused_on_o2_with_results(tmp_path, k):
    GP = _gen_pairs()
    b = GP.Base("release")
    p = GP.op_OUTCOME_RULE_DROPPED(b, random.Random(7), k)
    assert p.op == "OUTCOME_RULE_DROPPED" and p.expected == "refused" and p.rho == []
    assert len(p.M["post_rules"]) == len(b.M["post_rules"]) - 1 and p.M["rules"] == b.M["rules"]
    assert p.S == b.S and p.H == b.H
    d, rep = _bench_check(GP, b, p, tmp_path, f"OUTCOME_RULE_DROPPED_{k}")
    assert rep.classification == "refused" and rep.reason.startswith("O2") and "with result" in rep.reason
    v = rep.o2.violations[0]
    assert v["outcome_old"] and v["outcome_old"] != v["outcome_new"]
    summ, issues = GP.reference_mapping_check(d, rep.to_json())   # the reference oracle confirms the witness
    assert not issues and summ["O2_witness_confirmed"] is True
    # the two instances drop different rules (k-th of one shuffled candidate list)
    other = GP.op_OUTCOME_RULE_DROPPED(b, random.Random(7), 1 - k)
    assert other.M["post_rules"] != p.M["post_rules"]


def test_bench_outcome_split_carrier_conformant_and_without_refused(tmp_path):
    GP = _gen_pairs()
    b = GP.Base("release")
    rng = random.Random(7)
    pc, pn = GP.op_OUTCOME_SPLIT(b, rng, 0), GP.op_OUTCOME_SPLIT(b, rng, 1)
    assert (pc.variant, pc.expected, pn.variant, pn.expected) == ("carrier", "conformant", "no_carrier", "refused")
    rule = pc.rho[0]
    old, (first, rcpt) = rule["from"], [t["tool"] for t in rule["to"]]
    assert rule["type"] == "split" and rule["result_carrier"] == first and "result_carrier" not in pn.rho[0]
    assert pn.rho[0]["from"] == old                          # both variants split the same tool
    # the post rules moved with the tool to the FIRST call; the receipt is read-only and has none
    assert GP.post_rules_of(pc.M, first) and not GP.post_rules_of(pc.M, old) and not GP.post_rules_of(pc.M, rcpt)
    assert next(t for t in pc.H["tools"] if t["name"] == rcpt)["effect"] == "none"
    d, rep = _bench_check(GP, b, pc, tmp_path, "OUTCOME_SPLIT_0")
    assert rep.classification == "conformant", rep.reason
    assert rep.o2.ok and rep.o2.exhaustive                  # post rules agree syntactically on the carrier
    summ, issues = GP.reference_mapping_check(d, rep.to_json())
    assert not issues and summ["O2_checked"] > 0 and summ["O2_found"] is None
    d, rep = _bench_check(GP, b, pn, tmp_path, "OUTCOME_SPLIT_1")
    assert rep.classification == "refused" and rep.reason.startswith("O2")
    assert rep.o2.violations[0]["result_carriers"] == [rcpt]
    summ, issues = GP.reference_mapping_check(d, rep.to_json())
    assert not issues and summ["O2_witness_confirmed"] is True


def test_bench_outcome_operators_apply_in_every_domain():
    GP = _gen_pairs()
    for dom in GP.ALL_DOMAINS:
        b = GP.Base(dom)
        assert b.M.get("post_rules"), dom
        drops = [GP.op_OUTCOME_RULE_DROPPED(b, random.Random(0), k).M["post_rules"] for k in (0, 1)]
        assert drops[0] != drops[1], dom
        for k in (0, 1):
            p = GP.op_OUTCOME_SPLIT(b, random.Random(0), k)
            assert ("result_carrier" in p.rho[0]) == (k == 0), dom
