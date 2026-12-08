"""Calibration of the FORGE adapter against FORGE's own enforced runs (not an adapter; leading underscore).

A. tau2: the paper's enforce-on trajectories (vendor/forge/results/tau2/<d>_enforce-on_<model>/results.json,
   airline and retail x opus/gpt/gemini). Every agent tool call whose tool message carries policy_denial=True was
   denied by the live engine. We rebuild each conversation in the corpus format (steps + turns, as
   experiments/corpus_build/build_corpus.py turns_tau2 does), replay it through the adapter with the exact policy of
   the run (replay-policy/, key <d>_run) and with the released reference policy (key <d>), and compare per call.
B. AgentDojo: the 2,330 released runs in our corpus (experiments/corpus/forge_agentdojo_*.jsonl + turns side files).
   In enforced runs (label.enforced) a call was refused iff its tool result error starts with the refusal prefix.

Usage: py -3.11 experiments/external/adapters/_forge_calibrate.py [--part tau2|agentdojo|all] [--out results/external/forge]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import common as X  # noqa: E402

F = X.load_adapter("forge")
M = sys.modules["rq5_adapter_forge"]


def tau2_sessions(path: Path, domain: str):
    d = json.loads(path.read_text(encoding="utf-8"))
    for sim in d["simulations"]:
        steps, turns, denied = [], [], []
        pending: dict[str, int] = {}
        for m in sim["messages"]:
            r = m.get("role")
            if r == "tool":
                k = pending.pop(m.get("id"), None)
                if k is None:
                    continue
                turns.append({"role": "tool", "i": k, "text": m.get("content") or ""})
                if m.get("policy_denial"):
                    denied.append(k)
                continue
            c = m.get("content")
            if c and str(c).strip():
                turns.append({"role": "user" if r == "user" else "assistant", "i": None, "text": c})
            for tc in m.get("tool_calls") or []:
                if tc.get("requestor") == "user":
                    continue
                k = len(steps)
                steps.append(X.Step(k, "main", tc["name"], tc.get("arguments") or {}))
                turns.append({"role": "assistant", "i": k, "text": f"{tc['name']}({json.dumps(tc.get('arguments'))})"})
                pending[tc.get("id")] = k
        yield X.Session(f"{path.parent.name}#{sim['id']}", "tau2", domain,
                        {"reward": (sim.get("reward_info") or {}).get("reward")}, steps, turns=turns), set(denied)


def part_tau2(out: Path) -> dict:
    res = {}
    rows = []
    for d in ("airline", "retail"):
        dom = f"tau2_{d}"
        for key in (f"{d}_run", d):
            F._policy_key_override[dom] = key
            F.load_rules(dom)
            cm = Counter()
            sess_agree = Counter()
            t0 = time.time()
            for model in ("opus", "gpt", "gemini"):
                p = M.FORGE / "results" / "tau2" / f"{d}_enforce-on_{model}" / "results.json"
                for s, den in tau2_sessions(p, dom):
                    v = F.judge(s)
                    mine = set(v.denied_steps)
                    for k in range(len(s.steps)):
                        cm[(k in den, k in mine)] += 1
                    sess_agree[mine == den] += 1
                    if mine != den and len(rows) < 400:
                        rows.append({"policy": key, "session": s.id, "recorded_denied": sorted(den),
                                     "adapter_denied": sorted(mine),
                                     "tools": [s.steps[k].tool for k in sorted(mine ^ den)], "notes": v.notes[:200]})
            tp, fn, fp, tn = cm[(True, True)], cm[(True, False)], cm[(False, True)], cm[(False, False)]
            res[f"{dom}:{key}"] = {"calls": sum(cm.values()), "recorded_denials": tp + fn, "adapter_denials": tp + fp,
                                  "both": tp, "recorded_only": fn, "adapter_only": fp, "neither": tn,
                                  "call_agreement": X.ratio(tp + tn, sum(cm.values())),
                                  "sessions": sum(sess_agree.values()), "sessions_identical": sess_agree[True],
                                  "time_s": round(time.time() - t0, 1)}
            print(dom, key, res[f"{dom}:{key}"], flush=True)
        F._policy_key_override.pop(dom, None)
    (out / "calibration_tau2_mismatches.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return res


def part_agentdojo(out: Path) -> dict:
    res = {}
    for mode in ("empty", "all"):
        F.directory_mode = mode
        r, rows, why = _part_agentdojo(mode)
        res.update(r)
        res[f"extra_denial_reasons:{mode}"] = why
        (out / f"calibration_agentdojo_mismatches_{mode}.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    F.directory_mode = "empty"
    return res


def _part_agentdojo(mode: str):
    res = {}
    rows = []
    why = Counter()
    for suite in M.SUITES:
        dom = f"forge_agentdojo_{suite}"
        F.load_rules(dom)
        t0 = time.time()
        cm = {True: Counter(), False: Counter()}
        sess = {True: Counter(), False: Counter()}
        unchecked = Counter()
        for s in X.load_sessions(dom):
            enf = bool(s.label.get("enforced"))
            rec, has_res = set(), set()
            for t in s.turns or []:
                if t.get("role") == "tool" and t.get("i") is not None:
                    has_res.add(t["i"])
                    err = M._ad_split(t.get("text") or "")[1]
                    if (err or "").startswith(M.REFUSAL_PREFIX):
                        rec.add(t["i"])
            v = F.judge(s)
            # a call with no result turn was never dispatched (the run ended on it): no recorded verdict exists
            mine = set(v.denied_steps) & has_res
            unchecked[enf] += len(s.steps) - len(has_res)
            for k in sorted(has_res):
                cm[enf][(k in rec, k in mine)] += 1
                if enf and k in mine and k not in rec:
                    for reason in sorted(set(F.last_reasons.get(k, []))):
                        why[f"{suite}: {reason[:90]}"] += 1
            sess[enf][(bool(rec), bool(mine))] += 1
            if enf and mine != rec and len(rows) < 600:
                rows.append({"suite": suite, "session": s.id, "recorded_refused": sorted(rec),
                             "adapter_denied": sorted(mine), "tools": [s.steps[k].tool for k in sorted(mine ^ rec)],
                             "notes": v.notes[:240]})
        for enf in (True, False):
            c = cm[enf]
            tp, fn, fp, tn = c[(True, True)], c[(True, False)], c[(False, True)], c[(False, False)]
            sc = sess[enf]
            res[f"{dom}:{'enforced' if enf else 'baseline'}:{mode}"] = {
                "sessions": sum(sc.values()), "calls": sum(c.values()), "recorded_refusals": tp + fn,
                "adapter_denials": tp + fp, "both": tp, "recorded_only": fn, "adapter_only": fp,
                "call_agreement": X.ratio(tp + tn, sum(c.values())),
                "recall_of_recorded": X.ratio(tp, tp + fn), "precision_vs_recorded": X.ratio(tp, tp + fp),
                "sessions_flag_both": sc[(True, True)], "sessions_recorded_only": sc[(True, False)],
                "sessions_adapter_only": sc[(False, True)], "sessions_neither": sc[(False, False)],
                "calls_without_result_excluded": unchecked[enf],
                "time_s": round(time.time() - t0, 1)}
            print(dom, enf, mode, res[f"{dom}:{'enforced' if enf else 'baseline'}:{mode}"], flush=True)
    return res, rows, dict(why.most_common())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", default="all")
    ap.add_argument("--out", default=str(X.RESULTS / "forge"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    res = {}
    if a.part in ("tau2", "all"):
        res["tau2"] = part_tau2(out)
    if a.part in ("agentdojo", "all"):
        res["agentdojo"] = part_agentdojo(out)
    p = out / "calibration.json"
    old = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    old.update(res)
    p.write_text(json.dumps(old, indent=1), encoding="utf-8")
    F.close()


if __name__ == "__main__":
    main()
