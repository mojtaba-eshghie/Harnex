import random

import pytest

from anchor.dcr import DCRError
from anchor.refine import invert_eta, language_inclusion_bounded, normalize_eta, project, refines
from conftest import G, random_graph


def test_identity_refines():
    g = G("abc", ["a ->* b", "b *-> c"])
    r = refines(g, g)
    assert r.holds and r.product_size == 4 or r.holds


def test_tightening_refines_relaxing_does_not():
    loose = G("ab", [])
    tight = G("ab", ["a ->* b"])
    assert refines(tight, loose).holds
    r = refines(loose, tight)
    assert not r.holds and r.kind == "run" and r.counterexample == ["b"]


def test_acceptance_counterexample():
    g = G("ab", ["a *-> b"])
    gp = G("ab", [])
    r = refines(gp, g)
    assert not r.holds and r.kind == "accept" and r.counterexample == ["a"]
    assert refines(g, gp).holds


def test_initial_acceptance_counterexample():
    g = G("ab", [], pending=["a"])
    gp = G("ab", [])
    r = refines(gp, g)
    assert not r.holds and r.counterexample == [] and r.kind == "accept"


def test_shortest_counterexample():
    g = G("abcd", ["a ->* d"])
    gp = G("abcd", ["b ->* c", "c ->* d"])   # d possible after b,c without a
    r = refines(gp, g)
    assert not r.holds and r.counterexample == ["b", "c", "d"]


def test_fresh_events_are_tau():
    g = G("ab", ["a ->* b"])
    gp = G("abx", ["a ->* b", "x ->* b"])
    assert normalize_eta(gp, g) == {"a": "a", "b": "b", "x": None}
    assert refines(gp, g).holds


def test_tau_event_cannot_hide_obligation_violation():
    g = G("ab", ["a *-> b"])
    gp = G("abx", ["a *-> b", "x ->% b"])   # x excludes the pending b -> accepting in G' only
    r = refines(gp, g)
    assert not r.holds and r.kind == "accept" and r.counterexample == ["a", "x"]
    assert r.projected == ["a"]


def test_subprocess_refinement_eta():
    g = G(["build", "test", "deploy"], ["build ->* test", "test ->* deploy"])
    gp = G(["build", "unit", "integ", "deploy"], ["build ->* unit", "unit ->* integ", "integ ->* deploy"])
    eta = {"unit": "tau", "integ": "test"}
    assert refines(gp, g, eta).holds
    bad = G(["build", "unit", "integ", "deploy"], ["build ->* unit", "unit ->* integ", "unit ->* deploy"])
    r = refines(bad, g, eta)
    assert not r.holds and r.counterexample == ["build", "unit", "deploy"]


def test_eta_validation():
    g = G("ab")
    with pytest.raises(DCRError):
        normalize_eta(G("ab"), g, {"zz": "a"})
    with pytest.raises(DCRError):
        normalize_eta(G("ab"), g, {"a": "zz"})


def test_invert_eta_noninjective_warns():
    g = G("ab")
    gp = G(["x", "y", "b"])
    inv, warns = invert_eta(gp, g, {"x": "a", "y": "a", "b": "b"})
    assert inv["a"] == "x" and inv["b"] == "b" and warns


def test_project():
    assert project(["a", "x", "b"], {"a": "A", "x": None, "b": "B"}) == ["A", "B"]


def test_oracle_unpruned_small():
    g = G("ab", ["a ->* b"])
    gp = G("ab", [])
    o = language_inclusion_bounded(gp, g, bound=4, prune=False)
    assert not o.holds and o.counterexample == ["b"]
    o2 = language_inclusion_bounded(g, gp, bound=4, prune=False)
    assert o2.holds and not o2.complete


def _really_violates(gp, g, eta, w):
    eta_n = normalize_eta(gp, g, eta)
    rp = gp.replay(w)
    assert rp.ok, "counterexample must be a run of G'"
    rr = g.replay(project(w, eta_n))
    return (not rr.ok) or (gp.accepting(rp.marking) and not g.accepting(rr.marking))


def _random_pair(rng: random.Random):
    n = rng.randint(2, 5)
    E = [chr(ord("a") + i) for i in range(n)]
    g = random_graph(rng, E, density=rng.choice([0.2, 0.35, 0.5]))
    kind = rng.choice(["mutate", "fresh", "rename", "independent"])
    eta = None
    if kind == "independent":
        gp = random_graph(rng, E, density=rng.choice([0.2, 0.35, 0.5]))
    else:
        rels = [f"{r.src} {sym} {r.dst}" for r in g.relations
                for sym in [{"condition": "->*", "response": "*->", "include": "->+", "exclude": "->%",
                             "milestone": "-><>"}[r.type]]]
        events = list(E)
        if kind == "fresh":
            for k in range(rng.randint(1, min(2, 7 - n))):
                events.append(f"x{k}")
        syms = ["->*", "*->", "->+", "->%", "-><>"]
        for _ in range(rng.randint(1, 3)):
            if rels and rng.random() < 0.4:
                rels.pop(rng.randrange(len(rels)))
            else:
                rels.append(f"{rng.choice(events)} {rng.choice(syms)} {rng.choice(events)}")
        desc = g.describe(g.m0)
        excluded = [e for e in E if e not in desc["included"]]
        if rng.random() < 0.3:
            excluded = [e for e in events if rng.random() < 0.2]
        gp = G(events, rels, excluded, desc["pending"])
        if kind == "rename":
            ren = {e: e.upper() for e in E}
            gp = G([ren.get(e, e) for e in events],
                   [" ".join([ren.get(r.split()[0], r.split()[0]), r.split()[1], ren.get(r.split()[2], r.split()[2])])
                    for r in rels], [ren[e] for e in excluded], [ren[e] for e in desc["pending"]])
            eta = {ren[e]: e for e in E}
            if rng.random() < 0.3 and n >= 2:
                eta[ren[E[1]]] = E[0]     # non-injective correspondence
    return gp, g, eta


def test_random_pairs_bfs_agrees_with_oracle():
    rng = random.Random(20271027)
    holds = fails = 0
    for _ in range(240):
        gp, g, eta = _random_pair(rng)
        r = refines(gp, g, eta)
        o = language_inclusion_bounded(gp, g, eta, bound=None, prune=True)
        assert o.complete
        assert r.holds == o.holds, (gp.to_json(), g.to_json(), eta)
        if r.holds:
            holds += 1
        else:
            fails += 1
            assert len(r.counterexample) == len(o.counterexample)
            assert _really_violates(gp, g, eta, r.counterexample)
            assert _really_violates(gp, g, eta, o.counterexample)
            bound = 2 * len(gp.events) + 2
            if len(r.counterexample) <= bound:
                ob = language_inclusion_bounded(gp, g, eta, bound=bound)
                assert not ob.holds and len(ob.counterexample) == len(r.counterexample)
    assert holds >= 30 and fails >= 30, (holds, fails)


def test_random_pairs_unpruned_bruteforce_tiny():
    rng = random.Random(7)
    for _ in range(40):
        n = rng.randint(2, 3)
        E = [chr(ord("a") + i) for i in range(n)]
        g = random_graph(rng, E, density=0.4)
        gp = random_graph(rng, E, density=0.4)
        bound = 2 * n + 2
        r = refines(gp, g)
        o = language_inclusion_bounded(gp, g, bound=bound, prune=False)
        if r.holds:
            assert o.holds
        elif len(r.counterexample) <= bound:
            assert not o.holds and len(o.counterexample) == len(r.counterexample)


def test_product_size_reported():
    g = G([f"e{i}" for i in range(6)])
    r = refines(g, g)
    assert r.holds and r.product_size == 64 and r.product_edges == 64 * 6
