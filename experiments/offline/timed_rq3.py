"""Timed session migration -- resumption of in-flight sessions across TIMED upgrades (bench/pairs/<d>/T_*), strategies S0-S4.

Same protocol and metric definitions as rq3_migration.py, with time:
  sessions   v1t-accepted sessions (at most 300 per domain, seeded): corpus sessions in steps mode (no
             timestamps), generated runs of release / coding_agent with synthetic timestamps (timed_common). Every
             cut k = 1..|w| is migrated with S0 reset, S1 copy-by-name (copies elapsed times and deadlines by event
             name WITHOUT rescaling: the naive baseline), S2 checked replay with ticks from the log timestamps (or
             one tick per executed event in steps mode), S3 unchecked replay (time passes with advance, missed
             deadlines reported, never refused), S4 refuse-unless-identical. The migration happens at the time of
             the cut (S0's fresh session starts its clock there; the engine would use the wall clock).
  reference  u = the timed word S2 replays (translated history with ticks); delta(M0', u) when u is a run of G'.
  own / rand continuations: the session's own remaining steps (translated by rho, keeping their timestamps) through
             the migrated enforcer under a fake clock; a seeded random 5-choice continuation over the events the
             migrated marking enables, plus the time step (timestamps: a free choice when enabled; steps: one tick
             after every event). The abstract continuation is a timed word (events and the ticks actually applied).
  violations_admitted: as untimed (u.v not in R(G')/L(G') or eta(u.v) not in R(G)/L(G)), on timed words. A
             continuation that reaches an expired deadline (time cannot be refused) is cut at the miss and counted
             in deadline_missed_cont_* (the enforcer reports it as a deadline_missed violation).
  obligations_lost / spurious_blocks / silent_migration / non_migratable (refused) / deadlock_introduced (not_live):
             as before (timed markings; obligations compared on bits).
  deadline_dropped (timed): migrated cut whose marking has an included pending event with no deadline although the
             reference delta(M0', u) gives it a finite one, or a longer deadline than the reference (only defined when
             u replays; events pending in both markings).
  deadline_missed_in_history (timed): the translated timed history misses a deadline under G' (u is not a run of
             G' and fails at a tick). S2 quarantines these cuts (missed_history_quarantined); S0/S1/S3 migrate
             them silently (missed_history_migrated).
Outcomes: sessions carry their results (timed_common); the v1t session is built with the post-call hook (cut k =
             after step k and its result), migrate() replays the outcome events (a non-enabled one fails S2:
             non_migratable_outcome), the own continuation is replayed with its translated results, the random one
             samples a result per call; model_errors_own as in rq3_migration.py.
Populations: (A) pairs satisfying O1-O4 (engine conformant / conformant_sampled), (B) rejected pairs.

Output: results/timed/rq3/{timed_rq3_pairs.csv, timed_rq3_summary.md, timed_rq3_metrics.json, parts/},
results/tables/timed_rq3.tex.  Usage: py -3.11 experiments/offline/timed_rq3.py [--workers N] [--fresh]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed

import common as C
import rq3_migration as R3
import timed_common as T
from harnex.dcr import TICK
from harnex.enforcer import Enforcer, Session, migrate
from harnex.refine import normalize_eta
from harnex.upgrade import check_upgrade

OUT = T.OUT / "rq3"
PARTS = OUT / "parts"
STRATS = R3.STRATS
ENGINE_STRATS = R3.ENGINE_STRATS
CAP = T.CAP
RAND_LEN = R3.RAND_LEN
METRICS = ["cuts", "migrated", "violations_admitted_own", "violations_admitted_rand", "violations_admitted",
           "unsafe_steps_admitted_own", "unsafe_steps_admitted_rand", "obligations_lost", "obligations_lost_events",
           "spurious_blocks", "spurious_blocks_events", "spurious_block_own", "deadlock_introduced", "not_live",
           "non_migratable", "refused_liveness", "silent_migration", "replayable", "accepted_own", "accepted_rand",
           "deadline_dropped", "deadline_dropped_events", "deadline_dropped_inf", "deadline_dropped_longer",
           "deadline_missed_in_history", "missed_history_migrated", "missed_history_quarantined",
           "deadline_missed_cont_own", "deadline_missed_cont_rand", "non_migratable_outcome", "model_errors_own"]
POP = {"A": ("conformant",), "B": ("refused", "relaxation", "incomparable")}
STRAT_NAME = {"S0": "S0 reset", "S1": "S1 copy-by-name (no rescaling)", "S2": "S2 checked timed replay (ours)",
              "S3": "S3 unchecked replay", "S4": "S4 refuse unless identical"}


def deadline_dropped(gp, rm, mm) -> tuple[int, int]:
    """(# events with no deadline in mm but finite in rm, # events with a longer deadline in mm), over events
    included-pending in both markings."""
    both = (rm.re & rm.inc) & (mm.re & mm.inc)
    inf = longer = 0
    for i in range(gp.n):
        if (both >> i) & 1:
            rd, md = rm.dl[i], mm.dl[i]
            if rd is not None:
                if md is None:
                    inf += 1
                elif md > rd:
                    longer += 1
    return inf, longer


def rand_cont_t(gp, cat: C.Catalog, m, rng: random.Random, steps_mode: bool, path: str | None = None):
    """Seeded random continuation (events, the time step, tau calls); every concrete call gets a sampled result
    whose outcome event (mu' post rules of bundle path) follows it without a time step (steps mode: after the
    call's tick, where the enforcer records it)."""
    word: list[str] = []
    missed = False
    for _ in range(RAND_LEN):
        en = [e for e in gp.enabled_events(m) if e != TICK and e in cat.by_event]
        choices = en + (["<tau>"] if cat.tau else []) + (["<tick>"] if not steps_mode and gp.tick_enabled(m) else [])
        if not choices:
            break
        e = rng.choice(choices)
        if e == "<tau>":
            if path is not None:
                a = rng.choice(cat.tau)
                m, o = C.apply_outcome(path, m, a, C.sample_result(path, a, rng))
                if o is not None:
                    word.append(o)
            continue
        if e == "<tick>":
            m = gp.tick(m)
            word.append(TICK)
            continue
        a = rng.choice(cat.by_event[e])
        m = gp.execute(m, e)
        word.append(e)
        r = C.sample_result(path, a, rng) if path is not None else None
        if steps_mode:
            if not gp.tick_enabled(m):
                missed = True
                break
            m = gp.tick(m)
            word.append(TICK)
        if path is not None:
            m, o = C.apply_outcome(path, m, a, r)
            if o is not None:
                word.append(o)
    return word, m, gp.accepting(m) and not missed, missed


def task(pid: str, domain: str, old_dir: str, new_dir: str, upath: str) -> dict:
    p_old, p_new = C.bundle(old_dir), C.bundle(new_dir)
    from harnex.upgrade import load_upgrade
    up = load_upgrade(upath)
    g, gp = p_old.graph, p_new.graph
    eta = normalize_eta(gp, g, up.eta)
    engine_cls = check_upgrade(p_old, p_new, up).classification
    cls = "conformant" if engine_cls == "conformant_sampled" else engine_cls
    sessions, src = T.timed_sessions(domain, T.v1t_dir(domain), CAP, "rq3")
    from pathlib import Path
    identical = C.bundle_hash(Path(old_dir)) == C.bundle_hash(Path(new_dir)) and not up.rho.rules \
        and not up.rho.agent_renames
    clk = T.FakeClock()
    enf1 = Enforcer(g, p_old.mapping, p_old.harness, clock=clk)
    cat2 = C.catalog(new_dir)
    steps_mode = gp.time_source == "steps"
    agg = {s: Counter() for s in STRATS}
    witnesses: list[dict] = []
    for si, (w, ts, wres) in enumerate(sessions):
        sid = f"m{si}"
        enf1.put_session(Session(sid, g.m0, spec=g.name))
        for k in range(1, len(w) + 1):
            now = ts[k - 1] if ts else 0.0
            clk.t = now
            d, dp = C.feed(enf1, sid, w[k - 1], wres[k - 1])     # the cut follows step k and its result
            assert d.allow and not d.missed and not (dp is not None and dp.missed), "session must be accepted by v1t"
            s = enf1.session(sid)
            snap = Session(s.session_id, s.marking, [dict(x) for x in s.log], spec=g.name, last_time=s.last_time,
                           overdue=list(s.overdue), violations=list(s.violations), model_errors=list(s.model_errors))
            v1_live = C.accepting_reachable(g, snap.marking)
            tr_own, own_ts, own_res = T.translate_tsr(up.rho, w[k:], ts[k:] if ts else None, wres[k:], None)
            own = tr_own.actions
            res = {st: migrate(snap, g, p_old.mapping, p_old.harness, gp, p_new.mapping, p_new.harness, up.rho,
                               up.eta, st) for st in ENGINE_STRATS}
            if res["S0"].session is not None:
                res["S0"].session.last_time = now if ts else None      # migration at the cut time (fake clock)
            res["S4"] = R3.s4(res["S2"], identical, snap.marking)
            u_t = list(res["S2"].timed_word or [])
            rp = gp.replay(u_t)
            replayable = bool(res["S2"].replayable)
            missed_hist = (not rp.ok) and rp.failed_at is not None and rp.failed_at < len(u_t) \
                and u_t[rp.failed_at] == TICK
            ref_m = rp.marking if replayable else None
            s2_ok = res["S2"].status == "migrated"
            s2_own_ok = None
            if s2_ok:
                ro2 = T.treplay(new_dir, own, own_ts, start=res["S2"].session, start_time=now, results=own_res)
                s2_own_ok = not ro2.denied
            for st, r in res.items():
                c = agg[st]
                c["cuts"] += 1
                c["replayable"] += int(replayable)
                c["deadline_missed_in_history"] += int(missed_hist)
                if r.status != "migrated":
                    c["non_migratable"] += 1
                    c["refused_liveness"] += int(r.status == "refused_liveness")
                    c["non_migratable_outcome"] += int("(outcome event)" in (r.reason or ""))
                    c["missed_history_quarantined"] += int(missed_hist)
                    continue
                c["migrated"] += 1
                c["missed_history_migrated"] += int(missed_hist)
                if st not in ("S2", "S4") and not s2_ok:
                    c["silent_migration"] += 1
                if r.obligations_lost:
                    c["obligations_lost"] += 1
                    c["obligations_lost_events"] += len(r.obligations_lost)
                if r.spurious_blocks:
                    c["spurious_blocks"] += 1
                    c["spurious_blocks_events"] += len(r.spurious_blocks)
                if not r.live:
                    c["not_live"] += 1
                    c["deadlock_introduced"] += int(v1_live)
                if ref_m is not None:
                    inf, longer = deadline_dropped(gp, ref_m, r.marking)
                    if inf or longer:
                        c["deadline_dropped"] += 1
                        c["deadline_dropped_events"] += inf + longer
                        c["deadline_dropped_inf"] += int(inf > 0)
                        c["deadline_dropped_longer"] += int(longer > 0)
                start = r.session
                ro = T.treplay(new_dir, own, own_ts, start=start, start_time=now, results=own_res)
                c["model_errors_own"] += int(bool(ro.model_errors))
                if not ro.denied:
                    c["accepted_own"] += int(ro.accepting and not ro.missed)
                    v_own, complete_own = ro.word, ro.accepting and not ro.missed
                else:
                    if s2_own_ok:
                        c["spurious_block_own"] += 1
                    rpre = T.treplay(new_dir, own[:ro.denied[0]], own_ts[:ro.denied[0]] if own_ts else None,
                                     start=start, start_time=now, results=own_res[:ro.denied[0]])
                    v_own, complete_own = rpre.word, False
                c["deadline_missed_cont_own"] += int(bool(ro.missed))
                viol, why = R3.check_viol(gp, g, eta, u_t, v_own, complete_own)
                c["violations_admitted_own"] += int(viol)
                c["unsafe_steps_admitted_own"] += int(viol and "R(" in why)
                rng = random.Random(C.stable_seed("trq3r", pid, si, k, st))
                vr, _, acc_r, missed_r = rand_cont_t(gp, cat2, r.marking, rng, steps_mode, new_dir)
                c["accepted_rand"] += int(acc_r)
                c["deadline_missed_cont_rand"] += int(missed_r)
                viol_r, why_r = R3.check_viol(gp, g, eta, u_t, vr, acc_r)
                c["violations_admitted_rand"] += int(viol_r)
                c["unsafe_steps_admitted_rand"] += int(viol_r and "R(" in why_r)
                c["violations_admitted"] += int(viol or viol_r)
                if (viol or viol_r) and st == "S2" and cls == "conformant" and len(witnesses) < 20:
                    witnesses.append({"pair": pid, "session_index": si, "cut": k, "u": u_t,
                                      "continuation": v_own if viol else vr, "kind": "own" if viol else "random",
                                      "fails": why if viol else why_r})
        enf1._sessions.pop(sid, None)
        enf1._locks.pop(sid, None)
    rows = []
    for st in STRATS:
        r = {"pair": pid, "domain": domain, "operator": pid.split("/")[1].rsplit("_", 1)[0], "classification": cls,
             "engine_class": engine_cls, "strategy": st, "sessions": len(sessions), "session_source": src,
             "time_source": gp.time_source}
        r.update({m: agg[st][m] for m in METRICS})
        rows.append(r)
    return {"rows": rows, "witnesses": witnesses}


def pair_tasks() -> list[tuple]:
    out = []
    for p in C.discover_pairs(timed=True):
        h = hashlib.sha256()
        for f in [p.upgrade_path] + [d / n for d in (p.old_dir, p.new_dir)
                                     for n in ("harness.json", "spec.dcr.json", "mapping.json")]:
            h.update(f.read_bytes())
        tag = p.pid.replace("/", "_")
        out.append((f"{tag}__{h.hexdigest()[:12]}.json", (p.pid, p.domain, str(p.old_dir), str(p.new_dir),
                                                          str(p.upgrade_path))))
    return out


def tot(rs: list[dict]) -> dict:
    c = Counter()
    for r in rs:
        for m in METRICS:
            c[m] += int(r[m])
    d = dict(c)
    cuts, mig = max(1, c["cuts"]), max(1, c["migrated"])
    d.update(violations_admitted_rate=c["violations_admitted"] / mig, non_migratable_rate=c["non_migratable"] / cuts,
             silent_migration_rate=c["silent_migration"] / cuts, deadline_dropped_rate=c["deadline_dropped"] / mig)
    return d


def table_rows(rows: list[dict]) -> list[dict]:
    out = []
    for st in ("S0", "S1", "S3", "S4", "S2"):
        rs = [r for r in rows if r["strategy"] == st]
        if not rs:
            continue
        d = tot(rs)
        d["strategy"] = STRAT_NAME[st]
        d["refusal_rate"] = f"{d['non_migratable'] / d['cuts']:.3f} ({d['non_migratable']}/{d['cuts']})" if d["cuts"] else "-"
        out.append(d)
    return out


def write_outputs(rows: list[dict], wits: list[dict], n_jobs: int, n_done: int) -> dict:
    import csv
    fields = ["pair", "domain", "operator", "classification", "engine_class", "strategy", "sessions", "session_source",
              "time_source"] + METRICS
    with open(OUT / "timed_rq3_pairs.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in fields})
    S: dict = {"pairs": n_jobs, "pairs_done": n_done, "by_strategy": {}, "population": {}, "by_operator": {},
               "by_domain": {}, "s2_violation_witnesses_conformant": wits}
    for st in STRATS:
        S["by_strategy"][st] = tot([r for r in rows if r["strategy"] == st])
    for pop, classes in POP.items():
        rs = [r for r in rows if r["classification"] in classes]
        s2 = [r for r in rs if r["strategy"] == "S2"]
        S["population"][pop] = {"pairs": len(s2), "pair_sessions": sum(int(r["sessions"]) for r in s2),
                                "cuts": sum(int(r["cuts"]) for r in s2), "rows": table_rows(rs)}
    for op in sorted({r["operator"] for r in rows}):
        for st in STRATS:
            S["by_operator"][f"{op}|{st}"] = tot([r for r in rows if r["operator"] == op and r["strategy"] == st])
    for dom in sorted({r["domain"] for r in rows}):
        for st in STRATS:
            S["by_domain"][f"{dom}|{st}"] = tot([r for r in rows if r["domain"] == dom and r["strategy"] == st])
    C.write_json(OUT / "timed_rq3_metrics.json", S)
    cols = ["strategy", "migrated", "violations_admitted", "obligations_lost", "spurious_blocks", "silent_migration",
            "deadlock_introduced", "deadline_dropped", "deadline_missed_in_history", "missed_history_migrated",
            "missed_history_quarantined", "refusal_rate"]
    L = ["# Timed Session Migration -- Resumption Across Timed Upgrades", "",
         f"Pairs: {n_done}/{n_jobs} timed pairs; up to {CAP} v1t-accepted sessions per domain (seeded; corpus sessions "
         "in steps mode, generated runs of release / coding_agent with synthetic timestamps); every cut k = 1..|w|; "
         f"random continuation of {RAND_LEN} choices. S1 copies elapsed times and deadlines by name without rescaling "
         "(naive baseline). Generated by experiments/offline/timed_rq3.py.", ""]
    for pop in ("A", "B"):
        P = S["population"][pop]
        L += [f"## ({pop}) {'pairs satisfying O1-O4' if pop == 'A' else 'rejected pairs (diagnostic)'}: {P['pairs']} pairs, "
              f"{P['pair_sessions']} pair-sessions, {P['cuts']} cuts", "", C.md_table(P["rows"], cols, 3), ""]
    L += ["## Continuations reaching an expired deadline (detected by the enforcer as deadline_missed; cuts)", "",
          C.md_table([dict(S["by_strategy"][st], strategy=st) for st in STRATS],
                     ["strategy", "deadline_missed_cont_own", "deadline_missed_cont_rand", "deadline_dropped_inf",
                      "deadline_dropped_longer", "accepted_own", "accepted_rand"]), "",
          "## Timed metrics by operator (all pairs)", ""]
    tab = []
    for key, d in S["by_operator"].items():
        op, st = key.split("|")
        if st in ("S1", "S2", "S3", "S0"):
            tab.append(dict(d, operator=op, strategy=st))
    L.append(C.md_table(tab, ["operator", "strategy", "cuts", "migrated", "violations_admitted", "obligations_lost",
                              "deadline_dropped", "deadline_missed_in_history", "missed_history_migrated",
                              "non_migratable"]))
    L += ["", "## By domain", ""]
    tab = []
    for key, d in S["by_domain"].items():
        dom, st = key.split("|")
        tab.append(dict(d, domain=dom, strategy=st))
    L.append(C.md_table(tab, ["domain", "strategy", "cuts", "violations_admitted", "obligations_lost", "deadline_dropped",
                              "deadline_missed_in_history", "non_migratable", "silent_migration"]))
    L += ["", "## S2 violation witnesses on population (A)", ""]
    L += [f"- `{json.dumps(x)}`" for x in wits] or ["- none"]
    (OUT / "timed_rq3_summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    # LaTeX: two populations
    hdr = ["Strategy", "Migr.", "Viol. adm.", "Oblig. lost", "Spur. blocks", "Silent", "Deadlock", "Deadl. dropped",
           "Missed in hist.", "of which migr.", "Refusal rate"]
    tcols = ["strategy", "migrated", "violations_admitted", "obligations_lost", "spurious_blocks", "silent_migration",
             "deadlock_introduced", "deadline_dropped", "deadline_missed_in_history", "missed_history_migrated",
             "refusal_rate"]
    Ltx = ["\\begin{table*}[t]", "\\centering",
           "\\caption{Timed session migration: resumption across timed upgrades (unit: cuts). Deadline dropped: migrated marking with a "
           "pending event whose deadline is missing or longer than in $\\delta(M_0',u)$. Missed in history: the "
           "translated timed history misses a deadline of $G'$ (S2 quarantines; S0/S1/S3 migrate silently). S1 copies "
           f"constants without rescaling. (A): {S['population']['A']['pairs']} pairs, {S['population']['A']['cuts']} cuts; "
           f"(B): {S['population']['B']['pairs']} pairs, {S['population']['B']['cuts']} cuts.}}",
           "\\label{tab:timed-rq3}", "\\small", "\\setlength{\\tabcolsep}{3pt}",
           "\\begin{tabular}{l" + "r" * (len(tcols) - 1) + "}", "\\toprule", " & ".join(hdr) + " \\\\", "\\midrule"]
    for pop in ("A", "B"):
        P = S["population"][pop]
        lab = ("(A) pairs satisfying O1--O4" if pop == "A" else "(B) rejected pairs (diagnostic)")
        Ltx.append(f"\\multicolumn{{{len(tcols)}}}{{l}}{{\\emph{{{lab}: {P['pairs']} pairs, {P['cuts']} cuts}}}} \\\\")
        for r in P["rows"]:
            Ltx.append(" & ".join(C.tex_escape(C.fmt(r.get(c), 0)) for c in tcols) + " \\\\")
        if pop == "A":
            Ltx.append("\\midrule")
    Ltx += ["\\bottomrule", "\\end{tabular}", "\\end{table*}"]
    T.TABLES.mkdir(parents=True, exist_ok=True)
    (T.TABLES / "timed_rq3.tex").write_text("\n".join(Ltx) + "\n", encoding="utf-8")
    return S


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=max(1, min(12, (os.cpu_count() or 2) - 2)))
    ap.add_argument("--fresh", action="store_true")
    a = ap.parse_args()
    PARTS.mkdir(parents=True, exist_ok=True)
    if a.fresh:
        for f in PARTS.iterdir():
            f.unlink()
    t0 = time.time()
    jobs = pair_tasks()
    todo = [j for j in jobs if not (PARTS / j[0]).exists()]
    T.log(f"timed migration start: {len(jobs)} pairs, {len(todo)} to run", "trq3")
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(task, *j[1]): j for j in todo}
        for f in as_completed(futs):
            j = futs[f]
            try:
                res = f.result()
            except Exception as e:
                import traceback
                T.log(f"timed migration task {j[0]} failed: {type(e).__name__}: {e} {traceback.format_exc(limit=3)}", "trq3")
                continue
            (PARTS / j[0]).write_text(json.dumps(res), encoding="utf-8")
            print(f"  done {j[0]} ({time.time()-t0:.0f}s)", flush=True)
    rows, wits, done = [], [], 0
    for j in jobs:
        f = PARTS / j[0]
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            rows += d["rows"]
            wits += d.get("witnesses", [])
            done += 1
    S = write_outputs(rows, wits, len(jobs), done)
    s2 = S["population"]["A"]["rows"][-1]
    T.log(f"timed migration done: {done}/{len(jobs)} pairs; (A) S2 violations_admitted={s2['violations_admitted']} "
          f"refusals={s2['non_migratable']}; S2 witnesses (A)={len(wits)}; {time.time()-t0:.0f}s", "trq3")


if __name__ == "__main__":
    main()
