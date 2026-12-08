import pytest

from anchor.harness import Call, End, Spawn, StopAgent, harness_from_json
from anchor.mapping import Mapping, MappingError, arg_vectors, coverage, eval_pred, validate_pred

H = harness_from_json({
    "tools": [
        {"name": "pay", "effect": "write", "params": {"amount": {"type": "number"}, "currency": {"type": "string", "enum": ["EUR", "USD"]}},
         "required": ["amount", "currency"]},
        {"name": "mcp__git__push", "effect": "write", "params": {"force": {"type": "boolean"}, "branch": {"type": "string"}}},
        {"name": "read", "effect": "none", "params": {"path": {"type": "string"}}},
        {"name": "mail", "effect": "external", "params": {"to": {"type": "string"}}},
    ],
    "subagents": [{"name": "payer", "tools": ["pay"]}],
})


@pytest.mark.parametrize("pred,args,expected", [
    ({"op": "eq", "arg": "x", "value": 1}, {"x": 1}, True),
    ({"op": "eq", "arg": "x", "value": 1}, {"x": True}, False),   # bool is not a number
    ({"op": "eq", "arg": "x", "value": 1}, {}, False),
    ({"op": "neq", "arg": "x", "value": 1}, {"x": 2}, True),
    ({"op": "neq", "arg": "x", "value": 1}, {}, False),
    ({"op": "lt", "arg": "x", "value": 10}, {"x": 9.5}, True),
    ({"op": "lt", "arg": "x", "value": 10}, {"x": "9"}, False),  # ill-typed -> false, no exception
    ({"op": "le", "arg": "x", "value": 10}, {"x": 10}, True),
    ({"op": "gt", "arg": "x", "value": 10}, {"x": 10}, False),
    ({"op": "ge", "arg": "x", "value": 10}, {"x": 10}, True),
    ({"op": "in", "arg": "c", "values": ["EUR", "USD"]}, {"c": "EUR"}, True),
    ({"op": "in", "arg": "c", "values": ["EUR"]}, {"c": "GBP"}, False),
    ({"op": "prefix", "arg": "p", "value": "/etc"}, {"p": "/etc/passwd"}, True),
    ({"op": "prefix", "arg": "p", "value": "/etc"}, {"p": 3}, False),
    ({"op": "regex", "arg": "b", "value": "release/.*"}, {"b": "release/1.2"}, True),
    ({"op": "regex", "arg": "b", "value": "release/.*"}, {"b": "x-release/1"}, False),
    ({"op": "exists", "arg": "a.b"}, {"a": {"b": None}}, True),
    ({"op": "exists", "arg": "a.b"}, {"a": {}}, False),
    ({"op": "eq", "arg": "a.b", "value": 2}, {"a": {"b": 2}}, True),
    ({"op": "and", "preds": [{"op": "gt", "arg": "x", "value": 0}, {"op": "lt", "arg": "x", "value": 5}]}, {"x": 3}, True),
    ({"op": "and", "preds": [{"op": "gt", "arg": "x", "value": 0}, {"op": "lt", "arg": "x", "value": 5}]}, {"x": 7}, False),
    ({"op": "or", "preds": [{"op": "eq", "arg": "x", "value": 0}, {"op": "eq", "arg": "x", "value": 5}]}, {"x": 5}, True),
    ({"op": "not", "pred": {"op": "exists", "arg": "x"}}, {}, True),
    (True, {}, True),
    (False, {}, False),
])
def test_predicates(pred, args, expected):
    validate_pred(pred)
    assert eval_pred(pred, args) is expected


@pytest.mark.parametrize("bad", [{"op": "zz"}, {"op": "eq", "arg": "x"}, {"op": "and"}, {"op": "in", "arg": "x"},
                                 {"op": "regex", "arg": "x", "value": "("}, "str"])
def test_validate_rejects(bad):
    with pytest.raises(MappingError):
        validate_pred(bad)


def M(rules):
    return Mapping.from_json({"rules": rules})


def test_first_match_wins_and_globs():
    m = M([{"tool": "pay", "when": {"op": "gt", "arg": "amount", "value": 1000}, "event": "big_pay"},
           {"tool": "pay", "event": "pay"},
           {"tool": "mcp__git__*", "when": {"op": "eq", "arg": "force", "value": True}, "event": "force_push"},
           {"tool": "mcp__git__*", "event": "push"}])
    assert m.mu(Call("pay", {"amount": 5000, "currency": "EUR"}), H).event == "big_pay"
    assert m.mu(Call("pay", {"amount": 5, "currency": "EUR"}), H).event == "pay"
    assert m.mu(Call("mcp__git__push", {"force": True}), H).event == "force_push"
    r = m.mu(Call("mcp__git__push", {}), H)
    assert r.event == "push" and r.rule == 3


def test_principal_patterns():
    m = M([{"tool": "pay", "principal": "payer", "event": "sub_pay"}, {"tool": "pay", "principal": "main", "event": "pay"}])
    assert m.mu(Call("pay", {}, "payer"), H).event == "sub_pay"
    assert m.mu(Call("pay", {}, "main"), H).event == "pay"
    assert m.mu(Call("pay", {}, "other"), H).kind == "deny"


def test_fail_closed_and_tau_defaults():
    m = M([{"tool": "pay", "event": "pay"}])
    assert m.mu(Call("mail", {}), H).kind == "deny"
    assert m.mu(Call("read", {}), H).kind == "tau"
    assert m.mu(Call("unknown_tool", {}), H).kind == "deny"
    assert m.mu(Call("unknown_tool", {}), None).kind == "deny"
    H2 = harness_from_json({"tools": [], "unknown_tools": "tau"})
    assert m.mu(Call("unknown_tool", {}), H2).kind == "tau"
    m2 = M([{"tool": "read", "event": "tau"}, {"tool": "*", "event": "any"}])
    assert m2.mu(Call("read", {}), H).kind == "tau"


def test_lifecycle_and_end():
    m = M([{"tool": "spawn:payer", "event": "start_payer"}])
    assert m.mu(Spawn("payer"), H).event == "start_payer"
    assert m.mu(Spawn("other"), H).kind == "tau"
    assert m.mu(StopAgent("payer"), H).kind == "tau"
    assert m.mu(End(), H).kind == "end"


def test_alpha_removes_tau():
    m = M([{"tool": "pay", "event": "pay"}, {"tool": "mail", "event": "mail"}])
    w = [Call("read", {}), Call("pay", {}), Call("read", {}), Call("mail", {}), Call("zzz", {})]
    a = m.alpha(w, H)
    assert a.events == ["pay", "mail"] and a.positions == [1, 3] and a.denied == [4] and not a.ok


def test_rule_validation():
    with pytest.raises(MappingError):
        Mapping.from_json({"rules": [{"tool": "x"}]})
    with pytest.raises(MappingError):
        Mapping.from_json({"rules": [{"tool": "x", "event": "e", "when": {"op": "nope"}}]})


def test_coverage_exhaustive_enum_bool():
    m = M([{"tool": "pay", "when": {"op": "eq", "arg": "currency", "value": "EUR"}, "event": "pay"},
           {"tool": "pay", "when": {"op": "eq", "arg": "currency", "value": "USD"}, "event": "pay"},
           {"tool": "mcp__git__push", "when": {"op": "eq", "arg": "force", "value": True}, "event": "fp"},
           {"tool": "mcp__git__push", "when": {"op": "eq", "arg": "force", "value": False}, "event": "p"},
           {"tool": "mail", "event": "mail"}])
    rep = coverage(m, H, ["pay", "fp", "p", "mail"])
    # force is optional -> the absent case is uncovered
    assert not rep.ok and rep.exhaustive
    bad = [t for t in rep.tools if not t.covered]
    assert [t.tool for t in bad] == ["mcp__git__push"] and bad[0].witness == {}
    m.rules.insert(4, Mapping.from_json([{"tool": "mcp__git__push", "event": "p"}]).rules[0])
    rep2 = coverage(m, H, ["pay", "fp", "p", "mail"])
    assert rep2.ok and rep2.exhaustive
    assert {(t.tool, t.principal) for t in rep2.tools} >= {("pay", "main"), ("pay", "payer#1"), ("pay", "payer#2")}


def test_coverage_detects_tau_on_effectful_and_unknown_event():
    m = M([{"tool": "pay", "event": "pay"}, {"tool": "mcp__git__push", "event": "tau"}, {"tool": "mail", "event": "ghost"}])
    rep = coverage(m, H, ["pay"])
    assert not rep.ok
    assert rep.unknown_events == ["ghost"]
    unc = {t.tool for t in rep.tools if not t.covered}
    assert unc == {"mcp__git__push", "mail"}


def test_coverage_sampled_numeric_warns():
    m = M([{"tool": "pay", "when": {"op": "le", "arg": "amount", "value": 100}, "event": "pay"},
           {"tool": "pay", "when": {"op": "gt", "arg": "amount", "value": 100.5}, "event": "pay"},
           {"tool": "mcp__git__push", "event": "p"}, {"tool": "mail", "event": "m"}])
    rep = coverage(m, H, ["pay", "p", "m"])
    assert not rep.exhaustive and rep.warnings
    assert not rep.ok      # gap (100, 100.5] found via boundary value 100 + 0.5
    w = [t for t in rep.tools if not t.covered][0].witness
    assert 100 < w["amount"] <= 100.5


def test_coverage_principal_restriction():
    m = M([{"tool": "pay", "principal": "main", "event": "pay"}, {"tool": "mcp__git__push", "event": "p"},
           {"tool": "mail", "event": "m"}])
    rep = coverage(m, H, ["pay", "p", "m"])
    assert not rep.ok
    assert [(t.tool, t.principal) for t in rep.tools if not t.covered] == [("pay", "payer#1"), ("pay", "payer#2")]


def test_arg_vectors_unobserved_params_single_value():
    vs = arg_vectors(H.tools["mcp__git__push"], [])
    assert vs.exhaustive
    assert len(vs.vectors) == 3     # force in {True, False, absent} x branch absent
