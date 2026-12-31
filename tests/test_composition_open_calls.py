"""Checked replay along a chain of two upgrades and in one pass (formal record R20(ii)), with open calls.

Check (a) of checked replay refuses a session with an open call when the old or the new interpretation of that
migration reads results.  It therefore depends on the two interpretations between which a replay migrates, and the
two routes of R20(ii) agree only for a log without an open call.

* Forward counterexample: H0 and H1 have no post-call rules, H2 has one.  The first upgrade drops the read-only
  tool ``read``; the second adds a tool whose result is read as a fresh outcome event.  A session with an open
  ``read`` call is migrated by both steps, because the first step drops the open call and with it the open mark.
  The replay in one pass refuses it as ``open_call``.
* Converse counterexample: only H1 has a post-call rule (one that matches no call of H1).  The replay in one pass
  migrates a session with an open call, and the first step refuses it.
* The repaired statement: for a log without an open call the two routes agree in both directions, with the same
  marking and the same log.
"""
from __future__ import annotations

import itertools

from harnex.enforcer import MIGRATED, OPEN_CALL, S2, Enforcer, Session, migrate_bundle
from harnex.harness import Call, Correspondence, harness_from_json
from harnex.mapping import Mapping
from harnex.upgrade import CONFORMANT, Bundle, Upgrade, check_upgrade, compose

from test_migration_time import Clock, graph

TOOLS = [{"name": "run_tests"}, {"name": "deploy"}]
RULES = [{"tool": "run_tests", "event": "test"}, {"tool": "deploy", "event": "deploy"}]
READ = {"name": "read", "effect": "none"}


def bundle(name, events, tools, rules, post=()) -> Bundle:
    return Bundle(harness_from_json({"tools": tools}), graph(events, [], name),
                  Mapping.from_json({"rules": rules, "post_rules": list(post)}))


def chain(drop_read: bool = True, new_reads_results: bool = True):
    """H0 with the internal tool ``read``; H1 without post-call rules; H2 with the fresh tool ``scan``, whose
    result is read as the fresh outcome event ``scanned`` when ``new_reads_results``."""
    b0 = bundle("G0", ["test", "deploy"], TOOLS + [READ], RULES)
    b1 = bundle("G1", ["test", "deploy"], TOOLS + ([] if drop_read else [READ]), RULES)
    post = [{"tool": "scan", "event": "scanned"}] if new_reads_results else []
    b2 = bundle("G2", ["test", "deploy", "scan", "scanned"], TOOLS + ([] if drop_read else [READ]) + [{"name": "scan"}],
                RULES + [{"tool": "scan", "event": "scan"}], post)
    u1 = Upgrade("drop read", Correspondence.from_json([{"type": "drop", "from": "read"}] if drop_read else []), {})
    u2 = Upgrade("add scan", Correspondence.from_json([]), {})
    u02 = compose(u1, u2, b0.graph, b1.graph, b2.graph)
    return b0, b1, b2, u1, u2, u02


def record(b: Bundle, tools: list[str], last_open: bool) -> Session:
    """A session of ``b`` that called ``tools`` in order.  Every call is answered, except the last one when
    ``last_open``."""
    enf = Enforcer(b.graph, b.mapping, b.harness, clock=Clock())
    for k, t in enumerate(tools):
        assert enf.pre_tool_use("s", Call(t, {})).allow
        if not (last_open and k == len(tools) - 1):
            enf.post_call("s", Call(t, {}), {"ok": True})
    return enf.session("s")


def two_steps(s: Session, b0, b1, b2, u1, u2):
    r1 = migrate_bundle(s, b0, b1, u1, S2)
    return r1, (migrate_bundle(r1.session, b1, b2, u2, S2) if r1.session is not None else None)


def entries(s: Session) -> list[tuple]:
    return [(x["action"]["tool"], x.get("event"), bool(x.get("open"))) for x in s.log]


def test_the_three_upgrades_satisfy_the_contract():
    b0, b1, b2, u1, u2, u02 = chain()
    for old, new, up in ((b0, b1, u1), (b1, b2, u2), (b0, b2, u02)):
        rep = check_upgrade(old, new, up)
        assert rep.classification == CONFORMANT and rep.o1.ok and rep.o2.ok and rep.o3.holds, rep.reason


def test_dropped_open_call_two_steps_migrate_and_one_pass_refuses():
    """The counterexample to R20(ii) without the premise that the log has no open call."""
    b0, b1, b2, u1, u2, u02 = chain()
    s = record(b0, ["run_tests", "read"], last_open=True)
    assert entries(s) == [("run_tests", "test", False), ("read", None, True)]
    r1, r2 = two_steps(s, b0, b1, b2, u1, u2)
    assert r1.code == MIGRATED and entries(r1.session) == [("run_tests", "test", False)]     # the open mark is gone
    assert r2.code == MIGRATED
    direct = migrate_bundle(s, b0, b2, u02, S2)
    assert direct.code == OPEN_CALL and direct.session is None and "new interpretation reads results" in direct.reason
    # what the two-step route leaves behind: the result of the dropped call arrives at the new monitor, which
    # finds no open call for it and records this; no outcome event is executed
    enf = Enforcer(b2.graph, b2.mapping, b2.harness, clock=Clock(1.0))
    enf.put_session(r2.session.copy())
    d = enf.post_call("s", Call("read", {}), {"ok": True})
    after = enf.session("s")
    assert d.model_error and after.model_errors[-1]["kind"] == "result_without_open_call"
    assert after.marking == r2.session.marking


def test_open_call_refused_by_the_first_step_only_when_the_middle_interpretation_alone_reads_results():
    """The converse of R20(ii) needs the same premise.  The post-call rule of H1 matches no call of H1, so both
    upgrades satisfy the contract."""
    b0 = bundle("G0", ["test", "deploy"], TOOLS, RULES)
    b1 = bundle("G1", ["test", "deploy", "g"], TOOLS, RULES, post=[{"tool": "ghost", "event": "g"}])
    b2 = bundle("G2", ["test", "deploy"], TOOLS, RULES)
    u1, u2 = Upgrade("d1", Correspondence.from_json([]), {}), Upgrade("d2", Correspondence.from_json([]), {})
    u02 = compose(u1, u2, b0.graph, b1.graph, b2.graph)
    for old, new, up in ((b0, b1, u1), (b1, b2, u2), (b0, b2, u02)):
        assert check_upgrade(old, new, up).classification == CONFORMANT
    s = record(b0, ["run_tests"], last_open=True)
    assert migrate_bundle(s, b0, b2, u02, S2).code == MIGRATED
    assert migrate_bundle(s, b0, b1, u1, S2).code == OPEN_CALL
    # without the open call the two routes agree
    closed = record(b0, ["run_tests"], last_open=False)
    r1, r2 = two_steps(closed, b0, b1, b2, u1, u2)
    direct = migrate_bundle(closed, b0, b2, u02, S2)
    assert r1.code == r2.code == direct.code == MIGRATED and r2.marking == direct.marking


def test_without_an_open_call_the_two_routes_agree():
    """The repaired R20(ii) on every log of up to three answered calls, for the chain of the counterexample."""
    b0, b1, b2, u1, u2, u02 = chain()
    n = 0
    for k in range(4):
        for tools in itertools.product(["run_tests", "deploy", "read"], repeat=k):
            s = record(b0, list(tools), last_open=False)
            assert s.open_call() is None
            r1, r2 = two_steps(s, b0, b1, b2, u1, u2)
            direct = migrate_bundle(s, b0, b2, u02, S2)
            assert r1.code == MIGRATED and r2 is not None and r2.code == MIGRATED and direct.code == MIGRATED
            assert r2.marking == direct.marking and entries(r2.session) == entries(direct.session)
            assert r2.abstract_new == direct.abstract_new == [e for _, e, _ in entries(s) if e]
            n += 1
    assert n == 40


def test_open_call_that_is_not_dropped_is_seen_on_both_routes():
    """An open call that the first upgrade keeps carries its open mark, so check (a) gives the same verdict on
    both routes: refused when the last interpretation reads results, migrated when none does."""
    for tools in (["run_tests", "deploy"], ["run_tests", "read"]):
        # the last interpretation reads results: the second step and the replay in one pass refuse
        b0, b1, b2, u1, u2, u02 = chain(drop_read=False)
        s = record(b0, tools, last_open=True)
        r1, r2 = two_steps(s, b0, b1, b2, u1, u2)
        assert r1.code == MIGRATED and r1.session.open_call() == 1
        assert r2.code == OPEN_CALL and migrate_bundle(s, b0, b2, u02, S2).code == OPEN_CALL
        # no interpretation reads results: both routes migrate, to the same marking, and keep the open mark
        b0, b1, b2, u1, u2, u02 = chain(drop_read=False, new_reads_results=False)
        r1, r2 = two_steps(s, b0, b1, b2, u1, u2)
        direct = migrate_bundle(s, b0, b2, u02, S2)
        assert r1.code == r2.code == direct.code == MIGRATED and r2.marking == direct.marking
        assert entries(r2.session) == entries(direct.session) and r2.session.open_call() == 1
    # with the drop, an open call of a tool that is kept is still seen by the second step
    b0, b1, b2, u1, u2, u02 = chain()
    s = record(b0, ["read", "deploy"], last_open=True)
    r1, r2 = two_steps(s, b0, b1, b2, u1, u2)
    assert r1.code == MIGRATED and r2.code == OPEN_CALL and migrate_bundle(s, b0, b2, u02, S2).code == OPEN_CALL
