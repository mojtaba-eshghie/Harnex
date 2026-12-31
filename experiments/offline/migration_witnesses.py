"""Mechanisms and witness cuts behind the changes of the session-migration results across the migration-time
repair.  It recomputes selected cuts of selected upgrades (seeded, deterministic) and writes one JSON file that
compare_migration.py prints.  Four questions, one task kind each:

  empty   timed upgrades whose NEW specification has no time constraint (G counts steps, G' is untimed).  The
          earlier timed script took its reference history from MigrationResult.timed_word, which is absent when G'
          is untimed, and so judged every continuation against the EMPTY history.  The task recomputes, per
          strategy, the count of that rule (reference = empty word), the count of the earlier rule with the
          translated history as reference (the legacy_* counters of the result files) and the count of the new rule.
  grid    timed upgrades in timestamps mode.  The earlier S0 (reset) started its time grid at the cut; the session
          now keeps the time origin of the old session.  The task recomputes S0 with the grid restarted at the cut
          and judges it with the earlier rule: this must give the number of the old result file.
  overdue timed upgrades in timestamps mode, S3 (unchecked replay).  The earlier S3 handed over, as already overdue,
          every event whose deadline was missed somewhere in the replayed history and whose deadline is 0 at the end,
          also when the event had been executed in between and is pending again with a deadline that is not yet
          missed.  The next miss of that deadline, in the continuation, was then not reported.  The session now
          forgets an overdue event when it is executed.  The task recomputes the own continuation of S3 with the
          earlier list: this must give the old counts of continuations that miss a deadline or are accepted.
  mm_t    timed upgrades with interpretation-mismatch cuts: what differs between eta(u_t) and alpha_mu(w, t), and
          whether the state the earlier checked replay migrated to stood for the real old state.
  mm_u    the same for untimed upgrades.

Kinds of an interpretation-mismatch cut (function ``classify``):
  word    how eta(u_t) differs from alpha_mu(w, t): only in the number of time steps, lacks events, has other events
  state   ``same``: eta(u_t) is a run of G and reaches exactly the marking of G after the real old history (time
          components included).  Every continuation is then judged alike from both, so the earlier migration was
          sound at that cut and the refusal is conservative.  ``not_run``: eta(u_t) is not a run of G.  ``other``:
          eta(u_t) is a run of G that reaches another marking; the earlier migrated state then stood for a history
          that did not happen.  For those cuts three one-step symptoms are counted: a stop is allowed after u_t
          although the real old state is not accepting, an event is enabled after u_t whose image the real old state
          forbids, a pending event has no deadline or a later one than in the real old state.

Usage: py -3.11 experiments/offline/migration_witnesses.py [--after RESULTS] [--before RESULTS_BEFORE]
           [--out FILE] [--workers N] [--only empty,grid,overdue,mm_t,mm_u]
It reads bench/ and the corpus (as the experiments do), and the result files only to select the upgrades and to
compare its counts with them.  Run time: a few minutes.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import common as C
import cut_eval as CE
import rq3_migration as R3
import timed_common as T
import timed_rq3 as TR
from harnex.dcr import TICK
from harnex.enforcer import Enforcer, Session, migrate
from harnex.refine import normalize_eta, project
from harnex.upgrade import load_upgrade

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MAXW = 2          # witnesses kept per upgrade and kind
TAIL = 10         # events of a word shown in a witness


def _tail(w: list[str]) -> list[str]:
    return list(w) if len(w) <= TAIL else ["..."] + list(w[-TAIL:])


def _job(pid: str, timed: bool) -> tuple:
    jobs = TR.pair_tasks() if timed else R3.pair_tasks()
    return [j for j in jobs if j[1][0] == pid][0][1]


def _old_rule(g, gp, eta, u: list[str], v: list[str], complete: bool) -> tuple[bool, str]:
    """check_viol of the scripts before the repair, with the reference word u given."""
    r1 = gp.replay(u + v)
    if not r1.ok:
        return True, "u.v not in R(G')"
    r2 = g.replay(project(u + v, eta))
    if not r2.ok:
        return True, "eta(u.v) not in R(G)"
    if complete and not gp.accepting(r1.marking):
        return True, "u.v not in L(G')"
    if complete and not g.accepting(r2.marking):
        return True, "eta(u.v) not in L(G)"
    return False, ""


class TimedCuts:
    """The cuts of one timed upgrade, as timed_rq3.task visits them."""
    def __init__(self, pid: str):
        self.pid = pid
        _, self.domain, self.old_dir, self.new_dir, upath = _job(pid, True)
        self.p_old, self.p_new = C.bundle(self.old_dir), C.bundle(self.new_dir)
        self.up = load_upgrade(upath)
        self.g, self.gp = self.p_old.graph, self.p_new.graph
        self.eta = normalize_eta(self.gp, self.g, self.up.eta)
        self.sessions, _ = T.timed_sessions(self.domain, T.v1t_dir(self.domain), TR.CAP, "rq3")
        self.cat2 = C.catalog(self.new_dir)
        self.steps_mode = self.gp.time_source == "steps"

    def __iter__(self):
        g, up = self.g, self.up
        clk = T.FakeClock()
        enf1 = Enforcer(g, self.p_old.mapping, self.p_old.harness, clock=clk)
        for si, (w, ts, wres) in enumerate(self.sessions):
            sid = f"m{si}"
            enf1.put_session(Session(sid, g.m0, spec=g.name))
            for k in range(1, len(w) + 1):
                now = ts[k - 1] if ts else 0.0
                clk.t = now
                C.feed(enf1, sid, w[k - 1], wres[k - 1])
                snap = enf1.session(sid).copy()
                tr_own, own_ts, own_res = T.translate_tsr(up.rho, w[k:], ts[k:] if ts else None, wres[k:], None)
                yield si, k, now, snap, w, (tr_own.actions, own_ts, own_res)
            enf1._sessions.pop(sid, None)
            enf1._locks.pop(sid, None)

    def migrate(self, snap, st: str, now: float):
        return migrate(snap, self.g, self.p_old.mapping, self.p_old.harness, self.gp, self.p_new.mapping,
                       self.p_new.harness, self.up.rho, self.up.eta, st, now=now)

    def conts(self, st: str, start, marking, si: int, k: int, own, now: float):
        """The two continuations timed_rq3.task judges: (own word, complete, random word, complete)."""
        acts, own_ts, own_res = own
        ro = T.treplay(self.new_dir, acts, own_ts, start=start, start_time=now, results=own_res)
        self.own_missed = bool(ro.missed)           # the monitor reported a missed deadline in the own continuation
        if not ro.denied:
            v_own, c_own = ro.word, ro.accepting and not ro.missed
        else:
            n = ro.denied[0]
            v_own = T.treplay(self.new_dir, acts[:n], own_ts[:n] if own_ts else None, start=start, start_time=now,
                              results=own_res[:n]).word
            c_own = False
        rng = random.Random(C.stable_seed("trq3r", self.pid, si, k, st))
        vr, _, acc_r, _ = TR.rand_cont_t(self.gp, self.cat2, marking, rng, self.steps_mode, self.new_dir)
        return v_own, c_own, vr, acc_r


def t_empty(pid: str) -> dict:
    X = TimedCuts(pid)
    g, gp, eta = X.g, X.gp, X.eta
    cnt = {st: Counter() for st in ("S0", "S1", "S3", "S2")}
    wit: list[dict] = []
    seen: Counter = Counter()
    for si, k, now, snap, w, own in X:
        res = {st: X.migrate(snap, st, now) for st in R3.ENGINE_STRATS}
        ref = CE.cut_ref(g, gp, res["S2"], res["S3"])
        ref_live = C.accepting_reachable(gp, ref.mref) if ref.u_run else None
        lref = CE.legacy_ref(g, gp, eta, ref, ref_live)
        for st in cnt:
            r = res[st]
            if r.session is None:
                continue
            v_own, c_own, vr, acc_r = X.conts(st, r.session, r.marking, si, k, own, now)
            o1, w1 = _old_rule(g, gp, eta, [], v_own, c_own)
            o2, w2 = _old_rule(g, gp, eta, [], vr, acc_r)
            l1 = CE.legacy_violation(g, gp, eta, lref, v_own, c_own)
            l2 = CE.legacy_violation(g, gp, eta, lref, vr, acc_r)
            d1 = CE.judge(ref, g, gp, X.p_old.mapping, eta, v_own, c_own)
            d2 = CE.judge(ref, g, gp, X.p_old.mapping, eta, vr, acc_r)
            old_v, leg, new_v = o1 or o2, l1 or l2, d1.viol or d2.viol
            cnt[st]["migrated"] += 1
            cnt[st]["rule_empty_reference"] += int(old_v)
            cnt[st]["earlier_rule"] += int(leg)
            cnt[st]["new_rule"] += int(new_v)
            key = ("empty" if old_v and not leg else "") + ("steps" if leg and not new_v else "")
            if st == "S2" and key and seen[key] < MAXW:
                seen[key] += 1
                own_fails = o1 if "empty" in key else l1
                v = v_own if own_fails else vr
                wit.append({"pair": pid, "strategy": st, "session": si, "cut": k, "kind": key,
                            "old_history": _tail(ref.old_word), "translated_history": _tail(ref.u),
                            "continuation": "the session's own remaining steps" if own_fails else "random",
                            "continuation_word": v[:TAIL],
                            "rule_empty_reference": [old_v, w1 or w2], "earlier_rule": leg,
                            "old_side_word_now": (CE.old_side_word(g, gp, X.p_old.mapping, eta, v) or [])[:TAIL + 4],
                            "new_rule": [new_v, d1.why or d2.why]})
    return {"kind": "empty", "pair": pid, "counts": {st: dict(c) for st, c in cnt.items()}, "witnesses": wit}


def t_grid(pid: str) -> dict:
    X = TimedCuts(pid)
    g, gp, eta = X.g, X.gp, X.eta
    cnt: Counter = Counter()
    wit: list[dict] = []
    seen: Counter = Counter()
    for si, k, now, snap, w, own in X:
        r0, r2, r3 = (X.migrate(snap, st, now) for st in ("S0", "S2", "S3"))
        ref = CE.cut_ref(g, gp, r2, r3)
        ref_live = C.accepting_reachable(gp, ref.mref) if ref.u_run else None
        lref = CE.legacy_ref(g, gp, eta, ref, ref_live)
        v_own, c_own, vr, acc_r = X.conts("S0", r0.session, r0.marking, si, k, own, now)
        cnt["S0_session_grid_missed_own"] += int(X.own_missed)
        cnt["S0_session_grid_accepted_own"] += int(bool(c_own))
        leg = CE.legacy_violation(g, gp, eta, lref, v_own, c_own) or CE.legacy_violation(g, gp, eta, lref, vr, acc_r)
        s_old = r0.session.copy()                       # the earlier S0: a fresh session whose time starts at the cut
        s_old.time_origin = s_old.observed = s_old.last_time = now
        s_old.ticks = 0
        vo, co, vro, accro = X.conts("S0", s_old, r0.marking, si, k, own, now)
        cnt["S0_grid_at_cut_missed_own"] += int(X.own_missed)
        cnt["S0_grid_at_cut_accepted_own"] += int(bool(co))
        u_t = list(r2.timed_word or [])
        o1, w1 = _old_rule(g, gp, eta, u_t, vo, co)
        o2, w2 = _old_rule(g, gp, eta, u_t, vro, accro)
        old_v = o1 or o2
        cnt["cuts"] += 1
        cnt["S0_grid_at_cut_earlier_rule"] += int(old_v)
        cnt["S0_session_grid_earlier_rule"] += int(leg)
        cnt["own_continuation_word_differs"] += int(vo != v_own)
        if old_v != leg and seen[old_v] < MAXW:
            seen[old_v] += 1
            unit = gp.time_unit
            wit.append({"pair": pid, "session": si, "cut": k, "cut_time": now, "time_origin": snap.time_origin,
                        "unit_s": unit, "seconds_into_slot_at_cut": round((now - snap.time_origin) % unit, 3),
                        "times_of_next_calls": [round(x - snap.time_origin, 3) for x in (own[1] or [])[:4]],
                        "own_continuation_grid_at_cut": vo[:TAIL + 2], "violation_grid_at_cut": [old_v, w1 or w2],
                        "own_continuation_session_grid": v_own[:TAIL + 2], "violation_session_grid": leg})
    return {"kind": "grid", "pair": pid, "counts": dict(cnt), "witnesses": wit}


def t_overdue(pid: str) -> dict:
    X = TimedCuts(pid)
    gp = X.gp
    cnt: Counter = Counter()
    wit: list[dict] = []
    for si, k, now, snap, w, own in X:
        r3 = X.migrate(snap, "S3", now)
        acts, own_ts, own_res = own
        ro = T.treplay(X.new_dir, acts, own_ts, start=r3.session, start_time=now, results=own_res)
        stale = [e for e in dict.fromkeys(r3.missed or []) if e in gp.overdue(r3.marking)]
        s_old = r3.session.copy()
        s_old.overdue = list(stale)
        rs = T.treplay(X.new_dir, acts, own_ts, start=s_old, start_time=now, results=own_res)
        cnt["cuts"] += 1
        cnt["missed_now"] += int(bool(ro.missed))
        cnt["accepted_now"] += int(bool(not ro.denied and ro.accepting and not ro.missed))
        cnt["missed_earlier_list"] += int(bool(rs.missed))
        cnt["accepted_earlier_list"] += int(bool(not rs.denied and rs.accepting and not rs.missed))
        cnt["overdue_list_differs"] += int(sorted(stale) != sorted(r3.session.overdue))
        if bool(ro.missed) != bool(rs.missed) and len(wit) < MAXW:
            u = list(r3.replay_input or [])
            e = (ro.missed or rs.missed)[0]
            m, trace = gp.m0, []
            for i, x in enumerate(u):                     # where the deadline of e is missed, met and set again
                if x == TICK:
                    m, mi = gp.advance(m, 1)
                    if e in mi:
                        trace.append(f"step {i}: a time step misses the deadline of {e}")
                elif gp.enabled(m, x):
                    was = e in gp.describe(m)["pending"]
                    m = gp.execute(m, x)
                    now_p = e in gp.describe(m)["pending"]
                    if was and not now_p:
                        trace.append(f"step {i}: {x} is executed, {e} is no longer pending")
                    elif now_p and not was:
                        trace.append(f"step {i}: {x} makes {e} pending, deadline "
                                     f"{gp.describe(m).get('deadlines', {}).get(e)}")
            wit.append({"pair": pid, "session": si, "cut": k, "event": e, "history_length": len(u),
                        "history_trace": trace[:3] + (["..."] if len(trace) > 6 else []) + trace[3:][-3:],
                        "deadline_at_cut": gp.describe(r3.marking).get("deadlines", {}).get(e),
                        "overdue_list_earlier": stale, "overdue_list_now": list(r3.session.overdue),
                        "own_continuation": ro.word[:TAIL], "missed_reported_earlier": list(rs.missed),
                        "missed_reported_now": list(ro.missed)})
    return {"kind": "overdue", "pair": pid, "counts": dict(cnt), "witnesses": wit}


def classify(g, gp, eta, ref: CE.CutRef) -> dict:
    pu, ow = project(ref.u, eta), ref.old_word
    ev_u, ev_o = [e for e in pu if e != TICK], [e for e in ow if e != TICK]
    if ev_u == ev_o:
        word = "time steps only"
    elif all(e in ev_o for e in ev_u) and len(ev_u) < len(ev_o):
        word = "eta(u) lacks events of the real old history"
    else:
        word = "eta(u) has other events than the real old history"
    rp = g.replay(pu)
    out = {"word": word, "dticks": pu.count(TICK) - ow.count(TICK), "u_run": ref.u_run,
           "state": "same" if rp.ok and rp.marking == ref.mg else ("other" if rp.ok else "not_run"),
           "stop": False, "enables": [], "deadline": False}
    if ref.u_run and out["state"] != "same":
        mref, mg = ref.mref, ref.mg
        out["stop"] = bool(gp.accepting(mref) and not g.accepting(mg))
        en_old = set(g.enabled_events(mg))
        out["enables"] = sorted({eta.get(e, e) for e in gp.enabled_events(mref)
                                 if e != TICK and eta.get(e, e) in g.index and eta.get(e, e) not in en_old})
        if g.timed and gp.timed:
            do, dn = g.describe(mg), gp.describe(mref)
            dlo, dln = do.get("deadlines", {}), dn.get("deadlines", {})
            for e in dn["pending"]:
                x = eta.get(e, e)
                if x in dlo and x in do["pending"] and (dln.get(e) is None or dln[e] > dlo[x]):
                    out["deadline"] = True
    return out


def _mm_count(cnt: Counter, c: dict, earlier_migrated: bool) -> str:
    who = "newly refused" if earlier_migrated else "refused before as well"
    cnt[f"{who} | cuts"] += 1
    cnt[f"{who} | word: {c['word']}"] += 1
    cnt[f"{who} | state: {c['state']}"] += 1
    if c["state"] != "same" and c["u_run"]:
        cnt[f"{who} | symptom: stop allowed although the real old state is not accepting"] += int(c["stop"])
        cnt[f"{who} | symptom: enables an event the real old state forbids"] += int(bool(c["enables"]))
        cnt[f"{who} | symptom: deadline missing or later than in the real old state"] += int(c["deadline"])
        cnt[f"{who} | symptom: none of the three in one step"] += int(not (c["stop"] or c["enables"] or c["deadline"]))
    return who


def _mm_witness(pid, si, k, w, ref, eta, g, gp, c, who) -> dict:
    pu, ow = project(ref.u, eta), ref.old_word
    i = next((j for j in range(min(len(pu), len(ow))) if pu[j] != ow[j]), min(len(pu), len(ow)))
    return {"pair": pid, "session": si, "cut": k, "refusal": who, "word": c["word"], "state": c["state"],
            "old_call_at_cut": f"{getattr(w[k - 1], 'tool', w[k - 1])}",
            "first_difference_at": i, "alpha_mu(w,t)": ow[max(0, i - 3):i + 4], "eta(u_t)": pu[max(0, i - 3):i + 4],
            "lengths": [len(ow), len(pu)],
            "pending_real_old_state": g.describe(ref.mg)["pending"],
            "pending_after_u": gp.describe(ref.mref)["pending"] if ref.u_run else None,
            "accepting_real_old_state": g.accepting(ref.mg),
            "accepting_after_u": gp.accepting(ref.mref) if ref.u_run else None,
            "enabled_after_u_but_forbidden_by_real_old_state": c["enables"][:6]}


def t_mm_t(pid: str) -> dict:
    X = TimedCuts(pid)
    g, gp, eta = X.g, X.gp, X.eta
    cnt: Counter = Counter()
    wit: list[dict] = []
    seen: Counter = Counter()
    for si, k, now, snap, w, own in X:
        r2 = X.migrate(snap, "S2", now)
        if r2.code != "interpretation_mismatch":
            continue
        ref = CE.cut_ref(g, gp, r2, X.migrate(snap, "S3", now))
        earlier = bool(ref.u_run and C.accepting_reachable(gp, ref.mref))
        c = classify(g, gp, eta, ref)
        who = _mm_count(cnt, c, earlier)
        cnt[f"{who} | extra time steps in eta(u): {c['dticks']:+d}"] += 1
        key = (who, c["word"], c["state"])
        if seen[key] < 1:
            seen[key] += 1
            wit.append(_mm_witness(pid, si, k, w, ref, eta, g, gp, c, who))
    op = pid.split("/")[1].rsplit("_", 1)[0]
    return {"kind": "mm_t", "pair": pid, "operator": op, "time_source": gp.time_source,
            "rho": [f"{r.type} {r.src} -> {[d.tool for d in r.dst]}" for r in X.up.rho.rules],
            "eta_hidden": sorted(k for k, v in eta.items() if v is None), "counts": dict(cnt), "witnesses": wit}


def t_mm_u(pid: str) -> dict:
    _, domain, old_dir, new_dir, upath = _job(pid, False)
    p_old, p_new = C.bundle(old_dir), C.bundle(new_dir)
    up = load_upgrade(upath)
    g, gp = p_old.graph, p_new.graph
    eta = normalize_eta(gp, g, up.eta)
    sessions, _ = R3.sessions_for(domain, Path(old_dir))
    clk = R3.LogicalClock()
    enf1 = Enforcer(g, p_old.mapping, p_old.harness, clock=clk)
    cnt: Counter = Counter()
    wit: list[dict] = []
    seen: Counter = Counter()

    def mig(snap, st):
        return migrate(snap, g, p_old.mapping, p_old.harness, gp, p_new.mapping, p_new.harness, up.rho, up.eta, st,
                       now=clk.t)
    for si, (w, wres) in enumerate(sessions):
        sid = f"m{si}"
        enf1.put_session(Session(sid, g.m0, spec=g.name))
        for k in range(1, len(w) + 1):
            clk.t = float(k)
            C.feed(enf1, sid, w[k - 1], wres[k - 1])
            snap = enf1.session(sid).copy()
            r2 = mig(snap, "S2")
            if r2.code != "interpretation_mismatch":
                continue
            ref = CE.cut_ref(g, gp, r2, mig(snap, "S3"))
            earlier = bool(ref.u_run and C.accepting_reachable(gp, ref.mref))
            c = classify(g, gp, eta, ref)
            who = _mm_count(cnt, c, earlier)
            key = (who, c["word"], c["state"], c["stop"])
            if seen[key] < 1:
                seen[key] += 1
                wit.append(_mm_witness(pid, si, k, w, ref, eta, g, gp, c, who))
        enf1._sessions.pop(sid, None)
        enf1._locks.pop(sid, None)
    info = json.loads(Path(upath).read_text(encoding="utf-8"))
    return {"kind": "mm_u", "pair": pid, "operator": pid.split("/")[1].rsplit("_", 1)[0],
            "upgrade": info.get("name"), "note": info.get("note"), "counts": dict(cnt), "witnesses": wit}


TASKS = {"empty": t_empty, "grid": t_grid, "overdue": t_overdue, "mm_t": t_mm_t, "mm_u": t_mm_u}


def _run(job: tuple) -> dict:
    return TASKS[job[0]](job[1])


def untimed_new_spec_pairs() -> list[str]:
    """Timed upgrades whose new specification has no time constraint (read from bench/)."""
    return sorted(p.pid for p in C.discover_pairs(timed=True) if not C.bundle(str(p.new_dir)).graph.timed)


def read(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--after", default=str(ROOT / "results"))
    ap.add_argument("--before", default=str(ROOT.parent / "_backups" / "review-fixes" / "results-before" / "results"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--workers", type=int, default=max(1, min(8, (os.cpu_count() or 2) - 2)))
    ap.add_argument("--only", default="empty,grid,overdue,mm_t,mm_u")
    a = ap.parse_args()
    A, B = Path(a.after), Path(a.before)
    out = Path(a.out) if a.out else A / "migration_witnesses.json"
    only = set(a.only.split(","))
    n_t = read(A / "timed" / "rq3" / "timed_rq3_pairs.csv")
    o_t = read(B / "timed" / "rq3" / "timed_rq3_pairs.csv")
    c_t = read(A / "timed" / "rq3" / "timed_rq3_categories.csv")
    c_u = read(A / "rq3" / "rq3_categories.csv")
    untimed_new = untimed_new_spec_pairs()
    jobs: list[tuple] = []
    if "empty" in only:
        jobs += [("empty", p) for p in untimed_new]
    if "grid" in only:
        jobs += [("grid", p) for p in sorted({r["pair"] for r in n_t if r["time_source"] == "timestamps"}
                                             - set(untimed_new))]
    if "overdue" in only:
        jobs += [("overdue", p) for p in sorted({r["pair"] for r in n_t if r["time_source"] == "timestamps"}
                                                - set(untimed_new))]
    if "mm_t" in only:
        jobs += [("mm_t", p) for p in sorted({r["pair"] for r in c_t if r["category"] == "interpretation_mismatch"
                                              and int(r["cuts"]) > 0})]
    if "mm_u" in only:
        jobs += [("mm_u", p) for p in sorted({r["pair"] for r in c_u if r["category"] == "interpretation_mismatch"
                                              and int(r["cuts"]) > 0})]
    print(f"{len(jobs)} tasks, {a.workers} workers", flush=True)
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        res = list(ex.map(_run, jobs))
    oldv = {(r["pair"], r["strategy"]): int(r["violations_admitted"]) for r in o_t}
    oldr = {(r["pair"], r["strategy"]): r for r in o_t}
    newr = {(r["pair"], r["strategy"]): r for r in n_t}
    S: dict = {"generated_by": "experiments/offline/migration_witnesses.py",
               "timed_upgrades_with_untimed_new_specification": untimed_new,
               "empty": [], "grid": [], "overdue": [], "mm_t": [], "mm_u": []}
    for r in res:
        if r["kind"] == "empty":
            for st, c in r["counts"].items():
                c["old_file"] = oldv.get((r["pair"], st))
                nr = newr.get((r["pair"], st), {})
                c["new_file_earlier_rule"] = int(nr.get("legacy_violations_admitted", 0) or 0)
                c["new_file"] = int(nr.get("violations_admitted", 0) or 0)
        if r["kind"] == "grid":
            c = r["counts"]
            c["old_file"] = oldv.get((r["pair"], "S0"))
            nr = newr.get((r["pair"], "S0"), {})
            c["new_file_earlier_rule"] = int(nr.get("legacy_violations_admitted", 0) or 0)
            c["new_file"] = int(nr.get("violations_admitted", 0) or 0)
            o = oldr.get((r["pair"], "S0"), {})
            c["old_file_missed_own"] = int(o.get("deadline_missed_cont_own", 0) or 0)
            c["old_file_accepted_own"] = int(o.get("accepted_own", 0) or 0)
            c["new_file_missed_own"] = int(nr.get("deadline_missed_cont_own", 0) or 0)
            c["new_file_accepted_own"] = int(nr.get("accepted_own", 0) or 0)
        if r["kind"] == "overdue":
            c = r["counts"]
            o, nr = oldr.get((r["pair"], "S3"), {}), newr.get((r["pair"], "S3"), {})
            c["old_file_missed"] = int(o.get("deadline_missed_cont_own", 0) or 0)
            c["old_file_accepted"] = int(o.get("accepted_own", 0) or 0)
            c["new_file_missed"] = int(nr.get("deadline_missed_cont_own", 0) or 0)
            c["new_file_accepted"] = int(nr.get("accepted_own", 0) or 0)
        S[r["kind"]].append(r)
    C.write_json(out, S)
    print(f"written {out}")


if __name__ == "__main__":
    main()
