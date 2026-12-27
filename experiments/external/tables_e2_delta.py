"""E2 of the comparison with existing tools (RQ3 of the full paper), upgrade effect only: results/tables/rq5_e2_delta.tex and results/external/e2_delta_common.csv.

Why: E2 (run_e2.py) judges only the rho-translated v2 traces. Its spurious-block, stall and case-flag counts
therefore mix two things: the monitor's baseline disagreement with G on the untranslated v1 traces (the E1
disagreement carried over; B2's traces are v1-accepted by our model, but a released monitor already flags a
quarter to a third of them) and the effect of the upgrade itself. Two per-system analyses also
judge each case's untranslated v1 traces with the same released v1 rules:

  ContrAgent  results/external/contragent/e2_silenced_cases.csv  (adapters/_contragent_silenced.py)
              unit = trace verdict flip: silenced = v1 trace flagged, its translation conformant; introduced = the
              reverse.
  FORGE       results/external/forge/e2_delta.csv                (adapters/_forge_e2_delta.py)
              unit = denied step, compared per original step (Step.src_i): lost = a v1 denial no longer fires on
              the translated step(s); new = a translated step denied whose v1 step was allowed. traces_lost /
              traces_new = traces with at least one lost / new denial (a trace can stay flagged through
              another denial).

This script maps both onto one schema, per system x operator family (plus "all"):

  system, family, cases, traces, v1_flagged, v2_flagged   (baseline and after the upgrade, traces)
  lost_traces, introduced_traces                          (traces with a detection lost / introduced by the upgrade)
  lost_steps, introduced_steps                            (denied steps; FORGE only, ContrAgent "-")
  g_violations, admitted_violations                       (from the same folder's e2_metrics.json by_family)

A system without such a file has no rows; adding one means writing a CSV in one
of the two formats above into results/external/<system>/.

Usage: py -3.11 experiments/external/tables_e2_delta.py [--out results/external] [--tables results/tables]
(tables.py calls it as well.)
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as X  # noqa: E402

FAMILIES = X.FAMILIES                # incl. "outcome" (OUTCOME_RULE_DROPPED, OUTCOME_SPLIT)
COLS = ["system", "family", "cases", "traces", "v1_flagged", "v2_flagged", "lost_traces", "introduced_traces",
        "lost_steps", "introduced_steps", "g_violations", "admitted_violations", "source"]
UNITS = ("lost / introduced traces: ContrAgent = trace verdict flips (flagged on v1, conformant on v2 / the "
         "reverse); FORGE = traces with at least one v1 denial that no longer fires / one new denial (steps in "
         "lost_steps / introduced_steps). v1_flagged = the released rules' baseline on the untranslated traces.")

# upgrade-effect file -> (unit, column map onto the common schema)
DELTA_FILES = {
    "e2_silenced_cases.csv": {"v1_flagged": "v1_flagged", "v2_flagged": "v2_flagged", "lost_traces": "silenced",
                              "introduced_traces": "introduced"},
    "e2_delta.csv": {"v1_flagged": "v1_flag", "v2_flagged": "v2_flag", "lost_traces": "traces_lost",
                     "introduced_traces": "traces_new", "lost_steps": "lost_denials",
                     "introduced_steps": "new_denials"},
}


def _system_of(folder: Path) -> tuple[str, str]:
    m = folder / "e2_metrics.json"
    if m.exists():
        d = json.loads(m.read_text(encoding="utf-8"))
        s = (d.get("systems") or [folder.name])[0]
        return s, d.get("labels", {}).get(s, s)
    return folder.name, folder.name


def _g(folder: Path) -> dict[str, dict]:
    m = folder / "e2_metrics.json"
    if not m.exists():
        return {}
    d = json.loads(m.read_text(encoding="utf-8"))
    return {r["family"]: r for r in d.get("by_family", []) + d.get("overall", [])}


def collect(out: Path) -> list[dict]:
    rows: list[dict] = []
    if not out.is_dir():
        return rows
    for folder in sorted(p for p in out.iterdir() if p.is_dir()):
        for fname, cmap in DELTA_FILES.items():
            src = folder / fname
            if not src.exists():
                continue
            system, label = _system_of(folder)
            g = _g(folder)
            with src.open(encoding="utf-8", newline="") as fh:
                cases = list(csv.DictReader(fh))
            for fam in FAMILIES + ["all"]:
                sel = [c for c in cases if fam == "all" or c["family"] == fam]
                if not sel:
                    continue
                r = {"system": system, "label": label, "family": fam, "cases": len(sel),
                     "traces": sum(int(c["traces"]) for c in sel),
                     "source": f"results/external/{folder.name}/{fname}"}
                for k in ("v1_flagged", "v2_flagged", "lost_traces", "introduced_traces", "lost_steps",
                          "introduced_steps"):
                    r[k] = sum(int(c[cmap[k]]) for c in sel) if k in cmap else None
                gf = g.get(fam, {})
                r["g_violations"], r["admitted_violations"] = gf.get("g_violations"), gf.get("admitted_violations")
                rows.append(r)
    return rows


def md(rows: list[dict]) -> str:
    return X.OC.md_table(rows, COLS[:-1])


def tex(rows: list[dict], n_traces: int | None = None) -> str:
    def cnt(t, s):
        return X.OC.fmt(t) if s is None else f"{X.OC.fmt(t)} ({X.OC.fmt(s)})"
    lines = ["\\begin{table}[t]", "\\centering",
             "\\caption{E2 (RQ3 of the full paper), upgrade effect only: the released v1 rules on each case's untranslated v1 traces "
             f"(B2's first {n_traces or X.B2_N} per case) and on their $\\rho$-translations. v1 flagged: traces the "
             "rules already flag before the upgrade (baseline, not an upgrade effect); lost / introduced: traces with "
             "a detection the upgrade silenced / newly caused (ContrAgent: verdict flips; FORGE: traces with a lost "
             "/ new denial, denied steps in parentheses); admitted: translated traces the monitor accepts whose "
             "$\\eta$-projection $G$ rejects, of all such traces.}",
             "\\label{tab:rq5e2delta}", "\\small", "\\setlength{\\tabcolsep}{3pt}", "\\begin{tabular}{llrrrrrr}",
             "\\toprule",
             "System & Family & Cases & Traces & v1 flagged & Lost & Introduced & Admitted / G-viol. \\\\",
             "\\midrule"]
    prev = None
    for r in rows:
        if prev is not None and r["system"] != prev:
            lines.append("\\midrule")
        prev = r["system"]
        adm = ("-" if r["g_violations"] is None else f"{r['admitted_violations']}/{r['g_violations']}")
        cells = [X.OC.tex_escape(r["label"]), r["family"], X.OC.fmt(r["cases"]), X.OC.fmt(r["traces"]),
                 X.OC.fmt(r["v1_flagged"]), cnt(r["lost_traces"], r["lost_steps"]),
                 cnt(r["introduced_traces"], r["introduced_steps"]), adm]
        lines.append(" & ".join(cells) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
    return "\n".join(lines) + "\n"


def write(rows: list[dict], out: Path, tables: Path, n_traces: int | None = None) -> None:
    X.wcsv(out / "e2_delta_common.csv", rows, COLS)
    X.write_text(tables / "rq5_e2_delta.tex", tex(rows, n_traces))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(X.RESULTS))
    ap.add_argument("--tables", default=str(X.TABLES))
    a = ap.parse_args()
    out, tables = Path(a.out), Path(a.tables)
    rows = collect(out)
    if not rows:
        print("no E2 upgrade-effect files found; nothing written")
        return
    write(rows, out, tables)
    print(md(rows))
    print(f"-> {tables / 'rq5_e2_delta.tex'}, {out / 'e2_delta_common.csv'}")


if __name__ == "__main__":
    main()
