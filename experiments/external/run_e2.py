"""E2 of the comparison with existing tools (RQ3 of the full paper): fixed-vocabulary monitors under an upgrade
(extends RQ1).

For each monitor and each upgrade case in a domain it ships rules for: keep the released v1 rules unchanged
(``load_rules(case.rules_domain, "v1")``) and judge the case's v2 traces, i.e. the B2 regression gate's v1 traces
(common.v1_traces: same sessions, same order, up to --n-traces) translated by rho (common.translated_traces).
Ground truth: the eta-projection of the translated trace judged by the original model G (common.ground_truth).
SOPBench constraint labels of the original session are the secondary oracle.

Measures per trace: (i) vacuity (calls whose tool no loaded rule references; also for the untranslated v1 trace),
(ii) admitted violation (monitor final = conformant although G rejects the projection or ends non-accepting),
(iii) spurious blocks (steps the monitor denies although G permits the projected step), (iv) stall.
Real tau -> tau2 upgrades run in the reverse direction (common.e2_view): tau2 rules on tau2 sessions translated
by the inverse rho into the tau1 vocabulary, judged by the tau2 model.

Output (--out): e2_sessions.csv (one row per system x case x trace; resumable), e2_cases.csv, e2_metrics.json,
e2_summary.md. --limit = number of cases (RQ1 order); --operators filters operator names.

Usage: py -3.11 experiments/external/run_e2.py --systems contragent --domains tau2_airline --n-traces 200
"""
from __future__ import annotations

import json
import sys
import time
import traceback
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as X  # noqa: E402

FIELDS = ["system", "case", "domain", "operator", "family", "truth", "real", "direction", "rules_domain", "idx",
          "session_id", "trace_source", "translated_ok", "n_steps_v1", "n_steps", "n_unref_rules_v1", "vacuity_v1",
          "n_unref_rules", "vacuity", "final", "accepted", "first_denied_step", "n_deny", "n_unreferenced",
          "g_verdict", "g_first_reject", "g_violation", "n_unmapped", "n_explicit_deny", "g_outcomes",
          "g_model_errors", "n_results", "b2_trace_ok", "admitted_violation",
          "admitted_run_violation", "admitted_accept_violation", "spurious_blocks", "stall", "sop_constraint_ok",
          "llm_calls", "model_errors", "notes", "error"]
CASE_FIELDS = ["system", "case", "domain", "operator", "family", "truth", "real", "direction", "traces", "calls",
               "unref", "vacuity", "vacuity_v1", "g_violations", "admitted_violations", "spurious_blocks",
               "traces_with_spurious", "stalls", "flagged_traces", "case_flagged", "b2_verdict", "g_model_errors",
               "errors"]


def trace_row(a, c: X.Case, t: X.TranslatedTrace, gt: X.GroundTruth, pats: set[str]) -> dict:
    v1, v2 = t.v1, t.v2
    u1, n1, _ = X.vacuity(v1, pats)
    u2, n2, _ = X.vacuity(v2, pats)
    sop = X.sopbench_label(v1)
    row = {"system": a.name, "case": c.pid, "domain": c.domain, "operator": c.operator, "family": c.family,
           "truth": c.truth or "", "real": c.real, "direction": c.direction, "rules_domain": c.rules_domain,
           "idx": t.index, "session_id": v1.id, "trace_source": t.source, "translated_ok": t.ok,
           "n_steps_v1": n1, "n_steps": n2, "n_unref_rules_v1": u1, "vacuity_v1": u1 / n1 if n1 else "",
           "n_unref_rules": u2, "vacuity": u2 / n2 if n2 else "", "g_verdict": gt.verdict,
           "g_first_reject": gt.first_reject_step, "g_violation": gt.violation, "n_unmapped": gt.n_unmapped,
           "n_explicit_deny": gt.explicit_unmapped, "g_outcomes": gt.n_outcomes, "g_model_errors": gt.model_errors,
           "n_results": sum(r is not None for r in v2.results()),
           "b2_trace_ok": t.ok and gt.g2_accepted,
           "sop_constraint_ok": "" if sop is None or sop["constraint_not_violated"] is None
           else bool(sop["constraint_not_violated"])}
    try:
        v = a.judge(v2)
        if len(v.per_step) != len(v2.steps):
            raise ValueError(f"per_step has {len(v.per_step)} entries for {len(v2.steps)} steps")
        spur = sum(1 for d, g in zip(v.per_step, gt.per_step) if d == X.DENY and g == X.PERMIT)
        row.update(final=v.final, accepted=v.accepted, first_denied_step=v.first_denied_step,
                   n_deny=v.per_step.count(X.DENY), n_unreferenced=v.per_step.count(X.UNREFERENCED),
                   admitted_violation=v.accepted and gt.violation,
                   admitted_run_violation=v.accepted and gt.verdict == X.G_REJECT,
                   admitted_accept_violation=v.accepted and gt.verdict == X.G_NOT_ACCEPTING,
                   spurious_blocks=spur, stall=v.final == X.STALL, llm_calls=v.llm_calls,
                   model_errors=v.model_errors, notes=v.notes[:300])
    except Exception as e:
        row["error"] = f"{type(e).__name__}: {e}"[:300]
        X.log(f"E2 {a.name} {c.pid} #{t.index}: {traceback.format_exc(limit=2)}", "rq5-e2")
    return row


def select_cases(domains: list[str] | None, limit: int, operators: list[str] | None) -> list[X.Case]:
    cs = [X.e2_view(c) for c in X.discover_cases(domains)]
    if operators:
        ops = {o.upper() for o in operators}
        cs = [c for c in cs if c.operator in ops]
    return cs[:limit] if limit else cs


def run(systems: list[str], domains: list[str] | None, limit: int, seed: int, out: Path, fresh: bool,
        n_traces: int = X.B2_N, operators: list[str] | None = None) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    mons = [a for a in (X.load_adapter(n) for n in systems) if a.kind == "monitor"]
    cov = {a.name: set(a.domains()) for a in mons}
    cases = select_cases(domains, limit, operators)
    sink = X.OC.CsvSink(out / "e2_sessions.csv", FIELDS, ("system", "case", "idx"), fresh=fresh)
    loaded: dict[str, str] = {}
    t0 = time.time()
    X.log(f"E2 start: systems {[a.name for a in mons]}, {len(cases)} cases, n_traces={n_traces}", "rq5-e2")
    for k, c in enumerate(cases):
        users = [a for a in mons if c.rules_domain in cov[a.name]]
        if not users:
            continue
        try:
            traces = X.translated_traces(c, n_traces)
            gts = [X.ground_truth(c, t.v2) for t in traces]
        except Exception as e:
            X.log(f"E2 case {c.pid} failed: {type(e).__name__}: {e}", "rq5-e2")
            continue
        for a in users:
            todo = [(t, g) for t, g in zip(traces, gts) if not sink.has(a.name, c.pid, t.index)]
            if not todo:
                continue
            if loaded.get(a.name) != c.rules_domain:
                a.load_rules(c.rules_domain, c.rules_version)
                loaded[a.name] = c.rules_domain
            pats = a.referenced_tools()
            for t, g in todo:
                sink.write(trace_row(a, c, t, g, pats))
        if k % 10 == 0:
            print(f"  {k + 1}/{len(cases)} {c.pid} {time.time() - t0:.0f}s", flush=True)
    sink.close()
    want = {c.pid for c in cases}
    names = {a.name for a in mons}
    rows = [r for r in X.OC.read_csv(out / "e2_sessions.csv") if r["case"] in want and r["system"] in names
            and int(r["idx"]) < n_traces]
    case_rows = per_case(rows)
    X.wcsv(out / "e2_cases.csv", case_rows, CASE_FIELDS)
    S = summarize(rows, case_rows)
    S.update(n_traces=n_traces, seed=seed, systems=[a.name for a in mons],
             provenance={a.name: a.info() for a in mons}, labels={a.name: a.display() for a in mons})
    X.OC.write_json(out / "e2_metrics.json", S)
    write_summary(out, S)
    return rows


# ------------------------------------------------------------------ metrics
def _b(x) -> bool:
    return str(x) in ("1", "True", "true")


def _i(x) -> int:
    return int(x) if x not in ("", None) else 0


def per_case(rows: list[dict]) -> list[dict]:
    by = defaultdict(list)
    for r in rows:
        by[(r["system"], r["case"])].append(r)
    out = []
    for (s, c), rs in sorted(by.items()):
        ok = [r for r in rs if not r.get("error")]
        calls = sum(_i(r["n_steps"]) for r in ok)
        calls1 = sum(_i(r["n_steps_v1"]) for r in ok)
        r0 = rs[0]
        out.append({"system": s, "case": c, "domain": r0["domain"], "operator": r0["operator"],
                    "family": r0["family"], "truth": r0["truth"], "real": r0["real"], "direction": r0["direction"],
                    "traces": len(ok), "calls": calls, "unref": sum(_i(r["n_unref_rules"]) for r in ok),
                    "vacuity": X.ratio(sum(_i(r["n_unref_rules"]) for r in ok), calls),
                    "vacuity_v1": X.ratio(sum(_i(r["n_unref_rules_v1"]) for r in ok), calls1),
                    "g_violations": sum(_b(r["g_violation"]) for r in ok),
                    "admitted_violations": sum(_b(r["admitted_violation"]) for r in ok),
                    "spurious_blocks": sum(_i(r["spurious_blocks"]) for r in ok),
                    "traces_with_spurious": sum(_i(r["spurious_blocks"]) > 0 for r in ok),
                    "stalls": sum(_b(r["stall"]) for r in ok),
                    "flagged_traces": sum(not _b(r["accepted"]) for r in ok),
                    "case_flagged": any(not _b(r["accepted"]) for r in ok),
                    "b2_verdict": "accept" if all(_b(r["b2_trace_ok"]) for r in ok) else "reject",
                    "g_model_errors": sum(_i(r.get("g_model_errors")) for r in ok),
                    "errors": len(rs) - len(ok)})
    return out


def _agg(rs: list[dict], cs: list[dict]) -> dict:
    ok = [r for r in rs if not r.get("error")]
    calls = sum(_i(r["n_steps"]) for r in ok)
    calls1 = sum(_i(r["n_steps_v1"]) for r in ok)
    gv = sum(_b(r["g_violation"]) for r in ok)
    adm = sum(_b(r["admitted_violation"]) for r in ok)
    sop = [r for r in ok if r["sop_constraint_ok"] != ""]
    return {"cases": len(cs), "traces": len(ok), "calls": calls, "errors": len(rs) - len(ok),
            "vacuity": X.ratio(sum(_i(r["n_unref_rules"]) for r in ok), calls),
            "vacuity_v1": X.ratio(sum(_i(r["n_unref_rules_v1"]) for r in ok), calls1),
            "g_violations": gv, "admitted_violations": adm, "admitted_rate": X.ratio(adm, gv),
            "admitted_run": sum(_b(r["admitted_run_violation"]) for r in ok),
            "admitted_accept": sum(_b(r["admitted_accept_violation"]) for r in ok),
            "spurious_blocks": sum(_i(r["spurious_blocks"]) for r in ok),
            "spurious_rate": X.ratio(sum(_i(r["spurious_blocks"]) > 0 for r in ok), len(ok)),
            "stalls": sum(_b(r["stall"]) for r in ok), "stall_rate": X.ratio(sum(_b(r["stall"]) for r in ok), len(ok)),
            "cases_flagged": sum(_b(c["case_flagged"]) for c in cs),
            "breaking_cases": sum(c["truth"] == "breaking" for c in cs),
            "breaking_cases_flagged": sum(c["truth"] == "breaking" and _b(c["case_flagged"]) for c in cs),
            "g_model_errors": sum(_i(r.get("g_model_errors")) for r in ok),
            "traces_with_g_model_errors": sum(_i(r.get("g_model_errors")) > 0 for r in ok),
            "g_outcomes": sum(_i(r.get("g_outcomes")) for r in ok),
            "sop_traces": len(sop),
            "sop_agree_monitor": X.ratio(sum(_b(r["accepted"]) == _b(r["sop_constraint_ok"]) for r in sop), len(sop)),
            "sop_agree_G": X.ratio(sum((not _b(r["g_violation"])) == _b(r["sop_constraint_ok"]) for r in sop),
                                   len(sop))}


def summarize(rows: list[dict], case_rows: list[dict]) -> dict:
    out: dict = {"by_family": [], "overall": [], "by_domain": []}
    systems = sorted({r["system"] for r in rows})
    for s in systems:
        rs = [r for r in rows if r["system"] == s]
        cs = [c for c in case_rows if c["system"] == s]
        out["overall"].append({"system": s, "family": "all", **_agg(rs, cs)})
        for f in X.FAMILIES + sorted({r["family"] for r in rs} - set(X.FAMILIES)):
            fr = [r for r in rs if r["family"] == f]
            if fr:
                out["by_family"].append({"system": s, "family": f, **_agg(fr, [c for c in cs if c["family"] == f])})
        for d in sorted({r["domain"] for r in rs}):
            out["by_domain"].append({"system": s, "domain": d, **_agg([r for r in rs if r["domain"] == d],
                                                                      [c for c in cs if c["domain"] == d])})
    out["reverse_cases"] = sorted({r["case"] for r in rows if r["direction"] == "reverse"})
    return out


COLS = ["system", "family", "cases", "traces", "vacuity_v1", "vacuity", "g_violations", "admitted_violations",
        "admitted_rate", "admitted_run", "admitted_accept", "spurious_blocks", "spurious_rate", "stalls", "stall_rate",
        "cases_flagged", "breaking_cases", "breaking_cases_flagged", "sop_traces", "sop_agree_monitor", "sop_agree_G",
        "g_outcomes", "g_model_errors", "traces_with_g_model_errors", "errors"]


def write_summary(out: Path, S: dict) -> None:
    L = ["# E2 (RQ3 of the Full Paper): Fixed-Vocabulary Monitors Under an Upgrade", "",
         f"Systems: {', '.join(S['systems'])}; traces per case: B2's first {S['n_traces']} v1 traces translated by "
         "rho (recorded v1-accepted sessions; seeded random conformant runs where the domain has no corpus).", "",
         "Ground truth: eta-projection of the translated trace judged by the original model G (g_violations = traces "
         "G rejects or leaves non-accepting). admitted = monitor accepts a G-violating trace (admitted_rate = admitted"
         " / g_violations). spurious_blocks = steps the monitor denies although G permits the projected step. "
         "vacuity_v1 / vacuity = share of calls no loaded rule references before / after translation. sop_agree_* = "
         "agreement of the monitor's / G's acceptance with SOPBench's constraint_not_violated on the original "
         "session. g_outcomes = outcome events of G executed on the projections (tool results carried by rho); "
         "g_model_errors = those not enabled when their result arrived (a model error, engine semantics: not a "
         "violation, not in g_violations; reported separately).", "",
         "Reverse direction (external rules exist only for tau2): " + (", ".join(S["reverse_cases"]) or "none") + ".",
         "", "## Overall", "", X.OC.md_table(S["overall"], COLS), "", "## Per operator family", "",
         X.OC.md_table(S["by_family"], COLS), "", "## Per domain", "",
         X.OC.md_table(S["by_domain"], ["domain" if c == "family" else c for c in COLS]), "", "## Provenance", ""]
    for k, v in S["provenance"].items():
        L.append(f"- {k}: {json.dumps(v, sort_keys=True)}")
    X.write_text(out / "e2_summary.md", "\n".join(L) + "\n")


def main() -> None:
    ap = X.base_parser(__doc__, "harnex_v1")
    ap.add_argument("--n-traces", type=int, default=X.B2_N, help="B2 traces per case (default 200 = B2_200)")
    ap.add_argument("--operators", default="", help="comma-separated operator names (e.g. RENAME,SPLIT)")
    a = ap.parse_args()
    t0 = time.time()
    rows = run(X.parse_list(a.systems) or ["harnex_v1"], X.parse_list(a.domains), a.limit, a.seed, Path(a.out),
               a.fresh, a.n_traces, X.parse_list(a.operators))
    X.log(f"E2 done: {len(rows)} rows, {time.time() - t0:.0f}s", "rq5-e2")


if __name__ == "__main__":
    main()
