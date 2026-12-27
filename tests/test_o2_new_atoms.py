"""Sampled O2: the atoms of the new interpretation's rules get candidates like the atoms of the old rules (constants,
neighbours, regex matching and non-matching samples, string bounds) and per-rule witnesses for conjunctions, so a new
rule that changes the meaning of an old call on values the old rules never mention is refused by O2 itself."""
import re

import pytest

from harnex.harness import Correspondence, harness_from_json
from harnex.mapping import Mapping, eval_pred
from harnex.upgrade import REFUSED, Bundle, Upgrade, check_consistency, check_upgrade
from conftest import G

PAY = [{"name": "pay", "effect": "write", "params": {"to": {"type": "string"}, "amount": {"type": "number"},
                                                     "memo": {"type": "string"}},
        "required": ["to", "amount"]}]
GRAPH = ["pay", "review"]
OLD_RULES = [{"tool": "pay", "event": "pay"}]
ETA = {"pay": "pay", "review": "review"}


def _bundle(tools, rules):
    return Bundle(harness_from_json({"tools": tools}), G(GRAPH, []), Mapping.from_json({"rules": rules}))


CHANGES = {
    "regex_pattern": {"op": "regex", "arg": "to", "value": "US13[0-9]{19}"},
    "regex_long": {"op": "regex", "arg": "to", "value": ".{12,}"},
    "gt_string": {"op": "gt", "arg": "to", "value": "zzz"},
    "lt_string": {"op": "lt", "arg": "to", "value": "!"},
    "gt_number": {"op": "gt", "arg": "amount", "value": 9999},
    "ge_float": {"op": "ge", "arg": "amount", "value": 1234.5},
    "and_eq_gt": {"op": "and", "preds": [{"op": "eq", "arg": "to", "value": "US133000000121212121212"},
                                        {"op": "gt", "arg": "amount", "value": 9999}]},
    "and_regex_prefix_le": {"op": "and", "preds": [{"op": "regex", "arg": "to", "value": "GB[0-9]{4}.*"},
                                                  {"op": "prefix", "arg": "memo", "value": "refund"},
                                                  {"op": "le", "arg": "amount", "value": 50}]},
}


@pytest.mark.parametrize("name", sorted(CHANGES))
def test_o2_sees_new_rule_atoms(name):
    pred = CHANGES[name]
    old = _bundle(PAY, OLD_RULES)
    new = _bundle(PAY, [{"tool": "pay", "when": pred, "event": "review"}] + OLD_RULES)
    rep = check_consistency(old, new, Correspondence(), ETA)
    assert not rep.ok and not rep.exhaustive, name
    v = rep.violations[0]
    assert eval_pred(pred, v["args"][0]) and v["expected"] == ["pay"] and v["got"] == ["review"]
    up = check_upgrade(old, new, Upgrade("u", Correspondence()))
    assert up.classification == REFUSED and up.reason.startswith("O2"), up.reason


@pytest.mark.parametrize("name", ["regex_pattern", "gt_number", "and_eq_gt"])
def test_o2_new_rule_atoms_pulled_back_through_rho(name):
    """The new tool renames the parameters (to -> iban, amount -> value); the new rule's atoms are over the new names
    and reach O2 through the declared argument template."""
    ren = {"to": "iban", "amount": "value"}
    pred = CHANGES[name]
    pred_new = eval(re.sub(r"'arg': '(\w+)'", lambda m: f"'arg': '{ren.get(m.group(1), m.group(1))}'", repr(pred)))
    new_tools = [{"name": "transfer", "effect": "write",
                  "params": {"iban": {"type": "string"}, "value": {"type": "number"}, "memo": {"type": "string"}},
                  "required": ["iban", "value"]}]
    rho = Correspondence.from_json([{"type": "rename", "from": "pay", "to": {
        "tool": "transfer", "args": {"iban": "$to", "value": "$amount", "memo": "$memo"}}}])
    old = _bundle(PAY, OLD_RULES)
    same = _bundle(new_tools, [{"tool": "transfer", "event": "pay"}])
    assert check_consistency(old, same, rho, ETA).ok
    new = _bundle(new_tools, [{"tool": "transfer", "when": pred_new, "event": "review"},
                              {"tool": "transfer", "event": "pay"}])
    rep = check_consistency(old, new, rho, ETA)
    assert not rep.ok
    assert eval_pred(pred, rep.violations[0]["args"][0])


def test_o2_conjunction_with_old_guard():
    """Old: big payments (amount > 100) are 'review', others 'pay'.  New: payments to US13... above 100 become 'pay'.
    Only a call that satisfies the old guard and the new regex together shows the change."""
    old_rules = [{"tool": "pay", "when": {"op": "gt", "arg": "amount", "value": 100}, "event": "review"},
                 {"tool": "pay", "event": "pay"}]
    new_rules = [{"tool": "pay", "when": {"op": "and", "preds": [
        {"op": "regex", "arg": "to", "value": "US13[0-9]{19}"}, {"op": "gt", "arg": "amount", "value": 100}]},
        "event": "pay"}] + old_rules
    rep = check_consistency(_bundle(PAY, old_rules), _bundle(PAY, new_rules), Correspondence(), ETA)
    assert not rep.ok
    a = rep.violations[0]["args"][0]
    assert re.fullmatch("US13[0-9]{19}", a["to"]) and a["amount"] > 100


def test_o2_new_rule_atoms_no_false_alarm():
    """A new guarded rule that keeps the meaning (same event) is not reported, and an exhaustive check (finite
    domains) is unaffected."""
    old = _bundle(PAY, OLD_RULES)
    for pred in CHANGES.values():
        new = _bundle(PAY, [{"tool": "pay", "when": pred, "event": "pay"}] + OLD_RULES)
        assert check_consistency(old, new, Correspondence(), ETA).ok
    tools = [{"name": "pay", "effect": "write", "params": {"mode": {"enum": ["a", "b"]}}, "required": ["mode"]}]
    old_e = _bundle(tools, OLD_RULES)
    new_e = _bundle(tools, [{"tool": "pay", "when": {"op": "eq", "arg": "mode", "value": "b"}, "event": "pay"}]
                    + OLD_RULES)
    rep = check_consistency(old_e, new_e, Correspondence(), ETA)
    assert rep.ok and rep.exhaustive and rep.checked == 2
