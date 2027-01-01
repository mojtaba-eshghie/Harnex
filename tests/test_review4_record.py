"""The remark after R17 of the formal record: which words decide whether two states behave alike on concrete
continuations.

The specification is untimed and has three events.  ``a`` is the event of the tool ``do_a``, ``o`` is the outcome
event of every result of ``do_a``, and no tool produces ``p``.  Executing ``a`` makes ``p`` pending, and executing
``o`` excludes ``p``.  The two states M1 and M2 have nothing executed and nothing pending and differ only in whether
``p`` is included (M1) or not (M2).

* On words the two states differ after ``a``: from M1 the word ``a`` is a run that is not accepting (``p`` is
  included and pending), from M2 it is accepting.  The word ``a`` is the abstraction of a well-formed log, namely
  the log that ends with the open call ``do_a``.
* On concrete continuations under complete mediation of results the two monitors behave alike.  A termination
  request is decided only when no call is open (R22, R24), every closed log has ``o`` after each ``a``, and after
  ``a o`` both states accept.  The test runs the two monitors side by side on every such continuation up to a
  fixed number of steps and compares every decision.
* So the comparison of accepting words has to range over the abstractions of the closed logs only.  The comparison
  of runs ranges over the abstractions of all well-formed logs.
* The implementation does not refuse a termination request that arrives while a call is open.  It records the
  request as a failure of complete mediation of results and decides it on the marking, and this decision does tell
  the two states apart.
* Under an interpretation without post-call rules a termination request is decided after every log (it closes the
  open calls), so there the accepting words are compared on the abstractions of all logs, and the two monitors
  differ after the call ``do_a``.
"""
from __future__ import annotations

from harnex.dcr import Relation
from harnex.enforcer import Session, live_word
from harnex.harness import Call

from test_migration_time import Clock, Triple, graph

TOOLS = ["do_a"]                                     # Triple adds the read-only tool ``look``
RULES = [{"tool": "do_a", "event": "a"}, {"tool": "look", "event": "tau"}]
POST = [{"tool": "do_a", "event": "o"}]              # every result of do_a is read as the outcome event o
RESULTS = ({"status": "ok"}, {"status": "fail"})
DEPTH = 9


def spec():
    return graph(["a", "o", "p"], [Relation("response", "a", "p"), Relation("exclude", "o", "p")], "G")


def triple(post: bool) -> Triple:
    return Triple(spec(), post_rules=POST if post else (), tools=TOOLS, rules=RULES)


def markings(g):
    m1 = g.marking([], [], ["a", "o", "p"])
    m2 = g.marking([], [], ["a", "o"])
    return m1, m2


def started(tr: Triple, m):
    enf = tr.enforcer(Clock())
    enf.put_session(Session("s", m, spec=tr.graph.name))
    return enf


def apply(enf, step):
    kind = step[0]
    if kind == "call":
        return enf.pre_tool_use("s", Call(step[1], {}))
    if kind == "result":
        return enf.post_call("s", Call(step[1], {}), step[2])
    return enf.stop("s")


def run(tr: Triple, m, steps):
    """The decisions of a monitor started in ``m`` on the steps, its session, and the word of its log."""
    enf = started(tr, m)
    out = [(d.allow, d.event, bool(d.model_error)) for d in map(lambda st: apply(enf, st), steps)]
    s = enf.session("s")
    return out, s, live_word(s, tr.graph, tr.mapping, tr.harness)


def continuations(tr: Triple, m, depth: int, mediated: bool):
    """Every sequence of at most ``depth`` steps (calls, results, termination requests) that the harness can
    present to a monitor started in ``m``.  With ``mediated`` a call is proposed and a termination request is made
    only when no call is open (complete mediation of results), and a result is reported only for the open call."""
    out = []

    def rec(steps):
        out.append(steps)
        if len(steps) == depth:
            return
        decisions, s, _ = run(tr, m, steps)
        if s.status == "ended":
            return
        k = s.open_call()
        if k is not None and tr.mapping.post_rules:
            tool = s.log[k]["action"]["tool"]                 # an internal call is open as well until it returns
            for r in RESULTS if tool == "do_a" else RESULTS[:1]:
                rec(steps + [("result", tool, r)])
            if mediated:
                return
        for t in ("do_a", "look"):
            rec(steps + [("call", t)])
        rec(steps + [("stop",)])

    rec([])
    return out


def test_abstract_languages_differ_on_the_word_a():
    g = spec()
    m1, m2 = markings(g)
    assert not g.pending_included(m1) and not g.pending_included(m2)          # no pending obligation in either
    for m in (m1, m2):
        assert g.replay(["a"], m).ok and g.replay(["a", "o"], m).ok
    assert not g.accepting(g.replay(["a"], m1).marking)
    assert g.accepting(g.replay(["a"], m2).marking)
    assert g.accepting(g.replay(["a", "o"], m1).marking) and g.accepting(g.replay(["a", "o"], m2).marking)
    # the two states also differ on runs, by the word p, which no log produces
    assert g.replay(["p"], m1).ok and not g.replay(["p"], m2).ok


def test_the_word_a_is_the_abstraction_of_a_log_with_an_open_call():
    tr = triple(post=True)
    for m in markings(tr.graph):
        decisions, s, word = run(tr, m, [("call", "do_a")])
        assert decisions == [(True, "a", False)] and s.open_call() == 0 and word == ["a"]
        assert not s.model_errors


def test_monitors_agree_on_every_concrete_continuation_under_complete_mediation_of_results():
    tr = triple(post=True)
    g = tr.graph
    m1, m2 = markings(g)
    conts = continuations(tr, m1, DEPTH, mediated=True)
    assert conts == continuations(tr, m2, DEPTH, mediated=True)               # the same continuations are possible
    stops = allowed_stops = open_logs = closed_logs = 0
    for steps in conts:
        d1, s1, w1 = run(tr, m1, steps)
        d2, s2, w2 = run(tr, m2, steps)
        assert d1 == d2 and w1 == w2 and s1.status == s2.status
        assert not s1.model_errors and not s2.model_errors
        assert "p" not in w1
        stops += sum(1 for st in steps if st[0] == "stop")
        allowed_stops += sum(1 for st, d in zip(steps, d1) if st[0] == "stop" and d[0])
        r1, r2 = g.replay(w1, m1), g.replay(w2, m2)
        assert r1.ok and r2.ok                                                # runs: equal on all logs
        if s1.open_call() is None:
            closed_logs += 1
            assert g.accepting(r1.marking) == g.accepting(r2.marking)         # accepting: equal on closed logs
        else:
            open_logs += 1
    assert stops and allowed_stops and open_logs and closed_logs
    # the accepting words differ on the abstraction of some log with an open call, here the log of one call
    differing = [steps for steps in conts
                 if g.accepting(g.replay(run(tr, m1, steps)[2], m1).marking)
                 != g.accepting(g.replay(run(tr, m2, steps)[2], m2).marking)]
    assert [("call", "do_a")] in differing
    for steps in differing:                                                   # and only there: the open call is do_a
        assert steps[-1] == ("call", "do_a")


def test_termination_request_with_an_open_call_is_decided_on_the_marking_and_recorded():
    tr = triple(post=True)
    m1, m2 = markings(tr.graph)
    steps = [("call", "do_a"), ("stop",)]
    d1, s1, _ = run(tr, m1, steps)
    d2, s2, _ = run(tr, m2, steps)
    assert d1[1][0] is False and d2[1][0] is True                             # the two states are told apart
    for s in (s1, s2):
        assert [x["kind"] for x in s.model_errors] == ["end_with_open_call"]  # outside complete mediation of results
    # so without the restriction to mediated continuations the two monitors do not agree
    conts = continuations(tr, m1, 3, mediated=False)
    assert any(run(tr, m1, c)[0] != run(tr, m2, c)[0] for c in conts)


def test_without_post_call_rules_a_termination_request_is_decided_after_every_log():
    tr = triple(post=False)
    g = tr.graph
    m1, m2 = markings(g)
    steps = [("call", "do_a"), ("stop",)]
    d1, s1, w1 = run(tr, m1, steps)
    d2, s2, w2 = run(tr, m2, steps)
    assert w1 == w2 == ["a"]
    assert d1[1][0] is False and d2[1][0] is True                             # a concrete difference
    assert not s1.model_errors and not s2.model_errors                        # and no failure of mediation
    assert s1.open_call() is None and s2.open_call() is None                  # the request closed the call
    assert s2.status == "ended" and s1.status == "active"
    # it is the difference of the accepting words on the word a, which counts here
    assert g.accepting(g.replay(w1, m1).marking) is False and g.accepting(g.replay(w2, m2).marking) is True
