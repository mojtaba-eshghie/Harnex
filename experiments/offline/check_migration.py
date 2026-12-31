"""Sanity checks on merged session-migration results.  Reads result files only.

  1. Checked replay (S2) on population A: observed violations (untimed and timed) and potential violations
     (exhaustive) must be 0.  If one is not, the upgrades concerned and the recorded witnesses are printed and the
     script stops with exit code 3.  Nothing is adjusted.
  2. Totals of cuts and sessions per upgrade against the results before the repair (--before): they must be equal,
     and every difference is listed.
  3. Internal checks of the new files: the categories of a strategy add up to its row; the real old history is a
     run of the old specification at every cut; the exhaustive search has no inconclusive search and finds every
     strictly admissible observed violation.
  4. Determinism (--same DIR1 DIR2, optional, repeatable): the part files present in both folders are identical.

Usage: python experiments/offline/check_migration.py [--after results] [--before DIR] [--same DIR1 DIR2]
Exit code: 0 all checks pass, 3 an S2 violation on population A, 1 another check fails.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def read(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def num(r: dict, k: str) -> int:
    v = r.get(k)
    return int(v) if v not in (None, "") else 0


def pop(r: dict) -> str:
    return r.get("population") or ("A" if r["classification"] == "conformant" else "B")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--after", default=str(ROOT / "results"))
    ap.add_argument("--before", default=str(ROOT.parent / "_backups" / "review-fixes" / "results-before" / "results"))
    ap.add_argument("--same", nargs=2, action="append", default=[])
    a = ap.parse_args()
    A, B = Path(a.after), Path(a.before)
    files = {"untimed": ("rq3/rq3_pairs.csv", "rq3/rq3_categories.csv"),
             "exhaustive": ("rq3_exhaustive/rq3_exhaustive_pairs.csv", "rq3_exhaustive/rq3_exhaustive_categories.csv"),
             "timed": ("timed/rq3/timed_rq3_pairs.csv", "timed/rq3/timed_rq3_categories.csv")}
    bad, s2 = [], []
    for name, (pf, cf) in files.items():
        rows, cats = read(A / pf), read(A / cf)
        if not rows:
            print(f"[skip] {name}: {A / pf} not found")
            continue
        # 1. S2 on population A
        keys = ["obs", "pv_all", "pv_h", "sr_all"] if name == "exhaustive" else ["violations_admitted", "obligations_lost"]
        s2a = [r for r in rows if r["strategy"] == "S2" and pop(r) == "A"]
        tot = {k: sum(num(r, k) for r in s2a) for k in keys}
        print(f"[1] {name}: S2 on population A over {sum(num(r, 'migrated') for r in s2a)} migrated cuts of "
              f"{sum(num(r, 'cuts') for r in s2a)} in {len(s2a)} upgrades: {tot}")
        for r in s2a:
            if any(num(r, k) for k in keys):
                s2.append(f"{name}: {r['pair']} " + ", ".join(f"{k}={num(r, k)}" for k in keys if num(r, k)))
        # 2. totals against the results before
        old = {(r["pair"], r["strategy"]): r for r in read(B / pf)}
        if old:
            new = {(r["pair"], r["strategy"]): r for r in rows}
            d = [k for k in sorted(set(old) | set(new)) if k not in old or k not in new
                 or num(old[k], "cuts") != num(new[k], "cuts") or num(old[k], "sessions") != num(new[k], "sessions")]
            print(f"[2] {name}: {len(new)} rows now, {len(old)} before; rows whose cuts or sessions differ: {len(d)}")
            bad += [f"{name}: cuts or sessions differ for {k}" for k in d[:20]]
        else:
            print(f"[2] {name}: no result file before under {B / pf}")
        # 3. internal checks
        by: dict = {}
        for r in cats:
            c = by.setdefault((r["pair"], r["strategy"]), {})
            for k in ("cuts", "migrated"):
                c[k] = c.get(k, 0) + num(r, k)
        mism = [k for k, r in ((k, r) for k, r in ((kk, {(x["pair"], x["strategy"]): x for x in rows}.get(kk)) for kk in by)
                               if r is not None) if by[k]["cuts"] != num(r, "cuts") or by[k]["migrated"] != num(r, "migrated")]
        nr = sum(num(r, "old_history_not_run") for r in rows)
        print(f"[3] {name}: rows whose categories do not add up: {len(mism)}; cuts whose old history is not a run: {nr}")
        bad += [f"{name}: categories do not add up for {k}" for k in mism[:20]]
        if nr:
            bad.append(f"{name}: {nr} cuts whose real old history is not a run of the old specification")
        if name == "exhaustive":
            for k in ("inconclusive", "obs_not_pv_all_bug", "obs_not_pv_h_bug", "sb_depth0_not_sr"):
                v = sum(num(r, k) for r in rows)
                print(f"[3] exhaustive: {k} = {v}")
                if v:
                    bad.append(f"exhaustive: {k} = {v}")
    # 4. determinism
    for d1, d2 in a.same:
        p1 = {f.name: f for f in Path(d1).glob("**/parts/*.json")} or {f.name: f for f in Path(d1).glob("*.json")}
        p2 = {f.name: f for f in Path(d2).glob("**/parts/*.json")} or {f.name: f for f in Path(d2).glob("*.json")}
        common = sorted(set(p1) & set(p2))

        def norm(f: Path):
            d = json.loads(f.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("meta"), dict):
                d["meta"].pop("seconds", None)          # the only timing stored in a part file
            return d
        diff = [n for n in common if norm(p1[n]) != norm(p2[n])]
        print(f"[4] {d1} vs {d2}: {len(common)} part files in both, {len(diff)} differ")
        bad += [f"determinism: {n} differs between {d1} and {d2}" for n in diff[:20]]
        if not common:
            bad.append(f"determinism: no common part file in {d1} and {d2}")
    if s2:
        print("\nSTOP: checked replay admits a violation on a conformant upgrade. Nothing was adjusted.")
        for x in s2:
            print("  " + x)
        for wf in (A / "rq3" / "S2-VIOLATION-WITNESS.md", A / "rq3_exhaustive" / "witnesses.json",
                   A / "timed" / "rq3" / "timed_rq3_metrics.json"):
            if wf.exists():
                print(f"  witnesses: {wf}" + (" (key s2_violation_witnesses_conformant)" if wf.suffix == ".json"
                                              and "timed" in wf.name else ""))
        sys.exit(3)
    if bad:
        print("\nFAILED:")
        for x in bad:
            print("  " + x)
        sys.exit(1)
    print("\nall checks pass")


if __name__ == "__main__":
    main()
