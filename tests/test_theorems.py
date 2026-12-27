"""Seeded property tests of the paper's theorem statements on random instances, plus regression witnesses
from a review of the Section 3 proofs (see the appendix, appendix/appendix.pdf).

The short labels below are internal labels, also used in the code comments, not the numbering of the full paper.
In the full paper, migration soundness is Theorem 4.2.
  Thm 1(b) interpretation, Thm 3 structural (X => refinement), Thm 4 migration soundness,
  Thm 5(ii)/(iii) replayability, Thm 6 composition.
These are bounded checks on random instances (graphs <= 6 events); they do not prove the theorems.
"""
from __future__ import annotations

import copy
import itertools
import json
import random

from harnex.dcr import Graph, graph_from_json, iter_runs, reachable
from harnex.enforcer import S2, Enforcer, Session, migrate_bundle
from harnex.harness import Call, Correspondence, harness_from_json
from harnex.mapping import Mapping, coverage, unrealizable_events
from harnex.refine import language_inclusion_bounded, normalize_eta, project, refines, verify_certificate
from harnex.upgrade import (CONFORMANT, Bundle, Upgrade, check_consistency, check_structural, check_upgrade,
                            compose, structural_graph)
from conftest import random_graph
from test_timed import FakeClock, _rand_timed_graph, random_timed_pair

SYM_TYPES = ["condition", "response", "include", "exclude", "milestone"]


# =============================================================== generators
def old_bundle(rng: random.Random, n: int) -> Bundle:
    """Events e0..e(n-1); effectful tool ti -> ei (sometimes ti{mode=y} -> another event); read-only 'look'."""
    E = [f"e{i}" for i in range(n)]
    g = random_graph(rng, E, density=rng.choice([0.15, 0.3, 0.45]), p_excluded=0.15, p_pending=0.1)
    tools = [{"name": f"t{i}", "params": {"mode": {"type": "string", "enum": ["x", "y"]}}} for i in range(n)]
    tools.append({"name": "look", "effect": "none"})
    rules = []
    for i in range(n):
        if rng.random() < 0.3:
            rules.append({"tool": f"t{i}", "when": {"op": "eq", "arg": "mode", "value": "y"}, "event": rng.choice(E)})
        rules.append({"tool": f"t{i}", "event": f"e{i}"})
    return Bundle(harness_from_json({"tools": tools}), g, Mapping.from_json(rules))


def random_upgrade(rng: random.Random, old: Bundle, gen: int, allow_merge: bool = False,
                   p_corrupt: float = 0.08, p_break_x: float = 0.12, max_events: int = 6
                   ) -> tuple[Bundle, Upgrade]:
    """Random upgrade of ``old``: keep / rename / exit-split each effectful tool (sometimes merge two),
    keep / rename / drop read-only tools, G' an extension of G with the fresh events of the splits plus
    random relations (usually respecting the structural condition X).  With small probability a copied
    mapping rule is corrupted (breaking O2) or X is violated (possibly breaking O3)."""
    g = old.graph
    events = list(g.events)
    fresh: list[str] = []
    new_tools: list[dict] = []
    new_rules: list[dict] = []
    rho: list[dict] = []

    def copy_rules(src: str, dst: str) -> None:
        for r in old.mapping.rules:
            if r.tool == src:
                d = r.to_json()
                d["tool"] = dst
                if d["event"] != "tau" and rng.random() < p_corrupt:
                    d["event"] = rng.choice(events)
                new_rules.append(d)

    effectful = [t for t in old.harness.tools.values() if t.effectful]
    readonly = [t for t in old.harness.tools.values() if not t.effectful]
    merged: set[str] = set()
    if allow_merge and len(effectful) >= 2 and rng.random() < 0.4:
        if readonly and rng.random() < 0.6:
            a, b = rng.choice(readonly), rng.choice(effectful)   # tau-action merged into an effectful one
        else:
            a, b = rng.sample(effectful, 2)
        merged = {a.name, b.name}
        m = f"{a.name}{b.name}_m{gen}"
        rho.append({"type": "merge", "from": [a.name, b.name], "to": m})
        new_tools.append({"name": m, "params": a.params})
        copy_rules(b.name, m)                      # the merged call is interpreted as b's event
        for t in (a, b):                           # singleton tokens keep their own tools
            new_tools.append(t.to_json())
            copy_rules(t.name, t.name)
    for t in effectful:
        if t.name in merged:
            continue
        op = rng.choice(["keep", "rename", "split"]) if len(events) + len(fresh) < max_events \
            else rng.choice(["keep", "rename"])
        if op == "keep":
            new_tools.append(t.to_json())
            copy_rules(t.name, t.name)
        elif op == "rename":
            nn = f"{t.name}_r{gen}"
            new_tools.append(dict(t.to_json(), name=nn))
            copy_rules(t.name, nn)
            rho.append({"type": "rename", "from": t.name, "to": nn})
        else:
            pre, ex = f"{t.name}_p{gen}", f"{t.name}_s{gen}"
            f = f"x{gen}_{len(fresh)}"
            fresh.append(f)
            new_tools.append(dict(t.to_json(), name=pre))
            new_tools.append(dict(t.to_json(), name=ex))
            new_rules.append({"tool": pre, "event": f})
            copy_rules(t.name, ex)
            rho.append({"type": "split", "from": t.name, "to": [pre, ex]})
    for t in readonly:
        if t.name in merged:
            continue
        op = rng.choice(["keep", "rename", "drop"])
        if op == "keep":
            new_tools.append(t.to_json())
            copy_rules(t.name, t.name)
        elif op == "rename":
            nn = f"{t.name}_r{gen}"
            new_tools.append(dict(t.to_json(), name=nn))
            copy_rules(t.name, nn)
            rho.append({"type": "rename", "from": t.name, "to": nn})
        else:
            rho.append({"type": "drop", "from": t.name})
    # G': extension of G
    gj = g.to_json()
    allev = events + fresh
    rels = list(gj["relations"])
    for _ in range(rng.randint(0, 4)):
        s, d = rng.choice(allev), rng.choice(allev)
        if s in events and d in events:
            continue
        t = rng.choice(SYM_TYPES)
        if s in fresh and d in events and t in ("include", "exclude"):
            t = rng.choice(["condition", "response", "milestone"])
        rels.append({"type": t, "src": s, "dst": d})
    if rng.random() < p_break_x:
        if fresh and rng.random() < 0.5:
            rels.append({"type": rng.choice(["include", "exclude"]), "src": rng.choice(fresh), "dst": rng.choice(events)})
        else:
            rels.append({"type": rng.choice(SYM_TYPES), "src": rng.choice(events), "dst": rng.choice(events)})
    m0 = dict(gj["marking0"])
    m0["included"] = list(m0["included"]) + [f for f in fresh if rng.random() < 0.8]
    gp = graph_from_json({"name": f"g{gen}", "events": allev, "relations": rels, "marking0": m0})
    new = Bundle(harness_from_json({"tools": new_tools}), gp, Mapping.from_json(new_rules))
    return new, Upgrade(f"u{gen}", Correspondence.from_json(rho), {})


def random_log(rng: random.Random, b: Bundle, k: int) -> list[Call]:
    tools = list(b.harness.tools.values())
    out = []
    for _ in range(k):
        t = rng.choice(tools)
        args = {"mode": rng.choice(["x", "y"])} if "mode" in t.params and rng.random() < 0.7 else {}
        out.append(Call(t.name, args))
    return out


def admitted_prefix(rng: random.Random, b: Bundle, sid: str, steps: int) -> tuple[Enforcer, Session]:
    enf = Enforcer(b.graph, b.mapping, b.harness)
    for a in random_log(rng, b, steps):
        enf.pre_tool_use(sid, a)
    return enf, enf.session(sid)


def drive_to_completion(enf: Enforcer, sid: str, rng: random.Random, budget: int = 15) -> None:
    """Admitted continuation that tries to discharge pending obligations through tools."""
    g = enf.graph
    for _ in range(budget):
        m = enf.session(sid).marking
        if g.accepting(m):
            return
        cands = [e for e in g.enabled_events(m) if e in g.pending_included(m)] or g.enabled_events(m)
        tools = [t for e in cands for t in enf.tools_for_event(e)]
        if not tools:
            return
        enf.pre_tool_use(sid, Call(rng.choice(tools), {}))


# =============================================================== Thm 1(b): interpretation
def test_thm1b_interpretation_random():
    rng = random.Random(2027_1)
    held = checked_logs = 0
    tries = 0
    while held < 220 and tries < 3000:
        tries += 1
        old = old_bundle(rng, rng.randint(2, 4))
        new, up = random_upgrade(rng, old, 1, allow_merge=True)
        eta = normalize_eta(new.graph, old.graph, up.eta)
        if not check_consistency(old, new, up.rho, eta).ok:
            continue
        held += 1
        for _ in range(8):
            w = random_log(rng, old, rng.randint(0, 8))
            tr = up.rho.translate(w, new.harness)
            if not tr.ok:
                continue                          # tokenisation/translation undefined
            a_old = old.mapping.alpha(w, old.harness)
            a_new = new.mapping.alpha(tr.actions, new.harness)
            assert a_new.ok, ("O2 holds but a translated call is denied", up.rho.to_json(), w)
            assert project(a_new.events, eta) == a_old.events, (up.rho.to_json(), new.mapping.to_json(), w)
            checked_logs += 1
    assert held >= 200 and checked_logs >= 800, (held, checked_logs)


# =============================================================== Thm 3: X => refinement
def _x_extension(rng: random.Random):
    n = rng.randint(2, 4)
    E = [chr(ord("a") + i) for i in range(n)]
    g = random_graph(rng, E, density=rng.choice([0.2, 0.4]))
    fresh = [f"x{i}" for i in range(rng.randint(1, 6 - n))]
    gj = g.to_json()
    rels = list(gj["relations"])
    allev = E + fresh
    for _ in range(rng.randint(1, 6)):
        s, d = rng.choice(allev), rng.choice(allev)
        if s in E and d in E:
            continue
        t = rng.choice(SYM_TYPES)
        if s in fresh and d in E and t in ("include", "exclude"):
            continue
        rels.append({"type": t, "src": s, "dst": d})
    m0 = dict(gj["marking0"])
    m0["included"] = list(m0["included"]) + [f for f in fresh if rng.random() < 0.7]
    m0["executed"] = list(m0["executed"]) + [f for f in fresh if rng.random() < 0.2]
    return graph_from_json({"events": allev, "relations": rels, "marking0": m0}), g


def test_thm3_structural_extension_implies_refinement_random():
    rng = random.Random(2027_3)
    for _ in range(300):
        gp, g = _x_extension(rng)
        ok, why = structural_graph(gp, g)
        assert ok, why
        r = refines(gp, g)
        o = language_inclusion_bounded(gp, g, bound=None, prune=True)
        assert o.complete and r.holds and o.holds, (gp.to_json(), g.to_json(), r.counterexample, o.counterexample)


def test_thm3_bundle_level_structural_fast_path_agrees():
    rng = random.Random(2027_33)
    applied = 0
    for _ in range(400):
        old = old_bundle(rng, rng.randint(2, 4))
        new, up = random_upgrade(rng, old, 1, allow_merge=rng.random() < 0.2)
        ok, _ = check_structural(old, new, up)
        if ok:
            applied += 1
            eta = normalize_eta(new.graph, old.graph, up.eta)
            assert refines(new.graph, old.graph, eta).holds        # O2 is a separate obligation
            assert not any(r["type"] == "merge" for r in up.rho.to_json())
    assert applied >= 200, applied


# =============================================================== Thm 4: migration soundness
def test_thm4_migration_soundness_random():
    rng = random.Random(2027_4)
    instances = completed = migrated = 0
    tries = 0
    while instances < 220 and tries < 4000:
        tries += 1
        old = old_bundle(rng, rng.randint(2, 4))
        new, up = random_upgrade(rng, old, 1)
        if check_upgrade(old, new, up).classification != CONFORMANT:
            continue
        instances += 1
        eta = normalize_eta(new.graph, old.graph, up.eta)
        for j in range(3):
            sid = f"s{j}"
            _, s = admitted_prefix(rng, old, sid, rng.randint(0, 8))
            alpha_w = [x["event"] for x in s.log if x["event"]]
            r = migrate_bundle(s, old, new, up, S2)
            if r.status != "migrated":
                assert r.status in ("non_migratable", "refused_liveness")
                continue
            migrated += 1
            assert project(r.abstract_new, eta) == alpha_w                      # history preserved
            enf = Enforcer(new.graph, new.mapping, new.harness)
            enf.put_session(r.session)
            for a in random_log(rng, new, rng.randint(0, 8)):
                enf.pre_tool_use(sid, a)
            drive_to_completion(enf, sid, rng)
            full = [x["event"] for x in enf.session(sid).log if x["event"]]
            assert new.graph.is_run(full), (full,)
            assert old.graph.is_run(project(full, eta)), (full,)
            if enf.stop(sid).allow:                                              # complete session
                completed += 1
                assert new.graph.accepts(full)
                assert old.graph.accepts(project(full, eta)), (up.rho.to_json(), full)
    assert instances >= 200 and migrated >= 200 and completed >= 100, (instances, migrated, completed)


# =============================================================== Thm 5(ii)/(iii): replayability
def _identity_enforcer(g: Graph) -> Enforcer:
    h = harness_from_json({"tools": [{"name": f"do_{e}"} for e in g.events]})
    return Enforcer(g, Mapping.from_json([{"tool": f"do_{e}", "event": e} for e in g.events]), h)


def _words(events, k):
    for n in range(k + 1):
        yield from itertools.product(events, repeat=n)


def test_thm5_replayability_random():
    rng = random.Random(2027_5)
    non_replayable = replayable = 0
    while non_replayable < 110 or replayable < 110:
        n = rng.randint(2, 4)
        E = [chr(ord("a") + i) for i in range(n)]
        g = random_graph(rng, E, density=rng.choice([0.25, 0.45]))
        if replayable < 110 and rng.random() < 0.5:          # a random run of G'
            u, m = [], g.m0
            for _ in range(rng.randint(1, 5)):
                en = g.enabled_events(m)
                if not en:
                    break
                e = rng.choice(en)
                u.append(e)
                m = g.execute(m, e)
            if not u:
                continue
        else:
            u = [rng.choice(E) for _ in range(rng.randint(1, 5))]
        rp = g.replay(u)
        reach = reachable(g).markings
        if not rp.ok:
            # (ii) no marking (reachable ones and random others) admits a continuation x with u.x in L(G')
            non_replayable += 1
            starts = list(reach) + [g.marking(*(rng.sample(E, rng.randint(0, n)) for _ in range(3)))
                                    for _ in range(5)]
            for m in starts:
                for x in _words(E, 3):
                    if g.replay(list(x), m).ok:
                        assert not g.is_run(u + list(x)) and not g.accepts(u + list(x))
        else:
            # (iii) enforcement from delta(M0', u) admits x iff u.x in R(G'); Stop allows iff u.x in L(G')
            replayable += 1
            for x in _words(E, 3):
                enf = _identity_enforcer(g)
                enf.put_session(Session("s", rp.marking))
                admitted = all(enf.pre_tool_use("s", Call(f"do_{e}", {})).allow for e in x)
                assert admitted == g.is_run(u + list(x)), (g.to_json(), u, x)
                if admitted:
                    assert enf.stop("s").allow == g.accepts(u + list(x))
    assert non_replayable >= 100 and replayable >= 100 and non_replayable + replayable >= 200


# =============================================================== Thm 6: composition
def test_thm6_composition_random():
    rng = random.Random(2027_6)
    both = agree_mig = 0
    tries = 0
    while both < 210 and tries < 6000:
        tries += 1
        b0 = old_bundle(rng, rng.randint(2, 3))
        b1, u1 = random_upgrade(rng, b0, 1)
        b2, u2 = random_upgrade(rng, b1, 2)
        c1 = check_upgrade(b0, b1, u1).classification
        c2 = check_upgrade(b1, b2, u2).classification
        if not (c1 == CONFORMANT and c2 == CONFORMANT):
            continue
        both += 1
        u02 = compose(u1, u2, b0.graph, b1.graph, b2.graph)
        rep = check_upgrade(b0, b2, u02)
        assert rep.classification == CONFORMANT, (rep.reason, u1.rho.to_json(), u2.rho.to_json())
        for j in range(2):
            _, s = admitted_prefix(rng, b0, f"s{j}", rng.randint(0, 7))
            st1 = migrate_bundle(s, b0, b1, u1, S2)
            st2 = migrate_bundle(st1.session, b1, b2, u2, S2) if st1.session is not None else st1
            direct = migrate_bundle(s, b0, b2, u02, S2)
            assert st2.status == direct.status, (st1.status, st2.status, direct.status)
            if direct.status == "migrated":
                assert st2.marking == direct.marking
            agree_mig += 1
    assert both >= 200 and agree_mig >= 400, (both, agree_mig)


# =============================================================== review witnesses (regressions)
def test_witness_shortest_counterexample_is_y_not_xz():
    old = graph_from_json({"events": ["x", "y", "z"], "relations": [{"type": "condition", "src": "y", "dst": "z"}],
                           "marking0": {"pending": ["z"]}})
    new = graph_from_json({"events": ["x", "y", "z"], "relations": [{"type": "condition", "src": "x", "dst": "z"}],
                           "marking0": {"pending": ["y"]}})
    r = refines(new, old)
    assert not r.holds and r.counterexample == ["y"] and r.kind == "accept"
    o = language_inclusion_bounded(new, old, bound=None)
    assert len(o.counterexample) == 1


def test_witness_merge_breaks_token_level_o2():
    tools = [{"name": "a"}, {"name": "b"}]
    g = graph_from_json({"events": ["e", "f"], "relations": []})
    old = Bundle(harness_from_json({"tools": tools}), g,
                 Mapping.from_json([{"tool": "a", "event": "e"}, {"tool": "b", "event": "f"}]))
    new = Bundle(harness_from_json({"tools": [{"name": "A"}, {"name": "B"}]}), g,
                 Mapping.from_json([{"tool": "A", "event": "e"}, {"tool": "B", "event": "f"}]))
    up = Upgrade("merge", Correspondence.from_json([{"type": "merge", "from": ["a", "b"], "to": "A"},
                                                    {"type": "rename", "from": "a", "to": "A"},
                                                    {"type": "rename", "from": "b", "to": "B"}]))
    eta = normalize_eta(g, g, {})
    # singleton tokens are consistent (condition R holds for every single action) ...
    for t, e in (("a", ["e"]), ("b", ["f"])):
        tr = up.rho.translate([Call(t, {})], new.harness)
        assert project(new.mapping.alpha(tr.actions, new.harness).events, eta) == e
    # ... the tokenisation of a.a.b is [a, (ab)] ...
    tr = up.rho.translate([Call("a", {}), Call("a", {}), Call("b", {})])
    assert [(s.start, s.end) for s in tr.segments] == [(0, 1), (1, 3)]
    # ... but the merged token (ab) -> A violates O2 (e is not e.f); the structural shortcut refuses merges
    rep = check_consistency(old, new, up.rho, eta)
    assert not rep.ok and rep.violations[0]["expected"] == ["e", "f"] and rep.violations[0]["got"] == ["e"]
    ok, why = check_structural(old, new, up)
    assert not ok and "merge rules are not covered by the structural condition" in why
    assert check_upgrade(old, new, up).classification == "refused"
    # also a merge of tau-actions is refused by the structural condition
    ro = Bundle(harness_from_json({"tools": [{"name": "a", "effect": "none"}, {"name": "b", "effect": "none"}]}),
                g, Mapping.from_json([]))
    rn = Bundle(harness_from_json({"tools": [{"name": "A", "effect": "none"}]}), g, Mapping.from_json([]))
    tau_merge = Upgrade("m", Correspondence.from_json([{"type": "merge", "from": ["a", "b"], "to": "A"}]))
    ok, why = check_structural(ro, rn, tau_merge)
    assert not ok and "merge rules are not covered" in why


def test_witness_realizability_lint(tmp_path, capsys):
    import json
    from harnex.cli import main as cli_main
    from harnex.dcr import accepting_reachable, liveness
    spec = {"events": ["p", "q"], "relations": [], "marking0": {"pending": ["q"]}}
    g = graph_from_json(spec)
    h = harness_from_json({"tools": [{"name": "do_p"}]})
    m = Mapping.from_json([{"tool": "do_p", "event": "p"}])
    assert coverage(m, h, g.events).ok                       # O1 holds
    assert liveness(g).ok and accepting_reachable(g, g.m0)   # O4 holds (graph level)
    enf = Enforcer(g, m, h)                                  # ... but no tool path reaches acceptance
    for _ in range(5):
        assert enf.pre_tool_use("s", Call("do_p", {})).allow
        assert not enf.stop("s").allow
    assert unrealizable_events(m, h, g) == ["q"]
    g2 = graph_from_json(dict(spec, external=["q"]))         # declared external -> not reported
    assert unrealizable_events(m, h, g2) == []
    d = tmp_path / "b"
    d.mkdir()
    (d / "spec.dcr.json").write_text(json.dumps(spec))
    (d / "harness.json").write_text(json.dumps({"tools": [{"name": "do_p"}]}))
    (d / "mapping.json").write_text(json.dumps({"rules": [{"tool": "do_p", "event": "p"}]}))
    assert cli_main(["lint", "--realizable", str(d)]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["unrealizable_events"] == ["q"] and out["coverage"]["ok"]
    (d / "up.json").write_text(json.dumps({"name": "id", "rho": []}))
    assert cli_main(["check", str(d), str(d), "--upgrade", str(d / "up.json"), "--format", "json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["realizability"]["unrealizable_new"] == ["q"]
    assert any("no tool" in w for w in rep["warnings"])


def test_regression_o2_checks_singleton_tokens_of_merge_sources():
    """Found by test_thm1b_interpretation_random: O2 used to skip every merge-source tool, so a lone t0 (a singleton
    token, translated by identity) was unchecked although its new mapping changed meaning."""
    g = graph_from_json({"events": ["e0", "e1"], "relations": []})
    old = Bundle(harness_from_json({"tools": [{"name": "look", "effect": "none"}, {"name": "t0"}]}), g,
                 Mapping.from_json([{"tool": "t0", "event": "e0"}]))
    new = Bundle(harness_from_json({"tools": [{"name": "look", "effect": "none"}, {"name": "t0"},
                                              {"name": "lookt0"}]}), g,
                 Mapping.from_json([{"tool": "lookt0", "event": "e0"}, {"tool": "t0", "event": "e1"}]))
    up = Upgrade("m", Correspondence.from_json([{"type": "merge", "from": ["look", "t0"], "to": "lookt0"}]))
    eta = normalize_eta(g, g, {})
    rep = check_consistency(old, new, up.rho, eta)
    assert not rep.ok and any(v.get("actions") == ["t0"] for v in rep.violations)
    # with the singleton mapping preserved, O2 holds and Thm 1(b) holds on a log with both token kinds
    new_ok = Bundle(new.harness, g, Mapping.from_json([{"tool": "lookt0", "event": "e0"}, {"tool": "t0", "event": "e0"}]))
    assert check_consistency(old, new_ok, up.rho, eta).ok
    w = [Call("t0", {}), Call("look", {}), Call("t0", {})]
    tr = up.rho.translate(w, new_ok.harness)
    assert [a.tool for a in tr.actions] == ["t0", "lookt0"]
    assert project(new_ok.mapping.alpha(tr.actions, new_ok.harness).events, eta) == old.mapping.alpha(w).events


# =============================================================== timed DCR graphs
# The tick is a shared event (eta(tick) = tick); runs and words below contain ticks.
def _timed_words(letters, k):
    for n in range(k + 1):
        yield from itertools.product(letters, repeat=n)


def _tighten(rng: random.Random, gj: dict) -> dict:
    """Same graph with tighter timing: delays only grow, deadlines only shrink (or appear)."""
    gpj = copy.deepcopy(gj)
    for r in gpj["relations"]:
        if r["type"] == "condition" and rng.random() < 0.4:
            r["delay"] = r.get("delay", 0) + rng.randint(0, 2)
        if r["type"] == "response" and rng.random() < 0.4:
            d = r.get("deadline")
            r["deadline"] = rng.randint(0, 3) if d is None else rng.randint(0, d)
    return gpj


def test_timed_thm1a_preservation_random():
    """O3 on timed graphs => every run of G' (with ticks, up to length 6) projects to a run of G, and every
    accepted word of G' projects to an accepted word of G."""
    rng = random.Random(2027_211)
    held = runs = 0
    while held < 120:
        gp, g = random_timed_pair(rng)
        if not (gp.timed or g.timed) or not refines(gp, g).holds:
            continue
        held += 1
        eta = normalize_eta(gp, g, {})
        for w in iter_runs(gp, 6):
            pw = project(w, eta)
            assert g.is_run(pw), (gp.to_json(), g.to_json(), w)
            if gp.accepts(w):
                assert g.accepts(pw), (gp.to_json(), g.to_json(), w)
            runs += 1
    assert runs >= 5000, runs


def test_timed_certificate_soundness_random():
    """A verified certificate implies refinement (checked with the independent oracle), also when a
    certificate is transplanted (hashes stripped) onto another timed pair over the same events."""
    rng = random.Random(2027_212)
    verified = transplanted_ok = rejected = 0
    certs: dict[tuple, list] = {}
    for _ in range(400):
        gp, g = random_timed_pair(rng)
        r = refines(gp, g, certificate=True)
        key = (tuple(gp.events), tuple(g.events))
        if r.holds:
            c = json.loads(json.dumps(r.certificate))
            assert verify_certificate(gp, g, c).ok
            verified += 1
            for k in ("graph_new_sha256", "graph_old_sha256"):
                c.pop(k)
            certs.setdefault(key, []).append(c)
        for c in certs.get(key, [])[-3:]:
            if verify_certificate(gp, g, c).ok:
                transplanted_ok += 1
                o = language_inclusion_bounded(gp, g, bound=None, prune=True)
                assert o.complete and o.holds and r.holds, (gp.to_json(), g.to_json())
            else:
                rejected += 1
    assert verified >= 100 and rejected >= 50, (verified, transplanted_ok, rejected)


def _timed_bundle(g: Graph) -> Bundle:
    tools = [{"name": f"do_{e}"} for e in g.events] + [{"name": "look", "effect": "none"}]
    return Bundle(harness_from_json({"tools": tools}), g,
                  Mapping.from_json([{"tool": f"do_{e}", "event": e} for e in g.events]))


def _timed_word_of(log: list[dict]) -> list[str]:
    """Events of a log with ticks between them from the (integer, unit 1) timestamps."""
    out: list[str] = []
    prev = None
    for x in log:
        if not x.get("event"):
            continue
        t = int(x["ts"])
        if prev is not None:
            out += ["tick"] * (t - prev)
        out.append(x["event"])
        prev = t
    return out


def test_timed_thm4_migration_soundness_random():
    """Conformant timed upgrades (tightened constants, old graph timed or untimed): S2-migrated session plus an
    admitted continuation (fake clock, integer time) is a run of G' whose projection is a run of G, as long as no
    deadline was missed (time cannot be refused: missed deadlines are reported, not prevented); completed
    sessions are accepted by both."""
    rng = random.Random(2027_214)
    instances = migrated = completed = missed_sessions = 0
    tries = 0
    while instances < 120 and tries < 3000:
        tries += 1
        n = rng.randint(2, 4)
        E = [f"e{i}" for i in range(n)]
        gj = _rand_timed_graph(rng, E, rng.choice([0.25, 0.4]))
        if rng.random() < 0.25:                                  # untimed old graph
            for r in gj["relations"]:
                r.pop("delay", None)
                r.pop("deadline", None)
        g = graph_from_json(gj)
        gp = graph_from_json(_tighten(rng, gj))
        if not gp.timed:
            continue
        old, new = _timed_bundle(g), _timed_bundle(gp)
        up = Upgrade("t", Correspondence.from_json([]), {})
        if check_upgrade(old, new, up).classification != CONFORMANT:
            continue
        instances += 1
        eta = normalize_eta(gp, g, {})
        tools_old = list(old.harness.tools)
        for j in range(3):
            clk = FakeClock(0.0)
            enf = Enforcer(g, old.mapping, old.harness, clock=clk)
            sid = f"s{j}"
            enf.pre_tool_use(sid, Call("look", {}))            # first log entry anchors the timestamps
            for _ in range(rng.randint(0, 6)):
                clk.t += rng.choice([0, 0, 1, 2])
                enf.pre_tool_use(sid, Call(rng.choice(tools_old), {}))
            s = enf.session(sid)
            r = migrate_bundle(s, old, new, up, S2)
            if r.status != "migrated":
                continue
            migrated += 1
            assert project(r.abstract_new, eta) == [x["event"] for x in s.log if x["event"]]
            enf2 = Enforcer(gp, new.mapping, new.harness, clock=clk)
            enf2.put_session(r.session)
            for _ in range(rng.randint(0, 6)):
                clk.t += rng.choice([0, 0, 1])
                enf2.pre_tool_use(sid, Call(rng.choice(tools_old), {}))
            for _ in range(8):                                   # try to discharge obligations
                m = enf2.session(sid).marking
                if gp.accepting(m):
                    break
                cands = [e for e in gp.pending_included(m) if gp.enabled(m, e)] or \
                        [e for e in gp.enabled_events(m) if e != "tick"]
                if not cands:
                    clk.t += 1
                    enf2.stop(sid)
                    continue
                enf2.pre_tool_use(sid, Call(f"do_{rng.choice(cands)}", {}))
            stop = enf2.stop(sid)
            fs = enf2.session(sid)
            if any(v.get("kind") == "deadline_missed" for v in fs.violations):
                missed_sessions += 1
                continue
            full = _timed_word_of(fs.log)
            assert gp.is_run(full), (gp.to_json(), full)
            assert g.is_run(project(full, eta)), (g.to_json(), gp.to_json(), full)
            if stop.allow:
                completed += 1
                assert gp.accepts(full) and g.accepts(project(full, eta))
    assert instances >= 100 and migrated >= 150 and completed >= 50, (instances, migrated, completed,
                                                                      missed_sessions)


def test_timed_thm5_replayability_random():
    """(ii) a non-replayable timed history u admits no continuation; (iii) from delta(M0', u) the enforcer with a
    fake clock admits x (events allowed, no deadline missed) iff u.x in R(G'), and Stop allows iff u.x in L(G')."""
    rng = random.Random(2027_215)
    non_replayable = replayable = 0
    while non_replayable < 60 or replayable < 60:
        n = rng.randint(2, 3)
        E = [chr(ord("a") + i) for i in range(n)]
        g = graph_from_json(_rand_timed_graph(rng, E, rng.choice([0.3, 0.45]), maxk=2))
        if not g.timed:
            continue
        letters = E + ["tick"]
        if rng.random() < 0.5:
            u, m = [], g.m0
            for _ in range(rng.randint(1, 5)):
                en = g.enabled_events(m)
                if not en:
                    break
                e = rng.choice(en)
                u.append(e)
                m = g.execute(m, e)
            if not u:
                continue
        else:
            u = [rng.choice(letters) for _ in range(rng.randint(1, 5))]
        rp = g.replay(u)
        if not rp.ok:
            if non_replayable >= 60:
                continue
            non_replayable += 1
            for x in _timed_words(letters, 3):
                assert not g.is_run(u + list(x)) and not g.accepts(u + list(x))
        else:
            if replayable >= 60:
                continue
            replayable += 1
            h = harness_from_json({"tools": [{"name": f"do_{e}"} for e in g.events]})
            mp = Mapping.from_json([{"tool": f"do_{e}", "event": e} for e in g.events])
            for x in _timed_words(letters, 3):
                clk = FakeClock(0.0)
                enf = Enforcer(g, mp, h, clock=clk)
                enf.put_session(Session("s", rp.marking, last_time=0.0))
                admitted = True
                for e in x:
                    if e == "tick":
                        clk.t += 1
                        continue
                    d = enf.pre_tool_use("s", Call(f"do_{e}", {}))
                    if not d.allow or d.missed:
                        admitted = False
                        break
                st = enf.stop("s") if admitted else None
                if st is not None and st.missed:
                    admitted = False
                assert admitted == g.is_run(u + list(x)), (g.to_json(), u, x)
                if admitted:
                    assert st.allow == g.accepts(u + list(x)), (g.to_json(), u, x)
    assert non_replayable >= 60 and replayable >= 60
