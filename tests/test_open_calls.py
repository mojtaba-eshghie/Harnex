"""Open calls and the integrity of the log in checked replay (S2).

A tool call is open from its admission until the monitor learns that it has been answered.  The post-call hook
closes it.  For an interpretation without post-call rules a later pre-call hook of the same principal or a stop
request closes it as well.  S2 refuses a session with an open call when the old or the new interpretation reads
results, so a result that arrives after a migration is never the result of a call made before it.
"""
from __future__ import annotations

from harnex.enforcer import INVALID_LOG, MIGRATED, OPEN_CALL, S0, S1, S2, S3, Session
from harnex.dcr import Relation
from harnex.harness import Call, Correspondence, harness_from_json

from test_migration_time import ID, Clock, Triple, graph, mig

RULES = [{"tool": "run_tests", "event": "test"}, {"tool": "deploy", "event": "deploy"}]
FAILED = [{"tool": "run_tests", "result": {"op": "eq", "path": "status", "value": "fail"}, "event": "failed"}]
TOOLS = ["run_tests", "deploy"]


def plain(name="G") -> Triple:
    return Triple(graph(["test", "deploy"], [], name), tools=TOOLS, rules=RULES)


def with_outcome(name="G2") -> Triple:
    g = graph(["test", "deploy", "failed"], [Relation("exclude", "failed", "deploy")], name)
    return Triple(g, tools=TOOLS, rules=RULES, post_rules=FAILED)


def resume(tr: Triple, session: Session, t: float = 1.0):
    enf = tr.enforcer(Clock(t))
    enf.put_session(session.copy())
    return enf


# ------------------------------------------------------------------ old without post rules, new with
def test_in_flight_call_of_an_interpretation_without_post_rules_is_open():
    """The audit's case: the call is running at the migration and the new interpretation reads its result."""
    old, new = plain(), with_outcome()
    enf = old.enforcer(Clock())
    assert enf.pre_tool_use("s", Call("run_tests", {}), tool_use_id="t1").allow
    s = enf.session("s")
    assert s.open_call() == 0 and s.log[0]["tool_use_id"] == "t1" and not s.model_errors
    r = mig(s, old, new)
    assert r.code == OPEN_CALL and r.session is None and "new interpretation reads results" in r.reason
    for strategy in (S0, S1, S3):                                    # the reconstructions always migrate
        assert mig(s, old, new, strategy=strategy).code == MIGRATED


def test_post_call_hook_closes_the_call_without_recording_a_result():
    old, new = plain(), with_outcome()
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("run_tests", {}), tool_use_id="t1")
    d = enf.post_call("s", Call("run_tests", {}), {"status": "fail"}, tool_use_id="t1")
    assert d.allow and not d.model_error
    s = enf.session("s")
    assert s.open_call() is None and "result" not in s.log[0] and "result_ts" not in s.log[0]
    r = mig(s, old, new)
    assert r.code == MIGRATED and r.abstract_new == ["test"]
    # the result arrived under the old interpretation, which does not read results: no outcome event after it
    e2 = resume(new, r.session)
    assert e2.pre_tool_use("s", Call("deploy", {})).allow
    # a second result for the same call is not the result of an open call
    late = resume(new, r.session).post_call("s", Call("run_tests", {}), {"status": "fail"})
    assert late.model_error


def test_next_call_of_the_same_principal_closes_the_call():
    old, new = plain(), with_outcome()
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("run_tests", {}))
    enf.pre_tool_use("s", Call("deploy", {}))
    s = enf.session("s")
    assert [bool(x.get("open")) for x in s.log] == [False, True] and not s.model_errors
    assert mig(s, old, new).code == OPEN_CALL
    enf.close_without_result("s")
    assert mig(enf.session("s"), old, new).code == MIGRATED


def test_denied_call_and_stop_request_close_the_call():
    old = Triple(graph(["test", "deploy"], [Relation("exclude", "deploy", "test")], "G"), tools=TOOLS, rules=RULES)
    new = Triple(graph(["test", "deploy", "failed"], [Relation("exclude", "deploy", "test")], "G2"), tools=TOOLS,
                 rules=RULES, post_rules=FAILED)
    enf = old.enforcer(Clock())
    assert enf.pre_tool_use("s", Call("deploy", {})).allow
    assert enf.session("s").open_call() == 0
    assert not enf.pre_tool_use("s", Call("run_tests", {})).allow        # denied, but it shows that deploy returned
    s = enf.session("s")
    assert s.open_call() is None and mig(s, old, new).code == MIGRATED
    e2 = old.enforcer(Clock())
    e2.pre_tool_use("s", Call("deploy", {}))
    e2.stop("s")
    s = e2.session("s")
    assert s.open_call() is None and not s.model_errors
    assert mig(s, old, new).code == MIGRATED


def test_call_of_another_principal_does_not_close_the_call():
    old = plain()
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("run_tests", {}, "main"))
    enf.pre_tool_use("s", Call("deploy", {}, "helper#1"))
    s = enf.session("s")
    assert [bool(x.get("open")) for x in s.log] == [True, True]
    enf.pre_tool_use("s", Call("deploy", {}, "main"))
    assert [bool(x.get("open")) for x in enf.session("s").log] == [False, True, True]


# ------------------------------------------------------------------ post rules on both sides
def test_result_before_the_migration_is_read_by_the_new_interpretation():
    old, new = with_outcome("G"), with_outcome("G2")
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("run_tests", {}))
    assert mig(enf.session("s"), old, new).code == OPEN_CALL
    enf.post_call("s", Call("run_tests", {}), {"status": "fail"})
    r = mig(enf.session("s"), old, new)
    assert r.code == MIGRATED and r.abstract_new == ["test", "failed"]
    assert not resume(new, r.session).pre_tool_use("s", Call("deploy", {})).allow


def test_old_with_post_rules_new_without_is_refused_while_open():
    old, new = with_outcome("G"), Triple(graph(["test", "deploy", "failed"], [], "G2"), tools=TOOLS, rules=RULES)
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("run_tests", {}))
    r = mig(enf.session("s"), old, new)
    assert r.code == OPEN_CALL and "old interpretation reads results" in r.reason


# ------------------------------------------------------------------ no post rules on either side
def test_without_post_rules_on_both_sides_the_open_mark_is_carried():
    old, mid, new = plain(), plain("G1"), with_outcome()
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("deploy", {}))
    enf.pre_tool_use("s", Call("run_tests", {}), tool_use_id="t7")
    r = mig(enf.session("s"), old, mid)
    assert r.code == MIGRATED
    log = r.session.log
    assert [bool(x.get("open")) for x in log] == [False, True] and log[1]["tool_use_id"] == "t7"
    # a second migration, now to an interpretation that reads results, still sees the open call
    assert mig(r.session, mid, new).code == OPEN_CALL
    e2 = resume(mid, r.session)
    e2.post_call("s", Call("run_tests", {}), {"status": "fail"}, tool_use_id="t7")
    s2 = e2.session("s")
    assert s2.open_call() is None
    assert mig(s2, mid, new).code == MIGRATED


def test_open_mark_follows_the_translated_call():
    old = plain()
    new = Triple(graph(["test", "deploy"], [], "G2"), tools=["unit", "integ", "deploy"],
                 rules=[{"tool": "integ", "event": "test"}, {"tool": "unit", "event": "tau"},
                        {"tool": "deploy", "event": "deploy"}])
    rho = Correspondence.from_json([{"type": "split", "from": "run_tests", "to": ["unit", "integ"]}])
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("run_tests", {}, "helper#1"))
    enf.pre_tool_use("s", Call("deploy", {}))
    r = mig(enf.session("s"), old, new, rho)
    assert r.code == MIGRATED
    assert [(x["action"]["tool"], bool(x.get("open"))) for x in r.session.log] == [
        ("unit", False), ("integ", True), ("deploy", True)]


# ------------------------------------------------------------------ integrity of the log
def test_checked_replay_refuses_a_session_migrated_by_a_baseline():
    old, new = plain(), plain("G2")
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("run_tests", {}))
    s = enf.session("s")
    for strategy in (S0, S1, S3):
        b = mig(s, old, new, strategy=strategy).session
        assert b.log == [] and b.migrations[-1]["old_log"] == s.log      # the history stays in the migration record
        r = mig(b, new, plain("G3"))
        assert r.code == INVALID_LOG and "baseline strategy" in r.reason
    again = mig(mig(s, old, new).session, new, plain("G3"))               # checked replay composes
    assert again.code == MIGRATED and again.abstract_new == ["test"]


def test_checked_replay_refuses_a_marking_that_the_log_does_not_give():
    g = graph(["test", "deploy"], [Relation("condition", "test", "deploy")], "G")
    old = Triple(g, tools=TOOLS, rules=RULES)
    new = Triple(graph(["test", "deploy"], [Relation("condition", "test", "deploy")], "G2"), tools=TOOLS, rules=RULES)
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("run_tests", {}))
    enf.stop("s")
    s = enf.session("s")
    assert mig(s, old, new).code == MIGRATED
    bad = s.copy()
    bad.marking = g.m0                                                   # the file says nothing was executed
    r = mig(bad, old, new)
    assert r.code == INVALID_LOG and "stored marking" in r.reason
    assert mig(bad, old, new, strategy=S3).code == MIGRATED              # the baselines do not check
    # a session without a time origin (earlier format, or built by hand) is not checked: the log decides
    hand = Session("h", g.m0, [dict(x) for x in s.log])
    assert hand.time_origin is None and mig(hand, old, new).code == MIGRATED


# ------------------------------------------------------------------ sub-agents (audit 3, F3)
SUB_TOOLS = TOOLS + ["Task"]
SUB_RULES = RULES + [{"tool": "Task", "event": "tau"}]


def _with_helper(tr: Triple) -> Triple:
    """The same triple over a harness that also has the sub-agent ``helper``."""
    tr.harness = harness_from_json({"tools": [{"name": t} for t in SUB_TOOLS] + [{"name": "look", "effect": "none"}],
                                    "subagents": [{"name": "helper", "tools": ["run_tests"]}]})
    return tr


def plain_sub(name="G") -> Triple:
    return _with_helper(Triple(graph(["test", "deploy"], [], name), tools=SUB_TOOLS, rules=SUB_RULES))


def with_outcome_sub(name="G2") -> Triple:
    g = graph(["test", "deploy", "failed"], [Relation("exclude", "failed", "deploy")], name)
    return _with_helper(Triple(g, tools=SUB_TOOLS, rules=SUB_RULES, post_rules=FAILED))


def open_entries(s: Session) -> list[int]:
    return [k for k, x in enumerate(s.log) if x.get("open")]


def test_spawn_entry_does_not_keep_the_spawning_call_open():
    """Main starts a sub-agent through ``Task``.  The SubagentStart hook logs a spawn entry with the principal
    main.  The next call of main shows that ``Task`` has returned, although the spawn entry lies in between."""
    old, new = plain_sub(), with_outcome_sub()
    enf = old.enforcer(Clock())
    assert enf.pre_tool_use("s", Call("Task", {})).allow
    assert enf.subagent_start("s", "helper", "main", agent_id="x1").allow
    s = enf.session("s")
    assert [x["action"]["kind"] for x in s.log] == ["call", "spawn"] and open_entries(s) == [0]
    # the calls of the sub-agent do not close the call of main that started it: Task is still running
    assert enf.pre_tool_use("s", Call("run_tests", {}, "helper#1")).allow
    assert enf.pre_tool_use("s", Call("run_tests", {}, "helper#1")).allow
    s = enf.session("s")
    assert open_entries(s) == [0, 3]                    # Task of main, and the latest call of the sub-agent
    assert mig(s, old, new).code == OPEN_CALL
    enf.subagent_stop("s", "helper", "x1")
    assert open_entries(enf.session("s")) == [0, 3]     # the end of a sub-agent is not a call: nothing is closed
    # the next call of main closes Task across the spawn entry, and not the call of the sub-agent
    assert enf.pre_tool_use("s", Call("run_tests", {})).allow
    s = enf.session("s")
    assert open_entries(s) == [3, len(s.log) - 1]
    assert enf.pre_tool_use("s", Call("deploy", {})).allow
    s = enf.session("s")
    assert open_entries(s) == [3, len(s.log) - 1]
    # the audit's probe P1: with the post-call hooks of the two last calls nothing is open, and S2 migrates
    enf.post_call("s", Call("deploy", {}), {})
    enf.post_call("s", Call("run_tests", {}, "helper#1"), {})
    s = enf.session("s")
    assert open_entries(s) == [] and not s.model_errors
    assert mig(s, old, new).code == MIGRATED


def test_a_stop_request_closes_the_calls_of_every_calling_agent():
    old, new = plain_sub(), with_outcome_sub()
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("Task", {}))
    enf.subagent_start("s", "helper", "main", agent_id="x1")
    enf.pre_tool_use("s", Call("run_tests", {}, "helper#1"))
    assert open_entries(enf.session("s")) == [0, 2]
    enf.stop("s")
    s = enf.session("s")
    assert open_entries(s) == [] and mig(s, old, new).code == MIGRATED


def test_next_call_closes_every_open_call_of_its_calling_agent():
    """Open marks that an earlier interpretation left behind (here written by hand) are all removed by the next
    call of their calling agent, not only the latest one."""
    old = plain_sub()
    enf = old.enforcer(Clock())
    enf.pre_tool_use("s", Call("run_tests", {}))
    enf.pre_tool_use("s", Call("run_tests", {}, "helper#1"))
    enf.pre_tool_use("s", Call("deploy", {}))
    s = enf.session("s")
    s.log[0]["open"] = True                                      # an earlier call of main, marked open again
    enf.put_session(s)
    enf.pre_tool_use("s", Call("run_tests", {}))
    s = enf.session("s")
    assert open_entries(s) == [1, 3]                             # the sub-agent's call and the call just admitted


# ------------------------------------------------------------------ legacy post-phase rules (audit 3, F4a)
LEGACY = RULES + [{"tool": "run_tests", "event": "failed", "phase": "post"}]


def legacy(name="G") -> Triple:
    g = graph(["test", "deploy", "failed"], [Relation("exclude", "failed", "deploy")], name)
    return Triple(g, tools=TOOLS, rules=LEGACY)


def current(name="G2") -> Triple:
    g = graph(["test", "deploy", "failed"], [Relation("exclude", "failed", "deploy")], name)
    return Triple(g, tools=TOOLS, rules=RULES)


def test_legacy_post_phase_rules_count_as_rules_that_read_results():
    assert legacy().mapping.reads_results and with_outcome().mapping.reads_results
    assert not current().mapping.reads_results and not plain().mapping.reads_results


def test_open_call_with_a_legacy_post_phase_rule_on_the_old_side_is_refused():
    """The audit's probe P2.  The legacy rule records ``failed`` when ``run_tests`` returns, which excludes
    ``deploy``.  A session migrated while the call is in flight would lose that event."""
    old, new = legacy(), current()
    enf = old.enforcer(Clock())
    assert enf.pre_tool_use("s", Call("run_tests", {})).allow
    s = enf.session("s")
    r = mig(s, old, new)
    assert r.code == OPEN_CALL and r.session is None and "old interpretation reads results" in r.reason
    # what the refusal prevents: the old monitor denies deploy after the result
    e1 = resume(old, s)
    e1.post_call("s", Call("run_tests", {}), {"status": "fail"})
    assert not e1.pre_tool_use("s", Call("deploy", {})).allow
    for strategy in (S0, S1, S3):                                    # the reconstructions always migrate
        assert mig(s, old, new, strategy=strategy).code == MIGRATED


def test_open_call_with_a_legacy_post_phase_rule_on_the_new_side_is_refused():
    """The audit's probe P2b.  The new monitor would execute ``failed`` for a call that the old monitor admitted."""
    old, new = current("G"), legacy("G2")
    enf = old.enforcer(Clock())
    assert enf.pre_tool_use("s", Call("run_tests", {})).allow
    s = enf.session("s")
    r = mig(s, old, new)
    assert r.code == OPEN_CALL and r.session is None and "new interpretation reads results" in r.reason
    # once the call is known to have returned, the session is migrated
    enf.post_call("s", Call("run_tests", {}), {"status": "fail"})
    s = enf.session("s")
    assert s.open_call() is None and mig(s, old, new).code == MIGRATED
