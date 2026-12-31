"""Upgrades Delta = (H', rho, mu', G') and the obligations O1-O4.

Classification:
  * refused(reason)  -- the two timed specifications measure time differently, or O1 (coverage) or O2 (mapping
                        consistency) fails, or O4 fails while liveness is required, or the outcome lint fails
                        while it is required.  These are decided in this order and before O3 is consulted;
  * conformant       -- O1, O2, O3 hold (and O4 and the outcome lint, each unless waived);
  * relaxation       -- O1, O2 hold (and O4 and the lint, unless waived), O3 fails but G <= G' (new spec
                        strictly more permissive);
  * incomparable     -- O1, O2 hold (and O4 and the lint, unless waived), neither G' <= G nor G <= G'.
"""
from __future__ import annotations

import itertools
import json
import random
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .dcr import Graph, LivenessReport, liveness, load_graph, reachable
from .harness import (Action, ActionTemplate, Call, ComposedCorrespondence, Correspondence, Harness, RhoRule,
                      load_harness)
from .mapping import (Mapping, arg_vectors, atoms, coverage, instance_principals, load_mapping, CoverageReport,
                      unrealizable_events, _instantiate, result_vectors, outcome_lint, DENY, eval_pred, _ABSENT,
                      _candidates_from_atoms, _nested_candidates, unexercisable_regex)
from .refine import (RefinementResult, graph_hash, invert_eta, normalize_eta, project, refines,
                     verify_certificate)

CONFORMANT, RELAXATION, INCOMPARABLE, REFUSED = "conformant", "relaxation", "incomparable", "refused"
CONFORMANT_SAMPLED = "conformant_sampled"     # O1-O4 hold, but O1 or O2 sampled argument domains
CONFORMANT_CLASSES = (CONFORMANT, CONFORMANT_SAMPLED)


# ------------------------------------------------------------------- bundles
@dataclass
class Bundle:
    harness: Harness
    graph: Graph
    mapping: Mapping
    path: str = ""


def load_bundle(d: str | Path) -> Bundle:
    d = Path(d)
    return Bundle(load_harness(d / "harness.json"), load_graph(d / "spec.dcr.json"),
                  load_mapping(d / "mapping.json"), str(d))


@dataclass
class Upgrade:
    name: str
    rho: Correspondence
    eta: dict[str, str | None] = field(default_factory=dict)
    old_dir: str | None = None
    new_dir: str | None = None
    note: str = ""
    require_liveness: bool = True
    path: str | None = None          # file the upgrade was loaded from (for gate hashes)
    require_outcome_lint: bool = True   # refuse if (G', mu') violates the outcome-enabledness invariant (R23)

    @staticmethod
    def from_json(d: dict, base: Path | None = None) -> "Upgrade":
        def res(p: str | None) -> str | None:
            if p is None:
                return None
            pp = Path(p)
            return str(pp if pp.is_absolute() or base is None else (base / pp).resolve())
        eta = {k: (None if v in (None, "tau") else v) for k, v in d.get("eta", {}).items()}
        return Upgrade(d.get("name", ""), Correspondence.from_json(d.get("rho", [])), eta,
                       res(d.get("from")), res(d.get("to")), d.get("note", ""),
                       bool(d.get("require_liveness", True)),
                       require_outcome_lint=bool(d.get("require_outcome_lint", True)))

    def to_json(self) -> dict:
        d = {"name": self.name, "from": self.old_dir, "to": self.new_dir, "note": self.note,
             "rho": self.rho.to_json(), "eta": {k: (v if v is not None else "tau") for k, v in self.eta.items()},
             "require_liveness": self.require_liveness}
        if not self.require_outcome_lint:
            d["require_outcome_lint"] = False
        return d


def load_upgrade(path: str | Path) -> Upgrade:
    p = Path(path)
    with open(p, encoding="utf-8") as f:
        up = Upgrade.from_json(json.load(f), p.parent)
    up.path = str(p)
    return up


# --------------------------------------------------------------------- O2
@dataclass
class ConsistencyReport:
    ok: bool
    exhaustive: bool
    checked: int
    classes: list[dict]
    violations: list[dict]
    warnings: list[str]

    def to_json(self) -> dict:
        return {"ok": self.ok, "exhaustive": self.exhaustive, "checked": self.checked,
                "classes": self.classes, "violations": self.violations[:20],
                "violation_count": len(self.violations), "warnings": self.warnings}


def _extra_constants(old_tool: str, rho: Correspondence, new_map: Mapping) -> dict[str, list[Any]]:
    """Constants of mu' predicates, pulled back through rho argument templates onto old params."""
    out: dict[str, list[Any]] = {}
    targets: list[tuple[str, dict | None]] = [(old_tool, None)]
    for r in rho.rules:
        if r.type != "merge" and r.src and _glob(old_tool, r.src[0]):
            targets += [(t.tool, t.args) for t in r.dst]
            for a in atoms(r.when):
                out.setdefault(a["arg"].split(".")[0], [])
    for new_tool, tmpl in targets:
        for _, rule in list(new_map.rules_for(new_tool)) + list(new_map.post_rules_for(new_tool)):
            for a in atoms(rule.when):
                top = a["arg"].split(".")[0]
                vals = a.get("values", []) if a["op"] == "in" else [a.get("value")]
                if tmpl is None:
                    out.setdefault(top, []).extend(vals)
                else:
                    src = tmpl.get(top)
                    if isinstance(src, str) and src.startswith("$") and not src.startswith("$$"):
                        out.setdefault(src[1:].split(".")[0], []).extend(vals)
                    elif src is None and tmpl.get("*") == "*":          # passed-through argument
                        out.setdefault(top, []).extend(vals)
    return out


def _pull_back(p: Any, tmpl: ActionTemplate | None) -> tuple[Any, bool]:
    """Predicate ``p`` over the arguments of a translated call, rewritten over the arguments of the old call through
    the rho argument template (None or ``args=None``: arguments copied).  Returns (predicate, complete); an atom over
    an argument that the template does not take from the old call (a literal) becomes True and complete is False."""
    if not isinstance(p, dict):
        return p, True
    op = p["op"]
    if op in ("and", "or"):
        parts = [_pull_back(q, tmpl) for q in p["preds"]]
        return {**p, "preds": [q for q, _ in parts]}, all(c for _, c in parts)
    if op == "not":
        q, c = _pull_back(p["pred"], tmpl)
        return {**p, "pred": q}, c
    if tmpl is None or tmpl.args is None:
        return p, True
    top, dot, rest = p["arg"].partition(".")
    src = tmpl.args.get(top)
    if isinstance(src, str) and src.startswith("$") and not src.startswith("$$"):
        return {**p, "arg": src[1:] + dot + rest}, True
    if src is None and (tmpl.keep or tmpl.args.get("*") == "*"):   # copied / passed-through argument
        return p, True
    return True, False


def _new_rule_preds(old_tool: str, rho: Correspondence, new_map: Mapping) -> list[tuple[Any, bool]]:
    """Argument predicates of the mu' rules (pre- and post-call) of the tools that calls of ``old_tool`` translate
    to (the targets of _extra_constants), pulled back onto the old call's arguments (see _pull_back)."""
    targets: list[tuple[str, ActionTemplate | None]] = [(old_tool, None)]
    for r in rho.rules:
        if r.type != "merge" and r.src and _glob(old_tool, r.src[0]):
            targets += [(t.tool, t) for t in r.dst]
    out: list[tuple[Any, bool]] = []
    for new_tool, tmpl in targets:
        for _, rule in list(new_map.rules_for(new_tool)) + list(new_map.post_rules_for(new_tool)):
            if isinstance(rule.when, dict):
                out.append(_pull_back(rule.when, tmpl))
    return out


def _targeted_vectors(tool: Any, new_preds: list[tuple[Any, bool]], bases: list[dict], seen: set[str],
                      seed: int = 0, max_combos: int = 256, max_witnesses: int = 8) -> list[dict]:
    """Argument vectors aimed at the rules of mu' (sampled O2).  The atoms of mu' get the treatment that the atoms of
    mu get in arg_vectors (constants, neighbours, prefix variants, a value outside all constants, regex matching and
    non-matching samples): every base vector with one argument replaced by such a candidate, and every base vector
    with the arguments of one mu' rule set to a witness that satisfies all atoms of that rule together (needed for
    conjunctions; up to ``max_witnesses`` per rule, searched among at most ``max_combos`` combinations of the rule's
    candidates).  Deterministic for a given ``seed``; vectors already in ``seen`` (JSON) are skipped."""
    rng = random.Random(seed)

    def finite(name: str) -> list[Any] | None:
        s = tool.params.get(name, {})
        if "enum" in s:
            return list(s["enum"])
        return [True, False] if s.get("type") == "boolean" else None

    def cands(name: str, ats: list[dict]) -> list[Any]:
        dom = finite(name)
        if dom is None:
            nested = any("." in a["arg"] for a in ats)
            dom = _nested_candidates(name, ats) if nested else _candidates_from_atoms(ats)
            if not nested:                         # strings below a string bound (lt / le / gt / ge)
                for a in ats:
                    v = a.get("value")
                    if a["op"] in ("lt", "le", "gt", "ge") and isinstance(v, str):
                        dom = dom + [v[:-1], ""] + ([chr(ord(v[0]) - 1)] if v and ord(v[0]) > 0 else [])
        if name not in tool.required:
            dom = dom + [_ABSENT]
        return dom

    def put(base: dict, assign: dict) -> dict:
        v = dict(base)
        for k, x in assign.items():
            if x is _ABSENT:
                v.pop(k, None)
            else:
                v[k] = x
        return v

    by_param: dict[str, list[dict]] = {}
    for p, _ in new_preds:
        for a in atoms(p):
            by_param.setdefault(a["arg"].split(".")[0], []).append(a)
    singles = [(name, c) for name, ats in by_param.items() for c in cands(name, ats)]
    witnesses: list[dict] = []
    for p, _ in new_preds:
        rp: dict[str, list[dict]] = {}
        for a in atoms(p):
            rp.setdefault(a["arg"].split(".")[0], []).append(a)
        if len(rp) < 2:
            continue                                   # one argument: covered by the single replacements
        names = list(rp)
        # candidates that satisfy all of the rule's atoms on their argument first (a conjunction's witness is then
        # the first combination); over max_combos: the product of the leading candidates, then random choices
        doms = [sorted(cands(n, rp[n]), key=lambda c, n=n: not all(eval_pred(a, put({}, {n: c})) for a in rp[n]))
                for n in names]
        total = 1
        for d in doms:
            total *= len(d)
        if total <= max_combos:
            combos: Any = itertools.product(*doms)
        else:
            k = max(1, int(max_combos ** (1.0 / len(doms))))
            combos = itertools.chain(itertools.product(*(d[:k] for d in doms)),
                                     (tuple(rng.choice(d) for d in doms) for _ in range(max_combos - k ** len(doms))))
        found = 0
        for combo in combos:
            w = put({}, dict(zip(names, combo)))
            if eval_pred(p, w):
                witnesses.append(dict(zip(names, combo)))
                found += 1
                if found >= max_witnesses:
                    break
    out: list[dict] = []
    for base in bases:
        for assign in [{n: c} for n, c in singles] + witnesses:
            v = put(base, assign)
            key = json.dumps(v, sort_keys=True, default=str)
            if key not in seen:
                seen.add(key)
                out.append(v)
    return out


def _glob(name: str, pat: str) -> bool:
    import fnmatch
    return fnmatch.fnmatchcase(name, pat)


def check_consistency(old: Bundle, new: Bundle, rho: Correspondence, eta: dict[str, str | None],
                      max_vectors: int = 2048, samples: int = 64, seed: int = 0) -> ConsistencyReport:
    """O2: for every old action a with mu(a) != tau: eta(alpha_mu'(rho(a))) = mu(a);
    for tau-actions: eta(alpha_mu'(rho(a))) is empty.  Enumerates rule-match classes of mu
    (and rho, mu') over generated argument vectors (exhaustive on finite domains, sampled otherwise)."""
    violations: list[dict] = []
    warnings: list[str] = []
    classes: Counter = Counter()
    exhaustive = True
    checked = 0
    merge_sources = {s for r in rho.rules if r.type == "merge" for s in r.src}
    late_violations: list[dict] = []           # found by the vectors aimed at mu' rules (_targeted_vectors)
    violations += check_kinds(old, new, eta)
    sampled_tools: set[str] = set()

    def post_relevant(name: str) -> list:
        """Post rules (old for the tool, new for its translation targets) whose result predicates matter."""
        tgt = {name} | {t.tool for r in rho.rules if r.type != "merge" and _glob(name, r.src[0]) for t in r.dst}
        rs = [r for _, r in old.mapping.post_rules_for(name)]
        for t in tgt:
            rs += [r for _, r in new.mapping.post_rules_for(t)]
        return rs

    for tool in old.harness.tools.values():
        mu_rules = old.mapping.rules_for(tool.name)
        has_single = any(r.type != "merge" and _glob(tool.name, r.src[0]) for r in rho.rules)
        if tool.name in merge_sources and not has_single and tool.name not in new.harness.tools \
                and new.harness.unknown_tools != "tau":
            # a singleton token of this tool has no translation (identity target absent): logs containing it
            # outside a complete merge window are untranslatable, so there is no singleton obligation
            warnings.append(f"{tool.name}: only translated as part of a merge; in-flight prefixes ending "
                            f"inside a merge window are non-migratable")
            continue
        # otherwise every singleton token (rho rule or identity) is checked, including merge sources
        preds = [r.when for _, r in mu_rules if r.when is not None]
        preds += [r.when for r in rho.rules if r.type != "merge" and r.when is not None and _glob(tool.name, r.src[0])]
        post_rel = post_relevant(tool.name)
        preds += [r.when for r in post_rel if r.when is not None]
        vs = arg_vectors(tool, preds, _extra_constants(tool.name, rho, new.mapping), max_vectors, samples, seed)
        exhaustive &= vs.exhaustive
        warnings += vs.warnings
        rvs = result_vectors([r.result for r in post_rel if r.result is not None], seed=seed) if post_rel else []
        hit_rules: set[int | None] = set()
        principals = instance_principals(old.mapping, old.harness, tool.name)
        principals += [x for x in instance_principals(new.mapping, old.harness, tool.name) if x not in principals]
        # sampled domains: vectors aimed at the rules of mu' are added (their violations are reported after those of
        # the generated vectors, so the first violation of an upgrade refused without them is unchanged)
        new_preds = [] if vs.exhaustive else _new_rule_preds(tool.name, rho, new.mapping)
        seen_vecs = {json.dumps(x, sort_keys=True, default=str) for x in vs.vectors} if new_preds else set()
        for rx in unexercisable_regex([a for q, _ in new_preds for a in atoms(q)]):
            warnings.append(f"{tool.name}: no matching sample constructed for regex {rx!r} of a mu' rule; calls it "
                            f"guards may be unexercised (sampled)")

        def check_vector(p: str, args: dict, sink: list[dict]) -> tuple:
            nonlocal checked
            a = Call(tool.name, args, p)
            checked += 1
            v = _check_seq([a], old, new, rho, eta)
            hit_rules.add(v["mu_rule"])
            key = (tool.name, v["mu_rule"], v["rho_rules"], v["mu2_rules"])
            classes[key] += 1
            if v["violation"]:
                sink.append(v)
            if not post_rel or v.get("old") == "deny":
                return key
            # O2 with results (R25): exact when the post rules agree syntactically, else sampled results
            if _exact_results(a, old, new, rho, eta):
                return key
            sampled_tools.add(tool.name)
            for res in rvs:
                checked += 1
                vr = _check_seq([a], old, new, rho, eta, [res])
                if vr["violation"]:
                    sink.append(vr)
                    break
            return key

        for p in principals:
            bases: dict[tuple, dict] = {}
            for args in vs.vectors:
                bases.setdefault(check_vector(p, args, violations), args)
            if new_preds:                          # one base vector per rule-match class (mu, rho, mu')
                for args in _targeted_vectors(tool, new_preds, list(bases.values()), set(seen_vecs), seed):
                    check_vector(p, args, late_violations)
        shadowed = False
        for k, rr in mu_rules:
            if k not in hit_rules and not shadowed:
                if vs.exhaustive:
                    # exhaustive enumeration: no argument vector reaches it -- a dead rule, the verdict is exact
                    warnings.append(f"{tool.name}: mu rule #{k} is unreachable (no argument value matches it first)")
                else:
                    # a reachable rule that the samples missed: O2 is not decided for it -> sampled verdict
                    exhaustive = False
                    warnings.append(f"{tool.name}: mu rule #{k} never exercised by generated vectors "
                                    f"(O2 reported as sampled)")
            if rr.when is None and rr.principal == "*":
                shadowed = True                    # later rules of this tool cannot match
    # merge rules: n -> 1 on contiguous sequences
    for r in rho.rules:
        if r.type != "merge":
            continue
        tools = [old.harness.tools.get(s) for s in r.src]
        if any(t is None for t in tools):
            violations.append({"rule": r.to_json(), "violation": "merge source tool not in old harness"})
            continue
        vsets = [arg_vectors(t, [x.when for _, x in old.mapping.rules_for(t.name) if x.when is not None],
                             None, 64, 16, seed) for t in tools]  # type: ignore[union-attr]
        exhaustive = False
        warnings.append(f"merge {r.src}: argument vectors sampled")
        n = max(len(v.vectors) for v in vsets)
        for k in range(n):
            seq: list[Action] = [Call(t.name, vsets[j].vectors[k % len(vsets[j].vectors)])  # type: ignore[union-attr]
                                 for j, t in enumerate(tools)]
            checked += 1
            v = _check_seq(seq, old, new, rho, eta)
            classes[("+".join(r.src), v["mu_rule"], v["rho_rules"], v["mu2_rules"])] += 1
            if v["violation"]:
                violations.append(v)
        mrel = [x for s in r.src for x in post_relevant(s)] + \
            [x for t in r.dst for _, x in new.mapping.post_rules_for(t.tool)]
        if mrel:                                   # merges with results: sampled
            rvs = result_vectors([x.result for x in mrel if x.result is not None], seed=seed)
            sampled_tools.add("+".join(r.src))
            for k in range(max(n, len(rvs))):
                seq = [Call(t.name, vsets[j].vectors[k % len(vsets[j].vectors)])  # type: ignore[union-attr]
                       for j, t in enumerate(tools)]
                res = [rvs[(k + j) % len(rvs)] for j in range(len(seq))]
                checked += 1
                v = _check_seq(seq, old, new, rho, eta, res)
                if v["violation"]:
                    violations.append(v)
                    break
    violations += late_violations
    if sampled_tools:
        exhaustive = False
        warnings.append(f"O2 with results decided on sampled results (post rules do not agree syntactically) "
                        f"for {sorted(sampled_tools)}")
    cls =[{"tool": k[0], "mu_rule": k[1], "rho_rules": list(k[2]), "mu2_rules": list(k[3]), "vectors": c}
           for k, c in classes.items()]
    return ConsistencyReport(not violations, exhaustive, checked, cls, violations, sorted(set(warnings)))


def _check_seq(seq: list[Action], old: Bundle, new: Bundle, rho: Correspondence,
               eta: dict[str, str | None], results: list | None = None) -> dict:
    """O2 on one group; with ``results`` (aligned with ``seq``) O2 with results (R25): the translated calls get
    the results by the rule's carrier and both sides include the outcome events."""
    mus = [old.mapping.mu(a, old.harness) for a in seq]
    out: dict = {"actions": [getattr(a, "tool", str(a)) for a in seq], "args": [getattr(a, "args", {}) for a in seq],
                 "principal": getattr(seq[0], "principal", "main"),
                 "mu_rule": mus[0].rule if len(seq) == 1 else tuple(m.rule for m in mus),
                 "rho_rules": (), "mu2_rules": (), "violation": ""}
    if any(m.kind == "deny" for m in mus):
        out["violation"] = ""     # old enforcer denies: no obligation ...
        out["old"] = "deny"
        if any(m.kind == "deny" and m.explicit for m in mus):
            # ... except for an explicit forbidden target (bottom): the translation must stay forbidden under mu'
            tr = rho.translate(seq, new.harness)
            new_res = [new.mapping.mu(b, new.harness) for b in tr.actions]
            out["rho_rules"] = tuple(s.rule for s in tr.segments)
            out["mu2_rules"] = tuple(r.rule for r in new_res)
            out["translated"] = [getattr(b, "tool", str(b)) for b in tr.actions]
            out["expected"], out["got"] = ["<forbidden>"], [r.event or r.kind for r in new_res]
            if not any(r.kind == "deny" for r in new_res):
                out["violation"] = (f"call forbidden by mu (rule #{[m.rule for m in mus if m.explicit][0]}) is "
                                    f"allowed after translation: mu'(rho(a)) = "
                                    f"{[r.event if r.kind == 'event' else r.kind for r in new_res]}")
        return out
    with_results = results is not None and any(r is not None for r in results)
    expected: list[str] = []
    outcome_old: list[str] = []
    for k, (a, m) in enumerate(zip(seq, mus)):
        if m.kind == "event":
            expected.append(m.event)  # type: ignore[arg-type]
        if with_results and results[k] is not None:  # type: ignore[index]
            o = old.mapping.post_mu(a, results[k], old.harness)  # type: ignore[index]
            if o.kind == "event":
                expected.append(o.event)  # type: ignore[arg-type]
                outcome_old.append(o.event)  # type: ignore[arg-type]
    if with_results:
        tr, carried = rho.translate_results(seq, results, new.harness)
    else:
        tr, carried = rho.translate(seq, new.harness), [None] * 0
    out["rho_rules"] = tuple(s.rule for s in tr.segments)
    new_res = [new.mapping.mu(b, new.harness) for b in tr.actions]
    out["mu2_rules"] = tuple(r.rule for r in new_res)
    out["translated"] = [getattr(b, "tool", str(b)) for b in tr.actions]
    denied = [r.reason for r in new_res if r.kind == "deny"]
    raw: list[str] = []
    outcome_new: list[str] = []
    for j, (b, r) in enumerate(zip(tr.actions, new_res)):
        if r.kind == "event":
            raw.append(r.event)  # type: ignore[arg-type]
        if with_results and carried[j] is not None and r.kind != "deny":
            o2 = new.mapping.post_mu(b, carried[j], new.harness)
            if o2.kind == "event":
                raw.append(o2.event)  # type: ignore[arg-type]
                outcome_new.append(o2.event)  # type: ignore[arg-type]
    unknown = [e for e in raw if e not in eta]
    got = project([e for e in raw if e in eta], eta)
    out["expected"] = expected
    out["got"] = got
    if with_results:
        out["results"] = [r.to_json() if r is not None else None for r in results]  # type: ignore[union-attr]
        out["outcome_old"], out["outcome_new"] = outcome_old, outcome_new
        out["result_carriers"] = [getattr(b, "tool", str(b)) for b, c in zip(tr.actions, carried) if c is not None]
    tag = (f" with result {[r.to_json() if r is not None else None for r in results]} (old outcome "  # type: ignore[union-attr]
           f"{outcome_old or 'tau'}, new outcome {outcome_new or 'tau'})") if with_results else ""
    if denied:
        out["violation"] = ("allowed call forbidden after translation: " if any(
            r.kind == "deny" and r.explicit for r in new_res) else "translated action denied by new mapping: ") \
            + "; ".join(denied)
    elif unknown:
        out["violation"] = f"translated history maps to events {unknown} that are not events of G'" + tag
    elif got != expected:
        what = "alpha_mu'(rho(a, r))" if with_results else "alpha_mu'(rho(a))"
        out["violation"] = (f"eta({what}) = {got} but alpha_mu(a{', r' if with_results else ''}) = {expected}"
                            + tag)
    return out


def _post_signature(mapping: Mapping, a: Action, eta: dict[str, str | None] | None = None) -> list | None:
    """The post rules that can match call ``a`` (after their argument predicates), as (result predicate,
    target) in order, cut after the first one without result predicate; targets mapped by ``eta`` (None = tau).
    None if ``a`` is not a call.  Two equal signatures give the same outcome on every result (R25, exact path)."""
    if not isinstance(a, Call):
        return None
    sig: list = []
    for k, r in enumerate(mapping.post_rules):
        if not r.matches_call(a.tool, a.principal, a.args):
            continue
        m = _instantiate(r.event, k, a.principal, "post rule")
        ev = m.event if m.kind == "event" else None
        if eta is not None and ev is not None:
            ev = eta.get(ev, "<unknown:" + ev + ">")
        sig.append((json.dumps(r.result, sort_keys=True), ev))
        if r.result is None:
            break
    while sig and sig[-1][1] is None and sig[-1][0] == "null":
        sig.pop()                                  # a trailing unconditional tau rule is the default
    return sig


def _exact_results(a: Call, old: Bundle, new: Bundle, rho: Correspondence, eta: dict[str, str | None]) -> bool:
    """Exact (syntactic) test of O2 with results for one call (R25): the carrier of rho(a) passes the result
    unchanged and its post rules list the same result predicates in the same order as those of the old call,
    with targets that eta maps to the old targets."""
    tr, carried = rho.translate_results([a], [0], new.harness)
    idx = [j for j, c in enumerate(carried) if c is not None]
    old_sig = _post_signature(old.mapping, a)
    if not idx:
        return not any(ev is not None for _, ev in (old_sig or []))
    # the outcome must stay last in the projected word: no call after the carrier contributes an old event
    for b in tr.actions[idx[0] + 1:]:
        m = new.mapping.mu(b, new.harness)
        if m.kind == "deny" or (m.kind == "event" and eta.get(m.event) is not None):  # type: ignore[arg-type]
            return False
    return old_sig == _post_signature(new.mapping, tr.actions[idx[0]], eta)


def check_kinds(old: Bundle, new: Bundle, eta: dict[str, str | None]) -> list[dict]:
    """eta respects kinds (R25): outcome events of G' go to outcome events of G or tau, call events of G' not to
    outcome events of G; post rules of mu' target events of G'.  Vacuous without post rules."""
    if not (old.mapping.post_rules or new.mapping.post_rules):
        return []
    out = []
    for e in new.graph.events:
        v = eta.get(e)
        if v is None:
            continue
        n_out = new.mapping.is_outcome_event(e)
        n_call = e in new.mapping.call_events()
        o_out = old.mapping.is_outcome_event(v)
        if n_out and not o_out:
            out.append({"violation": f"eta maps outcome event {e!r} of G' to {v!r}, which is not an outcome event "
                                     f"of G (eta must respect kinds)", "event": e, "eta": v})
        elif n_call and o_out:
            out.append({"violation": f"eta maps call event {e!r} of G' to outcome event {v!r} of G (eta must "
                                     f"respect kinds)", "event": e, "eta": v})
    for e in sorted(new.mapping.outcome_events()):
        if e not in new.graph.index:
            out.append({"violation": f"post rule of mu' targets {e!r}, which is not an event of G'", "event": e})
    return out


# --------------------------------------------------------------- report
@dataclass
class UpgradeReport:
    name: str
    classification: str
    reason: str
    o1: CoverageReport
    o2: ConsistencyReport
    o3: RefinementResult
    o3_relax: RefinementResult | None
    o4: LivenessReport
    stats: dict
    warnings: list[str]
    fast_path: str | None = None
    structural: tuple[bool, str] = (False, "")
    realizability: dict = field(default_factory=dict)
    timing: dict = field(default_factory=dict)        # {"timed": bool, "old": constants, "new": constants}
    outcomes: dict = field(default_factory=dict)      # outcome-enabledness lint of (G', mu') (R23), if post rules

    def to_json(self) -> dict:
        extra = {"outcomes_lint": self.outcomes} if self.outcomes else {}
        return {**self._json(), **extra}

    def _json(self) -> dict:
        return {"upgrade": self.name, "classification": self.classification, "reason": self.reason,
                "timed": bool(self.timing.get("timed", False)),
                "time_constants": {k: v for k, v in self.timing.items() if k != "timed"},
                "realizability": self.realizability,
                "fast_path": self.fast_path,
                "structural": {"ok": self.structural[0], "reason": self.structural[1]},
                "obligations": {
                    "O1_coverage": self.o1.to_json(),
                    "O2_consistency": self.o2.to_json(),
                    "O3_refinement": self.o3.to_json(),
                    "O3_relaxation": self.o3_relax.to_json() if self.o3_relax else None,
                    "O4_liveness": self.o4.to_json()},
                "stats": self.stats, "warnings": self.warnings}

    def to_text(self) -> str:
        def mark(b: bool) -> str:
            return "PASS" if b else "FAIL"
        lines = [f"Harnex upgrade check: {self.name}",
                 f"  classification: {self.classification.upper()}" + (f"  ({self.reason})" if self.reason else "")]
        if self.timing.get("timed"):
            lines.append(f"  timed DCR: old {self.timing.get('old')}  new {self.timing.get('new')}")
        o1 = self.o1
        lines.append(f"  O1 coverage      {mark(o1.ok)}  exhaustive={o1.exhaustive}  tools={len(o1.tools)}")
        for t in o1.tools:
            if not t.covered:
                lines.append(f"      uncovered: {t.tool} (principal {t.principal}) args={t.witness} -> {t.witness_result}")
        if o1.unknown_events:
            lines.append(f"      mapping targets unknown events: {o1.unknown_events}")
        o2 = self.o2
        lines.append(f"  O2 consistency   {mark(o2.ok)}  exhaustive={o2.exhaustive}  vectors={o2.checked}  classes={len(o2.classes)}")
        for v in o2.violations[:5]:
            lines.append(f"      {v.get('actions')} {v.get('args')}: {v['violation']}")
        if self.outcomes:
            lines.append(f"  outcome lint(G') {mark(self.outcomes['ok'])}  pairs={self.outcomes['pairs']}"
                         + ("" if self.outcomes.get("required", True) else "  (waived: require_outcome_lint false)"))
            for v in self.outcomes["violations"][:3]:
                lines.append(f"      {v['outcome_event']} after {v['pre_event'] or 'tau'}: "
                             + (f"witness {v['witness']}" if "witness" in v else v.get("reason", "")))
        o3 = self.o3
        if self.fast_path == "structural":
            lines.append("  O3 refinement    PASS  fast path: structural extension (Thm 5), no state exploration")
        else:
            lines.append(f"  O3 refinement    {mark(o3.holds)}  product={o3.product_size} pairs, {o3.seconds*1000:.1f} ms"
                         + ("  [structural fast path also applies]" if self.structural[0] else ""))
        if not self.structural[0]:
            lines.append(f"      structural (Thm 5) n/a: {self.structural[1]}")
        if not o3.holds:
            lines.append(f"      counterexample ({o3.kind}): {o3.counterexample} -> eta: {o3.projected}")
        if self.o3_relax is not None:
            lines.append(f"  O3' G <= G'       {mark(self.o3_relax.holds)}")
        o4 = self.o4
        lines.append(f"  O4 liveness      {mark(o4.ok)}  reach(G')={o4.reach_size}")
        for d in o4.deadlocks[:3]:
            lines.append(f"      deadlock after {d}")
        for d in o4.livelocks[:3]:
            lines.append(f"      livelock after {d}")
        s = self.stats
        lines.append(f"  stats: |E|={s['events_old']} |E'|={s['events_new']} reach(G)={s['reach_old']} "
                     f"reach(G')={s['reach_new']} total={s['seconds_total']*1000:.1f} ms")
        for w in self.warnings[:10]:
            lines.append(f"  warning: {w}")
        return "\n".join(lines)


_REACH_MEMO: dict[tuple[str, int | None], int] = {}
_LIVE_MEMO: dict[tuple[str, int | None], LivenessReport] = {}


def time_convention_clash(g: Graph, gp: Graph) -> str:
    """Empty unless both graphs are timed and measure time differently (time source, or the unit with
    timestamps).  Such graphs have no common time step: the refinement G' <= G, which shares the time step, and the
    comparison of timed histories at a migration are then meaningless, so the upgrade is refused."""
    def conv(x: Graph):
        return None if not x.timed else (("steps",) if x.time_source == "steps" else ("timestamps", x.time_unit))
    a, b = conv(g), conv(gp)
    if a is None or b is None or a == b:
        return ""
    return f"time convention: the specifications measure time differently (old: {a}, new: {b})"


def reach_size(g: Graph, limit: int | None = 500000) -> int:
    """|reach(G)|, memoised by graph hash (check-chain reuses reach tables)."""
    key = (graph_hash(g), limit)
    if key not in _REACH_MEMO:
        _REACH_MEMO[key] = len(reachable(g, limit=limit))
    return _REACH_MEMO[key]


def liveness_memo(g: Graph, limit: int | None = 500000) -> LivenessReport:
    key = (graph_hash(g), limit)
    if key not in _LIVE_MEMO:
        _LIVE_MEMO[key] = liveness(g, limit=limit)
    return _LIVE_MEMO[key]


def check_upgrade(old: Bundle, new: Bundle, up: Upgrade, reach_limit: int | None = 500000,
                  full: bool = False, certificate: bool = False) -> UpgradeReport:
    """Check O1-O4 and classify.  If the structural condition (Thm 5) holds, O3 is discharged without
    exploration (``fast_path='structural'``) unless ``full`` is set, in which case the joint BFS runs too."""
    t0 = time.perf_counter()
    warnings: list[str] = []
    eta = normalize_eta(new.graph, old.graph, up.eta)
    t = time.perf_counter()
    structural = check_structural(old, new, up)
    t_struct = time.perf_counter() - t
    t = time.perf_counter()
    o1 = coverage(new.mapping, new.harness, new.graph.events)
    t_o1 = time.perf_counter() - t
    t = time.perf_counter()
    o2 = check_consistency(old, new, up.rho, eta)
    t_o2 = time.perf_counter() - t
    fast_path = None
    cert_stats: dict = {}
    if structural[0] and not full and not certificate:
        o3 = RefinementResult(True, reason="structural extension (Thm 5)", seconds=t_struct)
        fast_path = "structural"
    else:
        o3 = refines(new.graph, old.graph, eta, certificate=certificate)
        if o3.certificate is not None:
            o3.certificate["files"] = bundle_file_hashes(old, new, up)
            cc = verify_certificate(new.graph, old.graph, o3.certificate, eta)
            cert_stats = {"cert_pairs": len(o3.certificate["pairs"]),
                          "cert_bytes": len(json.dumps(o3.certificate)),
                          "cert_gen_seconds": o3.seconds, "cert_verify_seconds": cc.seconds,
                          "cert_verified": cc.ok}
        if structural[0] and not o3.holds:
            warnings.append("INTERNAL: structural condition holds but refinement BFS failed (Thm 5 violated?)")
    relax = None
    if not o3.holds:
        inv, w = invert_eta(new.graph, old.graph, eta)
        warnings += w
        relax = refines(old.graph, new.graph, inv)
    t = time.perf_counter()
    o4 = liveness_memo(new.graph, reach_limit)
    t_o4 = time.perf_counter() - t
    if not o1.exhaustive:
        warnings.append("O1 not exhaustive (sampled argument domains)")
    if not o2.exhaustive:
        warnings.append("O2 not exhaustive (sampled argument domains)")
    warnings += o2.warnings
    outcomes: dict = {}
    if new.mapping.post_rules:                     # R23/R25: the invariant is checked on G' separately, like O4
        ol = outcome_lint(new.mapping, new.harness, new.graph, reach_limit)
        outcomes = {"ok": ol["ok"], "violations": ol["violations"][:10], "pairs": len(ol["pairs"]),
                    "required": up.require_outcome_lint}
        if not ol["ok"] and not up.require_outcome_lint:
            warnings.append(f"outcome-enabledness invariant fails on (G', mu') for "
                            f"{[(v['pre_event'], v['outcome_event']) for v in ol['violations'][:5]]} "
                            f"(waived: require_outcome_lint false; model errors possible at run time)")
    lint_fail = bool(outcomes) and not outcomes["ok"] and up.require_outcome_lint
    clash = time_convention_clash(old.graph, new.graph)
    if clash:
        cls, reason = REFUSED, clash
    elif not o1.ok:
        bad = sorted({x.tool for x in o1.tools if not x.covered})
        reason = "O1 coverage: " + (f"uncovered effectful tools {bad}" if bad else
                                    f"mapping targets unknown events {o1.unknown_events}")
        cls = REFUSED
    elif not o2.ok:
        cls, reason = REFUSED, f"O2 mapping consistency: {o2.violations[0]['violation']}"
    # O4 and the outcome lint are properties of (G', mu') alone.  They are decided before the refinement branch, so
    # that a relaxation or incomparable verdict implies that O1, O2, O4 and the lint hold (each unless waived).
    elif up.require_liveness and not o4.ok:
        cls, reason = REFUSED, "O4 liveness: " + ("deadlock" if o4.deadlocks else "livelock") + " reachable in G'"
    elif lint_fail:
        v = outcomes["violations"][0]
        cls, reason = REFUSED, (f"outcome lint: outcome event {v['outcome_event']!r} of {v['tools']} not always "
                                f"enabled after {v['pre_event'] or 'an internal call'!r} in G'"
                                + (f" (witness {v['witness']})" if "witness" in v else f" ({v['reason']})"))
    elif o3.holds:
        cls, reason = CONFORMANT, ""
        if not (o1.exhaustive and o2.exhaustive):
            cls, reason = CONFORMANT_SAMPLED, "O1-O4 hold, but O1/O2 sampled argument domains (not exhaustive)"
    elif relax is not None and relax.holds:
        cls, reason = RELAXATION, "G' is strictly more permissive (requires explicit approval)"
    else:
        cls, reason = INCOMPARABLE, "neither G' <= G nor G <= G'"
    stats = {
        "events_old": len(old.graph.events), "events_new": len(new.graph.events),
        "relations_old": len(old.graph.relations), "relations_new": len(new.graph.relations),
        "reach_old": reach_size(old.graph, reach_limit), "reach_new": o4.reach_size,
        "product_size": o3.product_size, "product_edges": o3.product_edges,
        "relax_product_size": relax.product_size if relax else None,
        "rules_old": len(old.mapping.rules), "rules_new": len(new.mapping.rules), "rho_rules": len(up.rho.rules),
        "seconds_o1": t_o1, "seconds_o2": t_o2, "seconds_o3": o3.seconds + (relax.seconds if relax else 0.0),
        "seconds_o4": t_o4, "seconds_structural": t_struct, "seconds_total": time.perf_counter() - t0,
        **cert_stats,
    }
    realiz = {"unrealizable_old": unrealizable_events(old.mapping, old.harness, old.graph),
              "unrealizable_new": unrealizable_events(new.mapping, new.harness, new.graph)}
    if realiz["unrealizable_new"]:
        warnings.append(f"events of G' with no tool and not declared external: {realiz['unrealizable_new']} "
                        f"(O4 is graph-level; completion through tools is not guaranteed)")
    timing = {"timed": old.graph.timed or new.graph.timed, "old": old.graph.time_constants(),
              "new": new.graph.time_constants()}
    return UpgradeReport(up.name, cls, reason, o1, o2, o3, relax, o4, stats, warnings, fast_path, structural,
                         realiz, timing, outcomes)


def check_upgrade_files(v1dir: str | Path | None, v2dir: str | Path | None, upgrade_path: str | Path,
                        full: bool = False) -> UpgradeReport:
    up = load_upgrade(upgrade_path)
    old_dir = v1dir or up.old_dir
    new_dir = v2dir or up.new_dir
    if old_dir is None or new_dir is None:
        raise ValueError("old/new bundle directories not given (CLI args or upgrade 'from'/'to')")
    return check_upgrade(load_bundle(old_dir), load_bundle(new_dir), up, full=full)


# ------------------------------------------------------- Thm 5: structural fast path
def structural_graph(gp: Graph, g: Graph) -> tuple[bool, str]:
    """Graph part of the structural theorem: G' is an *extension* of G.

    E <= E'; relations among E unchanged, including their delays and deadlines; M0'|E = M0 (including clocks
    and deadlines); fresh events not initially pending; no include/exclude relation from a fresh event into an
    old event.  Responses from fresh events into old events are allowed: with the earliest-deadline-wins rule
    they can only shorten a deadline (a tightening)."""
    missing = [e for e in g.events if e not in gp.index]
    if missing:
        return False, f"old events missing from G': {missing}"
    old = set(g.events)

    def key(r):
        c = r.delay if r.type == "condition" else (r.deadline if r.type == "response" else None)
        return (r.type, r.src, r.dst, c or 0 if r.type == "condition" else c)

    rel_old = {key(r) for r in g.relations}
    rel_new_on_e = {key(r) for r in gp.relations if r.src in old and r.dst in old}
    if rel_old != rel_new_on_e:
        added = sorted(rel_new_on_e - rel_old, key=str)
        removed = sorted(rel_old - rel_new_on_e, key=str)
        return False, f"relations among old events changed (added {added}, removed {removed})"
    for r in gp.relations:
        if r.src not in old and r.dst in old and r.type in ("include", "exclude"):
            return False, f"{r.type} from fresh event {r.src!r} into old event {r.dst!r}"
    m, mp = g.describe(g.m0), gp.describe(gp.m0)
    for k in ("executed", "pending", "included"):
        if set(m[k]) != {e for e in mp[k] if e in old}:
            return False, f"initial marking differs on old events ({k})"
    # elapsed times: 0 and absent are the same (an event without a clock cap has no entry).  Deadlines are
    # compared as they are: a deadline 0 (due before any time passes) is not the same as no deadline.
    for k, absent in (("elapsed", (None, 0)), ("deadlines", (None,))):
        mk = {e: v for e, v in (m.get(k) or {}).items() if v not in absent}
        mpk = {e: v for e, v in (mp.get(k) or {}).items() if e in old and v not in absent}
        if mk != mpk:
            return False, f"initial marking differs on old events ({k})"
    fresh_pending = [e for e in mp["pending"] if e not in old]
    if fresh_pending:
        return False, f"fresh events initially pending: {fresh_pending}"
    return True, "G' is a structural extension of G"


_GLOB_CHARS = set("*?[")


def check_structural(old: Bundle, new: Bundle, up: Upgrade) -> tuple[bool, str]:
    """Structural sufficient condition for O2/O3 (no state exploration); applies to timed graphs too.

    rho only renames and exit-splits (a -> a1..an with mu'(ai) fresh for i<n and mu'(an) an old event),
    eta = identity on E and tau on fresh events, and G' a structural extension of G."""
    g, gp = old.graph, new.graph
    old_ev = set(g.events)
    for k, v in up.eta.items():
        want = k if k in old_ev else None
        if v != want:
            return False, f"eta is not identity/tau: {k!r} -> {v!r}"
    rho = up.rho
    if isinstance(rho, ComposedCorrespondence):
        return False, "composed correspondence (check the parts)"

    def targets(tool: str) -> set[str | None]:
        rules = new.mapping.rules_for(tool)
        out: set[str | None] = {(None if r.event == "tau" else r.event) for _, r in rules}
        if not any(r.when is None and r.principal == "*" for _, r in rules):
            out.add("<default>")
        return out

    for k, r in enumerate(rho.rules):
        if r.type == "merge":
            # Theorem (structural) assumes singleton tokens; merges are left to the general O2/O3 checks
            return False, f"rho rule #{k}: merge rules are not covered by the structural condition"
        if tau_tool(old.mapping, old.harness, r.src[0]):
            # rho(a) for a tau-action a: drop, or targets that are tau / fresh-only under mu' (R untouched)
            for t in (x.tool for x in r.dst):
                if not tau_tool(new.mapping, new.harness, t):
                    evs = targets(t)
                    if any(e is None or e in ("<default>", DENY) or e in old_ev for e in evs):
                        return False, (f"rho rule #{k}: tau-action {r.src[0]!r} translated to {t!r}, "
                                       f"which may map to {sorted(map(str, evs))} (must be tau or fresh)")
            continue
        if r.type not in ("rename", "split"):
            return False, f"rho rule #{k} is a {r.type} of a mapped action (only rename / exit-split allowed)"
        *pre, last = [t.tool for t in r.dst]
        for t in pre:
            bad = sorted((e for e in targets(t) if e is None or e in ("<default>", DENY) or e in old_ev), key=str)
            if bad:
                return False, f"rho rule #{k}: non-exit target {t!r} maps to {bad} (must map to fresh events)"
        bad = [e for e in targets(last) if e not in old_ev and e != DENY]   # forbidden target kept like an old event
        if bad:
            return False, f"rho rule #{k}: exit target {last!r} may map to {bad} (must map to old events)"
    ok, why = check_outcome_clause(old, new, up)
    if not ok:
        return False, why
    return structural_graph(gp, g)


def _post_list(mapping: Mapping, tool: str) -> list:
    out = []
    for _, r in mapping.post_rules_for(tool):
        out.append(r)
        if r.unconditional:
            break
    return out


def check_outcome_clause(old: Bundle, new: Bundle, up: Upgrade) -> tuple[bool, str]:
    """Clause (O) of the structural condition (FORMAL-STATEMENTS R25), checked syntactically: old events keep
    their kind; for every rho rule (and every identity-translated tool) the default carrier is used and the post
    rules of the last translated call list the old post rules of the call in the same order (same principal,
    argument and result predicates), with the old targets where these are events and tau or fresh events where
    they are tau; a dropped call has no non-tau outcome.  Vacuous without post rules."""
    if not (old.mapping.post_rules or new.mapping.post_rules):
        return True, ""
    old_ev = set(old.graph.events)
    bad_call = sorted((new.mapping.call_events() & old_ev) - old.mapping.call_events())
    bad_out = sorted((new.mapping.outcome_events() & old_ev) - old.mapping.outcome_events())
    if bad_call or bad_out:
        return False, f"(O): old events change kind (call {bad_call}, outcome {bad_out})"

    def same(src: str, dst: str | None, copies_args: bool, what: str) -> tuple[bool, str]:
        o = _post_list(old.mapping, src)
        if dst is None:
            if any(r.event != "tau" for r in o):
                return False, f"(O): {what}: dropped call {src!r} has outcome rules"
            return True, ""
        n = _post_list(new.mapping, dst)
        if len(o) != len(n):
            return False, f"(O): {what}: post rules of {dst!r} do not list those of {src!r}"
        for a, b in zip(o, n):
            if (a.principal, a.result, a.when) != (b.principal, b.result, b.when):
                return False, f"(O): {what}: post rules of {dst!r} differ from those of {src!r}"
            if a.when is not None and not copies_args:
                return False, f"(O): {what}: argument-guarded post rules with an argument template"
            if a.event != "tau":
                if b.event != a.event:
                    return False, f"(O): {what}: outcome {b.event!r} of {dst!r} is not the old outcome {a.event!r}"
            elif b.event != "tau" and b.event in old_ev:
                return False, f"(O): {what}: {dst!r} has old outcome {b.event!r} where {src!r} has tau"
        return True, ""

    covered: set[str] = set()
    for k, r in enumerate(up.rho.rules):
        if r.type == "merge":
            continue
        for name in old.harness.tools:
            if _glob(name, r.src[0]):
                covered.add(name)
        src = r.src[0]
        if not r.dst:
            ok, why = same(src, None, True, f"rho rule #{k}")
        else:
            if r.carrier_index() != len(r.dst) - 1:
                return False, f"(O): rho rule #{k} does not use the default result carrier (last call)"
            last = r.dst[-1]
            ok, why = same(src, last.tool, last.args is None, f"rho rule #{k}")
        if not ok:
            return False, why
    for name in old.harness.tools:
        if name in covered:
            continue
        ok, why = same(name, name, True, f"identity on {name!r}")
        if not ok:
            return False, why
    return True, ""


def tau_tool(mapping: Mapping, harness: Harness, tool: str) -> bool:
    """mu maps every call of ``tool`` to tau (all matching rules are tau and one is unconditional, or no rule
    and the default is tau: read-only catalog tool / unknown_tools=tau)."""
    rules = [r for _, r in mapping.rules_for(tool)]
    if any(r.event != "tau" for r in rules):
        return False
    if any(r.when is None and r.principal == "*" for r in rules):
        return True
    t = harness.tools.get(tool)
    if t is not None:
        return not t.effectful
    return harness.unknown_tools == "tau"


# ------------------------------------------------------------- Thm 6: composition
def compose(up1: Upgrade, up2: Upgrade, g0: Graph, g1: Graph, g2: Graph) -> Upgrade:
    """Delta = Delta2 o Delta1 = (rho2 o rho1, mu2, eta1 o eta2, G2) for Delta1: G0 -> G1, Delta2: G1 -> G2."""
    e1 = normalize_eta(g1, g0, up1.eta)
    e2 = normalize_eta(g2, g1, up2.eta)
    eta = {e: (e1[x] if x is not None else None) for e, x in e2.items()}
    return Upgrade(f"{up1.name} ; {up2.name}", ComposedCorrespondence([up1.rho, up2.rho]), eta,
                   up1.old_dir, up2.new_dir, f"composite of [{up1.name}] and [{up2.name}]",
                   up1.require_liveness or up2.require_liveness,
                   require_outcome_lint=up1.require_outcome_lint or up2.require_outcome_lint)


# ---------------------------------------------------------------------- undo
_NOT_INVERTIBLE = object()


def _invert_template(t: ActionTemplate, index: int | None = None):
    """Inverse argument projection {old_arg: '$new_arg'}; None = copy all; _NOT_INVERTIBLE otherwise."""
    if t.keep or (t.args is not None and "*" in t.args):
        return _NOT_INVERTIBLE
    if t.args is None:
        return None
    inv: dict = {}
    for new_arg, v in t.args.items():
        if isinstance(v, str) and v.startswith("$") and not v.startswith("$$"):
            path = v[1:]
            if index is not None:
                head, _, path = path.partition(".")
                if head != str(index):
                    continue
            if not path or "." in path:
                return _NOT_INVERTIBLE
            inv.setdefault(path, "$" + new_arg)
        elif isinstance(v, (dict, list)):
            return _NOT_INVERTIBLE
        # literal values carry no information back
    return inv


def invert(up: Upgrade, old: Bundle, new: Bundle) -> Upgrade | None:
    """Reverse upgrade (undo) for rename / split / merge correspondences without guards;
    None when rho or eta is not invertible (guards, drops, keep-templates, globs, non-injective eta)."""
    rho = up.rho
    if isinstance(rho, ComposedCorrespondence):
        return None
    rules: list[RhoRule] = []
    produced: set[str] = set()
    for r in rho.rules:
        if r.when is not None or r.principal != "*" or any(c in _GLOB_CHARS for c in "".join(r.src)):
            return None
        if r.type == "rename":
            inv = _invert_template(r.dst[0])
            if inv is _NOT_INVERTIBLE or r.dst[0].tool in produced:
                return None
            produced.add(r.dst[0].tool)
            rules.append(RhoRule("rename", [r.dst[0].tool], [ActionTemplate(r.src[0], inv)]))
        elif r.type == "split":
            args: dict = {}
            any_copy = False
            for i, t in enumerate(r.dst):
                inv = _invert_template(t)
                if inv is _NOT_INVERTIBLE:
                    return None
                if inv is None:
                    any_copy = True
                    continue
                for k, v in inv.items():
                    args.setdefault(k, f"${i}.{v[1:]}")
            key = "+".join(t.tool for t in r.dst)
            if key in produced:
                return None
            produced.add(key)
            rules.append(RhoRule("merge", [t.tool for t in r.dst],
                                 [ActionTemplate(r.src[0], None if any_copy and not args else args)]))
        elif r.type == "merge":
            t = r.dst[0]
            dst = []
            for i, s in enumerate(r.src):
                inv = _invert_template(t, i)
                if inv is _NOT_INVERTIBLE:
                    return None
                dst.append(ActionTemplate(s, inv))
            if t.tool in produced:
                return None
            produced.add(t.tool)
            rules.append(RhoRule("split", [t.tool], dst))
        elif r.type == "drop":
            # forward drop of a tau-action: nothing in new traces to translate back (inverse "adds" it)
            if not tau_tool(old.mapping, old.harness, r.src[0]):
                return None
        else:
            return None
    # tools that exist only in the new harness and are not produced by a rho rule (forward ADD_TOOL):
    # the inverse drops them if they are tau; an added effectful mapped tool has no inverse
    targets_fwd = {t.tool for r in rho.rules for t in r.dst}
    for name in new.harness.tools:
        if name in old.harness.tools or name in targets_fwd:
            continue
        if not tau_tool(new.mapping, new.harness, name):
            return None
        rules.append(RhoRule("drop", [name], []))
    eta = normalize_eta(new.graph, old.graph, up.eta)
    inv_eta, warnings = invert_eta(new.graph, old.graph, eta)
    if warnings:
        return None
    ren = {v: k for k, v in rho.agent_renames.items()}
    if len(ren) != len(rho.agent_renames):
        return None
    return Upgrade(f"undo({up.name})", Correspondence(rules, ren), inv_eta, up.new_dir, up.old_dir,
                   f"inverse of [{up.name}]", up.require_liveness, require_outcome_lint=up.require_outcome_lint)


# ------------------------------------------------------------- version chains (Section K)
def check_chain(bundles: list[Bundle], ups: list[Upgrade], against_reference: bool = False,
                certificate: bool = False, full: bool = False) -> dict:
    """Check v0 -> v1 -> ... -> vn step by step; optionally also every vi against the reference G0 with the
    composed upgrade (composed eta), and compose the step certificates into one for G_n <= G_0."""
    from .refine import compose_certificates
    if len(ups) != len(bundles) - 1:
        raise ValueError("need exactly one upgrade per consecutive pair of versions")
    steps: list[dict] = []
    composed: Upgrade | None = None
    chain_cert: dict | None = None
    cert_ok = certificate
    t0 = time.perf_counter()
    for i, up in enumerate(ups):
        old, new = bundles[i], bundles[i + 1]
        rep = check_upgrade(old, new, up, full=full, certificate=certificate)
        entry: dict = {"step": i, "from": old.path or old.graph.name, "to": new.path or new.graph.name,
                       "upgrade": up.name, "classification": rep.classification, "reason": rep.reason,
                       "fast_path": rep.fast_path, "structural": rep.structural[0],
                       "product_size": rep.stats["product_size"], "seconds": rep.stats["seconds_total"],
                       **{k: v for k, v in rep.stats.items() if k.startswith("cert_")}}
        if certificate:
            c = rep.o3.certificate
            if c is None:
                cert_ok = False
            elif cert_ok:
                chain_cert = c if chain_cert is None else compose_certificates(chain_cert, c)
        if against_reference:
            composed = up if composed is None else compose(composed, up, bundles[0].graph, old.graph, new.graph)
            rep0 = check_upgrade(bundles[0], new, composed, full=full, certificate=certificate)
            entry["against_reference"] = {"classification": rep0.classification, "reason": rep0.reason,
                                       "fast_path": rep0.fast_path, "product_size": rep0.stats["product_size"],
                                       "seconds": rep0.stats["seconds_total"],
                                       **{k: v for k, v in rep0.stats.items() if k.startswith("cert_")}}
        steps.append(entry)
    out: dict = {"steps": steps, "seconds_total": time.perf_counter() - t0,
                 "all_conformant": all(s["classification"] in CONFORMANT_CLASSES for s in steps)}
    if certificate and cert_ok and chain_cert is not None:
        eta0 = {k: (None if v == "tau" else v) for k, v in chain_cert["eta"].items()}
        cc = verify_certificate(bundles[-1].graph, bundles[0].graph, chain_cert, eta0)
        out["composed_certificate"] = {"verified": cc.ok, "reason": cc.reason, "pairs": len(chain_cert["pairs"]),
                                       "bytes": len(json.dumps(chain_cert)), "verify_seconds": cc.seconds}
    return out



# ------------------------------------------------------------------ deployment gate (G5)
GATE_FILES = ("v1_spec", "v2_spec", "v2_harness", "v2_mapping", "upgrade")


def _sha_file(p: str | Path | None) -> str | None:
    import hashlib
    if p is None or not Path(p).is_file():
        return None
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def bundle_file_hashes(old: Bundle, new: Bundle, up: Upgrade) -> dict[str, str]:
    """SHA-256 of the deployed artifacts (recorded in certificates, checked by the gate)."""
    cand = {
        "v1_spec": Path(old.path) / "spec.dcr.json" if old.path else None,
        "v2_spec": Path(new.path) / "spec.dcr.json" if new.path else None,
        "v2_harness": Path(new.path) / "harness.json" if new.path else None,
        "v2_mapping": Path(new.path) / "mapping.json" if new.path else None,
        "upgrade": up.path,
    }
    out: dict[str, str] = {}
    for k, v in cand.items():
        h = _sha_file(v)
        if h is not None:
            out[k] = h
    return out


@dataclass
class GateResult:
    ok: bool
    classification: str
    exhaustive_O1O2: bool
    reasons: list[str]
    details: dict

    def to_json(self) -> dict:
        return dict(self.__dict__)


def gate(v1dir: str | Path, v2dir: str | Path, upgrade_path: str | Path, cert: dict,
         allow_sampled: bool = False) -> GateResult:
    """Deployment gate without product exploration: verify the O3 certificate against the bundles and the
    upgrade's eta, check the certificate's file hashes against the artifacts being deployed, and re-evaluate
    O1, O2 and O4 directly.  ``ok`` requires everything to pass and (unless ``allow_sampled``) O1/O2 exhaustive."""
    t0 = time.perf_counter()
    old, new, up = load_bundle(v1dir), load_bundle(v2dir), load_upgrade(upgrade_path)
    reasons: list[str] = []
    files = cert.get("files")
    actual = bundle_file_hashes(old, new, up)
    if not isinstance(files, dict):
        reasons.append("certificate carries no file hashes (emitted by an older Harnex?); "
                       "re-emit with 'harnex check --emit-cert'")
        files = {}
    else:
        for k in GATE_FILES:
            if k not in actual:
                reasons.append(f"artifact for {k} not found")
            elif k not in files:
                reasons.append(f"certificate lacks the hash of {k}")
            elif files[k] != actual[k]:
                reasons.append(f"hash mismatch for {k}: the certificate was issued for a different file")
    eta = normalize_eta(new.graph, old.graph, up.eta)
    clash = time_convention_clash(old.graph, new.graph)
    if clash:
        reasons.append(clash)
    cc = verify_certificate(new.graph, old.graph, cert, eta)
    if not cc.ok:
        reasons.append(f"O3 certificate invalid: {cc.reason}")
    o1 = coverage(new.mapping, new.harness, new.graph.events)
    if not o1.ok:
        reasons.append("O1 coverage fails: uncovered " + ", ".join(sorted({t.tool for t in o1.tools if not t.covered}))
                       + (f"; unknown events {o1.unknown_events}" if o1.unknown_events else ""))
    o2 = check_consistency(old, new, up.rho, eta)
    if not o2.ok:
        reasons.append(f"O2 consistency fails: {o2.violations[0]['violation']}")
    o4 = liveness_memo(new.graph)
    if up.require_liveness and not o4.ok:
        reasons.append("O4 liveness fails: " + ("deadlock" if o4.deadlocks else "livelock") + " reachable in G'")
    ol = outcome_lint(new.mapping, new.harness, new.graph) if new.mapping.post_rules else None
    if ol is not None and not ol["ok"] and up.require_outcome_lint:
        v = ol["violations"][0]
        reasons.append(f"outcome lint fails: outcome event {v['outcome_event']!r} not always enabled after "
                       f"{v['pre_event'] or 'an internal call'!r} in G'")
    exhaustive = o1.exhaustive and o2.exhaustive
    if reasons:
        cls = REFUSED
    else:
        cls = CONFORMANT if exhaustive else CONFORMANT_SAMPLED
        if not exhaustive and not allow_sampled:
            reasons.append("O1/O2 not exhaustive (sampled argument domains); pass --allow-sampled to accept")
    o2j = {k: v for k, v in o2.to_json().items() if k != "classes"}
    details = {"certificate": cc.to_json(), "O1": o1.to_json(), "O2": o2j, "O4": o4.to_json(),
               "files_expected": actual, "files_certificate": files, "seconds": time.perf_counter() - t0}
    if ol is not None:
        details["outcomes_lint"] = {"ok": ol["ok"], "violations": ol["violations"][:10],
                                    "required": up.require_outcome_lint}
    return GateResult(not reasons, cls, exhaustive, reasons, details)
