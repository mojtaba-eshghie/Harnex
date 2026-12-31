"""Session migration (RQ2 of the full paper), exhaustive version: for every cut and every migrating strategy, decide by exhaustive exploration whether
ANY continuation admitted by the migrated monitor is a violation (potential violation), and whether ANY
continuation admitted by the reference monitor is denied by the migrated one (potential spurious restriction).

Same upgrades, sessions, seeds, cuts, observation times, strategy implementations and judgement as
rq3_migration.py (whose functions are imported and whose cut loop is reproduced step by step, so that the
observed-violation metric is recomputed per cut as well).  Untimed upgrades only.  The history category of a cut,
its two reference histories and the definition of a violation are those of cut_eval.py.

Definitions (as implemented):
  G (old graph), G' (new graph), eta: E' -> E + {tau} (normalize_eta), M_S = the strategy's marking in G'.
  M_G = the marking of G after the session's real old history alpha_mu(w) (the old monitor's state at the cut).
  u = alpha_mu'(rho(w)), defined when the whole history translates; M_ref = delta_G'(M0', u) when u is a run of G'.
  A continuation v = e1..en (events of G') is ADMITTED by the migrated monitor iff e_i is enabled in
  delta_G'(M_S, e1..e_{i-1}) for every i (graph-level adversary, variant ALL); variant HARNESS additionally
  requires every e_i to be an event that some mapping rule (pre or post) of the new bundle whose tool pattern
  matches a tool of the new harness can produce, or an `external` event (= E' minus harnex.mapping.
  unrealizable_events(mu', H', G')).  A STOP after v is allowed iff delta_G'(M_S, v) is accepting.
  POTENTIAL VIOLATION: there is an admitted v that is a violation in the sense of cut_eval.judge:
    old side  eta(v) is not a run of G from M_G, or a stop is allowed after v and the marking of G is not accepting;
    new side  (history translates) u is not a run of G' -- then every v, the empty one included, violates: these
              cuts are potential violations of length 0, reported separately (history_not_run) -- or v is not a
              run of G' from M_ref, or a stop is allowed after v and the marking reached from M_ref is not accepting.
  At a cut whose history does not translate (categories untranslatable, denied) only the old side is explored
  (new_side_unjudged).
  POTENTIAL SPURIOUS RESTRICTION (only for cuts whose history is replayable: it translates and u in R(G')): there
  is a v admitted from both M_S and M_ref (same variant) such that either some event is enabled in delta(M_ref, v)
  but not in delta(M_S, v), or delta(M_ref, v) is accepting and delta(M_S, v) is not (stop denied).
  Witness length: number of events in the continuation including the offending event (violation: the last,
  admitted event that breaks a run condition; spurious: the denied event); a complete-case violation / denied stop
  after v has length |v|.  Shortest witnesses come from breadth-first search over the synchronous product
  (M_S, M_ref, M_G) (violations; (M_S, M_S, M_G) when the new side is not judged) and (M_S, M_ref) (spurious), with
  DCR semantics from harnex.dcr (enabled_mask, execute_idx, accepting), memoised per upgrade on the start triple /
  pair.

Counters are kept per upgrade, strategy and history category (rq3_exhaustive_categories.csv);
rq3_exhaustive_pairs.csv holds the sums over the categories.  legacy_* counters recompute the flags of the
earlier version of this script (cut_eval.legacy_flags) so that its counts can be located in the categories.

Result files (in --out): rq3_exhaustive_pairs.csv, rq3_exhaustive_categories.csv, rq3_exhaustive_lengths.csv
(upgrade x strategy x kind x shortest-witness length -> cuts), rq3_exhaustive_run.json (run statistics),
witnesses.json.  The summary (json, md) and the LaTeX table are rendered from these files alone (render()).

Usage: py -3.11 rq3_exhaustive.py --out DIR [--workers N] [--only PID-substring] [--report-only] [--render-only]
  --report-only  collect the part files again and render; --render-only  render from the CSV files alone
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
import time
from collections import Counter, deque
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
_ROOT = HERE.parents[1]
for _p in (str(HERE), str(_ROOT / "src")):
    if _p in sys.path:
        sys.path.remove(_p)
    sys.path.insert(0, _p)

import common as C  # noqa: E402
import cut_eval as CE  # noqa: E402
import rq3_migration as R3  # noqa: E402
from harnex.enforcer import Enforcer, Session, migrate  # noqa: E402
from harnex.mapping import unrealizable_events  # noqa: E402
from harnex.refine import normalize_eta  # noqa: E402
from harnex.upgrade import check_upgrade, load_upgrade  # noqa: E402

STRATS = R3.STRATS                    # S0 S1 S2 S3 S4
NODE_LIMIT = 3_000_000                # per single BFS; hitting it marks the answer inconclusive
LEN_BUCKETS = [0, 1, 2, 3, 5, 10]
MAX_WIT = 3                           # stored witnesses per pair x strategy x kind


def _acc(m) -> bool:
    return (m[1] & m[2]) == 0


class Explorer:
    """Exhaustive search on one upgrade (G, G', eta) and one alphabet mask over E'."""

    def __init__(self, gp, g, eta_idx: list[int], amask: int) -> None:
        self.gp, self.g, self.eta_idx, self.amask = gp, g, eta_idx, amask
        self.neg_v: set = set()
        self.memo_v: dict = {}
        self.neg_s: set = set()
        self.memo_s: dict = {}
        self.bfs_v = self.bfs_s = self.nodes_v = self.nodes_s = 0
        self.inconclusive = 0
        self._en: dict = {}

    def en(self, m) -> int:
        x = self._en.get(m)
        if x is None:
            x = self.gp.enabled_mask(m)
            if len(self._en) < 2_000_000:
                self._en[m] = x
        return x

    @staticmethod
    def _path(parent, node) -> list[int]:
        out = []
        cur = parent[node]
        while cur is not None:
            prev, i = cur
            out.append(i)
            cur = parent[prev]
        return out[::-1]

    def violation(self, ms, mr, mg):
        """(found, length, witness event indices, condition) or (None, ...) when inconclusive."""
        key = (ms, mr, mg)
        r = self.memo_v.get(key)
        if r is not None:
            return r
        if key in self.neg_v:
            return (False, None, None, "")
        if _acc(ms) and not _acc(mr):
            r = (True, 0, [], "u.v not in L(G')")
        elif _acc(ms) and not _acc(mg):
            r = (True, 0, [], "alpha(w).eta(v) not in L(G)")
        else:
            self.bfs_v += 1
            gp, g, eta_idx, amask, neg = self.gp, self.g, self.eta_idx, self.amask, self.neg_v
            parent = {key: None}
            q = deque([(key, 0)])
            r = None
            while q and r is None:
                node, d = q.popleft()
                a, b, c = node
                ens = self.en(a) & amask
                bad = ens & ~self.en(b)
                if bad:
                    i = (bad & -bad).bit_length() - 1
                    r = (True, d + 1, self._path(parent, node) + [i], "u.v not in R(G')")
                    break
                x = ens
                while x:
                    lb = x & -x
                    x ^= lb
                    i = lb.bit_length() - 1
                    j = eta_idx[i]
                    if j >= 0:
                        if not g.enabled_idx(c, j):
                            r = (True, d + 1, self._path(parent, node) + [i], "alpha(w).eta(v) not in R(G)")
                            break
                        nc = g.execute_idx(c, j)
                    else:
                        nc = c
                    nk = (gp.execute_idx(a, i), gp.execute_idx(b, i), nc)
                    if nk in parent or nk in neg:
                        continue
                    parent[nk] = (node, i)
                    if _acc(nk[0]) and (not _acc(nk[1]) or not _acc(nk[2])):
                        r = (True, d + 1, self._path(parent, nk),
                             "u.v not in L(G')" if not _acc(nk[1]) else "alpha(w).eta(v) not in L(G)")
                        break
                    if len(parent) >= NODE_LIMIT:
                        r = (None, None, None, "node limit")
                        self.inconclusive += 1
                        break
                    q.append((nk, d + 1))
            self.nodes_v += len(parent)
            if r is None:
                neg.update(parent)
                r = (False, None, None, "")
        self.memo_v[key] = r
        return r

    def spurious(self, ms, mr):
        key = (ms, mr)
        r = self.memo_s.get(key)
        if r is not None:
            return r
        if key in self.neg_s:
            return (False, None, None, "")
        if _acc(mr) and not _acc(ms):
            r = (True, 0, [], "stop denied")
        else:
            self.bfs_s += 1
            gp, amask, neg = self.gp, self.amask, self.neg_s
            parent = {key: None}
            q = deque([(key, 0)])
            r = None
            while q and r is None:
                node, d = q.popleft()
                a, b = node
                ens = self.en(a) & amask
                enr = self.en(b) & amask
                bad = enr & ~ens
                if bad:
                    i = (bad & -bad).bit_length() - 1
                    r = (True, d + 1, self._path(parent, node) + [i], "event denied")
                    break
                x = ens & enr
                while x:
                    lb = x & -x
                    x ^= lb
                    i = lb.bit_length() - 1
                    nk = (gp.execute_idx(a, i), gp.execute_idx(b, i))
                    if nk in parent or nk in neg:
                        continue
                    parent[nk] = (node, i)
                    if _acc(nk[1]) and not _acc(nk[0]):
                        r = (True, d + 1, self._path(parent, nk), "stop denied")
                        break
                    if len(parent) >= NODE_LIMIT:
                        r = (None, None, None, "node limit")
                        self.inconclusive += 1
                        break
                    q.append((nk, d + 1))
            self.nodes_s += len(parent)
            if r is None:
                neg.update(parent)
                r = (False, None, None, "")
        self.memo_s[key] = r
        return r


# ------------------------------------------------------------------ per pair
CNT = ["cuts", "migrated", "quarantined", "replayable_migrated", "silent", "new_side_unjudged", "history_not_run",
       "old_history_not_run",
       "legacy_silent", "legacy_silent_trivial", "legacy_silent_analysed",
       "legacy_migrated", "legacy_obs", "legacy_pv_all", "legacy_pv_h", "legacy_pv_all_repl", "legacy_pv_h_repl",
       "obs_own", "obs_rand", "obs", "obs_old_side", "obs_new_side",
       "pv_all", "pv_all_repl", "pv_all_notrepl", "pv_all_silent", "pv_all_legacy_silent", "pv_all_old_side",
       "pv_h", "pv_h_repl", "pv_h_notrepl", "pv_h_silent",
       "sr_all", "sr_h", "sb_depth0", "sb_depth0_not_sr",
       "obs_not_pv_all", "obs_not_pv_all_forced", "obs_not_pv_all_forced_outcome", "obs_not_pv_all_bug",
       "obs_not_pv_h", "obs_not_pv_h_forced", "obs_not_pv_h_unrealisable_event", "obs_not_pv_h_bug",
       "obs_repl", "obs_silent", "inconclusive"]
LENKINDS = ["pv_all_repl", "pv_h_repl", "pv_all", "sr_all", "sr_h"]
CATS = CE.CATS


def _describe(gp, m) -> dict:
    return {"executed": gp.names(m.ex if hasattr(m, "ex") else m[0]),
            "pending_included": gp.names(m[1] & m[2]),
            "pending_excluded": gp.names(m[1] & ~m[2]),
            "excluded": gp.names(gp.all_mask & ~m[2]),
            "enabled": gp.names(gp.enabled_mask(m))}


def _explain_violation(gp, g, old_mapping, eta, ref: CE.CutRef, ms, wit_names) -> dict:
    """Why the witness violates: replay v on G' from the reference marking and eta(v) on G from the old monitor's
    marking, and report where and why each fails."""
    out: dict = {"history_translated": ref.translated, "u_in_R(G')": ref.u_run}
    if ref.u_run:
        r1 = gp.replay(wit_names, start=ref.mref)
        out["u.v_in_R(G')"] = r1.ok
        if not r1.ok:
            e = wit_names[r1.failed_at]
            out["G'_fails_at_event"] = e
            out["G'_blocking_in_reference"] = gp.blocking(gp.replay(wit_names[:r1.failed_at], start=ref.mref).marking, e)
        else:
            out["reference_end_pending"] = gp.pending_included(r1.marking)
    pw = CE.old_side_word(g, gp, old_mapping, eta, wit_names)
    r2 = g.replay(pw, start=ref.mg)
    out["eta(v)"] = pw
    out["alpha(w).eta(v)_in_R(G)"] = r2.ok
    if not r2.ok:
        e = pw[r2.failed_at]
        out["G_fails_at_event"] = e
        out["G_blocking"] = g.blocking(g.replay(pw[:r2.failed_at], start=ref.mg).marking, e)
    else:
        out["G_end_pending"] = g.pending_included(r2.marking)
    mse = gp.replay(wit_names, start=ms)
    out["strategy_marking_after_v_accepting(stop allowed)"] = bool(mse.ok and gp.accepting(mse.marking))
    out["strategy_admits_v"] = mse.ok
    return out


def task(pid: str, domain: str, old_dir: str, new_dir: str, upath: str) -> dict:
    t0 = time.time()
    p_old, p_new = C.bundle(old_dir), C.bundle(new_dir)
    up = load_upgrade(upath)
    g, gp = p_old.graph, p_new.graph
    eta = normalize_eta(gp, g, up.eta)
    engine_cls = check_upgrade(p_old, p_new, up).classification
    cls = "conformant" if engine_cls == "conformant_sampled" else engine_cls
    base = {"pair": pid, "domain": domain, "classification": cls, "engine_class": engine_cls,
            "population": "A" if cls == "conformant" else "B", "real": "/real:" in pid}
    if g.timed or gp.timed:
        return {"meta": dict(base, timed=True), "rows": [], "cat_rows": [], "witnesses": [], "lens": {}}
    eta_idx = [(-1 if eta[e] is None else g.index[eta[e]]) for e in gp.events]
    unreal = set(unrealizable_events(p_new.mapping, p_new.harness, gp))
    hmask = gp.mask([e for e in gp.events if e not in unreal])
    ex_all = Explorer(gp, g, eta_idx, gp.all_mask)
    ex_h = Explorer(gp, g, eta_idx, hmask)
    sessions, src = R3.sessions_for(domain, Path(old_dir))
    identical = C.bundle_hash(Path(old_dir)) == C.bundle_hash(Path(new_dir)) and not up.rho.rules \
        and not up.rho.agent_renames
    clk = R3.LogicalClock()
    enf1 = Enforcer(g, p_old.mapping, p_old.harness, clock=clk)
    enf2 = Enforcer(gp, p_new.mapping, p_new.harness)
    cat2 = C.catalog(new_dir)
    agg = {s: {} for s in STRATS}                       # strategy -> history category -> counters
    lens = {s: {k: Counter() for k in LENKINDS} for s in STRATS}
    wits: list[dict] = []
    nwit = Counter()
    evals = 0
    trip_seen: set = set()
    for si, (w, wres) in enumerate(sessions):
        sid = f"m{si}"
        enf1.put_session(Session(sid, g.m0, spec=g.name))
        for k in range(1, len(w) + 1):
            clk.t = float(k)
            d, _ = C.feed(enf1, sid, w[k - 1], wres[k - 1])
            assert d.allow, "session must be accepted by v1"
            snap = enf1.session(sid).copy()
            now = clk.t
            tr_own, own_res = up.rho.translate_results(w[k:], wres[k:], None)
            own = tr_own.actions
            res = {st: migrate(snap, g, p_old.mapping, p_old.harness, gp, p_new.mapping, p_new.harness, up.rho,
                               up.eta, st, now=now) for st in R3.ENGINE_STRATS}
            res["S4"] = R3.s4(res["S2"], identical, snap)
            ref = CE.cut_ref(g, gp, res["S2"], res["S3"])
            legacy_silent, legacy_trivial = CE.legacy_flags(g, gp, eta, ref)
            repl = ref.u_run
            u, mref, mg = ref.u, ref.mref, ref.mg
            trivial = ref.translated and not ref.u_run          # every continuation violates on the new side
            ref_live = C.accepting_reachable(gp, ref.mref) if ref.u_run else None
            lref = CE.legacy_ref(g, gp, eta, ref, ref_live)

            def legacy_pv(c, ms, lobs: bool) -> None:
                """The potential violation of the earlier version of this script on the same cut."""
                c["legacy_migrated"] += 1
                c["legacy_obs"] += int(lobs)
                if lref.trivial:
                    la = lh = True
                else:
                    la = bool(ex_all.violation(ms, lref.mref, lref.mg)[0])
                    lh = bool(ex_h.violation(ms, lref.mref, lref.mg)[0])
                c["legacy_pv_all"] += int(la)
                c["legacy_pv_h"] += int(lh)
                if repl:
                    c["legacy_pv_all_repl"] += int(la)
                    c["legacy_pv_h_repl"] += int(lh)

            if ref.cat != CE.FINE and lref.s2_migrates:
                # the earlier S2 migrated this cut to delta(M0', u)
                lo = R3.run_cont(enf2, ref.mref, own, own_res)
                if lo.denied:
                    lv, lc = R3.run_cont(enf2, ref.mref, own[:lo.denied[0]], own_res[:lo.denied[0]]).allowed_events, False
                else:
                    lv, lc = lo.allowed_events, lo.accepting
                lr = R3.rand_cont(enf2, cat2, ref.mref, random.Random(C.stable_seed("rq3r", pid, si, k, "S2")), new_dir)
                legacy_pv(agg["S2"].setdefault(ref.cat, Counter()), ref.mref,
                          CE.legacy_violation(g, gp, eta, lref, lv, lc)
                          or CE.legacy_violation(g, gp, eta, lref, lr.allowed_events, lr.accepting))
            for st, r in res.items():
                c = agg[st].setdefault(ref.cat, Counter())
                c["cuts"] += 1
                c["old_history_not_run"] += int(not ref.old_strict)
                if r.status != "migrated":
                    c["quarantined"] += 1
                    continue
                c["migrated"] += 1
                silent = st != "S2" and ref.cat != CE.FINE
                c["silent"] += int(silent)
                c["new_side_unjudged"] += int(not ref.translated)
                c["history_not_run"] += int(trivial)
                if legacy_silent:
                    c["legacy_silent"] += 1
                    c["legacy_silent_trivial" if legacy_trivial else "legacy_silent_analysed"] += 1
                # ---- observed (the metric of rq3_migration.py, reproduced step by step)
                ro = R3.run_cont(enf2, r.marking, own, own_res)
                if not ro.denied:
                    v_own, complete_own = ro.allowed_events, ro.accepting
                else:
                    rp = R3.run_cont(enf2, r.marking, own[:ro.denied[0]], own_res[:ro.denied[0]])
                    v_own, complete_own = rp.allowed_events, False
                d_own = CE.judge(ref, g, gp, p_old.mapping, eta, v_own, complete_own)
                rng = random.Random(C.stable_seed("rq3r", pid, si, k, st))
                rr = R3.rand_cont(enf2, cat2, r.marking, rng, new_dir)
                d_rand = CE.judge(ref, g, gp, p_old.mapping, eta, rr.allowed_events, rr.accepting)
                viol, viol_r = d_own.viol, d_rand.viol
                legacy_pv(c, r.marking, CE.legacy_violation(g, gp, eta, lref, v_own, complete_own)
                          or CE.legacy_violation(g, gp, eta, lref, rr.allowed_events, rr.accepting))
                c["obs_own"] += int(viol)
                c["obs_rand"] += int(viol_r)
                obs = viol or viol_r
                c["obs"] += int(obs)
                c["obs_old_side"] += int(d_own.old or d_rand.old)
                c["obs_new_side"] += int(d_own.new or d_rand.new)
                c["obs_silent"] += int(obs and silent)
                # ---- exhaustive
                if repl:
                    c["replayable_migrated"] += 1
                    c["obs_repl"] += int(obs)
                evals += 1
                ms = r.marking
                if trivial:
                    rv_all = rv_h = (True, 0, [], "u not in R(G')")
                else:
                    mr = mref if ref.translated else ms          # history not translated: old side only
                    trip_seen.add((ms, mr, mg))
                    rv_all = ex_all.violation(ms, mr, mg)
                    rv_h = ex_h.violation(ms, mr, mg)
                if rv_all[0] is None or rv_h[0] is None:
                    c["inconclusive"] += 1
                pv_all, pv_h = bool(rv_all[0]), bool(rv_h[0])
                c["pv_all"] += int(pv_all)
                c["pv_h"] += int(pv_h)
                c["pv_all_silent"] += int(pv_all and silent)
                c["pv_h_silent"] += int(pv_h and silent)
                c["pv_all_legacy_silent"] += int(pv_all and legacy_silent)
                c["pv_all_old_side"] += int(pv_all and "(G)" in rv_all[3])
                if pv_all:
                    lens[st]["pv_all"][rv_all[1]] += 1
                if repl:
                    c["pv_all_repl"] += int(pv_all)
                    c["pv_h_repl"] += int(pv_h)
                    if pv_all:
                        lens[st]["pv_all_repl"][rv_all[1]] += 1
                    if pv_h:
                        lens[st]["pv_h_repl"][rv_h[1]] += 1
                else:
                    c["pv_all_notrepl"] += int(pv_all)
                    c["pv_h_notrepl"] += int(pv_h)
                # ---- observed subset of potential?
                if obs:
                    vobs = v_own if viol else rr.allowed_events
                    rstrict = gp.replay(vobs, start=ms)
                    strict = rstrict.ok
                    inh = all(e not in unreal for e in vobs)
                    if not pv_all:
                        c["obs_not_pv_all"] += 1
                        c["obs_not_pv_all_forced" if not strict else "obs_not_pv_all_bug"] += 1
                        if not strict and p_new.mapping.is_outcome_event(vobs[rstrict.failed_at]):
                            c["obs_not_pv_all_forced_outcome"] += 1
                    if not pv_h:
                        c["obs_not_pv_h"] += 1
                        if not strict:
                            c["obs_not_pv_h_forced"] += 1
                        elif not inh:
                            c["obs_not_pv_h_unrealisable_event"] += 1
                        else:
                            c["obs_not_pv_h_bug"] += 1
                    if not pv_all and len([x for x in wits if x["kind"] == "obs_not_pv"]) < 30:
                        wits.append({"kind": "obs_not_pv", "pair": pid, "strategy": st, "session_index": si,
                                     "cut": k, "category": ref.cat, "u": u, "alpha_old": ref.old_word,
                                     "observed_continuation": vobs,
                                     "from": "own" if viol else "random", "strict_admissible": strict,
                                     "strategy_marking": _describe(gp, ms)})
                # ---- spurious restriction (replayable histories only)
                rs_all = rs_h = (False, None, None, "")
                if repl:
                    rs_all = ex_all.spurious(ms, mref)
                    rs_h = ex_h.spurious(ms, mref)
                    if rs_all[0] is None or rs_h[0] is None:
                        c["inconclusive"] += 1
                    if rs_all[0]:
                        c["sr_all"] += 1
                        lens[st]["sr_all"][rs_all[1]] += 1
                    if rs_h[0]:
                        c["sr_h"] += 1
                        lens[st]["sr_h"][rs_h[1]] += 1
                    if r.spurious_blocks:
                        c["sb_depth0"] += 1
                        if not (rs_all[0] and rs_all[1] <= 1):   # a length-0 denied stop is shorter
                            c["sb_depth0_not_sr"] += 1
                # ---- witnesses
                for kind, rv, ok in (("pv_all_repl", rv_all, repl and pv_all),
                                     ("pv_all_history_not_run", rv_all, pv_all and trivial),
                                     ("pv_all_untranslated", rv_all, (not ref.translated) and pv_all),
                                     ("sr_all", rs_all, repl and bool(rs_all[0]))):
                    if not ok:
                        continue
                    s2a = st == "S2" and cls == "conformant"
                    if nwit[(st, kind)] >= MAX_WIT and not s2a:
                        continue
                    nwit[(st, kind)] += 1
                    names = [gp.events[i] for i in rv[2]]
                    wd = {"kind": kind, "pair": pid, "domain": domain, "population": base["population"],
                          "strategy": st, "session_index": si, "cut": k, "session_len": len(w),
                          "category": ref.cat,
                          "old_history_tools": [getattr(a, "tool", str(a)) for a in w[:k]],
                          "alpha_old": ref.old_word, "u": u if ref.translated else None,
                          "witness": names, "length": rv[1], "condition": rv[3],
                          "strategy_marking": _describe(gp, ms),
                          "reference_marking": _describe(gp, mref) if mref is not None else None,
                          "migrate_reason": r.reason, "s2_reason": res["S2"].reason, "skipped": r.skipped,
                          "observed_violation_at_cut": obs, "S2_on_A": s2a}
                    if kind.startswith("pv"):
                        wd["explain"] = _explain_violation(gp, g, p_old.mapping, eta, ref, ms, names)
                    else:
                        msv = gp.replay(names[:-1] if rv[3] == "event denied" else names, start=ms)
                        mrv = gp.replay(names[:-1] if rv[3] == "event denied" else names, start=mref)
                        wd["explain"] = {"denied_event_blocking_in_strategy": gp.blocking(msv.marking, names[-1])
                                         if rv[3] == "event denied" else None,
                                         "strategy_pending_after_v": gp.pending_included(msv.marking),
                                         "reference_pending_after_v": gp.pending_included(mrv.marking)}
                    wits.append(wd)
        enf1._sessions.pop(sid, None)
        enf1._locks.pop(sid, None)
    rows, cat_rows = R3.rows_of(agg, dict(base, sessions=len(sessions), session_source=src, timed=False), CNT, STRATS)
    for row in rows:
        for kind in LENKINDS:
            L = lens[row["strategy"]][kind]
            row[f"{kind}_maxlen"] = max(L) if L else ""
    meta = dict(base, timed=False, events_new=gp.n, events_old=g.n, unrealisable=sorted(unreal),
                evaluations=evals, distinct_triples=len(trip_seen),
                bfs_v_all=ex_all.bfs_v, bfs_s_all=ex_all.bfs_s, nodes_v_all=ex_all.nodes_v,
                nodes_s_all=ex_all.nodes_s, bfs_v_h=ex_h.bfs_v, nodes_v_h=ex_h.nodes_v,
                inconclusive_bfs=ex_all.inconclusive + ex_h.inconclusive, seconds=time.time() - t0)
    return {"meta": meta, "rows": rows, "cat_rows": cat_rows, "witnesses": wits,
            "lens": {st: {k: {str(n): v for n, v in lens[st][k].items()} for k in LENKINDS} for st in STRATS}}


# ------------------------------------------------------------------ report
def _bucket_line(L: Counter) -> dict:
    tot = sum(L.values())
    d = {f"<={b}": sum(v for n, v in L.items() if n <= b) for b in LEN_BUCKETS}
    d["max"] = max(L) if L else None
    d["n"] = tot
    return d


FIELDS = ["pair", "domain", "population", "classification", "engine_class", "real", "strategy", "sessions",
          "session_source"]


def report(out: Path, wall: float | None) -> None:
    """Collect the part files into the result files, then render the summary and the table from them."""
    parts = sorted((out / "parts").glob("*.json"))
    rows, cat_rows, metas, wits, len_rows = [], [], [], [], []
    for f in parts:
        d = json.loads(f.read_text(encoding="utf-8"))
        rows += d["rows"]
        cat_rows += d.get("cat_rows", [])
        metas.append(d["meta"])
        wits += d["witnesses"]
        for st, kinds in d["lens"].items():
            for kind, hist in kinds.items():
                for n, v in sorted(hist.items(), key=lambda z: int(z[0])):
                    len_rows.append({"pair": d["meta"]["pair"], "population": d["meta"]["population"],
                                     "real": d["meta"]["real"], "strategy": st, "kind": kind, "length": int(n),
                                     "cuts": v})
    fields = FIELDS + CNT + [f"{k}_maxlen" for k in LENKINDS]
    with open(out / "rq3_exhaustive_pairs.csv", "w", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        wr.writeheader()
        for r in rows:
            wr.writerow(r)
    cfields = FIELDS[:7] + ["category"] + FIELDS[7:] + CNT
    with open(out / "rq3_exhaustive_categories.csv", "w", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=cfields, extrasaction="ignore")
        wr.writeheader()
        for r in cat_rows:
            wr.writerow(r)
    with open(out / "rq3_exhaustive_lengths.csv", "w", newline="", encoding="utf-8") as fh:
        wr = csv.DictWriter(fh, fieldnames=["pair", "population", "real", "strategy", "kind", "length", "cuts"])
        wr.writeheader()
        for r in len_rows:
            wr.writerow(r)
    (out / "witnesses.json").write_text(json.dumps(wits, indent=1), encoding="utf-8")
    C.write_json(out / "rq3_exhaustive_run.json", {
        "pairs": len(metas), "timed_skipped": [m["pair"] for m in metas if m.get("timed")], "wall_seconds": wall,
        "cpu_seconds_sum": sum(m.get("seconds", 0) for m in metas),
        "evaluations": sum(m.get("evaluations", 0) for m in metas),
        "distinct_triples_sum": sum(m.get("distinct_triples", 0) for m in metas)})
    render(out)


def render(out: Path) -> None:
    """Summary (json, md) and LaTeX table from the CSV files and rq3_exhaustive_run.json alone."""
    rows = C.read_csv(out / "rq3_exhaustive_pairs.csv")
    cat_rows = C.read_csv(out / "rq3_exhaustive_categories.csv")
    len_rows = C.read_csv(out / "rq3_exhaustive_lengths.csv")
    run = json.loads((out / "rq3_exhaustive_run.json").read_text(encoding="utf-8"))
    for r in rows + cat_rows + len_rows:
        r["real"] = str(r["real"]) == "True"
    pair_meta = {r["pair"]: r for r in rows}
    groups = {"A (preserving)": lambda m: m["population"] == "A",
              "B (breaking)": lambda m: m["population"] == "B"}
    for p, m in pair_meta.items():
        if m["real"]:
            groups[f"real {p} ({m['population']})"] = (lambda q: (lambda x: x["pair"] == q))(p)
    summ = {}
    for gname, pred in groups.items():
        sel = {p for p, m in pair_meta.items() if pred(m)}
        summ[gname] = {"pairs": len(sel), "by_strategy": {}}
        for st in STRATS:
            c = Counter()
            for r in rows:
                if r["pair"] in sel and r["strategy"] == st:
                    for k in CNT:
                        c[k] += int(r.get(k) or 0)
            bycat = {}
            for r in cat_rows:
                if r["pair"] in sel and r["strategy"] == st:
                    cc = bycat.setdefault(r["category"], Counter())
                    for k in CNT:
                        cc[k] += int(r.get(k) or 0)
            L = {k: Counter() for k in LENKINDS}
            for r in len_rows:
                if r["pair"] in sel and r["strategy"] == st:
                    L[r["kind"]][int(r["length"])] += int(r["cuts"])
            summ[gname]["by_strategy"][st] = {"counts": dict(c), "lengths": {k: _bucket_line(L[k]) for k in LENKINDS},
                                              "by_category": {k: dict(v) for k, v in bycat.items()}}
    timed = run.get("timed_skipped", [])
    tot_eval, tot_trip, secs, wall = run["evaluations"], run["distinct_triples_sum"], run["cpu_seconds_sum"], \
        run.get("wall_seconds")
    n_pairs = run["pairs"]
    C.write_json(out / "rq3_exhaustive_summary.json", {"groups": summ, "timed_skipped": timed, "wall_seconds": wall,
                                                       "cpu_seconds_sum": secs, "evaluations": tot_eval,
                                                       "distinct_triples_sum": tot_trip, "pairs": n_pairs})
    names = {"S0": "S0 reset", "S1": "S1 copy-by-name", "S2": "S2 checked replay", "S3": "S3 unchecked replay",
             "S4": "S4 refuse unless identical"}
    L = ["# Session Migration (RQ2), Exhaustive Check: Potential Violations and Potential Spurious Restrictions", "",
         f"Pairs analysed: {n_pairs - len(timed)} untimed (timed skipped: {len(timed)}). "
         f"Cut x strategy evaluations (migrated): {tot_eval}; distinct (M_S, M_ref, M_G) start triples summed over "
         f"upgrades: {tot_trip}. Sum of per-upgrade CPU seconds: {secs:.0f}"
         + (f"; wall clock {wall:.0f} s." if wall else "."), "",
         "Columns. cuts: cut points x this strategy. migrated / quarantined: strategy status. obs: cuts at which "
         "the own suffix or the random 5-step continuation is a violation (the metric of rq3_migration.py, "
         "recomputed here per cut). pv(ALL): potential violation, graph-level adversary (any event of G'). "
         "pv(ALL) repl: the same restricted to cuts whose history replays (it translates and u is a run of G'). "
         "pv(H): potential violation when continuations use only events the new harness can produce. silent: "
         "migrated cuts that checked replay refuses (history category other than fine). hist not run: migrated "
         "cuts whose translated history u is not a run of G', so every continuation including the empty one is a "
         "violation on the new side. unjudged: migrated cuts whose history does not translate (no u; only the old "
         "side is explored). sr(ALL)/sr(H): potential spurious restriction (replayable histories only). Lengths: "
         "number of cuts whose shortest witness has at most N events beyond the cut. Violations are judged as "
         "cut_eval.py defines: old side against the session's real old history, new side against u.", ""]
    for gname, gs in summ.items():
        L += [f"## {gname}: {gs['pairs']} upgrades", "",
              "| strategy | cuts | migrated | quarantined | obs | pv(ALL) | pv(ALL) repl | pv(H) | pv(H) repl | silent "
              "| hist not run | unjudged | sr(ALL) | sr(H) | obs not pv(ALL) | inconclusive |",
              "|---|" + "---|" * 15]
        for st in STRATS:
            c = gs["by_strategy"][st]["counts"]
            L.append(f"| {names[st]} | {c.get('cuts',0)} | {c.get('migrated',0)} | {c.get('quarantined',0)} | "
                     f"{c.get('obs',0)} | {c.get('pv_all',0)} | {c.get('pv_all_repl',0)} | {c.get('pv_h',0)} | "
                     f"{c.get('pv_h_repl',0)} | {c.get('silent',0)} | {c.get('history_not_run',0)} | "
                     f"{c.get('new_side_unjudged',0)} | "
                     f"{c.get('sr_all',0)} | {c.get('sr_h',0)} | {c.get('obs_not_pv_all',0)} | "
                     f"{c.get('inconclusive',0)} |")
        L += ["", "Breakdown and validation columns: obs repl = observed violations at replayable cuts; obs silent / pv "
                  "silent = observed / potential violations among silent cuts; pv old side = potential violations whose "
                  "shortest witness fails on the old side; legacy silent = migrated cuts the earlier version of this "
                  "script called silent (history does not replay), split into trivial and analysed by its rule "
                  "(cut_eval.legacy_flags); old hist not run = cuts whose real old history is not a run of G (must be "
                  "0); obs not pv: forced = the observed continuation contains a step that is not enabled "
                  "in the strategy marking (outside the admitted-continuation definition), of which outcome = that "
                  "step is an outcome event of mu' (applied by the enforcer without a check), bug = strictly "
                  "admissible but not found (must be 0); sb0 = cuts with migrate()'s depth-0 spurious_blocks, sb0 "
                  "not sr = of those, cuts without a potential spurious restriction of length <= 1 (must be 0).", "",
              "| strategy | obs repl | obs silent | pv silent | pv old side | legacy silent | legacy trivial | "
              "legacy analysed | old hist not run | obs not pv(ALL) | forced | outcome | bug | obs not pv(H) bug | "
              "sb0 | sb0 not sr |", "|---|" + "---|" * 15]
        for st in STRATS:
            c = gs["by_strategy"][st]["counts"]
            L.append(f"| {st} | {c.get('obs_repl',0)} | {c.get('obs_silent',0)} | {c.get('pv_all_silent',0)} | "
                     f"{c.get('pv_all_old_side',0)} | {c.get('legacy_silent',0)} | {c.get('legacy_silent_trivial',0)} | "
                     f"{c.get('legacy_silent_analysed',0)} | {c.get('old_history_not_run',0)} | "
                     f"{c.get('obs_not_pv_all',0)} | "
                     f"{c.get('obs_not_pv_all_forced',0)} | {c.get('obs_not_pv_all_forced_outcome',0)} | "
                     f"{c.get('obs_not_pv_all_bug',0)} | {c.get('obs_not_pv_h_bug',0)} | {c.get('sb_depth0',0)} | "
                     f"{c.get('sb_depth0_not_sr',0)} |")
        L += ["", "By history category (outcome code of checked replay on the cut; mutually exclusive):", "",
              "| strategy | category | cuts | migrated | quarantined | silent | obs | pv(ALL) | pv(H) | pv old side | "
              "sr(ALL) | legacy silent | legacy trivial | legacy analysed |", "|---|" + "---|" * 13]
        for st in STRATS:
            for cat in CATS:
                c = gs["by_strategy"][st]["by_category"].get(cat)
                if not c:
                    continue
                L.append(f"| {st} | {cat} | {c.get('cuts',0)} | {c.get('migrated',0)} | {c.get('quarantined',0)} | "
                         f"{c.get('silent',0)} | {c.get('obs',0)} | {c.get('pv_all',0)} | {c.get('pv_h',0)} | "
                         f"{c.get('pv_all_old_side',0)} | {c.get('sr_all',0)} | {c.get('legacy_silent',0)} | "
                         f"{c.get('legacy_silent_trivial',0)} | {c.get('legacy_silent_analysed',0)} |")
        L += ["", "Shortest-witness lengths (cumulative counts of cuts with a witness of at most N events beyond the "
                  "cut; n = cuts with a witness):", "",
              "| strategy | kind | n | <=0 | <=1 | <=2 | <=3 | <=5 | <=10 | max |", "|---|" + "---|" * 9]
        for st in STRATS:
            for kind in ("pv_all", "pv_all_repl", "pv_h_repl", "sr_all", "sr_h"):
                b = gs["by_strategy"][st]["lengths"][kind]
                if not b["n"]:
                    continue
                L.append(f"| {st} | {kind} | {b['n']} | " + " | ".join(str(b[f'<={x}']) for x in LEN_BUCKETS)
                         + f" | {b['max']} |")
        L.append("")
    (out / "rq3_exhaustive_summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    # LaTeX fragment (style of results/tables/rq3_strategies.tex)
    T = ["\\begin{table*}[t]", "\\centering",
         "\\caption{Session migration (RQ2), exhaustive check of every migrated cut. Obs.: cuts at which the random-continuation "
         "experiment observed a violation. Potential: cuts from which some continuation that the migrated monitor "
         "admits (any event of $G'$; in parentheses, only events the new harness can produce) is a violation "
         "(after the translated history it is outside $R(G')$/$L(G')$, or after the session's real history its "
         "projection is outside $R(G)$/$L(G)$). Replayable: the same, restricted to cuts whose history "
         "replays on $G'$. Spur.\\ restr.: replayable cuts from which some continuation or stop that the "
         "reference marking $\\delta(M_0',u)$ allows is denied. $\\leq 3$: potential violations on replayable "
         "cuts with a shortest witness of at most 3 events; max: longest shortest witness.}",
         "\\label{tab:rq3exhaustive}", "\\small", "\\setlength{\\tabcolsep}{3pt}",
         "\\begin{tabular}{lrrrrrrr}", "\\toprule",
         "Strategy & Migrated & Obs.\\ viol. & Potential viol. & Replayable & Spur.\\ restr. & $\\leq 3$ & max \\\\",
         "\\midrule"]
    for gname in [x for x in summ if not x.startswith("real")]:
        gs = summ[gname]
        T.append(f"\\multicolumn{{8}}{{l}}{{\\emph{{{C.tex_escape(gname)}: {gs['pairs']} upgrades}}}} \\\\")
        for st in ["S0", "S1", "S3", "S4", "S2"]:
            c = gs["by_strategy"][st]["counts"]
            b = gs["by_strategy"][st]["lengths"]["pv_all_repl"]
            T.append(f"{C.tex_escape(names[st])} & {c.get('migrated',0)} & {c.get('obs',0)} & "
                     f"{c.get('pv_all',0)} ({c.get('pv_h',0)}) & {c.get('pv_all_repl',0)} ({c.get('pv_h_repl',0)}) & "
                     f"{c.get('sr_all',0)} & {b['<=3'] if b['n'] else 0} & {b['max'] if b['max'] is not None else '--'} \\\\")
        T.append("\\midrule")
    T[-1] = "\\bottomrule"
    T += ["\\end{tabular}", "\\end{table*}"]
    (out / "rq3_exhaustive.tex").write_text("\n".join(T) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--only", default=None, help="substring of the pair id")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--render-only", action="store_true")
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--shard", type=int, default=None, help="index of this shard, from 0 (see common.add_shard_args)")
    ap.add_argument("--of", type=int, default=1, help="number of shards")
    ap.add_argument("--merge", action="store_true", help="combine the part files of all shards; run nothing")
    a = ap.parse_args()
    out = Path(a.out)
    (out / "parts").mkdir(parents=True, exist_ok=True)
    if a.shard is not None or a.merge:
        C.use_out(a)
    if a.merge:
        C.require_parts(out / "parts", [j[0] for j in R3.pair_tasks()])
        a.report_only = True
    if a.render_only:
        render(out)
        return
    if a.report_only:
        wf = out / "wall_seconds.txt"
        report(out, float(wf.read_text()) if wf.exists() else None)
        return
    if a.fresh:
        for f in (out / "parts").iterdir():
            f.unlink()
    jobs = R3.pair_tasks()
    if a.only:
        jobs = [j for j in jobs if a.only in j[1][0]]
    jobs = C.take_shard(jobs, a)
    todo = [j for j in jobs if not (out / "parts" / j[0]).exists()]
    t0 = time.time()
    print(f"rq3_exhaustive: {len(jobs)} pairs, {len(todo)} to run, {a.workers} workers", flush=True)
    # longest first (rough: corpus domains with many sessions); order does not affect results
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(task, *j[1]): j for j in todo}
        for n, f in enumerate(as_completed(futs), 1):
            j = futs[f]
            try:
                res = f.result()
            except Exception as e:
                import traceback
                print(f"  FAILED {j[0]}: {type(e).__name__}: {e}\n{traceback.format_exc()}", flush=True)
                FAILED.append(j[0])
                continue
            (out / "parts" / j[0]).write_text(json.dumps(res), encoding="utf-8")
            m = res["meta"]
            print(f"  [{n}/{len(todo)}] {j[1][0]} {m.get('seconds', 0):.0f}s ({time.time()-t0:.0f}s total)", flush=True)
    wall = time.time() - t0
    if a.shard is not None:
        print(f"rq3_exhaustive: shard {a.shard} of {a.of} done, {len(todo)} upgrades, {wall:.0f}s", flush=True)
        return
    (out / "wall_seconds.txt").write_text(f"{wall:.1f}\n", encoding="utf-8")
    report(out, wall)


FAILED: list[str] = []


if __name__ == "__main__":
    main()
    if FAILED:  # a task that raised must fail the run, so that a scheduler does not record it as finished
        raise SystemExit(f"{len(FAILED)} task(s) failed: {FAILED[:5]}")
