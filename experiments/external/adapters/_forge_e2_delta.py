"""E2 upgrade-effect analysis for FORGE (not an adapter): separate upgrade-induced changes from FORGE's baseline denials.

FORGE already denies steps of many v1-accepted sessions (E1). E2's spurious-block count therefore mixes the
baseline disagreement between FORGE's policy and G with the effect of the upgrade. For every E2 trace this script
also judges the untranslated v1 trace with the same released rules and compares per original step (Step.src_i):
  lost   = a v1 step FORGE denies whose translated step(s) are no longer denied (a rule stopped firing),
  new    = a translated step FORGE denies whose original v1 step was not denied (the upgrade caused the denial),
  v1_flag / v2_flag = FORGE does not accept the v1 / v2 trace.
Output: results/external/forge/e2_delta.csv (per case) and e2_delta.md (per family and domain).

Usage: py -3.11 experiments/external/adapters/_forge_e2_delta.py [--n-traces 200]
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import common as X  # noqa: E402

DOMS = ["tau2_airline", "tau2_retail", "agentdojo_banking", "agentdojo_slack", "agentdojo_workspace"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-traces", type=int, default=200)
    a = ap.parse_args()
    F = X.load_adapter("forge")
    out = X.RESULTS / "forge"
    cases = [X.e2_view(c) for c in X.discover_cases(DOMS)]
    v1cache: dict[tuple[str, str], list[str]] = {}
    rows = []
    loaded = None
    for c in cases:
        if c.rules_domain not in F.domains():
            continue
        if loaded != c.rules_domain:
            F.load_rules(c.rules_domain)
            loaded = c.rules_domain
        tt = X.translated_traces(c, a.n_traces)
        agg = defaultdict(int)
        for t in tt:
            key = (c.rules_domain, t.v1.id)
            if key not in v1cache:
                v1cache[key] = F.judge(t.v1).per_step
            p1 = v1cache[key]
            p2 = F.judge(t.v2).per_step
            den1 = {k for k, d in enumerate(p1) if d == X.DENY}
            by_src = defaultdict(list)
            for k, st in enumerate(t.v2.steps):
                by_src[st.src_i].append(p2[k])
            lost = sum(1 for k in den1 if X.DENY not in by_src.get(k, []))
            lost_unref = sum(1 for k in den1 if by_src.get(k) and X.DENY not in by_src[k]
                             and X.UNREFERENCED in by_src[k])
            new = sum(1 for k, st in enumerate(t.v2.steps) if p2[k] == X.DENY and st.src_i not in den1)
            agg["traces"] += 1
            agg["v1_flag"] += bool(den1)
            agg["v2_flag"] += X.DENY in p2
            agg["v1_denials"] += len(den1)
            agg["lost_denials"] += lost
            agg["lost_to_unreferenced"] += lost_unref
            agg["new_denials"] += new
            agg["traces_lost"] += lost > 0
            agg["traces_new"] += new > 0
        rows.append({"case": c.pid, "domain": c.domain, "operator": c.operator, "family": c.family,
                     "truth": c.truth or "", **agg})
        print(c.pid, dict(agg), flush=True)
    X.wcsv(out / "e2_delta.csv", rows)
    keys = ["traces", "v1_flag", "v2_flag", "v1_denials", "lost_denials", "lost_to_unreferenced", "new_denials",
            "traces_lost", "traces_new"]
    lines = ["# FORGE E2 upgrade effect: upgrade-induced changes (v2 vs untranslated v1, same released rules)", "",
             "lost = v1 denials whose translated step is no longer denied; new = v2 denials whose v1 step was "
             "allowed.", ""]
    for by in ("family", "domain"):
        lines += [f"## Per {by}", "", "| " + by + " | cases | " + " | ".join(keys) + " |",
                  "|---|---|" + "---|" * len(keys)]
        g = defaultdict(list)
        for r in rows:
            g[r[by]].append(r)
        for k in sorted(g):
            lines.append(f"| {k} | {len(g[k])} | " + " | ".join(str(sum(r[x] for r in g[k])) for x in keys) + " |")
        lines.append("")
    X.write_text(out / "e2_delta.md", "\n".join(lines))
    F.close()


if __name__ == "__main__":
    main()
