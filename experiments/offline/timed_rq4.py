"""Timed overhead -- cost of timed checking (same metric definitions as rq4_cost.py where they apply).

1. Per timed pair (bench/pairs/<d>/T_*): full check time (median of 3), product size (state pairs), reach sizes,
   certificate size (pairs, bytes), generation and verification time (check_upgrade(full=True, certificate=True)).
   Share decided by the structural shortcut (default check; the engine applies it to timed graphs when the
   relations among old events match including their constants) vs by exploration; soundness of every shortcut
   decision is checked against the full product check (O3).
2. Extra cost relative to the untimed pairs of the same domains: the untimed generated pairs are re-checked in the
   same run (full check, median of 3), per-domain medians of time and product size, ratio timed / untimed.
3. State growth: reach(v1) vs reach(v1t) per domain, and reach of v1t with every timing constant set to c in
   {1, 2, 3} (deadlines and delays alike); reach / product size of the timed pairs grouped by their largest constant.
4. Enforcer check-and-execute latency, v1 vs v1t bundles, on the same workload (per domain up to 200 sessions:
   v1t-accepted corpus sessions in steps mode, generated runs with synthetic timestamps; fake clock).

Output: results/timed/rq4/{timed_rq4_pairs.csv, timed_rq4_summary.md, timed_rq4_metrics.json},
results/tables/timed_rq4.tex.  Usage: py -3.11 experiments/offline/timed_rq4.py
"""
from __future__ import annotations

import copy
import csv
import json
import statistics
import time
from collections import defaultdict

import common as C
import rq4_cost as R4
import timed_common as T
from harnex.dcr import graph_from_json, reachable
from harnex.enforcer import Enforcer
from harnex.upgrade import check_upgrade

OUT = T.OUT / "rq4"
DOMAINS = ["tau2_airline", "tau2_retail", "sopbench_bank", "sopbench_hotel", "agentdojo_banking", "release",
           "agentdojo_slack", "agentdojo_workspace", "tau2_telecom", "coding_agent"]


def med_time(old, new, up, reps: int = 3) -> tuple[float, object]:
    ts, rep = [], None
    for _ in range(reps):
        t = time.perf_counter()
        rep = check_upgrade(old, new, up, full=True)
        ts.append(time.perf_counter() - t)
    return sorted(ts)[len(ts) // 2], rep


def pair_rows(timed: bool) -> list[dict]:
    rows = []
    pairs = [p for p in C.discover_pairs(timed=timed, include_real=False) if p.domain in DOMAINS]
    for p in pairs:
        old, new, up = p.load()
        t, rep = med_time(old, new, up)
        st = rep.stats
        td = time.perf_counter()
        drep = check_upgrade(old, new, up)                 # default check: shortcut when it applies
        td = time.perf_counter() - td
        row = {"pair": p.pid, "domain": p.domain, "operator": p.operator, "timed": timed, "truth": p.truth,
               "classification": rep.classification, "default_classification": drep.classification,
               "fast_path": drep.fast_path or "", "structural_ok": drep.structural[0],
               "structural_reason": drep.structural[1][:160], "default_check_ms": 1000 * td, "check_ms": 1000 * t,
               "product_size": st["product_size"], "relax_product_size": st.get("relax_product_size"),
               "reach_old": st["reach_old"], "reach_new": st["reach_new"],
               "max_delay_new": new.graph.max_delay, "max_deadline_new": new.graph.max_deadline}
        if timed:
            row["shortcut_sound"] = None if row["fast_path"] != "structural" else bool(rep.o3.holds)
            cr = check_upgrade(old, new, up, full=True, certificate=True)
            cs = cr.stats
            row.update(cert_pairs=cs.get("cert_pairs"), cert_bytes=cs.get("cert_bytes"),
                       cert_gen_ms=1000 * cs["cert_gen_seconds"] if cs.get("cert_gen_seconds") is not None else None,
                       cert_verify_ms=1000 * cs["cert_verify_seconds"] if cs.get("cert_verify_seconds") is not None else None,
                       cert_verified=cs.get("cert_verified"))
        rows.append(row)
    return rows


def with_constant(spec: dict, c: int) -> dict:
    s = copy.deepcopy(spec)
    for r in s["relations"]:
        if "delay" in r:
            r["delay"] = c
        if "deadline" in r:
            r["deadline"] = c
    return s


def state_growth() -> list[dict]:
    out = []
    for d in DOMAINS:
        s1 = json.loads((C.BENCH / "domains" / d / "v1" / "spec.dcr.json").read_text(encoding="utf-8"))
        st = json.loads((T.v1t_dir(d) / "spec.dcr.json").read_text(encoding="utf-8"))
        g1, gt = graph_from_json(s1), graph_from_json(st)
        row = {"domain": d, "time_source": gt.time_source, "max_delay": gt.max_delay, "max_deadline": gt.max_deadline,
               "n_delays": sum(1 for r in gt.relations if r.delay), "n_deadlines": sum(1 for r in gt.relations if r.deadline is not None),
               "reach_v1": len(reachable(g1)), "reach_v1t": len(reachable(gt))}
        row["growth"] = row["reach_v1t"] / row["reach_v1"]
        for c in (1, 2, 3):
            row[f"reach_c{c}"] = len(reachable(graph_from_json(with_constant(st, c))))
        out.append(row)
    return out


def latency(max_sessions: int = 200) -> dict:
    res = {}
    for d in DOMAINS:
        sess, src = T.timed_sessions(d, T.v1t_dir(d), max_sessions, "b2")
        for ver in ("v1", "v1t"):
            b = C.bundle(str(C.BENCH / "domains" / d / ver))
            clk = T.FakeClock()
            enf = Enforcer(b.graph, b.mapping, b.harness, clock=clk)
            lat = []
            post = []
            for i, (w, ts, rs) in enumerate(sess):
                sid = f"l{i}"
                for k, a in enumerate(w):
                    clk.t = ts[k] if ts else 0.0
                    t = time.perf_counter_ns()
                    dec = enf.pre_tool_use(sid, a)
                    lat.append((time.perf_counter_ns() - t) / 1000.0)
                    if dec.allow and isinstance(a, C.Call) and enf.mapping.post_rules:   # the call's result
                        t = time.perf_counter_ns()
                        if rs[k] is None:
                            enf.close_without_result(sid)
                        else:
                            enf.post_call(sid, a, rs[k])
                        post.append((time.perf_counter_ns() - t) / 1000.0)
                enf._sessions.pop(sid, None)
                enf._locks.pop(sid, None)
            res[f"{d}|{ver}"] = R4.stats(lat)
            POST_LAT[f"{d}|{ver}"] = R4.stats(post)
    return res


POST_LAT: dict = {}          # post-call (result) latency per domain|version, filled by latency()


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else float("nan")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    T.log("timed overhead start", "trq4")
    trows = pair_rows(True)
    urows = pair_rows(False)
    fields = list(dict.fromkeys(k for r in trows + urows for k in r))
    with open(OUT / "timed_rq4_pairs.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in trows + urows:
            w.writerow({k: C._fmt(r.get(k)) for k in fields})
    growth = state_growth()
    lat = latency()
    ok = [r for r in trows if r.get("cert_pairs") is not None]
    S: dict = {
        "timed_pairs": len(trows), "untimed_pairs_same_domains": len(urows),
        "decided_by_exploration": sum(1 for r in trows if r["fast_path"] != "structural"),
        "decided_by_shortcut": sum(1 for r in trows if r["fast_path"] == "structural"),
        "shortcut_share_timed": (sum(1 for r in trows if r["fast_path"] == "structural") / len(trows)) if trows else float("nan"),
        "shortcut_share_untimed": (sum(1 for r in urows if r["fast_path"] == "structural") / len(urows)) if urows else float("nan"),
        "shortcut_by_operator": {op: f"{sum(1 for r in trows if r['operator'] == op and r['fast_path'] == 'structural')}/"
                                     f"{sum(1 for r in trows if r['operator'] == op)}"
                                 for op in sorted({r['operator'] for r in trows})},
        "default_vs_full_disagreements": [r["pair"] for r in trows + urows
                                          if r["default_classification"] != r["classification"]],
        "default_check_ms_timed": R4.stats([r["default_check_ms"] for r in trows]),
        "shortcut_unsound": [r["pair"] for r in trows if r.get("fast_path") == "structural" and not r.get("shortcut_sound")],
        "check_ms_timed": R4.stats([r["check_ms"] for r in trows]),
        "check_ms_untimed": R4.stats([r["check_ms"] for r in urows]),
        "product_timed": R4.stats([float(r["product_size"]) for r in trows]),
        "product_untimed": R4.stats([float(r["product_size"]) for r in urows]),
        "certificates": {"with_certificate": len(ok), "verified": sum(bool(r["cert_verified"]) for r in ok),
                         "o3_holds_pairs": len(ok),
                         "cert_pairs": R4.stats([float(r["cert_pairs"]) for r in ok]),
                         "cert_bytes": R4.stats([float(r["cert_bytes"]) for r in ok]),
                         "gen_ms": R4.stats([r["cert_gen_ms"] for r in ok]),
                         "verify_ms": R4.stats([r["cert_verify_ms"] for r in ok]),
                         "verify_over_gen": R4.stats([r["cert_verify_ms"] / r["cert_gen_ms"] for r in ok if r["cert_gen_ms"]])},
        "by_domain": {}, "growth": growth, "latency_us": lat, "post_latency_us": dict(POST_LAT), "by_max_constant": {}}
    for d in DOMAINS:
        tt = [r for r in trows if r["domain"] == d]
        uu = [r for r in urows if r["domain"] == d]
        S["by_domain"][d] = {"timed_pairs": len(tt), "untimed_pairs": len(uu),
                             "timed_check_ms_p50": med([r["check_ms"] for r in tt]),
                             "untimed_check_ms_p50": med([r["check_ms"] for r in uu]),
                             "timed_product_p50": med([r["product_size"] for r in tt]),
                             "untimed_product_p50": med([r["product_size"] for r in uu]),
                             "timed_product_max": max((r["product_size"] for r in tt), default=None),
                             "untimed_product_max": max((r["product_size"] for r in uu), default=None)}
        x = S["by_domain"][d]
        x["time_ratio"] = x["timed_check_ms_p50"] / x["untimed_check_ms_p50"] if x["untimed_check_ms_p50"] else float("nan")
        x["product_ratio"] = x["timed_product_p50"] / x["untimed_product_p50"] if x["untimed_product_p50"] else float("nan")
    grp = defaultdict(list)
    for r in trows:
        grp[max(r["max_delay_new"] or 0, r["max_deadline_new"] or 0)].append(r)
    for c, rs in sorted(grp.items()):
        S["by_max_constant"][str(c)] = {"pairs": len(rs), "reach_new_p50": med([r["reach_new"] for r in rs]),
                                        "reach_new_max": max(r["reach_new"] for r in rs),
                                        "product_p50": med([r["product_size"] for r in rs]),
                                        "check_ms_p50": med([r["check_ms"] for r in rs])}
    C.write_json(OUT / "timed_rq4_metrics.json", S)
    L = ["# Timed Overhead -- Cost of Timed Checking", "", "Generated by experiments/offline/timed_rq4.py.", "",
         f"- timed pairs: {S['timed_pairs']}; decided by the structural shortcut (default check): "
         f"{S['decided_by_shortcut']} ({C.fmt(S['shortcut_share_timed'])}), by exploration: {S['decided_by_exploration']}; "
         f"untimed pairs of the same domains: shortcut share {C.fmt(S['shortcut_share_untimed'])}",
         f"- shortcut per timed operator: {S['shortcut_by_operator']}",
         f"- shortcut soundness: pairs decided by the shortcut whose full product check fails O3: "
         f"{S['shortcut_unsound'] or 'none'}",
         f"- default vs full classification disagreements: {S['default_vs_full_disagreements'] or 'none'}",
         f"- default check time, timed pairs (ms): p50 {C.fmt(S['default_check_ms_timed']['p50'], 2)}, max "
         f"{C.fmt(S['default_check_ms_timed']['max'], 1)}",
         f"- untimed generated pairs of the same domains re-checked in the same run: {S['untimed_pairs_same_domains']}", "",
         "## Check time and product size (full check, median of 3 runs per pair)", "",
         C.md_table([dict(S["check_ms_timed"], what="timed pairs: check (ms)"),
                     dict(S["check_ms_untimed"], what="untimed pairs: check (ms)"),
                     dict(S["product_timed"], what="timed pairs: product size"),
                     dict(S["product_untimed"], what="untimed pairs: product size")],
                    ["what", "n", "mean", "p50", "p95", "p99", "max"], 2), "",
         "## Certificates (timed pairs with O3)", "",
         f"{S['certificates']['with_certificate']} certificates, {S['certificates']['verified']} verified.", "",
         C.md_table([dict(S["certificates"]["cert_pairs"], what="certificate size (pairs)"),
                     dict(S["certificates"]["cert_bytes"], what="certificate size (bytes)"),
                     dict(S["certificates"]["gen_ms"], what="generation (ms)"),
                     dict(S["certificates"]["verify_ms"], what="verification (ms)"),
                     dict(S["certificates"]["verify_over_gen"], what="verify / generate")],
                    ["what", "n", "mean", "p50", "p95", "p99", "max"], 3), "",
         "## Per domain: timed vs untimed pairs (medians)", "",
         C.md_table([dict(v, domain=k) for k, v in S["by_domain"].items()],
                    ["domain", "timed_pairs", "untimed_pairs", "timed_check_ms_p50", "untimed_check_ms_p50", "time_ratio",
                     "timed_product_p50", "untimed_product_p50", "product_ratio", "timed_product_max", "untimed_product_max"], 2), "",
         "## State growth: reach of the reference specifications vs the constants", "",
         "reach_c<k>: v1t with every timing constant (deadline and delay) set to k.", "",
         C.md_table(growth, ["domain", "time_source", "n_delays", "n_deadlines", "max_delay", "max_deadline", "reach_v1",
                             "reach_v1t", "growth", "reach_c1", "reach_c2", "reach_c3"], 2), "",
         "## Timed pairs by largest constant of G'", "",
         C.md_table([dict(v, max_constant=k) for k, v in S["by_max_constant"].items()],
                    ["max_constant", "pairs", "reach_new_p50", "reach_new_max", "product_p50", "check_ms_p50"], 1), "",
         "## Enforcer check-and-execute latency, v1 vs v1t (us per call, same workload, fake clock)", "",
         C.md_table([dict(v, bundle=k) for k, v in lat.items()], ["bundle", "n", "mean", "p50", "p95", "p99", "max"], 1)]
    (OUT / "timed_rq4_summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    # LaTeX
    rows = [{"what": "check, timed pairs (ms)", **S["check_ms_timed"]},
            {"what": "check, untimed pairs, same domains (ms)", **S["check_ms_untimed"]},
            {"what": "product size, timed pairs", **S["product_timed"]},
            {"what": "product size, untimed pairs", **S["product_untimed"]},
            {"what": "certificate size (pairs)", **S["certificates"]["cert_pairs"]},
            {"what": "certificate generation (ms)", **S["certificates"]["gen_ms"]},
            {"what": "certificate verification (ms)", **S["certificates"]["verify_ms"]}]
    tex = C.tex_table(rows, ["what", "n", "p50", "p95", "max"], ["Measure", "n", "p50", "p95", "max"],
                      f"Timed overhead: cost of checking {S['timed_pairs']} timed pairs (structural shortcut on "
                      f"{S['decided_by_shortcut']}, full product exploration measured for all) "
                      f"against {S['untimed_pairs_same_domains']} untimed pairs of the same domains, measured in the "
                      "same run.", "tab:timed-rq4", nd=1)
    tex += "\n" + C.tex_table(growth, ["domain", "reach_v1", "reach_v1t", "reach_c1", "reach_c2", "reach_c3"],
                              ["Domain", "reach(v1)", "reach(v1t)", "all constants 1", "2", "3"],
                              "Timed overhead: reachable markings of the reference specifications without and with timing constants, and "
                              "with every constant set to 1, 2, 3.", "tab:timed-rq4-growth", nd=0)
    T.TABLES.mkdir(parents=True, exist_ok=True)
    (T.TABLES / "timed_rq4.tex").write_text(tex, encoding="utf-8")
    T.log(f"timed overhead done: {S['timed_pairs']} timed pairs, check p50 {S['check_ms_timed']['p50']:.2f} ms vs untimed "
          f"{S['check_ms_untimed']['p50']:.2f} ms; certs {S['certificates']['verified']}/{S['certificates']['with_certificate']}; "
          f"{time.time()-t0:.0f}s", "trq4")


if __name__ == "__main__":
    main()
