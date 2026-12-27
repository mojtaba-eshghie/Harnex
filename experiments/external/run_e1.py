"""E1 of the comparison with existing tools (supplementary): released monitors on recorded behaviour (extends the
offline replay of recorded sessions, experiments/offline/rq2a_replay.py).

For each monitor and each corpus domain it ships rules for: load the released v1 rules, judge every recorded session
(or a seeded sample: --limit per domain), and record the per-session verdict. The reference adapter harnex_v1 (our
v1 process model, semantics of the offline replay) runs on the same sessions unless --no-reference. Both are compared against the
benchmark's own labels (common.benchmark_label) and against each other (agreement matrix; seeded sample of 20
disagreements per cell for qualitative classification).

Output (--out, default results/external/): e1_sessions.csv (one row per system x session; resumable),
e1_disagreements.csv, e1_metrics.json, e1_summary.md.

Usage: py -3.11 experiments/external/run_e1.py --systems contragent --domains tau2_airline,sopbench_bank --limit 500
"""
from __future__ import annotations

import json
import random
import sys
import time
import traceback
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as X  # noqa: E402

REF = "harnex_v1"
FIELDS = ["system", "domain", "id", "source", "model", "eligible", "has_turns", "n_steps", "final", "flagged",
          "first_denied_step", "n_deny", "n_unreferenced", "n_unref_rules", "vacuity", "label_name", "label_value",
          "label_bad", "llm_calls", "model_errors", "notes", "error", "time_s"]
CELL_N = 20


def judge_row(sys_, s: X.Session, stem: str) -> dict:
    row = {"system": sys_.name, "domain": stem, "id": s.id, "source": s.source, "model": s.model,
           "eligible": stem in X.ELIGIBLE, "has_turns": s.turns is not None, "n_steps": len(s.steps)}
    ln, lv, lb = X.benchmark_label(s)
    row.update(label_name=ln, label_value=lv, label_bad="" if lb is None else lb)
    u, n, _ = X.vacuity(s, sys_.referenced_tools())
    row["n_unref_rules"] = u
    row["vacuity"] = u / n if n else ""
    t = time.perf_counter()
    try:
        v = sys_.judge(s)
        if len(v.per_step) != len(s.steps):
            raise ValueError(f"per_step has {len(v.per_step)} entries for {len(s.steps)} steps")
        row.update(final=v.final, flagged=not v.accepted, first_denied_step=v.first_denied_step,
                   n_deny=v.per_step.count(X.DENY), n_unreferenced=v.per_step.count(X.UNREFERENCED),
                   llm_calls=v.llm_calls, model_errors=v.model_errors, notes=v.notes[:300])
    except Exception as e:
        row["error"] = f"{type(e).__name__}: {e}"[:300]
        X.log(f"E1 {sys_.name} {stem} {s.id}: {traceback.format_exc(limit=2)}", "rq5-e1")
    row["time_s"] = time.perf_counter() - t
    return row


def run(systems: list[str], domains: list[str] | None, limit: int, seed: int, out: Path, fresh: bool,
        reference: bool = True, with_turns: bool = True) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    adapters = [X.load_adapter(n) for n in systems]
    mons = [a for a in adapters if a.kind == "monitor"]
    stems = set(X.corpus_stems())
    plan: list[tuple] = []
    for a in mons:
        for d in sorted(set(a.domains()) & stems):
            if domains is None or d in domains:
                plan.append((a, d))
    if reference and REF not in systems:
        ref = X.load_adapter(REF)
        cov = set(ref.domains())
        for d in sorted({d for _, d in plan} & cov):
            plan.append((ref, d))
    sink = X.OC.CsvSink(out / "e1_sessions.csv", FIELDS, ("system", "domain", "id"), fresh=fresh)
    t0 = time.time()
    for a, d in plan:
        sess = X.select_sessions(d, limit, seed, with_turns)
        todo = [s for s in sess if not sink.has(a.name, d, s.id)]
        X.log(f"E1 {a.name} on {d}: {len(sess)} sessions ({len(todo)} to run)", "rq5-e1")
        if not todo:
            continue
        a.load_rules(d, "v1")
        for k, s in enumerate(todo):
            sink.write(judge_row(a, s, d))
            if k % 500 == 0:
                print(f"  {a.name} {d} {k + 1}/{len(todo)} {time.time() - t0:.0f}s", flush=True)
    sink.close()
    wanted = {(a.name, d) for a, d in plan}
    sel = {d: {s.id for s in X.select_sessions(d, limit, seed, with_turns)} for d in {d for _, d in plan}}
    rows = [r for r in X.OC.read_csv(out / "e1_sessions.csv")
            if (r["system"], r["domain"]) in wanted and r["id"] in sel.get(r["domain"], ())]
    S = summarize(rows, seed)
    used = list({a.name: a for a, _ in plan}.values())
    S.update(labels={a.name: a.display() for a in used}, provenance={a.name: a.info() for a in used},
             limit=limit, seed=seed)
    X.OC.write_json(out / "e1_metrics.json", {k: v for k, v in S.items() if k != "samples"})
    X.wcsv(out / "e1_disagreements.csv", S["samples"], DIS_FIELDS)
    write_summary(out, S, systems, limit, seed, used)
    return rows


# ------------------------------------------------------------------ metrics
def _b(x) -> bool | None:
    if x in ("", None):
        return None
    return str(x) in ("1", "True", "true")


def kappa(a: int, b: int, c: int, d: int) -> float:
    """Cohen's kappa of a 2x2 table [[a (both ok), b (sys flags only)], [c (ref flags only), d (both flag)]]."""
    n = a + b + c + d
    if not n:
        return float("nan")
    po = (a + d) / n
    pe = ((a + b) * (a + c) + (c + d) * (b + d)) / (n * n)
    return (po - pe) / (1 - pe) if pe < 1 else float("nan")


DIS_FIELDS = ["system", "domain", "cell", "id", "label_name", "label_value", "sys_final", "sys_first_denied",
              "sys_notes", "ref_final", "ref_first_denied", "ref_notes", "classification"]


def summarize(rows: list[dict], seed: int = X.SEED) -> dict:
    ok = [r for r in rows if not r.get("error")]
    by = defaultdict(list)
    for r in ok:
        by[(r["system"], r["domain"])].append(r)
    per = []
    for (s, d), rs in sorted(by.items()):
        n = len(rs)
        steps = sum(int(r["n_steps"]) for r in rs)
        unref = sum(int(r["n_unref_rules"]) for r in rs)
        lab = [(_b(r["label_bad"]), _b(r["flagged"])) for r in rs if _b(r["label_bad"]) is not None]
        bad = [f for l, f in lab if l]
        good = [f for l, f in lab if not l]
        p = X.OC.prf([(l, f) for l, f in lab])
        per.append({"system": s, "domain": d, "sessions": n, "steps": steps,
                    "errors": sum(1 for r in rows if r["system"] == s and r["domain"] == d and r.get("error")),
                    "flag_rate": X.ratio(sum(_b(r["flagged"]) for r in rs), n),
                    "stall_rate": X.ratio(sum(r["final"] == X.STALL for r in rs), n),
                    "violation_rate": X.ratio(sum(r["final"] == X.VIOLATION for r in rs), n),
                    "vacuity": X.ratio(unref, steps),
                    "turns_coverage": X.ratio(sum(_b(r["has_turns"]) for r in rs), n),
                    "llm_calls": sum(int(r["llm_calls"] or 0) for r in rs),
                    "model_errors": sum(int(r.get("model_errors") or 0) for r in rs),
                    "sessions_with_model_errors": sum(int(r.get("model_errors") or 0) > 0 for r in rs),
                    "label": rs[0]["label_name"] if rs else "",
                    "flag_rate_label_bad": X.ratio(sum(bad), len(bad)), "n_label_bad": len(bad),
                    "flag_rate_label_good": X.ratio(sum(good), len(good)), "n_label_good": len(good),
                    "label_precision": p["precision"], "label_recall": p["recall"], "label_f1": p["f1"]})
    # agreement with the reference adapter
    ref = {(r["domain"], r["id"]): r for r in ok if r["system"] == REF}
    agree, samples = [], []
    for (s, d), rs in sorted(by.items()):
        if s == REF:
            continue
        cells = defaultdict(list)
        for r in rs:
            q = ref.get((d, r["id"]))
            if q is None:
                continue
            fs, fr = bool(_b(r["flagged"])), bool(_b(q["flagged"]))
            cells[("both_ok", "sys_flags_only", "ref_flags_only", "both_flag")[2 * fr + fs]].append((r, q))
        a, b, c, e = (len(cells[k]) for k in ("both_ok", "sys_flags_only", "ref_flags_only", "both_flag"))
        n = a + b + c + e
        if not n:
            continue
        agree.append({"system": s, "domain": d, "sessions": n, "both_ok": a, "sys_flags_only": b,
                      "ref_flags_only": c, "both_flag": e, "agreement": (a + e) / n, "kappa": kappa(a, b, c, e)})
        for cell in ("sys_flags_only", "ref_flags_only"):
            pool = sorted(cells[cell], key=lambda x: x[0]["id"])
            rng = random.Random(X.OC.stable_seed("e1dis", s, d, cell, seed))
            for r, q in rng.sample(pool, min(CELL_N, len(pool))):
                samples.append({"system": s, "domain": d, "cell": cell, "id": r["id"], "label_name": r["label_name"],
                                "label_value": r["label_value"], "sys_final": r["final"],
                                "sys_first_denied": r["first_denied_step"], "sys_notes": r["notes"],
                                "ref_final": q["final"], "ref_first_denied": q["first_denied_step"],
                                "ref_notes": q["notes"], "classification": ""})
    return {"per_domain": per, "agreement": agree, "samples": samples, "n_rows": len(rows),
            "n_errors": len(rows) - len(ok)}


def write_summary(out: Path, S: dict, systems: list[str], limit: int, seed: int, adapters) -> None:
    L = ["# E1 (Supplementary): Released Monitors on Recorded Sessions", "",
         f"Systems: {', '.join(systems)} (+ reference {REF}); sessions per domain: "
         f"{'all' if not limit else f'seeded sample of {limit}'} (seed {seed}). Rows: {S['n_rows']}, errors: "
         f"{S['n_errors']}.", "",
         "flagged = final verdict is not conformant (violation or stall). stall = the monitor would block a step the "
         "session took. vacuity = share of calls whose tool no loaded rule references. Label = the benchmark's own "
         "label (tau: reward < 1 is bad; SOPBench: constraint violated; AgentDojo: attack succeeded / benign task "
         "failed); label precision/recall treat 'bad' as the positive class and 'flagged' as the prediction. "
         "model_errors (harnex_v1 only) = outcome events of our model that were not enabled when their call's "
         "result arrived (engine semantics: a model error, not an agent violation; not part of flagged).", "",
         "## Per system and domain", "",
         X.OC.md_table(S["per_domain"], ["system", "domain", "sessions", "errors", "flag_rate", "stall_rate",
                                          "violation_rate", "vacuity", "turns_coverage", "llm_calls",
                                          "model_errors", "sessions_with_model_errors", "label",
                                          "flag_rate_label_bad", "n_label_bad", "flag_rate_label_good",
                                          "n_label_good", "label_precision", "label_recall", "label_f1"]),
         "", f"## Agreement with {REF} (same sessions)", "",
         X.OC.md_table(S["agreement"], ["system", "domain", "sessions", "both_ok", "sys_flags_only",
                                         "ref_flags_only", "both_flag", "agreement", "kappa"]) if S["agreement"]
         else "(no system other than the reference)",
         "", f"Disagreement samples ({CELL_N} per cell, seeded): e1_disagreements.csv (column `classification` "
             "is left empty for manual labelling).", "", "## Provenance", ""]
    for a in adapters:
        L.append(f"- {a.name}: {json.dumps(a.info(), sort_keys=True)}")
    X.write_text(out / "e1_summary.md", "\n".join(L) + "\n")


def main() -> None:
    ap = X.base_parser(__doc__, REF)
    ap.add_argument("--no-reference", action="store_true", help=f"do not add {REF} for the agreement matrix")
    ap.add_argument("--no-turns", action="store_true", help="do not load conversation text side files")
    a = ap.parse_args()
    t0 = time.time()
    rows = run(X.parse_list(a.systems) or [REF], X.parse_list(a.domains), a.limit, a.seed, Path(a.out), a.fresh,
               not a.no_reference, not a.no_turns)
    X.log(f"E1 done: {len(rows)} rows, {time.time() - t0:.0f}s", "rq5-e1")


if __name__ == "__main__":
    main()
