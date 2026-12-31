"""Combine the part files of sharded runs into the result files that the table and comparison scripts read.

Each experiment script runs as independent shards (`--shard i --of n --out DIR`, see common.add_shard_args), all
shards of one experiment writing into the same DIR.  This script runs the experiment's own `--merge` step on each
DIR (it fails if a part file is missing), copies the result files into a results tree with the layout of the
package's results/ folder, and regenerates the migration tables and the summary there (migration_tables.py).

  --rq3 DIR         output folder of the shards of rq3_migration.py
  --exhaustive DIR  output folder of the shards of rq3_exhaustive.py
  --timed DIR       output folder of the shards of timed_rq3.py
  --timed-rq1 DIR   output folder of the shards of timed_rq1.py
  --rq1 DIR         output folder of the shards of rq1_upgrade_checking.py
  --results DIR     results tree to write (default: results/ of the package)

Usage: python experiments/offline/merge_shards.py --rq3 out/rq3 --exhaustive out/exh --timed out/trq3 \\
           --timed-rq1 out/trq1 --results results
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PLAN = {   # option -> (script, sub-folder of the results tree, result files, tables)
    "rq3": ("rq3_migration.py", "rq3", ["rq3_pairs.csv", "rq3_categories.csv", "rq3_metrics.json", "rq3_summary.md"], []),
    "exhaustive": ("rq3_exhaustive.py", "rq3_exhaustive",
                   ["rq3_exhaustive_pairs.csv", "rq3_exhaustive_categories.csv", "rq3_exhaustive_lengths.csv",
                    "rq3_exhaustive_run.json", "rq3_exhaustive_summary.json", "rq3_exhaustive_summary.md",
                    "rq3_exhaustive.tex", "witnesses.json"], []),
    "timed": ("timed_rq3.py", "timed/rq3", ["timed_rq3_pairs.csv", "timed_rq3_categories.csv", "timed_rq3_metrics.json",
                                            "timed_rq3_summary.md"], ["timed_rq3.tex"]),
    "timed_rq1": ("timed_rq1.py", "timed/rq1", ["timed_rq1_pairs.csv", "timed_rq1_metrics.json",
                                                "timed_rq1_summary.md"], ["timed_rq1.tex"]),
    "rq1": ("rq1_upgrade_checking.py", "rq1", ["rq1_pairs.csv", "rq1_metrics.json", "rq1_summary.md"], []),
}


def main() -> None:
    ap = argparse.ArgumentParser()
    for k in PLAN:
        ap.add_argument("--" + k.replace("_", "-"), default=None)
    ap.add_argument("--results", default=str(ROOT / "results"))
    a = ap.parse_args()
    res = Path(a.results).resolve()
    for k, (script, sub, files, tables) in PLAN.items():
        d = getattr(a, k)
        if not d:
            continue
        d = Path(d).resolve()
        r = subprocess.run([sys.executable, str(HERE / script), "--merge", "--out", str(d)], cwd=str(HERE))
        if r.returncode != 0:
            sys.exit(f"merge of {script} failed with exit code {r.returncode} (3 = S2 violation witness on a "
                     f"conformant upgrade: see {d / 'S2-VIOLATION-WITNESS.md'})")
        (res / sub).mkdir(parents=True, exist_ok=True)
        for f in files:
            shutil.copy2(d / f, res / sub / f)
        (res / "tables").mkdir(parents=True, exist_ok=True)
        for f in tables:
            shutil.copy2(d / "tables" / f, res / "tables" / f)
        print(f"merged {script}: {len(files) + len(tables)} files -> {res / sub}", flush=True)
    if (res / "rq3" / "rq3_categories.csv").exists():
        r = subprocess.run([sys.executable, str(HERE / "migration_tables.py"), "--results", str(res)], cwd=str(HERE))
        if r.returncode != 0:
            sys.exit("migration_tables.py failed")


if __name__ == "__main__":
    main()
