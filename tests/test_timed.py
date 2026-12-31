"""Timed DCR graphs (discrete time, JLAP 2013 semantics): semantics, refinement with the
shared tick, certificates, oracle agreement, enforcement with a fake clock, migration with timestamps."""
from __future__ import annotations

import copy
import json
import random
import re

import pytest

from harnex.dcr import (TICK, DCRError, Graph, Marking, Relation, graph_from_json, iter_runs, liveness, reachable)
from harnex.enforcer import S0, S1, S2, S3, Enforcer, Session, migrate
from harnex.harness import Call, Correspondence, harness_from_json
from harnex.mapping import Mapping
from harnex.refine import (compose_certificates, language_inclusion_bounded, normalize_eta, project, refines,
                           verify_certificate)
from harnex.upgrade import (CONFORMANT, RELAXATION, Bundle, Upgrade, check_structural, check_upgrade,
                            structural_graph)

_SYM = {"->*": "condition", "*->": "response", "->+": "include", "->%": "exclude", "-><>": "milestone"}
_TOK = re.compile(r"^(->\*|\*->|->\+|->%|-><>)(\d*)$")


def TG(events, rels=(), excluded=(), pending=(), executed=(), name="tg", **kw) -> Graph:
    """Graph from compact relations; 'a ->*2 b' = condition with delay 2, 'a *->3 b' = response, deadline 3."""
    rs = []
    for r in rels:
        a, sym, b = r.split()
        mt = _TOK.match(sym)
        assert mt, sym
        t, num = _SYM[mt.group(1)], mt.group(2)
        k = int(num) if num else None
        rs.append(Relation(t, a, b, delay=(k or 0) if t == "condition" else 0,
                           deadline=k if t == "response" else None))
    g = Graph(list(events), rs, name=name, **kw)
    g.initial = g.marking(executed, pending, [e for e in events if e not in excluded])
    return g


def bundle(g: Graph, readonly=("look",)) -> Bundle:
    tools = [{"name": f"do_{e}"} for e in g.events] + [{"name": t, "effect": "none"} for t in readonly]
    return Bundle(harness_from_json({"tools": tools}), g,
                  Mapping.from_json([{"tool": f"do_{e}", "event": e} for e in g.events]))


class FakeClock:
    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


# ============================================================== semantics
def test_speed_bump_delay_blocks_until_enough_ticks():
    g = TG(["a", "b"], ["a ->*2 b"])
    assert g.timed and g.max_delay == 2 and g.max_deadline is None and g.cap == [2, 0]
    m = g.execute(g.m0, "a")
    assert not g.enabled(m, "b")
    b = g.blocking(m, "b")
    assert b["missing_conditions"] == [] and b["delayed_conditions"] == [{"event": "a", "delay": 2, "elapsed": 0}]
    m1 = g.execute(m, TICK)
    assert not g.enabled(m1, "b") and g.blocking(m1, "b")["delayed_conditions"][0]["elapsed"] == 1
    m2 = g.execute(m1, TICK)
    assert g.enabled(m2, "b") and g.blocking(m2, "b")["delayed_conditions"] == []
    assert g.is_run(["a", "tick", "tick", "b"]) and not g.is_run(["a", "tick", "b"])
    # re-executing the condition resets its clock
    assert not g.is_run(["a", "tick", "tick", "a", "b"])
    # delay 0 is an ordinary condition (untimed)
    assert not TG(["a", "b"], ["a ->*0 b"]).timed


def test_deadline_blocks_tick_at_zero_and_execution_clears_it():
    g = TG(["a", "b"], ["a *->1 b"])
    assert g.timed and g.max_deadline == 1 and g.max_delay == 0
    m = g.execute(g.m0, "a")
    assert m.dl == (None, 1) and g.describe(m)["deadlines"] == {"b": 1}
    assert TICK in g.enabled_events(m)
    m = g.execute(m, TICK)
    assert m.dl == (None, 0) and g.overdue(m) == ["b"]
    assert not g.tick_enabled(m) and TICK not in g.enabled_events(m) and g.enabled(m, "b")
    with pytest.raises(DCRError):
        g.execute(m, TICK)
    assert g.blocking(m, TICK) == {"event": "tick", "expired_deadlines": ["b"]}
    m = g.execute(m, "b")
    assert m.dl == (None, None) and g.tick_enabled(m) and g.accepting(m)
    rp = g.replay(["a", "tick", "tick"])
    assert not rp.ok and rp.failed_at == 2 and "deadline expired" in rp.reason
    assert g.accepts(["a", "tick", "b", "tick", "tick"])
    # an excluded pending event with an expired deadline does not stop time
    g2 = TG(["a", "b", "x"], ["a *->0 b", "x ->% b"])
    assert g2.is_run(["a", "x", "tick", "tick"])
    assert not g2.is_run(["a", "tick"])


def test_second_response_earliest_deadline_wins():
    g = TG(["a", "c", "d", "b"], ["a *->3 b", "c *->1 b", "d *-> b"])
    m = g.execute(g.m0, "a")
    m = g.execute(m, TICK)
    assert m.dl[3] == 2
    m = g.execute(m, "c")
    assert m.dl[3] == 1                     # earlier deadline wins
    m = g.execute(m, "a")
    assert m.dl[3] == 1                     # a later, longer deadline does not extend it
    m = g.execute(m, "d")
    assert m.dl[3] == 1                     # a response without deadline keeps the finite one
    g3 = TG(["d", "c", "b"], ["d *-> b", "c *->2 b"])
    m3 = g3.execute(g3.m0, "d")
    assert m3.dl[2] is None                 # pending without deadline
    m3 = g3.execute(m3, "c")
    assert m3.dl[2] == 2                    # a finite deadline bounds an unbounded one
    # self-response re-arms the event's own deadline
    g2 = TG(["a"], ["a *->2 a"])
    m2 = g2.execute(g2.m0, "a")
    assert m2.dl == (2,)
    m2 = g2.execute(g2.execute(m2, TICK), "a")
    assert m2.dl == (2,)


def test_clock_cap_keeps_reach_finite_hand_computed():
    # a ->*2 b: markings ex={} ; ex={a} with clk(a) in 0..2 ; ex={a,b} with clk(a) in 0..2  -> 1 + 3 + 3 = 7
    g = TG(["a", "b"], ["a ->*2 b"])
    r = reachable(g)
    assert len(r) == 7 and not r.truncated
    assert sorted((m.ex, m.clk) for m in r.markings) == sorted(
        [(0, (0, 0))] + [(1, (k, 0)) for k in range(3)] + [(3, (k, 0)) for k in range(3)])
    # c has no delayed condition: its clock is irrelevant and never stored (per-event cap 0) -> 7 * 2
    g3 = TG(["a", "b", "c"], ["a ->*2 b"])
    assert len(reachable(g3)) == 14
    # deadlines: a *->2 b: ex={} and ex={b} (2) + ex={a}, b pending with dl 2,1,0 (3) + ex={a,b} not pending (1)
    # + ex={a,b} with b pending again, dl 2,1,0 (3) = 9
    g4 = TG(["a", "b"], ["a *->2 b"])
    assert len(reachable(g4)) == 9
    for gg in (g, g3, g4):
        for m in reachable(gg).markings:
            assert all(0 <= c <= gg.max_delay for c in m.clk)
            assert all(d is None or 0 <= d <= (gg.max_deadline or 0) for d in m.dl)
        assert any(TICK in w for w in iter_runs(gg, 4))
        assert all(gg.is_run(w) for w in iter_runs(gg, 5))


def test_untimed_graph_never_ticks_and_reach_unchanged(release_dir):
    from harnex.upgrade import load_bundle
    b1, b2 = load_bundle(release_dir / "v1"), load_bundle(release_dir / "v2")
    for b, size in ((b1, 24), (b2, 28)):          # snapshot taken with the pre-timed engine
        g = b.graph
        assert not g.timed
        r = reachable(g)
        assert len(r) == size
        for k, m in enumerate(r.markings):
            assert len(m) == 3 and m.clk == () and m.dl == () and not m.timed
            assert TICK not in g.enabled_events(m)
            assert all(e != g.tick_idx for e, _ in r.edges[k])
        assert all(TICK not in w for w in iter_runs(g, 4))
        # an explicit tick is an always-enabled no-op on untimed graphs
        assert g.replay(["build", "tick", "tick"]).marking == g.replay(["build"]).marking
        assert set(g.describe(g.m0)) == {"executed", "pending", "included"}
        assert g.advance(g.m0, 100) == (g.m0, [])
    m = Marking(1, 2, 3)
    assert m == (1, 2, 3) and list(m) == [1, 2, 3] and Marking(1, 2, 3, (), ()) == m
    assert {m: 1}[Marking(1, 2, 3)] == 1


def test_spec_validation_and_json_roundtrip():
    with pytest.raises(DCRError, match="reserved"):
        graph_from_json({"events": ["tick", "a"]})
    for bad in ({"type": "condition", "src": "a", "dst": "b", "delay": -1},
                {"type": "condition", "src": "a", "dst": "b", "delay": 1.5},
                {"type": "response", "src": "a", "dst": "b", "deadline": -2},
                {"type": "response", "src": "a", "dst": "b", "delay": 1},
                {"type": "condition", "src": "a", "dst": "b", "deadline": 1}):
        with pytest.raises(DCRError):
            graph_from_json({"events": ["a", "b"], "relations": [bad]})
    with pytest.raises(DCRError):
        graph_from_json({"events": ["a"], "time_source": "sundial"})
    with pytest.raises(DCRError):
        graph_from_json({"events": ["a"], "time_unit": 0})
    d = {"name": "t", "events": ["a", "b", "c"], "time_unit": 60, "time_source": "steps",
         "relations": [{"type": "condition", "src": "a", "dst": "b", "delay": 2},
                       {"type": "response", "src": ["a", "c"], "dst": "b", "deadline": 3},
                       {"type": "include", "src": "a", "dst": "c"}],
         "marking0": {"executed": ["a"], "pending": ["b"], "elapsed": {"a": 1}, "deadlines": {"b": 2}}}
    g = graph_from_json(d)
    assert g.time_unit == 60 and g.time_source == "steps"
    assert g.m0.clk == (1, 0, 0) and g.m0.dl == (None, 2, None)
    g2 = graph_from_json(g.to_json())
    from harnex.refine import graph_hash
    assert g2.m0 == g.m0 and graph_hash(g2) == graph_hash(g)
    assert g2.to_json() == g.to_json()
    # the hash covers the constants
    d2 = copy.deepcopy(d)
    d2["relations"][0]["delay"] = 3
    assert graph_hash(graph_from_json(d2)) != graph_hash(g)
    # subprocess unfolding keeps delays/deadlines
    gs = graph_from_json({"events": ["start", "r"], "subprocesses": [{"name": "R", "events": ["r"], "instances": 2}],
                          "relations": [{"type": "response", "src": "start", "dst": "r", "deadline": 4}]})
    assert {(r.dst, r.deadline) for r in gs.relations} == {("R.1.r", 4), ("R.2.r", 4)}


def test_advance_reports_missed_and_keeps_deadline_zero():
    g = TG(["a", "b", "x"], ["a *->1 b", "x ->*3 b"], executed=["x"])
    m = g.execute(g.m0, "a")
    m2, missed = g.advance(m, 5)
    assert missed == ["b"] and m2.dl[1] == 0 and m2.clk[2] == 3        # elapsed times kept advancing
    m3, missed3 = g.advance(m, 1)
    assert missed3 == [] and m3.dl[1] == 0
    assert g.advance(m, 0) == (m, [])


def test_liveness_counts_deadline_dead_ends():
    # b must happen within 0 units after a but needs x executed 2 units before: after a, time is stuck and b
    # is never enabled -> no accepting marking reachable
    g = TG(["a", "b", "x"], ["a *->0 b", "x ->*2 b"], executed=["x"])
    lv = liveness(g)
    assert not lv.ok and lv.livelocks and lv.livelocks[0] == ["a"]       # a stays enabled (self-loop): livelock
    # under earliest-deadline-wins a late re-execution of x cannot be rescued by a new response from a,
    # so x must run at most once more (self-exclusion) for the graph to be live
    g_ok = TG(["a", "b", "x"], ["a *->3 b", "x ->*2 b", "x ->% x"], executed=["x"])
    assert liveness(g_ok).ok


def test_lint_and_cli_report_timing(tmp_path, capsys, release_dir):
    from harnex.cli import main
    from harnex.dcr import lint
    g = TG(["a", "b"], ["a ->*2 b", "a *->1 b"], excluded=["a"])
    res = lint(g)
    assert res["timed"] and res["time_constants"] == {"max_delay": 2, "max_deadline": 1}
    assert any("initially excluded" in w for w in res["timing_warnings"])
    assert any("needs a executed 2 units before" in w for w in res["timing_warnings"])
    p = tmp_path / "spec.dcr.json"
    p.write_text(json.dumps(g.to_json()), encoding="utf-8")
    main(["lint", str(p)])
    out = json.loads(capsys.readouterr().out)
    assert out["timed"] is True and out["time_constants"]["max_delay"] == 2
    main(["lint", str(release_dir / "v2" / "spec.dcr.json")])
    out = json.loads(capsys.readouterr().out)
    assert out["timed"] is False and out["reach_size"] == 28
    main(["check", "--upgrade", str(release_dir / "upgrades" / "v1_to_v2.json"), "--format", "json"])
    out = json.loads(capsys.readouterr().out)
    assert out["timed"] is False and out["classification"] == "conformant"
    assert out["time_constants"]["new"] == {"max_delay": 0, "max_deadline": None}


# ============================================================== refinement
def test_tightening_deadline_conformant_loosening_relaxation():
    g = TG(["a", "b"], ["a *->3 b"])
    tight = TG(["a", "b"], ["a *->1 b"])
    loose = TG(["a", "b"], ["a *->5 b"])
    assert refines(tight, g).holds
    r = refines(loose, g)
    assert not r.holds and r.kind == "run" and r.counterexample[-1] == TICK
    assert r.counterexample == ["a", "tick", "tick", "tick", "tick"] and "deadline expired" in r.reason
    assert refines(g, loose).holds                                   # the inverse: relaxation
    # dropping the deadline altogether (untimed G') is a relaxation too
    untimed = TG(["a", "b"], ["a *-> b"])
    assert not untimed.timed
    ru = refines(untimed, g)
    assert not ru.holds and ru.counterexample[-1] == TICK and refines(g, untimed).holds
    # adding a deadline to an untimed spec is a tightening
    assert refines(g, untimed).holds and not refines(untimed, g).holds


def test_delay_increase_conformant_decrease_relaxation():
    g = TG(["a", "b"], ["a ->*1 b"])
    slower = TG(["a", "b"], ["a ->*3 b"])
    faster = TG(["a", "b"], ["a ->*0 b"])
    assert refines(slower, g).holds
    r = refines(faster, g)
    assert not r.holds and r.counterexample == ["a", "b"]
    assert refines(g, faster).holds


def test_upgrade_classification_and_structural_timed():
    g = TG(["a", "b"], ["a *->3 b"])
    old = bundle(g)
    for gp, cls in ((TG(["a", "b"], ["a *->1 b"]), CONFORMANT), (TG(["a", "b"], ["a *->5 b"]), RELAXATION)):
        new = bundle(gp)
        up = Upgrade("u", Correspondence.from_json([]), {})
        # a changed constant on an old relation is not a structural extension: full exploration decides
        assert check_structural(old, new, up)[0] is False
        assert structural_graph(gp, g)[0] is False
        rep = check_upgrade(old, new, up)
        assert rep.classification == cls and rep.fast_path is None
        j = rep.to_json()
        assert j["timed"] is True and j["time_constants"]["new"]["max_deadline"] in (1, 5)
        if cls == RELAXATION:
            assert rep.o3.counterexample[-1] == TICK
    # a changed constant counts as a changed relation, also between untimed and timed graphs
    assert structural_graph(TG(["a", "b"], ["a *->1 b"]), TG(["a", "b"], ["a *-> b"]))[0] is False
    # fresh events with responses (any deadline) and delayed conditions into old events are extensions
    gp = TG(["a", "b", "x"], ["a *->3 b", "a *->2 x", "x *->1 b", "x ->*2 a"])
    ok, why = structural_graph(gp, g)
    assert ok, why
    assert refines(gp, g).holds
    # an include from a fresh event into an old one is not
    assert structural_graph(TG(["a", "b", "x"], ["a *->3 b", "x ->+ b"]), g)[0] is False


def test_structural_extension_sound_on_random_timed_graphs():
    import random
    rng = random.Random(2026)
    rel_kinds = ["->*", "*->", "->+", "->%", "-><>"]
    checked = 0
    for _ in range(150):
        ev = ["a", "b", "c"]
        rels = []
        for _ in range(rng.randint(1, 4)):
            s, t = rng.choice(ev), rng.choice(ev)
            k = rng.choice(rel_kinds)
            c = rng.randint(0, 2)
            rels.append(f"{s} {k}{c if (k in ('->*', '*->') and c) else ''} {t}")
        try:
            g = TG(ev, rels)
        except Exception:
            continue
        fresh = []
        for _ in range(rng.randint(1, 3)):
            s, t = rng.choice(ev), "x"
            if rng.random() < 0.5:
                s, t = "x", rng.choice(ev)
                k = rng.choice(["->*", "*->", "-><>"])      # no include/exclude from fresh into old
            else:
                k = rng.choice(rel_kinds)
            c = rng.randint(0, 2)
            fresh.append(f"{s} {k}{c if (k in ('->*', '*->') and c) else ''} {t}")
        try:
            gp = TG(ev + ["x"], rels + fresh)
        except Exception:
            continue
        ok, why = structural_graph(gp, g)
        assert ok, why
        assert refines(gp, g).holds, (rels, fresh)
        checked += 1
    assert checked >= 50


def test_certificate_roundtrip_timed_and_composition():
    g0 = TG(["a", "b", "c"], ["a *->3 b", "b ->*1 c"])
    g1 = TG(["a", "b", "c"], ["a *->2 b", "b ->*2 c"])
    g2 = TG(["a", "b", "c", "x"], ["a *->1 b", "b ->*2 c", "x ->*1 a"], executed=["x"])
    r10 = refines(g1, g0, certificate=True)
    r21 = refines(g2, g1, certificate=True)
    assert r10.holds and r21.holds
    c10, c21 = r10.certificate, r21.certificate
    assert all(len(p[0]) == 5 and len(p[1]) == 5 for p in c10["pairs"])
    c10j = json.loads(json.dumps(c10))
    assert verify_certificate(g1, g0, c10j).ok and verify_certificate(g2, g1, c21).ok
    # tampering: remove the tick successor of the pair reached by 'a' -> closure fails on tick
    pa = (g1.execute(g1.m0, "a"), g0.execute(g0.m0, "a"))
    succ = [list(g1.tick(pa[0])), list(g0.tick(pa[1]))]
    succ_j = json.loads(json.dumps(succ))
    bad = copy.deepcopy(c10j)
    bad["pairs"] = [p for p in bad["pairs"] if p != succ_j]
    assert len(bad["pairs"]) == len(c10j["pairs"]) - 1
    res = verify_certificate(g1, g0, bad)
    assert not res.ok and res.reason == "closure: successor by 'tick' missing"
    # non-canonical marking (clock beyond the cap) is rejected
    bad2 = copy.deepcopy(c10j)
    p = copy.deepcopy(bad2["pairs"][0])
    p[0][3] = [9, 9, 9]
    bad2["pairs"].append(p)
    assert verify_certificate(g1, g0, bad2).reason.startswith("malformed")
    # a certificate for a different deadline does not verify (hash and closure)
    assert not verify_certificate(TG(["a", "b", "c"], ["a *->1 b", "b ->*2 c"]), g0, c10j).ok
    c20 = compose_certificates(c10j, c21)
    assert verify_certificate(g2, g0, json.loads(json.dumps(c20))).ok
    assert refines(g2, g0).holds


def _rand_timed_graph(rng: random.Random, E, density, maxk=3) -> dict:
    rels = []
    for t in ("condition", "response", "include", "exclude", "milestone"):
        for a in E:
            for b in E:
                if rng.random() < density / 2.5:
                    r = {"type": t, "src": a, "dst": b}
                    if t == "condition" and rng.random() < 0.5:
                        r["delay"] = rng.randint(0, maxk)
                    if t == "response" and rng.random() < 0.5:
                        r["deadline"] = rng.randint(0, maxk)
                    rels.append(r)
    return {"events": list(E), "relations": rels,
            "marking0": {"excluded": [e for e in E if rng.random() < 0.2],
                         "pending": [e for e in E if rng.random() < 0.1]}}


def random_timed_pair(rng: random.Random):
    """Small random timed pair (G', G): independent, or G' = G with re-drawn delays/deadlines (and a fresh event)."""
    n = rng.randint(2, 4)
    E = [chr(97 + i) for i in range(n)]
    gj = _rand_timed_graph(rng, E, rng.choice([0.25, 0.4]))
    if rng.random() < 0.35:
        gpj = _rand_timed_graph(rng, E, rng.choice([0.25, 0.4]))
    else:
        gpj = copy.deepcopy(gj)
        for r in gpj["relations"]:
            if r["type"] == "condition" and rng.random() < 0.5:
                r["delay"] = rng.randint(0, 3)
            if r["type"] == "response" and rng.random() < 0.5:
                if rng.random() < 0.3:
                    r.pop("deadline", None)
                else:
                    r["deadline"] = rng.randint(0, 3)
        if rng.random() < 0.3 and n < 4:
            gpj["events"].append("x")
            gpj["relations"].append({"type": rng.choice(["condition", "response", "milestone"]),
                                     "src": "x", "dst": rng.choice(E), "delay": 0})
    return graph_from_json(gpj), graph_from_json(gj)


def _really_violates(gp, g, w):
    eta = normalize_eta(gp, g)
    rp = gp.replay(w)
    assert rp.ok, "counterexample must be a run of G'"
    rr = g.replay(project(w, eta))
    return (not rr.ok) or (gp.accepting(rp.marking) and not g.accepting(rr.marking))


def test_random_timed_pairs_bfs_agrees_with_oracle():
    rng = random.Random(2027_21)
    holds = fails = tick_cex = 0
    for _ in range(150):
        gp, g = random_timed_pair(rng)
        r = refines(gp, g, certificate=True)
        o = language_inclusion_bounded(gp, g, bound=None, prune=True)
        assert o.complete
        assert r.holds == o.holds, (gp.to_json(), g.to_json(), r.counterexample, o.counterexample)
        if r.holds:
            holds += 1
            assert verify_certificate(gp, g, json.loads(json.dumps(r.certificate))).ok
        else:
            fails += 1
            assert len(r.counterexample) == len(o.counterexample)
            assert _really_violates(gp, g, r.counterexample) and _really_violates(gp, g, o.counterexample)
            tick_cex += r.counterexample[-1:] == [TICK]
    assert holds >= 30 and fails >= 30 and tick_cex >= 3, (holds, fails, tick_cex)


# ============================================================== enforcement (fake clock)
def test_enforcer_missed_deadline_recorded_stop_refused_then_allowed(tmp_path):
    g = TG(["a", "b"], ["a *->2 b"], time_unit=10.0)
    b = bundle(g)
    clk = FakeClock(100.0)
    enf = Enforcer(g, b.mapping, b.harness, state_dir=tmp_path, clock=clk)
    d = enf.pre_tool_use("s", Call("do_a", {}))
    assert d.allow and d.missed == [] and "missed" not in d.to_json()
    clk.t = 115.0                                    # 1 unit
    d = enf.stop("s")
    assert not d.allow and d.pending == ["b"]
    s = enf.session("s")
    assert s.marking.dl == (None, 1) and s.last_time == 110.0
    clk.t = 145.0                                    # 3 more units: 1 -> 0, then the deadline is missed
    d = enf.pre_tool_use("s", Call("look", {}))
    assert d.allow and d.missed == ["b"] and "deadline missed" in d.reason and d.to_json()["missed"] == ["b"]
    s = enf.session("s")
    assert s.violations == [{"kind": "deadline_missed", "event": "b", "ts": 145.0}]
    assert s.overdue == ["b"] and s.marking.dl == (None, 0)
    assert s.log[-1]["ts"] == 145.0                  # log entries keep "ts"
    clk.t = 300.0
    d = enf.stop("s")                                # still pending: refused, no duplicate report
    assert not d.allow and d.missed == [] and "overdue=['b']" in d.reason
    assert len(enf.session("s").violations) == 1
    assert enf.pre_tool_use("s", Call("do_b", {})).allow
    assert enf.session("s").overdue == []
    assert enf.stop("s").allow
    raw = json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))
    assert raw["last_time"] == 300.0 and raw["marking"]["deadlines"] == {}


def test_enforcer_delay_by_wall_clock():
    g = TG(["a", "b"], ["a ->*3 b"], time_unit=60.0)
    b = bundle(g)
    clk = FakeClock(0.0)
    enf = Enforcer(g, b.mapping, b.harness, clock=clk)
    assert enf.pre_tool_use("s", Call("do_a", {})).allow
    clk.t = 120.0
    d = enf.pre_tool_use("s", Call("do_b", {}))
    assert not d.allow and "executed only 2 time unit(s) ago; 3 required (wait 1 more unit(s) of 60 s)" in d.reason
    assert d.blocking["delayed_conditions"] == [{"event": "a", "delay": 3, "elapsed": 2}]
    assert "tick" not in d.enabled
    clk.t = 179.0                                   # fractional remainder kept: still 2 units
    assert not enf.pre_tool_use("s", Call("do_b", {})).allow
    clk.t = 185.0
    assert enf.pre_tool_use("s", Call("do_b", {})).allow


def test_enforcer_time_source_steps():
    g = TG(["a", "b", "c"], ["a *->1 b"], time_source="steps")
    b = bundle(g)
    clk = FakeClock(0.0)
    enf = Enforcer(g, b.mapping, b.harness, clock=clk)
    assert enf.pre_tool_use("s", Call("do_a", {})).allow          # a, tick: b has 0 left
    clk.t = 10_000.0                                              # wall clock ignored
    assert enf.session("s").marking.dl == (None, 0, None)
    d = enf.pre_tool_use("s", Call("do_c", {}))                   # c, tick: missed
    assert d.allow and d.missed == ["b"]
    g2 = TG(["a", "b", "c"], ["a *->1 b"], time_source="steps")
    enf2 = Enforcer(g2, b.mapping, b.harness, clock=clk)
    enf2.pre_tool_use("s", Call("do_a", {}))
    assert enf2.pre_tool_use("s", Call("do_b", {})).missed == []


def test_hook_adapter_logs_missed_deadline(tmp_path, monkeypatch):
    import time as _time
    from harnex.hooks import claude_code
    g = TG(["a", "b"], ["a *->1 b"], name="timed")
    b = bundle(g)
    (tmp_path / "spec.dcr.json").write_text(json.dumps(g.to_json()), encoding="utf-8")
    (tmp_path / "mapping.json").write_text(json.dumps(b.mapping.to_json()), encoding="utf-8")
    (tmp_path / "harness.json").write_text(json.dumps({"tools": [{"name": "do_a"}, {"name": "do_b"},
                                                                 {"name": "look", "effect": "none"}]}),
                                           encoding="utf-8")
    env = {"HARNEX_BUNDLE": str(tmp_path), "HARNEX_STATE_DIR": str(tmp_path / "state")}
    now = [1000.0]
    monkeypatch.setattr(_time, "time", lambda: now[0])
    pre = {"hook_event_name": "PreToolUse", "session_id": "h", "tool_input": {}}
    out, rec = claude_code.handle(dict(pre, tool_name="do_a"), env)
    assert out["hookSpecificOutput"]["permissionDecision"] == "allow" and "deadline_missed" not in rec
    now[0] = 1005.0
    out, rec = claude_code.handle(dict(pre, tool_name="look"), env)
    assert rec["deadline_missed"] == ["b"]
    out, rec = claude_code.handle({"hook_event_name": "Stop", "session_id": "h"}, env)
    assert out["decision"] == "block" and "deadline_missed" not in rec


# ============================================================== migration with timestamps
def _session(g: Graph, b: Bundle, steps: list[tuple[float, str]], sid="s") -> Session:
    clk = FakeClock(steps[0][0] if steps else 0.0)
    enf = Enforcer(g, b.mapping, b.harness, clock=clk)
    for t, tool in steps:
        clk.t = t
        assert enf.pre_tool_use(sid, Call(tool, {})).allow, tool
    return enf.session(sid)


def test_migration_timestamps_missed_deadline_quarantined_by_s2_only():
    old_g = TG(["a", "b", "c"], ["a *-> b"])                  # untimed: b eventually
    new_g = TG(["a", "b", "c"], ["a *->2 b"])                 # timed: b within 2 units
    ob, nb = bundle(old_g), bundle(new_g)
    rho = Correspondence.from_json([])
    s = _session(old_g, ob, [(0.0, "do_a"), (5.0, "do_c")])
    res = {st: migrate(s, old_g, ob.mapping, ob.harness, new_g, nb.mapping, nb.harness, rho, {}, st)
           for st in (S0, S1, S2, S3)}
    r2 = res[S2]
    assert r2.status == "non_migratable" and not r2.replayable and "deadline expired" in r2.reason
    assert r2.ticks == [0, 5, 0] and r2.timed_word == ["a"] + [TICK] * 5 + ["c"]
    for st in (S0, S1, S3):
        assert res[st].status == "migrated", st
        assert res[st].obligations_lost is None                # no reference marking (not replayable)
    assert res[S3].missed == ["b"] and "deadlines missed" in res[S3].reason
    assert res[S3].session.overdue == ["b"]
    assert any(v.get("kind") == "deadline_missed" for v in res[S3].session.violations)
    assert res[S1].marking.dl == (None, None, None)          # untimed old marking: no deadline to copy
    assert res[S1].missed is None and "missed" not in res[S1].to_json(new_g)
    # same history with a short gap: replayable, deadline 2 - 1 = 1 left after migration
    s_ok = _session(old_g, ob, [(0.0, "do_a"), (1.0, "do_c")])
    ok = migrate(s_ok, old_g, ob.mapping, ob.harness, new_g, nb.mapping, nb.harness, rho, {}, S2)
    assert ok.status == "migrated" and ok.ticks == [0, 1, 0]
    assert ok.marking.dl[1] == 1 and ok.session.last_time == 1.0
    assert [x["ts"] for x in ok.session.log] == [0.0, 1.0]
    j = ok.to_json(new_g)
    assert j["timed_word"] == ["a", "tick", "c"] and j["marking"]["deadlines"] == {"b": 1}
    # the next hook advances from the migrated session's last_time
    clk = FakeClock(3.5)
    enf = Enforcer(new_g, nb.mapping, nb.harness, clock=clk)
    enf.put_session(ok.session)
    d = enf.pre_tool_use("s", Call("look", {}))
    assert d.missed == ["b"]


def test_migration_untimed_result_has_no_timed_keys(release_dir):
    from harnex.upgrade import load_bundle
    b1, b2 = load_bundle(release_dir / "v1"), load_bundle(release_dir / "v2")
    with open(release_dir / "sessions" / "inflight.json", encoding="utf-8") as f:
        s = Session.from_json(json.load(f), b1.graph)
    from harnex.upgrade import load_upgrade
    up = load_upgrade(release_dir / "upgrades" / "v1_to_v2.json")
    r = migrate(s, b1.graph, b1.mapping, b1.harness, b2.graph, b2.mapping, b2.harness, up.rho, up.eta, S2)
    j = r.to_json(b2.graph)
    assert not ({"timed_word", "ticks", "missed", "time_warnings"} & set(j))
    assert "last_time" not in r.session.to_json(b2.graph)


def test_migration_time_source_steps_and_missing_timestamps():
    old_g = TG(["a", "b", "c"], ["a *-> b"])
    ob = bundle(old_g)
    rho = Correspondence.from_json([])
    s = _session(old_g, ob, [(0.0, "do_a"), (0.0, "do_c")])
    for x in s.log:
        x.pop("ts")
    tight = TG(["a", "b", "c"], ["a *->1 b"], time_source="steps")       # a, tick, c, tick -> expired
    nb = bundle(tight)
    r = migrate(s, old_g, ob.mapping, ob.harness, tight, nb.mapping, nb.harness, rho, {}, S2)
    assert r.timed_word == ["a", TICK, "c", TICK] and r.ticks == [0, 1, 1]
    assert r.status == "non_migratable"
    loose = TG(["a", "b", "c"], ["a *->2 b"], time_source="steps")
    nb2 = bundle(loose)
    r2 = migrate(s, old_g, ob.mapping, ob.harness, loose, nb2.mapping, nb2.harness, rho, {}, S2)
    assert r2.status == "migrated" and r2.marking.dl[1] == 0
    # time_source "timestamps" but no timestamps in the log: no ticks, with a warning
    ts_g = TG(["a", "b", "c"], ["a *->1 b"])
    nb3 = bundle(ts_g)
    r3 = migrate(s, old_g, ob.mapping, ob.harness, ts_g, nb3.mapping, nb3.harness, rho, {}, S2)
    assert r3.status == "migrated" and r3.ticks == [0, 0, 0] and r3.time_warnings


def test_migration_s1_copies_elapsed_and_deadlines_by_name():
    old_g = TG(["a", "b", "c"], ["a *->5 b", "a ->*3 c"])
    new_g = TG(["a", "b", "c", "z"], ["a *->4 b", "a ->*2 c"])
    ob, nb = bundle(old_g), bundle(new_g)
    s = _session(old_g, ob, [(0.0, "do_a"), (2.0, "look")])
    assert s.marking.clk[0] == 2 and s.marking.dl[1] == 3
    r = migrate(s, old_g, ob.mapping, ob.harness, new_g, nb.mapping, nb.harness, Correspondence.from_json([]), {}, S1)
    assert r.status == "migrated" and r.marking.clk[0] == 2 and r.marking.dl[1] == 3     # naive copy
    # S2 replays the history with the timestamps under the new constants: a, tick, tick -> b has 4 - 2 left
    r2 = migrate(s, old_g, ob.mapping, ob.harness, new_g, nb.mapping, nb.harness, Correspondence.from_json([]), {}, S2)
    assert r2.status == "migrated" and r2.timed_word == ["a", TICK, TICK] and r2.ticks == [0, 2]
    assert r2.marking.clk[0] == 2 and r2.marking.dl[1] == 2
    # S1 relative to the reference: no obligation lost, no spurious block (deadline values differ though)
    r1 = migrate(s, old_g, ob.mapping, ob.harness, new_g, nb.mapping, nb.harness, Correspondence.from_json([]), {}, S1)
    assert r1.obligations_lost == [] and r1.spurious_blocks == []


def test_check_upgrade_uses_structural_shortcut_on_timed_extension():
    """A timed structural extension is decided by the shortcut (fast_path set) with the same verdict as
    full exploration (regression for the guard that routed every timed graph to exploration)."""
    g = TG(["a", "b"], ["a *->3 b"])
    gp = TG(["a", "b", "x"], ["a *->3 b", "a *->2 x", "x *->1 b"])
    old, new = bundle(g), bundle(gp)
    up = Upgrade("u", Correspondence.from_json([]), {})
    ok, why = check_structural(old, new, up)
    assert ok, why
    rep = check_upgrade(old, new, up)
    assert rep.classification == CONFORMANT and rep.fast_path is not None
    full = check_upgrade(old, new, up, use_structural=False) if "use_structural" in check_upgrade.__code__.co_varnames else None
    if full is not None:
        assert full.classification == CONFORMANT


# ============================================================== structural shortcut and initial deadlines (audit 3, F1)
def _dl0_pair():
    """G: a is pending with deadline 0, so no time may pass before a.  G': the same graph, a pending without a
    deadline.  A time step is the first letter of a run of G' and of no run of G."""
    rels = [Relation("response", "b", "a", deadline=5)]
    g = Graph(["a", "b"], rels, name="G")
    g.initial = g.marking([], ["a"], ["a", "b"], deadlines={"a": 0})
    gp = Graph(["a", "b"], rels, name="G2")
    gp.initial = gp.marking([], ["a"], ["a", "b"])
    return g, gp


def test_initial_deadline_zero_is_not_the_same_as_no_deadline():
    g, gp = _dl0_pair()
    assert g.describe(g.m0)["deadlines"] == {"a": 0} and gp.describe(gp.m0)["deadlines"] == {}
    assert graph_from_json(g.to_json()).m0 == g.m0 != gp.m0            # the JSON form keeps the deadline 0
    assert not g.tick_enabled(g.m0) and gp.tick_enabled(gp.m0)
    r = refines(gp, g, {})
    assert not r.holds and r.counterexample == [TICK]
    assert not language_inclusion_bounded(gp, g, {}, None).holds        # the independent oracle agrees
    ok, why = structural_graph(gp, g)
    assert not ok and "deadlines" in why
    assert not structural_graph(g, gp)[0]                               # in the other direction as well
    assert refines(g, gp, {}).holds                                     # (there the full check accepts)
    up = Upgrade("u", Correspondence.from_json([]), {})
    for full in (False, True):
        rep = check_upgrade(bundle(g), bundle(gp), up, full=full)
        assert rep.classification == RELAXATION and rep.fast_path is None
        assert not any("INTERNAL" in w for w in rep.warnings)
    # an elapsed time 0 is still the same as none, and equal deadlines 0 are still an extension
    g2 = Graph(["a", "b"], [Relation("response", "b", "a", deadline=5)], name="G3")
    g2.initial = g2.marking([], ["a"], ["a", "b"], deadlines={"a": 0})
    assert structural_graph(g2, g) == (True, "G' is a structural extension of G")
    h = TG(["a", "b"], ["a ->*2 b"], executed=["a"])
    hp = TG(["a", "b", "x"], ["a ->*2 b", "a ->*3 x"], executed=["a"])
    assert structural_graph(hp, h)[0] and refines(hp, h).holds


def test_new_monitor_shows_the_run_that_the_shortcut_used_to_accept():
    """The word behind the audit's reproduction: after one time unit the monitor of G' admits a without a miss."""
    g, gp = _dl0_pair()
    clk = FakeClock(0.0)
    b = bundle(gp)
    enf = Enforcer(gp, b.mapping, b.harness, clock=clk)
    enf.pre_tool_use("s", Call("look", {}))
    clk.t = 1.5
    d = enf.pre_tool_use("s", Call("do_a", {}))
    assert d.allow and not d.missed and not enf.session("s").violations
    assert gp.replay([TICK, "a"]).ok and not g.replay([TICK, "a"]).ok


def test_structural_shortcut_never_accepts_what_refinement_rejects_random():
    """Random pairs with initial elapsed times and deadlines (0 included) on old events, changed in half of the
    pairs.  Whenever the structural condition accepts, the joint exploration accepts."""
    rng = random.Random(2027_12_31)
    accepted = rejected_dl0 = 0
    for _ in range(1500):
        evs = ["a", "b", "c"]

        def rr(src, dst):
            t = rng.choice(["condition", "response", "include", "exclude", "milestone"])
            x, y = rng.choice(src), rng.choice(dst)
            if t == "condition":
                return Relation(t, x, y, delay=rng.choice([0, 0, 1, 2]))
            if t == "response":
                return Relation(t, x, y, deadline=rng.choice([None, 0, 1, 2]))
            return Relation(t, x, y)

        rels = [rr(evs, evs) for _ in range(rng.randint(1, 5))]
        src = rng.choice(["timestamps", "steps"])
        g = Graph(evs, rels, name="G", time_source=src)
        exe = [e for e in evs if rng.random() < 0.25]
        pen = [e for e in evs if rng.random() < 0.3]
        inc = [e for e in evs if rng.random() < 0.85]
        el = {e: rng.choice([0, 1, 2]) for e in exe}
        dl = {e: rng.choice([None, 0, 1, 2]) for e in pen}
        g.initial = g.marking(exe, pen, inc, el, dl)
        evs2 = evs + ["f", "h"]
        rels2 = list(rels) + [rr(evs2, evs2) for _ in range(rng.randint(0, 4))]
        rels2 = [r for r in rels2 if not (r.src in evs and r.dst in evs) or r in rels]
        gp = Graph(evs2, rels2, name="G2", time_source=src)
        el2, dl2 = dict(el), dict(dl)
        if rng.random() < 0.5:
            for e in list(dl2):
                if rng.random() < 0.5:
                    dl2[e] = rng.choice([None, 0, 1, 2])
            for e in list(el2):
                if rng.random() < 0.5:
                    el2[e] = rng.choice([0, 1, 2])
        inc2 = inc + [e for e in ("f", "h") if rng.random() < 0.8]
        exe2 = exe + [e for e in ("f", "h") if rng.random() < 0.2]
        gp.initial = gp.marking(exe2, pen, inc2, {**el2, **{e: rng.choice([0, 1]) for e in exe2 if e not in el2}},
                                dl2)
        ok, _ = structural_graph(gp, g)
        d0, d1 = g.describe(g.m0).get("deadlines", {}), gp.describe(gp.m0).get("deadlines", {})
        zero_vs_none = any((d0.get(e) == 0) != (d1.get(e) == 0) and None in (d0.get(e), d1.get(e)) for e in pen)
        if not ok:
            rejected_dl0 += zero_vs_none
            continue
        accepted += 1
        assert not zero_vs_none
        r = refines(gp, g, {})
        assert r.holds, (g.to_json(), gp.to_json(), r.counterexample, r.reason)
    assert accepted >= 500 and rejected_dl0 >= 10
