"""The verdict of the upgrade check: O4 and the outcome lint are decided before the refinement branch.

A relaxation or incomparable verdict therefore implies that O1, O2, O4 and the lint hold (O4 and the lint unless
the upgrade waives them).  An upgrade whose new specification can deadlock, or whose outcome events are not kept
enabled, is refused also when O3 fails.
"""
from __future__ import annotations

from harnex.dcr import Relation
from harnex.upgrade import CONFORMANT_CLASSES, INCOMPARABLE, REFUSED, RELAXATION, Bundle, Upgrade, check_upgrade

from test_migration_time import ID, Triple, cond, graph, resp


def bundle(t: Triple) -> Bundle:
    return Bundle(t.harness, t.graph, t.mapping)


EV = ["a", "b", "c", "never"]
DEAD = [cond("never", "never"), cond("never", "c"), resp("a", "c")]        # after a, c is owed and can never run


def check(old_rels, new_rels, **kw):
    old, new = Triple(graph(EV, old_rels)), Triple(graph(EV, new_rels, "G2"))
    return check_upgrade(bundle(old), bundle(new), Upgrade("u", ID, {}, **kw))


def test_relaxation_with_a_deadlock_is_refused_by_o4():
    rep = check(DEAD + [cond("a", "b")], DEAD)
    assert not rep.o3.holds and rep.o3_relax.holds and not rep.o4.ok
    assert rep.classification == REFUSED and rep.reason.startswith("O4 liveness")
    assert check(DEAD + [cond("a", "b")], DEAD, require_liveness=False).classification == RELAXATION


def test_incomparable_with_a_deadlock_is_refused_by_o4():
    rep = check(DEAD + [cond("a", "b")], DEAD + [cond("b", "a")])
    assert not rep.o3.holds and not rep.o3_relax.holds
    assert rep.classification == REFUSED and rep.reason.startswith("O4 liveness")
    waived = check(DEAD + [cond("a", "b")], DEAD + [cond("b", "a")], require_liveness=False)
    assert waived.classification == INCOMPARABLE


def test_o1_and_o2_are_still_reported_first_and_live_upgrades_keep_their_verdict():
    live = [resp("a", "c")]
    assert check(live + [cond("a", "b")], live).classification == RELAXATION
    assert check(live + [cond("a", "b")], live + [cond("b", "a")]).classification == INCOMPARABLE
    assert check(live, live + [cond("a", "b")]).classification in CONFORMANT_CLASSES
    assert check(DEAD, DEAD + [cond("a", "b")]).reason.startswith("O4 liveness")     # O3 holds: as before


TOOLS = ["run_tests", "deploy"]
RULES = [{"tool": "run_tests", "event": "test"}, {"tool": "deploy", "event": "deploy"}]
POST = [{"tool": "run_tests", "result": {"op": "eq", "path": "status", "value": "fail"}, "event": "failed"}]


def lint_case(new_rels, **kw):
    old = Triple(graph(["test", "deploy"], [cond("test", "deploy")]), tools=TOOLS, rules=RULES)
    new = Triple(graph(["test", "deploy", "failed"], new_rels, "G2"), tools=TOOLS, rules=RULES, post_rules=POST)
    return check_upgrade(bundle(old), bundle(new), Upgrade("u", ID, {"failed": "tau"}, **kw))


def test_relaxation_whose_outcome_event_is_not_kept_enabled_is_refused_by_the_lint():
    rels = [Relation("exclude", "deploy", "failed")]                 # after deploy the outcome of run_tests is excluded
    rep = lint_case(rels)
    assert not rep.o3.holds and rep.o3_relax.holds and rep.o4.ok and not rep.outcomes["ok"]
    assert rep.classification == REFUSED and rep.reason.startswith("outcome lint")
    assert lint_case(rels, require_outcome_lint=False).classification == RELAXATION
    assert lint_case([]).classification == RELAXATION                # the lint holds: the verdict is as before
