"""Regression tests for the time convention shared by the live monitor and the replay of a log, and for the
outcome codes of checked replay (S2).

Each migration test states three things: what the old monitor does, the outcome code of the migration, and what
the migrated session does afterwards.  The scenarios are the counterexamples found in review:

* a merge rule whose window contains an event on its first call, with time passing before the last call
  (the migrated deadline or delay would restart): refused as an interpretation mismatch;
* the same with the event on the last call: migrated, and the migrated session behaves like the old monitor;
* a deadline that expires while the session is suspended, or after a denied call or a stop request;
* a time grid whose origin is a denied call (fractional alignment);
* an open call, a split whose first translated call carries no result, histories that do not translate;
* a recorded deadline miss is neither erased nor reported twice;
* the identity upgrade reproduces the live state exactly (property test), and after every hook the stored marking
  is the replay of the timed abstraction of the log at that hook's time (property test).
"""
import json
import random

import pytest

from harnex.dcr import TICK, Graph, Relation, graph_from_json, slot_of
from harnex.enforcer import (DENIED, INTERPRETATION_MISMATCH, INVALID_LOG, MIGRATED, NO_COMPLETION, NON_REPLAYABLE,
                             OPEN_CALL, RECORDED_MISS, REFUSAL_CODES, S0, S1, S2, S3, UNTRANSLATABLE, Enforcer,
                             Session, live_word, log_history, migrate, status_of, time_state)
from harnex.harness import Call, Correspondence, harness_from_json
from harnex.mapping import Mapping

ID = Correspondence.from_json([])


class Clock:
    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def graph(events, rels, name="G", excluded=(), **kw) -> Graph:
    g = Graph(list(events), list(rels), name=name, **kw)
    g.initial = g.marking([], [], [e for e in events if e not in excluded])
    return g


def cond(a, b, delay=0):
    return Relation("condition", a, b, delay=delay)


def resp(a, b, deadline=None):
    return Relation("response", a, b, deadline=deadline)


class Triple:
    """(H, G, mu) with one tool ``do_<e>`` per event, a read-only tool ``look`` and optional post rules."""

    def __init__(self, g: Graph, post_rules=(), tools=None, rules=None) -> None:
        self.graph = g
        names = tools if tools is not None else [f"do_{e}" for e in g.events]
        self.harness = harness_from_json({"tools": [{"name": t} for t in names] + [{"name": "look", "effect": "none"}]})
        rules = rules if rules is not None else [{"tool": f"do_{e}", "event": e} for e in g.events]
        self.mapping = Mapping.from_json({"rules": rules, "post_rules": list(post_rules)})

    def enforcer(self, clock, state_dir=None) -> Enforcer:
        return Enforcer(self.graph, self.mapping, self.harness, state_dir=state_dir, clock=clock)


def mig(s, old: Triple, new: Triple, rho=ID, eta=None, strategy=S2, now=None):
    return migrate(s, old.graph, old.mapping, old.harness, new.graph, new.mapping, new.harness, rho, eta,
                   strategy, now)


def call(enf, clk, t, tool, result=None, sid="s"):
    """One call at time t; with ``result`` the post-call hook follows at the same time."""
    clk.t = t
    d = enf.pre_tool_use(sid, Call(tool, {}))
    if d.allow and result is not None:
        enf.post_call(sid, Call(tool, {}), result)
    return d


def probe(tr: Triple, session: Session, t: float, tool: str):
    """The decision of a monitor of ``tr`` that resumes ``session`` with one call at time t (the session is copied)."""
    enf = tr.enforcer(Clock(t))
    enf.put_session(session.copy())
    d = enf.pre_tool_use(session.session_id, Call(tool, {}))
    return d, enf.session(session.session_id)


def deadline_missed(s: Session) -> list[str]:
    return [v["event"] for v in s.violations if v.get("kind") == "deadline_missed"]


# ====================================================================== 1. merge windows and time
EV = ["test", "deploy", "passed"]


def merge_case(rels, old_tools: dict, window: list[str], merged: str):
    """Old harness: the tools of ``old_tools`` (tool -> event or tau) and deploy_service; the tool mapped to
    ``test`` reports ``passed``.  New harness: the merged tool (-> test, result -> passed) and deploy_service."""
    tested = [t for t, e in old_tools.items() if e == "test"][0]
    old = Triple(graph(EV, rels, "G"), tools=list(old_tools) + ["deploy_service"],
                 rules=[{"tool": t, "event": e} for t, e in old_tools.items()]
                 + [{"tool": "deploy_service", "event": "deploy"}],
                 post_rules=[{"tool": tested, "event": "passed"}])
    new = Triple(graph(EV, rels, "Gp"), tools=[merged, "deploy_service"],
                 rules=[{"tool": merged, "event": "test"}, {"tool": "deploy_service", "event": "deploy"}],
                 post_rules=[{"tool": merged, "event": "passed"}])
    rho = Correspondence.from_json([{"type": "merge", "from": window, "to": merged}])
    return old, new, rho


def run_window(old: Triple, steps):
    clk = Clock()
    enf = old.enforcer(clk)
    for t, tool in steps:
        assert call(enf, clk, t, tool, {"ok": True}).allow, tool
    return enf.session("s")


def test_merge_event_on_first_call_deadline_would_restart_is_refused():
    """run_tests (test) at 0, cleanup (tau) at 1, deadline test *->1 deploy.  The old monitor has one unit used up
    at t=1 and reports the miss at t=2.  The merged call takes the time of the last call of the window, so its
    event would sit one time step later than the old event: interpretation mismatch, no migration."""
    old, new, rho = merge_case([resp("test", "deploy", 1)], {"run_tests": "test", "cleanup": "tau"},
                               ["run_tests", "cleanup"], "test_and_cleanup")
    s = run_window(old, [(0.0, "run_tests"), (1.0, "cleanup")])
    assert live_word(s, old.graph, old.mapping, old.harness) == ["test", "passed", TICK]
    assert old.graph.describe(s.marking)["deadlines"] == {"deploy": 0}
    d_old, _ = probe(old, s, 2.0, "deploy_service")
    assert d_old.missed == ["deploy"]                                   # the old monitor reports the miss
    r = mig(s, old, new, rho)
    assert r.code == INTERPRETATION_MISMATCH and r.status == "non_migratable" and r.session is None
    assert r.old_timed_word == ["test", "passed", TICK] and r.timed_word == [TICK, "test", "passed"]
    assert r.interpretation_ok is False and r.history_translated is True
    # the baselines that replay the translated word restart the deadline: this is the defect S2 now refuses
    r3 = mig(s, old, new, rho, strategy=S3)
    assert r3.code == MIGRATED and r3.interpretation_ok is False
    assert probe(new, r3.session, 2.0, "deploy_service")[0].missed == []


def test_merge_event_on_first_call_deadline_already_missed_is_refused():
    """As above with cleanup at t=5: the old monitor reports the miss at the cleanup call itself."""
    old, new, rho = merge_case([resp("test", "deploy", 1)], {"run_tests": "test", "cleanup": "tau"},
                               ["run_tests", "cleanup"], "test_and_cleanup")
    s = run_window(old, [(0.0, "run_tests"), (5.0, "cleanup")])
    assert deadline_missed(s) == ["deploy"] and s.overdue == ["deploy"]
    r = mig(s, old, new, rho)
    assert r.code == INTERPRETATION_MISMATCH and r.old_overdue == ["deploy"]


def test_merge_event_on_first_call_delay_would_restart_is_refused():
    """Delay test ->*1 deploy: the old monitor admits deploy at t=1; after a migration that moved the event to t=1
    it would be refused.  The interpretation differs, so the session is not migrated."""
    old, new, rho = merge_case([cond("test", "deploy", 1)], {"run_tests": "test", "cleanup": "tau"},
                               ["run_tests", "cleanup"], "test_and_cleanup")
    s = run_window(old, [(0.0, "run_tests"), (1.0, "cleanup")])
    assert probe(old, s, 1.0, "deploy_service")[0].allow
    r = mig(s, old, new, rho)
    assert r.code == INTERPRETATION_MISMATCH


def test_merge_event_on_first_call_without_time_passing_migrates():
    """The same window inside one time slot changes no time step: migrated, and both monitors agree afterwards."""
    old, new, rho = merge_case([resp("test", "deploy", 1)], {"run_tests": "test", "cleanup": "tau"},
                               ["run_tests", "cleanup"], "test_and_cleanup")
    s = run_window(old, [(0.0, "run_tests"), (0.5, "cleanup")])
    r = mig(s, old, new, rho)
    assert r.code == MIGRATED and r.marking == s.marking and r.interpretation_ok
    assert (r.session.time_origin, r.session.ticks, r.session.observed) == (0.0, 0, 0.5)
    for t in (0.9, 1.0, 1.9, 2.0, 3.5):
        d1, s1 = probe(old, s, t, "deploy_service")
        d2, s2 = probe(new, r.session, t, "deploy_service")
        assert (d1.allow, d1.missed, s1.marking) == (d2.allow, d2.missed, s2.marking), t


def test_merge_event_on_last_call_migrates_and_behaves_like_the_old_monitor():
    """prepare (tau) at 0, run_tests (test) at 1, delay test ->*1 deploy: the event is on the last call, whose time
    the merged call takes.  Migrated; deploy is refused at t=1 and admitted from t=2 on by both monitors."""
    old, new, rho = merge_case([cond("test", "deploy", 1)], {"prepare": "tau", "run_tests": "test"},
                               ["prepare", "run_tests"], "prepare_and_test")
    s = run_window(old, [(0.0, "prepare"), (1.0, "run_tests")])
    assert not probe(old, s, 1.0, "deploy_service")[0].allow            # old monitor: one unit must pass first
    r = mig(s, old, new, rho)
    assert r.code == MIGRATED and r.timed_word == [TICK, "test", "passed"] == r.old_timed_word
    assert r.marking == s.marking
    assert [(x["action"]["tool"], x["ts"], x["result_ts"]) for x in r.session.log] == [("prepare_and_test", 1.0, 1.0)]
    for t in (1.0, 1.5, 1.99, 2.0, 2.5, 7.0):
        d1, s1 = probe(old, s, t, "deploy_service")
        d2, s2 = probe(new, r.session, t, "deploy_service")
        assert (d1.allow, d1.missed, s1.marking) == (d2.allow, d2.missed, s2.marking), t
    assert probe(new, r.session, 2.0, "deploy_service")[0].allow


def test_merge_event_on_last_call_with_deadline_keeps_the_deadline():
    old, new, rho = merge_case([resp("test", "deploy", 2)], {"prepare": "tau", "run_tests": "test"},
                               ["prepare", "run_tests"], "prepare_and_test")
    s = run_window(old, [(0.0, "prepare"), (3.0, "run_tests")])
    r = mig(s, old, new, rho, now=4.2)
    assert r.code == MIGRATED and new.graph.describe(r.marking)["deadlines"] == {"deploy": 1}
    for t in (5.0, 5.9, 6.0, 9.0):
        d1, s1 = probe(old, s, t, "look")
        d2, s2 = probe(new, r.session, t, "look")
        assert (d1.missed, s1.marking) == (d2.missed, s2.marking), t
    assert probe(new, r.session, 6.0, "look")[0].missed == ["deploy"]


# ====================================================================== 2. observation time
def deadline_triple(deadline=2, name="G", unit=1.0):
    g = graph(["deploy", "verify", "other", "x"], [resp("deploy", "verify", deadline)], name, excluded=["x"],
              time_unit=unit)
    return Triple(g)                                              # do_x is always denied (x is excluded)


def test_deadline_expiring_during_suspension():
    """deploy at 0 with deploy *->2 verify, then nothing.  Migrating at t=5 must see the expired deadline."""
    old, new = deadline_triple(), deadline_triple(name="G2")
    clk = Clock()
    enf = old.enforcer(clk)
    assert call(enf, clk, 0.0, "do_deploy").allow
    s = enf.session("s")
    assert probe(old, s, 5.0, "look")[0].missed == ["verify"]            # the old monitor would report the miss
    r = mig(s, old, new, now=5.0)
    assert r.code == NON_REPLAYABLE and "deadline expired" in r.reason and r.session is None
    assert r.timed_word == ["deploy"] + [TICK] * 5 == r.old_timed_word
    assert r.old_missed == ["verify"] and r.old_overdue == ["verify"] and r.observed_at == 5.0
    # one unit before the deadline: migrated with the remaining time, and the miss is then reported once, on time
    r1 = mig(s, old, new, now=1.4)
    assert r1.code == MIGRATED and new.graph.describe(r1.marking)["deadlines"] == {"verify": 1}
    assert (r1.session.time_origin, r1.session.ticks, r1.session.last_time, r1.session.observed) == (0.0, 1, 1.0, 1.4)
    assert probe(new, r1.session, 2.9, "look")[0].missed == []
    d, s2 = probe(new, r1.session, 3.0, "look")
    assert d.missed == ["verify"] and deadline_missed(s2) == ["verify"]
    assert (d.missed, s2.marking) == (probe(old, s, 3.0, "look")[0].missed, probe(old, s, 3.0, "look")[1].marking)
    # without a migration time the state is that of the last hook (t=0): nothing has expired yet, and the deadline
    # is not restarted: the miss is reported at the first hook after t=3
    r0 = mig(s, old, new)
    assert r0.code == MIGRATED and r0.observed_at == 0.0
    assert probe(new, r0.session, 5.0, "look")[0].missed == ["verify"]
    # the baselines do not check: they migrate at t=5; S3 records the miss it replays, once
    r3 = mig(s, old, new, strategy=S3, now=5.0)
    assert r3.code == MIGRATED and r3.missed == ["verify"] and deadline_missed(r3.session) == ["verify"]
    assert r3.session.overdue == ["verify"]
    d, s3 = probe(new, r3.session, 9.0, "look")
    assert d.missed == [] and deadline_missed(s3) == ["verify"]          # not reported a second time


@pytest.mark.parametrize("hook", ["denied", "stop", "tau"])
def test_elapsed_time_after_a_hook_that_leaves_no_log_entry(hook):
    """deploy at 0, then at t=5 a denied call, a stop request or a tau call.  The old monitor reports the miss at
    that hook.  The replay of the log must use the same observation time (5), not the last log entry (0)."""
    old, new = deadline_triple(), deadline_triple(name="G2")
    clk = Clock()
    enf = old.enforcer(clk)
    assert call(enf, clk, 0.0, "do_deploy").allow
    clk.t = 5.0
    d = enf.stop("s") if hook == "stop" else enf.pre_tool_use("s", Call("do_x" if hook == "denied" else "look", {}))
    assert d.missed == ["verify"] and d.allow == (hook == "tau")
    s = enf.session("s")
    assert s.observed == 5.0 and s.ticks == 5 and deadline_missed(s) == ["verify"] and s.overdue == ["verify"]
    assert live_word(s, old.graph, old.mapping, old.harness) == ["deploy"] + [TICK] * 5
    r = mig(s, old, new)                                              # no time given: the last hook, t=5
    assert r.code == NON_REPLAYABLE and r.observed_at == 5.0 and r.old_overdue == ["verify"]
    assert r.old_missed is None                                       # already reported by the old monitor
    r3 = mig(s, old, new, strategy=S3)
    assert r3.marking == s.marking and r3.session.overdue == ["verify"]
    assert deadline_missed(r3.session) == ["verify"]                  # carried, not duplicated
    d, s3 = probe(new, r3.session, 5.5, "look")
    assert d.missed == [] and deadline_missed(s3) == ["verify"]


def test_elapsed_time_after_denied_call_and_stop_is_kept_when_the_deadline_still_runs(tmp_path):
    """deploy *->24 verify; deploy at 0, denied call at 10, stop request at 12: 12 units are used up.  The migrated
    session has 12 left, exactly as the live one, and both report the miss at t=24."""
    old, new = deadline_triple(24), deadline_triple(24, name="G2")
    clk = Clock()
    enf = old.enforcer(clk, state_dir=tmp_path)                       # through the persisted session file
    assert call(enf, clk, 0.0, "do_deploy").allow
    assert not call(enf, clk, 10.0, "do_x").allow
    clk.t = 12.0
    assert not enf.stop("s").allow
    s = enf.session("s")
    assert old.graph.describe(s.marking)["deadlines"] == {"verify": 12} and s.last_time == 12.0
    r = mig(s, old, new)
    assert r.code == MIGRATED and r.marking == s.marking and r.session.last_time == 12.0
    assert r.timed_word == ["deploy"] + [TICK] * 12
    for t in (13.0, 23.9, 24.0, 30.0):
        d1, s1 = probe(old, s, t, "look")
        d2, s2 = probe(new, r.session, t, "look")
        assert (d1.missed, s1.marking) == (d2.missed, s2.marking), t


def test_fractional_grid_alignment_delay():
    """First hook: a denied call at 0.0 (the origin).  deploy at 0.6 (slot 0), verify at 1.2 (slot 1), delay 1.
    The live monitor admits verify; the replay must use the same grid and agree."""
    g = graph(["deploy", "verify", "x"], [cond("deploy", "verify", 1)], excluded=["x"])
    old, new = Triple(g), Triple(graph(["deploy", "verify", "x"], [cond("deploy", "verify", 1)], "G2", ["x"]))
    clk = Clock()
    enf = old.enforcer(clk)
    assert not call(enf, clk, 0.0, "do_x").allow
    assert call(enf, clk, 0.6, "do_deploy").allow
    assert call(enf, clk, 1.2, "do_verify").allow
    s = enf.session("s")
    assert s.time_origin == 0.0 and s.ticks == 1 and s.last_time == 1.0
    assert live_word(s, old.graph, old.mapping, old.harness) == ["deploy", TICK, "verify"]
    r = mig(s, old, new)
    assert r.code == MIGRATED and r.timed_word == ["deploy", TICK, "verify"] and r.marking == s.marking
    assert r.session.time_origin == 0.0 and r.session.ticks == 1


def test_fractional_grid_alignment_deadline():
    """Denied call at 0.0, deploy at 0.5, deadline 2: the deadline expires when slot 3 begins (t=3.0), not at 2.5."""
    old, new = deadline_triple(), deadline_triple(name="G2")
    clk = Clock()
    enf = old.enforcer(clk)
    assert not call(enf, clk, 0.0, "do_x").allow
    assert call(enf, clk, 0.5, "do_deploy").allow
    s = enf.session("s")
    r = mig(s, old, new)
    assert r.code == MIGRATED and r.session.time_origin == 0.0 and r.session.last_time == 0.0
    for t in (2.5, 2.99, 3.0, 3.4):
        d1, s1 = probe(old, s, t, "look")
        d2, s2 = probe(new, r.session, t, "look")
        assert (d1.missed, s1.marking) == (d2.missed, s2.marking), t
    assert probe(new, r.session, 2.99, "look")[0].missed == []
    assert probe(new, r.session, 3.0, "look")[0].missed == ["verify"]


def test_grid_is_cumulative_not_rounded_per_gap():
    """Ten hooks 0.35 apart: 3.5 units have passed, so 3 time steps (per-gap flooring would give 0)."""
    g = graph(["a", "b"], [resp("a", "b", 100)])
    t = Triple(g)
    clk = Clock()
    enf = t.enforcer(clk)
    call(enf, clk, 0.0, "do_a")
    for k in range(1, 11):
        call(enf, clk, 0.35 * k, "look")
    s = enf.session("s")
    assert s.ticks == slot_of(0.35 * 10, 0.0, 1.0) == 3
    assert g.describe(s.marking)["deadlines"] == {"b": 97}
    assert live_word(s, g, t.mapping, t.harness) == ["a", TICK, TICK, TICK]


def test_clock_going_backwards_does_not_move_time_back():
    g = graph(["a", "b"], [resp("a", "b", 5)])
    t = Triple(g)
    clk = Clock()
    enf = t.enforcer(clk)
    call(enf, clk, 0.0, "look")
    call(enf, clk, 3.0, "look")
    call(enf, clk, 1.0, "do_a")                     # decided at the observation time 3.0
    s = enf.session("s")
    assert s.log[-1]["ts"] == 3.0 and s.observed == 3.0 and s.ticks == 3
    assert live_word(s, g, t.mapping, t.harness) == [TICK] * 3 + ["a"]
    assert mig(s, t, Triple(graph(["a", "b"], [resp("a", "b", 5)], "G2"))).marking == s.marking


def test_untimed_to_timed_keeps_the_origin_of_the_first_hook():
    """The old graph is untimed, the new one adds a deadline.  The grid of the new monitor starts at the session's
    first hook (a denied call), and the time up to the migration counts."""
    ev = ["a", "b", "x"]
    old = Triple(graph(ev, [resp("a", "b")], excluded=["x"]))
    new = Triple(graph(ev, [resp("a", "b", 3)], "G2", excluded=["x"]))
    clk = Clock(10.0)
    enf = old.enforcer(clk)
    assert not call(enf, clk, 10.0, "do_x").allow
    assert call(enf, clk, 10.5, "do_a").allow
    assert not call(enf, clk, 12.2, "do_x").allow
    s = enf.session("s")
    assert s.time_origin == 10.0 and s.observed == 12.2
    r = mig(s, old, new)
    assert r.code == MIGRATED and r.timed_word == ["a", TICK, TICK] and r.session.last_time == 12.0
    assert new.graph.describe(r.marking)["deadlines"] == {"b": 1}
    assert mig(s, old, new, now=14.0).code == NON_REPLAYABLE


# ====================================================================== 3. open calls, splits, carriers
POST = [{"tool": "run_tests", "result": {"op": "eq", "path": "ok", "value": True}, "event": "passed"},
        {"tool": "run_tests", "event": "failed"}]


def split_case(carrier=None, new_post_tool="integ"):
    ev1, ev2 = ["test", "passed", "failed", "ship"], ["unit", "integ", "passed", "failed", "ship"]
    old = Triple(graph(ev1, [cond("passed", "ship"), resp("test", "ship")]), tools=["run_tests", "ship"],
                 rules=[{"tool": "run_tests", "event": "test"}, {"tool": "ship", "event": "ship"}], post_rules=POST)
    new = Triple(graph(ev2, [cond("passed", "ship"), resp("integ", "ship"), cond("unit", "integ")], "G2"),
                 tools=["unit", "integ", "ship"],
                 rules=[{"tool": "unit", "event": "unit"}, {"tool": "integ", "event": "integ"},
                        {"tool": "ship", "event": "ship"}],
                 post_rules=[dict(r, tool=new_post_tool) for r in POST])
    rule = {"type": "split", "from": "run_tests", "to": ["unit", "integ"]}
    if carrier is not None:
        rule["result_carrier"] = carrier
    return old, new, Correspondence.from_json([rule]), {"unit": "tau", "integ": "test"}


def test_open_call_is_not_migrated_yet():
    old, new, rho, eta = split_case()
    clk = Clock()
    enf = old.enforcer(clk)
    assert enf.pre_tool_use("s", Call("run_tests", {})).allow            # admitted, result not yet recorded
    s = enf.session("s")
    assert s.open_call() == 0
    r = mig(s, old, new, rho, eta)
    assert r.code == OPEN_CALL and r.status == "non_migratable" and "open call" in r.reason
    assert r.abstract_old == ["test"] and r.session is None
    enf.post_call("s", Call("run_tests", {}), {"ok": True})
    assert mig(enf.session("s"), old, new, rho, eta).code == MIGRATED


def test_split_whose_first_call_carries_no_result():
    """run_tests -> unit, integ with the default carrier: unit carries no result and contributes only its event."""
    old, new, rho, eta = split_case()
    clk = Clock()
    enf = old.enforcer(clk)
    call(enf, clk, 0.0, "run_tests", {"ok": False})
    call(enf, clk, 1.0, "run_tests", {"ok": True})
    s = enf.session("s")
    assert [x.event for x in log_history(s.log, old.mapping, old.harness).items] == ["test", "failed", "test", "passed"]
    tr, res, tms = rho.translate_history(s.actions(), s.results(), [(x["ts"], x["result_ts"]) for x in s.log],
                                         new.harness)
    assert tr.ok and [a.tool for a in tr.actions] == ["unit", "integ", "unit", "integ"]
    assert [x is not None for x in res] == [False, True, False, True]
    assert tms == [(0.0, None), (0.0, 0.0), (1.0, None), (1.0, 1.0)]
    ar = new.mapping.alpha(tr.actions, new.harness, res)
    assert ar.ok and ar.events == ["unit", "integ", "failed", "unit", "integ", "passed"]
    r = mig(s, old, new, rho, eta)
    assert r.code == MIGRATED and r.abstract_new == ar.events and r.abstract_old == ["test", "failed", "test", "passed"]
    log = r.session.log
    assert ["result" in x for x in log] == [False, True, False, True]
    assert not any(x.get("open") for x in log) and r.session.open_call() is None     # unit is closed, not open
    assert log[0]["event"] == "unit" and "outcome_event" not in log[0] and log[1]["outcome_event"] == "failed"
    # the migrated log is again a history: the same monitor replays it, and a second migration accepts it
    assert [x.event for x in log_history(log, new.mapping, new.harness).items] == ar.events
    assert new.graph.replay(live_word(r.session, new.graph, new.mapping, new.harness)).marking == r.marking
    r2 = mig(r.session, new, Triple(new.graph, tools=["unit", "integ", "ship"], rules=new.mapping.to_json()["rules"],
                                    post_rules=new.mapping.to_json()["post_rules"]))
    assert r2.code == MIGRATED and r2.marking == r.marking
    enf2 = new.enforcer(Clock(2.0))
    enf2.put_session(r.session)
    assert enf2.pre_tool_use("s", Call("ship", {})).allow


def test_split_with_no_carrier_drops_the_outcome_and_is_refused_as_mismatch():
    """With ``result_carrier: none`` no translated call carries the result, so the outcome event of the old history
    has no counterpart: the translated history has a different interpretation."""
    old, new, rho, eta = split_case(carrier="none")
    clk = Clock()
    enf = old.enforcer(clk)
    call(enf, clk, 0.0, "run_tests", {"ok": True})
    r = mig(enf.session("s"), old, new, rho, eta)
    assert r.code == INTERPRETATION_MISMATCH and r.history_translated and r.abstract_new == ["unit", "integ"]
    assert r.abstract_old == ["test", "passed"]


def test_split_with_first_call_as_carrier_keeps_result_time():
    """The first translated call carries the result: its outcome keeps the time of the old result, and the second
    call follows it.  The event of the second call then comes after the outcome, which is a different history from
    the old one (test, passed), so S2 refuses; the times of the translated calls are as documented."""
    old, new, rho, eta = split_case(carrier="unit", new_post_tool="unit")
    clk = Clock()
    enf = old.enforcer(clk)
    clk.t = 0.0
    assert enf.pre_tool_use("s", Call("run_tests", {})).allow
    clk.t = 2.0
    enf.post_call("s", Call("run_tests", {}), {"ok": True})
    s = enf.session("s")
    tr, res, tms = rho.translate_history(s.actions(), s.results(), [(0.0, 2.0)], new.harness)
    assert tms == [(0.0, 2.0), (2.0, None)] and [x is not None for x in res] == [True, False]
    r = mig(s, old, new, rho, eta)
    assert r.abstract_new == ["unit", "passed", "integ"] and r.code == INTERPRETATION_MISMATCH


def test_interleaved_results_are_compared_in_the_order_they_were_decided():
    """Two calls admitted before the first result arrives (no complete mediation): the old monitor saw
    test, test, passed, failed.  The translated history pairs each call with its result, which is another word."""
    old, new, rho, eta = split_case()
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("run_tests", {"n": 1}), tool_use_id="a")
    enf.pre_tool_use("s", Call("run_tests", {"n": 2}), tool_use_id="b")
    enf.post_call("s", Call("run_tests", {"n": 1}), {"ok": True}, tool_use_id="a")
    enf.post_call("s", Call("run_tests", {"n": 2}), {"ok": False}, tool_use_id="b")
    s = enf.session("s")
    assert any(e["kind"] == "result_not_mediated" for e in s.model_errors)
    h = log_history(s.log, old.mapping, old.harness)
    assert h.interleaved and [x.event for x in h.items] == ["test", "test", "passed", "failed"]
    assert old.graph.forced_replay(live_word(s, old.graph, old.mapping, old.harness)).marking == s.marking
    r = mig(s, old, old)
    assert r.code == INTERPRETATION_MISMATCH and r.detail["interleaved_results"] is True
    assert r.abstract_old == ["test", "test", "passed", "failed"]


# ====================================================================== 4. histories that do not translate
def test_untranslatable_history_removed_tool():
    ev = ["a", "b", "c"]
    old = Triple(graph(ev, [cond("a", "b")]))
    new = Triple(graph(["a", "b"], [cond("a", "b")], "G2"))             # do_c is gone and rho says nothing about it
    clk = Clock()
    enf = old.enforcer(clk)
    for k, tool in enumerate(["do_a", "do_c", "do_b"]):
        assert call(enf, clk, float(k), tool).allow
    s = enf.session("s")
    r = mig(s, old, new)
    assert r.code == UNTRANSLATABLE and r.status == "non_migratable" and "do_c" in r.reason
    assert r.abstract_old == ["a", "c", "b"]                             # the real history, always
    assert r.abstract_new == [] and r.history_translated is False        # no partial u handed on as the history
    assert r.translated_prefix == ["a"] and r.untranslated == [1] and r.replayable is False
    assert r.interpretation_ok is None and r.obligations_lost is None
    for st in (S0, S1, S3):                                              # the baselines migrate and say so
        rb = mig(s, old, new, strategy=st)
        assert rb.code == MIGRATED and rb.history_translated is False and rb.abstract_new == []
        assert rb.abstract_old == ["a", "c", "b"] and rb.untranslated == [1]
        assert rb.obligations_lost is None and rb.spurious_blocks is None      # no reference marking
    r3 = mig(s, old, new, strategy=S3)
    assert r3.replay_input == ["a", "b"] and "history not translated" in r3.reason


def test_untranslatable_history_merge_partner_missing():
    """The window [prepare, run_tests] is merged and both old tools are removed.  A log that ends after prepare
    has no translation yet."""
    old, new, rho = merge_case([cond("test", "deploy")], {"prepare": "tau", "run_tests": "test"},
                               ["prepare", "run_tests"], "prepare_and_test")
    s = run_window(old, [(0.0, "prepare")])
    r = mig(s, old, new, rho)
    assert r.code == UNTRANSLATABLE and "prepare" in r.reason and r.abstract_new == [] and r.untranslated == [0]
    assert r.detail["translation_issues"]
    # a window broken by another call does not translate either
    s2 = run_window(old, [(0.0, "prepare"), (1.0, "prepare"), (2.0, "run_tests")])
    r2 = mig(s2, old, new, rho)
    assert r2.code == UNTRANSLATABLE and r2.abstract_old == ["test", "passed"] and r2.untranslated == [0]
    assert mig(s2, old, new, rho, strategy=S3).abstract_new == []


def test_translated_call_denied_by_new_interpretation():
    ev = ["a", "b"]
    old = Triple(graph(ev, []))
    new = Triple(graph(ev, [], "G2"), rules=[{"tool": "do_a", "event": "a"}, {"tool": "do_b", "event": "deny"}])
    clk = Clock()
    enf = old.enforcer(clk)
    call(enf, clk, 0.0, "do_a")
    call(enf, clk, 1.0, "do_b")
    r = mig(enf.session("s"), old, new)
    assert r.code == DENIED and r.abstract_old == ["a", "b"] and r.abstract_new == [] and r.translated_prefix == ["a"]


def test_interpretation_mismatch_on_untimed_graphs_is_a_refusal():
    """mu' reads the translated call as another event than eta says.  The word b is a run of G', so only the
    comparison of the two histories can tell.  This used to be a warning on a migrated session."""
    ev = ["a", "b"]
    old = Triple(graph(ev, []))
    new = Triple(graph(ev, [], "G2"), rules=[{"tool": "do_a", "event": "b"}, {"tool": "do_b", "event": "b"}])
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("do_a", {}))
    s = enf.session("s")
    r = mig(s, old, new)
    assert r.code == INTERPRETATION_MISMATCH and r.replayable is True and r.interpretation_ok is False
    assert r.abstract_old == ["a"] and r.abstract_new == ["b"] and r.old_timed_word is None
    assert mig(s, old, new, eta={"b": "a", "a": "tau"}).code == MIGRATED


def test_log_not_admitted_by_the_old_interpretation():
    old = Triple(graph(["a"], []))
    s = Session("s", old.graph.m0, [{"action": {"kind": "call", "tool": "gone", "args": {}}, "event": None, "ts": 0.0}])
    r = mig(s, old, old)
    assert r.code == INVALID_LOG and r.detail["old_denied_entries"] == [0]


def test_refusal_order_and_status_values():
    assert REFUSAL_CODES == (OPEN_CALL, INVALID_LOG, UNTRANSLATABLE, DENIED, INTERPRETATION_MISMATCH,
                             NON_REPLAYABLE, RECORDED_MISS, NO_COMPLETION)
    assert status_of(MIGRATED) == "migrated" and status_of(NO_COMPLETION) == "refused_liveness"
    assert {status_of(c) for c in REFUSAL_CODES[:-1]} == {"non_migratable"}
    # possible completion is reported apart from the replay verdict
    old = Triple(graph(["a", "b"], []))
    dead = Triple(graph(["a", "b"], [resp("a", "b"), cond("b", "b")], "G2"))     # b pending and never enabled
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("do_a", {}))
    r = mig(enf.session("s"), old, dead)
    assert r.code == NO_COMPLETION and r.replayable is True and r.interpretation_ok is True
    assert r.possible_completion is False and r.session is None and r.abstract_new == ["a"]


# ====================================================================== 5. recorded misses and errors
def missed_session(old: Triple):
    clk = Clock()
    enf = old.enforcer(clk)
    call(enf, clk, 0.0, "do_deploy")
    call(enf, clk, 5.0, "look")                                           # the miss is reported here
    s = enf.session("s")
    assert deadline_missed(s) == ["verify"] and s.overdue == ["verify"]
    return s


def test_recorded_miss_is_not_migrated_away_by_a_longer_deadline():
    """The old monitor has reported the miss of verify.  The new specification gives verify 10 units, so the
    replayed history is a run of G' and verify is still pending: S2 refuses rather than continue as if on time."""
    old, relaxed = deadline_triple(2), deadline_triple(10, name="G2")
    s = missed_session(old)
    r = mig(s, old, relaxed)
    assert r.replayable is True and r.interpretation_ok is True
    assert r.code == RECORDED_MISS and r.session is None and r.old_overdue == ["verify"]
    # the baselines migrate: the record is carried once and nothing is added for a deadline G' did not miss
    for st in (S0, S1, S3):
        rb = mig(s, old, relaxed, strategy=st)
        assert deadline_missed(rb.session) == ["verify"], st
        assert [v for v in rb.session.violations if v.get("kind") == "deadline_missed"] == \
               [v for v in s.violations if v.get("kind") == "deadline_missed"]


def test_recorded_miss_is_carried_when_the_obligation_is_gone():
    """The new specification no longer asks for verify: nothing is pending, the session migrates, and the record of
    the miss stays in the session."""
    old = deadline_triple(2)
    new = Triple(graph(["deploy", "verify", "other", "x"], [], "G2", excluded=["x"]))
    s = missed_session(old)
    r = mig(s, old, new)
    assert r.code == MIGRATED and r.session.violations == s.violations and r.old_overdue == ["verify"]


def test_miss_found_at_migration_time_is_recorded_once():
    """The deadline expires during suspension and the new specification dropped the obligation.  The miss under
    the old specification, which no hook has reported yet, is recorded at the migration."""
    old = deadline_triple(2)
    new = Triple(graph(["deploy", "verify", "other", "x"], [], "G2", excluded=["x"]))
    clk = Clock()
    enf = old.enforcer(clk)
    call(enf, clk, 0.0, "do_deploy")
    s = enf.session("s")
    assert deadline_missed(s) == []
    r = mig(s, old, new, now=7.0)
    assert r.code == MIGRATED and r.old_missed == ["verify"]
    assert r.session.violations == [{"kind": "deadline_missed", "event": "verify", "ts": 7.0, "spec": "G",
                                     "at": "migration"}]
    assert mig(s, old, new, now=1.0).session.violations == []


def test_identity_migration_neither_erases_nor_duplicates_a_miss():
    old, same = deadline_triple(2), deadline_triple(2, name="G2")
    s = missed_session(old)
    assert mig(s, old, same).code == NON_REPLAYABLE                       # the history misses a deadline of G'
    r3 = mig(s, old, same, strategy=S3)
    assert r3.marking == s.marking and r3.session.overdue == ["verify"] and r3.missed == ["verify"]
    assert r3.session.violations == s.violations                         # same record, no second one
    enf = same.enforcer(Clock(50.0))
    enf.put_session(r3.session)
    assert enf.pre_tool_use("s", Call("look", {})).missed == []
    assert enf.pre_tool_use("s", Call("do_verify", {})).allow
    s2 = enf.session("s")
    assert s2.overdue == [] and deadline_missed(s2) == ["verify"]


def test_model_errors_and_denied_calls_are_kept():
    ev = ["test", "passed", "failed", "ship"]
    g = graph(ev, [Relation("exclude", "failed", "passed")])
    old = Triple(g, tools=["run_tests", "ship"],
                 rules=[{"tool": "run_tests", "event": "test"}, {"tool": "ship", "event": "ship"}], post_rules=POST)
    clk = Clock()
    enf = old.enforcer(clk)
    call(enf, clk, 0.0, "run_tests", {"ok": False})
    call(enf, clk, 1.0, "run_tests", {"ok": True})                        # passed is excluded: model error
    call(enf, clk, 2.0, "nope")                                           # denied
    s = enf.session("s")
    assert [e["kind"] for e in s.model_errors] == ["outcome_not_enabled"] and len(s.denied) == 1
    assert g.forced_replay(live_word(s, g, old.mapping, old.harness)).marking == s.marking
    r = mig(s, old, old)
    assert r.code == NON_REPLAYABLE and "(outcome event)" in r.reason
    r3 = mig(s, old, old, strategy=S3)
    assert r3.session.model_errors == s.model_errors
    assert r3.session.migrations[-1]["old_denied"] == s.denied and r3.session.migrations[-1]["old_log"] == s.log


def test_agent_registry_is_carried():
    old = Triple(graph(["a"], []))
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("do_a", {}), agent_type="rev", agent_id="x1")
    enf.pre_tool_use("s", Call("look", {}), agent_type="rev", agent_id="x2")
    s = enf.session("s")
    rho = Correspondence.from_json([{"type": "rename_agent", "from": "rev", "to": "reviewer"}])
    new = Triple(graph(["a"], [], "G2"))
    assert mig(s, old, new, rho).session.agents == {"reviewer": ["x1", "x2"]}


# ====================================================================== 6. stored sessions of the earlier format
def strip_new_fields(d: dict) -> dict:
    d = json.loads(json.dumps(d))
    for k in ("time_origin", "observed", "ticks", "seq"):
        d.pop(k, None)
    for x in d["log"] + d["denied"]:
        x.pop("seq", None)
        x.pop("result_seq", None)
    return d


def test_session_of_the_earlier_format_loads_with_the_documented_default(tmp_path):
    old, new = deadline_triple(24), deadline_triple(24, name="G2")
    clk = Clock(100.0)
    enf = old.enforcer(clk, state_dir=tmp_path)
    assert not call(enf, clk, 100.0, "do_x").allow
    assert call(enf, clk, 100.6, "do_deploy").allow
    assert call(enf, clk, 103.2, "look").allow
    s = enf.session("s")
    raw = json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))
    assert raw["time_origin"] == 100.0 and raw["observed"] == 103.2 and raw["ticks"] == 3 and raw["last_time"] == 103.0
    legacy = Session.from_json(strip_new_fields(raw), old.graph)
    assert legacy.time_origin is None and legacy.ticks == 0
    assert time_state(legacy, old.graph) == (100.0, 103.2, 3)             # grid through last_time, origin <= first record
    r_new, r_old = mig(s, old, new), mig(legacy, old, new)
    assert r_new.code == r_old.code == MIGRATED and r_new.marking == r_old.marking == s.marking
    assert r_new.timed_word == r_old.timed_word
    # the live monitor continues a session of the earlier format on the same grid
    p = tmp_path / "legacy"
    p.mkdir()
    (p / "s.json").write_text(json.dumps(strip_new_fields(raw)), encoding="utf-8")
    c2 = Clock(104.1)
    e2 = old.enforcer(c2, state_dir=p)
    e2.pre_tool_use("s", Call("look", {}))
    s2 = e2.session("s")
    assert (s2.time_origin, s2.ticks, s2.last_time) == (100.0, 4, 104.0)
    assert s2.marking == probe(old, s, 104.1, "look")[1].marking
    # a hand-built session with timestamps only: the state as of its last record
    hand = Session("h", old.graph.m0, [{"action": {"kind": "call", "tool": "do_deploy", "args": {}}, "ts": 5.0},
                                       {"action": {"kind": "call", "tool": "look", "args": {}}, "ts": 8.5}])
    assert time_state(hand, old.graph) == (5.0, 8.5, 3)
    assert mig(hand, old, new).timed_word == ["deploy", TICK, TICK, TICK]


# ====================================================================== 7. property tests
def random_triple(rng: random.Random, source: str, unit: float, name="G"):
    calls, outs = ["c0", "c1", "c2"], ["o0", "o1"]
    ev = calls + outs
    rels = []
    for a in ev:
        for b in ev:
            if a == b:
                continue
            x = rng.random()
            if x < 0.10:
                rels.append(cond(a, b, rng.choice([0, 1, 2])))
            elif x < 0.22:
                rels.append(resp(a, b, rng.choice([None, 1, 2, 4])))
            elif x < 0.27:
                rels.append(Relation("exclude", a, b))
            elif x < 0.31:
                rels.append(Relation("include", a, b))
            elif x < 0.34:
                rels.append(Relation("milestone", a, b))
    g = graph(ev, rels, name, excluded=[e for e in ev if rng.random() < 0.15], time_unit=unit, time_source=source)
    post = [{"tool": "do_c0", "result": {"op": "eq", "path": "ok", "value": True}, "event": "o0"},
            {"tool": "do_c0", "event": "o1"}, {"tool": "do_c1", "result": {"op": "error"}, "event": "o1"}]
    return Triple(g, post_rules=post, tools=[f"do_{c}" for c in calls],
                  rules=[{"tool": f"do_{c}", "event": c} for c in calls])


def random_hook(rng: random.Random, enf: Enforcer, clk: Clock, sid: str):
    """One random hook: time passes, then a call (answered at once, sometimes later in time), a stop request or a
    read-only call.  Returns a comparable summary of the decision(s)."""
    clk.t += rng.choice([0.0, 0.0, 0.3, 0.7, 1.0, 2.6])
    x = rng.random()
    if x < 0.12:
        d = enf.stop(sid)
        return ("stop", d.allow, tuple(d.missed))
    tool = "look" if x < 0.25 else rng.choice(["do_c0", "do_c1", "do_c2", "nope"])
    d = enf.pre_tool_use(sid, Call(tool, {}))
    out = [tool, d.allow, d.event, tuple(d.missed)]
    if d.allow and enf.session(sid).open_call() is not None:
        clk.t += rng.choice([0.0, 0.0, 0.4, 1.1])
        res = rng.choice([{"ok": True}, {"ok": False}, "text"])
        dp = enf.post_call(sid, Call(tool, {}), res)
        out += [dp.event, tuple(dp.missed), dp.model_error]
    return tuple(out)


def check_invariant(tr: Triple, s: Session):
    """The stored marking is the run of the timed abstraction of the log at the session's observation time."""
    g = tr.graph
    word = live_word(s, g, tr.mapping, tr.harness)
    fr = g.forced_replay(word)
    assert fr.marking == s.marking, (g.to_json(), word, s.log)
    if g.timed:
        assert fr.overdue == s.overdue, (word, fr.overdue, s.overdue)
        assert [e for _, e in fr.missed] == deadline_missed(s)
        if g.time_source != "steps":
            assert s.ticks == slot_of(s.observed, s.time_origin, g.time_unit) == word.count(TICK)
            assert s.last_time == s.time_origin + s.ticks * g.time_unit
    forced = [e for _, e in fr.forced]
    assert forced == [e["event"] for e in s.model_errors if e["kind"] == "outcome_not_enabled"]
    if fr.ok:
        rp = g.replay(word)
        assert rp.ok and rp.marking == s.marking
    return fr


@pytest.mark.parametrize("source", ["timestamps", "steps"])
def test_property_marking_is_the_replay_of_the_timed_abstraction_at_every_decision_point(source):
    rng = random.Random(20270101 + len(source))
    hooks = timed = with_miss = with_error = 0
    for case in range(150):
        tr = random_triple(rng, source, rng.choice([1.0, 0.5, 2.5]))
        timed += tr.graph.timed
        clk = Clock(rng.choice([0.0, 17.3, 1e6 + 0.1]))
        enf = tr.enforcer(clk)
        for _ in range(rng.randint(1, 14)):
            random_hook(rng, enf, clk, "s")
            s = enf.session("s")
            fr = check_invariant(tr, s)
            hooks += 1
        with_miss += bool(fr.missed)
        with_error += bool(fr.forced)
    assert hooks > 800 and timed > 60 and with_miss > 5 and with_error > 5, (hooks, timed, with_miss, with_error)


def test_property_untimed_marking_is_the_replay_of_the_abstraction():
    rng = random.Random(5)
    for case in range(60):
        tr = random_triple(rng, "timestamps", 1.0)
        g = graph(tr.graph.events, [Relation(r.type, r.src, r.dst) for r in tr.graph.relations],
                  excluded=[e for e in tr.graph.events if e not in tr.graph.names(tr.graph.m0.inc)])
        tr = Triple(g, post_rules=tr.mapping.to_json()["post_rules"], tools=["do_c0", "do_c1", "do_c2"],
                    rules=tr.mapping.to_json()["rules"])
        assert not g.timed
        clk = Clock()
        enf = tr.enforcer(clk)
        for _ in range(rng.randint(1, 12)):
            random_hook(rng, enf, clk, "s")
            check_invariant(tr, enf.session("s"))


@pytest.mark.parametrize("source", ["timestamps", "steps"])
def test_property_identity_upgrade_reproduces_the_live_state(source):
    """Migrating under the identity upgrade (same harness and interpretation, an equal graph) at the time of the
    last hook: when the history has no miss and no forced outcome, S2 continues from exactly the live marking and
    time state, and the two monitors then take the same decisions.  Otherwise S2 refuses, and S3 reproduces the
    live marking without erasing or repeating a miss."""
    rng = random.Random(20270102 + len(source))
    migrated = refused = cont = miss_cases = 0
    for case in range(160):
        unit = rng.choice([1.0, 0.5, 2.5])
        tr = random_triple(rng, source, unit)
        same = Triple(graph_from_json(dict(tr.graph.to_json(), name="G2")), tools=["do_c0", "do_c1", "do_c2"],
                      post_rules=tr.mapping.to_json()["post_rules"], rules=tr.mapping.to_json()["rules"])
        assert same.graph.m0 == tr.graph.m0
        clk = Clock(rng.choice([0.0, 3.25]))
        enf = tr.enforcer(clk)
        for _ in range(rng.randint(1, 10)):
            random_hook(rng, enf, clk, "s")
        s = enf.session("s")
        fr = check_invariant(tr, s)
        r = mig(s, tr, same)
        assert r.abstract_old == [x.event for x in log_history(s.log, tr.mapping, tr.harness).items]
        assert r.history_translated and r.interpretation_ok and r.abstract_new == r.abstract_old
        if not fr.ok:
            refused += 1
            assert r.code == NON_REPLAYABLE, (r.code, r.reason)
            r3 = mig(s, tr, same, strategy=S3)
            if not fr.forced:
                miss_cases += 1
                assert r3.marking == s.marking and r3.session.overdue == s.overdue
                assert r3.session.violations == s.violations
            continue
        assert r.code in (MIGRATED, NO_COMPLETION), (r.code, r.reason)
        assert r.marking == s.marking
        if r.code != MIGRATED:
            continue
        migrated += 1
        n = r.session
        assert (n.time_origin, n.observed, n.overdue) == (s.time_origin, s.observed, s.overdue)
        assert n.violations == s.violations and n.model_errors == s.model_errors
        if source == "timestamps" and tr.graph.timed:
            assert (n.ticks, n.last_time) == (s.ticks, s.last_time)
        # a second identity migration of the migrated log gives the same state again
        assert mig(n, same, tr).marking == s.marking
        # both monitors continue alike under the same clock and the same hooks
        seed = rng.random()
        outs = []
        for t3, sess in ((tr, s), (same, n)):
            c2 = Clock(clk.t)
            e2 = t3.enforcer(c2)
            e2.put_session(sess.copy())
            r2 = random.Random(seed)
            outs.append([random_hook(r2, e2, c2, "s") for _ in range(8)] + [e2.session("s").marking])
        assert outs[0] == outs[1]
        cont += 1
    assert migrated >= 60 and refused >= 10 and miss_cases >= 3 and cont >= 60, (migrated, refused, miss_cases, cont)


def test_property_migration_at_a_later_time_equals_the_old_monitor_at_that_time():
    """Identity upgrade at a migration time after the last hook: the migrated marking is the marking the old monitor
    reaches at its next hook at that time, whenever no deadline is missed by then; if one is, S2 refuses."""
    rng = random.Random(77)
    agree = refused = 0
    for case in range(160):
        tr = random_triple(rng, "timestamps", rng.choice([1.0, 0.5, 2.5]))
        if not tr.graph.timed:
            continue
        same = Triple(graph_from_json(dict(tr.graph.to_json(), name="G2")), tools=["do_c0", "do_c1", "do_c2"],
                      post_rules=tr.mapping.to_json()["post_rules"], rules=tr.mapping.to_json()["rules"])
        clk = Clock()
        enf = tr.enforcer(clk)
        for _ in range(rng.randint(1, 8)):
            random_hook(rng, enf, clk, "s")
        s = enf.session("s")
        if not check_invariant(tr, s).ok:
            continue
        t = clk.t + rng.choice([0.0, 0.4, 1.0, 3.3, 9.0])
        d, later = probe(tr, s, t, "look")
        r = mig(s, tr, same, now=t)
        if d.missed:
            refused += 1
            assert r.code == NON_REPLAYABLE and r.old_missed == d.missed
        elif r.code == MIGRATED:
            agree += 1
            assert r.marking == later.marking and r.session.ticks == later.ticks and r.old_missed is None
    assert agree >= 40 and refused >= 5, (agree, refused)


# ====================================================================== 8. time conventions of the two graphs
def test_different_time_units_are_not_comparable():
    """Both specifications are timed but count time in different units: there is no common time step, so the timed
    histories cannot be compared and S2 refuses."""
    old = deadline_triple(2, unit=1.0)
    new = deadline_triple(2, name="G2", unit=60.0)
    clk = Clock()
    enf = old.enforcer(clk)
    call(enf, clk, 0.0, "do_deploy")
    s = enf.session("s")
    r = mig(s, old, new, now=1.0)
    assert r.code == INTERPRETATION_MISMATCH and "measure time differently" in r.reason
    assert r.old_live_word == ["deploy", TICK] and r.interpretation_ok is None
    assert mig(s, old, new, strategy=S3, now=1.0).code == MIGRATED


def test_steps_time_counts_translated_call_events():
    """With ``time_source: steps`` one time step follows every executed call event.  A split that adds a call event
    makes more time pass under the new specification than the old monitor counted: interpretation mismatch."""
    ev1, ev2 = ["a", "b"], ["a1", "a2", "b"]
    old = Triple(graph(ev1, [resp("a", "b", 3)], time_source="steps"))
    new = Triple(graph(ev2, [resp("a2", "b", 3)], "G2", time_source="steps"))
    rho = Correspondence.from_json([{"type": "split", "from": "do_a", "to": ["do_a1", "do_a2"]}])
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("do_a", {}))
    s = enf.session("s")
    assert live_word(s, old.graph, old.mapping, old.harness) == ["a", TICK]
    r = mig(s, old, new, rho, {"a1": "tau", "a2": "a"})
    assert r.code == INTERPRETATION_MISMATCH and r.timed_word == ["a1", TICK, "a2", TICK]
    # from an untimed old graph there is no old time to compare with: the events decide
    old_u = Triple(graph(ev1, [resp("a", "b")]))
    enf = old_u.enforcer(Clock())
    enf.pre_tool_use("s", Call("do_a", {}))
    r = mig(enf.session("s"), old_u, new, rho, {"a1": "tau", "a2": "a"})
    assert r.code == MIGRATED and r.session.ticks == 2 and r.old_timed_word is None


def test_cli_migrate_takes_the_observation_time(release_dir, tmp_path, capsys):
    """The example session records no time at all: with ``--now last`` no observation time exists; a given time
    becomes the observation time (and, as nothing was recorded before, the origin); the default is the wall clock."""
    from harnex.cli import main as cli_main
    args = ["migrate", "--session", str(release_dir / "sessions" / "inflight.json"),
            "--upgrade", str(release_dir / "upgrades" / "v1_to_v2.json")]
    assert cli_main(args + ["--now", "last"]) == 0
    last = json.loads(capsys.readouterr().out)
    assert last["code"] == "migrated" and last["status"] == "migrated" and last["history_translated"] is True
    assert "observed_at" not in last
    assert cli_main(args + ["--now", "500.5", "-o", str(tmp_path / "m.json")]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["observed_at"] == 500.5 and out["time_origin"] == 500.5
    saved = json.loads((tmp_path / "m.json").read_text(encoding="utf-8"))
    assert saved["observed"] == 500.5 and saved["time_origin"] == 500.5
    assert cli_main(args) == 0                                           # default: the wall clock
    assert json.loads(capsys.readouterr().out)["observed_at"] > 1.0e9


def test_static_check_refuses_different_time_conventions():
    """The static upgrade check refuses an upgrade whose two timed graphs differ in time unit or time source; an
    untimed graph on either side, or equal conventions, is not affected."""
    from harnex.upgrade import CONFORMANT_CLASSES, REFUSED, Bundle, Upgrade, check_upgrade

    def b(t: Triple) -> Bundle:
        return Bundle(t.harness, t.graph, t.mapping)

    up = Upgrade("u", ID, {})
    base = deadline_triple(2, unit=1.0)
    rep = check_upgrade(b(base), b(deadline_triple(2, name="G2", unit=60.0)), up)
    assert rep.classification == REFUSED and rep.reason.startswith("time convention")
    steps = Triple(graph(["deploy", "verify", "other", "x"], [resp("deploy", "verify", 2)], "G3", excluded=["x"],
                         time_source="steps"))
    assert check_upgrade(b(base), b(steps), up).reason.startswith("time convention")
    assert check_upgrade(b(base), b(deadline_triple(2, name="G4")), up).classification in CONFORMANT_CLASSES
    untimed = Triple(graph(["deploy", "verify", "other", "x"], [resp("deploy", "verify")], "G5", excluded=["x"]))
    assert check_upgrade(b(untimed), b(deadline_triple(2, name="G6", unit=60.0)), up).classification in CONFORMANT_CLASSES
