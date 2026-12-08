"""E2 upgrade-effect analysis for ContrAgent: detections silenced by the upgrade (contragent/formulas/tool_names.py behaviour).

E2 (run_e2.py) judges only the translated (v2) traces. Here the same monitor also judges each case's untranslated
v1 traces (B2's traces, so the same sessions), and the two verdicts are joined per (case, trace):
  silenced   = v1 trace flagged (stall/violation) and its translation conformant
  introduced = v1 trace conformant and its translation flagged
  kept       = flagged in both
Also per case: the contracts that fired on v1 and no longer fire on v2 (rule silenced), and the share of
translated calls whose tool no loaded contract names (vacuity, as E2).

Usage: py -3.11 experiments/external/adapters/_contragent_silenced.py [--out results/external/contragent]
Reads <out>/e2_sessions.csv (written by run_e2.py); writes <out>/e2_silenced_cases.csv, e2_silenced_family.csv,
e2_silenced.md.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common as X  # noqa: E402


def fired(notes: str) -> set[str]:
    out = set()
    m = re.search(r"deny \d+:([^;]*)", notes or "")
    if m:
        out.add(m.group(1).strip())
    m = re.search(r"owed at end: ([^;]*)", notes or "")
    if m:
        out.add(m.group(1).strip())
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(X.ROOT / "results" / "external" / "contragent"))
    a = ap.parse_args()
    out = Path(a.out)
    rows = [r for r in csv.DictReader(open(out / "e2_sessions.csv", encoding="utf-8")) if r["system"] == "contragent"]
    by_case: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_case[r["case"]].append(r)
    mon = X.load_adapter("contragent")
    cases = {c.pid: c for c in (X.e2_view(c) for c in X.discover_cases())}
    v1_cache: dict[tuple, dict[int, X.MonitorVerdict]] = {}
    case_rows, fam = [], defaultdict(lambda: defaultdict(int))
    loaded = None
    for pid, rs in by_case.items():
        c = cases[pid]
        key = (c.rules_domain, str(c.old_dir), c.direction)
        if key not in v1_cache:
            if loaded != c.rules_domain:
                mon.load_rules(c.rules_domain)
                loaded = c.rules_domain
            ss, _ = X.v1_traces(c, X.B2_N)
            v1_cache[key] = {k: mon.judge(s) for k, s in enumerate(ss)}
        v1 = v1_cache[key]
        n = sil = intro = kept = 0
        lost_rules: dict[str, int] = defaultdict(int)
        for r in rs:
            if r.get("error") or r.get("final") == "":
                continue
            k = int(r["idx"])
            f1 = not v1[k].accepted
            f2 = r["final"] != X.CONFORMANT
            n += 1
            sil += f1 and not f2
            intro += f2 and not f1
            kept += f1 and f2
            for rule in fired(v1[k].notes) - fired(r["notes"]):
                if f1 and not f2:
                    lost_rules[rule] += 1
        top = sorted(lost_rules.items(), key=lambda x: -x[1])[:3]
        cr = {"case": pid, "domain": c.domain, "operator": c.operator, "family": c.family, "truth": c.truth or "",
              "traces": n, "v1_flagged": sil + kept, "v2_flagged": intro + kept, "silenced": sil, "introduced": intro,
              "kept": kept, "silenced_rules": " | ".join(f"{k} ({v})" for k, v in top)}
        case_rows.append(cr)
        f = fam[c.family]
        f["cases"] += 1
        f["cases_with_silenced"] += sil > 0
        for k in ("traces", "v1_flagged", "v2_flagged", "silenced", "introduced", "kept"):
            f[k] += cr[k]
    X.wcsv(out / "e2_silenced_cases.csv", case_rows)
    frows = [{"family": k, **v} for k, v in sorted(fam.items())]
    X.wcsv(out / "e2_silenced_family.csv", frows)
    lines = ["# ContrAgent E2 upgrade effect: detections silenced by the upgrade", "",
             "v1 = the case's B2 traces judged untranslated by the released v1 library; v2 = their rho-translations "
             "(E2 rows). silenced = flagged on v1, conformant on v2; introduced = the reverse.", "",
             "| family | cases | traces | v1 flagged | v2 flagged | silenced | introduced | cases with silenced |",
             "|---|---|---|---|---|---|---|---|"]
    for r in frows:
        lines.append(f"| {r['family']} | {r['cases']} | {r['traces']} | {r['v1_flagged']} | {r['v2_flagged']} | "
                     f"{r['silenced']} | {r['introduced']} | {r['cases_with_silenced']} |")
    X.write_text(out / "e2_silenced.md", "\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
