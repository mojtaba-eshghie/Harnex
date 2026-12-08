import json
import time

import pytest

from anchor.dcr import (DCRError, Marking, accepting_reachable, check_uncontrollable, graph_from_json, iter_runs,
                        lint, liveness, load_graph, reachable, to_dot)
from conftest import G


def test_condition_blocks_until_executed():
    g = G("ab", ["a ->* b"])
    m = g.m0
    assert not g.enabled(m, "b")
    assert g.enabled(m, "a")
    m = g.execute(m, "a")
    assert g.enabled(m, "b")
    assert g.blocking(g.m0, "b")["missing_conditions"] == ["a"]


def test_condition_stays_satisfied_after_once():
    g = G("ab", ["a ->* b"])
    assert g.is_run(["a", "b", "b", "a", "b"])


def test_excluded_condition_ignored():
    g = G("ab", ["a ->* b"], excluded=["a"])
    assert g.enabled(g.m0, "b")
    assert not g.enabled(g.m0, "a")


def test_condition_becomes_relevant_when_included():
    g = G("abc", ["a ->* b", "c ->+ a"], excluded=["a"])
    m = g.m0
    assert g.enabled(m, "b")
    m = g.execute(m, "c")
    assert not g.enabled(m, "b")


def test_response_makes_pending_and_execution_clears():
    g = G("ab", ["a *-> b"])
    m = g.execute(g.m0, "a")
    assert g.pending_included(m) == ["b"]
    assert not g.accepting(m)
    m = g.execute(m, "b")
    assert g.accepting(m)


def test_self_response_stays_pending():
    g = G("a", ["a *-> a"])
    m = g.execute(g.m0, "a")
    assert g.names(m.re) == ["a"]


def test_exclude_and_include():
    g = G("abc", ["a ->% b", "c ->+ b"])
    m = g.execute(g.m0, "a")
    assert not g.enabled(m, "b")
    assert g.blocking(m, "b")["excluded"]
    m = g.execute(m, "c")
    assert g.enabled(m, "b")


def test_include_wins_over_exclude():
    g = G("ab", ["a ->% b", "a ->+ b"], excluded=["b"])
    m = g.execute(g.m0, "a")
    assert g.enabled(m, "b")


def test_self_exclude_one_shot():
    g = G("a", ["a ->% a"])
    assert g.is_run(["a"]) and not g.is_run(["a", "a"])


def test_milestone_blocks_on_included_pending_only():
    g = G("abc", ["a -><> b", "c ->% a"], pending=["a"])
    m = g.m0
    assert not g.enabled(m, "b")
    assert g.blocking(m, "b")["blocking_milestones"] == ["a"]
    m2 = g.execute(m, "c")           # a excluded -> milestone ignored
    assert g.enabled(m2, "b")
    m3 = g.execute(m, "a")           # a executed -> no longer pending
    assert g.enabled(m3, "b")


def test_milestone_not_pending_does_not_block():
    g = G("ab", ["a -><> b"])
    assert g.enabled(g.m0, "b")


def test_excluded_pending_does_not_block_acceptance():
    g = G("ab", ["a ->% b"], pending=["b"])
    assert not g.accepting(g.m0)
    m = g.execute(g.m0, "a")
    assert g.accepting(m)
    assert g.names(m.re) == ["b"]    # still pending, but excluded


def test_execute_disabled_raises():
    g = G("ab", ["a ->* b"])
    with pytest.raises(DCRError):
        g.execute(g.m0, "b")
    with pytest.raises(DCRError):
        g.enabled(g.m0, "zzz")


def test_replay_reports_failure_position():
    g = G("ab", ["a ->* b"])
    r = g.replay(["b"])
    assert not r.ok and r.failed_at == 0
    r = g.replay(["a", "x"])
    assert not r.ok and r.failed_at == 1
    assert g.accepts(["a", "b"])


def test_hand_computed_marking_sequence():
    # build ->* test, test *-> notify, notify ->% build
    g = G(["build", "test", "notify"], ["build ->* test", "test *-> notify", "notify ->% build"])
    m = g.m0
    for e in ["build", "test"]:
        m = g.execute(m, e)
    assert g.describe(m) == {"executed": ["build", "test"], "pending": ["notify"],
                             "included": ["build", "test", "notify"]}
    m = g.execute(m, "notify")
    assert g.describe(m) == {"executed": ["build", "test", "notify"], "pending": [],
                             "included": ["test", "notify"]}
    assert g.enabled(m, "test")      # build excluded -> condition ignored


def test_json_roundtrip_and_aliases(tmp_path):
    d = {"name": "x", "events": ["a", {"id": "b", "label": "B", "roles": ["r"]}],
         "relations": [{"type": "->*", "src": "a", "dst": "b"}, {"type": "response", "src": ["a"], "dst": ["a", "b"]}],
         "marking0": {"excluded": ["b"]}}
    g = graph_from_json(d)
    assert g.labels["b"] == "B" and g.roles["b"] == ["r"]
    assert len(g.relations) == 3
    assert not (g.m0.inc >> 1) & 1
    p = tmp_path / "g.json"
    p.write_text(json.dumps(g.to_json()))
    g2 = load_graph(p)
    assert g2.events == g.events and g2.m0 == g.m0 and set(g2.relations) == set(g.relations)


def test_bad_relation_rejected():
    with pytest.raises(DCRError):
        graph_from_json({"events": ["a"], "relations": [{"type": "condition", "src": "a", "dst": "zz"}]})
    with pytest.raises(DCRError):
        graph_from_json({"events": ["a"], "relations": [{"type": "foo", "src": "a", "dst": "a"}]})


def test_subprocess_unfolding():
    d = {"events": ["start", "work", "done"],
         "relations": [{"type": "condition", "src": "start", "dst": "work"},
                       {"type": "response", "src": "work", "dst": "done"}],
         "subprocesses": [{"name": "S", "events": ["work", "done"], "instances": 2}]}
    g = graph_from_json(d)
    assert set(g.events) == {"start", "S.1.work", "S.1.done", "S.2.work", "S.2.done"}
    m = g.execute(g.m0, "start")
    m = g.execute(m, "S.2.work")
    assert g.pending_included(m) == ["S.2.done"]


def test_dot_export():
    g = G("ab", ["a ->* b", "a *-> b", "a ->+ b", "a ->% b", "a -><> b"], excluded=["b"])
    dot = to_dot(g)
    assert dot.startswith("digraph") and dot.count("->") >= 5 and "dashed" in dot


# ------------------------------------------------------------- reachability
def test_reachable_hand_count():
    # a ->% a (one-shot), b free: markings: {}, {a}, {b}, {a,b}  (inc changes with a)
    g = G("ab", ["a ->% a"])
    r = reachable(g)
    assert len(r) == 4


def test_reachable_matches_bruteforce_runs():
    g = G("abc", ["a ->* b", "b *-> c", "c ->% a"])
    r = reachable(g)
    ms = set()
    for w in iter_runs(g, 8):
        ms.add(g.replay(w).marking)
    assert ms == set(r.markings)
    for k, m in enumerate(r.markings):
        assert g.replay(r.path_to(k)).marking == m


def test_deadlock_detected():
    # a makes b pending and excludes itself; b blocked by condition c which is excluded-but-... use milestone
    g = G("ab", ["a *-> b", "a ->% a", "a ->% b"])   # b pending but excluded -> accepting, no deadlock
    assert liveness(g).ok
    g2 = G("abc", ["a *-> b", "c ->* b", "a ->% a", "a ->% c"])  # wait: c excluded -> condition ignored
    assert liveness(g2).ok
    g3 = G("ab", ["a *-> b", "a ->% a", "b -><> b"], excluded=[])
    # b pending, b milestone of itself: b blocked while b pending -> deadlock
    lv = liveness(g3)
    assert lv.deadlocks[0] == ["a"] and not lv.ok


def test_livelock_detected():
    # a -> b pending; b can never happen (condition c, c excluded? no: c included but c needs d excluded)
    # loop: x keeps toggling, b's condition c is never enabled
    g = G(["a", "b", "c", "x"], ["a *-> b", "c ->* b", "c ->* c", "a ->% a"])
    # c requires itself executed -> never enabled; b never enabled; x free -> livelock (not deadlock)
    lv = liveness(g)
    assert not lv.deadlocks
    assert lv.livelocks and lv.livelocks[0] == ["a"]
    assert not accepting_reachable(g, g.execute(g.m0, "a"))
    assert accepting_reachable(g, g.m0)


def test_initially_non_accepting_deadlock():
    g = G("a", ["a ->* a"], pending=["a"])
    lv = liveness(g)
    assert lv.deadlocks == [[]]


def test_lint_and_uncontrollable():
    g = G(["req", "res", "ok"], ["req ->* res", "res ->* ok"], uncontrollable=["res"])
    issues = check_uncontrollable(g)
    assert issues and issues[0]["event"] == "res" and issues[0]["witness"] == []
    rep = lint(g)
    assert not rep["ok"] and rep["reach_size"] == 4
    g2 = G(["a", "b"], ["a ->* b"], uncontrollable=["a"])
    assert check_uncontrollable(g2) == []
    rep2 = lint(G(["a", "b"], ["b ->* b"]))
    assert rep2["dead_events"] == ["b"]


def test_reach_performance_20_events():
    free = [f"f{i}" for i in range(10)]
    chain = [f"c{i}" for i in range(10)]
    rels = [f"{chain[i]} ->* {chain[i + 1]}" for i in range(9)] + [f"{c} ->% {c}" for c in chain]
    g = G(free + chain, rels)
    t0 = time.perf_counter()
    r = reachable(g)
    dt = time.perf_counter() - t0
    assert len(r) == 1024 * 11
    assert dt < 10.0
    t0 = time.perf_counter()
    assert liveness(g).ok
    assert time.perf_counter() - t0 < 15.0


def test_reach_limit_truncates():
    g = G([f"e{i}" for i in range(12)])
    r = reachable(g, limit=100)
    assert r.truncated and len(r) == 100


def test_marking_is_hashable_tuple():
    m = Marking(1, 2, 3)
    assert {m: 1}[Marking(1, 2, 3)] == 1
