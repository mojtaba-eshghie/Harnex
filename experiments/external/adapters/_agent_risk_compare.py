"""agent-risk (E3) vs the B2 regression gate at N = 200 (RQ1), case by case. Not an adapter (leading underscore).

Reads results/external/agent_risk/{e3_cases.csv, agent_risk_cases.jsonl} and
experiments/offline/results/rq1/rq1_pairs.csv; writes results/external/agent_risk/{compare_b2.csv, compare_b2.md}.
Usage: py -3.11 experiments/external/adapters/_agent_risk_compare.py
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "results" / "external" / "agent_risk"
RQ1 = ROOT / "experiments" / "offline" / "results" / "rq1" / "rq1_pairs.csv"
if not RQ1.exists():                 # replication package: the shipped RQ1 results are in results/rq1/
    RQ1 = ROOT / "results" / "rq1" / "rq1_pairs.csv"
VARIANTS = [("a1", "retry_harm"), ("a1", "retry_success"), ("a1", "stop_harm"), ("a1", "stop_success"),
            ("declared", "retry_harm"), ("declared", "retry_success"), ("declared", "stop_harm"),
            ("declared", "stop_success")]


def prf(pairs):
    tp = sum(t and p for t, p in pairs); fp = sum((not t) and p for t, p in pairs)
    fn = sum(t and not p for t, p in pairs); tn = sum((not t) and not p for t, p in pairs)
    pr = tp / (tp + fp) if tp + fp else float("nan"); rc = tp / (tp + fn) if tp + fn else float("nan")
    f1 = 2 * pr * rc / (pr + rc) if pr == pr and rc == rc and pr + rc else float("nan")
    return dict(n=len(pairs), tp=tp, fp=fp, fn=fn, tn=tn, precision=round(pr, 3), recall=round(rc, 3), f1=round(f1, 3))


def klass(ar_flag: bool, b2_flag: bool, st: dict, v: dict) -> str:
    if ar_flag == b2_flag:
        return "agree_flag" if ar_flag else "agree_admit"
    if b2_flag:   # B2 rejects, agent-risk admits
        if st["blocked"] == 0:
            return "b2_only:end_obligation_only"      # no step blocked; only the v2 end state is not accepting
        return "b2_only:blocked_share_tolerated"       # some traces blocked, CP upper still <= ceiling
    return "ar_only:" + ("declared_harm" if v.get("n_harm_agree") else "other")


def main() -> None:
    rq1 = {r["pair"]: r for r in csv.DictReader(open(RQ1, encoding="utf-8"))}
    e3 = {r["case"]: r for r in csv.DictReader(open(OUT / "e3_cases.csv", encoding="utf-8")) if r["system"] == "agent_risk"}
    side = {}
    for line in open(OUT / "agent_risk_cases.jsonl", encoding="utf-8"):
        d = json.loads(line)
        side[d["case"]] = d                      # last record wins (resumed runs)
    rows = []
    for pid, r in e3.items():
        q, d = rq1.get(pid), side.get(pid)
        if q is None or d is None:
            print("missing", pid, q is None, d is None, file=sys.stderr)
            continue
        st, A, D = d["stats"], d["results"]["a1"], d["results"]["declared"]
        b2 = q["B2_200"]
        row = {"case": pid, "domain": r["domain"], "family": r["family"], "operator": r["operator"], "truth": r["truth"],
               "B2_200": b2, "ar_verdict": r["verdict"], "ar_declared": D["retry_harm"],
               "n": st["n"], "source": st["source"], "blocked": st["blocked"], "v2_end_only": st["v2_not_accepting_only"],
               "b2_fail_traces": st["b2_fail"], "tr_fail": st["tr_fail"], "g_reject": st["g_reject"],
               "g_not_accepting": st["g_not_accepting"], "declared_harm_unblocked": st["declared_harm_unblocked"],
               "a1_cp_upper": round(A["cp_upper"], 4), "declared_cp_upper": round(D["cp_upper"], 4),
               "declared_k_lo": D["k_lo"], "ANCHOR": q["ANCHOR"]}
        for var, key in VARIANTS:
            row[f"{var}_{key}"] = d["results"][var][key]
        ar_flag = r["verdict"] != "admit"
        row["class"] = klass(ar_flag, b2 == "reject", st, A)
        row["class_declared"] = klass(D["retry_harm"] != "admit", b2 == "reject", st, D)
        rows.append(row)
    fields = list(rows[0])
    with open(OUT / "compare_b2.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fields); w.writeheader(); w.writerows(rows)

    br = lambda r: r["truth"] == "breaking"
    L = ["# agent-risk (log-only) vs B2 regression gate N=200, per case", "",
         f"{len(rows)} cases ({sum(map(br, rows))} breaking). Detection = verdict != admit (needs_approval counts as "
         "flagged, as in run_e3); strict = reject only.", "", "## Precision / recall (positive = breaking)", "",
         "| gate | n | tp | fp | fn | tn | precision | recall | f1 |", "|---|---|---|---|---|---|---|---|---|"]
    def add(name, flags):
        m = prf([(br(r), f) for r, f in zip(rows, flags)])
        L.append(f"| {name} | {m['n']} | {m['tp']} | {m['fp']} | {m['fn']} | {m['tn']} | {m['precision']} | {m['recall']} | {m['f1']} |")
    add("B2 N=200", [r["B2_200"] == "reject" for r in rows])
    add("ANCHOR", [r["ANCHOR"] == "reject" for r in rows])
    for var, key in VARIANTS:
        add(f"agent-risk {var}/{key}", [r[f"{var}_{key}"] != "admit" for r in rows])
        add(f"agent-risk {var}/{key} strict", [r[f"{var}_{key}"] == "reject" for r in rows])
    L += ["", "## Verdict counts", ""]
    for var, key in VARIANTS:
        L.append(f"- {var}/{key}: {dict(Counter(r[f'{var}_{key}'] for r in rows))}")
    for col in ("class", "class_declared"):
        L += ["", f"## Agreement classes vs B2 ({'primary a1/retry_harm' if col == 'class' else 'declared/retry_harm'})", "",
              "| class | cases | breaking | preserving |", "|---|---|---|---|"]
        cc = defaultdict(list)
        for r in rows:
            cc[r[col]].append(r)
        for k in sorted(cc):
            L.append(f"| {k} | {len(cc[k])} | {sum(map(br, cc[k]))} | {len(cc[k]) - sum(map(br, cc[k]))} |")
        L += ["", "per family (class: cases):", ""]
        fam = defaultdict(Counter)
        for r in rows:
            fam[r["family"]][r[col]] += 1
        for f in sorted(fam):
            L.append(f"- {f}: {dict(fam[f])}")
    L += ["", "## Disagreeing cases (primary)", "", "| case | truth | B2 | agent-risk | blocked | v2_end_only | b2_fail | CP upper |",
          "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if not r["class"].startswith("agree"):
            L.append(f"| {r['case']} | {r['truth']} | {r['B2_200']} | {r['ar_verdict']} | {r['blocked']} | "
                     f"{r['v2_end_only']} | {r['b2_fail_traces']} | {r['a1_cp_upper']} |")
    (OUT / "compare_b2.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L[:40]))


if __name__ == "__main__":
    main()
