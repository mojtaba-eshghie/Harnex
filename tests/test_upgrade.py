import copy
import json

from anchor.harness import Correspondence, harness_from_json
from anchor.mapping import Mapping
from anchor.upgrade import (CONFORMANT, INCOMPARABLE, RELAXATION, REFUSED, Bundle, Upgrade, check_consistency,
                            check_upgrade, check_upgrade_files, load_bundle, load_upgrade)
from conftest import G


def test_release_example_conformant(release_dir):
    rep = check_upgrade_files(None, None, release_dir / "upgrades" / "v1_to_v2.json")
    assert rep.classification == CONFORMANT, rep.to_text()
    assert rep.o1.ok and rep.o1.exhaustive and rep.o2.ok and rep.o3.holds and rep.o4.ok
    s = rep.stats
    assert s["reach_old"] > 0 and s["reach_new"] > 0 and s["product_size"] > 0
    assert json.dumps(rep.to_json())


def test_release_drift_refused_o1(release_dir):
    rep = check_upgrade_files(release_dir / "v1", release_dir / "v2_drift",
                              release_dir / "upgrades" / "v1_to_v2_drift.json")
    assert rep.classification == REFUSED and rep.reason.startswith("O1")
    assert "release" in rep.reason
    assert not rep.o2.ok
    assert "REFUSED" in rep.to_text()


def _bundle(tools, graph, rules):
    return Bundle(harness_from_json({"tools": tools}), graph, Mapping.from_json({"rules": rules}))


T2 = [{"name": "a_tool", "effect": "write"}, {"name": "b_tool", "effect": "write"}]
R2 = [{"tool": "a_tool", "event": "a"}, {"tool": "b_tool", "event": "b"}]


def test_relaxation_and_incomparable():
    old = _bundle(T2, G("ab", ["a ->* b"]), R2)
    relaxed = _bundle(T2, G("ab", []), R2)
    up = Upgrade("u", Correspondence())
    rep = check_upgrade(old, relaxed, up)
    assert rep.classification == RELAXATION and rep.o3.counterexample == ["b"]
    inc = _bundle(T2, G("ab", ["b ->* a"]), R2)
    rep2 = check_upgrade(old, inc, up)
    assert rep2.classification == INCOMPARABLE
    tight = _bundle(T2, G("ab", ["a ->* b", "a *-> b"]), R2)
    assert check_upgrade(old, tight, up).classification == CONFORMANT


def test_o2_violation_wrong_correspondence():
    old = _bundle(T2, G("ab", []), R2)
    new_tools = [{"name": "x", "effect": "write"}, {"name": "y", "effect": "write"}]
    new = _bundle(new_tools, G("ab", []), [{"tool": "x", "event": "a"}, {"tool": "y", "event": "b"}])
    good = Upgrade("u", Correspondence.from_json([{"type": "rename", "from": "a_tool", "to": "x"},
                                                  {"type": "rename", "from": "b_tool", "to": "y"}]))
    assert check_upgrade(old, new, good).classification == CONFORMANT
    swapped = Upgrade("u", Correspondence.from_json([{"type": "rename", "from": "a_tool", "to": "y"},
                                                     {"type": "rename", "from": "b_tool", "to": "x"}]))
    rep = check_upgrade(old, new, swapped)
    assert rep.classification == REFUSED and rep.reason.startswith("O2")
    assert rep.o2.violations[0]["expected"] == ["a"] and rep.o2.violations[0]["got"] == ["b"]


def test_o2_tau_action_must_stay_tau():
    tools = T2 + [{"name": "peek", "effect": "none"}]
    old = _bundle(tools, G("ab", []), R2)
    new = _bundle(tools, G("abz", []), R2 + [{"tool": "peek", "event": "b"}])
    rep = check_upgrade(old, new, Upgrade("u", Correspondence()))
    assert not rep.o2.ok
    new_fresh = _bundle(tools, G("abz", []), R2 + [{"tool": "peek", "event": "z"}])
    rep2 = check_upgrade(old, new_fresh, Upgrade("u", Correspondence()))
    assert rep2.o2.ok and rep2.classification == CONFORMANT   # fresh event z -> tau under eta


def test_o2_with_argument_predicates():
    old_tools = [{"name": "pay", "effect": "write", "params": {"amount": {"type": "number"}}, "required": ["amount"]}]
    old = _bundle(old_tools, G(["small", "big"], []),
                  [{"tool": "pay", "when": {"op": "le", "arg": "amount", "value": 100}, "event": "small"},
                   {"tool": "pay", "event": "big"}])
    new_tools = [{"name": "transfer", "effect": "write", "params": {"value": {"type": "number"}}, "required": ["value"]}]
    # boundary drift: new mapping uses < instead of <=  -> amount == 100 inconsistent
    new = _bundle(new_tools, G(["small", "big"], []),
                  [{"tool": "transfer", "when": {"op": "lt", "arg": "value", "value": 100}, "event": "small"},
                   {"tool": "transfer", "event": "big"}])
    up = Upgrade("u", Correspondence.from_json([{"type": "rename", "from": "pay",
                                                 "to": {"tool": "transfer", "args": {"value": "$amount"}}}]))
    rep = check_consistency(old, new, up.rho, {"small": "small", "big": "big"})
    assert not rep.ok and not rep.exhaustive
    assert any(v["args"][0].get("amount") == 100 for v in rep.violations)
    assert len(rep.classes) >= 2


def test_o2_split_and_merge():
    old_tools = [{"name": "checkout", "effect": "write"}, {"name": "pay", "effect": "write"}]
    old = _bundle(old_tools, G(["co", "pay"], ["co ->* pay"]), [{"tool": "checkout", "event": "co"},
                                                                 {"tool": "pay", "event": "pay"}])
    new = _bundle([{"name": "buy", "effect": "write"}], G(["co", "pay"], ["co ->* pay"]),
                  [{"tool": "buy", "event": "pay"}])
    up = Upgrade("m", Correspondence.from_json([{"type": "merge", "from": ["checkout", "pay"], "to": "buy"}]))
    rep = check_consistency(old, new, up.rho, {"co": "co", "pay": "pay"})
    assert not rep.ok      # buy maps to pay only, but checkout.pay was co.pay
    new_ok = _bundle([{"name": "buy", "effect": "write"}], G(["co", "pay", "buy"], []),
                     [{"tool": "buy", "event": "buy"}])
    # a merged action cannot be one event mapping to two old events -> still inconsistent;
    # here we just check the warning about lone merge sources is reported
    rep2 = check_consistency(old, new_ok, up.rho, {"buy": "pay", "co": None, "pay": None})
    assert any("merge" in w for w in rep2.warnings)


def test_o4_liveness_refusal():
    old = _bundle(T2, G("ab", []), R2)
    # new: a makes b pending, b blocked forever by its own milestone -> deadlock (also refines: no runs beyond)
    dead = _bundle(T2, G("ab", ["a *-> b", "a ->% a", "b -><> b", "a ->* b"]), R2)
    rep = check_upgrade(old, dead, Upgrade("u", Correspondence()))
    assert not rep.o4.ok
    assert rep.o3.holds
    assert rep.classification == REFUSED and rep.reason.startswith("O4")
    lenient = Upgrade("u", Correspondence(), require_liveness=False)
    rep2 = check_upgrade(old, dead, lenient)
    assert rep2.classification == CONFORMANT


def test_upgrade_json_roundtrip(release_dir, tmp_path):
    up = load_upgrade(release_dir / "upgrades" / "v1_to_v2.json")
    assert up.eta == {"unit": None, "integ": "test"} and up.old_dir and up.new_dir
    d = up.to_json()
    p = tmp_path / "u.json"
    p.write_text(json.dumps(d))
    up2 = load_upgrade(p)
    assert up2.rho.to_json() == up.rho.to_json() and up2.eta == up.eta


def test_breaking_spec_variant(release_dir):
    old = load_bundle(release_dir / "v1")
    new = load_bundle(release_dir / "v2")
    up = load_upgrade(release_dir / "upgrades" / "v1_to_v2.json")
    g = copy.deepcopy(new.graph.to_json())
    g["relations"] = [r for r in g["relations"] if not (r["src"] == "integ" and r["dst"] == "deploy")]
    from anchor.dcr import graph_from_json
    broken = Bundle(new.harness, graph_from_json(g), new.mapping)
    rep = check_upgrade(old, broken, up)
    assert rep.classification == INCOMPARABLE or rep.classification == RELAXATION
    assert not rep.o3.holds and rep.o3.projected[-1] == "deploy"


def _consolidation(method_for_files="get_files"):
    old_tools = [{"name": "get_pr_diff", "params": {"number": {"type": "integer"}, "repo": {"type": "string"}}},
                 {"name": "get_pr_files", "params": {"number": {"type": "integer"}}}]
    old = _bundle(old_tools, G(["diff", "files"], ["files ->* diff"]),
                  [{"tool": "get_pr_diff", "event": "diff"}, {"tool": "get_pr_files", "event": "files"}])
    new_tools = [{"name": "pull_request_read", "params": {
        "method": {"type": "string", "enum": ["get_diff", "get_files"]}, "pr": {"type": "integer"},
        "repo": {"type": "string"}}, "required": ["method"]}]
    new = _bundle(new_tools, G(["diff", "files"], ["files ->* diff"]), [
        {"tool": "pull_request_read", "when": {"op": "eq", "arg": "method", "value": "get_diff"}, "event": "diff"},
        {"tool": "pull_request_read", "when": {"op": "eq", "arg": "method", "value": "get_files"}, "event": "files"}])
    up = Upgrade("consolidate", Correspondence.from_json([
        {"kind": "rename", "from": "get_pr_diff", "to": "pull_request_read",
         "args": {"method": "get_diff", "pr": "$number", "*": "*"}},
        {"kind": "rename", "from": "get_pr_files", "to": "pull_request_read",
         "args": {"method": method_for_files, "pr": "$number", "*": "*"}}]))
    return old, new, up


def test_consolidate_o2_uses_template():
    old, new, up = _consolidation()
    rep = check_upgrade(old, new, up)
    assert rep.classification == CONFORMANT and rep.o1.exhaustive, rep.to_text()
    old, new, bad = _consolidation(method_for_files="get_diff")     # wrong discriminator constant
    rep2 = check_upgrade(old, new, bad)
    assert rep2.classification == REFUSED and rep2.reason.startswith("O2")
    assert rep2.o2.violations[0]["expected"] == ["files"] and rep2.o2.violations[0]["got"] == ["diff"]


def test_consolidate_s2_replay_uses_template():
    from anchor.enforcer import S2, Session, migrate_bundle
    old, new, up = _consolidation()
    log = [{"action": {"kind": "call", "tool": t, "args": {"number": 3, "repo": "o/r"}}, "event": e}
           for t, e in [("get_pr_files", "files"), ("get_pr_diff", "diff")]]
    s = Session("s", old.graph.replay(["files", "diff"]).marking, log)
    r = migrate_bundle(s, old, new, up, S2)
    assert r.status == "migrated" and r.abstract_new == ["files", "diff"]
    assert r.translated[1]["args"] == {"method": "get_diff", "pr": 3, "repo": "o/r"}
