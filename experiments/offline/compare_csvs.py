"""Compare the CSV files and tables of a fresh offline run with the shipped ones, cell by cell, ignoring timings.

Usage (from the repository root, after `py -3.11 run_all.py full` or experiments/offline/run_all.py):
  py -3.11 experiments/offline/compare_csvs.py [--shipped DIR] [--fresh DIR] [--show N]

  --shipped DIR  the shipped results (default: results/). If you work on a copy without git, copy results/ to
                 results.shipped/ BEFORE the full run (the run copies its tables over results/tables/) and pass
                 --shipped results.shipped
  --fresh DIR    the fresh results (default: experiments/offline/results/)
  --show N       differing cells to print per file (default 10)

Compared: every CSV under rq1/, rq2a/, rq3/ and every LaTeX table (`.tex`, cell by cell) under tables/ that exists
in both (a shipped `.csv.gz` is read as the `.csv`). Skipped: the overhead experiment (rq4/, tables/rq4_cost) and every column or table
row whose name marks a time or the timing-budgeted baseline B3, whose values vary between runs by design. Rows are
matched by position (the scripts write them in a fixed order).

Free-text diagnostic columns (DIAGNOSTIC below, for example `structural_reason` in rq1/rq1_pairs.csv) are reported
but do not count as differences.

Exit code 0 when nothing but skipped or diagnostic columns differs, 1 otherwise. Complements
compare_with_shipped.py, which compares the metrics JSON files.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SUBDIRS = ("rq1", "rq2a", "rq3", "tables")
TIMING = re.compile(r"(time|_s$|_s_|seconds|_ms|latency|^B3|B3 |B3_)", re.I)
TIMING_TABLE_ROWS = re.compile(r"B3", re.I)   # rows of rq1_main for the timing-budgeted baseline
SKIP_TABLES = {"rq4_cost"}                      # timing only
DIAGNOSTIC = {"structural_reason"}              # free text; reported, not counted


def read_tex_table(p: Path) -> list[list[str]]:
    """Rows of a booktabs table (header first) as lists of cells; section rows (multicolumn) are kept as one cell."""
    body = p.read_text(encoding="utf-8").split("\\toprule", 1)[1].split("\\bottomrule", 1)[0]
    rows = []
    for line in body.splitlines():
        line = line.strip()
        if not line or line.startswith("\\midrule"):
            continue
        rows.append([c.strip() for c in line.rstrip("\\").strip().split("&")])
    return rows


def read_csv(p: Path) -> list[list[str]]:
    if p.suffix == ".tex":
        return read_tex_table(p)
    if not p.exists() and p.with_name(p.name + ".gz").exists():
        p = p.with_name(p.name + ".gz")
    data = gzip.decompress(p.read_bytes()) if p.suffix == ".gz" else p.read_bytes()
    return list(csv.reader(io.StringIO(data.decode("utf-8"))))


def same(a: str, b: str) -> bool:
    if a == b:
        return True
    try:
        fa, fb = float(a), float(b)
    except ValueError:
        return False
    return abs(fa - fb) <= 1e-9 * max(1.0, abs(fa), abs(fb)) or (fa != fa and fb != fb)


def compare(shipped: Path, fresh: Path, show: int) -> tuple[int, int]:
    A, B = read_csv(shipped), read_csv(fresh)
    if not A or not B:
        print(f"  {fresh.name}: empty file"); return 0, 1
    ha, hb = A[0], B[0]
    if ha != hb:
        print(f"  {fresh.name}: DIFFERENT HEADER\n    shipped {ha}\n    fresh   {hb}"); return 0, 1
    keep = [i for i, h in enumerate(ha) if not TIMING.search(h)]
    skipped = [h for h in ha if TIMING.search(h)]
    diffs, diag = [], {}
    if len(A) != len(B):
        diffs.append(f"row count: shipped {len(A) - 1}, fresh {len(B) - 1}")
    for r, (ra, rb) in enumerate(zip(A[1:], B[1:]), 1):
        if TIMING_TABLE_ROWS.search(ra[0] if ra else "") and shipped.parent.name == "tables":
            continue
        for i in keep:
            va = ra[i] if i < len(ra) else ""
            vb = rb[i] if i < len(rb) else ""
            if same(va, vb):
                continue
            if ha[i] in DIAGNOSTIC:
                diag[ha[i]] = diag.get(ha[i], 0) + 1
                continue
            diffs.append(f"row {r} ({ra[0] if ra else ''}), column {ha[i]!r}: shipped {va!r} -> fresh {vb!r}")
    status = "identical" if not diffs else f"{len(diffs)} difference(s)"
    note = f"; skipped timing columns: {', '.join(skipped)}" if skipped else ""
    print(f"  {fresh.relative_to(fresh.parents[1]).as_posix()}: {len(A) - 1} rows, {status}{note}")
    for col, n in diag.items():
        print(f"      note: diagnostic text column {col!r} differs in {n} rows (not counted; see --help)")
    for d in diffs[:show]:
        print(f"      {d}")
    if len(diffs) > show:
        print(f"      ... {len(diffs) - show} more")
    return 1, 1 if diffs else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--shipped", default=str(ROOT / "results"))
    ap.add_argument("--fresh", default=str(ROOT / "experiments" / "offline" / "results"))
    ap.add_argument("--show", type=int, default=10)
    a = ap.parse_args()
    shipped, fresh = Path(a.shipped).resolve(), Path(a.fresh).resolve()
    if not fresh.exists():
        print(f"no fresh results in {fresh}; run `py -3.11 run_all.py full` first")
        return 1
    if shipped == ROOT / "results":
        print("note: results/tables/ is overwritten by a full run; for the tables use `git diff results/tables` "
              "or --shipped with a copy made before the run\n")
    files, bad = 0, 0
    for sub in SUBDIRS:
        fdir = fresh / sub
        if not fdir.exists():
            print(f"## {sub}: no fresh output"); continue
        print(f"## {sub}")
        for f in sorted(fdir.glob("*.csv")) + sorted(fdir.glob("*.tex")):
            if f.stem in SKIP_TABLES:
                print(f"  {sub}/{f.name}: timing only, skipped"); continue
            s = shipped / sub / f.name
            if not (s.exists() or s.with_name(s.name + ".gz").exists()):
                print(f"  {sub}/{f.name}: not shipped, skipped"); continue
            n, d = compare(s, f, a.show)
            files += n
            bad += d
    print(f"\nCSV files compared: {files}; files with differences outside timing columns: {bad}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
