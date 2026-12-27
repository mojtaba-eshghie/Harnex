"""Compare a fresh offline run (experiments/offline/results/) with the shipped results (results/).

Usage: py -3.11 experiments/offline/compare_with_shipped.py [--all]

Prints, per experiment, the metric values that differ (timings excluded). Expected differences: none. The B3 x1 baseline
of RQ1, whose budget is the measured checker time, and the overhead experiment, which is timing only, are not
compared. With --all every differing value is printed, otherwise the first 40 per file.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import common as C


def flat(d, pre=""):
    """Flatten nested metrics into {dotted.key: value}; lists of per-domain or per-pair records are keyed by name."""
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            out.update(flat(v, f"{pre}{k}."))
    elif isinstance(d, list):
        if all(isinstance(x, dict) and ("domain" in x or "pair" in x) for x in d) and d:
            for x in d:
                key = x.get("pair") or (x.get("domain", "") + ("|" + x["split"] if "split" in x else "")
                                        + ("|" + x["label"] + "=" + str(x.get("value")) if "label" in x else ""))
                out.update(flat({k: v for k, v in x.items() if k not in ("pair", "domain", "split", "label", "value")},
                                f"{pre}[{key}]."))
        else:
            out[pre.rstrip(".")] = json.dumps(d, sort_keys=True, default=str)[:120]
    else:
        out[pre.rstrip(".")] = d
    return out


SHIPPED = C.ROOT / "results"
FILES = [("rq1", "rq1/rq1_metrics.json"), ("rq2a", "rq2a/rq2a_metrics.json"), ("rq3", "rq3/rq3_metrics.json"),
         ("tables_v2", "tables_v2.json")]
TIMING = ("seconds", "time", "_ms", "_s", "examples", "by_position", "generated", "B3_x1", "B3 fuzz x1")
# which side file supplied the full tool results (the conversation side files *.turns.jsonl or the results-only
# side files *.results.jsonl.gz, which hold the same text): metadata, not a result
SIDE_META = (".turns_file", ".side_kind")


def main() -> int:
    show_all = "--all" in sys.argv
    total = 0
    for name, rel in FILES:
        a, b = SHIPPED / rel, C.RESULTS / rel
        if not b.exists():
            print(f"## {name}: no fresh result at {b.relative_to(C.ROOT)} (run experiments/offline/run_all.py first)")
            continue
        A = flat(json.loads(a.read_text(encoding="utf-8")))
        B = flat(json.loads(b.read_text(encoding="utf-8")))
        diff = []
        for k in sorted(set(A) | set(B)):
            if any(t in k for t in TIMING) or (k.startswith("result_sources") and k.endswith(SIDE_META)):
                continue
            va, vb = A.get(k), B.get(k)
            if isinstance(va, float) and isinstance(vb, float) and (abs(va - vb) < 1e-9 or (va != va and vb != vb)):
                continue
            if va != vb:
                diff.append(f"- `{k}`: shipped {va} -> fresh {vb}")
        total += len(diff)
        print(f"## {name}: {len(diff)} differing values (timings and B3 x1 excluded)")
        print("\n".join(diff if show_all else diff[:40]))
    print(f"\nTOTAL differing values: {total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
