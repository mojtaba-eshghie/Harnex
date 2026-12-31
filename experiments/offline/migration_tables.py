"""Tables and a machine-readable summary of the session-migration experiments (RQ2 of the full paper), from the
result files alone.  No experiment is run.

Reads, under --results (default: the shipped results/ of the package):
  rq3/rq3_pairs.csv, rq3/rq3_categories.csv                        rq3_migration.py
  rq3_exhaustive/rq3_exhaustive_{pairs,categories,lengths}.csv,
  rq3_exhaustive/rq3_exhaustive_run.json                           rq3_exhaustive.py
  timed/rq3/timed_rq3_pairs.csv, timed/rq3/timed_rq3_categories.csv  timed_rq3.py
Writes:
  <tables>/rq3_strategies.tex, rq3_real.tex       the two populations and the three real upgrades (tables_v2)
  <tables>/rq3_strategies.csv, rq3_real.csv       the same numbers
  <tables>/rq3_categories.tex, .csv               per population, strategy and history category: cuts, migrated,
                                                  silent migrations, observed and potential violations
  <tables>/timed_rq3.tex, timed_rq3_categories.tex, .csv            the timed experiment
  rq3_exhaustive/rq3_exhaustive.tex, _summary.md, _summary.json     rendered again (rq3_exhaustive.render)
  timed/rq3/timed_rq3_summary.md, timed_rq3_metrics.json            rendered again (timed_rq3.render)
  <results>/migration_summary.json                every number of the tables above, keyed by experiment,
                                                  population, strategy and history category

History categories, violations and silent migrations are defined in cut_eval.py.

Usage: py -3.11 experiments/offline/migration_tables.py [--results DIR] [--tables DIR]
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import common as C
import cut_eval as CE

POP = {"A": ("conformant",), "B": ("refused", "relaxation", "incomparable")}
STRATS = ["S0", "S1", "S3", "S4", "S2"]
NAME = {"S0": "S0 reset", "S1": "S1 copy-by-name", "S3": "S3 unchecked replay", "S4": "S4 refuse unless identical",
        "S2": "S2 checked replay (ours)"}
CAT_NAME = {"fine": "closed and fine", "open_call": "open call", "invalid_log": "invalid log",
            "untranslatable": "untranslatable", "denied": "denied by $\\mu'$",
            "interpretation_mismatch": "interpretation mismatch", "non_replayable": "not replayable",
            "recorded_miss": "recorded miss", "no_completion": "no possible completion"}
OBS = ["cuts", "migrated", "non_migratable", "silent_migration", "violations_admitted", "viol_old_side",
       "viol_new_side", "viol_history", "new_side_unjudged", "obligations_lost", "spurious_blocks", "not_live",
       "deadlock_introduced", "ref_no_completion", "replayable", "old_history_not_run"]
SPEC_ERR = ["violations_spec_error", "violations_spec_error_only"]   # result files since the audit of the record
TIMED_EXTRA = ["deadline_dropped", "deadline_missed_in_history", "missed_history_migrated",
               "missed_history_quarantined"]
EXH = ["migrated", "silent", "obs", "pv_all", "pv_h", "pv_all_repl", "pv_h_repl", "pv_all_silent", "pv_all_old_side",
       "history_not_run", "new_side_unjudged", "sr_all", "sr_h", "legacy_silent", "legacy_silent_trivial",
       "legacy_silent_analysed", "pv_all_legacy_silent", "inconclusive"]


def pop_of(r: dict) -> str:
    return "A" if r["classification"] in POP["A"] else "B"


def cells(rows: list[dict], keys: list[str], by: list[str]) -> dict:
    """Sum the integer columns ``keys`` of ``rows`` per value of the columns ``by``; key 'a|b|c'."""
    out: dict = {}
    for r in rows:
        k = "|".join(str(r[b]) for b in by)
        c = out.setdefault(k, {m: 0 for m in keys})
        for m in keys:
            c[m] += int(r.get(m) or 0)
    return out


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def category_table(path: Path, cat_cells: dict, exh_cells: dict | None, caption: str, label: str,
                   timed: bool = False) -> list[dict]:
    """LaTeX table and rows: population x strategy x history category."""
    hdr = ["Strategy / history category", "Cuts", "Migrated", "Silent migr.", "Obs.\\ viol.", "old side", "new side"]
    cols = ["cuts", "migrated", "silent_migration", "violations_admitted", "viol_old_side", "viol_new_side"]
    if exh_cells is not None:
        hdr += ["Potential viol.", "(harness)"]
    if timed:
        hdr += ["Deadl.\\ dropped"]
        cols += ["deadline_dropped"]
    L = ["\\begin{table*}[t]", "\\centering", f"\\caption{{{caption}}}", f"\\label{{{label}}}", "\\small",
         "\\setlength{\\tabcolsep}{3pt}", "\\begin{tabular}{l" + "r" * (len(hdr) - 1) + "}", "\\toprule",
         " & ".join(hdr) + " \\\\", "\\midrule"]
    out_rows = []
    for pop in ("A", "B"):
        lab = "(A) conformant upgrades" if pop == "A" else "(B) rejected upgrades (diagnostic)"
        L.append(f"\\multicolumn{{{len(hdr)}}}{{l}}{{\\emph{{{lab}}}}} \\\\")
        for st in STRATS:
            for cat in CE.CATS:
                c = cat_cells.get(f"{pop}|{st}|{cat}")
                if not c or not c["cuts"]:
                    continue
                vals = [c[k] for k in cols[:6]]
                row = {"population": pop, "strategy": st, "category": cat, **c}
                if exh_cells is not None:
                    e = exh_cells.get(f"{pop}|{st}|{cat}", {})
                    vals += [e.get("pv_all", 0), e.get("pv_h", 0)]
                    row.update({"potential_violation": e.get("pv_all", 0), "potential_violation_harness": e.get("pv_h", 0),
                                "potential_spurious_restriction": e.get("sr_all", 0)})
                if timed:
                    vals += [c["deadline_dropped"]]
                L.append(f"{NAME[st].split(' (')[0]}, {CAT_NAME[cat]} & " + " & ".join(str(v) for v in vals) + " \\\\")
                out_rows.append(row)
        if pop == "A":
            L.append("\\midrule")
    L += ["\\bottomrule", "\\end{tabular}", "\\end{table*}"]
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return out_rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default=str(C.ROOT / "results"))
    ap.add_argument("--tables", default=None)
    a = ap.parse_args()
    res = Path(a.results)
    tab = Path(a.tables) if a.tables else res / "tables"
    tab.mkdir(parents=True, exist_ok=True)
    S: dict = {"definitions": "experiments/offline/cut_eval.py", "untimed": {}, "exhaustive": {}, "timed": {}}

    # ---------------------------------------------------------------- untimed, observed
    import tables_v2
    T2 = tables_v2.rq3_tables(res, tab)
    flat = []
    for pop in ("A", "B"):
        flat += [dict(r, group=f"population {pop}", **T2[pop]["info"]) for r in T2[pop]["rows"]]
    cols = ["group", "strategy", "cuts", "migrated", "violations_admitted", "viol_old_side", "viol_new_side",
            "obligations_lost", "spurious_blocks", "no_reference", "silent_migration", "deadlock_introduced",
            "refused", "refusal_rate"]
    write_csv(tab / "rq3_strategies.csv", flat, cols)
    flat_real = []
    for p, d in T2["real"].items():
        flat_real += [dict(r, group=p) for r in d["rows"]]
    write_csv(tab / "rq3_real.csv", flat_real, cols)
    rows = C.read_csv(res / "rq3" / "rq3_pairs.csv")
    cat_rows = C.read_csv(res / "rq3" / "rq3_categories.csv")
    for r in rows + cat_rows:
        r["population"] = pop_of(r)
    obs = OBS + [k for k in SPEC_ERR if rows and k in rows[0]]
    S["untimed"] = {
        "populations": {p: T2[p]["info"] for p in ("A", "B")},
        "by_population_strategy": cells(rows, obs, ["population", "strategy"]),
        "by_population_strategy_category": cells(cat_rows, obs, ["population", "strategy", "category"]),
        "real_by_pair_strategy": cells([r for r in rows if "/real:" in r["pair"]], obs, ["pair", "strategy"]),
        "real_by_pair_strategy_category": cells([r for r in cat_rows if "/real:" in r["pair"]], obs,
                                                ["pair", "strategy", "category"])}

    # ---------------------------------------------------------------- untimed, exhaustive
    exh = res / "rq3_exhaustive"
    exh_cat_cells = None
    if (exh / "rq3_exhaustive_categories.csv").exists():
        import rq3_exhaustive
        rq3_exhaustive.render(exh)
        erows = C.read_csv(exh / "rq3_exhaustive_pairs.csv")
        ecat = C.read_csv(exh / "rq3_exhaustive_categories.csv")
        exh_cat_cells = cells(ecat, EXH, ["population", "strategy", "category"])
        S["exhaustive"] = {
            "by_population_strategy": cells(erows, EXH, ["population", "strategy"]),
            "by_population_strategy_category": exh_cat_cells,
            "real_by_pair_strategy": cells([r for r in erows if r["real"] == "True"], EXH, ["pair", "strategy"]),
            "run": json.loads((exh / "rq3_exhaustive_run.json").read_text(encoding="utf-8"))}
    out_rows = category_table(
        tab / "rq3_categories.tex", S["untimed"]["by_population_strategy_category"], exh_cat_cells,
        "Session migration (RQ2) by history category. The history category of a cut is the outcome of checked replay "
        "on it, so the categories are mutually exclusive and the rows of a strategy add up to its cuts. Silent "
        "migration: the strategy continued although checked replay refuses the cut. Observed violation: the session's "
        "own continuation or the random 5-step continuation is a violation; old side: its projection is not allowed "
        "after the session's real history under the old specification; new side: it is not allowed after the "
        "translated history under the new specification (not judged when the history does not translate). Potential "
        "violation: some continuation the migrated monitor admits is a violation (exhaustive search; in the last "
        "column only events the new harness can produce).", "tab:rq3categories")
    write_csv(tab / "rq3_categories.csv", out_rows,
              ["population", "strategy", "category"] + obs + ["potential_violation", "potential_violation_harness",
                                                              "potential_spurious_restriction"])

    # ---------------------------------------------------------------- timed
    tdir = res / "timed" / "rq3"
    if (tdir / "timed_rq3_categories.csv").exists():
        import timed_rq3
        timed_rq3.render(tdir, tab)
        trows = C.read_csv(tdir / "timed_rq3_pairs.csv")
        tcat = C.read_csv(tdir / "timed_rq3_categories.csv")
        for r in trows + tcat:
            r["population"] = pop_of(r)
        keys = OBS + [k for k in SPEC_ERR if trows and k in trows[0]] + TIMED_EXTRA
        S["timed"] = {"by_population_strategy": cells(trows, keys, ["population", "strategy"]),
                      "by_population_strategy_category": cells(tcat, keys, ["population", "strategy", "category"]),
                      "pairs": {p: len({r["pair"] for r in trows if r["population"] == p}) for p in ("A", "B")}}
        out_t = category_table(
            tab / "timed_rq3_categories.tex", S["timed"]["by_population_strategy_category"], None,
            "Timed session migration by history category (columns as in Table~\\ref{tab:rq3categories}; deadline "
            "dropped as in Table~\\ref{tab:timed-rq3}).", "tab:timed-rq3categories", timed=True)
        write_csv(tab / "timed_rq3_categories.csv", out_t, ["population", "strategy", "category"] + keys)
    C.write_json(res / "migration_summary.json", S)
    print(f"tables written to {tab}; summary: {res / 'migration_summary.json'}")


if __name__ == "__main__":
    main()
