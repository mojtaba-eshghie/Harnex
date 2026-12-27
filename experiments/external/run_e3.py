"""E3 of the comparison with existing tools (RQ3 of the full paper): released change gates on the RQ1 upgrade cases
(extends the RQ1 table).

Each gate adapter judges every labelled case (common.discover_cases: the RQ1 pairs incl. the real upgrades, in
RQ1's order) via ``judge_case(case.path)`` -> admit | reject | needs_approval. Detection (positive class breaking):
a case counts as rejected when the verdict is not admit (reject or needs_approval: the upgrade does not go through
unattended); the strict variant counts only reject. Metrics as RQ1 (offline common.prf).

Output (--out): e3_cases.csv (one row per system x case; resumable), e3_metrics.json, e3_summary.md.

Usage: py -3.11 experiments/external/run_e3.py --systems progent,agent_risk
"""
from __future__ import annotations

import json
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as X  # noqa: E402

FIELDS = ["system", "case", "domain", "operator", "family", "truth", "real", "verdict", "reason", "predicted_reject",
          "predicted_reject_strict", "time_s", "error"]


def run(systems: list[str], domains: list[str] | None, limit: int, seed: int, out: Path, fresh: bool) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    gates = [a for a in (X.load_adapter(n) for n in systems) if a.kind == "gate"]
    cases = [c for c in X.discover_cases(domains) if c.truth in ("breaking", "preserving")]
    if limit:
        cases = cases[:limit]
    sink = X.OC.CsvSink(out / "e3_cases.csv", FIELDS, ("system", "case"), fresh=fresh)
    X.log(f"E3 start: gates {[g.name for g in gates]}, {len(cases)} cases", "rq5-e3")
    t0 = time.time()
    for g in gates:
        dom = g.domains()
        for k, c in enumerate(cases):
            if (dom is not None and c.domain not in dom) or sink.has(g.name, c.pid):
                continue
            row = {"system": g.name, "case": c.pid, "domain": c.domain, "operator": c.operator, "family": c.family,
                   "truth": c.truth, "real": c.real}
            t = time.perf_counter()
            try:
                v = g.judge_case(c.path)
                row.update(verdict=v.verdict, reason=v.reason[:300], predicted_reject=not v.admitted,
                           predicted_reject_strict=v.verdict == X.REJECT)
            except Exception as e:
                row["error"] = f"{type(e).__name__}: {e}"[:300]
                X.log(f"E3 {g.name} {c.pid}: {traceback.format_exc(limit=2)}", "rq5-e3")
            row["time_s"] = time.perf_counter() - t
            sink.write(row)
            if k % 50 == 0:
                print(f"  {g.name} {k + 1}/{len(cases)} {time.time() - t0:.0f}s", flush=True)
    sink.close()
    want = {c.pid for c in cases}
    names = {g.name for g in gates}
    rows = [r for r in X.OC.read_csv(out / "e3_cases.csv") if r["case"] in want and r["system"] in names]
    S = summarize(rows)
    S.update(seed=seed, systems=[g.name for g in gates], labels={g.name: g.display() for g in gates},
             provenance={g.name: g.info() for g in gates})
    X.OC.write_json(out / "e3_metrics.json", S)
    write_summary(out, S)
    return rows


def _b(x) -> bool:
    return str(x) in ("1", "True", "true")


def summarize(rows: list[dict]) -> dict:
    out: dict = {"overall": {}, "strict": {}, "by_family": {}, "verdicts": {}, "errors": {}}
    for s in sorted({r["system"] for r in rows}):
        rs = [r for r in rows if r["system"] == s and not r.get("error")]
        out["errors"][s] = [r["case"] for r in rows if r["system"] == s and r.get("error")]
        out["overall"][s] = X.OC.prf([(r["truth"] == "breaking", _b(r["predicted_reject"])) for r in rs])
        out["strict"][s] = X.OC.prf([(r["truth"] == "breaking", _b(r["predicted_reject_strict"])) for r in rs])
        out["verdicts"][s] = {v: sum(r["verdict"] == v for r in rs) for v in X.GATE_VERDICTS}
        fam = {}
        for f in sorted({r["family"] for r in rs}):
            sub = [r for r in rs if r["family"] == f]
            d = X.OC.prf([(r["truth"] == "breaking", _b(r["predicted_reject"])) for r in sub])
            d["breaking"] = sum(r["truth"] == "breaking" for r in sub)
            fam[f] = d
        out["by_family"][s] = fam
        ts = [float(r["time_s"]) for r in rs if r.get("time_s")]
        out.setdefault("mean_time_s", {})[s] = sum(ts) / len(ts) if ts else float("nan")
    return out


def write_summary(out: Path, S: dict) -> None:
    cols = ["system", "n", "tp", "fp", "fn", "tn", "precision", "recall", "f1", "accepted_but_breaking",
            "rejected_but_preserving"]
    tab = [{"system": s, **d} for s, d in S["overall"].items()]
    tab_s = [{"system": s, **d} for s, d in S["strict"].items()]
    L = ["# E3 (RQ3 of the Full Paper): Released Change Gates on the RQ1 Cases", "",
         "Positive class = breaking. Detection = verdict is not admit (reject or needs_approval); strict = reject "
         "only.", "", "## Overall", "", X.OC.md_table(tab, cols), "", "## Strict (needs_approval counts as admit)", "",
         X.OC.md_table(tab_s, cols), "", "## Verdict counts", ""]
    L += [f"- {s}: {json.dumps(v)}; mean time {S['mean_time_s'][s] * 1000:.1f} ms; errors {len(S['errors'][s])}"
          for s, v in S["verdicts"].items()]
    L += ["", "## Per operator family (recall / rejected-but-preserving)", ""]
    for s, fam in S["by_family"].items():
        L.append(X.OC.md_table([{"system": s, "family": f, "n": d["n"], "breaking": d["breaking"],
                                 "recall": d["recall"], "rejected_but_preserving": d["rejected_but_preserving"]}
                                for f, d in fam.items()],
                               ["system", "family", "n", "breaking", "recall", "rejected_but_preserving"]))
        L.append("")
    L += ["## Provenance", ""] + [f"- {k}: {json.dumps(v, sort_keys=True)}" for k, v in S["provenance"].items()]
    X.write_text(out / "e3_summary.md", "\n".join(L) + "\n")


def main() -> None:
    ap = X.base_parser(__doc__, "dummy_gate")
    a = ap.parse_args()
    t0 = time.time()
    rows = run(X.parse_list(a.systems) or ["dummy_gate"], X.parse_list(a.domains), a.limit, a.seed, Path(a.out),
               a.fresh)
    X.log(f"E3 done: {len(rows)} rows, {time.time() - t0:.0f}s", "rq5-e3")


if __name__ == "__main__":
    main()
