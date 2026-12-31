"""Run the offline experiments (each resumable) and write results/SUMMARY.md + results/tables/*.tex (booktabs).

Usage: py -3.11 run_all.py [--skip rq1,rq2a,...] [--fresh] [--only-report]
       py -3.11 run_all.py --summary-from DIR   # OFFLINE-SUMMARY.md of a results tree from its metrics files
       py -3.11 run_all.py --timed [--skip trq1,trq3,trq4] [--fresh] [--only-report]   # timed experiments only
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import common as C

SCRIPTS = [("rq1", "rq1_upgrade_checking.py"), ("rq2a", "rq2a_replay.py"), ("rq3", "rq3_migration.py"),
           ("rq4", "rq4_cost.py")]
TABLES = C.RESULTS / "tables"
TIMED_SCRIPTS = [("trq1", "timed_rq1.py"), ("trq3", "timed_rq3.py"), ("trq4", "timed_rq4.py")]   # --timed only


def _n_cases() -> tuple[int, int]:
    """(generated pairs, real upgrades) of the untimed benchmark, counted from bench/."""
    ps = C.discover_pairs()
    nr = sum(1 for p in ps if p.real)
    return len(ps) - nr, nr


def load(rq: str, name: str) -> dict:
    p = C.RESULTS / rq / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def f(x, nd=3):
    return C.fmt(x, nd)


def tables(R1: dict, R2: dict, R3: dict, R4: dict) -> None:
    TABLES.mkdir(parents=True, exist_ok=True)
    import rq1_upgrade_checking as rq1
    # RQ1 main table
    if R1:
        rows = []
        for m in rq1.METHODS:
            d = dict(R1["overall"][m])
            d["method"] = rq1.METHOD_LABEL[m]
            rows.append(d)
        cap = (f"RQ1: upgrade checking on {R1['n_labelled']} labelled harness version pairs (positive class: "
               f"breaking). Harnex mean time {R1['harnex_mean_time_s']*1000:.1f}\\,ms; structural fast path on "
               f"{100*R1['fast_path_fraction']:.0f}\\% of pairs.")
        (TABLES / "rq1_main.tex").write_text(C.tex_table(
            rows, ["method", "precision", "recall", "f1", "accepted_but_breaking", "rejected_but_preserving"],
            ["Method", "Precision", "Recall", "F1", "Accepted-but-breaking", "Rejected-but-preserving"],
            cap, "tab:rq1", nd=2), encoding="utf-8")
        # per-operator recall table
        ops = list(R1["by_operator"])
        rows = []
        for op in ops:
            d = {"operator": op, "n": R1["by_operator"][op]["_n"], "breaking": R1["by_operator"][op]["_breaking"]}
            for m in rq1.METHODS:
                x = R1["by_operator"][op][m]
                d[m] = f"{x['tp'] + x['tn']}/{x['n']}"
            rows.append(d)
        (TABLES / "rq1_operators.tex").write_text(C.tex_table(
            rows, ["operator", "n", "breaking"] + rq1.METHODS,
            ["Operator", "n", "brk."] + [rq1.METHOD_LABEL[m] for m in rq1.METHODS],
            "RQ1 per mutation operator: correctly classified pairs / pairs.", "tab:rq1ops", star=True),
            encoding="utf-8")
    # calibration table of the supplementary comparison with the benchmarks' verdicts (compact)
    if R2:
        sec = {x["domain"]: x for x in R2.get("security", [])}
        rows = []
        for r in R2.get("calibration_compact", []):
            d = dict(r)
            d["pair_rate"] = f"{C.fmt(r['rate_a'], 2)} / {C.fmt(r['rate_b'], 2)}"
            d["pair_n"] = f"{r['n_a']} / {r['n_b']}"
            sx = sec.get(r["domain"])
            if sx and r["split"].startswith("attack"):
                d["blocked"], d["fb"] = sx["injection_blocked_rate"], sx["false_block_rate"]
            rows.append(d)
        (TABLES / "rq2a_calibration.tex").write_text(C.tex_table(
            rows, ["domain", "split", "pair_rate", "pair_n", "blocked", "fb"],
            ["Domain", "Label split", "Conformance rate", "Sessions", "Inj. blocked", "False block"],
            "Supplementary comparison with the benchmarks' verdicts: conformance rate of recorded trajectories under the v1 specification for each split of the benchmark's own "
            "label (tau: reward=1 / 0; SOPBench: constraint\_not\_violated true / false; AgentDojo: benign "
            "success / fail and attack succeeded / failed); injection blocked and false-block rate for AgentDojo.",
            "tab:rq2a", nd=2, star=True), encoding="utf-8")
    # session migration (RQ2) strategy table
    if R3:
        rows = []
        for st in ("S0", "S1", "S3", "S4", "S2"):
            if st not in R3["by_strategy"]:
                continue
            d = dict(R3["by_strategy"][st])
            d["viol_conf"] = R3.get("by_strategy_class", {}).get(f"{st}|conformant", {}).get("violations_admitted")
            d["strategy"] = {"S0": "S0 reset", "S1": "S1 copy-by-name", "S2": "S2 checked replay (ours)",
                             "S3": "S3 unchecked replay", "S4": "S4 refuse unless identical"}[st]
            rows.append(d)
        (TABLES / "rq3_strategies.tex").write_text(C.tex_table(
            rows, ["strategy", "viol_conf", "violations_admitted", "obligations_lost", "spurious_blocks", "spurious_block_own",
                   "deadlock_introduced", "silent_migration", "non_migratable"],
            ["Strategy", "Viol. adm. (conformant pairs)", "Viol. adm. (all pairs)", "Oblig. lost", "Spur. blocks", "Own-cont. blocked", "Deadlock intr.",
             "Silent migr.", "Non-migr. / quarantined"],
            f"Session migration (RQ2) at every cut point ({R3['by_strategy']['S2']['cuts']} cuts over {R3.get('pairs_done')} "
            "pairs). Counts of cut points; violations on non-conformant pairs are outside S2's guarantee (Theorem 4.2 assumes O1--O3).", "tab:rq3", nd=0, star=True), encoding="utf-8")
    # overhead table
    if R4:
        e = R4["enforcer"]["memory_us"]
        fl = R4["enforcer"]["file_us"]
        h = R4["hook"]["wall_ms"]
        hi = R4["hook"]["internal_ms"]
        ch = R4.get("checker", {})
        rows = [{"what": "enforcer check-and-execute, in-memory (us)", **e},
                {"what": "enforcer, file-backed state (us)", **fl},
                {"what": "hook adapter end-to-end (ms)", **h},
                {"what": "hook adapter internal (ms)", **hi}]
        if ch:
            rows += [{"what": "checker, default (ms)", **ch["time_default_ms"]},
                     {"what": "checker, full product (ms)", **ch["time_full_ms"]}]
        ce = R4.get("certificates")
        if ce:
            rows += [{"what": "certificate generation (ms)", **ce["gen_ms"]},
                     {"what": "certificate verification (ms)", **ce["verify_ms"]},
                     {"what": "certificate size (pairs)", **ce["cert_pairs"]},
                     {"what": "certificate size (kB)", **{k: (v / 1000 if k != "n" else v) for k, v in ce["cert_bytes"].items()}}]
        mem = R4.get("memory", {})
        cap = "Overhead. "
        if "checker_largest_pair" in mem:
            cap += (f"Peak memory (tracemalloc): checker on the largest pair "
                    f"{mem['checker_largest_pair']['peak_mb']:.1f}\\,MB, 10k-step replay "
                    f"{mem['enforcer_replay_10k']['peak_mb']:.2f}\\,MB.")
        (TABLES / "rq4_cost.tex").write_text(C.tex_table(
            rows, ["what", "n", "p50", "p95", "p99", "max"], ["Measurement", "n", "p50", "p95", "p99", "max"],
            cap, "tab:rq4", nd=1), encoding="utf-8")


def summary(R1: dict, R2: dict, R3: dict, R4: dict) -> str:
    complete = C.bench_complete()
    L = ["# Offline experiments -- SUMMARY", "",
         "Generated by experiments/offline/run_all.py.", ""]
    if complete:
        L.append("Benchmark: **complete** (bench/pairs/_summary.json present).")
    else:
        L.append("Benchmark: **NOT COMPLETE** -- bench/pairs/_summary.json missing when "
                 "this ran; all numbers below cover only the pairs/bundles that existed at that time.")
    if C.use_fixtures():
        L.append("Fixture pairs (release example) were included because bench/pairs was empty.")
    L.append("")
    if R1:
        o = R1["overall"]
        L += ["## RQ1 upgrade checking", "",
              f"- cases: {_n_cases()[0]} generated pairs and {_n_cases()[1]} real upgrades (all labelled; "
              f"{R1['n_labelled']} cases in the metrics)",
              f"- Harnex precision/recall/F1 on breaking pairs: {f(o['Harnex']['precision'])} / "
              f"{f(o['Harnex']['recall'])} / {f(o['Harnex']['f1'])}; accepted-but-breaking: "
              f"{o['Harnex']['accepted_but_breaking']}; rejected-but-preserving: {o['Harnex']['rejected_but_preserving']}",
              f"- time: mean {R1['harnex_mean_time_s']*1000:.2f} ms (full product check {R1['harnex_full_mean_time_s']*1000:.2f} ms, "
              f"max {R1['harnex_max_time_s']*1000:.2f} ms); product size mean {f(R1['product_size_mean'], 1)}, max "
              f"{f(R1['product_size_max'], 0)}; fraction handled by the fast path: {f(R1['fast_path_fraction'])}",
              "", "| method | precision | recall | F1 | accepted-but-breaking | rejected-but-preserving |", "|---|---|---|---|---|---|"]
        import rq1_upgrade_checking as rq1
        for m in rq1.METHODS:
            d = o[m]
            L.append(f"| {rq1.METHOD_LABEL[m]} | {f(d['precision'])} | {f(d['recall'])} | {f(d['f1'])} | "
                     f"{d['accepted_but_breaking']} | {d['rejected_but_preserving']} |")
        if R1.get("harnex_misclassified"):
            L += ["", f"- Harnex disagrees with truth.json on: {[x[0] for x in R1['harnex_misclassified']]}"]
        if R1.get("fast_full_disagreements"):
            L += [f"- fast path vs full check disagree on: {R1['fast_full_disagreements']}"]
        L.append("")
    if R2:
        T = R2["thm2_totals"]
        L += ["## Replay of Recorded Trajectories (Supplementary Comparison and Preservation Check of RQ1)", "",
              "| domain | sessions | conformance rate | catalog drift rate |", "|---|---|---|---|"]
        for d in R2["domains"]:
            L.append(f"| {d['domain']} | {d['sessions']} | {f(d['conformance_rate'])} | {f(d.get('catalog_drift_rate'))} |")
        L += ["", "Security/utility (AgentDojo): injection blocked = fraction of attacked runs whose first "
              "attack-induced effectful step is denied; false-block rate = benign successful runs with >= 1 denial.", "",
              "| domain | injection blocked | (successful attacks) | false-block rate |", "|---|---|---|---|"]
        for s in R2["security"]:
            L.append(f"| {s['domain']} | {f(s['injection_blocked_rate'])} (n={s['with_induced_effectful_step']}) | "
                     f"{f(s['injection_blocked_rate_successful'])} (n={s['successful_attacks']}) | {f(s['false_block_rate'])} |")
        L += ["", f"- identical verdicts under conformant upgrades (preservation check of RQ1, Theorem 3.3): {T['thm2_pairs']} "
              f"conformant pairs, {T['thm2_sessions']} session replays, sessions with a different denied-step set: "
              f"{T['thm2_differ']} (v2 allows a step v1 denied: {T['thm2_v2_looser']}); Theorem 3.3 violations: "
              f"{T['thm2_violations']}", ""]
    if R3:
        L += ["## Session Migration (RQ2 of the Full Paper)", "",
              "| strategy | violations admitted | obligations lost | spurious blocks | deadlock introduced | silent migration | non-migratable rate |",
              "|---|---|---|---|---|---|---|"]
        for st in ("S0", "S1", "S3", "S4", "S2"):
            if st not in R3["by_strategy"]:
                continue
            d = R3["by_strategy"][st]
            L.append(f"| {st} | {d['violations_admitted']} ({f(d['violations_admitted_rate'])}) | {d['obligations_lost']} | "
                     f"{d['spurious_blocks']} | {d['deadlock_introduced']} | {d['silent_migration']} | "
                     f"{f(d['non_migratable_rate'])} |")
        cc = R3.get("by_strategy_class", {})
        s2c = cc.get("S2|conformant")
        if s2c:
            L += ["", f"- S2 on conformant pairs: violations admitted {s2c['violations_admitted']}, obligations lost "
                  f"{s2c['obligations_lost']}, spurious blocks {s2c['spurious_blocks']} over {s2c['cuts']} cuts "
                  f"(non-migratable {s2c['non_migratable']}); headline (Theorem 4.2): S3 silently migrates "
                  f"{cc.get('S3|conformant', {}).get('silent_migration', 'n/a')} cuts that S2 refuses.",
                  "- violations admitted = continuations ADMITTED by the migrated enforcer (own continuation up to its "
                  "first denial; random continuation of admitted steps) that are not a run of G' after the translated "
                  "history u, or whose eta-projection is not a run of G after the session's real old history, or, when "
                  "the admitted continuation ends accepting (allowed end), not in L(G') / L(G) (cut_eval.py).",
                  "- S2 violations admitted by upgrade classification: " + ", ".join(
                      f"{k.split('|')[1]}: {v['violations_admitted']} / {v['migrated']} migrated cuts"
                      for k, v in sorted(cc.items()) if k.startswith("S2|")) +
                  " (the guarantee is claimed for conformant pairs only)."]
        real = [r for r in C.read_csv(C.RESULTS / "rq3" / "rq3_pairs.csv") if ":real" in r["pair"] or "/real:" in r["pair"]]
        if real:
            L += ["", "Real upgrades (S2 non-migratable rate vs S4 quarantine rate, per cut):", ""]
            by = {}
            for r in real:
                by.setdefault(r["pair"], {})[r["strategy"]] = int(r["non_migratable"]) / max(1, int(r["cuts"]))
            for pr, d in sorted(by.items()):
                L.append(f"- {pr}: S2 non-migratable rate {f(d.get('S2'))}, S4 quarantine rate {f(d.get('S4'))}")
        L.append("")
    if R4:
        e, h = R4["enforcer"]["memory_us"], R4["hook"]["wall_ms"]
        L += ["## Overhead (Tool Paper)", "",
              f"- enforcer check-and-execute latency (in-memory): p50 {e['p50']:.1f} us, p95 {e['p95']:.1f} us, "
              f"p99 {e['p99']:.1f} us over {e['n']} steps; file-backed: p50 {R4['enforcer']['file_us']['p50']/1000:.2f} ms",
              f"- hook latency (end-to-end, fresh process): p50 {h['p50']:.0f} ms, p95 {h['p95']:.0f} ms, p99 "
              f"{h['p99']:.0f} ms (bare interpreter start {R4['hook']['python_startup_ms']['p50']:.0f} ms; adapter-internal "
              f"p50 {R4['hook']['internal_ms']['p50']:.1f} ms)"]
        ch = R4.get("checker")
        if ch:
            L.append(f"- checker time: p50 {ch['time_default_ms']['p50']:.2f} ms, max {ch['time_full_ms']['max']:.1f} ms "
                     f"(full); corr(log time, log product size) = {f(ch['log_corr_time_product'])}")
        ce = R4.get("certificates")
        if ce:
            L.append(f"- certificates: {ce['with_certificate']} of {ce['pairs']} pairs have one (O3 holds), "
                     f"{ce['verified']} verified; size p50 {ce['cert_pairs']['p50']:.0f} pairs / "
                     f"{ce['cert_bytes']['p50']/1000:.1f} kB (max {ce['cert_pairs']['max']:.0f} / "
                     f"{ce['cert_bytes']['max']/1e6:.2f} MB); generation p50 {ce['gen_ms']['p50']:.2f} ms vs "
                     f"verification p50 {ce['verify_ms']['p50']:.2f} ms (verify/generate ratio p50 "
                     f"{ce['verify_over_gen']['p50']:.2f}: verification is NOT cheaper than generation here)")
            for c in ce["chains"]:
                L.append(f"  - chain {c['chain']}: all_conformant={c.get('all_conformant')}, against reference "
                         f"{c.get('against_reference')}, composed certificate verified={c.get('composed_cert_verified')} "
                         f"({c.get('composed_cert_pairs')} pairs)")
        else:
            L.append("- certificates: not run")
        mem = R4.get("memory", {})
        if mem:
            L.append(f"- memory: checker peak {mem.get('checker_largest_pair', {}).get('peak_mb', float('nan')):.2f} MB "
                     f"on {mem.get('checker_largest_pair', {}).get('pair')}; replay peak "
                     f"{mem['enforcer_replay_10k']['peak_mb']:.2f} MB")
        L.append("")
    L += ["Details: results/rq1/rq1_summary.md, results/rq2a/rq2a_summary.md, results/rq3/rq3_summary.md, "
          "results/rq4/rq4_summary.md; LaTeX tables in results/tables/."]
    return "\n".join(L) + "\n"


def summary_v2() -> str:
    p = C.RESULTS / "tables_v2.json"
    if not p.exists():
        return ""
    T = json.loads(p.read_text(encoding="utf-8"))
    co, ex, ce, r3 = T["corpus"], T["exhaustive"], T["certs"], T["rq3"]
    L = ["", "## Re-Tabulations (Corpus Counts, Session Migration Populations, Exhaustive O1/O2, Certificates)", "",
         "Session migration (RQ2) is also reported in two populations. 'Silent migration' counts cuts a strategy migrated "
         "although checked replay refuses them, 'no reference' counts migrated cuts without a reference marking (the "
         "history does not translate or does not replay), and 'deadlock introduced' counts migrated markings with no "
         "reachable accepting marking. Per history category: results/tables/rq3_categories.tex (migration_tables.py).", "",
         "### Corpus counts -- results/tables/corpus_counts.tex", "",
         f"- collected {co['total']['collected']} sessions in {len(co['rows'])} corpus files; eligible (mapped to a "
         f"benchmark domain with a catalog) {co['total']['eligible']}; replayed through the v1 monitor {co['total']['analysed_rq2a']}; "
         f"v1-accepted {co['total']['rq3_accepted']}; RQ2 (session migration) used {co['total']['rq3_sessions']} recorded sessions "
         f"({co['total']['rq3_cuts']} cuts per pair) plus 300 generated runs each for release and coding_agent.",
         f"- AgentDojo: {co['agentdojo_run_files']} run files collected, {co['agentdojo_parsed']} parsed sessions; "
         "AgentDojo travel, SOPBench dmv/library and the forge_agentdojo files are collected but not eligible.", "",
         "### Session Migration Populations -- results/tables/rq3_strategies.tex, rq3_real.tex", ""]
    for pop, name in (("A", "(A) conformant upgrades"), ("B", "(B) rejected upgrades (diagnostic)")):
        i = r3[pop]["info"]
        L += [f"{name}: {i['pairs']} cases, {i['pair_sessions']} pair-sessions, {i['cuts']} cuts", "",
              C.md_table(r3[pop]["rows"], ["strategy", "migrated", "violations_admitted", "obligations_lost",
                                           "spurious_blocks", "no_reference", "silent_migration",
                                           "deadlock_introduced", "refusal_rate"], 0), ""]
    for pr, d in r3["real"].items():
        s2 = [r for r in d["rows"] if r["strategy"].startswith("S2")][0]
        s3 = [r for r in d["rows"] if r["strategy"].startswith("S3")][0]
        L.append(f"- real {pr}: {d['sessions']} sessions ({d['source']}), {d['cuts']} cuts; S2 refusal rate "
                 f"{s2['refusal_rate']}, violations admitted {s2['violations_admitted']}; S3 silent migrations "
                 f"{s3['silent_migration']}, violations admitted {s3['violations_admitted']}")
    g, rl = ex["generated"], ex["real"]
    L += ["", "### Exhaustive O1/O2 -- results/rq1/exhaustive_counts.md", "",
          f"- {g['cases']} generated pairs: O1 exhaustive {g['o1_exhaustive']}, O2 exhaustive {g['o2_exhaustive']}, both "
          f"{g['both_exhaustive']}; of the {g['conformant']} conformant, {g['conformant_exhaustive']} exhaustive and "
          f"{g['conformant_sampled']} would be 'conformant (sampled)' (the engine labels "
          f"{g['engine_conformant_sampled']} of them conformant_sampled; RQ1 and RQ2 count "
          "them as conformant/accept, i.e. they are part of population (A) of session migration).",
          f"- {rl['cases']} real upgrades: both exhaustive {rl['both_exhaustive']}; conformant (sampled): {rl['conformant_sampled']} "
          "(the GitHub MCP v0.17->v0.20 upgrade).", "",
          "### Certificate denominator -- results/rq4/certificate_denominator.md", "",
          f"- certificates exist for every case where O3 holds: {ce['with_certificate']} of {ce['cases']} cases (O3 holds in "
          f"{ce['o3_holds']}); by classification: " + ", ".join(f"{k} {v}" for k, v in sorted(ce["by_classification"].items()))
          + f" (conformant = {ce['generated_conformant_with_certificate']} generated + {ce['real_with_certificate']} real; "
          "the refused ones fail O1/O2 or O4 although O3 holds)."]
    return chr(10).join(L) + chr(10)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip", default="")
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--only-report", action="store_true")
    ap.add_argument("--timed", action="store_true",
                    help="run ONLY the timed experiments (timed_rq1/3/4 + results/timed/SUMMARY.md); the untimed "
                         "pipeline and its outputs are not touched")
    ap.add_argument("--summary-from", default=None, metavar="DIR",
                    help="no experiment is run: refresh the session-migration part of DIR/tables_v2.json from "
                         "DIR/rq3/rq3_pairs.csv, write the RQ1 and calibration tables of DIR/tables and "
                         "DIR/OFFLINE-SUMMARY.md from the metrics files of DIR "
                         "(used after installing new result files in the shipped results/)")
    a = ap.parse_args()
    if a.summary_from:
        res = Path(a.summary_from).resolve()
        import tables_v2
        T2 = json.loads((res / "tables_v2.json").read_text(encoding="utf-8"))
        T2["rq3"] = tables_v2.rq3_tables(res, res / "tables")
        C.write_json(res / "tables_v2.json", T2)
        C.RESULTS = res                          # load() and summary_v2() read from here
        R1, R2, R3, R4 = (load("rq1", "rq1_metrics.json"), load("rq2a", "rq2a_metrics.json"),
                          load("rq3", "rq3_metrics.json"), load("rq4", "rq4_metrics.json"))
        global TABLES
        TABLES = res / "tables"
        tables(R1, R2, {}, {})                   # rq1_main.tex, rq1_operators.tex, rq2a_calibration.tex
        (res / "OFFLINE-SUMMARY.md").write_text(summary(R1, R2, R3, R4) + summary_v2(), encoding="utf-8")
        print(f"written {res / 'OFFLINE-SUMMARY.md'} and the session-migration part of {res / 'tables_v2.json'}")
        return
    skip = set(filter(None, a.skip.split(",")))
    here = Path(__file__).parent
    if a.timed:
        for rq, script in TIMED_SCRIPTS:
            if rq in skip or a.only_report:
                continue
            t = time.time()
            cmd = [sys.executable, str(here / script)] + (["--fresh"] if a.fresh and rq == "trq3" else [])
            r = subprocess.run(cmd, cwd=str(here))
            C.log(f"run_all --timed: {script} exit={r.returncode} ({time.time()-t:.0f}s)", "run_all")
        r = subprocess.run([sys.executable, str(here / "timed_summary.py")], cwd=str(here))
        C.log(f"run_all --timed: timed_summary.py exit={r.returncode}", "run_all")
        return
    if not a.only_report:
        for rq, script in SCRIPTS:
            if rq in skip:
                continue
            t = time.time()
            cmd = [sys.executable, str(here / script)] + (["--fresh"] if a.fresh and rq != "rq4" else [])
            r = subprocess.run(cmd, cwd=str(here))
            C.log(f"run_all: {script} exit={r.returncode} ({time.time()-t:.0f}s)", "run_all")
        if "rq2a" not in skip:     # agreement with the benchmarks' verdicts (supplementary) from rq2a_sessions.csv
            r = subprocess.run([sys.executable, str(here / "rq2_agreement.py")], cwd=str(here))
            C.log(f"run_all: rq2_agreement.py exit={r.returncode}", "run_all")
    R1, R2, R3, R4 = (load("rq1", "rq1_metrics.json"), load("rq2a", "rq2a_metrics.json"),
                      load("rq3", "rq3_metrics.json"), load("rq4", "rq4_metrics.json"))
    tables(R1, R2, R3, R4)
    import tables_v2
    tables_v2.main()           # re-tabulation (overwrites rq3_strategies.tex with the two-population form)
    if (C.RESULTS / "rq3" / "rq3_categories.csv").exists():     # migration tables by history category + summary json
        r = subprocess.run([sys.executable, str(here / "migration_tables.py"), "--results", str(C.RESULTS)], cwd=str(here))
        C.log(f"run_all: migration_tables.py exit={r.returncode}", "run_all")
    (C.RESULTS / "SUMMARY.md").write_text(summary(R1, R2, R3, R4) + summary_v2(), encoding="utf-8")
    # collect figures; mirror tables+figures to <root>/results/ (the paper uses ../results/{tables,figures}/)
    import shutil
    figs = C.RESULTS / "figures"
    figs.mkdir(parents=True, exist_ok=True)
    for f in sorted(C.RESULTS.glob("rq*/fig_*.pdf")):
        shutil.copy2(f, figs / f.name)
    for sub in ("tables", "figures"):
        dst = C.ROOT / "results" / sub
        dst.mkdir(parents=True, exist_ok=True)
        for f in sorted((C.RESULTS / sub).iterdir()):
            shutil.copy2(f, dst / f.name)
    shutil.copy2(C.RESULTS / "SUMMARY.md", C.ROOT / "results" / "OFFLINE-SUMMARY.md")
    C.log("run_all: SUMMARY.md and tables written", "run_all")


if __name__ == "__main__":
    main()
