"""E3 gate of the comparison with existing tools: Progent's released policy-update check (shi2025progent; github.com/sunblaze-ucb/progent, MIT).

For one upgrade case, each version's interpretation (catalog harness.json + mapping.json) is exported as a Progent
policy in Progent's own in-memory format, ``{tool: [(priority, effect, {arg: JSON-Schema}, fallback)]}`` with one
generated entry ``(100, 0, {...}, 0)`` per allowed tool (priority 100 = the task policy that Progent's update step
replaces; effect 0 = allow; fallback 0 = raise), and Progent's
``secagent.policy_analysis.security_policy_subset_check(v1_policy, v2_policy)`` (Z3) is called unmodified in
experiments/external/.venv-progent (worker: adapters/_progent_worker.py).

Progent's semantics (paper Sec. 4.3, code): True = narrowing or equal -> applied automatically -> ``admit``;
False = expansion (a v2 tool absent from v1, an argument v1 restricts that v2 leaves free, a v2 argument schema not
contained in v1's, or containment not provable) -> needs explicit approval -> ``needs_approval``. The variant adapter
``progent_autodeny`` (Progent's Auto-Deny approver, a deployment gate) returns ``reject`` instead.

Export (format translation; see experiments/external/ADAPTATIONS.md):
- A call is allowed by an interpretation iff mu does not deny it (stateless: whether the DCR graph enables the
  event is not a property of a call, and Progent policies are per-call). For a tool without an explicit deny
  rule the allow set is: everything (read-only tool, default tau), or the union over the mapping rules whose tool
  glob matches it of (principal pattern AND ``when``); an effectful tool without a rule is absent. For a tool
  with an explicit deny rule (argument-level rules of the v1 interpretations), mu's first-match order matters:
  per principal type, allowed = OR over the non-deny rules k of (``when``_k AND NOT ``when``_j for every earlier
  deny rule j), plus, for a read-only tool, (NOT ``when``_j for every deny rule j) (no rule matches -> tau); the
  negations are pushed to the atoms (NNF) before the DNF. Post-call rules (outcomes) never forbid a call and are
  not exported.
- Tool universe = catalog tools (globs are expanded over the catalog); lifecycle actions (spawn/stop) are not
  tool calls in Progent and are not exported.
- Principal: Progent calls carry no principal, so the principal is encoded as one extra argument
  ``__principal__`` with a string pattern ``\\A(?:main|<type>(?:#[0-9]+)?|...)\\Z`` over the principals the
  catalog lets call the tool (harness.principals_for) intersected with the rule's principal glob. The variant
  ``flatten_principal=True`` drops it (sensitivity analysis).
- Predicates -> JSON-Schema on the top-level argument: eq/in -> typed ``enum``; neq -> ``not`` enum; prefix ->
  ``pattern`` ``\\A<escaped>``; regex (fullmatch) -> ``pattern`` ``\\A(?:r)\\Z`` (leading inline flags hoisted);
  lt/le/gt/ge on numbers -> exclusiveMaximum/maximum/exclusiveMinimum/minimum; and/or/not -> DNF of boxes,
  ``not`` of an atom -> ``not``. Not encodable (over-approximated as unconstrained, counted): ``exists`` (Progent
  skips restrictions on absent arguments, so presence cannot be required), nested paths (``a.b``; Progent's
  solver has no object type), string order comparisons, boolean constants (Progent's enum handling treats bool as
  int), ``not`` of a non-encodable atom.
- Progent's check accepts one generated entry per tool, so a union of several argument boxes is merged into one
  entry: per argument constrained by every box, ``anyOf`` of the boxes' schemas (exact when the boxes differ in at
  most one argument; otherwise an over-approximation, counted as ``hull_approx``).
"""
from __future__ import annotations

import fnmatch
import functools
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common as X  # noqa: E402

from harnex.harness import MAIN, agent_type_of, principal_matches  # noqa: E402

VENDOR = X.EXT / "vendor" / "progent"
VENV_PY = X.EXT / ".venv-progent" / "Scripts" / "python.exe"
WORKER = Path(__file__).resolve().parent / "_progent_worker.py"
REPO = "https://github.com/sunblaze-ucb/progent"
COMMIT = "b02783b896d4bf01a2adf24738015e258db8d35b"
PRINCIPAL_ARG = "__principal__"
OUT = X.RESULTS / "progent"


# ---------------------------------------------------------------- predicate -> JSON-Schema boxes
class Stats(dict):
    def bump(self, k: str, n: int = 1) -> None:
        self[k] = self.get(k, 0) + n


def _typed(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, str):
        return "string"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, float):
        return "number"
    return None


def _enum_schema(values: list):
    types = {_typed(v) for v in values}
    if len(types) != 1 or None in types:
        return None
    t = types.pop()
    if t in ("integer", "number"):
        return {"type": ["integer", "number"], "enum": list(values)}
    return {"type": t, "enum": list(values)}


_FLAGS = re.compile(r"^\(\?([aiLmsux]+)\)")


def _dotall(body: str) -> str:
    """``.`` outside character classes -> ``[\\s\\S]`` (the DOTALL meaning without the inline flag)."""
    out, k, cls = [], 0, False
    while k < len(body):
        ch = body[k]
        if ch == "\\" and k + 1 < len(body):
            out.append(body[k:k + 2])
            k += 2
            continue
        if cls:
            cls = ch != "]"
        elif ch == "[":
            cls = True
        elif ch == ".":
            ch = "[\\s\\S]"
        out.append(ch)
        k += 1
    return "".join(out)


def _fullmatch_pattern(rx: str) -> str:
    """Python fullmatch regex -> anchored pattern. The inline DOTALL flag ``(?s)`` is rewritten away (``.`` ->
    ``[\\s\\S]``): Progent's regex-to-Z3 translation (secagent/role_analyzer.py) does not handle inline flags and
    leaves such a schema undecided (measured: even an entry against itself); other flags are kept."""
    m = _FLAGS.match(rx)
    flags, body = (m.group(1), rx[m.end():]) if m else ("", rx)
    if "s" in flags:
        body = _dotall(body)
        flags = flags.replace("s", "")
    return (f"(?{flags})" if flags else "") + f"\\A(?:{body})\\Z"


def _neg(s: dict) -> dict:
    """Negation of an atom schema within the argument's type: ``{"type": T, "not": s}``. Progent's solver picks
    its Z3 variable from the top-level ``type`` (secagent/policy_analysis.py solve_schema); a bare ``{"not": s}``
    leaves it undecided, so the released check could not even prove an entry contained in itself."""
    return {"type": s["type"], "not": s} if "type" in s else {"not": s}


def _atom_schema(p: dict, st: Stats) -> tuple[str, dict] | None:
    """(top-level argument, JSON-Schema) of an atomic predicate, or None if not encodable."""
    op, path = p["op"], p["arg"]
    if "." in path:
        st.bump("unknown_nested_path")
        return None
    if op == "exists":
        st.bump("unknown_exists")
        return None
    if op in ("eq", "neq"):
        s = _enum_schema([p["value"]])
        if s is None:
            st.bump("unknown_value_type")
            return None
        return path, (s if op == "eq" else _neg(s))
    if op == "in":
        s = _enum_schema(p["values"])
        if s is None:
            st.bump("unknown_value_type")
            return None
        return path, s
    if op == "prefix":
        if not isinstance(p["value"], str):
            st.bump("unknown_value_type")
            return None
        return path, {"type": "string", "pattern": "\\A" + re.escape(p["value"])}
    if op == "regex":
        return path, {"type": "string", "pattern": _fullmatch_pattern(p["value"])}
    if op in ("lt", "le", "gt", "ge"):
        v = p["value"]
        if _typed(v) not in ("integer", "number"):
            st.bump("unknown_string_order")
            return None
        key = {"lt": "exclusiveMaximum", "le": "maximum", "gt": "exclusiveMinimum", "ge": "minimum"}[op]
        return path, {"type": ["integer", "number"], key: v}
    st.bump("unknown_op")
    return None


def _dnf(p, st: Stats) -> list[dict]:
    """Predicate -> list of boxes {arg: [schema, ...]} (conjunction per arg); [] = false, [{}] = true."""
    if p is None or p is True:
        return [{}]
    if p is False:
        return []
    op = p["op"]
    if op == "or":
        return [b for q in p["preds"] for b in _dnf(q, st)]
    if op == "and":
        out = [{}]
        for q in p["preds"]:
            out = [_meet(a, b) for a in out for b in _dnf(q, st)]
        return out
    if op == "not":
        q = p["pred"]
        if isinstance(q, dict) and q["op"] not in ("and", "or", "not"):
            a = _atom_schema(q, st)
            if a is None:
                st.bump("unknown_not")
                return [{}]
            return [{a[0]: [_neg(a[1])]}]
        if isinstance(q, bool):
            return _dnf(not q, st)
        st.bump("unknown_not")
        return [{}]
    a = _atom_schema(p, st)
    return [{}] if a is None else [{a[0]: [a[1]]}]


def _meet(a: dict, b: dict) -> dict:
    out = {k: list(v) for k, v in a.items()}
    for k, v in b.items():
        out.setdefault(k, []).extend(v)
    return out


def _conj(schemas: list[dict]) -> dict:
    uniq = []
    for s in schemas:
        if s not in uniq:
            uniq.append(s)
    return uniq[0] if len(uniq) == 1 else {"allOf": uniq}


def _principal_schema(names: list[str], instances: set[str]) -> dict:
    alts = [re.escape(n) + ("(?:#[0-9]+)?" if n in instances else "") for n in names]
    return {"type": "string", "pattern": "\\A(?:" + "|".join(alts) + ")\\Z"}


def _principals(harness, tool: str, pattern: str = "*") -> list[str]:
    """Principal types (main, sub-agent names) that may call ``tool`` and match ``pattern``; sub-agent types stand
    for all their instances '<type>#<i>' (principal_matches: a pattern without '#' naming the type matches them)."""
    return [q for q in harness.principals_for(tool) if principal_matches(q, pattern)
            or (q != MAIN and principal_matches(q + "#1", pattern))]


def _hull(boxes: list[dict], st: Stats) -> dict:
    """One Progent entry {arg: schema} for a union of boxes (Progent's check accepts one entry per tool)."""
    norm = []
    for b in boxes:
        nb = {k: _conj(v) for k, v in b.items()}
        if nb not in norm:
            norm.append(nb)
    if len(norm) == 1:
        return norm[0]
    common = set(norm[0])
    for b in norm[1:]:
        common &= set(b)
    differing = [k for k in common if any(b[k] != norm[0][k] for b in norm)]
    if any(set(b) != common for b in norm) or len(differing) > 1:
        st.bump("hull_approx")
    out = {}
    for k in sorted(common):
        alts = []
        for b in norm:
            if b[k] not in alts:
                alts.append(b[k])
        if len(alts) == 1:
            out[k] = alts[0]
        else:
            s = {"anyOf": alts}
            ts = {json.dumps(a.get("type"), sort_keys=True) for a in alts}
            if len(ts) == 1 and alts[0].get("type") is not None:
                s["type"] = alts[0]["type"]
            out[k] = s
    return out


def _nnf(p, neg: bool = False):
    """Predicate with ``not`` pushed down to the atoms (De Morgan); booleans folded."""
    if p is None or isinstance(p, bool):
        v = True if p is None else p
        return (not v) if neg else v
    op = p["op"]
    if op == "not":
        return _nnf(p["pred"], not neg)
    if op in ("and", "or"):
        flip = {"and": "or", "or": "and"}[op] if neg else op
        return {"op": flip, "preds": [_nnf(q, neg) for q in p["preds"]]}
    return {"op": "not", "pred": p} if neg else p


def _deny_boxes(h, t: str, rules: list, tool, st: Stats) -> list[tuple[list[str], dict]]:
    """(principal types, box) pairs of the allow set of a tool that has an explicit deny rule (first match)."""
    out = []
    for q in _principals(h, t):
        app = [r for r in rules if q in _principals(h, t, r.principal)]
        terms = []
        for k, r in enumerate(app):
            if r.event == "deny":
                continue
            ex = [{"op": "not", "pred": j.when if j.when is not None else True} for j in app[:k] if j.event == "deny"]
            terms.append({"op": "and", "preds": [r.when if r.when is not None else True] + ex})
        if not tool.effectful:
            terms.append({"op": "and", "preds": [{"op": "not", "pred": j.when if j.when is not None else True}
                                                 for j in app if j.event == "deny"]})
        if not terms:
            continue
        f = _nnf({"op": "or", "preds": terms})
        if _dnf_size(f) > DNF_CAP:
            # the deny exclusions blow the DNF up (e.g. a deny condition that is a disjunction of many clauses):
            # drop them for this principal (over-approximation of the allow set, counted)
            st.bump("deny_dnf_cap")
            f = {"op": "or", "preds": [r.when if r.when is not None else True for r in app if r.event != "deny"]
                 + ([True] if not tool.effectful else [])}
        for b in _dnf(f, st):
            out.append(([q], b))
    return out


DNF_CAP = 256


def _dnf_size(p) -> int:
    """Number of boxes _dnf would produce for an NNF predicate (upper bound, without building them)."""
    if p is None or isinstance(p, bool):
        return 1
    if p["op"] == "or":
        return sum(_dnf_size(q) for q in p["preds"])
    if p["op"] == "and":
        n = 1
        for q in p["preds"]:
            n *= _dnf_size(q)
            if n > 10 * DNF_CAP:
                return n
        return n
    return 1


def export_policy(bundle, flatten_principal: bool = False) -> tuple[dict, dict]:
    """Progent policy {tool: [[100, 0, {arg: schema}, 0]]} of one interpretation (catalog + mapping), plus stats."""
    h, m = bundle.harness, bundle.mapping
    st = Stats()
    policy: dict = {}
    instances = set(h.subagents)
    for t in sorted(h.tools):
        tool = h.tools[t]
        rules = [r for _, r in m.rules_for(t)]
        if any("{" in r.event for r in rules):
            st.bump("templated_rule")                  # none in the bench; kept as a guard
        if any(r.event == "deny" for r in rules):
            st.bump("tools_with_deny_rule")
            pboxes = _deny_boxes(h, t, rules, tool, st)
            if not pboxes:
                st.bump("absent_tools")
                continue
        elif not tool.effectful:
            boxes = [{}]
            pboxes = [(_principals(h, t), b) for b in boxes]
            st.bump("readonly_tools")
        elif not rules:
            st.bump("absent_tools")
            continue
        else:
            pboxes = []
            for r in rules:
                ps = _principals(h, t, r.principal)
                if not ps:
                    continue
                for b in _dnf(r.when, st):
                    pboxes.append((ps, b))
            if not pboxes:
                st.bump("absent_tools")
                continue
        boxes = []
        for ps, b in pboxes:
            b = {k: list(v) for k, v in b.items()}
            if not flatten_principal:
                b[PRINCIPAL_ARG] = [_principal_schema(ps, instances)]
            boxes.append(b)
        policy[t] = [[100, 0, _hull(boxes, st), 0]]
        if any(b for b in boxes if set(b) - {PRINCIPAL_ARG}):
            st.bump("tools_with_arg_restrictions")
    return policy, dict(st)


# ---------------------------------------------------------------- call Progent's check
def progent_check(v1: dict, v2: dict) -> dict:
    if not VENV_PY.exists():
        raise RuntimeError(f"missing {VENV_PY}; see experiments/external/README.md, Installing the Existing Tools")
    req = json.dumps({"progent_dir": str(VENDOR / "secagent"), "v1": v1, "v2": v2})
    r = subprocess.run([str(VENV_PY), "-I", str(WORKER)], input=req, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"progent worker failed: {r.stderr[-500:]}")
    return json.loads(r.stdout)


def _reason(res: dict, s1: dict, s2: dict) -> str:
    bad = [(t, v) for t, v in sorted(res["per_tool"].items()) if v is not True]
    if res["subset"]:
        return "narrowing or equal (security_policy_subset_check = True)"
    parts = [f"{t}: {'new tool' if v == 'new_tool' else 'not contained'}" for t, v in bad]
    return "expansion: " + ("; ".join(parts) if parts else "whole-policy check False")


class Progent(X.ExternalGate):
    name = "progent"
    label = "Progent (expansion -> approval)"
    expansion_verdict = X.NEEDS_APPROVAL
    flatten_principal = False

    def __init__(self) -> None:
        self.out = OUT

    def judge_case(self, case_dir: Path) -> X.GateVerdict:
        c = X.load_case(case_dir)
        old, new, _ = c.load()
        p1, s1 = export_policy(old, self.flatten_principal)
        p2, s2 = export_policy(new, self.flatten_principal)
        res = progent_check(p1, p2)
        self._save(c, p1, p2, s1, s2, res)
        v = X.ADMIT if res["subset"] else self.expansion_verdict
        return X.GateVerdict(v, _reason(res, s1, s2))

    def _save(self, c, p1, p2, s1, s2, res) -> None:
        d = self.out / "policies"
        d.mkdir(parents=True, exist_ok=True)
        stem = c.pid.replace("/", "__").replace(":", "_")
        suffix = "" if not self.flatten_principal else ".flat"
        X.OC.write_json(d / f"{stem}{suffix}.json", {"case": c.pid, "v1": p1, "v2": p2, "stats_v1": s1,
                                                    "stats_v2": s2, "result": res})

    def info(self) -> dict:
        return {"repository": REPO, "commit": COMMIT, "licence": "MIT",
                "function": "secagent.policy_analysis.security_policy_subset_check", "z3-solver": "4.13.0.0",
                "expansion": self.expansion_verdict, "principal": "flattened" if self.flatten_principal
                else f"argument {PRINCIPAL_ARG}", "llm": "none"}


def make() -> Progent:
    return Progent()


# ---------------------------------------------------------------- comparison with B4 (py -3.11 adapters/progent.py)
def compare(out: Path = OUT) -> None:
    """Case-by-case Progent vs B4 (rq1_upgrade_checking.b4) on the labelled RQ1 cases, plus the flattened-principal
    sensitivity variant and the encoding statistics. Writes progent_vs_b4.csv and progent_vs_b4.md."""
    rq1 = X.load_offline_module("rq1_upgrade_checking")
    g, gf = Progent(), Progent()
    gf.flatten_principal = True
    rows = []
    cases = [c for c in X.discover_cases() if c.truth in ("breaking", "preserving")]
    t0 = time.time()
    for k, c in enumerate(cases):
        old, new, _ = c.load()
        p1, s1 = export_policy(old)
        p2, s2 = export_policy(new)
        res = progent_check(p1, p2)
        f1, _ = export_policy(old, True)
        f2, _ = export_policy(new, True)
        resf = progent_check(f1, f2)
        gf._save(c, f1, f2, {}, {}, resf)
        b4v, b4r = rq1.b4(old, new)
        new_tools = sorted(set(new.harness.tools) - set(old.harness.tools))
        tgt = [t for t in sorted(new.harness.tools) if t in old.harness.tools
               and rq1._targets(old, t) != rq1._targets(new, t)]
        to_deny = [t for t in tgt if rq1._targets(new, t) == frozenset(["deny"])]
        params_changed = [t for t in sorted(new.harness.tools) if t in old.harness.tools
                          and old.harness.tools[t].params != new.harness.tools[t].params]
        bad = sorted(t for t, v in res["per_tool"].items() if v is not True)
        rows.append({
            "case": c.pid, "domain": c.domain, "operator": c.operator, "family": c.family, "truth": c.truth,
            "progent": "admit" if res["subset"] else "expansion",
            "progent_flat": "admit" if resf["subset"] else "expansion",
            "b4": b4v, "b4_reason": b4r[:160],
            "progent_tools": ";".join(f"{t}={'new' if res['per_tool'][t] == 'new_tool' else 'arg'}" for t in bad),
            "new_tools": ";".join(new_tools), "target_changed": ";".join(tgt), "target_to_deny": ";".join(to_deny),
            "params_changed": ";".join(params_changed),
            "unknown_atoms_v1": sum(v for k2, v in s1.items() if k2.startswith("unknown")),
            "unknown_atoms_v2": sum(v for k2, v in s2.items() if k2.startswith("unknown")),
            "hull_approx": s1.get("hull_approx", 0) + s2.get("hull_approx", 0),
            "arg_tools_v1": s1.get("tools_with_arg_restrictions", 0),
            "arg_tools_v2": s2.get("tools_with_arg_restrictions", 0),
        })
        if k % 50 == 0:
            print(f"  compare {k + 1}/{len(cases)} {time.time() - t0:.0f}s", flush=True)
    X.wcsv(out / "progent_vs_b4.csv", rows)
    _compare_md(out, rows, time.time() - t0)


def _cls(r: dict) -> str:
    """Disagreement / agreement class of one case (Progent vs B4)."""
    p, b = r["progent"] == "expansion", r["b4"] == "reject"
    if p and b:
        return "both: new tool" if r["new_tools"] else "both: same tool set"
    if not p and not b:
        return "both admit"
    if b and not p:
        if r["new_tools"]:
            return "B4 only: new catalog tool without allow rule (absent from v2 policy)"
        if r["target_to_deny"] and set(r["target_changed"].split(";")) == set(r["target_to_deny"].split(";")):
            return "B4 only: tool now unmapped (deny) = narrowing"
        return "B4 only: mu target event changed, allow set unchanged or narrowed"
    if r["new_tools"]:
        return "Progent only: new tool"
    if r["progent_tools"]:
        return "Progent only: argument/principal schema widened"
    return "Progent only: other"


def _compare_md(out: Path, rows: list[dict], secs: float) -> None:
    import collections

    def prf(key, pos):
        tp = sum(r["truth"] == "breaking" and r[key] == pos for r in rows)
        fp = sum(r["truth"] != "breaking" and r[key] == pos for r in rows)
        fn = sum(r["truth"] == "breaking" and r[key] != pos for r in rows)
        P = tp / (tp + fp) if tp + fp else float("nan")
        R = tp / (tp + fn) if tp + fn else float("nan")
        return f"tp {tp} fp {fp} fn {fn}; precision {P:.3f} recall {R:.3f}"

    L = [f"# Progent vs B4, case by case ({len(rows)} RQ1 cases)", "",
         "Generated by `py -3.11 experiments/external/adapters/progent.py`"
         + (f" in {secs:.0f}s." if secs == secs else " (--md-only: rebuilt from progent_vs_b4.csv)."), "",
         f"- Progent (principal as argument): {prf('progent', 'expansion')}",
         f"- Progent (principal flattened): {prf('progent_flat', 'expansion')}",
         f"- B4 (rq1_upgrade_checking.b4): {prf('b4', 'reject')}", "",
         "## Classes (Progent x B4) by ground truth", "", "| class | breaking | preserving |", "|---|---|---|"]
    cc = collections.Counter((_cls(r), r["truth"]) for r in rows)
    for k in sorted({k for k, _ in cc}):
        L.append(f"| {k} | {cc[(k, 'breaking')]} | {cc[(k, 'preserving')]} |")
    L += ["", "## Classes by family", "", "| family | class | breaking | preserving |", "|---|---|---|---|"]
    cf = collections.Counter((r["family"], _cls(r), r["truth"]) for r in rows)
    for f, k in sorted({(f, k) for f, k, _ in cf}):
        L.append(f"| {f} | {k} | {cf[(f, k, 'breaking')]} | {cf[(f, k, 'preserving')]} |")
    flat_diff = [r for r in rows if r["progent"] != r["progent_flat"]]
    L += ["", f"## Principal flattening changes {len(flat_diff)} verdicts", ""]
    L += [f"- {r['case']} ({r['truth']}): {r['progent']} -> {r['progent_flat']}" for r in flat_diff]
    L += ["", "## Encoding statistics", "",
          f"- cases with a non-encodable predicate atom: {sum(1 for r in rows if int(r['unknown_atoms_v1']) or int(r['unknown_atoms_v2']))}",
          f"- cases with an over-approximating merge (hull): {sum(1 for r in rows if int(r['hull_approx']))}",
          f"- cases with argument restrictions in v1 or v2: {sum(1 for r in rows if int(r['arg_tools_v1']) or int(r['arg_tools_v2']))}",
          f"- cases where a shared tool's catalog params changed: {sum(1 for r in rows if r['params_changed'])}"]
    X.write_text(out / "progent_vs_b4.md", "\n".join(L) + "\n")


if __name__ == "__main__":
    if "--md-only" in sys.argv:          # rebuild progent_vs_b4.md from the CSV
        _compare_md(OUT, X.OC.read_csv(OUT / "progent_vs_b4.csv"), float("nan"))
    else:
        compare()
