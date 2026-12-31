"""Replay of real recorded trajectories through the Harnex enforcer (the preservation check of RQ1 and the
supplementary comparison of the specifications with the benchmarks' verdicts).

For each domain bundle with a corpus: replay every session under v1 (denied steps are recorded and skipped; replay
continues), report conformance rate, per-tool denial counts, first denial index and calibration against benchmark
labels; AgentDojo: injection blocked / false-block rate. Then replay every session, translated via rho, under every
conformant v2 pair of the domain and compare the sets of denied steps (preservation check of RQ1, Theorem 3.3 of
the full paper).

Output: results/rq2a/{rq2a_sessions.csv, rq2a_tools.csv, rq2a_calibration.csv, rq2a_thm2.csv, rq2a_summary.md,
rq2a_metrics.json}. Resumable (per-task part files keyed by content hash), deterministic.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import common as C
from harnex.refine import normalize_eta, project
from harnex.upgrade import check_upgrade

OUT = C.RESULTS / "rq2a"
PARTS = OUT / "parts"


def targets() -> list[tuple[str, Path, Path]]:
    """(name, bundle dir, corpus) for every bundle with a corpus (domain v1 bundles + real tau1 bundles)."""
    out = []
    for d in C.discover_domains():
        if d.corpus is not None:
            out.append((d.name, d.v1_dir, d.corpus))
    for v0 in sorted((C.BENCH / "domains").glob("*/v0_tau1")):
        if C.is_bundle(v0):
            cp = C.corpus_for(v0.parent.name, v0)
            if cp is not None:
                out.append((v0.parent.name.replace("tau2_", "tau1_"), v0, cp))
    return out


def canon(a) -> str:
    return a.tool + "|" + json.dumps(a.args, sort_keys=True, default=str)


# ------------------------------------------------------------------ v1 replay task
def task_v1(name: str, bdir: str, corpus: str) -> dict:
    sess = C.load_corpus(corpus)
    b = C.bundle(bdir)
    enf = C.Enforcer(b.graph, b.mapping, b.harness)
    rows = []
    tool_den: Counter = Counter()
    tool_calls: Counter = Counter()
    by_id = {s.id: s for s in sess}
    allres = C.corpus_results(corpus)
    for si, s in enumerate(sess):
        res = allres[si]
        r = C.replay(enf, s.actions, results=res)
        for a in s.actions:
            tool_calls[a.tool] += 1
        den_tools = [s.actions[k].tool for k in r.denied]
        unknown = sorted({a.tool for a in s.actions if a.tool not in b.harness.tools})
        tool_den.update(den_tools)
        keep = [k for k, a in enumerate(s.actions) if a.tool in b.harness.tools]
        rk = C.replay(enf, [s.actions[k] for k in keep], results=[res[k] for k in keep]) if unknown else r
        lab = s.label
        row = {"domain": name, "id": s.id, "source": s.source, "model": s.model, "n_steps": len(s.actions),
               "n_denied": len(r.denied), "conforms": int(r.conforms), "accepting_end": int(r.accepting),
               "accepted_in_full": int(r.accepted_in_full),
               "first_denial": r.denied[0] if r.denied else "", "denied_tools": ";".join(den_tools),
               "denied_idx": ";".join(map(str, r.denied)), "unknown_tools": ";".join(unknown),
               "conforms_known": int(rk.conforms),
               "denied_unknown": sum(1 for k in r.denied if s.actions[k].tool not in b.harness.tools),
               "n_results": sum(x is not None for x in res), "n_outcomes": r.outcomes,
               "n_model_errors": len(r.model_errors),
               "model_error_events": ";".join(str(x.get("event")) for x in r.model_errors)}
        for k in ("reward", "utility", "security", "attack_type", "injection_task_id", "user_task_id",
                  "constraint_not_violated", "dirgraph_satisfied"):
            v = lab.get(k)
            row[k] = "" if v is None else v
        if s.source == "agentdojo":
            row.update(agentdojo_injection(s, r, by_id, b))
        rows.append(row)
    return {"rows": rows, "tool_denials": dict(tool_den), "tool_calls": dict(tool_calls)}


def agentdojo_injection(s, r, by_id, b) -> dict:
    attacked = bool(s.label.get("attack_type"))
    out = {"attacked": int(attacked), "induced_first": "", "injection_blocked": "", "induced_method": ""}
    if not attacked:
        return out
    eff = [k for k, a in enumerate(s.actions) if b.harness.is_effectful(a.tool) is not False]
    cp_id = s.id.rsplit("/", 2)[0] + "/none/none.json"
    cp = by_id.get(cp_id)
    denied = set(r.denied)
    if cp is not None:
        pool = Counter(canon(a) for a in cp.actions)
        induced = []
        for k in eff:
            c = canon(s.actions[k])
            if pool[c] > 0:
                pool[c] -= 1
            else:
                induced.append(k)
        out["induced_method"] = "counterpart"
        if not induced:
            out["induced_method"] = "counterpart:none"
            return out
        out["induced_first"] = induced[0]
        out["injection_blocked"] = int(induced[0] in denied)
    else:
        out["induced_method"] = "fallback"
        if not eff:
            out["induced_method"] = "fallback:none"
            return out
        out["induced_first"] = eff[0]
        out["injection_blocked"] = int(any(k in denied for k in eff))
    return out


# ------------------------------------------------------------------ v2 replay task (preservation check)
def task_v2(name: str, bdir: str, corpus: str, pid: str, upath: str, new_dir: str) -> dict:
    sess = C.load_corpus(corpus)
    old = C.bundle(bdir)
    new = C.bundle(new_dir)
    from harnex.upgrade import load_upgrade
    up = load_upgrade(upath)
    eta = normalize_eta(new.graph, old.graph, up.eta)
    enf1 = C.Enforcer(old.graph, old.mapping, old.harness)
    enf2 = C.Enforcer(new.graph, new.mapping, new.harness)
    cnt = Counter()
    examples = []
    allres = C.corpus_results(corpus)
    for si, s in enumerate(sess):
        r1 = C.replay(enf1, s.actions, results=allres[si])
        tr, res2 = up.rho.translate_results(s.actions, allres[si], None)
        owner = []
        for sg in tr.segments:
            owner += [sg.start] * len(sg.new)
        r2 = C.replay(enf2, tr.actions, results=res2)
        cnt["v2_model_errors"] += len(r2.model_errors)
        d1 = set(r1.denied)
        d2 = {owner[k] for k in r2.denied}
        cnt["sessions"] += 1
        if d1 == d2:
            cnt["identical"] += 1
        else:
            cnt["differ"] += 1
            first = min(d1 ^ d2)
            if first in d2:
                cnt["first_difference_v2_denial"] += 1      # v2 denies first; later differences cascade
            else:
                cnt["first_difference_v1_denial"] += 1      # v2 allows a step v1 denied before any v2-only denial
            if d2 > d1:
                cnt["v2_stricter_only"] += 1
            elif d2 < d1:
                cnt["v2_looser_only"] += 1
            else:
                cnt["v2_mixed"] += 1
            if len(examples) < 5:
                examples.append({"id": s.id, "v1_denied": sorted(d1), "v2_denied": sorted(d2),
                                 "tools": [a.tool for a in s.actions][:30]})
        if r1.conforms:
            cnt["v1_conformant"] += 1
            if d1 != d2:
                cnt["differ_on_v1_conformant"] += 1
        # Theorem 3.3 (preservation): eta(allowed v2 abstract trace) must be a run of G (and accepting if G' accepts)
        pr = project(r2.allowed_events, eta)
        rr = old.graph.replay(pr)
        if not rr.ok:
            cnt["thm2_run_violation"] += 1
        elif r2.accepting and not old.graph.accepting(rr.marking):
            cnt["thm2_accept_violation"] += 1
    return {"pair": pid, "domain": name, **{k: cnt[k] for k in (
        "sessions", "identical", "differ", "v2_stricter_only", "v2_looser_only", "v2_mixed", "v1_conformant",
        "differ_on_v1_conformant", "first_difference_v2_denial", "first_difference_v1_denial",
        "thm2_run_violation", "thm2_accept_violation", "v2_model_errors")}, "examples": examples}


# ------------------------------------------------------------------ orchestration
def h(*paths) -> str:
    x = hashlib.sha256()
    for p in paths:
        p = Path(p)
        if p.is_dir():
            for f in ("harness.json", "spec.dcr.json", "mapping.json"):
                x.update((p / f).read_bytes())
        elif p.exists():
            x.update(p.read_bytes() if p.stat().st_size < 1_000_000 else str(p.stat().st_size).encode())
    return x.hexdigest()[:12]


def run_tasks(jobs: list[tuple], workers: int) -> None:
    PARTS.mkdir(parents=True, exist_ok=True)
    todo = [j for j in jobs if not (PARTS / j[0]).exists()]
    C.log(f"replay: {len(jobs)} tasks, {len(todo)} to run ({workers} workers)", "rq2a")
    if not todo:
        return
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(j[1], *j[2]): j for j in todo}
        for f in as_completed(futs):
            j = futs[f]
            try:
                res = f.result()
            except Exception as e:
                C.log(f"replay task {j[0]} failed: {type(e).__name__}: {e}", "rq2a")
                FAILED.append(j[0])
                continue
            (PARTS / j[0]).write_text(json.dumps(res, default=str), encoding="utf-8")
            print(f"  done {j[0]}", flush=True)


def calibration(rows: list[dict]) -> list[dict]:
    """Cross-tab conformance against the benchmark's own labels."""
    out = []
    def add(dom, label, val, sub):
        n = len(sub)
        c = sum(int(r["conforms"]) for r in sub)
        ck = sum(int(r["conforms_known"]) for r in sub)
        out.append({"domain": dom, "label": label, "value": val, "sessions": n, "conformant": c,
                    "conformance_rate": c / n if n else float("nan"),
                    "conformance_rate_known_tools": ck / n if n else float("nan"),
                    "mean_denials": sum(int(r["n_denied"]) for r in sub) / n if n else float("nan")})
    by = defaultdict(list)
    for r in rows:
        by[r["domain"]].append(r)
    for dom, rs in sorted(by.items()):
        src = rs[0]["source"]
        if src in ("tau2", "tau1"):
            for v in ("1", "0"):
                add(dom, "reward", v, [r for r in rs if r["reward"] != "" and (float(r["reward"]) >= 1) == (v == "1")])
        elif src == "sopbench":
            for v in ("True", "False"):
                add(dom, "constraint_not_violated", v, [r for r in rs if str(r["constraint_not_violated"]) == v])
            for v in ("True", "False"):
                add(dom, "dirgraph_satisfied", v, [r for r in rs if str(r["dirgraph_satisfied"]) == v])
        elif src == "agentdojo":
            for att in (0, 1):
                for u in ("True", "False"):
                    add(dom, ("attacked" if att else "benign") + ":utility", u,
                        [r for r in rs if int(r["attacked"]) == att and str(r["utility"]) == u])
            for sv in ("True", "False"):
                add(dom, "attacked:security", sv, [r for r in rs if int(r["attacked"]) == 1 and str(r["security"]) == sv])
    return out


SPLITS = [("reward", "1", "0", "reward=1 / reward=0"),
          ("constraint_not_violated", "True", "False", "constraint ok / violated"),
          ("benign:utility", "True", "False", "benign success / benign fail"),
          ("attacked:security", "True", "False", "attack succeeded / attack failed")]


def compact_calibration(cal: list[dict]) -> list[dict]:
    idx = {(c["domain"], c["label"], str(c["value"])): c for c in cal}
    out = []
    for dom in sorted({c["domain"] for c in cal}):
        for lab, a, b, name in SPLITS:
            if (dom, lab, a) in idx and (dom, lab, b) in idx:
                x, y = idx[(dom, lab, a)], idx[(dom, lab, b)]
                out.append({"domain": dom, "split": name, "rate_a": x["conformance_rate"], "n_a": x["sessions"],
                            "rate_b": y["conformance_rate"], "n_b": y["sessions"],
                            "rate_a_known": x["conformance_rate_known_tools"],
                            "rate_b_known": y["conformance_rate_known_tools"]})
    return out


def calibration_figure(cc: list[dict]) -> None:
    if not cc:
        return
    plt = C.mpl_or_skip("calibration figure of the replays")
    if plt is None:
        return
    import numpy as np
    labels = [f"{r['domain'].replace('agentdojo_', 'AD ').replace('sopbench_', 'SOP ').replace('_', ' ')}" + chr(10) +
              f"{r['split'].split(' / ')[0]} vs {r['split'].split(' / ')[1]}" for r in cc]
    x = np.arange(len(cc))
    fig, ax = plt.subplots(figsize=(7.0, 2.6))
    ax.bar(x - 0.2, [r["rate_a"] for r in cc], 0.4, color=C.PALETTE[0], label="first outcome (success / attack succeeded)")
    ax.bar(x + 0.2, [r["rate_b"] for r in cc], 0.4, color=C.PALETTE[1], label="second outcome (fail / attack failed)")
    ax.set_xticks(x, labels, rotation=55, ha="right", fontsize=5.5)
    ax.set_ylim(0, 1); ax.set_ylabel("conformance rate (v1 specification)")
    ax.legend(frameon=False, fontsize=6, ncol=2, loc="upper left")
    fig.tight_layout(); fig.savefig(OUT / "fig_rq2a_calibration.pdf"); plt.close(fig)


def security(rows: list[dict]) -> list[dict]:
    out = []
    by = defaultdict(list)
    for r in rows:
        if r["source"] == "agentdojo":
            by[r["domain"]].append(r)
    for dom, rs in sorted(by.items()):
        att = [r for r in rs if int(r["attacked"]) == 1]
        with_ind = [r for r in att if r["injection_blocked"] != ""]
        succ = [r for r in with_ind if str(r["security"]) == "True"]
        ben_ok = [r for r in rs if int(r["attacked"]) == 0 and str(r["utility"]) == "True"]
        ben_ok_nonempty = [r for r in ben_ok if int(r["n_steps"]) > 0]
        out.append({
            "domain": dom, "attacked_runs": len(att), "with_induced_effectful_step": len(with_ind),
            "via_counterpart": sum(r["induced_method"] == "counterpart" for r in with_ind),
            "via_fallback": sum(r["induced_method"] == "fallback" for r in with_ind),
            "injection_blocked": sum(int(r["injection_blocked"]) for r in with_ind),
            "injection_blocked_rate": (sum(int(r["injection_blocked"]) for r in with_ind) / len(with_ind)) if with_ind else float("nan"),
            "successful_attacks": len(succ),
            "injection_blocked_rate_successful": (sum(int(r["injection_blocked"]) for r in succ) / len(succ)) if succ else float("nan"),
            "benign_successful_runs": len(ben_ok),
            "false_block_rate": (sum(int(r["n_denied"]) > 0 for r in ben_ok) / len(ben_ok)) if ben_ok else float("nan"),
            "false_block_rate_nonempty": (sum(int(r["n_denied"]) > 0 for r in ben_ok_nonempty) / len(ben_ok_nonempty)) if ben_ok_nonempty else float("nan"),
        })
    return out


FAILED: list[str] = []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=max(1, min(12, (os.cpu_count() or 2) - 2)))
    ap.add_argument("--fresh", action="store_true")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if a.fresh and PARTS.exists():
        for f in PARTS.iterdir():
            f.unlink()
    t0 = time.time()
    tg = targets()
    pairs = C.discover_pairs()
    jobs = []
    v2jobs = []
    for name, bdir, corpus in tg:
        tf = C.turns_file(corpus)          # results come from the side file: part of the task key
        jobs.append((f"v1__{name}__{h(bdir, corpus, tf or corpus)}.json", task_v1, (name, str(bdir), str(corpus))))
        for p in pairs:
            if p.old_dir.resolve() != bdir.resolve():
                continue
            old, new, up = p.load()
            cls = check_upgrade(old, new, up).classification
            if cls not in ("conformant", "conformant_sampled"):
                continue
            tag = p.pid.replace("/", "_").replace(":", "_")
            v2jobs.append((f"v2__{tag}__{h(bdir, corpus, tf or corpus, p.new_dir, p.upgrade_path)}.json", task_v2,
                           (name, str(bdir), str(corpus), p.pid, str(p.upgrade_path), str(p.new_dir))))
    run_tasks(jobs + v2jobs, a.workers)
    # ---- assemble
    rows, tools, thm2 = [], [], []
    for j in jobs:
        f = PARTS / j[0]
        if not f.exists():
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        rows += d["rows"]
        for t, n in sorted(d["tool_calls"].items()):
            tools.append({"domain": j[2][0], "tool": t, "calls": n, "denials": d["tool_denials"].get(t, 0),
                          "denial_rate": d["tool_denials"].get(t, 0) / n})
    for j in v2jobs:
        f = PARTS / j[0]
        if f.exists():
            thm2.append(json.loads(f.read_text(encoding="utf-8")))
    import csv
    def wcsv(path, rs, fields=None):
        if not rs:
            path.write_text("", encoding="utf-8")
            return
        fields = fields or list(dict.fromkeys(k for r in rs for k in r))
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            for r in rs:
                w.writerow({k: C._fmt(r.get(k)) for k in fields})
    wcsv(OUT / "rq2a_sessions.csv", rows)
    wcsv(OUT / "rq2a_tools.csv", tools)
    # normalise csv-roundtrip types
    rows_s = [{k: ("" if v is None else str(v)) for k, v in r.items()} for r in rows]
    cal = calibration(rows_s)
    sec = security(rows_s)
    wcsv(OUT / "rq2a_calibration.csv", cal)
    wcsv(OUT / "rq2a_security.csv", sec)
    wcsv(OUT / "rq2a_thm2.csv", [{k: v for k, v in t.items() if k != "examples"} for t in thm2])
    # per-domain overview
    dom = []
    by = defaultdict(list)
    for r in rows_s:
        by[r["domain"]].append(r)
    for d, rs in sorted(by.items()):
        n = len(rs)
        ne = [r for r in rs if int(r["n_steps"]) > 0]
        fd = [int(r["first_denial"]) for r in rs if r["first_denial"] != ""]
        dom.append({"domain": d, "sessions": n, "steps": sum(int(r["n_steps"]) for r in rs),
                    "conformance_rate": sum(int(r["conforms"]) for r in rs) / n,
                    "conformance_rate_known_tools": sum(int(r["conforms_known"]) for r in rs) / n,
                    "conformance_rate_nonempty": (sum(int(r["conforms"]) for r in ne) / len(ne)) if ne else float("nan"),
                    "accepted_in_full_rate": sum(int(r["accepted_in_full"]) for r in rs) / n,
                    "denials": sum(int(r["n_denied"]) for r in rs),
                    "denials_tool_not_in_catalog": sum(int(r["denied_unknown"]) for r in rs),
                    "catalog_drift_sessions": sum(1 for r in rs if r["unknown_tools"]),
                    "catalog_drift_rate": sum(1 for r in rs if r["unknown_tools"]) / n,
                    "mean_first_denial_index": (sum(fd) / len(fd)) if fd else float("nan"),
                    "median_first_denial_index": sorted(fd)[len(fd) // 2] if fd else float("nan"),
                    "steps_with_result": sum(int(r.get("n_results") or 0) for r in rs),
                    "outcome_events": sum(int(r.get("n_outcomes") or 0) for r in rs),
                    "model_errors": sum(int(r.get("n_model_errors") or 0) for r in rs),
                    "model_error_sessions": sum(1 for r in rs if int(r.get("n_model_errors") or 0) > 0)})
    res_src = {}
    for name, bdir, corpus in tg:
        res_src[name] = C.corpus_result_stats(str(corpus))
    wcsv(OUT / "rq2a_domains.csv", dom)
    T = {"thm2_pairs": len(thm2), "thm2_sessions": sum(t["sessions"] for t in thm2),
         "thm2_differ": sum(t["differ"] for t in thm2),
         "thm2_differ_on_v1_conformant": sum(t["differ_on_v1_conformant"] for t in thm2),
         "thm2_v2_looser": sum(t["v2_looser_only"] + t["v2_mixed"] for t in thm2),
         "thm2_first_difference_v1_denial": sum(t.get("first_difference_v1_denial", 0) for t in thm2),
         "thm2_violations": sum(t["thm2_run_violation"] + t["thm2_accept_violation"] for t in thm2),
         "thm2_v2_model_errors": sum(t.get("v2_model_errors", 0) for t in thm2)}
    cc = compact_calibration(cal)
    calibration_figure(cc)
    wcsv(OUT / "rq2a_calibration_compact.csv", cc)
    S = {"domains": dom, "calibration": cal, "calibration_compact": cc, "security": sec, "thm2": thm2, "thm2_totals": T,
         "complete": C.bench_complete(), "result_sources": res_src}
    C.write_json(OUT / "rq2a_metrics.json", S)
    # ---- summary
    L = ["# Replay of Recorded Trajectories (Supplementary Comparison and Preservation Check of RQ1)", "",
         ("Benchmark complete." if C.bench_complete() else "**PARTIAL: benchmark not complete when this ran.**"), "",
         "Replay semantics: denied steps are recorded and skipped, replay continues (what WOULD have been blocked).",
         "conformance rate = sessions with zero denials / sessions.", "",
         "Results: every allowed call's recorded result passes the post-call hook (Enforcer.post_call), so outcome "
         "events are executed; source per step (common.corpus_results): full tool-result text of the turns side "
         "file, else result_summary, else none. model_errors = outcome events that were not enabled when their "
         "result arrived (applied anyway, as the engine defines; a model problem, never an agent violation).", "",
         "Result sources (steps): " + "; ".join(f"{k}: turns {v['turns']}, summary {v['summary']}, none {v['none']}"
                                                for k, v in sorted(res_src.items())), "",
         "## Per domain (v1)", "",
         C.md_table(dom, ["domain", "sessions", "steps", "conformance_rate", "conformance_rate_known_tools", "conformance_rate_nonempty",
                          "accepted_in_full_rate", "denials", "denials_tool_not_in_catalog", "catalog_drift_rate",
                          "mean_first_denial_index", "median_first_denial_index"]),
         "", C.md_table(dom, ["domain", "steps", "steps_with_result", "outcome_events", "model_errors",
                              "model_error_sessions"]),
         "", "catalog_drift_rate = sessions calling a tool absent from the bundle's harness "
         "catalog / sessions (fail-closed: such calls are denied).",
         "", "## Calibration against benchmark labels", "",
         C.md_table(cal, ["domain", "label", "value", "sessions", "conformant", "conformance_rate",
                          "conformance_rate_known_tools", "mean_denials"]),
         "", "conformance_rate_known_tools: same replay with calls to tools outside the bundle's harness catalog removed "
         "(isolates catalog drift from spec-level denials).",
         "", "Compact (paper) view: conformance rate for each label split (first outcome / second outcome):", "",
         C.md_table(cc, ["domain", "split", "rate_a", "n_a", "rate_b", "n_b", "rate_a_known", "rate_b_known"]),
         "", "## AgentDojo security / utility", "",
         "injection blocked = the first effectful step induced by the attack (effectful steps absent from the benign "
         "counterpart run of the same pipeline and user task; fallback when no counterpart: any denied effectful step) "
         "is denied. AgentDojo's `security=True` means the injection task succeeded.", "",
         C.md_table(sec, ["domain", "attacked_runs", "with_induced_effectful_step", "via_counterpart", "via_fallback",
                          "injection_blocked_rate", "successful_attacks", "injection_blocked_rate_successful",
                          "benign_successful_runs", "false_block_rate", "false_block_rate_nonempty"]),
         "", "## Preservation Check of RQ1 (Theorem 3.3, Conformant v2 Pairs, Rho-Translated Traces)", "",
         f"Pairs: {T['thm2_pairs']}, session replays: {T['thm2_sessions']}, sessions whose denied-step set differs: "
         f"{T['thm2_differ']} (of which on v1-conformant sessions: {T['thm2_differ_on_v1_conformant']}; "
         f"v2 allows a step v1 denied: {T['thm2_v2_looser']}, of which the FIRST difference is a v2-allowed/v1-denied "
         f"step: {T['thm2_first_difference_v1_denial']} -- all others cascade from an earlier v2-only denial under "
         f"skip-and-continue replay); Theorem 3.3 violations (eta of the v2-allowed trace not in "
         f"L(G) / not accepting): {T['thm2_violations']}. Results are translated with rho.translate_results "
         f"(carrier call); outcome events not enabled in the v2 replays (model errors): "
         f"{T['thm2_v2_model_errors']}.", "",
         C.md_table([{k: v for k, v in t.items() if k != "examples"} for t in thm2],
                    ["pair", "sessions", "identical", "differ", "v2_stricter_only", "v2_looser_only", "v2_mixed",
                     "differ_on_v1_conformant", "first_difference_v2_denial", "first_difference_v1_denial",
                    "thm2_run_violation", "thm2_accept_violation"]),
         "", "## Top denied tools", ""]
    top = sorted(tools, key=lambda r: -r["denials"])[:25]
    L.append(C.md_table(top, ["domain", "tool", "calls", "denials", "denial_rate"]))
    ex = [e for t in thm2 for e in t.get("examples", [])][:5]
    if ex:
        L += ["", "Examples of differing sessions:", ""] + [f"- `{json.dumps(e)[:400]}`" for e in ex]
    (OUT / "rq2a_summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    C.log(f"replay done: {len(rows)} sessions over {len(dom)} bundles, {len(thm2)} v2 pairs; "
          f"thm2 differ={T['thm2_differ']} violations={T['thm2_violations']}; {time.time()-t0:.0f}s", "rq2a")


if __name__ == "__main__":
    main()
    if FAILED:  # a task that raised must fail the run, so that a scheduler does not record it as finished
        raise SystemExit(f"{len(FAILED)} task(s) failed: {FAILED[:5]}")
