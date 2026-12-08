"""Refinement check G' <=_eta G (obligation O3) and an independent brute-force oracle.

G' <=_eta G  iff  for all w' in R(G'): eta(w') in R(G)   and   for all w' in L(G'): eta(w') in L(G),
where eta : E' -> E + {tau} is applied letter-wise and tau letters are erased.

Decision procedure: joint BFS over pairs (M', M) of reachable markings.  G' moves on every enabled
e'; if eta(e') = tau then M stays, otherwise eta(e') must be enabled in M and G moves too; every
reached pair must satisfy accepting(M') => accepting(M).  Because G is deterministic at the event
level this simulation check coincides with projected language inclusion.  BFS order yields a
shortest counterexample run of G'.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Mapping as TMapping

from .dcr import TICK, DCRError, Graph, Marking, marking_from_json, marking_to_json

Eta = TMapping[str, "str | None"]


def normalize_eta(gp: Graph, g: Graph, eta: TMapping[str, str | None] | None = None) -> dict[str, str | None]:
    """Complete eta: explicit entries win; default identity on shared names, tau on fresh events."""
    out: dict[str, str | None] = {}
    eta = dict(eta or {})
    for k in eta:
        if k not in gp.index:
            raise DCRError(f"eta: unknown source event {k!r}")
    for e in gp.events:
        if e in eta:
            v = eta[e]
            v = None if v in (None, "tau", "") else v
        else:
            v = e if e in g.index else None
        if v is not None and v not in g.index:
            raise DCRError(f"eta: {e!r} -> unknown target event {v!r}")
        out[e] = v
    return out


def project(word: list[str], eta: dict[str, str | None]) -> list[str]:
    """eta applied letter-wise, tau letters erased; the time step 'tick' is shared (eta(tick) = tick)."""
    return [e if e == TICK else eta[e] for e in word if e == TICK or eta.get(e) is not None]  # type: ignore[misc]


def invert_eta(gp: Graph, g: Graph, eta: dict[str, str | None]) -> tuple[dict[str, str | None], list[str]]:
    """A correspondence E -> E' + {tau} used for the relaxation check G <= G'.
    Ambiguous (non-injective) cases are resolved by name, else first candidate, with a warning."""
    inv: dict[str, str | None] = {}
    warnings: list[str] = []
    for e in g.events:
        cands = [x for x in gp.events if eta.get(x) == e]
        if not cands:
            inv[e] = None
        elif len(cands) == 1:
            inv[e] = cands[0]
        else:
            pick = e if e in cands else cands[0]
            warnings.append(f"eta not injective on {e!r} ({cands}); relaxation check uses {pick!r}")
            inv[e] = pick
    return inv, warnings


@dataclass
class RefinementResult:
    holds: bool
    counterexample: list[str] | None = None        # shortest run of G' violating refinement
    projected: list[str] | None = None             # eta(counterexample)
    kind: str = ""                                 # "run" | "accept"
    reason: str = ""
    product_size: int = 0
    product_edges: int = 0
    seconds: float = 0.0
    truncated: bool = False
    certificate: dict | None = None                # explored pair set (Section K), if requested

    def to_json(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "certificate"}
        if self.certificate is not None:
            d["certificate_pairs"] = len(self.certificate["pairs"])
        return d


def refines(gp: Graph, g: Graph, eta: TMapping[str, str | None] | None = None,
            limit: int | None = None, certificate: bool = False) -> RefinementResult:
    """Decide G' <=_eta G by joint BFS; returns a shortest counterexample when it fails.
    With ``certificate=True`` a successful (untruncated) check also returns the explored pair set
    as a certificate (see :func:`verify_certificate`)."""
    t0 = time.perf_counter()
    eta_n = normalize_eta(gp, g, eta)
    eta_idx = [(-1 if eta_n[e] is None else g.index[eta_n[e]]) for e in gp.events]  # type: ignore[index]
    timed = gp.timed or g.timed
    if timed:
        eta_idx.append(g.tick_idx)            # the time step is shared: eta(tick) = tick
    start = (gp.m0, g.m0)
    parent: dict[tuple[Marking, Marking], tuple[tuple[Marking, Marking], int] | None] = {start: None}
    q = deque([start])
    edges = 0
    truncated = False

    def path(p: tuple[Marking, Marking]) -> list[str]:
        out: list[str] = []
        cur = parent[p]
        while cur is not None:
            prev, i = cur
            out.append(gp.event_name(i))
            cur = parent[prev]
        return out[::-1]

    def fail(word: list[str], kind: str, reason: str) -> RefinementResult:
        return RefinementResult(False, word, project(word, eta_n), kind, reason, len(parent), edges,
                                time.perf_counter() - t0, truncated)

    if gp.accepting(gp.m0) and not g.accepting(g.m0):
        return fail([], "accept", "initial marking of G' accepting but G's is not")
    n = gp.n
    steps = range(n + 1) if timed else range(n)
    en_p, ex_p = (gp.step_enabled, gp.step_idx) if timed else (gp.enabled_idx, gp.execute_idx)
    en_g, ex_g = (g.step_enabled, g.step_idx) if timed else (g.enabled_idx, g.execute_idx)
    while q:
        pair = q.popleft()
        mp, m = pair
        for i in steps:
            if not en_p(mp, i):
                continue
            edges += 1
            j = eta_idx[i]
            nmp = ex_p(mp, i)
            if j < 0:
                nm = m
            else:
                if not en_g(m, j):
                    w = path(pair) + [gp.event_name(i)]
                    if i == n:
                        return fail(w, "run", f"time step enabled in G' but not in G: deadline expired in G "
                                              f"for {g.overdue(m)}")
                    b = g.blocking(m, g.events[j])
                    return fail(w, "run", f"{gp.events[i]!r} (-> {g.events[j]!r}) enabled in G' but not in G: {b}")
                nm = ex_g(m, j)
            np_ = (nmp, nm)
            if np_ in parent:
                continue
            if limit is not None and len(parent) >= limit:
                truncated = True
                continue
            parent[np_] = (pair, i)
            if gp.accepting(nmp) and not g.accepting(nm):
                w = path(np_)
                return fail(w, "accept", f"G' accepts after {w} but G has pending {g.pending_included(nm)}")
            q.append(np_)
    res = RefinementResult(True, None, None, "", "", len(parent), edges, time.perf_counter() - t0, truncated)
    if certificate and not truncated:
        res.certificate = make_certificate(gp, g, eta_n, parent.keys())
    return res


check = refines   # alias


# --------------------------------------------------------------- certificates (Section K)
CERT_FORMAT = "anchor-refinement-cert/1"


def graph_hash(g: Graph) -> str:
    """SHA-256 of a canonical JSON form of the graph (events in order, sorted relations, initial marking)."""
    d = {"events": list(g.events), "relations": sorted([r.type, r.src, r.dst] for r in g.relations),
         "m0": marking_to_json(g.m0)}
    if g.timed:          # untimed graphs hash exactly as before
        d["timing"] = sorted([r.type, r.src, r.dst, r.delay if r.type == "condition" else r.deadline]
                             for r in g.relations if r.delay or r.deadline is not None)
    return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()


def make_certificate(gp: Graph, g: Graph, eta_n: dict[str, str | None], pairs) -> dict:
    return {"format": CERT_FORMAT,
            "eta": {k: (v if v is not None else "tau") for k, v in eta_n.items()},
            "events_new": list(gp.events), "events_old": list(g.events),
            "graph_new_sha256": graph_hash(gp), "graph_old_sha256": graph_hash(g),
            "pairs": [[marking_to_json(mp), marking_to_json(m)] for mp, m in pairs]}


def _valid_marking(g: Graph, m: Marking) -> bool:
    """Shape check of a certificate marking against its graph (timed markings must be canonical)."""
    if not all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= g.all_mask for x in m[:3]):
        return False
    if not g.timed:
        return len(m) == 3
    return len(m) == 5 and len(m[3]) == g.n and len(m[4]) == g.n and _canonical(g, m)


def _canonical(g: Graph, m: Marking) -> bool:
    try:
        return g.timed_marking(Marking(m[0], m[1], m[2]), dict(zip(g.events, m[3])), dict(zip(g.events, m[4]))) == m
    except DCRError:
        return False


@dataclass
class CertCheck:
    ok: bool
    reason: str = ""
    failing_pair: list | None = None
    pairs: int = 0
    seconds: float = 0.0

    def to_json(self) -> dict:
        return dict(self.__dict__)


def verify_certificate(gp: Graph, g: Graph, cert: dict,
                       eta: TMapping[str, str | None] | None = None) -> CertCheck:
    """One linear pass over P x E' (no exploration): (M0', M0) in P; P closed under the joint step rule
    with enabledness (i); acceptance implication (ii) on every pair.  If ok then G' <=_eta G."""
    t0 = time.perf_counter()

    def bad(reason: str, pair=None) -> CertCheck:
        return CertCheck(False, reason, pair, len(cert.get("pairs", [])), time.perf_counter() - t0)

    if cert.get("format") != CERT_FORMAT:
        return bad(f"unknown certificate format {cert.get('format')!r}")
    if cert.get("events_new") != list(gp.events) or cert.get("events_old") != list(g.events):
        return bad("event lists differ from the graphs")
    for key, gg in (("graph_new_sha256", gp), ("graph_old_sha256", g)):
        if key in cert and cert[key] != graph_hash(gg):
            return bad(f"{key} does not match the given graph")
    try:
        eta_c = normalize_eta(gp, g, cert.get("eta", {}))
    except DCRError as exc:
        return bad(f"bad eta: {exc}")
    if eta is not None and normalize_eta(gp, g, eta) != eta_c:
        return bad("certificate eta differs from the requested eta")
    eta_idx = [(-1 if eta_c[e] is None else g.index[eta_c[e]]) for e in gp.events]  # type: ignore[index]
    timed = gp.timed or g.timed
    if timed:
        eta_idx.append(g.tick_idx)
    try:
        P = {(marking_from_json(a), marking_from_json(b)) for a, b in cert.get("pairs", [])}
    except (TypeError, ValueError, IndexError) as exc:
        return bad(f"malformed pair: {exc}")
    if timed:
        for mp, m in P:
            if not (_valid_marking(gp, mp) and _valid_marking(g, m)):
                return bad("malformed pair: marking does not fit the graph (shape / timed canonical form)",
                           [marking_to_json(mp), marking_to_json(m)])
    if (gp.m0, g.m0) not in P:
        return bad("initial pair (M0', M0) missing")
    steps = range(gp.n + 1) if timed else range(gp.n)
    for mp, m in P:
        pair = [marking_to_json(mp), marking_to_json(m)]
        if gp.accepting(mp) and not g.accepting(m):
            return bad("acceptance: accepting(M') but not accepting(M)", pair)
        for i in steps:
            if not gp.step_enabled(mp, i):
                continue
            nmp = gp.step_idx(mp, i)
            j = eta_idx[i]
            if j < 0:
                nxt = (nmp, m)
            else:
                if not g.step_enabled(m, j):
                    return bad(f"enabledness: {gp.event_name(i)!r} enabled in M' but {g.event_name(j)!r} not in M",
                               pair)
                nxt = (nmp, g.step_idx(m, j))
            if nxt not in P:
                return bad(f"closure: successor by {gp.event_name(i)!r} missing", pair)
    return CertCheck(True, "", None, len(P), time.perf_counter() - t0)


def compose_certificates(c1: dict, c2: dict) -> dict:
    """c1 certifies G1 <= G0 (Delta1), c2 certifies G2 <= G1 (Delta2); returns the relational composition
    {(N2, N0) | (N2, N1) in c2, (N1, N0) in c1}, a certificate for G2 <= G0 with eta1 o eta2."""
    if c2.get("events_old") != c1.get("events_new") or             c2.get("graph_old_sha256", "") != c1.get("graph_new_sha256", ""):
        raise ValueError("certificates do not chain (G1 differs)")
    by_n1: dict[tuple, list[tuple]] = {}
    for n1, n0 in c1["pairs"]:
        by_n1.setdefault(_mkey(n1), []).append(_mkey(n0))
    pairs: set[tuple[tuple, tuple]] = set()
    for n2, n1 in c2["pairs"]:
        for n0 in by_n1.get(_mkey(n1), []):
            pairs.add((_mkey(n2), n0))
    e1, e2 = c1["eta"], c2["eta"]
    eta = {e: ("tau" if x == "tau" else e1.get(x, "tau")) for e, x in e2.items()}
    return {"format": CERT_FORMAT, "eta": eta, "events_new": c2["events_new"], "events_old": c1["events_old"],
            "graph_new_sha256": c2.get("graph_new_sha256", ""), "graph_old_sha256": c1.get("graph_old_sha256", ""),
            "pairs": [[marking_to_json(a), marking_to_json(b)] for a, b in sorted(pairs, key=_pair_sort_key)]}


def _mkey(x) -> Marking:
    return marking_from_json(x)


def _pair_sort_key(p):
    """Total order on marking pairs (None = no deadline sorts first); equals tuple order on untimed pairs."""
    def k(m):
        if len(m) > 3:
            return (m[0], m[1], m[2], m[3], tuple(-1 if d is None else d for d in m[4]))
        return tuple(m)
    return (k(p[0]), k(p[1]))


# ----------------------------------------------------------------- oracle
class _SetDCR:
    """Deliberately independent, naive set-based DCR semantics (used only by the oracle)."""

    """Timed graphs: markings carry ``clk`` (frozenset of (event, elapsed) for executed events, elapsed capped
    at the *global* maximal delay as in JLAP 2013 -- deliberately not the engine's per-event cap) and ``dl``
    (frozenset of (event, remaining) for pending events with a deadline).  'tick' is the time step; on an
    untimed graph it is an always-enabled no-op."""

    def __init__(self, g: Graph) -> None:
        self.events = list(g.events)
        self.rel: dict[str, set[tuple[str, str]]] = {t: set() for t in
                                                     ("condition", "response", "include", "exclude", "milestone")}
        self.delay: dict[tuple[str, str], int] = {}
        self.deadline: dict[tuple[str, str], int | None] = {}
        for r in g.relations:
            self.rel[r.type].add((r.src, r.dst))
            if r.type == "condition":
                self.delay[(r.src, r.dst)] = max(self.delay.get((r.src, r.dst), 0), r.delay)
            elif r.type == "response":
                old = self.deadline.get((r.src, r.dst), "absent")
                if old == "absent":
                    self.deadline[(r.src, r.dst)] = r.deadline
                elif old is not None and r.deadline is not None:
                    self.deadline[(r.src, r.dst)] = min(old, r.deadline)
                elif old is None:
                    self.deadline[(r.src, r.dst)] = r.deadline
        self.timed = any(v > 0 for v in self.delay.values()) or any(v is not None for v in self.deadline.values())
        self.maxc = max(self.delay.values(), default=0)
        m0 = g.describe(g.m0)
        self.m0 = (frozenset(m0["executed"]), frozenset(m0["pending"]), frozenset(m0["included"]),
                   frozenset((e, min(k, self.maxc)) for e, k in m0.get("elapsed", {}).items()) | frozenset(
                       (e, 0) for e in m0["executed"] if e not in m0.get("elapsed", {})),
                   frozenset(m0.get("deadlines", {}).items()))
        if not self.timed:
            self.m0 = self.m0[:3] + (frozenset(), frozenset())

    def enabled(self, m, e: str) -> bool:
        if e == TICK:
            return self.tick_enabled(m)
        ex, re, inc, clk, _ = m
        if e not in inc:
            return False
        clock = dict(clk)
        for (c, t) in self.rel["condition"]:
            if t == e and c in inc:
                if c not in ex:
                    return False
                if self.timed and clock.get(c, 0) < self.delay[(c, t)]:
                    return False
        for (c, t) in self.rel["milestone"]:
            if t == e and c in inc and c in re:
                return False
        return True

    def tick_enabled(self, m) -> bool:
        ex, re, inc, clk, dl = m
        return not any(d == 0 and e in re and e in inc for e, d in dl)

    def execute(self, m, e):
        ex, re, inc, clk, dl = m
        if e == TICK:
            if not self.timed:
                return m
            return (ex, re, inc, frozenset((x, min(k + 1, self.maxc)) for x, k in clk),
                    frozenset((x, max(d - 1, 0)) for x, d in dl))
        resp = {t for (s, t) in self.rel["response"] if s == e}
        excl = {t for (s, t) in self.rel["exclude"] if s == e}
        incl = {t for (s, t) in self.rel["include"] if s == e}
        if self.timed:
            clock = dict(clk)
            clock[e] = 0
            dead = {x: d for x, d in dl if x != e}
            for t in resp:
                d = self.deadline[(e, t)]           # earliest deadline wins
                if d is not None and (t not in dead or d < dead[t]):
                    dead[t] = d
            clk, dl = frozenset(clock.items()), frozenset(dead.items())
        return (ex | {e}, (re - {e}) | resp, (inc - excl) | incl, clk, dl)

    @staticmethod
    def accepting(m) -> bool:
        return not (m[1] & m[2])

    def replay(self, word: list[str]):
        m = self.m0
        for e in word:
            if not self.enabled(m, e):
                return None
            m = self.execute(m, e)
        return m


@dataclass
class OracleResult:
    holds: bool
    counterexample: list[str] | None = None
    kind: str = ""
    words_checked: int = 0
    complete: bool = False        # True iff the verdict is definitive (counterexample found, or run space exhausted within the bound)
    bound: int = 0
    extra: dict = field(default_factory=dict)


def language_inclusion_bounded(gp: Graph, g: Graph, eta: TMapping[str, str | None] | None = None,
                               bound: int | None = None, prune: bool = True,
                               max_words: int | None = 2_000_000) -> OracleResult:
    """Brute-force bounded projected language inclusion (independent oracle).

    Enumerates the runs w' of G' level by level up to length ``bound`` (default 2|E'|+2; ``None``
    with ``prune`` means unbounded/exhaustive), and for every run replays eta(w') from scratch in G
    with a separate set-based semantics, checking run inclusion and acceptance inclusion.
    ``prune`` drops a word whose pair (M', delta_G(eta(w'))) was already seen at an earlier level
    (sound: the future of a word depends only on that pair).  Returns a shortest counterexample."""
    eta_n = normalize_eta(gp, g, eta)
    A, B = _SetDCR(gp), _SetDCR(g)
    letters = A.events + ([TICK] if (A.timed or B.timed) else [])     # timed: words contain the shared tick
    if bound is None and not prune:
        bound = 2 * len(gp.events) + 2
    frontier: list[tuple[list[str], tuple]] = [([], A.m0)]
    seen: set = set()
    checked = 0
    depth = 0
    cut = False
    while frontier:
        nxt: list[tuple[list[str], tuple]] = []
        for w, mp in frontier:
            checked += 1
            proj = project(w, eta_n)
            m = B.replay(proj)  # type: ignore[arg-type]
            if m is None:
                return OracleResult(False, w, "run", checked, True, depth)
            if A.accepting(mp) and not B.accepting(m):
                return OracleResult(False, w, "accept", checked, True, depth)
            if prune:
                key = (mp, m)
                if key in seen:
                    continue
                seen.add(key)
            if bound is not None and depth >= bound:
                cut = cut or any(A.enabled(mp, e) for e in letters)
                continue
            for e in letters:
                if A.enabled(mp, e):
                    nxt.append((w + [e], A.execute(mp, e)))
            if max_words is not None and checked + len(nxt) > max_words:
                return OracleResult(True, None, "", checked, False, depth, {"aborted": "max_words"})
        frontier = nxt
        depth += 1
    return OracleResult(True, None, "", checked, not cut, bound if bound is not None else depth - 1)


# ------------------------------------------------- oracle: reference abstraction with results (R22)
# Deliberately independent of anchor.mapping: works on the raw mapping / harness JSON, with its own predicate
# evaluation, so that the engine's alpha_mu over (call, result) pairs can be cross-checked.
def _ref_get(data, path: str):
    if path.startswith("$"):
        path = path[1:].lstrip(".")
    cur = data
    if path == "":
        return True, cur
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return False, None
    return True, cur


def _ref_num(x) -> bool:
    return type(x) in (int, float)


def _ref_eq(x, v) -> bool:
    if _ref_num(x) and _ref_num(v):
        return x == v
    return type(x) is type(v) and x == v


def _ref_atom(op: str, p: dict, present: bool, x) -> bool:
    import re as _re
    if op == "exists":
        return present
    if not present:
        return False
    if op == "in":
        return any(_ref_eq(x, v) for v in p["values"])
    v = p["value"]
    if op == "eq":
        return _ref_eq(x, v)
    if op == "neq":
        return not _ref_eq(x, v)
    if op in ("lt", "le", "gt", "ge"):
        if not ((_ref_num(x) and _ref_num(v)) or (type(x) is str and type(v) is str)):
            return False
        return {"lt": x < v, "le": x <= v, "gt": x > v, "ge": x >= v}[op]
    if op == "prefix":
        return type(x) is str and type(v) is str and x.startswith(v)
    if op == "regex":
        return type(x) is str and _re.fullmatch(v, x) is not None
    return False


def _ref_pred(p, args) -> bool:
    if p is None or p is True:
        return True
    if p is False:
        return False
    op = p["op"]
    if op in ("and", "or", "not"):
        subs = [p["pred"]] if op == "not" else p["preds"]
        vals = [_ref_pred(q, args) for q in subs]
        return (not vals[0]) if op == "not" else (all(vals) if op == "and" else any(vals))
    present, x = _ref_get(args, p["arg"])
    return _ref_atom(op, p, present, x)


def _ref_rpred(p, value, err: bool) -> bool:
    import re as _re
    if p is None or p is True:
        return True
    if p is False:
        return False
    op = p["op"]
    if op in ("and", "or", "not"):
        subs = [p["pred"]] if op == "not" else p["preds"]
        vals = [_ref_rpred(q, value, err) for q in subs]
        return (not vals[0]) if op == "not" else (all(vals) if op == "and" else any(vals))
    if op == "error":
        return err == p.get("value", True)
    if op == "status":
        if not (isinstance(value, dict) and "status" in value):
            return False
        return any(_ref_eq(value["status"], v) for v in p["values"])
    if op == "text":
        txt = value if isinstance(value, str) else json.dumps(value, sort_keys=True, separators=(",", ":"),
                                                              ensure_ascii=False, default=str)
        return _re.search(p["regex"], txt) is not None
    present, x = _ref_get(value, p["path"])
    return _ref_atom(op, p, present, x)


def _ref_principal(principal: str, pattern: str) -> bool:
    import fnmatch as _fn
    if _fn.fnmatchcase(principal, pattern):
        return True
    return "#" not in pattern and "#" in principal and _fn.fnmatchcase(principal.split("#")[0], pattern)


def _ref_target(event: str, principal: str):
    if "{" not in event:
        return event
    base, sep, idx = principal.partition("#")
    if not (sep and idx.isdigit()):
        return "<deny>"
    return event.format(i=int(idx), agent=base)


def reference_alpha(mapping_json: dict, history: list, harness_json: dict | None = None) -> dict:
    """Reference abstraction alpha_mu over a history of (call, result) pairs (oracle; R22).

    ``history``: list of (call, result) with call = {"tool", "args", "principal"} (action JSON of kind call) and
    result = None (no result / no outcome step) or {"result": value, "error": bool}.  Returns {"events": [...],
    "denied": [indices]}: the pre-call event, then the outcome event of the first matching post rule (no match:
    nothing).  Denied calls contribute nothing (not even an outcome)."""
    import fnmatch as _fn
    rules = [r for r in mapping_json.get("rules", []) if r.get("phase", "pre") == "pre"]
    post = mapping_json.get("post_rules", []) or []
    tools = {}
    unknown = "deny"
    if harness_json is not None:
        raw = harness_json.get("tools", [])
        if isinstance(raw, dict):
            raw = [dict(v, name=k) for k, v in raw.items()]
        tools = {t["name"]: t.get("effect", "write") for t in raw}
        unknown = harness_json.get("unknown_tools", "deny")
    events: list[str] = []
    denied: list[int] = []
    for k, (call, res) in enumerate(history):
        tool, args, pr = call["tool"], call.get("args", {}) or {}, call.get("principal", "main") or "main"
        pre = None
        for r in rules:
            if _fn.fnmatchcase(tool, r["tool"]) and _ref_principal(pr, r.get("principal", "*")) \
                    and _ref_pred(r.get("when"), args):
                pre = r["event"]
                break
        if pre is None:
            if tool in tools:
                pre = "tau" if tools[tool] == "none" else "<deny>"
            else:
                pre = "tau" if (harness_json is not None and unknown == "tau") else "<deny>"
        if pre in ("deny", "forbidden"):          # explicit forbidden target (bottom)
            pre = "<deny>"
        if pre != "tau":
            pre = _ref_target(pre, pr)
        if pre == "<deny>":
            denied.append(k)
            continue
        if pre != "tau":
            events.append(pre)
        if res is None:
            continue
        val, err = res.get("result"), bool(res.get("error", False))
        for r in post:
            if _fn.fnmatchcase(tool, r["tool"]) and _ref_principal(pr, r.get("principal", "*")) \
                    and _ref_pred(r.get("when"), args) and _ref_rpred(r.get("result"), val, err):
                o = r["event"]
                if o != "tau":
                    o = _ref_target(o, pr)
                    if o != "<deny>":
                        events.append(o)
                break
    return {"events": events, "denied": denied}


def reference_outcome_lint(g: Graph, pairs: list[tuple]) -> list[tuple]:
    """Oracle for the outcome-enabledness invariant (R23) in set semantics: for every (e, o) in ``pairs`` (e None
    = internal call), o must be enabled after e in every reachable marking where e is enabled (in every
    reachable marking for e None).  Returns the violating pairs (sorted)."""
    A = _SetDCR(g)
    letters = A.events + ([TICK] if A.timed else [])
    seen = {A.m0}
    q = deque([A.m0])
    while q:
        m = q.popleft()
        for e in letters:
            if A.enabled(m, e):
                n = A.execute(m, e)
                if n not in seen:
                    seen.add(n)
                    q.append(n)
    bad = set()
    for e, o in pairs:
        if o not in A.events:
            bad.add((e, o))
            continue
        if e is not None and e not in A.events:
            continue
        for m in seen:
            if e is not None:
                if not A.enabled(m, e):
                    continue
                m1 = A.execute(m, e)
            else:
                m1 = m
            if not A.enabled(m1, o):
                bad.add((e, o))
                break
    return sorted(bad, key=str)
