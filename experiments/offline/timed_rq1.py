"""Timed RQ1 -- admission of timed upgrades: Harnex vs B1-B4 on the timed pairs (bench/pairs/<d>/T_*).

Same metric definitions as rq1_upgrade_checking.py; the differences are only those time forces:
  Harnex  check_upgrade (default: structural shortcut when it applies -- also to timed graphs, comparing the
          timing constants -- else exploration; and full). accept iff conformant /
          conformant_sampled (Harnex_strict: conformant only).
  B1      syntactic diff (tool names and spec JSON equal; timing constants are part of the spec JSON).
  B2      regression gate: N in {10, 50, 200} v1t-accepted sessions (corpus sessions in steps mode; generated runs
          of release / coding_agent with synthetic timestamps, timed_common) translated by rho (a translated action
          keeps its source timestamp) and replayed WITH TIME through the v2 enforcer (fake clock); accept iff all
          are accepted in full: no denial, accepting at the end, and no deadline missed.  Every session carries
          its results (timed_common), translated with rho.translate_results and passed through post_call;
          B3's concrete calls get sampled results whose outcome events are executed (no time step).
  B3      random walks over v2 events AND the time step (tick, shared with G), budget = Harnex wall-clock (x1,
          x10); reject iff a walk whose eta-projected timed word is not in L(G) is found (an event or a tick that
          G does not allow, or G' accepting where G is not).
  B4      Progent-style name-keyed check (every v2 tool exists in v1 with the identical mapping target set).

Output: results/timed/rq1/{timed_rq1_pairs.csv, timed_rq1_summary.md, timed_rq1_metrics.json},
results/tables/timed_rq1.tex. Seeded (common.stable_seed on pair ids); B3 is wall-clock budgeted like the
untimed B3 (its walk counts depend on machine speed).

Usage: py -3.11 experiments/offline/timed_rq1.py
"""
from __future__ import annotations

import argparse
import json
import random
import time
import traceback

import common as C
import rq1_upgrade_checking as U
import timed_common as T
from harnex.dcr import TICK
from harnex.refine import normalize_eta
from harnex.upgrade import check_upgrade

OUT = T.OUT / "rq1"
NS = U.NS
METHODS = U.METHODS
LABEL = U.METHOD_LABEL
FIELDS = [f for f in U.FIELDS if f not in ("real",)] + ["max_delay_new", "max_deadline_new", "B2_missed_fails"]


def b2(p: C.Pair, new, up, traces) -> tuple[dict, str, int]:
    ok_prefix, first_fail, missed_fails = [], "", 0
    merr = 0
    for w, ts, rs in traces:
        tr, ts2, rs2 = T.translate_tsr(up.rho, w, ts, rs, new.harness)
        if not tr.ok:
            ok, reason = False, "translation: " + tr.issues[0]
        else:
            r = T.treplay(str(p.new_dir), tr.actions, ts2, results=rs2)
            ok = r.accepted_in_full
            merr += len(r.model_errors)
            if r.denied:
                reason = r.reasons[0]
            elif r.missed:
                reason = f"deadline missed: {r.missed}"
                missed_fails += 1
            elif not r.accepting:
                reason = "not accepting at end"
            else:
                reason = ""
        if not ok and not first_fail:
            first_fail = reason[:200]
        ok_prefix.append(ok)
    return ({n: ("accept" if all(ok_prefix[:n]) else "reject", len(ok_prefix[:n])) for n in NS}, first_fail,
            missed_fails, merr)


def b3(p: C.Pair, old, new, up, budget_s: float, seed: int) -> tuple[str, int, int, str]:
    """Random walks over v2 events and ticks; reject iff the eta-projected timed word leaves L(G)."""
    g, gp = old.graph, new.graph
    eta = normalize_eta(gp, g, up.eta)
    cat = C.catalog(str(p.new_dir))
    rng = random.Random(seed)
    max_len = 2 * gp.n + 2 + 2 * ((gp.max_deadline or 0) + gp.max_delay)
    walks = steps = 0
    t_end = time.perf_counter() + budget_s
    if gp.accepting(gp.m0) and not g.accepting(g.m0):
        return "reject", 0, 0, "[] (initially accepting)"
    while time.perf_counter() < t_end:
        walks += 1
        mp, m = gp.m0, g.m0
        word: list[str] = []
        for _ in range(max_len):
            en = [e for e in gp.enabled_events(mp) if e == TICK or e in cat.by_event]
            choices = en + (["<tau>"] if cat.tau else [])
            if not choices:
                break
            e = rng.choice(choices)
            steps += 1
            if e == "<tau>":
                continue
            evs = [e]
            if e != TICK:
                a = rng.choice(cat.by_event[e])
                mp = gp.execute(mp, e)
                # outcome step of the concrete call (sampled result, mu' post rules); no time step
                mp, oe = C.apply_outcome(str(p.new_dir), mp, a, C.sample_result(str(p.new_dir), a, rng))
                if oe is not None:
                    evs.append(oe)
            else:
                mp = gp.execute(mp, e)
            bad = False
            for x in evs:
                word.append(x)
                o = TICK if x == TICK else eta.get(x)
                if o is not None:
                    if not g.enabled(m, o) if o != TICK else not g.tick_enabled(m):
                        bad = True
                        break
                    m = g.execute(m, o)
            if bad or (gp.accepting(mp) and not g.accepting(m)):
                return "reject", walks, steps, json.dumps(word)
            if time.perf_counter() >= t_end:
                break
    return "accept", walks, steps, ""


def run_pair(p: C.Pair, traces_cache: dict) -> dict:
    old, new, up = p.load()
    row = {"pair": p.pid, "domain": p.domain, "operator": p.operator, "truth": p.truth or "",
           "variant": p.truth_raw.get("variant", ""), "oracle_class": p.truth_raw.get("oracle_class", ""),
           "events_old": old.graph.n, "events_new": new.graph.n, "relations_new": len(new.graph.relations),
           "tools_old": len(old.harness.tools), "tools_new": len(new.harness.tools),
           "max_delay_new": new.graph.max_delay, "max_deadline_new": new.graph.max_deadline}

    def timed(full: bool, reps: int = 3):
        ts, rep = [], None
        for _ in range(reps):
            t = time.perf_counter()
            rep = check_upgrade(old, new, up, full=full)
            ts.append(time.perf_counter() - t)
        return rep, sorted(ts)[len(ts) // 2]
    rep, t_fast = timed(False)
    full, t_full = timed(True)
    row.update(Harnex="accept" if rep.classification in ("conformant", "conformant_sampled") else "reject",
               Harnex_strict="accept" if rep.classification == "conformant" else "reject",
               harnex_class=rep.classification, harnex_reason=rep.reason[:200], harnex_time_s=t_fast,
               fast_path=rep.fast_path or "", structural_ok=rep.structural[0], structural_reason=rep.structural[1][:200],
               harnex_full_class=full.classification, harnex_full_time_s=t_full,
               product_size=full.stats["product_size"], product_edges=full.stats["product_edges"],
               relax_product_size=full.stats["relax_product_size"], reach_old=full.stats["reach_old"],
               reach_new=full.stats["reach_new"], o1=rep.o1.ok, o2=rep.o2.ok, o3=full.o3.holds, o4=rep.o4.ok,
               warnings=len(rep.warnings))
    row["B1"] = U.b1(old, new)
    row["B4"], row["B4_reason"] = U.b4(old, new)
    key = (p.domain, str(p.old_dir))
    if key not in traces_cache:
        traces_cache[key] = T.timed_sessions(p.domain, p.old_dir, max(NS), "b2")
    traces, src = traces_cache[key]
    t = time.perf_counter()
    res, ff, mf, me = b2(p, new, up, traces)
    row["B2_time_s_200"] = time.perf_counter() - t
    row["B2_source"], row["B2_first_fail_reason"], row["B2_missed_fails"] = src, ff, mf
    row["B2_model_errors"] = me
    for n in NS:
        row[f"B2_{n}"], row[f"B2_n_{n}"] = res[n]
    wit = ""
    for mult in (1, 10):
        dec, walks, steps, w = b3(p, old, new, up, t_fast * mult, C.stable_seed("tb3", p.pid, mult))
        row[f"B3_x{mult}"], row[f"B3_x{mult}_walks"], row[f"B3_x{mult}_steps"] = dec, walks, steps
        wit = wit or w
    row["B3_witness"] = wit[:300]
    return row


def summarize(rows: list[dict]) -> dict:
    S = U.summarize([dict(r, real=False) for r in rows])
    S["admissions_by_operator"] = {}
    for op in sorted({r["operator"] for r in rows}):
        sub = [r for r in rows if r["operator"] == op and not r.get("error")]
        S["admissions_by_operator"][op] = {
            "n": len(sub), "breaking": sum(r["truth"] == "breaking" for r in sub),
            "classes": {c: sum(r["oracle_class"] == c for r in sub) for c in ("conformant", "refused", "relaxation", "incomparable")},
            **{m: sum(r[m] == "accept" for r in sub) for m in METHODS}}
    S["b2_missed_deadline_fails"] = sum(int(r.get("B2_missed_fails") or 0) for r in rows)
    S["b2_rejections_due_to_deadline_only"] = [r["pair"] for r in rows if r.get("B2_200") == "reject"
                                               and str(r.get("B2_first_fail_reason", "")).startswith("deadline missed")]
    return S


def write_outputs(rows: list[dict], S: dict) -> None:
    L = ["# Timed RQ1 -- admission of timed upgrades", "",
         f"Timed pairs: {S['n_pairs']} (labelled: {S['n_labelled']}); positive class = breaking (reject = detection). "
         "Reference specifications: bench/domains/<d>/v1t. Generated by experiments/offline/timed_rq1.py.", "", "## Overall", ""]
    tab = [dict(S["overall"][m], method=LABEL[m]) for m in METHODS]
    L.append(C.md_table(tab, ["method", "n", "tp", "fp", "fn", "tn", "precision", "recall", "f1",
                              "accepted_but_breaking", "rejected_but_preserving"]))
    L += ["", "## Admissions per operator (pairs accepted by each gate / pairs; breaking = ground-truth breaking)", ""]
    tab = []
    for op, d in S["admissions_by_operator"].items():
        x = {"operator": op, "n": d["n"], "breaking": d["breaking"],
             "classes": ", ".join(f"{k} {v}" for k, v in d["classes"].items() if v)}
        x.update({m: f"{d[m]}/{d['n']}" for m in METHODS})
        tab.append(x)
    L.append(C.md_table(tab, ["operator", "n", "breaking", "classes"] + METHODS))
    L += ["", "## Per operator (recall on breaking / rejected_but_preserving)", ""]
    tab = []
    for op in S["by_operator"]:
        d = {"operator": op, "n": S["by_operator"][op]["_n"], "breaking": S["by_operator"][op]["_breaking"]}
        for m in METHODS:
            x = S["by_operator"][op][m]
            d[m] = f"{C.fmt(x['recall'], 2)} / {x['rejected_but_preserving']}"
        tab.append(d)
    L.append(C.md_table(tab, ["operator", "n", "breaking"] + METHODS))
    L += ["", "## Harnex cost and notes", "",
          f"- mean time (default): {S['harnex_mean_time_s']*1000:.2f} ms; full: {S['harnex_full_mean_time_s']*1000:.2f} ms; "
          f"max {S['harnex_max_time_s']*1000:.2f} ms",
          f"- product size: mean {C.fmt(S['product_size_mean'], 1)}, max {C.fmt(S['product_size_max'], 0)}",
          f"- structural fast-path fraction: {C.fmt(S['fast_path_fraction'])} (the shortcut applies to timed graphs too)",
          f"- fast vs full disagreements: {S['fast_full_disagreements'] or 'none'}",
          f"- B2 trace sources (domain:source:N): {', '.join(S['b2_sources'])}",
          f"- B2 replays failing only by a missed deadline: {S['b2_missed_deadline_fails']} session replays; pairs whose "
          f"B2(200) rejection is a missed deadline: {len(S['b2_rejections_due_to_deadline_only'])}",
          f"- errors: {S['errors'] or 'none'}", "", "## Harnex misclassifications vs truth.json", ""]
    L += [f"- {a}: truth={b}, harnex={c} ({d})" for a, b, c, d in S["harnex_misclassified"]] or ["- none"]
    (OUT / "timed_rq1_summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    C.write_json(OUT / "timed_rq1_metrics.json", S)
    # LaTeX
    rows_t = [dict(S["overall"][m], method=LABEL[m]) for m in METHODS]
    cap = (f"Timed RQ1: admission of {S['n_labelled']} timed upgrade pairs (reference specifications with deadlines and delays; "
           f"positive class: breaking). Harnex mean time {S['harnex_mean_time_s']*1000:.1f}\\,ms; structural "
           f"shortcut on {100*S['fast_path_fraction']:.0f}\\% of the pairs, the rest by exploration. B2 replays "
           "v1t-accepted sessions with time.")
    tex = C.tex_table(rows_t, ["method", "precision", "recall", "f1", "accepted_but_breaking", "rejected_but_preserving"],
                      ["Method", "Precision", "Recall", "F1", "Accepted-but-breaking", "Rejected-but-preserving"],
                      cap, "tab:timed-rq1", nd=2)
    rows_o = []
    for op, d in S["admissions_by_operator"].items():
        x = {"operator": op, "n": d["n"], "breaking": d["breaking"]}
        x.update({m: f"{d[m]}/{d['n']}" for m in METHODS})
        rows_o.append(x)
    tex += "\n" + C.tex_table(rows_o, ["operator", "n", "breaking"] + METHODS,
                              ["Operator", "n", "brk."] + [LABEL[m] for m in METHODS],
                              "Timed RQ1 per operator: pairs admitted (accepted) by each gate / pairs.",
                              "tab:timed-rq1ops", star=True)
    T.TABLES.mkdir(parents=True, exist_ok=True)
    (T.TABLES / "timed_rq1.tex").write_text(tex, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    C.add_shard_args(ap)
    a = ap.parse_args()
    global OUT
    out = C.use_out(a)
    if out is not None:
        OUT = out
        T.TABLES = out / "tables"
    OUT.mkdir(parents=True, exist_ok=True)
    parts = OUT / "parts"
    pairs = C.discover_pairs(timed=True)
    if a.limit:
        pairs = pairs[:a.limit]
    name = lambda p: p.pid.replace("/", "_") + ".json"
    sharded = a.shard is not None or a.merge
    if a.merge:
        C.require_parts(parts, [name(p) for p in pairs])
    if sharded:
        parts.mkdir(parents=True, exist_ok=True)
    todo = [] if a.merge else C.take_shard(pairs, a)
    T.log(f"timed RQ1 start: {len(todo)} of {len(pairs)} timed pairs", "trq1")
    rows, cache = [], {}
    t0 = time.time()
    for k, p in enumerate(todo):
        if sharded and (parts / name(p)).exists():
            continue
        try:
            row = run_pair(p, cache)
        except Exception as e:
            row = {"pair": p.pid, "domain": p.domain, "operator": p.operator, "truth": p.truth or "",
                   "error": f"{type(e).__name__}: {e}"[:300]}
            T.log(f"timed RQ1 error on {p.pid}: {traceback.format_exc(limit=3)}", "trq1")
            FAILED.append(p.pid)
            if sharded:                               # no part file: the merge then fails and a rerun retries it
                continue
        row["hash"] = U.pair_hash(p)
        rows.append(row)
        if sharded:                                   # one part file per upgrade, values as the CSV stores them
            (parts / name(p)).write_text(json.dumps({k2: C._fmt(row.get(k2)) for k2 in FIELDS}), encoding="utf-8")
        if k % 25 == 0:
            print(f"  {k+1}/{len(todo)} {p.pid} {time.time()-t0:.0f}s", flush=True)
    if a.shard is not None:
        T.log(f"timed RQ1 shard {a.shard} of {a.of} done: {len(todo)} upgrades, {time.time()-t0:.0f}s", "trq1")
        return
    if a.merge:
        rows = [json.loads((parts / name(p)).read_text(encoding="utf-8")) for p in pairs]
    import csv
    with open(OUT / "timed_rq1_pairs.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: C._fmt(r.get(k)) for k in FIELDS})
    rows = C.read_csv(OUT / "timed_rq1_pairs.csv")
    S = summarize(rows)
    write_outputs(rows, S)
    T.log(f"timed RQ1 done: {len(rows)} pairs; Harnex P/R={C.fmt(S['overall']['Harnex']['precision'])}/"
          f"{C.fmt(S['overall']['Harnex']['recall'])}; B2_200 R={C.fmt(S['overall']['B2_200']['recall'])}; "
          f"B4 R={C.fmt(S['overall']['B4']['recall'])}; {time.time()-t0:.0f}s", "trq1")


FAILED: list[str] = []


if __name__ == "__main__":
    main()
    if FAILED:  # a task that raised must fail the run, so that a scheduler does not record it as finished
        raise SystemExit(f"{len(FAILED)} task(s) failed: {FAILED[:5]}")
