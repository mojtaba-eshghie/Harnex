import pytest

from anchor.harness import (Call, Correspondence, End, Spawn, StopAgent, action_from_json, action_to_json,
                            harness_from_json, load_harness)


def rho(rules):
    return Correspondence.from_json(rules)


def test_action_json_roundtrip():
    for a in [Call("t", {"x": 1}, "sub"), Spawn("sub"), StopAgent("sub"), End()]:
        assert action_from_json(action_to_json(a)) == a
    with pytest.raises(ValueError):
        action_from_json({"kind": "zzz"})


def test_harness_loading_variants(release_dir):
    h = load_harness(release_dir / "v1" / "harness.json")
    assert "deploy_service" in h.tools and not h.tools["read_logs"].effectful
    assert h.principals_for("request_approval") == ["main", "reviewer"]
    assert h.principals_for("deploy_service") == ["main"]
    h2 = harness_from_json({"tools": {"x": {"input_schema": {"properties": {"a": {"type": "string"}}, "required": ["a"]}}}})
    assert h2.tools["x"].required == ["a"] and h2.tools["x"].effectful


def test_rename_with_projection():
    r = rho([{"type": "rename", "from": "deploy_service", "to": {"tool": "release", "args": {"service": "$service", "env": "prod"}}}])
    out, k = r.translate_action(Call("deploy_service", {"service": "api", "extra": 1}))
    assert out == [Call("release", {"service": "api", "env": "prod"})] and k == 0


def test_rename_default_copies_args_and_keep():
    r = rho([{"type": "rename", "from": "a", "to": "b"},
             {"type": "rename", "from": "c", "to": {"tool": "d", "keep": True, "args": {"z": "$$lit"}}}])
    assert r.translate_action(Call("a", {"x": 1}))[0] == [Call("b", {"x": 1})]
    assert r.translate_action(Call("c", {"x": 1}))[0] == [Call("d", {"x": 1, "z": "$lit"})]


def test_missing_template_arg_omitted():
    r = rho([{"type": "rename", "from": "a", "to": {"tool": "b", "args": {"y": "$nope", "n": "$o.p"}}}])
    assert r.translate_action(Call("a", {"o": {"p": 3}}))[0] == [Call("b", {"n": 3})]


def test_split():
    r = rho([{"type": "split", "from": "run_tests", "to": [{"tool": "unit_tests", "args": {"suite": "$suite"}},
                                                           {"tool": "integration_tests", "args": {"suite": "$suite"}}]}])
    tr = r.translate([Call("build", {}), Call("run_tests", {"suite": "all"}, "sub")])
    assert tr.actions == [Call("build", {}), Call("unit_tests", {"suite": "all"}, "sub"),
                          Call("integration_tests", {"suite": "all"}, "sub")]
    assert [(s.start, s.end, s.rule) for s in tr.segments] == [(0, 1, None), (1, 2, 0)]


def test_conditional_rules_first_match():
    r = rho([{"type": "rename", "from": "pay", "when": {"op": "gt", "arg": "amount", "value": 100}, "to": "pay_large"},
             {"type": "rename", "from": "pay", "to": "pay_small"}])
    assert r.translate_action(Call("pay", {"amount": 500}))[0][0].tool == "pay_large"
    assert r.translate_action(Call("pay", {"amount": 5}))[0][0].tool == "pay_small"


def test_merge_contiguous():
    r = rho([{"type": "merge", "from": ["checkout", "pay"],
              "to": {"tool": "buy", "args": {"cart": "$0.cart", "card": "$1.card"}}}])
    w = [Call("checkout", {"cart": 7}), Call("pay", {"card": "x"}), Call("pay", {"card": "y"})]
    tr = r.translate(w)
    assert tr.actions == [Call("buy", {"cart": 7, "card": "x"}), Call("pay", {"card": "y"})]
    assert tr.segments[0].start == 0 and tr.segments[0].end == 2
    # non-contiguous: no merge
    tr2 = r.translate([Call("checkout", {"cart": 7}), Call("read", {}), Call("pay", {"card": "x"})])
    assert [a.tool for a in tr2.actions] == ["checkout", "read", "pay"]
    # different principals: no merge
    tr3 = r.translate([Call("checkout", {}, "a"), Call("pay", {}, "b")])
    assert [a.tool for a in tr3.actions] == ["checkout", "pay"]


def test_merge_default_args_union():
    r = rho([{"type": "merge", "from": ["a", "b"], "to": "ab"}])
    assert r.translate([Call("a", {"x": 1}), Call("b", {"y": 2})]).actions == [Call("ab", {"x": 1, "y": 2})]


def test_drop_and_agent_rename():
    r = rho([{"type": "drop", "from": "noop"}, {"type": "rename_agent", "from": "old", "to": "new"}])
    tr = r.translate([Call("noop", {}), Spawn("old"), Call("t", {}, "old"), StopAgent("old"), End()])
    assert tr.actions == [Spawn("new"), Call("t", {}, "new"), StopAgent("new"), End()]


def test_translation_issues_against_new_harness(release_dir):
    h2 = load_harness(release_dir / "v2" / "harness.json")
    r = rho([])
    tr = r.translate([Call("deploy_service", {"service": "x"}), Spawn("ghost")], h2)
    assert not tr.ok and len(tr.issues) == 2


def test_rho_rule_validation():
    with pytest.raises(ValueError):
        rho([{"type": "rename", "from": "a", "to": ["b", "c"]}])
    with pytest.raises(ValueError):
        rho([{"type": "teleport", "from": "a", "to": "b"}])
    r = rho([{"type": "split", "from": "a", "to": ["b", "c"]}, {"type": "merge", "from": ["x", "y"], "to": "z"}])
    assert rho(r.to_json()).to_json() == r.to_json()


# ------------------------------------------------- CONSOLIDATE: discriminating-argument templates
def test_consolidate_template_constants_renames_passthrough():
    r = rho([{"kind": "rename", "from": "get_pr_diff", "to": "pull_request_read",
              "args": {"method": "get_diff", "pr": "$number", "*": "*"}}])
    out, k = r.translate_action(Call("get_pr_diff", {"number": 7, "repo": "a/b", "page": 2}))
    assert k == 0
    assert out == [Call("pull_request_read", {"method": "get_diff", "pr": 7, "repo": "a/b", "page": 2})]
    # template constants override passed-through keys; without "*" only listed keys survive
    r2 = rho([{"type": "rename", "from": "x", "to": {"tool": "y", "args": {"method": "m", "*": "*"}}},
              {"type": "rename", "from": "z", "to": {"tool": "y", "args": {"method": "m"}}}])
    assert r2.translate_action(Call("x", {"method": "old", "q": 1}))[0] == [Call("y", {"method": "m", "q": 1})]
    assert r2.translate_action(Call("z", {"q": 1}))[0] == [Call("y", {"method": "m"})]


def test_mcp_prefix_stripping():
    h = harness_from_json({"tools": [{"name": "deploy_service"}, {"name": "mcp__other__keep"}], "mcp_server": "rel"})
    assert h.bare_tool_name("mcp__rel__deploy_service") == "deploy_service"
    assert h.bare_tool_name("mcp__other__x") == "mcp__other__x"           # server not listed: exact match
    assert h.bare_tool_name("mcp__other__keep") == "mcp__other__keep"     # exact catalog name wins
    assert h.bare_tool_name("Bash") == "Bash"
    h2 = harness_from_json({"tools": [], "mcp_servers": ["a", "b"]})
    assert h2.bare_tool_name("mcp__b__t") == "t" and h2.bare_tool_name("mcp__c__t") == "mcp__c__t"
    h3 = harness_from_json({"tools": [], "strip_mcp_prefix": True})
    assert h3.bare_tool_name("mcp__c__t") == "t" and h3.bare_tool_name("mcp__c__") == "mcp__c__"
    assert harness_from_json(h2.to_json()).mcp_servers == ["a", "b"]
