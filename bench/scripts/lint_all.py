"""Run `anchor lint <spec> --mapping --harness` over every hand-written bundle in bench/domains/
(every directory containing spec.dcr.json + mapping.json + harness.json). Checks: no deadlock, no livelock
(accepting marking reachable from every reachable marking), every event enabled in some reachable marking,
uncontrollable lint, and O1 coverage of the mapping.  Optionally also the generated pair bundles (--pairs; these
are NOT required to pass: breaking pairs may deadlock by construction).

Usage: py -3.11 bench/scripts/lint_all.py [--pairs]     exit code 1 if any domain bundle fails.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def bundles(base: Path):
    for spec in sorted(base.rglob("spec.dcr.json")):
        d = spec.parent
        if (d / "mapping.json").exists() and (d / "harness.json").exists():
            yield d


def lint(d: Path) -> dict:
    cmd = [sys.executable, "-m", "anchor.cli", "lint", str(d / "spec.dcr.json"), "--mapping", str(d / "mapping.json"),
           "--harness", str(d / "harness.json")]
    p = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "error": (p.stderr or p.stdout)[-500:]}


def main() -> int:
    bad = 0
    targets = list(bundles(ROOT / "domains"))
    if "--pairs" in sys.argv:
        targets += list(bundles(ROOT / "pairs"))
    print(f"{'bundle':55s} {'|E|':>4s} {'rel':>4s} {'reach':>7s}  ok  issues")
    for d in targets:
        r = lint(d)
        issues = []
        for k in ("dead_events", "deadlocks", "livelocks", "uncontrollable_issues"):
            if r.get(k):
                issues.append(f"{k}={r[k][:3]}")
        if r.get("coverage") and not r["coverage"].get("ok"):
            issues.append(f"coverage: {[u['tool'] for u in r['coverage']['uncovered']]} "
                          f"unknown_events={r['coverage'].get('unknown_events')}")
        if "error" in r:
            issues.append(r["error"])
        is_domain = "domains" in d.parts
        bad += (not r.get("ok", False)) and is_domain
        print(f"{str(d.relative_to(ROOT)):55s} {r.get('events', '-'):>4} {r.get('relations', '-'):>4} "
              f"{r.get('reach_size', '-'):>7}  {'Y' if r.get('ok') else 'N'}   {'; '.join(issues)}")
    print(f"\n{len(targets)} bundles, {bad} domain bundle(s) failing")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
