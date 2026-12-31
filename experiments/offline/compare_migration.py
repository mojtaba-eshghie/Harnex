"""Before-and-after comparison of the session-migration results (RQ2 of the full paper) across the migration-time
repair.  Every number is read from result files; nothing is typed in.

  --before DIR   results of the package before the repair (git tag results-before-migration-time-fix)
  --after DIR    results after the repair (default: results/ of the package)
  --out FILE     markdown file to write (may be given several times)

Files read on both sides: rq3/rq3_pairs.csv, rq3_exhaustive/rq3_exhaustive_pairs.csv, timed/rq3/timed_rq3_pairs.csv.
On the new side also the per-category files rq3/rq3_categories.csv, rq3_exhaustive/rq3_exhaustive_categories.csv and
timed/rq3/timed_rq3_categories.csv.

How a change is attributed.  The new scripts count every cut under its history category (cut_eval.py) and also
recompute, on the same cut, the rule of the earlier scripts (the legacy_* counters).  For a published number N:

  old value                         from the old result file
  earlier rule on the new run       the legacy counter of the new result file (should reproduce the old value)
  new value                         from the new result file
  new - earlier rule, per category  is attributed to a cause by the category in which it arises:
      interpretation_mismatch       (i) for S2 and for the counts of refused, migrated and silent cuts (S2 now
                                    refuses these cuts); (iii) for the violations of a baseline there (the old side
                                    is now judged against the session's real old history, which at these cuts
                                    differs from eta(u))
      untranslatable, denied        (iv) these histories have no u; they are a category of their own and only the
                                    old side is judged
      recorded_miss                 (v)
      any other category            (vi), reported as unexplained (expected: none)
  old value - earlier rule          a difference here means that the cut itself changed, not its judgement.  In the
                                    timed experiment that is (ii): the time steps of the histories and of the
                                    continuations are now counted on the session's grid, and translated calls take
                                    their times from Correspondence.translate_history.  In the untimed experiment no
                                    such difference is expected and one would be reported as (vi).
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
POP_A = ("conformant",)
STRATS = ["S0", "S1", "S3", "S4", "S2"]
NAME = {"S0": "S0 reset", "S1": "S1 copy-by-name", "S3": "S3 unchecked replay", "S4": "S4 refuse unless identical",
        "S2": "S2 checked replay"}
CAUSE = {"i": "(i) interpretation-mismatch refusals", "ii": "(ii) observation time and grid",
         "iii": "(iii) reference is the real old history", "iv": "(iv) untranslatable histories are a separate category",
         "v": "(v) recorded-miss handling", "vi": "(vi) other"}
COUNT_METRICS = {"migrated", "refused", "silent", "noref"}


def read(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def num(r: dict, k: str) -> int:
    v = r.get(k)
    return int(v) if v not in (None, "") else 0


def pop_of(r: dict) -> str:
    if r.get("population"):
        return r["population"]
    return "A" if r["classification"] in POP_A else "B"


def cause_of(cat: str, st: str, kind: str) -> str:
    if cat == "interpretation_mismatch":
        return "i" if (st == "S2" or kind in COUNT_METRICS) else "iii"
    if cat in ("untranslatable", "denied"):
        return "iv"
    if cat == "recorded_miss":
        return "v"
    return "vi"


class Metric:
    """One published number: how to read it from an old row, a new row, and (optionally) the legacy counter."""
    def __init__(self, label, kind, old, new, legacy=None):
        self.label, self.kind, self.old, self.new, self.legacy = label, kind, old, new, legacy


def _noref_old(r):
    return num(r, "migrated") - num(r, "replayable") if r["strategy"] in ("S0", "S1", "S3") else 0


OBS_METRICS = [
    Metric("Migrated", "migrated", lambda r: num(r, "migrated"), lambda r: num(r, "migrated"),
           lambda r: num(r, "legacy_migrated")),
    Metric("Refused", "refused", lambda r: num(r, "non_migratable"), lambda r: num(r, "non_migratable"),
           lambda r: num(r, "cuts") - num(r, "legacy_migrated")),
    Metric("Violations admitted", "viol", lambda r: num(r, "violations_admitted"),
           lambda r: num(r, "violations_admitted"), lambda r: num(r, "legacy_violations_admitted")),
    Metric("Obligations lost", "other", lambda r: num(r, "obligations_lost"), lambda r: num(r, "obligations_lost")),
    Metric("Spurious blocks", "other", lambda r: num(r, "spurious_blocks"), lambda r: num(r, "spurious_blocks")),
    Metric("No reference", "noref", _noref_old, lambda r: num(r, "new_side_unjudged") + num(r, "viol_history"),
           lambda r: num(r, "legacy_silent_migrated")),
    Metric("Silent migration", "silent", lambda r: num(r, "silent_migration"), lambda r: num(r, "silent_migration"),
           lambda r: num(r, "legacy_silent_migration")),
    Metric("Deadlock introduced", "other", lambda r: num(r, "not_live"), lambda r: num(r, "not_live")),
]
TIMED_METRICS = OBS_METRICS[:5] + [OBS_METRICS[6]] + [
    Metric("Deadlock introduced", "other", lambda r: num(r, "deadlock_introduced"),
           lambda r: num(r, "deadlock_introduced")),
    Metric("Deadline dropped", "other", lambda r: num(r, "deadline_dropped"), lambda r: num(r, "deadline_dropped")),
    Metric("Missed in history", "other", lambda r: num(r, "deadline_missed_in_history"),
           lambda r: num(r, "deadline_missed_in_history")),
    Metric("Missed in history, migrated", "other", lambda r: num(r, "missed_history_migrated"),
           lambda r: num(r, "missed_history_migrated")),
]
EXH_METRICS = [
    Metric("Migrated", "migrated", lambda r: num(r, "migrated"), lambda r: num(r, "migrated"),
           lambda r: num(r, "legacy_migrated")),
    Metric("Observed violations", "viol", lambda r: num(r, "obs"), lambda r: num(r, "obs"),
           lambda r: num(r, "legacy_obs")),
    Metric("Potential violations", "viol", lambda r: num(r, "pv_all"), lambda r: num(r, "pv_all"),
           lambda r: num(r, "legacy_pv_all")),
    Metric("Potential violations (harness events)", "viol", lambda r: num(r, "pv_h"), lambda r: num(r, "pv_h"),
           lambda r: num(r, "legacy_pv_h")),
    Metric("Potential violations, replayable cuts", "viol", lambda r: num(r, "pv_all_repl"),
           lambda r: num(r, "pv_all_repl"), lambda r: num(r, "legacy_pv_all_repl")),
    Metric("Potential violations, replayable cuts (harness events)", "viol", lambda r: num(r, "pv_h_repl"),
           lambda r: num(r, "pv_h_repl"), lambda r: num(r, "legacy_pv_h_repl")),
    Metric("Silent migrations", "silent", lambda r: num(r, "silent"), lambda r: num(r, "silent"),
           lambda r: num(r, "legacy_silent")),
    Metric("Potential spurious restrictions", "other", lambda r: num(r, "sr_all"), lambda r: num(r, "sr_all")),
    Metric("Potential spurious restrictions (harness events)", "other", lambda r: num(r, "sr_h"),
           lambda r: num(r, "sr_h")),
]


def compare(title: str, old: list[dict], new: list[dict], cats: list[dict], groups: dict, metrics: list[Metric],
            timed: bool, L: list[str], totals: dict) -> None:
    """One block: every metric of every group and strategy, old against new, with the attribution."""
    L += [f"### {title}", ""]
    if not old or not new:
        L += ["Skipped: " + ("the old" if not old else "the new") + " result file of this block was not found.", ""]
        return
    changed, same, unexplained = [], 0, 0
    for gname, pred in groups.items():
        for st in STRATS:
            o = [r for r in old if pred(r) and r["strategy"] == st]
            n = [r for r in new if pred(r) and r["strategy"] == st]
            c = [r for r in cats if pred(r) and r["strategy"] == st]
            for m in metrics:
                ov, nv = sum(m.old(r) for r in o), sum(m.new(r) for r in n)
                if ov == nv:
                    same += 1
                    continue
                parts: list[str] = []
                lv = None
                if m.legacy is not None:
                    lv = sum(m.legacy(r) for r in n)
                    if lv != ov:
                        key = "ii" if timed else "vi"
                        parts.append(f"{CAUSE[key]}: {lv - ov:+d} (the cuts themselves differ)")
                        totals[key] += abs(lv - ov)
                        unexplained += int(not timed)
                    bycat = defaultdict(int)
                    for r in c:
                        bycat[r["category"]] += m.new(r) - m.legacy(r)
                    for cat, dv in sorted(bycat.items()):
                        if dv:
                            key = cause_of(cat, st, m.kind)
                            parts.append(f"{CAUSE[key]}: {dv:+d} at {cat} cuts")
                            totals[key] += abs(dv)
                            unexplained += int(key == "vi")
                else:
                    key = "ii" if timed else "vi"
                    parts.append(f"{CAUSE[key]}: {nv - ov:+d} (no per-category counter for this number)")
                    totals[key] += abs(nv - ov)
                    unexplained += int(not timed)
                changed.append((gname, NAME[st], m.label, ov, nv, nv - ov, "" if lv is None else lv, "; ".join(parts)))
    L += [f"{len(changed)} numbers changed, {same} are unchanged"
          + (f", {unexplained} attributions fall under (vi)." if unexplained else "."), ""]
    if changed:
        L += ["| group | strategy | number | old | new | change | earlier rule on the new run | cause |",
              "|---|---|---|---|---|---|---|---|"]
        L += [f"| {g} | {s} | {m} | {o} | {n} | {d:+d} | {lv} | {why} |" for g, s, m, o, n, d, lv, why in changed]
        L.append("")


def table(L: list[str], header: list[str], rows: list[list]) -> None:
    L += ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    L += ["| " + " | ".join(str(x) for x in r) + " |" for r in rows]
    L.append("")


def sumby(rows: list[dict], keys: list[str], by: list[str]) -> dict:
    out: dict = {}
    for r in rows:
        k = tuple(pop_of(r) if b == "population" else r[b] for b in by)
        c = out.setdefault(k, defaultdict(int))
        for m in keys:
            c[m] += num(r, m)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", default=str(ROOT.parent / "_backups" / "review-fixes" / "results-before" / "results"))
    ap.add_argument("--after", default=str(ROOT / "results"))
    ap.add_argument("--out", action="append", default=None)
    a = ap.parse_args()
    B, A = Path(a.before), Path(a.after)
    outs = [Path(x) for x in (a.out or [str(ROOT / "results" / "CHANGES-MIGRATION-TIME.md")])]
    o_obs, n_obs = read(B / "rq3" / "rq3_pairs.csv"), read(A / "rq3" / "rq3_pairs.csv")
    c_obs = read(A / "rq3" / "rq3_categories.csv")
    o_exh = read(B / "rq3_exhaustive" / "rq3_exhaustive_pairs.csv")
    n_exh = read(A / "rq3_exhaustive" / "rq3_exhaustive_pairs.csv")
    c_exh = read(A / "rq3_exhaustive" / "rq3_exhaustive_categories.csv")
    o_t, n_t = read(B / "timed" / "rq3" / "timed_rq3_pairs.csv"), read(A / "timed" / "rq3" / "timed_rq3_pairs.csv")
    c_t = read(A / "timed" / "rq3" / "timed_rq3_categories.csv")
    totals: dict = defaultdict(int)
    pops = {"population A": lambda r: pop_of(r) == "A", "population B": lambda r: pop_of(r) == "B"}
    reals = sorted({r["pair"] for r in n_obs if "/real:" in r["pair"]})
    real_groups = {p: (lambda q: (lambda r: r["pair"] == q))(p) for p in reals}

    L = ["# Session Migration Results Before and After the Migration-Time Repair", "",
         "Generated by `experiments/offline/compare_migration.py` from the result files. No number in this file is "
         "typed by hand.", "",
         f"- before: `{B.as_posix()}` (git tag `results-before-migration-time-fix`)",
         f"- after: `{A.as_posix()}`", "",
         "The definitions of history category, violation and silent migration are in "
         "`experiments/offline/cut_eval.py`. The causes are:", ""]
    L += [f"- {v}" for v in CAUSE.values()]
    L += ["",
          "How a cause is assigned. The new result files count every cut under its history category, which is the "
          "outcome of checked replay on the cut. They also hold, for the same cuts, the count that the rule of the "
          "earlier scripts gives (column *earlier rule on the new run*). When this column equals the old value, the "
          "cuts and the strategies' states are the same as before and only the judgement changed. The change is then "
          "split by the category in which it arises. A change at interpretation-mismatch cuts is cause (i) for S2 and "
          "for the counts of migrated, refused and silent cuts, and cause (iii) for the violations of a baseline. A "
          "change at untranslatable or denied cuts is cause (iv). A change at recorded-miss cuts is cause (v). A "
          "difference between the old value and the earlier rule on the new run means that the cuts themselves "
          "differ. In the timed experiment this is cause (ii). Anything else is listed under (vi).", ""]

    # ------------------------------------------------------------------ totals
    L += ["## 1. Cuts, Upgrades and Classifications", ""]
    rows = []
    for name, o, n in (("untimed (random continuations)", o_obs, n_obs), ("untimed (exhaustive)", o_exh, n_exh),
                       ("timed", o_t, n_t)):
        for pop in ("A", "B"):
            oo = [r for r in o if r["strategy"] == "S2" and pop_of(r) == pop]
            nn = [r for r in n if r["strategy"] == "S2" and pop_of(r) == pop]
            rows.append([name, pop, len(oo), len(nn), sum(num(r, "cuts") for r in oo), sum(num(r, "cuts") for r in nn),
                         sum(num(r, "sessions") for r in oo), sum(num(r, "sessions") for r in nn)])
    table(L, ["experiment", "population", "upgrades old", "upgrades new", "cuts old", "cuts new", "sessions old",
              "sessions new"], rows)
    moved = []
    for name, o, n in (("untimed", o_obs, n_obs), ("timed", o_t, n_t)):
        oc = {r["pair"]: r["engine_class"] for r in o}
        nc = {r["pair"]: r["engine_class"] for r in n}
        moved += [f"{name} {p}: {oc[p]} -> {nc[p]}" for p in sorted(oc) if p in nc and oc[p] != nc[p]]
        percut = {(r["pair"], r["strategy"]): num(r, "cuts") for r in o}
        diff = [k for k in percut if percut[k] != {(r["pair"], r["strategy"]): num(r, "cuts") for r in n}.get(k)]
        L.append(f"- {name}: upgrades whose number of cuts differs between the two runs: {len({p for p, _ in diff})}")
    L += [f"- upgrades whose classification by the static check changed: {len(moved)}"] + [f"  - {x}" for x in moved] + [""]

    # ------------------------------------------------------------------ published tables
    L += ["## 2. Numbers That Changed", ""]
    compare("2.1 Untimed, two populations (table rq3_strategies)", o_obs, n_obs, c_obs, pops, OBS_METRICS, False, L,
            totals)
    compare("2.2 Untimed, the three real upgrades (table rq3_real)", o_obs, n_obs, c_obs, real_groups, OBS_METRICS,
            False, L, totals)
    compare("2.3 Untimed, exhaustive check (table rq3_exhaustive and its summary)", o_exh, n_exh, c_exh,
            dict(pops, **real_groups), EXH_METRICS, False, L, totals)
    compare("2.4 Timed (table timed_rq3)", o_t, n_t, c_t, pops, TIMED_METRICS, True, L, totals)
    L += ["Size of the attributed changes, summed over the four blocks (absolute values, cuts):", ""]
    L += [f"- {CAUSE[k]}: {totals[k]}" for k in CAUSE]
    L.append("")

    # ------------------------------------------------------------------ S2 refusals by category
    L += ["## 3. Checked Replay: Refusals Before and After, by History Category", ""]
    rows = []
    for name, o, n, c in (("untimed", o_obs, n_obs, c_obs), ("timed", o_t, n_t, c_t)):
        for pop in ("A", "B"):
            oo = [r for r in o if r["strategy"] == "S2" and pop_of(r) == pop]
            cc = sumby([r for r in c if r["strategy"] == "S2" and pop_of(r) == pop],
                       ["cuts", "non_migratable", "legacy_migrated"], ["category"])
            old_ref = sum(num(r, "non_migratable") for r in oo)
            for (cat,), v in sorted(cc.items()):
                if cat == "fine":
                    continue
                rows.append([name, pop, cat, v["cuts"], v["cuts"] - v["legacy_migrated"], v["legacy_migrated"]])
            tot = sum(v["non_migratable"] for v in cc.values())
            rows.append([name, pop, "**all refusals**", tot, f"old file: {old_ref}", tot - old_ref])
    table(L, ["experiment", "population", "history category", "cuts refused now", "of which refused before",
              "newly refused"], rows)
    L += ["In the rows of a category, *refused before* is the earlier rule recomputed on the new run. In the rows "
          "*all refusals* the old number is the one of the old result file and the last column is the change.", ""]

    # ------------------------------------------------------------------ the old split
    L += ["## 4. The Earlier Split of Silent Migrations (Population A: 5,967 = 4,247 + 1,720) in the New Categories", "",
          "The earlier exhaustive script called a migrated cut *silent* when its history did not replay, and split the "
          "silent cuts into *trivial* (the word it used as u was not a run of G', or its projection not a run of G) and "
          "*analysed*. The new run recomputes both flags on the same cuts and counts them per history category.", ""]
    for pop in ("A", "B"):
        oo = [r for r in o_exh if r["strategy"] == "S3" and pop_of(r) == pop]
        cc = sumby([r for r in c_exh if r["strategy"] == "S3" and pop_of(r) == pop],
                   ["cuts", "legacy_silent", "legacy_silent_trivial", "legacy_silent_analysed", "silent",
                    "new_side_unjudged", "history_not_run"], ["category"])
        rows = [[cat, v["cuts"], v["legacy_silent"], v["legacy_silent_trivial"], v["legacy_silent_analysed"],
                 v["silent"], v["history_not_run"], v["new_side_unjudged"]] for (cat,), v in sorted(cc.items())]
        rows.append(["**sum**"] + [sum(r[k] for r in rows) for k in range(1, 8)])
        rows.append(["**old file**", sum(num(r, "cuts") for r in oo), sum(num(r, "silent") for r in oo),
                     sum(num(r, "silent_trivial") for r in oo), sum(num(r, "silent_analysed") for r in oo), "", "", ""])
        L += [f"Population {pop} (the cut-level flags are the same for S0, S1 and S3; S3 is shown):", ""]
        table(L, ["history category", "cuts", "silent before", "of which trivial", "of which analysed", "silent now",
                  "u not a run of G' (every continuation violates)", "no u (new side not judged)"], rows)
    L += ["Reading. A *trivial* cut of the earlier split is now a cut whose translated history u exists and is not a "
          "run of G' (category non_replayable, or interpretation_mismatch when the interpretation already differs), "
          "plus the cuts without u whose truncated word happened not to be a run. An *analysed* cut is a cut without "
          "u: the earlier script judged it against a word from which the calls that mu' does not interpret had been "
          "left out. Such a cut is now in the category untranslatable or denied and is judged on the old side only.", ""]
    rows = []
    for pop in ("A", "B"):
        for st in ("S0", "S1", "S3"):
            cc = sumby([r for r in c_exh if r["strategy"] == st and pop_of(r) == pop],
                       ["migrated", "legacy_obs", "obs", "legacy_pv_all", "pv_all", "pv_all_old_side"], ["category"])
            for (cat,), v in sorted(cc.items()):
                if cat != "fine":
                    rows.append([pop, NAME[st], cat, v["migrated"], v["legacy_obs"], v["obs"], v["legacy_pv_all"],
                                 v["pv_all"], v["pv_all_old_side"]])
    L += ["Violations at the cuts that checked replay refuses, earlier rule against new rule, on the same cuts:", ""]
    table(L, ["population", "strategy", "history category", "migrated cuts", "observed, earlier rule",
              "observed, new rule", "potential, earlier rule", "potential, new rule",
              "potential with an old-side witness"], rows)

    # ------------------------------------------------------------------ intersections
    L += ["## 5. Silent Migrations and Violations: the Intersections Before and After", "",
          "Before: a silent migration was a migrated cut whose history did not replay. After: a silent migration is a "
          "cut that the strategy continued although checked replay refuses it, for any reason. Untimed upgrades, "
          "from the exhaustive result files of both runs (the old file gives the observed violations at silent cuts "
          "as obs minus obs_repl).", ""]
    rows = []
    for pop in ("A", "B"):
        for st in ("S0", "S1", "S3"):
            oo = [r for r in o_exh if r["strategy"] == st and pop_of(r) == pop]
            nn = [r for r in n_exh if r["strategy"] == st and pop_of(r) == pop]
            s = lambda rs, k: sum(num(r, k) for r in rs)
            rows.append([pop, NAME[st], s(oo, "silent"), s(oo, "obs") - s(oo, "obs_repl"), s(oo, "pv_all_silent"),
                         s(oo, "obs"), s(oo, "pv_all"),
                         s(nn, "silent"), s(nn, "obs_silent"), s(nn, "pv_all_silent"), s(nn, "obs"), s(nn, "pv_all")])
    table(L, ["population", "strategy", "silent, before", "silent and observed violation, before",
              "silent and potential violation, before", "observed violations, before", "potential violations, before",
              "silent, after", "silent and observed violation, after", "silent and potential violation, after",
              "observed violations, after", "potential violations, after"], rows)
    L += ["After, by history category (untimed; observed from rq3_categories.csv, potential from "
          "rq3_exhaustive_categories.csv):", ""]
    ob = sumby(c_obs, ["cuts", "migrated", "silent_migration", "violations_admitted", "viol_old_side", "viol_new_side",
                       "viol_history", "new_side_unjudged"], ["population", "strategy", "category"])
    ex = sumby(c_exh, ["pv_all", "pv_h", "pv_all_old_side", "sr_all"], ["population", "strategy", "category"])
    rows = []
    for (pop, st, cat), v in sorted(ob.items(), key=lambda z: (z[0][0], STRATS.index(z[0][1]), z[0][2])):
        if not v["migrated"]:
            continue
        e = ex.get((pop, st, cat), defaultdict(int))
        rows.append([pop, NAME[st], cat, v["migrated"], v["silent_migration"], v["violations_admitted"],
                     v["viol_old_side"], v["viol_new_side"], v["viol_history"], v["new_side_unjudged"], e["pv_all"],
                     e["pv_h"], e["pv_all_old_side"]])
    table(L, ["population", "strategy", "history category", "migrated", "silent", "observed violations",
              "old side", "new side", "u not a run", "new side not judged", "potential violations",
              "potential (harness events)", "potential with an old-side witness"], rows)
    L += ["Timed upgrades. The old timed result files do not record the violations at silent cuts, so only the state "
          "after is given, by history category (timed_rq3_categories.csv):", ""]
    tb = sumby(c_t, ["cuts", "migrated", "silent_migration", "violations_admitted", "legacy_violations_admitted",
                     "viol_old_side", "viol_new_side", "viol_history", "new_side_unjudged", "deadline_dropped"],
               ["population", "strategy", "category"])
    rows = []
    for (pop, st, cat), v in sorted(tb.items(), key=lambda z: (z[0][0], STRATS.index(z[0][1]), z[0][2])):
        if v["migrated"]:
            rows.append([pop, NAME[st], cat, v["migrated"], v["silent_migration"], v["violations_admitted"],
                         v["legacy_violations_admitted"], v["viol_old_side"], v["viol_new_side"], v["viol_history"],
                         v["new_side_unjudged"], v["deadline_dropped"]])
    table(L, ["population", "strategy", "history category", "migrated", "silent", "observed violations",
              "observed, earlier rule", "old side", "new side", "u_t not a run", "new side not judged",
              "deadline dropped"], rows)

    # ------------------------------------------------------------------ sanity
    L += ["## 6. Checks on the New Result Files", ""]
    s2a = [r for r in n_obs if r["strategy"] == "S2" and pop_of(r) == "A"]
    s2ae = [r for r in n_exh if r["strategy"] == "S2" and pop_of(r) == "A"]
    s2at = [r for r in n_t if r["strategy"] == "S2" and pop_of(r) == "A"]
    s = lambda rs, k: sum(num(r, k) for r in rs)
    L += [f"- S2 on population A, untimed: observed violations {s(s2a, 'violations_admitted')}, potential violations "
          f"{s(s2ae, 'pv_all')} (harness events: {s(s2ae, 'pv_h')}), potential spurious restrictions {s(s2ae, 'sr_all')}, "
          f"obligations lost {s(s2a, 'obligations_lost')}, over {s(s2a, 'migrated')} migrated cuts of {s(s2a, 'cuts')}.",
          f"- S2 on population A, timed: observed violations {s(s2at, 'violations_admitted')}, obligations lost "
          f"{s(s2at, 'obligations_lost')}, deadlines dropped {s(s2at, 'deadline_dropped')}, over {s(s2at, 'migrated')} "
          f"migrated cuts of {s(s2at, 'cuts')}.",
          f"- Cuts whose real old history is not a run of the old specification: untimed {s(n_obs, 'old_history_not_run')}, "
          f"timed {s(n_t, 'old_history_not_run')} (summed over the five strategies).",
          f"- Exhaustive search: inconclusive searches {s(n_exh, 'inconclusive')}; observed violations that the search "
          f"did not find although the continuation is strictly admissible {s(n_exh, 'obs_not_pv_all_bug')} "
          f"(harness events: {s(n_exh, 'obs_not_pv_h_bug')}); depth-0 spurious blocks without a short potential "
          f"spurious restriction {s(n_exh, 'sb_depth0_not_sr')}.",
          f"- Reference without a possible completion (u_t a run of G', no accepting marking reachable), cuts: untimed "
          f"{s([r for r in n_obs if r['strategy'] == 'S2'], 'ref_no_completion')}, timed "
          f"{s([r for r in n_t if r['strategy'] == 'S2'], 'ref_no_completion')}.", ""]
    text = "\n".join(L) + "\n"
    for p in outs:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print(f"written {p}")


if __name__ == "__main__":
    main()
