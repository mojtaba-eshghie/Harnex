"""Addendum v0.3: structural fast path (Thm 5), composition (Thm 6), undo, approval pattern, init-hooks."""
import json
import random

from anchor.cli import main as cli_main, render_settings
from anchor.enforcer import S2, Enforcer, migrate_bundle
from anchor.harness import Call, Correspondence, harness_from_json
from anchor.enforcer import Enforcer
from anchor.mapping import Mapping
from anchor.refine import refines
from anchor.upgrade import (CONFORMANT, RELAXATION, REFUSED, Bundle, Upgrade, check_structural, check_upgrade,
                            compose, invert, load_bundle, load_upgrade, structural_graph)
from anchor.enforcer import Session
from conftest import G, random_graph

SYMS = ["->*", "*->", "->+", "->%", "-><>"]


def _extension(rng, allow_fresh_into_old_inex: bool):
    n = rng.randint(2, 4)
    E = [chr(ord("a") + i) for i in range(n)]
    g = random_graph(rng, E, density=rng.choice([0.2, 0.4]))
    fresh = [f"x{i}" for i in range(rng.randint(1, 3))]
    rels = [f"{r.src} {s} {r.dst}" for r in g.relations
            for s in [{"condition": "->*", "response": "*->", "include": "->+", "exclude": "->%",
                       "milestone": "-><>"}[r.type]]]
    allev = E + fresh
    for _ in range(rng.randint(1, 6)):
        src, dst = rng.choice(allev), rng.choice(allev)
        if src in E and dst in E:
            continue
        sym = rng.choice(SYMS)
        if src in fresh and dst in E and sym in ("->+", "->%") and not allow_fresh_into_old_inex:
            sym = rng.choice(["->*", "*->", "-><>"])
        rels.append(f"{src} {sym} {dst}")
    d = g.describe(g.m0)
    excluded = [e for e in E if e not in d["included"]] + [x for x in fresh if rng.random() < 0.3]
    gp = G(allev, rels, excluded, d["pending"], d["executed"])
    return gp, g


def test_structural_implies_refinement_random():
    rng = random.Random(5)
    applied = 0
    for _ in range(320):
        gp, g = _extension(rng, allow_fresh_into_old_inex=False)
        ok, why = structural_graph(gp, g)
        assert ok, why
        assert refines(gp, g).holds, (gp.to_json(), g.to_json())
        applied += 1
    assert applied >= 300


def test_structural_rejects_and_fresh_into_old_exclude_can_break():
    rng = random.Random(11)
    broken = 0
    for _ in range(300):
        gp, g = _extension(rng, allow_fresh_into_old_inex=True)
        ok, _ = structural_graph(gp, g)
        holds = refines(gp, g).holds
        if ok:
            assert holds
        broken += not holds
    assert broken > 0
    # the canonical counterexample: fresh x excludes the pending old obligation b
    g = G("ab", ["a *-> b"])
    gp = G(["a", "b", "x"], ["a *-> b", "x ->% b"])
    ok, why = structural_graph(gp, g)
    assert not ok and "exclude from fresh" in why
    r = refines(gp, g)
    assert not r.holds and r.counterexample == ["a", "x"]
    gp2 = G(["a", "b", "x"], ["a *-> b", "x ->+ a"], excluded=[])
    assert not structural_graph(gp2, g)[0]


def test_structural_other_conditions():
    g = G("ab", ["a ->* b"])
    assert not structural_graph(G("a"), g)[0]                                   # E not subset
    assert not structural_graph(G("ab", []), g)[0]                              # relation removed
    assert not structural_graph(G(["a", "b", "x"], ["a ->* b"], pending=["x"]), g)[0]   # fresh pending
    assert not structural_graph(G(["a", "b", "x"], ["a ->* b"], excluded=["a"]), g)[0]  # M0 differs
    assert structural_graph(G(["a", "b", "x"], ["a ->* b", "x ->* a", "x *-> b", "x -><> a", "a ->% x"]), g)[0]


def test_check_structural_rho_conditions(release_dir):
    b2, b3 = load_bundle(release_dir / "v2"), load_bundle(release_dir / "v3")
    up = load_upgrade(release_dir / "upgrades" / "v2_to_v3.json")
    assert check_structural(b2, b3, up)[0]
    bad = Upgrade("x", Correspondence.from_json([{"type": "merge", "from": ["unit_tests", "integration_tests"],
                                                  "to": "run_tests"}]))
    ok, why = check_structural(b2, b3, bad)
    assert not ok and "merge" in why
    # exit-split: non-exit target must map to a fresh event
    tools = [{"name": "t"}, {"name": "pre"}, {"name": "t2"}]
    old = Bundle(harness_from_json({"tools": [{"name": "t"}]}), G(["e"]), Mapping.from_json([{"tool": "t", "event": "e"}]))
    new = Bundle(harness_from_json({"tools": tools}), G(["e", "f"]),
                 Mapping.from_json([{"tool": "pre", "event": "f"}, {"tool": "t2", "event": "e"}, {"tool": "t", "event": "e"}]))
    split = Upgrade("s", Correspondence.from_json([{"type": "split", "from": "t", "to": ["pre", "t2"]}]))
    assert check_structural(old, new, split)[0]
    rep = check_upgrade(old, new, split)
    assert rep.classification == CONFORMANT and rep.fast_path == "structural"
    wrong = Upgrade("s", Correspondence.from_json([{"type": "split", "from": "t", "to": ["t2", "pre"]}]))
    assert not check_structural(old, new, wrong)[0]


def test_fast_path_and_full_flag(release_dir, capsys):
    b2, b3 = load_bundle(release_dir / "v2"), load_bundle(release_dir / "v3")
    up = load_upgrade(release_dir / "upgrades" / "v2_to_v3.json")
    fast = check_upgrade(b2, b3, up)
    full = check_upgrade(b2, b3, up, full=True)
    assert fast.fast_path == "structural" and fast.o3.product_size == 0
    assert full.fast_path is None and full.o3.holds and full.o3.product_size > 0
    assert fast.classification == full.classification == CONFORMANT
    rc = cli_main(["check", "--upgrade", str(release_dir / "upgrades" / "v2_to_v3.json"), "--format", "json"])
    assert rc == 0 and json.loads(capsys.readouterr().out)["fast_path"] == "structural"
    rc = cli_main(["check", "--upgrade", str(release_dir / "upgrades" / "v2_to_v3.json"), "--format", "json", "--full"])
    assert rc == 0 and json.loads(capsys.readouterr().out)["fast_path"] is None


def test_compose_release_v1_v2_v3(release_dir):
    b1, b2, b3 = (load_bundle(release_dir / v) for v in ("v1", "v2", "v3"))
    u12 = load_upgrade(release_dir / "upgrades" / "v1_to_v2.json")
    u23 = load_upgrade(release_dir / "upgrades" / "v2_to_v3.json")
    each = [check_upgrade(b1, b2, u12).classification, check_upgrade(b2, b3, u23).classification]
    u13 = compose(u12, u23, b1.graph, b2.graph, b3.graph)
    assert u13.eta == {"build": "build", "unit": None, "integ": "test", "approve": "approve", "deploy": "deploy",
                       "rollback": "rollback", "notify": "notify", "verify": None}
    rep = check_upgrade(b1, b3, u13)
    assert each == [CONFORMANT, CONFORMANT] and rep.classification == CONFORMANT, rep.to_text()
    tr = u13.rho.translate([Call("run_tests", {"suite": "s"}), Call("send_notification", {"channel": "c", "message": "m"})])
    assert [a.tool for a in tr.actions] == ["unit_tests", "integration_tests", "notify_channel"]
    # migration through the composite equals stepwise migration
    s = Session.from_json(json.loads((release_dir / "sessions" / "inflight.json").read_text()), b1.graph)
    step1 = migrate_bundle(s, b1, b2, u12, S2)
    step2 = migrate_bundle(step1.session, b2, b3, u23, S2)
    direct = migrate_bundle(s, b1, b3, u13, S2)
    assert step2.status == direct.status == "migrated" and step2.marking == direct.marking
    # composite with a breaking step is refused
    b2d = load_bundle(release_dir / "v2_drift")
    ud = load_upgrade(release_dir / "upgrades" / "v1_to_v2_drift.json")
    assert check_upgrade(b1, b2d, ud).classification == REFUSED
    # roundtrip through JSON
    u13b = Upgrade.from_json(u13.to_json())
    assert [a.tool for a in u13b.rho.translate([Call("run_tests", {})]).actions] == ["unit_tests", "integration_tests"]


def test_invert(release_dir):
    b1, b2, b3 = (load_bundle(release_dir / v) for v in ("v1", "v2", "v3"))
    u12 = load_upgrade(release_dir / "upgrades" / "v1_to_v2.json")
    inv = invert(u12, b1, b2)
    assert inv is not None and inv.eta["test"] == "integ"
    tr = inv.rho.translate([Call("release", {"service": "api", "env": "prod"}),
                            Call("unit_tests", {"suite": "s"}), Call("integration_tests", {"suite": "s"})])
    assert tr.actions == [Call("deploy_service", {"service": "api"}), Call("run_tests", {"suite": "s"})]
    rev = check_upgrade(b2, b1, inv)
    assert rev.classification in (REFUSED, RELAXATION)   # undo of a split-refinement loses the unit step
    u23 = load_upgrade(release_dir / "upgrades" / "v2_to_v3.json")
    # v3 adds the effectful mapped tool post_check: its v3 history is not expressible in v2 -> no inverse
    assert invert(u23, b2, b3) is None
    guarded = Upgrade("g", Correspondence.from_json([{"type": "rename", "from": "a", "to": "b",
                                                      "when": {"op": "exists", "arg": "x"}}]))
    assert invert(guarded, b1, b2) is None
    # pure rename upgrade: undo is conformant
    old = Bundle(harness_from_json({"tools": [{"name": "a"}]}), G(["e"]), Mapping.from_json([{"tool": "a", "event": "e"}]))
    new = Bundle(harness_from_json({"tools": [{"name": "b"}]}), G(["e"]), Mapping.from_json([{"tool": "b", "event": "e"}]))
    ren = Upgrade("r", Correspondence.from_json([{"type": "rename", "from": "a", "to": "b"}]))
    assert check_upgrade(old, new, ren).classification == CONFORMANT
    assert check_upgrade(new, old, invert(ren, old, new)).classification == CONFORMANT


def test_fresh_approval_per_deployment(release_dir):
    b = load_bundle(release_dir / "v1")
    enf = Enforcer(b.graph, b.mapping, b.harness)
    ok = lambda t: enf.pre_tool_use("s", Call(t, {})).allow  # noqa: E731
    assert ok("run_build") and ok("run_tests")
    assert not ok("deploy_service")              # excluded until approved
    assert ok("request_approval") and ok("deploy_service")
    assert not ok("deploy_service")              # approval does not bank
    assert not ok("request_approval")            # approval excluded after deploy ...
    assert ok("rollback_service") and ok("request_approval") and ok("deploy_service")   # ... until rollback


def test_init_hooks(release_dir, tmp_path):
    s = render_settings(release_dir / "v1", python="C:\\Py\\python.exe")
    pre = s["hooks"]["PreToolUse"][0]["hooks"][0]
    assert pre["timeout"] == 20 and pre["onFailure"] == "block"
    assert pre["command"] == '"C:/Py/python.exe" -m anchor.hooks.claude_code'
    assert "\\" not in s["env"]["ANCHOR_BUNDLE"] and s["env"]["ANCHOR_BUNDLE"].endswith("release/v1")
    assert set(s["hooks"]) == {"PreToolUse", "Stop", "SubagentStop"}
    out = tmp_path / "settings.json"
    assert cli_main(["init-hooks", str(release_dir / "v1"), "-o", str(out)]) == 0
    assert json.loads(out.read_text())["hooks"]["Stop"][0]["hooks"][0]["timeout"] == 20


# ---------------------------------------------------------- instance principals
def test_bare_type_principal_matches_all_instances():
    from anchor.harness import principal_matches
    assert principal_matches("reviewer#1", "reviewer") and principal_matches("reviewer#7", "reviewer")
    assert principal_matches("reviewer", "reviewer") and principal_matches("reviewer#2", "reviewer#2")
    assert not principal_matches("reviewer#1", "reviewer#2") and not principal_matches("main", "reviewer")
    assert principal_matches("reviewer#3", "rev*") and principal_matches("reviewer#3", "reviewer#*")
    assert not principal_matches("other#1", "reviewer")
    m = Mapping.from_json([{"tool": "approve", "principal": "reviewer", "event": "approve"},
                           {"tool": "approve", "event": "comment"}])
    assert m.mu(Call("approve", {}, "reviewer#1")).event == "approve"
    assert m.mu(Call("approve", {}, "reviewer#2")).event == "approve"
    assert m.mu(Call("approve", {}, "main")).event == "comment"


def test_o1_bare_type_tau_rule_is_live():
    from anchor.mapping import coverage
    h = harness_from_json({"tools": [{"name": "write"}], "subagents": [{"name": "helper", "tools": ["write"]}]})
    m = Mapping.from_json([{"tool": "write", "principal": "helper", "event": "tau"}, {"tool": "write", "event": "w"}])
    rep = coverage(m, h, ["w"])
    assert not rep.ok
    assert sorted(t.principal for t in rep.tools if not t.covered) == ["helper#1", "helper#2"]


def test_role_bare_type_and_enforcer_rule():
    g = G(["start", "review"], ["start *-> review"], roles={"review": ["reviewer"]})
    m = Mapping.from_json([{"tool": "s", "event": "start"}, {"tool": "r", "principal": "reviewer", "event": "review"}])
    enf = Enforcer(g, m)
    enf.pre_tool_use("x", Call("s", {}))
    assert not enf.subagent_stop("x", "reviewer", "id1").allow
    assert enf.pre_tool_use("x", Call("r", {}), agent_type="reviewer", agent_id="id1").allow
    assert enf.subagent_stop("x", "reviewer", "id1").allow


def _tau_bundles():
    old = Bundle(harness_from_json({"tools": [{"name": "act"}, {"name": "think", "effect": "none"},
                                              {"name": "get_issue", "effect": "none"}]}),
                 G(["a"]), Mapping.from_json([{"tool": "act", "event": "a"}]))
    new = Bundle(harness_from_json({"tools": [{"name": "act"}, {"name": "issue_read", "effect": "none"}]}),
                 G(["a"]), Mapping.from_json([{"tool": "act", "event": "a"}, {"tool": "issue_read", "event": "tau"}]))
    return old, new


def test_structural_accepts_tau_drops_and_tau_renames():
    old, new = _tau_bundles()
    up = Upgrade("u", Correspondence.from_json([{"type": "drop", "from": "think"},
                                                {"type": "rename", "from": "get_issue", "to": "issue_read"}]))
    ok, why = check_structural(old, new, up)
    assert ok, why
    rep = check_upgrade(old, new, up)
    assert rep.classification == CONFORMANT and rep.fast_path == "structural"
    bad = Upgrade("u", Correspondence.from_json([{"type": "drop", "from": "act"}]))
    ok, why = check_structural(old, new, bad)
    assert not ok and "drop" in why
    # tau-action renamed to a tool that maps to an OLD event -> not structural (and O2 fails)
    new2 = Bundle(new.harness, new.graph, Mapping.from_json([{"tool": "act", "event": "a"},
                                                            {"tool": "issue_read", "event": "a"}]))
    assert not check_structural(old, new2, up)[0]


def test_invert_adds_drops_for_added_readonly_tools():
    old, new = _tau_bundles()
    # forward: drop think (tau), rename get_issue; new harness has no extra tool
    fwd = Upgrade("u", Correspondence.from_json([{"type": "drop", "from": "think"},
                                                 {"type": "rename", "from": "get_issue", "to": "issue_read"}]))
    inv = invert(fwd, old, new)
    assert inv is not None and [r.type for r in inv.rho.rules] == ["rename"]
    assert check_upgrade(new, old, inv).classification == CONFORMANT
    # forward ADD_TOOL_READONLY: identity rho; the inverse must drop the added tool
    v2 = Bundle(harness_from_json({"tools": [{"name": "act"}, {"name": "think", "effect": "none"},
                                             {"name": "get_issue", "effect": "none"},
                                             {"name": "peek", "effect": "none"}]}),
                old.graph, old.mapping)
    add = Upgrade("add", Correspondence())
    assert check_upgrade(old, v2, add).classification == CONFORMANT
    inv2 = invert(add, old, v2)
    assert inv2 is not None and [(r.type, r.src) for r in inv2.rho.rules] == [("drop", ["peek"])]
    assert check_upgrade(v2, old, inv2).classification == CONFORMANT
    # added effectful mapped tool: no inverse
    v3 = Bundle(harness_from_json({"tools": [{"name": "act"}, {"name": "think", "effect": "none"},
                                             {"name": "get_issue", "effect": "none"}, {"name": "pay"}]}),
                G(["a", "p"]), Mapping.from_json([{"tool": "act", "event": "a"}, {"tool": "pay", "event": "p"}]))
    assert invert(add, old, v3) is None
