"""Timed session migration -- resumption of in-flight sessions across TIMED upgrades (bench/pairs/<d>/T_*), strategies S0-S4.

Same protocol, judgement and counters as rq3_migration.py (history category, the two reference histories and the
definition of a violation: cut_eval.py), with time:
  sessions   v1t-accepted sessions (at most 300 per domain, seeded): corpus sessions in steps mode (no
             timestamps), generated runs of release / coding_agent with synthetic timestamps (timed_common). Every
             cut k = 1..|w| is migrated with S0 reset, S1 copy-by-name (copies elapsed times and deadlines by event
             name WITHOUT rescaling: the naive baseline), S2 checked replay, S3 unchecked replay (time passes with
             advance, missed deadlines reported, never refused), S4 refuse-unless-identical.
  observation time of a cut: the clock value of the hook that recorded the result of step k, that is the
             timestamp of step k (generated runs; the result of a step arrives at the step's own timestamp) or the
             constant 0 (corpus sessions in steps mode, where time is counted in events and the clock is not
             read).  Every strategy is run with now = that value, and the migrated session keeps the time origin
             and the grid of the old session, so no time passes between the last hook and the migration and the
             continuation's time steps are counted on the same grid by every strategy.
  references the old side is alpha_mu(w, t) in the convention of G (the old monitor's timed word); the new side
             is u_t, the translated history with its time steps, when the whole history translates.
  own / rand continuations: the session's own remaining steps (translated by rho, with the times
             Correspondence.translate_history gives them) through the migrated enforcer under a fake clock; a
             seeded random 5-choice continuation over the events the migrated marking enables, plus the time step
             (timestamps: a free choice when enabled; steps: one tick after every event). The abstract
             continuation is a timed word (events and the ticks actually applied).
  violations_admitted: cut_eval.judge on timed words. A continuation that reaches an expired deadline (time
             cannot be refused) is cut at the miss and counted in deadline_missed_cont_* (the enforcer reports it
             as a deadline_missed violation).
  obligations_lost / spurious_blocks / silent_migration / non_migratable (refused) / deadlock_introduced (not_live):
             as in rq3_migration.py (timed markings; obligations compared on bits).
  deadline_dropped (timed): migrated cut whose marking has an included pending event with no deadline although the
             reference delta(M0', u_t) gives it a finite one, or a longer deadline than the reference (only defined
             when u_t is a run; events pending in both markings).
  deadline_missed_in_history (timed): the history translates and u_t is not a run of G' because a time step is
             forbidden by a deadline. S2 refuses these cuts (missed_history_quarantined); S0/S1/S3 migrate them
             silently (missed_history_migrated).
Outcomes: sessions carry their results (timed_common); the v1t session is built with the post-call hook (cut k =
             after step k and its result), migrate() replays the outcome events, the own continuation is replayed
             with its translated results, the random one samples a result per call.
Populations: (A) pairs satisfying O1-O4 (engine conformant / conformant_sampled), (B) rejected pairs.

Output: results/timed/rq3/{timed_rq3_pairs.csv (upgrade x strategy), timed_rq3_categories.csv (upgrade x strategy
x history category), timed_rq3_summary.md, timed_rq3_metrics.json, parts/}, results/tables/timed_rq3.tex.
Usage: py -3.11 experiments/offline/timed_rq3.py [--workers N] [--fresh]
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
import cut_eval as CE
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
METRICS = R3.METRICS + ["deadline_dropped", "deadline_dropped_events", "deadline_dropped_inf", "deadline_dropped_longer",
                        "deadline_missed_in_history", "missed_history_migrated", "missed_history_quarantined",
                        "deadline_missed_cont_own", "deadline_missed_cont_rand"]
CATS = CE.CATS
POP = {"A": ("conformant",), "B": ("refused", "relaxation", "incomparable")}
STRAT_NAME = {"S0": "S0 reset", "S1": "S1 copy-by-name (no rescaling)", "S2": "S2 checked timed replay (ours)",
              "S3": "S3 unchecked replay", "S4": "S4 refuse unless identical"}


def deadline_dropped(gp, rm, mm) -> tuple[int, int]:
    """(# events with no deadline in mm but finite in rm, # events with a longer deadline in mm), over events
    included-pending in both markings."""
    both = (rm.re & rm.inc) & (mm.re & mm.inc)
    inf = longer = 0
    if len(rm.dl) < gp.n or len(mm.dl) < gp.n:  # G' has no deadlines (untimed marking): nothing can be dropped
        return 0, 0
    for i in range(gp.n):
        if (both >> i) & 1:
            rd, md = rm.dl[i], mm.dl[i]
            if rd is not None:
                if md is None:
                    inf += 1
                elif md > rd:
                    longer += 1
    return inf, longer


def rand_cont_t(gp, cat: C.Catalog, m, rng: random.Random, steps_mode: bool, path: str | None = None,
                info: dict | None = None):
    """Seeded random continuation (events, the time step, tau calls); every concrete call gets a sampled result
    whose outcome event (mu' post rules of bundle path) follows it without a time step (steps mode: after the
    call's tick, where the enforcer records it).  ``info['spec_error']`` is set when an outcome event was applied
    by force (the monitor reports a specification error there)."""
    word: list[str] = []
    missed = False

    def note(before, o) -> None:
        if info is not None and o is not None and not gp.enabled(before, o):
            info["spec_error"] = True
    for _ in range(RAND_LEN):
        en = [e for e in gp.enabled_events(m) if e != TICK and e in cat.by_event]
        choices = en + (["<tau>"] if cat.tau else []) + (["<tick>"] if not steps_mode and gp.tick_enabled(m) else [])
        if not choices:
            break
        e = rng.choice(choices)
        if e == "<tau>":
            if path is not None:
                a = rng.choice(cat.tau)
                before = m
                m, o = C.apply_outcome(path, m, a, C.sample_result(path, a, rng))
                note(before, o)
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
            before = m
            m, o = C.apply_outcome(path, m, a, r)
            note(before, o)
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
    agg = {s: {} for s in STRATS}                       # strategy -> history category -> counters
    witnesses: list[dict] = []
    for si, (w, ts, wres) in enumerate(sessions):
        sid = f"m{si}"
        enf1.put_session(Session(sid, g.m0, spec=g.name))
        for k in range(1, len(w) + 1):
            now = ts[k - 1] if ts else 0.0                       # observation time of the cut (see the module text)
            clk.t = now
            d, dp = C.feed(enf1, sid, w[k - 1], wres[k - 1])     # the cut follows step k and its result
            assert d.allow and not d.missed and not (dp is not None and dp.missed), "session must be accepted by v1t"
            snap = enf1.session(sid).copy()
            v1_live = C.accepting_reachable(g, snap.marking)
            tr_own, own_ts, own_res = T.translate_tsr(up.rho, w[k:], ts[k:] if ts else None, wres[k:], None)
            own = tr_own.actions
            res = {st: migrate(snap, g, p_old.mapping, p_old.harness, gp, p_new.mapping, p_new.harness, up.rho,
                               up.eta, st, now=now) for st in ENGINE_STRATS}
            res["S4"] = R3.s4(res["S2"], identical, snap)
            ref = CE.cut_ref(g, gp, res["S2"], res["S3"])
            assert ref.mg == snap.marking, "the old monitor's marking is not the forced replay of its timed history"
            legacy = CE.legacy_flags(g, gp, eta, ref)
            ref_live = C.accepting_reachable(gp, ref.mref) if ref.u_run else None
            missed_hist = False
            if ref.translated and not ref.u_run:
                rp = gp.replay(ref.u)
                missed_hist = rp.failed_at is not None and rp.failed_at < len(ref.u) and ref.u[rp.failed_at] == TICK
            lref = CE.legacy_ref(g, gp, eta, ref, ref_live)
            s2_own_ok = None
            if ref.cat == CE.FINE:
                ro2 = T.treplay(new_dir, own, own_ts, start=res["S2"].session, start_time=now, results=own_res)
                s2_own_ok = not ro2.denied
            elif lref.s2_migrates:
                # the earlier S2 migrated this cut to delta(M0', u_t): its continuations, judged by the earlier rule
                c = agg["S2"].setdefault(ref.cat, Counter())
                c["legacy_migrated"] += 1
                ls = res["S3"].session.copy()             # the session's clock at t, with the reference marking
                ls.marking, ls.overdue = ref.mref, []
                lo = T.treplay(new_dir, own, own_ts, start=ls, start_time=now, results=own_res)
                if lo.denied:
                    lv = T.treplay(new_dir, own[:lo.denied[0]], own_ts[:lo.denied[0]] if own_ts else None,
                                   start=ls, start_time=now, results=own_res[:lo.denied[0]]).word
                    lc = False
                else:
                    lv, lc = lo.word, lo.accepting and not lo.missed
                lvr, _, lacc, _ = rand_cont_t(gp, cat2, ref.mref, random.Random(C.stable_seed("trq3r", pid, si, k, "S2")),
                                              steps_mode, new_dir)
                c["legacy_violations_admitted"] += int(CE.legacy_violation(g, gp, eta, lref, lv, lc)
                                                       or CE.legacy_violation(g, gp, eta, lref, lvr, lacc))
            for st, r in res.items():
                c = agg[st].setdefault(ref.cat, Counter())
                c["deadline_missed_in_history"] += int(missed_hist)
                if not R3.count_cut(c, r, ref, st, v1_live, legacy, ref_live):
                    c["missed_history_quarantined"] += int(missed_hist)
                    continue
                c["missed_history_migrated"] += int(missed_hist)
                if ref.mref is not None:
                    inf, longer = deadline_dropped(gp, ref.mref, r.marking)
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
                    se_own = R3.spec_error(ro.model_errors)
                else:
                    if s2_own_ok:
                        c["spurious_block_own"] += 1
                    rpre = T.treplay(new_dir, own[:ro.denied[0]], own_ts[:ro.denied[0]] if own_ts else None,
                                     start=start, start_time=now, results=own_res[:ro.denied[0]])
                    v_own, complete_own = rpre.word, False
                    se_own = R3.spec_error(rpre.model_errors)
                c["deadline_missed_cont_own"] += int(bool(ro.missed))
                d_own = CE.judge(ref, g, gp, p_old.mapping, eta, v_own, complete_own)
                rng = random.Random(C.stable_seed("trq3r", pid, si, k, st))
                info_r: dict = {}
                vr, _, acc_r, missed_r = rand_cont_t(gp, cat2, r.marking, rng, steps_mode, new_dir, info_r)
                c["accepted_rand"] += int(acc_r)
                c["deadline_missed_cont_rand"] += int(missed_r)
                d_rand = CE.judge(ref, g, gp, p_old.mapping, eta, vr, acc_r)
                c["legacy_violations_admitted"] += int(CE.legacy_violation(g, gp, eta, lref, v_own, complete_own)
                                                       or CE.legacy_violation(g, gp, eta, lref, vr, acc_r))
                if R3.count_violation(c, d_own, d_rand, se_own, bool(info_r.get("spec_error"))) \
                        and st == "S2" and cls == "conformant" \
                        and len(witnesses) < 20:
                    dv = d_own if d_own.viol else d_rand
                    witnesses.append({"pair": pid, "session_index": si, "cut": k, "category": ref.cat, "u": ref.u,
                                      "alpha_old": ref.old_word,
                                      "continuation": v_own if d_own.viol else vr,
                                      "kind": "own" if d_own.viol else "random", "fails": dv.why})
        enf1._sessions.pop(sid, None)
        enf1._locks.pop(sid, None)
    base = {"pair": pid, "domain": domain, "operator": pid.split("/")[1].rsplit("_", 1)[0], "classification": cls,
            "engine_class": engine_cls, "sessions": len(sessions), "session_source": src,
            "time_source": gp.time_source}
    rows, cat_rows = R3.rows_of(agg, base, METRICS, STRATS)
    return {"rows": rows, "cat_rows": cat_rows, "witnesses": witnesses}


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


def render(out=None, tables=None) -> dict:
    """Summary, metrics and LaTeX table again from timed_rq3_pairs.csv and timed_rq3_categories.csv alone (the
    S2 witnesses and the pair counts are taken from the metrics file of the run)."""
    out = OUT if out is None else out
    old = json.loads((out / "timed_rq3_metrics.json").read_text(encoding="utf-8"))
    rows = C.read_csv(out / "timed_rq3_pairs.csv")
    cat_rows = C.read_csv(out / "timed_rq3_categories.csv")
    return write_outputs(rows, old.get("s2_violation_witnesses_conformant", []), old["pairs"], old["pairs_done"],
                         cat_rows, out, tables)


def write_outputs(rows: list[dict], wits: list[dict], n_jobs: int, n_done: int, cat_rows: list[dict] = (),
                  OUT=OUT, tables=None) -> dict:
    import csv
    tables = T.TABLES if tables is None else tables
    fields = ["pair", "domain", "operator", "classification", "engine_class", "strategy", "sessions", "session_source",
              "time_source"] + METRICS
    with open(OUT / "timed_rq3_pairs.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in fields})
    cfields = fields[:6] + ["category"] + fields[6:]
    with open(OUT / "timed_rq3_categories.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cfields)
        w.writeheader()
        for r in cat_rows:
            w.writerow({k: r.get(k) for k in cfields})
    S: dict = {"pairs": n_jobs, "pairs_done": n_done, "by_strategy": {}, "population": {}, "by_operator": {},
               "by_domain": {}, "s2_violation_witnesses_conformant": wits, "population_by_category": {}}
    for pop, classes in POP.items():
        for st in STRATS:
            for cat in CATS:
                rs = [r for r in cat_rows if r["classification"] in classes and r["strategy"] == st
                      and r["category"] == cat]
                if rs:
                    S["population_by_category"][f"{pop}|{st}|{cat}"] = {m: sum(int(r[m]) for r in rs) for m in METRICS}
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
    L += ["", "## By history category", "",
          "History category = outcome code of checked replay on the cut (cut_eval.py); mutually exclusive.", ""]
    tab = []
    for key, d in S["population_by_category"].items():
        pop, st, cat = key.split("|")
        tab.append(dict(d, population=pop, strategy=st, category=cat))
    L.append(C.md_table(tab, ["population", "strategy", "category", "cuts", "migrated", "non_migratable",
                              "silent_migration", "violations_admitted", "viol_old_side", "viol_new_side",
                              "viol_history", "obligations_lost", "spurious_blocks", "deadline_dropped", "not_live"]))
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
           "translated timed history misses a deadline of $G'$ (S2 refuses; S0/S1/S3 migrate silently). Silent: "
           "cuts a strategy continues although checked replay refuses them. S1 copies "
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
    tables.mkdir(parents=True, exist_ok=True)
    (tables / "timed_rq3.tex").write_text("\n".join(Ltx) + "\n", encoding="utf-8")
    return S


FAILED: list[str] = []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=max(1, min(12, (os.cpu_count() or 2) - 2)))
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--render-only", action="store_true", help="summary and table again from the CSV files")
    C.add_shard_args(ap)
    a = ap.parse_args()
    global OUT, PARTS
    out = C.use_out(a)
    tables = None
    if out is not None:
        OUT, PARTS, tables = out, out / "parts", out / "tables"
    if a.render_only:
        render(OUT, tables)
        return
    PARTS.mkdir(parents=True, exist_ok=True)
    if a.fresh and not a.merge:
        for f in PARTS.iterdir():
            f.unlink()
    t0 = time.time()
    jobs = pair_tasks()
    if a.merge:
        C.require_parts(PARTS, [j[0] for j in jobs])
    todo = [j for j in C.take_shard(jobs, a) if not (PARTS / j[0]).exists()]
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
                FAILED.append(j[0])
                continue
            (PARTS / j[0]).write_text(json.dumps(res), encoding="utf-8")
            print(f"  done {j[0]} ({time.time()-t0:.0f}s)", flush=True)
    if a.shard is not None:
        T.log(f"timed migration shard {a.shard} of {a.of} done: {len(todo)} upgrades, {time.time()-t0:.0f}s", "trq3")
        return
    rows, cat_rows, wits, done = [], [], [], 0
    for j in jobs:
        f = PARTS / j[0]
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            rows += d["rows"]
            cat_rows += d.get("cat_rows", [])
            wits += d.get("witnesses", [])
            done += 1
    S = write_outputs(rows, wits, len(jobs), done, cat_rows, OUT, tables)
    s2 = S["population"]["A"]["rows"][-1]
    T.log(f"timed migration done: {done}/{len(jobs)} pairs; (A) S2 violations_admitted={s2['violations_admitted']} "
          f"refusals={s2['non_migratable']}; S2 witnesses (A)={len(wits)}; {time.time()-t0:.0f}s", "trq3")


if __name__ == "__main__":
    main()
    if FAILED:  # a task that raised must fail the run, so that a scheduler does not record it as finished
        raise SystemExit(f"{len(FAILED)} task(s) failed: {FAILED[:5]}")
