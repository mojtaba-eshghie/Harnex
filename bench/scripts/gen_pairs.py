"""Mutation generator for labelled harness-upgrade pairs.

For every domain bundle bench/domains/<d>/v1 this script generates upgrade pairs

    bench/pairs/<d>/<OP>_<k>/{harness.json, spec.dcr.json, mapping.json, upgrade.json, truth.json}

with the operators below (seeded, deterministic), and labels each pair by
  (i)  the operator's EXPECTED class (by construction; "oracle" when the operator has no a-priori class), and
  (ii) the GROUND TRUTH: `harnex check --full` (CLI, exhaustive product BFS) AND the independent oracle
       `harnex.refine.language_inclusion_bounded` in exhaustive mode (bound=None, prune=True) for O3 and O3',
       plus an independent set-semantics liveness check (O4).  O1/O2 come from the engine only (they are
       mapping-level obligations, by construction for DRIFT / UNMAPPED / CONSOLIDATE_DRIFT / ADD_SUBAGENT_bad).
If engine and oracle disagree, the pair is moved to bench/disagreements/ and logged in bench/DISAGREEMENTS.md
(engine bug), and excluded from bench/pairs/.

Operators (harness-level / mapping-level / spec-level):
  RENAME, SPLIT (exit-split), MERGE (n->1 on a contiguous sequence), CONSOLIDATE (k tools -> one tool with a
  `method` discriminator; the dominant real MCP change), CONSOLIDATE_DRIFT (two old tools collapse onto one guard
  value), ADD_TOOL_READONLY, ADD_TOOL_EFFECTFUL_MAPPED, ADD_TOOL_EFFECTFUL_UNMAPPED, ADD_SUBAGENT (ok / bad),
  MCP_SWAP, DRIFT (dropped rule / wrong event / dropped event of a read tool / stale name after rename),
  TIGHTEN, RELAX, REFINE_SUBPROCESS, BREAK_SUBPROCESS, INVASIVE_ADD, UNDO (reverse of generated pairs),
  and the outcome operators OUTCOME_RULE_DROPPED (one post rule removed in
  mu'; refused on O2 with results) and OUTCOME_SPLIT (the result moves to the first call of a split: with
  result_carrier conformant, without refused).
Every operator is post-rule aware (bench/README.md, operator table, column "post rules"): post rules are
carried, renamed with their tool, guarded by the CONSOLIDATE discriminator or dropped where the operator's
semantics says so, and spec operators never put a condition, milestone or exclusion onto an outcome event unless
they are oracle-labelled (INVASIVE_ADD, T_DEADLINE_ADD_FRESH, T_DEADLINE_TOO_TIGHT).

Ground truth additionally includes the outcome-enabledness lint (engine `outcome_lint` vs oracle
`reference_outcome_lint`; a violation refuses like O4) and an independent re-decision of O1 and O2-with-results by
`refine.reference_alpha` (reference_mapping_check): the engine's O1/O2 witness must be a violation for the
reference, and where the engine says O1/O2 hold the reference must find no violation on its samples.

Label: preserving iff oracle_class == "conformant"; every other class (refused / relaxation / incomparable)
is breaking (a relaxation needs explicit approval, so it does not preserve conformance automatically).
truth.json `engine_class` is the engine's own class (incl. conformant_sampled = conformant with O1/O2 sampled).

Usage:  py -3.11 bench/scripts/gen_pairs.py [domain ...] [--seed N] [--keep]
        py -3.11 bench/scripts/gen_pairs.py --timed [domain ...]   # timed family T_* on bench/domains/<d>/v1t

Timed family: operators T_DEADLINE_TIGHTEN, T_DEADLINE_LOOSEN, T_DEADLINE_REMOVE,
T_DELAY_INCREASE, T_DELAY_DECREASE, T_DEADLINE_ADD_FRESH, T_DEADLINE_TOO_TIGHT and the structural T_RENAME /
T_SPLIT applied to the timed reference specifications; same ground truth (CLI check --full + oracle with ticks); each family's
generation leaves the other family's pair directories untouched.
"""
from __future__ import annotations

import copy
import fnmatch
import json
import os
import random
import shutil
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

from harnex.dcr import TICK, graph_from_json
from harnex.refine import _SetDCR, invert_eta, language_inclusion_bounded, normalize_eta
from harnex.upgrade import invert, load_bundle, load_upgrade

ROOT = Path(__file__).resolve().parents[1]
DOMAINS = ROOT / "domains"
PAIRS = ROOT / "pairs"
DISAG_DIR = ROOT / "disagreements"
DISAG_MD = ROOT / "DISAGREEMENTS.md"

ALL_DOMAINS = ["tau2_airline", "tau2_retail", "sopbench_bank", "sopbench_hotel", "agentdojo_banking", "release",
               "agentdojo_slack", "agentdojo_workspace", "tau2_telecom", "coding_agent"]

# operator -> number of instances per domain
PLAN = [("RENAME", 2), ("SPLIT", 2), ("MERGE", 1), ("CONSOLIDATE", 2), ("CONSOLIDATE_DRIFT", 1),
        ("ADD_TOOL_READONLY", 1), ("ADD_TOOL_EFFECTFUL_MAPPED", 2), ("ADD_TOOL_EFFECTFUL_UNMAPPED", 2),
        ("ADD_SUBAGENT", 2), ("MCP_SWAP", 1), ("DRIFT", 4), ("TIGHTEN", 3), ("RELAX", 3),
        ("REFINE_SUBPROCESS", 2), ("BREAK_SUBPROCESS", 3), ("INVASIVE_ADD", 3),
        ("OUTCOME_RULE_DROPPED", 2), ("OUTCOME_SPLIT", 2)]      # outcome operators
UNDO_N = 3
UNDO_SOURCES = ["RENAME", "MCP_SWAP", "CONSOLIDATE", "SPLIT", "TIGHTEN", "RELAX", "ADD_TOOL_READONLY",
                "REFINE_SUBPROCESS", "MERGE"]

REL_TYPES = ("condition", "response", "include", "exclude", "milestone")


class Skip(Exception):
    """Operator not applicable (no candidate) for this instance."""


# ======================================================================= bundle model
def norm_spec(s: dict) -> dict:
    """Spec with singleton relations and an explicit 'excluded' initial marking."""
    g = graph_from_json(s)
    m0 = g.describe(g.m0)
    out = {"name": s.get("name", ""), "events": list(g.events),
           "relations": [dict({"type": r.type, "src": r.src, "dst": r.dst},
                              **({"delay": r.delay} if r.delay else {}),
                              **({"deadline": r.deadline} if r.deadline is not None else {}))
                         for r in g.relations],
           "marking0": {"executed": m0["executed"], "pending": m0["pending"],
                        "excluded": [e for e in g.events if e not in m0["included"]]}}
    for k in ("labels", "roles", "uncontrollable"):
        if s.get(k):
            out[k] = copy.deepcopy(s[k])
    # timed specs: keep the graph-level time settings; untimed specs are unchanged
    if g.time_unit != 1.0:
        out["time_unit"] = g.time_unit
    if g.time_source != "timestamps":
        out["time_source"] = g.time_source
    if m0.get("elapsed"):
        out["marking0"]["elapsed"] = dict(m0["elapsed"])
    if m0.get("deadlines"):
        out["marking0"]["deadlines"] = dict(m0["deadlines"])
    # dedupe relations (lists may produce duplicates)
    seen, rels = set(), []
    for r in out["relations"]:
        key = (r["type"], r["src"], r["dst"])
        if key not in seen:
            seen.add(key)
            rels.append(r)
    out["relations"] = rels
    return out


class Base:
    def __init__(self, domain: str, version: str = "v1"):
        self.domain = domain
        self.dir = DOMAINS / domain / version
        self.H = json.loads((self.dir / "harness.json").read_text(encoding="utf-8"))
        self.S = norm_spec(json.loads((self.dir / "spec.dcr.json").read_text(encoding="utf-8")))
        self.M = json.loads((self.dir / "mapping.json").read_text(encoding="utf-8"))

    def tools(self) -> dict:
        return {t["name"]: t for t in self.H["tools"]}


def rules_matching(M: dict, tool: str) -> list[int]:
    return [i for i, r in enumerate(M["rules"]) if fnmatch.fnmatchcase(tool, r["tool"]) and r.get("phase", "pre") == "pre"]


def simple_event(M: dict, tool: str) -> str | None:
    """The event of a tool whose first matching rule is exact-name, unguarded, principal '*' and non-tau."""
    idx = rules_matching(M, tool)
    if not idx:
        return None
    r = M["rules"][idx[0]]
    if r["tool"] != tool or r.get("when") is not None or r.get("principal", "*") != "*" \
            or r["event"] in ("tau", "deny", "forbidden"):          # forbidden target: no event
        return None
    return r["event"]


def is_tau_tool(M: dict, H: dict, tool: str) -> bool:
    idx = rules_matching(M, tool)
    t = next(x for x in H["tools"] if x["name"] == tool)
    if not idx:
        return t["effect"] == "none"
    r = M["rules"][idx[0]]
    return r["event"] == "tau" and r.get("when") is None and r.get("principal", "*") == "*"


def rename_tool(H: dict, M: dict, old: str, new: str, param_ren: dict | None = None) -> None:
    """Rename a tool in harness (+ sub-agent globs) and mapping (exact rules renamed, glob rules copied)."""
    for t in H["tools"]:
        if t["name"] == old:
            t["name"] = new
            if param_ren:
                t["params"] = {param_ren.get(k, k): v for k, v in t["params"].items()}
                t["required"] = [param_ren.get(k, k) for k in t.get("required", [])]
    for a in H.get("subagents", []):
        if any(fnmatch.fnmatchcase(old, g) for g in a["tools"]) and not any(fnmatch.fnmatchcase(new, g) for g in a["tools"]):
            a["tools"].append(new)
    for key in ("rules", "post_rules"):          # post-call rules (tool outcomes) follow their tool too
        if key not in M:
            continue
        rules = []
        for r in M[key]:
            if r["tool"] == old:
                r = dict(r, tool=new)
                if param_ren and r.get("when") is not None:
                    r["when"] = rename_pred_args(r["when"], param_ren)
            elif fnmatch.fnmatchcase(old, r["tool"]) and not fnmatch.fnmatchcase(new, r["tool"]):
                rules.append(dict(copy.deepcopy(r), tool=new,
                                  **({"when": rename_pred_args(r["when"], param_ren)} if param_ren and r.get("when") else {})))
            rules.append(r)
        M[key] = rules


def outcome_events_of(M: dict) -> set[str]:
    """Outcome events of a mapping: the targets of its post rules (tool outcomes)."""
    return {r["event"] for r in M.get("post_rules", []) if r["event"] not in ("tau", "deny", "forbidden")}


def post_rules_of(M: dict, tool: str) -> list[int]:
    """Indices of the post rules whose tool pattern matches ``tool``."""
    return [i for i, r in enumerate(M.get("post_rules", [])) if fnmatch.fnmatchcase(tool, r["tool"])]


def guard_and(extra: dict, when):
    """Conjunction of an added argument guard with an existing `when` (None = unguarded)."""
    if when is None:
        return extra
    return {"op": "and", "preds": [extra, copy.deepcopy(when)]}


def rename_pred_args(p, ren: dict):
    if not isinstance(p, dict):
        return p
    p = copy.deepcopy(p)
    if p["op"] in ("and", "or"):
        p["preds"] = [rename_pred_args(q, ren) for q in p["preds"]]
    elif p["op"] == "not":
        p["pred"] = rename_pred_args(p["pred"], ren)
    else:
        head, dot, rest = p["arg"].partition(".")
        p["arg"] = ren.get(head, head) + dot + rest
    return p


def insert_rule_before(M: dict, before_tool: str, rule: dict) -> None:
    idx = rules_matching(M, before_tool)
    pos = idx[0] if idx else len(M["rules"])
    M["rules"].insert(pos, rule)


def fresh_name(base: str, taken, suffix: str) -> str:
    n = f"{base}_{suffix}"
    k = 2
    while n in taken:
        n = f"{base}_{suffix}{k}"
        k += 1
    return n


def split_prefix(tool: str) -> tuple[str, str]:
    """('mcp__github__', 'push_files') for MCP names, ('', name) otherwise."""
    if tool.startswith("mcp__"):
        parts = tool.split("__")
        if len(parts) >= 3:
            return "__".join(parts[:2]) + "__", "__".join(parts[2:])
    return "", tool


def renamed(tool: str, variant: int) -> str:
    pre, name = split_prefix(tool)
    if variant == 0:
        words = name.split("_")
        n = "_".join(reversed(words)) if len(words) > 1 else name + "_v2"
    else:
        words = name.split("_")
        n = words[0] + "".join(w.capitalize() for w in words[1:]) + ("V2" if len(words) == 1 else "")
    if pre + n == tool:
        n = name + "_v2"
    return pre + n


def tool_def(name: str, effect: str, desc: str, params: dict | None = None, required: list | None = None) -> dict:
    return {"name": name, "effect": effect, "description": desc, "params": params or {}, "required": required or []}


def add_rel(S: dict, t: str, s: str, d: str) -> None:
    if not any(r["type"] == t and r["src"] == s and r["dst"] == d for r in S["relations"]):
        S["relations"].append({"type": t, "src": s, "dst": d})


def has_rel(S: dict, t: str, s: str, d: str) -> bool:
    return any(r["type"] == t and r["src"] == s and r["dst"] == d for r in S["relations"])


def pending_possible(S: dict, e: str) -> bool:
    return e in S["marking0"]["pending"] or any(r["type"] == "response" and r["dst"] == e for r in S["relations"])


def excluded_possible(S: dict, e: str) -> bool:
    return e in S["marking0"]["excluded"] or any(r["type"] == "exclude" and r["dst"] == e for r in S["relations"])


# ======================================================================= independent liveness (set semantics)
class _SetDCRRel(_SetDCR):
    """The oracle's set semantics (harnex.refine._SetDCR, global clock cap of JLAP 2013) with one reduction for
    the benchmark's timed graphs: elapsed times are stored only for events that are the source of a condition
    with delay > 0 (no other clock is ever read). The cap stays the GLOBAL maximal delay, so the oracle remains
    independent of the engine's per-event cap. Without the reduction the oracle's state space is infeasible on
    the domain reference specifications (release v1t: 17953 oracle markings vs 666 engine markings; coding_agent v1t: > 400000 vs 1304). On untimed graphs it
    is exactly _SetDCR."""

    def __init__(self, g) -> None:
        super().__init__(g)
        self.clocked = frozenset(c for (c, _), k in self.delay.items() if k > 0)
        if self.timed:
            self.m0 = self.m0[:3] + (frozenset(x for x in self.m0[3] if x[0] in self.clocked), self.m0[4])

    def execute(self, m, e):
        n = super().execute(m, e)
        if self.timed and e != TICK:
            n = n[:3] + (frozenset(x for x in n[3] if x[0] in self.clocked), n[4])
        return n


def _oracle_semantics(*graphs):
    """Context: language_inclusion_bounded uses _SetDCRRel when a graph is timed (else the unchanged _SetDCR)."""
    import contextlib
    import harnex.refine as _R

    @contextlib.contextmanager
    def ctx():
        if any(g.timed for g in graphs):
            saved = _R._SetDCR
            _R._SetDCR = _SetDCRRel
            try:
                yield
            finally:
                _R._SetDCR = saved
        else:
            yield
    return ctx()


def _event_caps(spec: dict) -> dict:
    """Per-event clock cap (largest delay of the event's outgoing conditions), computed from the JSON spec; used
    only to project the oracle's markings (global cap, JLAP 2013) onto the engine's canonical form."""
    caps: dict = {}
    for r in graph_from_json(spec).relations:
        if r.type == "condition" and r.delay:
            caps[r.src] = max(caps.get(r.src, 0), r.delay)
    return caps


# Exploration limit of the independent set-semantics liveness (markings). Can be raised per domain where a model
# needs it (recorded in truth.json `oracle.reach_limit`); never a reason to drop a domain.
ORACLE_REACH_DEFAULT = 400000
ORACLE_REACH_LIMIT: dict[str, int] = {}


def set_liveness(spec: dict, limit: int = ORACLE_REACH_DEFAULT) -> dict:
    """Independent liveness in set semantics. Timed specs: the time step 'tick' is a letter, and 'reach_canon'
    counts the distinct oracle markings after projecting clocks to the per-event cap (the engine's canonical
    form), which must equal the engine's reach size."""
    A = _SetDCRRel(graph_from_json(spec))
    letters = A.events + (["tick"] if A.timed else [])
    start = A.m0
    seen = {start: 0}
    marks = [start]
    succ: list[list[int]] = []
    k = 0
    while k < len(marks):
        m = marks[k]
        out = []
        for e in letters:
            if A.enabled(m, e):
                n = A.execute(m, e)
                j = seen.get(n)
                if j is None:
                    if len(marks) >= limit:
                        return {"ok": None, "reach": len(marks), "truncated": True}
                    j = len(marks)
                    seen[n] = j
                    marks.append(n)
                out.append(j)
        succ.append(out)
        k += 1
    preds = [[] for _ in marks]
    for i, out in enumerate(succ):
        for j in out:
            preds[j].append(i)
    good = [A.accepting(m) for m in marks]
    q = deque(i for i, g in enumerate(good) if g)
    while q:
        i = q.popleft()
        for p in preds[i]:
            if not good[p]:
                good[p] = True
                q.append(p)
    dead = sum(1 for i, m in enumerate(marks) if not A.accepting(m) and not succ[i])
    res = {"ok": all(good), "reach": len(marks), "deadlocks": dead, "non_live": sum(1 for g in good if not g)}
    if A.timed:
        caps = _event_caps(spec)
        canon = {(m[0], m[1], m[2], frozenset((e, min(c, caps[e])) for e, c in m[3] if caps.get(e)),
                  frozenset((e, d) for e, d in m[4] if e in m[1])) for m in marks}
        res["reach_canon"] = len(canon)
        res["timed"] = True
    return res


def engine_live(spec: dict) -> bool:
    from harnex.dcr import liveness
    return liveness(graph_from_json(spec)).ok


# ======================================================================= operators
class Pair:
    def __init__(self, op, variant, H, S, M, rho, eta=None, expected="conformant", desc="", from_dir=None):
        self.op, self.variant, self.H, self.S, self.M = op, variant, H, S, M
        self.rho, self.eta = rho, eta or {}
        self.expected, self.desc = expected, desc
        self.from_dir = from_dir

    def key(self) -> str:
        return json.dumps([self.op, self.variant, self.rho, self.eta, self.S["relations"], self.S["events"],
                           [t["name"] for t in self.H["tools"]], self.M["rules"], self.H.get("subagents"),
                           self.M.get("post_rules")],
                          sort_keys=True)


def clone(b: Base):
    return copy.deepcopy(b.H), copy.deepcopy(b.S), copy.deepcopy(b.M)


def candidates_simple(b: Base, effectful_only=True) -> list[str]:
    out = []
    for t in b.H["tools"]:
        if effectful_only and t["effect"] == "none":
            continue
        if simple_event(b.M, t["name"]):
            out.append(t["name"])
    return out


def op_RENAME(b: Base, rng: random.Random, k: int) -> Pair:
    H, S, M = clone(b)
    cands = [t["name"] for t in b.H["tools"] if any(r["tool"] == t["name"] for r in b.M["rules"])]
    old = rng.choice(cands)
    new = renamed(old, k % 2)
    t = next(x for x in H["tools"] if x["name"] == old)
    param_ren = None
    to: dict = {"tool": new}
    if k % 2 == 1 and t["params"]:
        p = rng.choice(sorted(t["params"]))
        param_ren = {p: p + "_v2"}
        to["args"] = {(param_ren.get(q, q)): f"${q}" for q in t["params"]}
    rename_tool(H, M, old, new, param_ren)
    desc = f"rename tool {old} -> {new}" + (f" with parameter rename {param_ren}" if param_ren else "")
    return Pair("RENAME", "param" if param_ren else "name", H, S, M, [{"type": "rename", "from": old, "to": to}],
                desc=desc)


def op_SPLIT(b: Base, rng, k) -> Pair:
    H, S, M = clone(b)
    old = rng.choice(candidates_simple(b))
    e = simple_event(b.M, old)
    pre, name = split_prefix(old)
    prep_tool = fresh_name(pre + "prepare_" + name, {t["name"] for t in H["tools"]}, "x")[:-2] \
        if False else pre + "prepare_" + name
    prep_ev = fresh_name("prep_" + e, set(S["events"]), "x") if ("prep_" + e) in S["events"] else "prep_" + e
    told = next(x for x in H["tools"] if x["name"] == old)
    H["tools"].append(tool_def(prep_tool, "write", f"Validate / prepare the request for {old} (new in v2)",
                               copy.deepcopy(told["params"]), list(told.get("required", []))))
    for a in H.get("subagents", []):
        if any(fnmatch.fnmatchcase(old, g) for g in a["tools"]):
            a["tools"].append(prep_tool)
    insert_rule_before(M, old, {"tool": prep_tool, "event": prep_ev})
    S["events"].append(prep_ev)
    add_rel(S, "condition", prep_ev, e)
    if k % 2 == 1:   # the fresh step is one-shot per old action: e re-arms it (old -> fresh relations allowed)
        add_rel(S, "exclude", prep_ev, prep_ev)
        add_rel(S, "include", e, prep_ev)
    rho = [{"type": "split", "from": old, "to": [{"tool": prep_tool}, {"tool": old}]}]
    return Pair("SPLIT", "rearm" if k % 2 else "plain", H, S, M, rho,
                desc=f"exit-split {old} -> [{prep_tool}, {old}]; fresh event {prep_ev} ->* {e}")


def op_MERGE(b: Base, rng, k) -> Pair:
    """n->1 on a contiguous sequence [t_tau, t_e] -> t_merged (t_e removed from H'; t_tau kept).
    Post rules: those of t_e are renamed with it (the merged call carries t_e's result, the default carrier of a
    merge); the tau tool is chosen among tools WITHOUT post rules, since its result has no carrier in the merged
    call (a merge of a result-reading lookup would lose that outcome: not a preserving merge)."""
    H, S, M = clone(b)
    taus = [t["name"] for t in b.H["tools"] if is_tau_tool(b.M, b.H, t["name"]) and not post_rules_of(b.M, t["name"])]
    effs = candidates_simple(b)
    if not taus or not effs:
        raise Skip("no tau tool to merge with")
    t1, t2 = rng.choice(taus), rng.choice(effs)
    pre, name = split_prefix(t2)
    new = pre + name + "_checked"
    tool1 = next(x for x in H["tools"] if x["name"] == t1)
    tool2 = next(x for x in H["tools"] if x["name"] == t2)
    params = dict(copy.deepcopy(tool1["params"]))
    params.update(copy.deepcopy(tool2["params"]))
    H["tools"] = [t for t in H["tools"] if t["name"] != t2] + [
        tool_def(new, tool2["effect"], f"{t2} with built-in {t1} lookup (merged in v2)", params,
                 list(tool2.get("required", [])))]
    for a in H.get("subagents", []):
        if any(fnmatch.fnmatchcase(t2, g) for g in a["tools"]):
            a["tools"].append(new)
    rename_tool({"tools": [], "subagents": []}, M, t2, new)
    rho = [{"type": "merge", "from": [t1, t2], "to": {"tool": new}}]
    return Pair("MERGE", "seq", H, S, M, rho, desc=f"merge contiguous [{t1}, {t2}] -> {new} ({t2} removed)")


def _consolidate(b: Base, rng, k, drift: bool) -> Pair:
    H, S, M = clone(b)
    cands = candidates_simple(b)
    pool = [t for t in cands]
    if len(pool) < 2:
        raise Skip("fewer than 2 simple effectful tools")
    n = 2 if (drift or len(pool) < 3 or k % 2 == 0) else 3
    for _ in range(50):
        group = rng.sample(pool, n)
        evs = [simple_event(b.M, t) for t in group]
        if not drift or len(set(evs[:2])) == 2:
            break
    else:
        raise Skip("no two tools with distinct events")
    pre = split_prefix(group[0])[0]
    new = pre + ("manage_" + "_".join(sorted({split_prefix(t)[1].split("_")[0] for t in group}))[:30])
    if new in {t["name"] for t in H["tools"]}:
        new += "_v2"
    methods = [split_prefix(t)[1] for t in group]
    guard = list(methods)
    if drift:
        guard[1] = guard[0]       # author error: second tool routed to the first tool's method value
    params = {"method": {"type": "string", "enum": sorted(set(methods))}}
    tools = {t["name"]: t for t in H["tools"]}
    for t in group:
        params.update(copy.deepcopy(tools[t]["params"]))
    H["tools"] = [t for t in H["tools"] if t["name"] not in group] + [
        tool_def(new, "write", f"Consolidated tool replacing {group} (method discriminator)", params, ["method"])]
    for a in H.get("subagents", []):
        if any(fnmatch.fnmatchcase(t, g) for t in group for g in a["tools"]):
            a["tools"].append(new)
    rules = []
    placed = False
    for r in M["rules"]:
        if r["tool"] in group:
            if not placed:
                for t, m in zip(group, methods):
                    rules.append({"tool": new, "when": {"op": "eq", "arg": "method", "value": m},
                                  "event": simple_event(b.M, t)})
                placed = True
            continue
        rules.append(r)
    M["rules"] = rules
    # post rules (tool outcomes) follow the method discriminator: a rule of group tool t becomes a rule of the
    # consolidated tool guarded by method == t's method (same position, so the per-tool order is kept); a glob
    # rule that matched a group tool but does not match the new name is kept and copied the same way.
    if M.get("post_rules"):
        post = []
        for r in M["post_rules"]:
            hits = [(t, m) for t, m in zip(group, methods) if fnmatch.fnmatchcase(t, r["tool"])]
            if r["tool"] not in group:
                post.append(r)
            if not fnmatch.fnmatchcase(new, r["tool"]):
                for t, m in hits:
                    post.append(dict(copy.deepcopy(r), tool=new,
                                     when=guard_and({"op": "eq", "arg": "method", "value": m}, r.get("when"))))
        M["post_rules"] = post
    rho = [{"type": "rename", "from": t, "to": {"tool": new, "keep": True, "args": {"method": g}}}
           for t, g in zip(group, guard)]
    if drift:
        return Pair("CONSOLIDATE_DRIFT", f"{n}to1", H, S, M, rho, expected="refused",
                    desc=f"consolidate {group} -> {new}(method) but rho routes {group[1]} to method={guard[1]!r} "
                         f"(maps to {evs[0]}, should be {evs[1]})")
    return Pair("CONSOLIDATE", f"{n}to1", H, S, M, rho,
                desc=f"consolidate {group} -> {new}(method in {methods}); method-guarded rules")


def op_CONSOLIDATE(b, rng, k):
    return _consolidate(b, rng, k, False)


def op_CONSOLIDATE_DRIFT(b, rng, k):
    return _consolidate(b, rng, k, True)


def op_ADD_TOOL_READONLY(b: Base, rng, k) -> Pair:
    H, S, M = clone(b)
    pre = split_prefix(b.H["tools"][-1]["name"])[0]
    name = pre + rng.choice(["get_audit_log", "get_session_summary", "list_recent_activity", "describe_capabilities"])
    H["tools"].append(tool_def(name, "none", "New read-only tool in v2", {"limit": {"type": "integer"}}))
    return Pair("ADD_TOOL_READONLY", "tau", H, S, M, [], desc=f"add read-only tool {name} (default tau)")


def _new_effectful(H, rng, base_tool=None):
    pre = split_prefix(base_tool or H["tools"][-1]["name"])[0]
    name = pre + rng.choice(["log_case_note", "flag_for_review", "export_report", "create_ticket", "record_audit_entry"])
    while name in {t["name"] for t in H["tools"]}:
        name += "_v2"
    H["tools"].append(tool_def(name, "write", "New effectful tool in v2", {"note": {"type": "string"}}, []))
    return name


def op_ADD_TOOL_EFFECTFUL_MAPPED(b: Base, rng, k) -> Pair:
    for _ in range(40):
        H, S, M = clone(b)
        name = _new_effectful(H, rng)
        f = "ev_" + split_prefix(name)[1]
        S["events"].append(f)
        M["rules"].append({"tool": name, "event": f})
        old = [e for e in b.S["events"]]
        e1, e2 = rng.choice(old), rng.choice(old)
        shapes = [("condition", e1, f), ("condition", f, e1), ("response", e1, f), ("response", f, e1),
                  ("milestone", f, e1)]
        if e1 in outcome_events_of(b.M):
            # outcome events are uncontrollable: no fresh condition / milestone onto them
            shapes = [x for x in shapes if not (x[0] in ("condition", "milestone") and x[2] == e1)]
        rels = rng.sample(shapes, 1 + (k % 2))
        for t, s, d in rels:
            add_rel(S, t, s, d)
        if engine_live(S) and set_liveness(S)["ok"]:
            return Pair("ADD_TOOL_EFFECTFUL_MAPPED", "+".join(t for t, _, _ in rels), H, S, M, [],
                        desc=f"add effectful tool {name} -> fresh event {f} with {rels} (no include/exclude from fresh)")
    raise Skip("no live candidate")


def op_ADD_TOOL_EFFECTFUL_UNMAPPED(b: Base, rng, k) -> Pair:
    H, S, M = clone(b)
    name = _new_effectful(H, rng)
    return Pair("ADD_TOOL_EFFECTFUL_UNMAPPED", "no_rule", H, S, M, [], expected="refused",
                desc=f"add effectful tool {name} without a mapping rule (O1)")


def op_ADD_SUBAGENT(b: Base, rng, k) -> Pair:
    H, S, M = clone(b)
    effs = candidates_simple(b)
    if not effs:
        raise Skip("no effectful tool")
    sub = rng.sample(effs, min(len(effs), 2))
    reads = [t["name"] for t in b.H["tools"] if t["effect"] == "none"][:3]
    name = "helper_v2"
    H.setdefault("subagents", []).append({"name": name, "tools": reads + sub, "description": "new delegate (v2)"})
    from harnex.harness import principal_matches
    if k % 2 == 0:
        for t in sub:
            insert_rule_before(M, t, {"tool": t, "principal": name, "event": simple_event(b.M, t)})
            # post rules: the delegate's results have the same outcomes; a post rule whose principal pattern
            # does not cover the delegate is copied for it (none in the v1 models: all post rules are principal *)
            for i in reversed(post_rules_of(M, t)):
                r = M["post_rules"][i]
                if not principal_matches(name, r.get("principal", "*")):
                    M["post_rules"].insert(i, dict(copy.deepcopy(r), principal=name))
        return Pair("ADD_SUBAGENT", "ok", H, S, M, [],
                    desc=f"new sub-agent {name} delegated {sub}; principal rules map to the same events")
    insert_rule_before(M, sub[0], {"tool": sub[0], "principal": name, "event": "tau"})
    if post_rules_of(M, sub[0]):
        # the delegate's calls of sub[0] are internal, and so are their results (tau post rule first)
        M["post_rules"].insert(post_rules_of(M, sub[0])[0], {"tool": sub[0], "principal": name, "event": "tau"})
    return Pair("ADD_SUBAGENT", "bad", H, S, M, [], expected="refused",
                desc=f"new sub-agent {name} delegated {sub}; its calls of {sub[0]} mapped to tau (O1)")


def op_MCP_SWAP(b: Base, rng, k) -> Pair:
    H, S, M = clone(b)
    srv = rng.choice(["acme", "corpsrv", "gateway"])
    rho = []
    names = [t["name"] for t in b.H["tools"]]
    coding = any(n.startswith("mcp__") for n in names)
    for n in names:
        if coding and not n.startswith("mcp__"):
            continue     # Claude Code built-ins are not MCP tools
        new = f"mcp__{srv}__{split_prefix(n)[1]}"
        rename_tool(H, M, n, new)
        rho.append({"type": "rename", "from": n, "to": {"tool": new}})
    # globs in mapping/sub-agents over the old prefix are rewritten too
    for r in M["rules"] + M.get("post_rules", []):
        if "*" in r["tool"] and (r["tool"].startswith("mcp__") or not coding):
            r["tool"] = f"mcp__{srv}__{split_prefix(r['tool'])[1]}"
    for a in H.get("subagents", []):
        a["tools"] = [(f"mcp__{srv}__{split_prefix(g)[1]}" if "*" in g and (g.startswith("mcp__") or not coding) else g)
                      for g in a["tools"]]
    return Pair("MCP_SWAP", srv, H, S, M, rho, desc=f"server swap: {len(rho)} tools re-prefixed mcp__{srv}__*")


def op_DRIFT(b: Base, rng, k) -> Pair:
    H, S, M = clone(b)
    v = k % 4
    effs = [t["name"] for t in b.H["tools"] if t["effect"] != "none" and rules_matching(b.M, t["name"])]
    if v == 0:
        t = rng.choice(effs)
        M["rules"] = [r for r in M["rules"] if r["tool"] != t]
        if any(fnmatch.fnmatchcase(t, r["tool"]) for r in M["rules"]):
            M["rules"] = [r for r in M["rules"] if not fnmatch.fnmatchcase(t, r["tool"])]
        npost = 0
        if M.get("post_rules"):                 # the tool's whole mapping is lost: its post rules too
            keep = [r for r in M["post_rules"] if not fnmatch.fnmatchcase(t, r["tool"])]
            npost = len(M["post_rules"]) - len(keep)
            M["post_rules"] = keep
        return Pair("DRIFT", "dropped_rule", H, S, M, [], expected="refused",
                    desc=f"mapping rule(s) of {t} dropped" + (f" (with its {npost} post rule(s))" if npost else ""))
    if v == 1:
        cands = candidates_simple(b)
        t = rng.choice(cands)
        e = simple_event(b.M, t)
        # the wrong target is a call event (a pre rule cannot target an outcome event: E_call and E_out disjoint)
        other = rng.choice([x for x in b.S["events"] if x != e and x not in outcome_events_of(b.M)])
        for r in M["rules"]:
            if r["tool"] == t:
                r["event"] = other
                break
        return Pair("DRIFT", "wrong_event", H, S, M, [], expected="refused", desc=f"rule {t}: {e} -> wrong event {other}")
    if v == 2:
        reads = [t["name"] for t in b.H["tools"] if t["effect"] == "none" and simple_event(b.M, t["name"])]
        if not reads:
            v = 3
        else:
            t = rng.choice(reads)
            e = simple_event(b.M, t)
            M["rules"] = [r for r in M["rules"] if r["tool"] != t]
            return Pair("DRIFT", "read_event_dropped", H, S, M, [], expected="refused",
                        desc=f"rule {t} -> {e} dropped (read-only tool now tau; O2)")
    t = rng.choice(candidates_simple(b))
    new = renamed(t, 0)
    for x in H["tools"]:
        if x["name"] == t:
            x["name"] = new
    return Pair("DRIFT", "stale_name", H, S, M, [{"type": "rename", "from": t, "to": {"tool": new}}],
                expected="refused", desc=f"tool renamed {t} -> {new} in harness and rho, mapping still uses {t}")


def _tighten_candidates(S: dict, outcomes: set | frozenset = frozenset()):
    """Candidate tightenings; a condition, milestone or exclusion onto an outcome event is not a candidate
    (outcome events are uncontrollable: the outcome lint would refuse the model)."""
    ev = S["events"]
    cond_src = {r["src"] for r in S["relations"] if r["type"] in ("condition", "milestone")}
    out = []
    for a in ev:
        for c in ev:
            if a == c:
                continue
            ctl = c not in outcomes
            if ctl:
                out.append(("condition", a, c))
            out.append(("response", a, c))
            if pending_possible(S, a) and ctl:
                out.append(("milestone", a, c))
            if c not in cond_src and not pending_possible(S, c) and ctl:
                out.append(("exclude", a, c))
    return [x for x in out if not has_rel(S, *x)]


def op_TIGHTEN(b: Base, rng, k) -> Pair:
    cands = _tighten_candidates(b.S, outcome_events_of(b.M))
    rng.shuffle(cands)
    want = ["condition", "response", "milestone", "exclude"][k % 4]
    cands.sort(key=lambda x: x[0] != want)
    for t, s, d in cands[:200]:
        H, S, M = clone(b)
        add_rel(S, t, s, d)
        if engine_live(S) and set_liveness(S)["ok"]:
            return Pair("TIGHTEN", t, H, S, M, [], desc=f"add {t} {s} -> {d}")
    raise Skip("no live tightening")


def op_RELAX(b: Base, rng, k) -> Pair:
    rels = [r for r in b.S["relations"] if r["type"] in ("condition", "response", "milestone")]
    if not rels:
        raise Skip("nothing to relax")
    r = rng.choice(rels)
    H, S, M = clone(b)
    S["relations"] = [x for x in S["relations"] if x != r]
    return Pair("RELAX", r["type"], H, S, M, [], expected="relaxation", desc=f"remove {r['type']} {r['src']} -> {r['dst']}")


def _subprocess(b: Base, rng, k, broken: str | None) -> Pair:
    H, S, M = clone(b)
    cands = candidates_simple(b)
    if broken == "drop_condition":
        cands = [t for t in cands if any(r["type"] == "condition" and r["dst"] == simple_event(b.M, t)
                                         for r in b.S["relations"])]
    if not cands:
        raise Skip("no candidate")
    old = rng.choice(cands)
    e = simple_event(b.M, old)
    pre, name = split_prefix(old)
    t_begin, t_check = pre + "begin_" + name, pre + "check_" + name
    s_begin, s_check = e + "_begin", e + "_check"
    told = next(x for x in H["tools"] if x["name"] == old)
    for tn, d in ((t_begin, "open"), (t_check, "validate")):
        H["tools"].append(tool_def(tn, "write", f"Sub-process step ({d}) of {old}, new in v2",
                                   copy.deepcopy(told["params"]), list(told.get("required", []))))
    for a in H.get("subagents", []):
        if any(fnmatch.fnmatchcase(old, g) for g in a["tools"]):
            a["tools"] += [t_begin, t_check]
    insert_rule_before(M, old, {"tool": t_begin, "event": s_begin})
    insert_rule_before(M, old, {"tool": t_check, "event": s_check})
    S["events"] += [s_begin, s_check]
    exit_ev = e
    eta = {}
    renamed_exit = (broken == "drop_condition") or (broken is None and k % 2 == 1)
    if renamed_exit:
        exit_ev = e + "_exit"
        S["events"] = [exit_ev if x == e else x for x in S["events"]]
        for r in S["relations"]:
            r["src"] = exit_ev if r["src"] == e else r["src"]
            r["dst"] = exit_ev if r["dst"] == e else r["dst"]
        for key in ("executed", "pending", "excluded"):
            S["marking0"][key] = [exit_ev if x == e else x for x in S["marking0"][key]]
        for key in ("labels", "roles"):
            if key in S and e in S[key]:
                S[key][exit_ev] = S[key].pop(e)
        for r in M["rules"]:
            if r["event"] == e:
                r["event"] = exit_ev
        eta = {exit_ev: e}
    add_rel(S, "condition", s_begin, s_check)
    add_rel(S, "response", s_begin, s_check)
    add_rel(S, "condition", s_check, exit_ev)
    rho = [{"type": "split", "from": old, "to": [{"tool": t_begin}, {"tool": t_check}, {"tool": old}]}]
    desc = f"{e} refined to sub-graph {s_begin} ->* {s_check} ->* {exit_ev}" + (f" (exit renamed, eta {eta})" if eta else "")
    if broken is None:
        return Pair("REFINE_SUBPROCESS", "renamed_exit" if eta else "exit_is_old", H, S, M, rho, eta, desc=desc)
    if broken == "drop_condition":
        c = rng.choice([r for r in S["relations"] if r["type"] == "condition" and r["dst"] == exit_ev
                        and r["src"] != s_check])
        S["relations"] = [r for r in S["relations"] if r is not c]   # the exit no longer carries the old precondition
        desc += f"; condition {c['src']} ->* {e} dropped from the exit event"
        return Pair("BREAK_SUBPROCESS", "dropped_condition", H, S, M, rho, eta, expected="breaking", desc=desc)
    # broken == "include_old": entry event includes an old event that G excludes at some point
    targets = [x for x in b.S["events"] if excluded_possible(b.S, x)]
    if not targets:
        raise Skip("no excludable old event")
    x = rng.choice(targets)
    add_rel(S, "include", s_begin, x)
    desc += f"; {s_begin} ->+ {x} (fresh includes old)"
    return Pair("BREAK_SUBPROCESS", "fresh_includes_old", H, S, M, rho, eta, expected="breaking", desc=desc)


def op_REFINE_SUBPROCESS(b, rng, k):
    return _subprocess(b, rng, k, None)


def op_BREAK_SUBPROCESS(b, rng, k):
    modes = ["drop_condition", "include_old"]
    first = modes[k % 2]
    try:
        return _subprocess(b, rng, k, first)
    except Skip:
        return _subprocess(b, rng, k, modes[(k + 1) % 2])


def op_INVASIVE_ADD(b: Base, rng, k) -> Pair:
    H, S, M = clone(b)
    name = _new_effectful(H, rng)
    f = "ev_" + split_prefix(name)[1]
    S["events"].append(f)
    M["rules"].append({"tool": name, "event": f})
    t = "exclude" if k % 2 == 0 else "include"
    if t == "include":
        cands = [x for x in b.S["events"] if excluded_possible(b.S, x)] or b.S["events"]
    else:
        cands = b.S["events"]
    x = rng.choice(cands)
    add_rel(S, t, f, x)
    return Pair("INVASIVE_ADD", t, H, S, M, [], expected="oracle",
                desc=f"add effectful tool {name} -> fresh event {f} with {f} ->{'%' if t == 'exclude' else '+'} {x}")


def _outcome_cands(b: Base, op: str, rng) -> list:
    """Shuffled candidate list of an outcome operator, computed once per base (so instance k takes the k-th)."""
    cache = b.__dict__.setdefault("_ocands", {})
    if op not in cache:
        post = b.M.get("post_rules", [])
        names = {t["name"] for t in b.H["tools"]}
        if op == "OUTCOME_RULE_DROPPED":
            c = [i for i, r in enumerate(post) if r["event"] != "tau"]
        else:                                          # OUTCOME_SPLIT: catalog tools with an outcome-producing rule
            c = sorted({r["tool"] for r in post if r["event"] != "tau" and r["tool"] in names})
        rng.shuffle(c)
        cache[op] = c
    return cache[op]


def op_OUTCOME_RULE_DROPPED(b: Base, rng, k) -> Pair:
    """One post rule (with an outcome-event target) removed in mu'; G, H, rho unchanged. The calls it read keep
    their pre-call events, but a result it matched now yields another outcome (a later rule) or none: O2 with
    results fails. Expected refused (O2)."""
    cands = _outcome_cands(b, "OUTCOME_RULE_DROPPED", rng)
    if not cands:
        raise Skip("no post rule with an outcome event")
    if k >= len(cands):
        raise Skip(f"{len(cands)} post rule(s)")
    i = cands[k]
    H, S, M = clone(b)
    r = M["post_rules"].pop(i)
    desc = (f"post rule #{i} of {r['tool']} -> {r['event']} dropped from mu'"
            + (f" (ref {r['ref']})" if r.get("ref") else "") + "; result predicate "
            + json.dumps(r.get("result"), sort_keys=True)[:120])
    return Pair("OUTCOME_RULE_DROPPED", "dropped_post_rule", H, S, M, [], expected="refused", desc=desc)


def op_OUTCOME_SPLIT(b: Base, rng, k) -> Pair:
    """A result-reading tool t is split into [t_v2, t_receipt]: t_v2 performs the call and returns the result
    (it takes over t's pre AND post rules, renamed), t_receipt is a fresh read-only follow-up (tau). The result
    moves to the FIRST call, which is not the default carrier (last call) of a split:
      k even ("carrier"):    rho declares result_carrier = t_v2 -> O2 with results holds (decided exactly): conformant;
      k odd  ("no_carrier"): no result_carrier, so the recorded result goes to t_receipt, which has no post rule and
                             the outcome is lost -> refused (O2 with results)."""
    cands = _outcome_cands(b, "OUTCOME_SPLIT", rng)
    if not cands:
        raise Skip("no catalog tool with an outcome-producing post rule")
    old = cands[(k // 2) % len(cands)]
    carrier = k % 2 == 0
    H, S, M = clone(b)
    pre, name = split_prefix(old)
    new, rcpt = pre + name + "_v2", pre + name + "_receipt"
    rename_tool(H, M, old, new)                       # pre and post rules follow the tool to t_v2
    H["tools"].append(tool_def(rcpt, "none", f"Receipt / log of the preceding {new} call (new in v2; read-only). "
                                             f"The result the policy reads stays on {new}.",
                               {"request_id": {"type": "string"}}))
    for a in H.get("subagents", []):
        if any(fnmatch.fnmatchcase(new, g) for g in a["tools"]) and not any(fnmatch.fnmatchcase(rcpt, g) for g in a["tools"]):
            a["tools"].append(rcpt)
    rule = {"type": "split", "from": old, "to": [{"tool": new}, {"tool": rcpt}]}
    if carrier:
        rule["result_carrier"] = new
    outs = sorted({M["post_rules"][i]["event"] for i in post_rules_of(M, new) if M["post_rules"][i]["event"] != "tau"})
    desc = (f"split {old} -> [{new}, {rcpt}]; the result (outcomes {outs}) is returned by {new}, the first call; "
            + (f"result_carrier = {new}" if carrier else "no result_carrier (default: last call, " + rcpt + ")"))
    return Pair("OUTCOME_SPLIT", "carrier" if carrier else "no_carrier", H, S, M, [rule],
                expected="conformant" if carrier else "refused", desc=desc)


OPS = {n: globals()["op_" + n] for n, _ in PLAN}


# ======================================================================= ground truth
def relpath(p: Path, start: Path) -> str:
    return os.path.relpath(p, start).replace("\\", "/")


def write_pair(pdir: Path, p: Pair, domain: str) -> None:
    if pdir.exists():
        shutil.rmtree(pdir)
    pdir.mkdir(parents=True)
    H = dict(p.H, version=str(p.H.get("version", "")) + "+" + p.op.lower())
    (pdir / "harness.json").write_text(json.dumps(H, indent=2), encoding="utf-8")
    S = dict(p.S, name=f"{p.S.get('name', domain)}+{p.op.lower()}")
    (pdir / "spec.dcr.json").write_text(json.dumps(S, indent=2), encoding="utf-8")
    (pdir / "mapping.json").write_text(json.dumps(dict(p.M, version=f"{p.M.get('version', '')}+{p.op.lower()}"), indent=2),
                                       encoding="utf-8")
    src = p.from_dir or (DOMAINS / domain / "v1")
    up = {"name": f"{domain}: {p.op} ({p.variant})", "from": relpath(src, pdir), "to": ".", "note": p.desc,
          "rho": p.rho, "eta": p.eta, "require_liveness": True}
    (pdir / "upgrade.json").write_text(json.dumps(up, indent=2), encoding="utf-8")


def run_cli_check(pdir: Path) -> dict:
    cmd = [sys.executable, "-m", "harnex.cli", "check", "--upgrade", str(pdir / "upgrade.json"), "--format", "json", "--full"]
    t = time.perf_counter()
    # fixed hash seed: some engine reason strings list a set (e.g. check_structural's "maps to [...]"), whose order
    # otherwise varies between processes; pinning it makes truth.json byte-stable across runs
    env = dict(os.environ, PYTHONHASHSEED="0")
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    dt = time.perf_counter() - t
    try:
        rep = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"harnex check failed for {pdir}: {r.stderr[-2000:]}")
    rep["_cli_seconds"] = dt
    return rep


def oracle(pdir: Path) -> dict:
    up = json.loads((pdir / "upgrade.json").read_text(encoding="utf-8"))
    old_dir = (pdir / up["from"]).resolve()
    g = graph_from_json(json.loads((old_dir / "spec.dcr.json").read_text(encoding="utf-8")))
    gp_json = json.loads((pdir / "spec.dcr.json").read_text(encoding="utf-8"))
    gp = graph_from_json(gp_json)
    eta = {k: (None if v in (None, "tau") else v) for k, v in up.get("eta", {}).items()}
    eta_n = normalize_eta(gp, g, eta)
    t = time.perf_counter()
    with _oracle_semantics(gp, g):
        o3 = language_inclusion_bounded(gp, g, eta_n, bound=None, prune=True, max_words=None)
    res = {"o3_holds": o3.holds, "o3_complete": o3.complete, "o3_counterexample": o3.counterexample,
           "o3_kind": o3.kind, "o3_words": o3.words_checked}
    if not o3.holds:
        inv, _ = invert_eta(gp, g, eta_n)
        with _oracle_semantics(gp, g):
            rx = language_inclusion_bounded(g, gp, inv, bound=None, prune=True, max_words=None)
        res.update({"relax_holds": rx.holds, "relax_complete": rx.complete})
    lim = ORACLE_REACH_LIMIT.get(pdir.parent.name, ORACLE_REACH_DEFAULT)
    res["live"] = set_liveness(gp_json, limit=lim)
    if lim != ORACLE_REACH_DEFAULT:
        res["live"]["limit"] = lim
    res["seconds"] = time.perf_counter() - t
    return res


# ----------------------------------------------------------------------- reference O1 / O2 (with results)
# Independent re-decision of the mapping-level obligations with the oracle's reference abstraction
# `harnex.refine.reference_alpha` (separate rule matcher, predicate and result-predicate evaluator; R22/R25).
# Shared with the engine: rho's translation of a call group with results (`Correspondence.translate_results`,
# the declaration's semantics incl. result_carrier) and the sample generators (`arg_vectors`, `result_vectors`)
# that pick the call groups and results to test. The verdict on each group is the reference one. Used two ways:
#   (a) the engine's first O1/O2 witness must be a violation for the reference too (else: disagreement);
#   (b) where the engine reports O1/O2 ok, the reference must find no violation on its samples (else: disagreement).
REF_VECTORS = 64          # argument vectors per (tool, principal) in the reference sampling
REF_RESULTS = 48          # results per call


class _RefSide:
    def __init__(self, d: Path):
        self.dir = d
        self.Hj = json.loads((d / "harness.json").read_text(encoding="utf-8"))
        self.Mj = json.loads((d / "mapping.json").read_text(encoding="utf-8"))
        self.events = set(graph_from_json(json.loads((d / "spec.dcr.json").read_text(encoding="utf-8"))).events)
        self.bundle = load_bundle(d)


def _ref_first_pre(Mj: dict, call: dict):
    from harnex.refine import _ref_pred, _ref_principal
    for r in Mj.get("rules", []):
        if r.get("phase", "pre") != "pre":
            continue
        if fnmatch.fnmatchcase(call["tool"], r["tool"]) and _ref_principal(call.get("principal", "main"),
                                                                         r.get("principal", "*")) \
                and _ref_pred(r.get("when"), call.get("args", {}) or {}):
            return r["event"]
    return None


def _ref_eta(up_json: dict, old: _RefSide, new: _RefSide) -> dict:
    """eta over E': declared entries ('tau' -> None), identity for names of E, tau for fresh events."""
    out = {}
    for e in new.events:
        v = up_json.get("eta", {}).get(e, e if e in old.events else None)
        out[e] = None if v in (None, "tau") else v
    return out


def _cj(a) -> dict:
    return {"tool": a.tool, "args": a.args, "principal": a.principal}


def _rj(r):
    return None if r is None else {"result": r.value, "error": r.error}


def ref_o2_group(old: _RefSide, new: _RefSide, rho, eta: dict, calls: list, results: list) -> str | None:
    """Reference O2 (R25) on one old call group with results (results[i] None = no result recorded): the
    violation text, or None. Old call forbidden by an explicit rule: the translation must stay forbidden;
    forbidden by default (unmapped effectful): no obligation; allowed: eta(alpha_mu'(rho(a, r))) = alpha_mu(a, r)."""
    from harnex.refine import reference_alpha
    tr, carried = rho.translate_results(calls, results, new.bundle.harness)
    a_old = reference_alpha(old.Mj, [(_cj(c), _rj(r)) for c, r in zip(calls, results)], old.Hj)
    hist_new = [(_cj(b), _rj(r)) for b, r in zip(tr.actions, carried) if hasattr(b, "tool")]
    a_new = reference_alpha(new.Mj, hist_new, new.Hj)
    if a_old["denied"]:
        if any(_ref_first_pre(old.Mj, _cj(c)) in ("deny", "forbidden") for c in calls) and not a_new["denied"]:
            return f"explicitly forbidden call allowed after translation (new events {a_new['events']})"
        return None
    if a_new["denied"]:
        return f"allowed call denied after translation ({[hist_new[i][0]['tool'] for i in a_new['denied']]})"
    unknown = [e for e in a_new["events"] if e not in eta]
    if unknown:
        return f"translation maps to events {unknown} that are not events of G'"
    got = [eta[e] for e in a_new["events"] if eta[e] is not None]
    if got != a_old["events"]:
        return f"eta(alpha_mu'(rho(a, r))) = {got} but alpha_mu(a, r) = {a_old['events']}"
    return None


def ref_kinds(old: _RefSide, new: _RefSide, eta: dict) -> list[str]:
    """Reference 'eta respects kinds' (R25): outcome events = post-rule targets, call events = pre-rule targets."""
    if not (old.Mj.get("post_rules") or new.Mj.get("post_rules")):
        return []
    o_out, n_out = outcome_events_of(old.Mj), outcome_events_of(new.Mj)
    n_call = {r["event"] for r in new.Mj["rules"] if r.get("phase", "pre") == "pre"
              and r["event"] not in ("tau", "deny", "forbidden") and "{" not in r["event"]}
    bad = []
    for e in sorted(new.events):
        v = eta.get(e)
        if v is None:
            continue
        if e in n_out and v not in o_out:
            bad.append(e)
        elif e in n_call and v in o_out:
            bad.append(e)
    bad += sorted(e for e in n_out if "{" not in e and e not in new.events)
    return bad


def _ref_principals(old: _RefSide, new: _RefSide, tool: str) -> list[str]:
    from harnex.mapping import instance_principals
    ps = instance_principals(old.bundle.mapping, old.bundle.harness, tool)
    return ps + [x for x in instance_principals(new.bundle.mapping, old.bundle.harness, tool) if x not in ps]


def reference_mapping_check(pdir: Path, rep: dict) -> tuple[dict, list[str]]:
    """Reference O1 and O2-with-results for one pair (see the block comment above). Returns (summary, issues)."""
    from harnex.harness import Call, ToolResult
    from harnex.mapping import arg_vectors, result_vectors
    from harnex.upgrade import _extra_constants
    up_json = json.loads((pdir / "upgrade.json").read_text(encoding="utf-8"))
    up = load_upgrade(pdir / "upgrade.json")
    old, new = _RefSide((pdir / up_json["from"]).resolve()), _RefSide(pdir)
    eta = _ref_eta(up_json, old, new)
    rho = up.rho
    ob = rep["obligations"]
    issues: list[str] = []
    rng = random.Random(f"ref:{pdir.parent.name}/{pdir.name}")
    # ---- O1 (coverage of the effectful tools of H' by mu')
    o1_bad = sorted(e for e in {r["event"] for r in new.Mj["rules"] if r.get("phase", "pre") == "pre"}
                    if e not in ("tau", "deny", "forbidden") and "{" not in e and e not in new.events)
    o1_checked = 0
    o1_witness_ok = None
    nb = new.bundle

    def covered(c: dict) -> bool:
        from harnex.refine import reference_alpha
        if _ref_first_pre(new.Mj, c) in ("deny", "forbidden"):
            return True
        a = reference_alpha(new.Mj, [(c, None)], new.Hj)
        return bool(a["events"]) and a["events"][0] in new.events
    if not ob["O1_coverage"]["ok"]:
        unc = ob["O1_coverage"]["uncovered"]
        if unc:
            x = unc[0]
            o1_witness_ok = not covered({"tool": x["tool"], "args": x["witness"] or {}, "principal": x["principal"]})
        else:
            o1_witness_ok = bool(o1_bad) and sorted(ob["O1_coverage"]["unknown_events"]) == o1_bad
        if not o1_witness_ok:
            issues.append(f"O1 witness not confirmed by the reference: {unc[:1] or ob['O1_coverage']['unknown_events']}")
    else:
        from harnex.mapping import instance_principals
        for t in nb.harness.tools.values():
            if not t.effectful:
                continue
            vs = arg_vectors(t, [r.when for _, r in nb.mapping.rules_for(t.name) if r.when is not None], None, 4096, 64, 0)
            vecs = vs.vectors if len(vs.vectors) <= REF_VECTORS else rng.sample(vs.vectors, REF_VECTORS)
            for p in instance_principals(nb.mapping, nb.harness, t.name):
                for args in vecs:
                    o1_checked += 1
                    if not covered({"tool": t.name, "args": args, "principal": p}):
                        issues.append(f"O1: engine ok, reference finds {t.name}({args}) by {p} uncovered")
                        break
        if o1_bad:
            issues.append(f"O1: engine ok, reference finds unknown target events {o1_bad}")
    # ---- O2 with results
    o2_checked = 0
    o2_found = None
    o2_witness_ok = None
    kinds_bad = ref_kinds(old, new, eta)
    if not ob["O2_consistency"]["ok"]:
        v = ob["O2_consistency"]["violations"][0]
        if v.get("actions") is None:              # eta-kind / post-target violation (no call group)
            o2_witness_ok = v.get("event") in kinds_bad
        else:
            n = len(v["actions"])
            calls = [Call(v["actions"][i], v["args"][i], v.get("principal") or "main") for i in range(n)]
            res = v.get("results") or [None] * n
            results = [None if r is None else ToolResult(r.get("result"), bool(r.get("error"))) for r in res]
            o2_witness_ok = ref_o2_group(old, new, rho, eta, calls, results) is not None
        if not o2_witness_ok:
            issues.append(f"O2 witness not confirmed by the reference: {v.get('violation')}")
    else:
        if kinds_bad:
            issues.append(f"O2: engine ok, reference finds eta kind violations {kinds_bad}")
        ob_ = old.bundle
        merge_src = {s for r in rho.rules if r.type == "merge" for s in r.src}
        for t in ob_.harness.tools.values():
            single = any(r.type != "merge" and fnmatch.fnmatchcase(t.name, r.src[0]) for r in rho.rules)
            if t.name in merge_src and not single and t.name not in nb.harness.tools:
                continue                              # only translated inside a merge window (engine: no obligation)
            tgts = {t.name} | {x.tool for r in rho.rules if r.type != "merge" and fnmatch.fnmatchcase(t.name, r.src[0])
                               for x in r.dst}
            post_rel = [r for _, r in ob_.mapping.post_rules_for(t.name)] + \
                [r for x in tgts for _, r in nb.mapping.post_rules_for(x)]
            preds = [r.when for _, r in ob_.mapping.rules_for(t.name) if r.when is not None]
            preds += [r.when for r in rho.rules if r.type != "merge" and r.when is not None
                      and fnmatch.fnmatchcase(t.name, r.src[0])]
            preds += [r.when for r in post_rel if r.when is not None]
            vs = arg_vectors(t, preds, _extra_constants(t.name, rho, nb.mapping), 2048, 64, 0)
            vecs = vs.vectors if len(vs.vectors) <= REF_VECTORS else rng.sample(vs.vectors, REF_VECTORS)
            rvs = [None]
            if post_rel:
                rv = result_vectors([r.result for r in post_rel if r.result is not None], seed=0)
                rvs += rv if len(rv) <= REF_RESULTS else rng.sample(rv, REF_RESULTS)
            for p in _ref_principals(old, new, t.name):
                for args in vecs:
                    for r in rvs:
                        o2_checked += 1
                        bad = ref_o2_group(old, new, rho, eta, [Call(t.name, args, p)], [r])
                        if bad and o2_found is None:
                            o2_found = f"{t.name}({args}) by {p} with result {_rj(r)}: {bad}"
        for r in rho.rules:                           # merge windows (sampled sequences, rotated results)
            if r.type != "merge":
                continue
            tools = [ob_.harness.tools[s] for s in r.src]
            vsets = [arg_vectors(x, [y.when for _, y in ob_.mapping.rules_for(x.name) if y.when is not None],
                                 None, 64, 16, 0).vectors for x in tools]
            mrel = [y for s in r.src for _, y in ob_.mapping.post_rules_for(s)] + \
                [y for x in r.dst for _, y in nb.mapping.post_rules_for(x.tool)]
            rv = [None] + (result_vectors([y.result for y in mrel if y.result is not None], seed=0) if mrel else [])
            for k in range(max(len(v) for v in vsets)):
                seq = [Call(x.name, vsets[j][k % len(vsets[j])]) for j, x in enumerate(tools)]
                for q in range(min(len(rv), 16)):
                    res = [rv[(q + j) % len(rv)] for j in range(len(seq))]
                    o2_checked += 1
                    bad = ref_o2_group(old, new, rho, eta, seq, res)
                    if bad and o2_found is None:
                        o2_found = f"merge {r.src} {[c.args for c in seq]} results {[_rj(x) for x in res]}: {bad}"
        if o2_found:
            issues.append(f"O2: engine ok, reference finds a violation: {o2_found}")
    summary = {"O1_witness_confirmed": o1_witness_ok, "O1_checked": o1_checked,
               "O2_witness_confirmed": o2_witness_ok, "O2_checked": o2_checked, "O2_found": o2_found}
    return summary, issues


def classify(rep: dict, orc: dict, outcome_check: dict | None = None, require_lint: bool = True) -> str:
    """Oracle-based class: O1/O2 from the engine (each confirmed by the reference, see reference_mapping_check),
    O3 / O3' / O4 from the oracle, and the outcome lint from the oracle's reference_outcome_lint (a violation
    refuses like O4 unless the declaration waives it)."""
    ob = rep["obligations"]
    if not ob["O1_coverage"]["ok"] or not ob["O2_consistency"]["ok"]:
        return "refused"
    if orc["o3_holds"]:
        if not orc["live"]["ok"]:
            return "refused"
        if outcome_check is not None and outcome_check["oracle"] and require_lint:
            return "refused"
        return "conformant"
    return "relaxation" if orc.get("relax_holds") else "incomparable"


def expectation_met(expected: str, cls: str):
    if expected == "oracle":
        return None
    if expected == "breaking":
        return cls != "conformant"
    return expected == cls


def witness(rep: dict, orc: dict) -> dict | None:
    ob = rep["obligations"]
    if not ob["O1_coverage"]["ok"]:
        u = ob["O1_coverage"]["uncovered"]
        return {"obligation": "O1", "uncovered": [{"tool": x["tool"], "principal": x["principal"], "args": x["witness"],
                                                   "result": x["witness_result"]} for x in u[:3]],
                "unknown_events": ob["O1_coverage"]["unknown_events"]}
    if not ob["O2_consistency"]["ok"]:
        v = ob["O2_consistency"]["violations"][0]
        return {"obligation": "O2", "actions": v.get("actions"), "args": v.get("args"), "principal": v.get("principal"),
                "translated": v.get("translated"), "violation": v.get("violation")}
    o3 = ob["O3_refinement"]
    if not o3["holds"]:
        return {"obligation": "O3", "kind": o3["kind"], "trace": o3["counterexample"], "projected": o3["projected"],
                "reason": o3["reason"], "oracle_trace": orc.get("o3_counterexample")}
    if not ob["O4_liveness"]["ok"]:
        lv = ob["O4_liveness"]
        return {"obligation": "O4", "deadlocks": lv["deadlocks"][:2], "livelocks": lv["livelocks"][:2]}
    return None


def ground_truth(pdir: Path, p: Pair) -> tuple[dict, list[str]]:
    rep = run_cli_check(pdir)
    orc = oracle(pdir)
    ob = rep["obligations"]
    disagreements = []
    if ob["O3_refinement"]["holds"] != orc["o3_holds"]:
        disagreements.append(f"O3: engine={ob['O3_refinement']['holds']} oracle={orc['o3_holds']} "
                             f"(engine cex {ob['O3_refinement'].get('counterexample')}, oracle cex {orc['o3_counterexample']})")
    elif not orc["o3_holds"]:
        if ob["O3_refinement"]["counterexample"] is not None and orc["o3_counterexample"] is not None and \
                len(ob["O3_refinement"]["counterexample"]) != len(orc["o3_counterexample"]):
            disagreements.append(f"O3 shortest counterexample length: engine {len(ob['O3_refinement']['counterexample'])} "
                                 f"vs oracle {len(orc['o3_counterexample'])}")
        ex = ob["O3_relaxation"]["holds"] if ob.get("O3_relaxation") else None
        if ex != orc.get("relax_holds"):
            disagreements.append(f"O3': engine={ex} oracle={orc.get('relax_holds')}")
    if ob["O4_liveness"]["ok"] != orc["live"]["ok"]:
        disagreements.append(f"O4: engine={ob['O4_liveness']['ok']} oracle={orc['live']}")
    oreach = orc["live"].get("reach_canon", orc["live"]["reach"])     # timed: oracle projected to per-event caps
    if ob["O4_liveness"]["reach_size"] != oreach:
        disagreements.append(f"reach(G'): engine={ob['O4_liveness']['reach_size']} oracle={oreach}")
    if not orc["o3_complete"]:
        disagreements.append("oracle O3 not complete")
    outcome_check = outcome_cross_check(pdir)
    if outcome_check is not None and outcome_check["engine"] != outcome_check["oracle"]:
        disagreements.append(f"outcome lint: engine={outcome_check['engine']} oracle={outcome_check['oracle']}")
    eng_lint = rep.get("outcomes_lint") or {}
    if outcome_check is not None and eng_lint and bool(eng_lint.get("ok")) != (not outcome_check["engine"]):
        disagreements.append(f"outcome lint in check vs lint: check ok={eng_lint.get('ok')} lint={outcome_check['engine']}")
    ref_summary, ref_issues = reference_mapping_check(pdir, rep)
    disagreements += ref_issues
    up_json = json.loads((pdir / "upgrade.json").read_text(encoding="utf-8"))
    ocls = classify(rep, orc, outcome_check, bool(up_json.get("require_outcome_lint", True)))
    # 'conformant_sampled' (engine G3 class: O1-O4 hold, O1/O2 decided by sampled argument vectors) names the same
    # verdict as the oracle-based 'conformant' (O1/O2 come from the engine anyway); it is recorded in engine_class.
    if (rep["classification"] if rep["classification"] != "conformant_sampled" else "conformant") != ocls:
        disagreements.append(f"classification: engine={rep['classification']} oracle-based={ocls}")
    st = rep["stats"]
    truth = {
        "operator": p.op, "variant": p.variant, "description": p.desc,
        "expected_class": p.expected,
        "oracle_class": ocls, "engine_class": rep["classification"], "engine_reason": rep["reason"],
        "label": "preserving" if ocls == "conformant" else "breaking",
        "expectation_met": expectation_met(p.expected, ocls),
        "witness_trace": witness(rep, orc),
        "obligations": {"O1": ob["O1_coverage"]["ok"], "O1_exhaustive": ob["O1_coverage"]["exhaustive"],
                        "O2": ob["O2_consistency"]["ok"], "O2_exhaustive": ob["O2_consistency"]["exhaustive"],
                        "O3": ob["O3_refinement"]["holds"],
                        "O3_relax": ob["O3_relaxation"]["holds"] if ob.get("O3_relaxation") else None,
                        "O4": ob["O4_liveness"]["ok"]},
        "oracle": {"o3_holds": orc["o3_holds"], "relax_holds": orc.get("relax_holds"), "complete": orc["o3_complete"],
                   "words_checked": orc["o3_words"], "live": orc["live"]["ok"], "seconds": round(orc["seconds"], 4)},
        "structural_fast_path": {"applies": rep.get("structural", {}).get("ok"),
                                 "reason": rep.get("structural", {}).get("reason")},
        "stats": {k: st.get(k) for k in ("events_old", "events_new", "relations_old", "relations_new", "reach_old",
                                         "reach_new", "product_size", "relax_product_size", "rules_old", "rules_new",
                                         "rho_rules", "seconds_total")},
        "cli_seconds": round(rep["_cli_seconds"], 3),
        "engine_warnings": rep.get("warnings", [])[:5],
    }
    if outcome_check is not None:                 # only for bundles with post rules (tool outcomes)
        truth["outcomes_lint"] = dict(outcome_check, ok=not outcome_check["oracle"],
                                      required=bool(up_json.get("require_outcome_lint", True)))
    truth["reference_mapping"] = ref_summary
    if orc["live"].get("limit") is not None:
        truth["oracle"]["reach_limit"] = orc["live"]["limit"]
    return truth, disagreements


def outcome_cross_check(pdir: Path) -> dict | None:
    """Engine `outcome_lint` vs the oracle `reference_outcome_lint` on G' of a pair (None without post rules):
    the violating (pre-event, outcome-event) pairs of both, which must agree."""
    from harnex.mapping import outcome_lint
    from harnex.refine import reference_outcome_lint
    b = load_bundle(pdir)
    if not b.mapping.post_rules:
        return None
    eng = outcome_lint(b.mapping, b.harness, b.graph, limit=None)
    pairs = [(p["pre_event"], p["outcome_event"]) for p in eng["pairs"]]
    with _oracle_semantics(b.graph):              # timed G': the reduced set semantics (_SetDCRRel), see above
        orc = reference_outcome_lint(b.graph, pairs)
    # JSON-stable lists ([pre_event, outcome_event]) so that a re-read truth.json compares equal
    return {"engine": [list(x) for x in sorted({(v["pre_event"], v["outcome_event"]) for v in eng["violations"]},
                                               key=str)],
            "oracle": [list(x) for x in orc], "pairs": len(pairs)}


# ======================================================================= UNDO
def make_undo(domain: str, fwd_dir: Path, fwd_truth: dict, k: int):
    """Reverse upgrade v2 -> v1 of a generated pair; engine `invert` when possible, else a manual inverse."""
    up = load_upgrade(fwd_dir / "upgrade.json")
    old, new = load_bundle(DOMAINS / domain / "v1"), load_bundle(fwd_dir)
    inv = invert(up, old, new)
    how = "engine invert()"
    if inv is not None:
        rho = inv.rho.to_json()
        eta = {kk: (v if v is not None else "tau") for kk, v in inv.eta.items()
               if v is not None and v != kk or (v is None and kk in old.graph.index)}
    else:
        op = fwd_truth["operator"]
        h_old = {t for t in old.harness.tools}
        h_new = {t for t in new.harness.tools}
        added = sorted(h_new - h_old)
        if op in ("TIGHTEN", "RELAX"):
            rho, eta, how = [], {}, "manual (spec-only change: identity rho)"
        elif op == "ADD_TOOL_READONLY":
            rho, eta, how = [{"type": "drop", "from": t} for t in added], {}, "manual (drop added read-only tool)"
        elif op == "CONSOLIDATE":
            fwd = json.loads((fwd_dir / "upgrade.json").read_text(encoding="utf-8"))
            rho = [{"type": "rename", "from": r["to"]["tool"], "when": {"op": "eq", "arg": "method", "value": r["to"]["args"]["method"]},
                    "to": {"tool": r["from"]}} for r in fwd["rho"]]
            eta, how = {}, "manual (split consolidated tool by method guard)"
        else:
            return None
    p = Pair("UNDO", f"undo_{fwd_dir.name}", json.loads((DOMAINS / domain / "v1" / "harness.json").read_text(encoding="utf-8")),
             norm_spec(json.loads((DOMAINS / domain / "v1" / "spec.dcr.json").read_text(encoding="utf-8"))),
             json.loads((DOMAINS / domain / "v1" / "mapping.json").read_text(encoding="utf-8")),
             rho, eta, expected="oracle", desc=f"undo of {fwd_dir.name} ({fwd_truth['description']}); inverse by {how}",
             from_dir=fwd_dir)
    return p


# ======================================================================= timed operators
# Applied to the timed reference specifications bench/domains/<d>/v1t (built by build_timed.py). Pairs: bench/pairs/<d>/T_<OP>_<k>/.
TIMED_PREFIX = "T_"
TIMED_PLAN = [("T_DEADLINE_TIGHTEN", 3), ("T_DEADLINE_LOOSEN", 2), ("T_DEADLINE_REMOVE", 2), ("T_DELAY_INCREASE", 3),
              ("T_DELAY_DECREASE", 2), ("T_DEADLINE_ADD_FRESH", 3), ("T_DEADLINE_TOO_TIGHT", 2), ("T_RENAME", 2),
              ("T_SPLIT", 2)]
DISAG_TIMED_MD = ROOT / "DISAGREEMENTS-TIMED.md"


def _rel_str(r: dict) -> str:
    if r["type"] == "condition":
        return f"{r['src']} ->*{r.get('delay', 0) or ''} {r['dst']}"
    if r["type"] == "response":
        return f"{r['src']} *->{'' if r.get('deadline') is None else r['deadline']} {r['dst']}"
    return f"{r['type']} {r['src']} -> {r['dst']}"


def _timed_cands(b: Base, op: str, rng) -> list:
    """Deterministic candidate list per operator, shuffled once with the domain rng (cached on the base)."""
    cache = b.__dict__.setdefault("_tcands", {})
    if op in cache:
        return cache[op]
    R = b.S["relations"]
    dl = [i for i, r in enumerate(R) if r["type"] == "response" and r.get("deadline") is not None]
    nodl = [i for i, r in enumerate(R) if r["type"] == "response" and r.get("deadline") is None]
    dly = [i for i, r in enumerate(R) if r["type"] == "condition" and r.get("delay", 0) > 0]
    # a delay on a condition INTO an outcome event (e.g. login ->* login_ok, the call's own condition) would make
    # an observed result non-enabled (outcome lint): not a candidate for an added delay
    nodly = [i for i, r in enumerate(R) if r["type"] == "condition" and not r.get("delay", 0)
             and r["dst"] not in outcome_events_of(b.M)]
    c: list = []
    if op == "T_DEADLINE_TIGHTEN":
        c = [("set_deadline", i, v) for i in dl for v in range(R[i]["deadline"])]
        c += [("set_deadline", i, 2) for i in nodl]                       # a deadline on an untimed response
    elif op == "T_DEADLINE_LOOSEN":
        c = [("set_deadline", i, R[i]["deadline"] + k) for i in dl for k in (1, 2)]
    elif op == "T_DEADLINE_REMOVE":
        c = [("set_deadline", i, None) for i in dl]
    elif op == "T_DELAY_INCREASE":
        c = [("set_delay", i, R[i]["delay"] + k) for i in dly for k in (1, 2) if R[i]["delay"] + k <= 3]
        c += [("set_delay", i, 1) for i in nodly]                          # a delay on an undelayed condition
    elif op == "T_DELAY_DECREASE":
        c = [("set_delay", i, v) for i in dly for v in range(R[i]["delay"])]
    elif op == "T_DEADLINE_TOO_TIGHT":
        # (a) a *->d b gets a ->*(d+1) b: after a, b is due within d units but needs d+1 units
        c = [("too_tight_delay", i) for i in dl]
        # (b) c ->*k e gets c *->(k-1) e: after c, e is due within k-1 units but needs k
        c += [("too_tight_deadline", i) for i in dly]
    rng.shuffle(c)
    if op in ("T_DEADLINE_TIGHTEN", "T_DELAY_INCREASE"):
        # prefer changing the reference specification's own constants; adding a constant to an untimed relation comes after
        c.sort(key=lambda x: (R[x[1]].get("deadline") is None and not R[x[1]].get("delay", 0)))
    if op == "T_DEADLINE_TOO_TIGHT":
        # completion is impossible only if neither the source (whose delayed condition must stay active) nor the
        # due event can ever be excluded (an exclusion is an escape: the obligation stops counting, O4 holds).
        # Such blocking candidates come first, one of each kind; the others follow (oracle-labelled).
        def blocking(x):
            r = R[x[1]]
            return not excluded_possible(b.S, r["src"]) and not excluded_possible(b.S, r["dst"])
        ordered = []
        for grp in ([x for x in c if blocking(x)], [x for x in c if not blocking(x)]):
            a = [x for x in grp if x[0] == "too_tight_delay"]
            bb = [x for x in grp if x[0] == "too_tight_deadline"]
            ordered += ([a[0]] if a else []) + ([bb[0]] if bb else []) + a[1:] + bb[1:]   # one of each kind first
        c = ordered
    cache[op] = c
    return c


def _timed_rel_op(b: Base, rng, k: int, op: str, expected: str) -> Pair:
    cands = _timed_cands(b, op, rng)
    if k >= len(cands):
        raise Skip(f"{op}: {len(cands)} candidate(s)")
    kind, i, *rest = cands[k]
    H, S, M = clone(b)
    r = S["relations"][i]
    before = _rel_str(r)
    if kind == "set_deadline":
        v = rest[0]
        if v is None:
            r.pop("deadline", None)
        else:
            r["deadline"] = v
        desc = f"{before} -> {_rel_str(r)}"
        variant = "remove" if v is None else ("add" if r.get("_was_untimed") or before.split()[1] == "*->" else f"to{v}")
    elif kind == "set_delay":
        v = rest[0]
        if v:
            r["delay"] = v
        else:
            r.pop("delay", None)
        desc = f"{before} -> {_rel_str(r)}"
        variant = "add" if before.split()[1] == "->*" else f"to{v}"
    elif kind == "too_tight_delay":
        d = r["deadline"]
        ex = next((x for x in S["relations"] if x["type"] == "condition" and x["src"] == r["src"]
                   and x["dst"] == r["dst"]), None)
        if ex is not None:
            ex["delay"] = d + 1
        else:
            S["relations"].append({"type": "condition", "src": r["src"], "dst": r["dst"], "delay": d + 1})
        desc = f"{before} gets {r['src']} ->*{d + 1} {r['dst']} (due within {d} units, needs {d + 1})"
        variant = "delay_over_deadline"
    elif kind == "too_tight_deadline":
        kk = r["delay"]
        ex = next((x for x in S["relations"] if x["type"] == "response" and x["src"] == r["src"]
                   and x["dst"] == r["dst"]), None)
        if ex is not None:
            ex["deadline"] = kk - 1
        else:
            S["relations"].append({"type": "response", "src": r["src"], "dst": r["dst"], "deadline": kk - 1})
        desc = f"{before} gets {r['src']} *->{kk - 1} {r['dst']} (due within {kk - 1} units, needs {kk})"
        variant = "deadline_under_delay"
    else:
        raise ValueError(kind)
    return Pair(op, variant, H, S, M, [], expected=expected, desc=desc, from_dir=b.dir)


def op_T_DEADLINE_TIGHTEN(b, rng, k):
    return _timed_rel_op(b, rng, k, "T_DEADLINE_TIGHTEN", "conformant")


def op_T_DEADLINE_LOOSEN(b, rng, k):
    return _timed_rel_op(b, rng, k, "T_DEADLINE_LOOSEN", "relaxation")


def op_T_DEADLINE_REMOVE(b, rng, k):
    return _timed_rel_op(b, rng, k, "T_DEADLINE_REMOVE", "relaxation")


def op_T_DELAY_INCREASE(b, rng, k):
    return _timed_rel_op(b, rng, k, "T_DELAY_INCREASE", "conformant")


def op_T_DELAY_DECREASE(b, rng, k):
    return _timed_rel_op(b, rng, k, "T_DELAY_DECREASE", "relaxation")


def op_T_DEADLINE_TOO_TIGHT(b, rng, k):
    return _timed_rel_op(b, rng, k, "T_DEADLINE_TOO_TIGHT", "refused")


def op_T_DEADLINE_ADD_FRESH(b: Base, rng, k) -> Pair:
    """New effectful tool -> fresh event f carrying a deadline (as ADD_TOOL_EFFECTFUL_MAPPED / INVASIVE_ADD):
    k%3 == 0: old e *->d f; 1: f *->d old e; 2: e *->d f plus an invasive f ->% x / f ->+ x. Oracle-labelled."""
    H, S, M = clone(b)
    name = _new_effectful(H, rng)
    f = "ev_" + split_prefix(name)[1]
    S["events"].append(f)
    M["rules"].append({"tool": name, "event": f})
    old = list(b.S["events"])
    e = rng.choice(old)
    d = rng.randint(1, 3)
    v = k % 3
    if v == 1:
        S["relations"].append({"type": "response", "src": f, "dst": e, "deadline": d})
        desc = f"add effectful tool {name} -> fresh event {f} with {f} *->{d} {e}"
        variant = "fresh_obliges_old"
    else:
        S["relations"].append({"type": "response", "src": e, "dst": f, "deadline": d})
        desc = f"add effectful tool {name} -> fresh event {f} with {e} *->{d} {f}"
        variant = "old_obliges_fresh"
        if v == 2:
            t = rng.choice(["exclude", "include"])
            cands = ([x for x in old if excluded_possible(b.S, x)] or old) if t == "include" else old
            x = rng.choice(cands)
            add_rel(S, t, f, x)
            desc += f" and {f} ->{'%' if t == 'exclude' else '+'} {x}"
            variant = f"invasive_{t}"
    return Pair("T_DEADLINE_ADD_FRESH", variant, H, S, M, [], expected="oracle", desc=desc, from_dir=b.dir)


def _structural_on_timed(op_fn, name: str):
    def f(b: Base, rng, k) -> Pair:
        p = op_fn(b, rng, k)
        p.op, p.from_dir = name, b.dir
        p.desc += " (timed reference v1t; timing constants unchanged)"
        return p
    return f


op_T_RENAME = _structural_on_timed(op_RENAME, "T_RENAME")
op_T_SPLIT = _structural_on_timed(op_SPLIT, "T_SPLIT")
TIMED_OPS = {n: globals()["op_" + n] for n, _ in TIMED_PLAN}


def gen_timed_domain(domain: str, seed: int, log) -> dict:
    b = Base(domain, "v1t")
    rng = random.Random(f"{seed}:{domain}:timed")
    out_dir = PAIRS / domain
    out_dir.mkdir(parents=True, exist_ok=True)
    _clear_pairs(out_dir, timed=True)
    dis_dir = DISAG_DIR / domain
    _clear_pairs(dis_dir, timed=True)
    seen, results, disagreements = set(), [], []
    for op, n in TIMED_PLAN:
        k = tries = 0
        while k < n and tries < 30:
            tries += 1
            try:
                p = TIMED_OPS[op](b, rng, k)
            except (Skip, IndexError, ValueError) as exc:
                if isinstance(exc, Skip) or tries >= 30:
                    log(f"  skip {op}: {exc}")
                    if isinstance(exc, Skip):
                        break
                continue
            key = p.key()
            if key in seen:
                continue
            seen.add(key)
            pdir = out_dir / f"{p.op}_{k}"
            write_pair(pdir, p, domain)
            truth, dis = ground_truth(pdir, p)
            truth["timed"] = True
            truth["reference"] = "v1t"
            if dis:
                dest = dis_dir / pdir.name
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    shutil.rmtree(dest)
                (pdir / "truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
                shutil.move(str(pdir), str(dest))
                u = json.loads((dest / "upgrade.json").read_text(encoding="utf-8"))
                u["from"] = relpath((pdir / u["from"]).resolve(), dest)
                (dest / "upgrade.json").write_text(json.dumps(u, indent=2), encoding="utf-8")
                disagreements.append({"domain": domain, "pair": pdir.name, "issues": dis, "desc": p.desc})
                log(f"  !! DISAGREEMENT {pdir.name}: {dis}")
            else:
                (pdir / "truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
                results.append((pdir, truth))
                flag = "" if truth["expectation_met"] in (True, None) else f"  [expected {p.expected}]"
                log(f"  {pdir.name:24s} {truth['oracle_class']:12s} {truth['label']:10s} "
                    f"reach'={truth['stats']['reach_new']} prod={truth['stats']['product_size']} "
                    f"t={truth['cli_seconds']:.1f}s{flag}  {p.desc}")
            k += 1
    return {"pairs": results, "disagreements": disagreements}


def main_timed(doms: list[str], seed: int) -> int:
    t0 = time.time()
    summary, all_dis = {}, []
    for d in doms:
        print(f"== {d} (timed)", flush=True)
        r = gen_timed_domain(d, seed, lambda x: print(x, flush=True))
        all_dis += r["disagreements"]
        labs = [t["label"] for _, t in r["pairs"]]
        ops: dict = {}
        for _, t in r["pairs"]:
            o = ops.setdefault(t["operator"], {"pairs": 0, "preserving": 0, "breaking": 0})
            o["pairs"] += 1
            o[t["label"]] += 1
        summary[d] = {"pairs": len(labs), "preserving": labs.count("preserving"), "breaking": labs.count("breaking"),
                      "disagreements": len(r["disagreements"]),
                      "expectation_mismatch": sum(1 for _, t in r["pairs"] if t["expectation_met"] is False),
                      "classes": {c: sum(1 for _, t in r["pairs"] if t["oracle_class"] == c)
                                  for c in ("conformant", "refused", "relaxation", "incomparable")},
                      "engine_classes": {c: sum(1 for _, t in r["pairs"] if t["engine_class"] == c)
                                         for c in ("conformant", "conformant_sampled", "refused", "relaxation",
                                                   "incomparable")},
                      "outcome_lint_refusals": sum(1 for _, t in r["pairs"]
                                                   if t["engine_reason"].startswith("outcome lint")),
                      "operators": ops}
        print(f"   -> {summary[d]['pairs']} pairs, {summary[d]['preserving']} preserving, "
              f"{summary[d]['disagreements']} disagreements", flush=True)
    prev = []
    if DISAG_TIMED_MD.exists():
        for line in DISAG_TIMED_MD.read_text(encoding="utf-8").splitlines():
            if line.startswith("| ") and not line.startswith("| domain") and line.split("|")[1].strip() not in doms:
                prev.append(line)
    rows = prev + [f"| {x['domain']} | {x['pair']} | {'; '.join(x['issues'])} | {x['desc']} |" for x in all_dis]
    DISAG_TIMED_MD.write_text("# Engine vs oracle disagreements on TIMED pairs (excluded from bench/pairs; files under "
                              "bench/disagreements/<d>/T_*)\n\n"
                              f"Generated by scripts/gen_pairs.py --timed (seed {seed}).\n\n"
                              "| domain | pair | issues | upgrade |\n|---|---|---|---|\n" + "\n".join(rows) + "\n"
                              + ("" if rows else "\n(none)\n"), encoding="utf-8")
    sp = ROOT / "pairs" / "_summary.json"
    S = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {"seed": seed, "domains": {}}
    T = S.get("timed", {"seed": seed, "reference": "v1t", "domains": {}})
    T["seed"] = seed
    T["domains"].update(summary)
    S["timed"] = T
    sp.write_text(json.dumps(S, indent=2), encoding="utf-8")
    print(f"timed total {time.time() - t0:.0f}s")
    return 0


# ======================================================================= main
def _clear_pairs(d: Path, timed: bool) -> None:
    """Remove the generated pair directories of one family: timed ones (T_*) or untimed ones (all others)."""
    if not d.exists():
        return
    for x in d.iterdir():
        if x.is_dir() and x.name.startswith(TIMED_PREFIX) == timed:
            shutil.rmtree(x)


def gen_domain(domain: str, seed: int, log) -> dict:
    t_dom = time.time()
    b = Base(domain)
    rng = random.Random(f"{seed}:{domain}")
    out_dir = PAIRS / domain
    _clear_pairs(out_dir, timed=False)          # the timed family (T_*) is kept
    out_dir.mkdir(parents=True, exist_ok=True)
    dis_dir = DISAG_DIR / domain
    _clear_pairs(dis_dir, timed=False)
    seen = set()
    results = []
    disagreements = []

    def emit(p: Pair, k: int):
        pdir = out_dir / f"{p.op}_{k}"
        write_pair(pdir, p, domain)
        truth, dis = ground_truth(pdir, p)
        if dis:
            dest = dis_dir / pdir.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                shutil.rmtree(dest)
            (pdir / "truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
            shutil.move(str(pdir), str(dest))
            # fix the relative 'from' path after the move
            u = json.loads((dest / "upgrade.json").read_text(encoding="utf-8"))
            u["from"] = relpath((pdir / u["from"]).resolve(), dest)
            (dest / "upgrade.json").write_text(json.dumps(u, indent=2), encoding="utf-8")
            disagreements.append({"domain": domain, "pair": pdir.name, "issues": dis, "desc": p.desc})
            log(f"  !! DISAGREEMENT {pdir.name}: {dis}")
            return None
        (pdir / "truth.json").write_text(json.dumps(truth, indent=2), encoding="utf-8")
        results.append((pdir, truth))
        flag = "" if truth["expectation_met"] in (True, None) else f"  [expected {p.expected}]"
        log(f"  {pdir.name:28s} {truth['oracle_class']:12s} {truth['label']:10s} fast={truth['structural_fast_path']['applies']}"
            f" t={truth['cli_seconds']:.1f}s{flag}")
        return truth

    for op, n in PLAN:
        k = 0
        tries = 0
        while k < n and tries < 30:
            tries += 1
            try:
                p = OPS[op](b, rng, k)
            except (Skip, IndexError, ValueError) as exc:
                if tries >= 30 or isinstance(exc, Skip):
                    log(f"  skip {op}: {exc}")
                    if isinstance(exc, Skip):
                        break
                continue
            key = p.key()
            if key in seen:
                continue
            seen.add(key)
            emit(p, k)
            k += 1
    # UNDO of agreeing forward pairs
    fwd = [(d, t) for d, t in results if t["operator"] in UNDO_SOURCES]
    rng.shuffle(fwd)
    fwd.sort(key=lambda x: UNDO_SOURCES.index(x[1]["operator"]) % 3)
    k = 0
    used_ops = set()
    for d, t in fwd:
        if k >= UNDO_N:
            break
        if t["operator"] in used_ops:
            continue
        p = make_undo(domain, d, t, k)
        if p is None:
            continue
        used_ops.add(t["operator"])
        emit(p, k)
        k += 1
    return {"pairs": results, "disagreements": disagreements, "seconds": time.time() - t_dom}


def main(argv: list[str]) -> int:
    seed = 20261027
    doms = []
    it = iter(argv)
    timed = False
    for a in it:
        if a == "--seed":
            seed = int(next(it))
        elif a == "--timed":
            timed = True
        else:
            doms.append(a)
    doms = doms or ALL_DOMAINS
    if timed:
        return main_timed(doms, seed)
    all_dis = []
    summary = {}
    t0 = time.time()
    for d in doms:
        print(f"== {d}", flush=True)
        r = gen_domain(d, seed, lambda s: print(s, flush=True))
        all_dis += r["disagreements"]
        labs = [t["label"] for _, t in r["pairs"]]
        ops: dict = {}
        for _, t in r["pairs"]:
            o = ops.setdefault(t["operator"], {"pairs": 0, "preserving": 0, "breaking": 0})
            o["pairs"] += 1
            o[t["label"]] += 1
        summary[d] = {"pairs": len(labs), "preserving": labs.count("preserving"), "breaking": labs.count("breaking"),
                      "disagreements": len(r["disagreements"]),
                      "expectation_mismatch": sum(1 for _, t in r["pairs"] if t["expectation_met"] is False),
                      "classes": {c: sum(1 for _, t in r["pairs"] if t["oracle_class"] == c)
                                  for c in ("conformant", "refused", "relaxation", "incomparable")},
                      "engine_classes": {c: sum(1 for _, t in r["pairs"] if t["engine_class"] == c)
                                         for c in ("conformant", "conformant_sampled", "refused", "relaxation",
                                                   "incomparable")},
                      "outcome_lint_refusals": sum(1 for _, t in r["pairs"]
                                                   if t["engine_reason"].startswith("outcome lint")),
                      "operators": ops}
        print(f"   -> {summary[d]}  ({r.get('seconds', 0.0):.0f}s)", flush=True)
    # DISAGREEMENTS.md (rewritten for the generated domains; others kept)
    prev = []
    if DISAG_MD.exists():
        for line in DISAG_MD.read_text(encoding="utf-8").splitlines():
            if line.startswith("| ") and not line.startswith("| domain") and line.split("|")[1].strip() not in doms:
                prev.append(line)
    rows = prev + [f"| {x['domain']} | {x['pair']} | {'; '.join(x['issues'])} | {x['desc']} |" for x in all_dis]
    DISAG_MD.write_text("# Engine vs oracle disagreements (excluded from bench/pairs; files under bench/disagreements/)\n\n"
                        f"Generated by scripts/gen_pairs.py (seed {seed}). Each row is a suspected engine bug.\n\n"
                        "| domain | pair | issues | upgrade |\n|---|---|---|---|\n" + "\n".join(rows) + "\n"
                        + ("" if rows else "\n(none)\n"), encoding="utf-8")
    sp = ROOT / "pairs" / "_summary.json"
    prev_sum = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    new_sum = {"seed": seed, "domains": summary}
    if "timed" in prev_sum:                       # timed family (gen_pairs.py --timed) is kept
        new_sum["timed"] = prev_sum["timed"]
    sp.write_text(json.dumps(new_sum, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    print(f"total {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
