"""Three statements of the formal record, checked on the implementation.

* R31 (migration under a sampled verdict).  When the sampled O2 is wrong on a session and the differences of its
  groups cancel, so that check (d) of checked replay passes, the session is still subject to checks (e) and (f).
  The counterexample below passes (d) and is refused by (e).
* R26(b) and the order of results.  A log in which a result does not directly follow its call can be written by
  the monitor: when complete mediation of results fails (a call admitted while another is open), and when a
  sub-agent start is logged between a call and its result.  The translation puts every carried result directly
  after its call, so the event word of the translated history can differ from that of the log although O2 holds.
  Checked replay compares the two words for the session and refuses with ``interpretation_mismatch``; it migrates
  when the reordering does not change the word.
* Composition and kinds (remark after R20).  The condition that the event correspondence respects kinds (R25) is
  not closed under composition: a call event mapped to an event of neither kind, which the next correspondence
  maps to an outcome event.
"""
from __future__ import annotations

from harnex.enforcer import INTERPRETATION_MISMATCH, MIGRATED, NON_REPLAYABLE, S2, Enforcer, migrate_bundle
from harnex.harness import Call, Correspondence, harness_from_json
from harnex.mapping import Mapping
from harnex.upgrade import CONFORMANT, CONFORMANT_SAMPLED, REFUSED, Bundle, Upgrade, check_upgrade, compose

from test_migration_time import Clock, cond, graph

ID = Correspondence.from_json([])


def bundle(g, tools, rules, post=()) -> Bundle:
    return Bundle(harness_from_json({"tools": tools}), g, Mapping.from_json({"rules": rules, "post_rules": list(post)}))


# ====================================================================== R31: cancelling differences
def _peek_rule(letter: str) -> dict:
    # a regex with a look-ahead: the sampler builds no matching value for it, so O2 is decided on samples
    return {"tool": "peek", "when": {"op": "regex", "arg": "q", "value": f"(?=z{letter})z{letter}+w"}, "event": "e"}


def sampled_case():
    peek = {"name": "peek", "effect": "none", "params": {"q": {"type": "string"}}}
    old = bundle(graph(["e"], [], "G"), [peek], [_peek_rule("a")])
    new = bundle(graph(["e", "f"], [cond("f", "e")], "Gp"), [peek, {"name": "do_f"}],
                 [_peek_rule("b"), {"tool": "do_f", "event": "f"}])
    return old, new, Upgrade("fresh condition", ID, {})


def test_r31_differences_cancel_and_replay_refuses():
    old, new, up = sampled_case()
    rep = check_upgrade(old, new, up)
    assert rep.classification == CONFORMANT_SAMPLED and rep.o2.ok and not rep.o2.exhaustive and rep.o3.holds
    a, b = Call("peek", {"q": "zaw"}), Call("peek", {"q": "zbw"})
    assert old.mapping.mu(a, old.harness).event == "e" and old.mapping.mu(b, old.harness).kind == "tau"
    assert new.mapping.mu(a, new.harness).kind == "tau" and new.mapping.mu(b, new.harness).event == "e"
    enf = Enforcer(old.graph, old.mapping, old.harness, clock=Clock())
    for c in (a, b):
        assert enf.pre_tool_use("s", c).allow
        enf.post_call("s", c, {"ok": True})
    r = migrate_bundle(enf.session("s"), old, new, up, S2)
    # the two differences cancel: the projected translated history is the recorded one, check (d) passes
    assert r.history_translated and r.interpretation_ok and r.abstract_old == r.abstract_new == ["e"]
    # but u = e is not a run of G' (f is missing): check (e) refuses
    assert r.code == NON_REPLAYABLE and r.session is None and r.replayable is False
    # one call alone is caught by check (d)
    enf = Enforcer(old.graph, old.mapping, old.harness, clock=Clock())
    assert enf.pre_tool_use("s", a).allow
    enf.post_call("s", a, {"ok": True})
    assert migrate_bundle(enf.session("s"), old, new, up, S2).code == INTERPRETATION_MISMATCH


# ====================================================================== results that do not follow their call
def outcome_bundle(y_event: bool = True) -> Bundle:
    """Tools x and y; x is read as ex and its result as the outcome event px; y is read as ey, or as internal."""
    tools = [{"name": "x"}, {"name": "y"} if y_event else {"name": "y", "effect": "none"}]
    rules = [{"tool": "x", "event": "ex"}] + ([{"tool": "y", "event": "ey"}] if y_event else [])
    return bundle(graph(["ex", "ey", "px"], [], "G"), tools, rules, post=[{"tool": "x", "event": "px"}])


def steps(s) -> list[tuple]:
    """The steps of a log in the order in which they were decided: (tool, 'call' or 'result')."""
    out = []
    for x in s.log:
        out.append((x["seq"], x["action"].get("tool", x["action"]["kind"]), "call"))
        if "result_seq" in x:
            out.append((x["result_seq"], x["action"].get("tool"), "result"))
    return [(t, k) for _, t, k in sorted(out)]


def test_parallel_calls_give_a_log_whose_result_does_not_follow_its_call():
    b = outcome_bundle()
    assert check_upgrade(b, b, Upgrade("identity", ID, {})).classification == CONFORMANT      # O2 holds
    enf = Enforcer(b.graph, b.mapping, b.harness, clock=Clock())
    assert enf.pre_tool_use("s", Call("x", {})).allow
    assert enf.pre_tool_use("s", Call("y", {})).allow            # admitted while x is open
    enf.post_call("s", Call("x", {}), {"ok": True})              # answers x, two steps back
    enf.close_without_result("s")                                # y is closed without a result
    s = enf.session("s")
    assert [e["kind"] for e in s.model_errors] == ["result_not_mediated"]
    assert s.open_call() is None
    assert steps(s) == [("x", "call"), ("y", "call"), ("x", "result")]
    r = migrate_bundle(s, b, b, Upgrade("identity", ID, {}), S2)
    assert r.abstract_old == ["ex", "ey", "px"]                  # the log, in the order of its steps
    assert r.detail.get("interleaved_results") is True
    # the translation puts the result directly after its call: u = ex px ey, and check (d) refuses
    assert r.code == INTERPRETATION_MISMATCH and r.interpretation_ok is False and r.abstract_new == ["ex", "px", "ey"]


def test_reordering_that_keeps_the_word_is_migrated_with_adjacent_results():
    b = outcome_bundle(y_event=False)                            # y is internal: moving px across it changes nothing
    enf = Enforcer(b.graph, b.mapping, b.harness, clock=Clock())
    assert enf.pre_tool_use("s", Call("x", {})).allow
    assert enf.pre_tool_use("s", Call("y", {})).allow
    enf.post_call("s", Call("x", {}), {"ok": True})
    enf.close_without_result("s")
    s = enf.session("s")
    assert steps(s) == [("x", "call"), ("y", "call"), ("x", "result")]
    r = migrate_bundle(s, b, b, Upgrade("identity", ID, {}), S2)
    assert r.code == MIGRATED and r.abstract_old == r.abstract_new == ["ex", "px"] and r.marking == s.marking
    assert steps(r.session) == [("x", "call"), ("x", "result"), ("y", "call")]     # every result follows its call


def test_subagent_start_between_a_call_and_its_result():
    """No failure of complete mediation of results is recorded here: a lifecycle step is not a tool call."""
    tools = [{"name": "x"}]
    rules = [{"tool": "x", "event": "ex"}, {"tool": "spawn:helper*", "event": "sp"}]
    h = harness_from_json({"tools": tools, "subagents": [{"name": "helper", "tools": ["x"]}]})
    b = Bundle(h, graph(["ex", "sp", "px"], [], "G"),
               Mapping.from_json({"rules": rules, "post_rules": [{"tool": "x", "event": "px"}]}))
    enf = Enforcer(b.graph, b.mapping, b.harness, clock=Clock())
    assert enf.pre_tool_use("s", Call("x", {})).allow
    assert enf.subagent_start("s", "helper", agent_id="h1").allow
    enf.post_call("s", Call("x", {}), {"ok": True})
    s = enf.session("s")
    assert s.model_errors == [] and s.open_call() is None
    assert steps(s) == [("x", "call"), ("spawn", "call"), ("x", "result")]
    r = migrate_bundle(s, b, b, Upgrade("identity", ID, {}), S2)
    assert r.abstract_old == ["ex", "sp", "px"] and r.abstract_new == ["ex", "px", "sp"]
    assert r.code == INTERPRETATION_MISMATCH


# ====================================================================== kinds under composition
def test_kind_preservation_is_not_closed_under_composition():
    run = [{"name": "run"}]
    rules = [{"tool": "run", "event": "t"}]
    post = [{"tool": "run", "event": "p"}]
    b0 = bundle(graph(["t", "p"], [], "G0"), run, rules, post)
    b1 = bundle(graph(["t", "p", "z"], [], "G1", external=["z"]), run, rules, post)      # z: neither kind
    b2 = bundle(graph(["t", "p", "c"], [], "G2"), run + [{"name": "extra"}],
                rules + [{"tool": "extra", "event": "c"}], post)
    u1 = Upgrade("d1", ID, {"z": "p"})                 # an event of neither kind to an outcome event
    u2 = Upgrade("d2", ID, {"c": "z"})                 # a call event to an event of neither kind
    assert "z" not in b1.mapping.call_events() and not b1.mapping.is_outcome_event("z")
    for old, new, up in ((b0, b1, u1), (b1, b2, u2)):
        rep = check_upgrade(old, new, up)
        assert rep.classification == CONFORMANT and rep.o2.ok and rep.o2.exhaustive, rep.reason
    u02 = compose(u1, u2, b0.graph, b1.graph, b2.graph)
    assert u02.eta["c"] == "p"                         # the composite maps a call event to an outcome event
    rep = check_upgrade(b0, b2, u02)
    assert rep.classification == REFUSED and "respect kinds" in rep.reason
    assert rep.o3.holds                                # refinement composes; only the kind condition fails
