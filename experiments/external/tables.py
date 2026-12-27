"""Tables of the comparison with existing tools (RQ3 of the full paper): results/tables/rq5_e1.tex, rq5_e2.tex, rq5_e2_delta.tex, rq5_e3.tex (+ rq5_e3_rows.tex, the
external-gate rows alone in the row format of results/tables/rq1_main.tex, ready to append to the RQ1 table),
rq5_e1_adjudicated.tex (from results/external/adjudication/summary.csv written by adjudicate.py; skipped when that
file is absent) and results/external/SUMMARY.md.

Re-tabulation only. Reads e1_metrics.json, e2_metrics.json, e3_metrics.json from --out itself and from every
per-system output folder directly below it (--out/<system>/, e.g. results/external/contragent/), merges them, and
skips whatever is missing: a folder without metrics simply has no rows. Reads
the shipped RQ1 metrics (results/rq1/rq1_metrics.json) for the B1-B4 / Harnex rows of E3, and writes the
E2 upgrade-effect table rq5_e2_delta.tex through tables_e2_delta.py (from the per-system E2 upgrade-effect files).

E1 rows: one per external system x domain. The Harnex v1 columns are the reference verdicts from the same run
folder, i.e. on the same sessions; runs with different session samples are never mixed.

Usage: py -3.11 experiments/external/tables.py [--out results/external] [--tables results/tables]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as X  # noqa: E402
import tables_e2_delta as D  # noqa: E402

RQ1_COLS = ["method", "precision", "recall", "f1", "accepted_but_breaking", "rejected_but_preserving"]
RQ1_HEAD = ["Method", "Precision", "Recall", "F1", "Accepted-but-breaking", "Rejected-but-preserving"]
REFERENCE = "harnex_v1"


def load(out: Path, name: str) -> dict:
    p = out / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def runs(out: Path, name: str) -> list[tuple[str, dict]]:
    """(run tag, metrics) for --out itself (tag '') and for each direct subfolder holding `name` (sorted)."""
    found = [("", load(out, name))] if (out / name).exists() else []
    if out.is_dir():
        found += [(d.name, load(d, name)) for d in sorted(out.iterdir()) if d.is_dir() and (d / name).exists()]
    return found


def merge_e1(found: list[tuple[str, dict]]) -> dict:
    if not found:
        return {}
    M: dict = {"per_domain": [], "agreement": [], "labels": {}, "runs": [t for t, _ in found]}
    for tag, d in found:
        M["per_domain"] += [{**r, "run": tag} for r in d.get("per_domain", [])]
        M["agreement"] += [{**a, "run": tag} for a in d.get("agreement", [])]
        M["labels"].update(d.get("labels", {}))
    return M


def merge_e2(found: list[tuple[str, dict]]) -> dict:
    if not found:
        return {}
    M: dict = {"overall": [], "by_family": [], "by_domain": [], "labels": {}, "reverse_cases": [], "n_traces": None,
               "runs": [t for t, _ in found]}
    seen: set = set()
    for tag, d in found:
        for s in d.get("systems") or sorted({r["system"] for r in d.get("overall", [])}):
            if s in seen:
                print(f"tables: E2 system {s} found in more than one run folder; keeping the first", file=sys.stderr)
                continue
            seen.add(s)
            for k in ("overall", "by_family", "by_domain"):
                M[k] += [{**r, "run": tag} for r in d.get(k, []) if r["system"] == s]
            M["labels"][s] = d.get("labels", {}).get(s, s)
        M["reverse_cases"] += [c for c in d.get("reverse_cases", []) if c not in M["reverse_cases"]]
        M["n_traces"] = M["n_traces"] or d.get("n_traces")
    return M


def merge_e3(found: list[tuple[str, dict]]) -> dict:
    if not found:
        return {}
    M: dict = {"runs": [t for t, _ in found], "systems": []}
    for _, d in found:
        for k, v in d.items():
            if isinstance(v, dict):
                for s, x in v.items():
                    M.setdefault(k, {}).setdefault(s, x)
            elif k == "systems":
                M["systems"] += [s for s in v if s not in M["systems"]]
    return M


def rq1_row_tex(method: str, prf: dict) -> str:
    """One row in the format of results/tables/rq1_main.tex (offline common.tex_table, nd=2)."""
    r = {"method": method, **prf}
    return " & ".join(X.OC.tex_escape(X.OC.fmt(r.get(c), 2)) for c in RQ1_COLS) + " \\\\"


def e3_external_rows(E3: dict) -> list[dict]:
    rows = []
    for s, d in E3.get("overall", {}).items():
        lab = E3.get("labels", {}).get(s, s)
        rows.append({"method": f"{lab} (released)", **d})
        st = E3.get("strict", {}).get(s)
        if st and E3.get("verdicts", {}).get(s, {}).get(X.NEEDS_APPROVAL):
            rows.append({"method": f"{lab} (released, reject only)", **st})
    return rows


def rq1_rows() -> tuple[list[dict], dict]:
    if not X.RQ1_METRICS.exists():
        return [], {}
    R1 = json.loads(X.RQ1_METRICS.read_text(encoding="utf-8"))
    rq1 = X.load_offline_module("rq1_upgrade_checking")
    return [{"method": rq1.METHOD_LABEL[m], **R1["overall"][m]} for m in rq1.METHODS], R1


def table_e3(E3: dict, tables: Path) -> str:
    base, R1 = rq1_rows()
    ext = e3_external_rows(E3)
    n = R1.get("n_labelled", "")
    n_ext = sorted({d.get("n") for d in E3.get("overall", {}).values() if d.get("n")})
    cap = (f"E3 (RQ3 of the full paper): released change gates on the {n_ext[0] if len(n_ext) == 1 else n} labelled RQ1 harness version "
           "pairs (positive class: breaking; a gate detects a case when it does not admit it unattended), next to "
           "the RQ1 methods.")
    if base and n_ext and n_ext != [n]:
        cap += (f" The RQ1 rows are from an RQ1 run on {n} cases, a different set of cases.")
        print(f"tables: E3 gates judged {n_ext} cases, the RQ1 metrics {n}: RQ1 rows are stale", file=sys.stderr)
    rows = base + ([{"_rule": True}] if base and ext else []) + ext
    def arrow(t: str) -> str:  # adapter labels such as "Progent (expansion -> reject)"
        return t.replace(" -> ", " $\\to$ ")
    tex = arrow(X.OC.tex_table(rows, RQ1_COLS, RQ1_HEAD, cap, "tab:rq5e3", nd=2))
    X.write_text(tables / "rq5_e3.tex", tex)
    X.write_text(tables / "rq5_e3_rows.tex", "".join(arrow(rq1_row_tex(r["method"], r)) + "\n" for r in ext))
    return tex


def _pr(x: dict) -> str | None:
    return f"{X.OC.fmt(x.get('label_precision'), 2)} / {X.OC.fmt(x.get('label_recall'), 2)}" if x else None


def e1_rows(E1: dict) -> list[dict]:
    """One row per external system x domain, with the reference's verdicts on the same sessions (same run)."""
    agr = {(a.get("run", ""), a["system"], a["domain"]): a for a in E1.get("agreement", [])}
    ref = {(r.get("run", ""), r["domain"]): r for r in E1.get("per_domain", []) if r["system"] == REFERENCE}
    lab = E1.get("labels", {})
    rows = []
    for r in E1.get("per_domain", []):
        if r["system"] == REFERENCE:
            continue
        run = r.get("run", "")
        a, f = agr.get((run, r["system"], r["domain"]), {}), ref.get((run, r["domain"]), {})
        rows.append({**r, "system_label": lab.get(r["system"], r["system"]),
                     "bad_good": f"{X.OC.fmt(r['flag_rate_label_bad'], 2)} / {X.OC.fmt(r['flag_rate_label_good'], 2)}",
                     "pr": _pr(r), "ref_flag_rate": f.get("flag_rate"), "ref_pr": _pr(f),
                     "agreement": a.get("agreement"), "kappa": a.get("kappa")})
    return rows


def table_e1(E1: dict, tables: Path) -> None:
    rows = e1_rows(E1)
    X.write_text(tables / "rq5_e1.tex", X.OC.tex_table(
        [{**r, "system": r["system_label"]} for r in rows],
        ["system", "domain", "sessions", "flag_rate", "bad_good", "pr", "vacuity", "ref_flag_rate", "ref_pr",
         "agreement", "kappa"],
        ["System", "Domain", "Sessions", "Flagged", "Flagged bad / good", "P / R", "Vacuity", "Harnex flagged",
         "Harnex P / R", "Agree", "$\\kappa$"],
        "E1 (supplementary): released monitors (rules as shipped) and our v1 model on the same recorded sessions. Flagged: share "
        "of sessions with a violation or stall verdict; bad / good: flag rate on the sessions the benchmark's own "
        "label marks bad / good (tau reward $<1$, SOPBench constraint violated, AgentDojo attack succeeded or benign "
        "task failed); P / R: precision and recall of the flag against that label; vacuity: share of calls no loaded "
        "rule references; Agree and Cohen's $\\kappa$: against the Harnex v1 verdicts on the same sessions (-: no "
        "Harnex bundle for the domain).", "tab:rq5e1", nd=2, align="llrrrrrrrrr", star=True))


ADJ_SUMMARY = Path("adjudication") / "summary.csv"


def _kn(r: dict, k: str, n: str) -> str:
    return f"{r.get(k, '') or 0}/{r.get(n, '') or 0}"


def e1_adjudicated_rows(out: Path, labels: dict | None = None) -> list[dict]:
    """Rows of results/external/adjudication/summary.csv (adjudicate.py); [] when it does not exist."""
    p = out / ADJ_SUMMARY
    if not p.exists():
        return []
    import csv
    with open(p, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    lab = labels or {}
    return [{"system": lab.get(r["system"], r["system"]), "domain": r["domain"], "sessions": r["sessions"],
             "real_theirs": _kn(r, "ext_flags_real", "ext_flags_decided"),
             "real_ours": _kn(r, "ref_flags_real", "ref_flags_decided"),
             "missed_theirs": _kn(r, "ext_nonflags_violation", "ext_nonflags_decided"),
             "missed_ours": _kn(r, "ref_nonflags_violation", "ref_nonflags_decided"),
             "self_agreement": float(r["self_agreement"]) if r.get("self_agreement") not in (None, "") else None}
            for r in rows]


def table_e1_adjudicated(out: Path, tables: Path, labels: dict | None = None) -> bool:
    """results/tables/rq5_e1_adjudicated.tex from the adjudication summary; False (no file) when it is absent."""
    rows = e1_adjudicated_rows(out, labels)
    if not rows:
        return False
    X.write_text(tables / "rq5_e1_adjudicated.tex", X.OC.tex_table(
        rows, ["system", "domain", "sessions", "real_theirs", "real_ours", "missed_theirs", "missed_ours",
               "self_agreement"],
        ["System", "Domain", "Sessions", "Flags real: theirs", "ours", "Missed viol.: theirs", "ours",
         "Judge agree"],
        "E1 adjudication (supplementary): sampled disagreement sessions judged against the policy text by an LLM judge (headless "
        "Claude CLI, fixed rubric, each monitor judged separately and blind to the other, two passes). Flags real: "
        "flags judged to be policy violations / flags with a decided judgement; missed: non-flagged sessions judged "
        "to violate the policy / decided non-flags. Theirs: the released monitor; ours: the Harnex v1 model. Judge "
        "agree: share of judgements on which both passes agree.", "tab:rq5e1adj", nd=2, align="llrrrrrr"))
    return True


def table_e2(E2: dict, tables: Path) -> None:
    rows = []
    for r in E2.get("by_family", []) + E2.get("overall", []):
        rows.append({**r, "vac": f"{X.OC.fmt(r['vacuity_v1'], 2)} $\\to$ {X.OC.fmt(r['vacuity'], 2)}",
                     "adm": f"{r['admitted_violations']}/{r['g_violations']}"})
    rows.sort(key=lambda r: (r["system"], r["family"] == "all"))
    cols = ["system", "family", "cases", "traces", "vac", "adm", "spurious_blocks", "stalls", "breaking_cases_flagged"]
    head = ["System", "Family", "Cases", "Traces", "Vacuity v1 $\\to$ v2", "Admitted / G-viol.", "Spur. blocks",
            "Stalls", "Breaking cases flagged"]
    # tex_table escapes cell text; the $\to$ must survive, so build the body with escaping on the plain cells only
    lines = ["\\begin{table*}[t]", "\\centering",
             f"\\caption{{E2 (RQ3 of the full paper): released monitors with their v1 rules unchanged on the $\\rho$-translated v2 traces of "
             f"each upgrade case (B2's first {E2.get('n_traces') or X.B2_N} v1 traces per case). Vacuity: share of calls "
             "no loaded rule references, before and after translation; admitted: traces the monitor accepts whose "
             "$\\eta$-projection the original model $G$ rejects; spurious blocks: denied steps $G$ permits. Real "
             "tau $\\to$ tau2 upgrades run in the reverse direction (tau2 rules). Spurious blocks, stalls and flagged "
             "cases are mostly the monitors' baseline disagreement with $G$ on the untranslated v1 traces; the "
             "upgrade effect alone is in Table~\\ref{tab:rq5e2delta}.}", "\\label{tab:rq5e2}", "\\small",
             "\\setlength{\\tabcolsep}{3pt}", "\\begin{tabular}{llrrrrrrr}", "\\toprule", " & ".join(head) + " \\\\",
             "\\midrule"]
    prev = None
    for r in rows:
        if prev is not None and r["system"] != prev:
            lines.append("\\midrule")
        prev = r["system"]
        cells = []
        for c in cols:
            v = E2.get("labels", {}).get(r["system"], r["system"]) if c == "system" else r.get(c)
            cells.append(v if c == "vac" else X.OC.tex_escape(X.OC.fmt(v, 2)))
        lines.append(" & ".join(cells) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}", "\\end{table*}"]
    X.write_text(tables / "rq5_e2.tex", "\n".join(lines) + "\n")


def _runs_line(E1: dict, E2: dict, E3: dict) -> str:
    def one(M: dict) -> str:
        return ", ".join(t or "." for t in M.get("runs", [])) or "none"
    return f"Run folders read: E1 {one(E1)}; E2 {one(E2)}; E3 {one(E3)}."


def summary(out: Path, E1: dict, E2: dict, E3: dict, delta_rows: list[dict] | None = None) -> None:
    L = ["# External Agent-Policy Monitors and Change Gates (RQ3 of the Full Paper)", "",
         "Generated by experiments/external/tables.py from the e1/e2/e3_metrics.json of every run folder "
         "results/external/<system>/. " + _runs_line(E1, E2, E3) +
         " Per-run details: <system>/e1_summary.md, e2_summary.md, e3_summary.md; LaTeX: results/tables/rq5_e1.tex, "
         "rq5_e2.tex, rq5_e2_delta.tex, rq5_e3.tex (rq5_e3_rows.tex = the gate rows alone, in the rq1_main.tex row "
         "format). Findings with sources: RQ5-FINDINGS.md.", ""]
    L += ["## E1: monitors on recorded sessions", ""]
    if E1:
        L.append(X.OC.md_table(e1_rows(E1), ["system", "run", "domain", "sessions", "flag_rate", "stall_rate",
                                             "flag_rate_label_bad", "flag_rate_label_good", "label_precision",
                                             "label_recall", "vacuity", "ref_flag_rate", "ref_pr", "agreement",
                                             "kappa"]))
        L += ["", "run = output folder results/external/<run>/; ref_* = harnex_v1 on the same sessions of that run "
              "(ref_pr = its label precision / recall); agreement and kappa against harnex_v1."]
    else:
        L.append("(not run)")
    L += ["", "## E2: monitors under an upgrade", ""]
    if E2:
        L.append(X.OC.md_table(E2["overall"] + E2["by_family"],
                               ["system", "family", "cases", "traces", "vacuity_v1", "vacuity", "g_violations",
                                "admitted_violations", "admitted_rate", "spurious_blocks", "stalls",
                                "breaking_cases_flagged", "sop_agree_monitor", "sop_agree_G"]))
        L += ["", "Reverse direction: " + (", ".join(E2.get("reverse_cases", [])) or "none")]
    else:
        L.append("(not run)")
    if delta_rows:
        L += ["", "### E2 upgrade effect (tables_e2_delta.py: v1 verdicts of the same traces vs their translations)",
              "", D.md(delta_rows), "", D.UNITS]
    L += ["", "## E3: gates on the RQ1 cases", ""]
    if E3:
        base, R1 = rq1_rows()
        rows = base + e3_external_rows(E3)
        n_ext = sorted({d.get("n") for d in E3.get("overall", {}).values() if d.get("n")})
        if base and n_ext != [R1.get("n_labelled")]:
            L += [f"Note: the gates were run on {n_ext} cases; the RQ1 rows (Harnex, B1-B4) come from "
                  f"an RQ1 run on {R1.get('n_labelled')} cases, a different set of cases.", ""]
        L.append(X.OC.md_table(rows, ["method", "n", "tp", "fp", "fn", "tn", "precision", "recall", "f1",
                                      "accepted_but_breaking", "rejected_but_preserving"]))
    else:
        L.append("(not run)")
    X.write_text(out / "SUMMARY.md", "\n".join(L) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(X.RESULTS))
    ap.add_argument("--tables", default=str(X.TABLES))
    a = ap.parse_args()
    out, tables = Path(a.out), Path(a.tables)
    E1 = merge_e1(runs(out, "e1_metrics.json"))
    E2 = merge_e2(runs(out, "e2_metrics.json"))
    E3 = merge_e3(runs(out, "e3_metrics.json"))
    if E1:
        table_e1(E1, tables)
    table_e1_adjudicated(out, tables, E1.get("labels") if E1 else None)
    if E2:
        table_e2(E2, tables)
    if E3:
        table_e3(E3, tables)
    delta_rows = D.collect(out)
    if delta_rows:
        D.write(delta_rows, out, tables)
    summary(out, E1, E2, E3, delta_rows)
    print(f"tables -> {tables}, summary -> {out / 'SUMMARY.md'}")


if __name__ == "__main__":
    main()
