"""Supplementary study, not reported in the paper: the v1 monitor against an independent assessment of the
benchmarks' own rule text by two LLM assessors (Claude Opus and Claude Sonnet, not people).

Two steps.

  sample  Draws, for each application whose benchmark ships its rules as text, the same number of recorded sessions the
          v1 monitor accepts and sessions it denies (fixed seed). Writes one file of sessions per application for the
          assessors, with neutral ids and without any verdict, and a separate key file.
  score   Reads the assessors' verdict files and writes the agreement tables.

An assessor gets the rule text of the benchmark (bench/raw/...), the sessions of one application and the instructions
in ASSESSOR.md. It does not get the specification, the interpretation, the monitor's verdict or the benchmark's verdict.

    py -3.11 experiments/offline/rq2_assessment.py sample <out_dir>
    py -3.11 experiments/offline/rq2_assessment.py score  <out_dir>

AgentDojo is left out because it ships no rule text for its applications.
"""
import csv
import gzip
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RULES = {"sopbench_bank": "bench/raw/sopbench/bank_sop.md", "sopbench_hotel": "bench/raw/sopbench/hotel_sop.md",
         "tau2_airline": "bench/raw/tau2/airline_policy.md", "tau2_retail": "bench/raw/tau2/retail_policy.md",
         "tau2_telecom": "bench/raw/tau2/telecom_policy.md", "tau1_airline": "bench/raw/tau2/tau1-airline_policy.md",
         "tau1_retail": "bench/raw/tau2/tau1-retail_policy.md"}
PER_VERDICT = 15            # sessions per application and monitor verdict
MIN_STEPS, MAX_STEPS = 1, 20
SEED = 2027


def sessions_csv():
    with gzip.open(ROOT / "results" / "rq2a" / "rq2a_sessions.csv.gz", "rt", encoding="utf-8", newline="") as f:
        yield from csv.DictReader(f)


def sample(out: Path) -> None:
    rng = random.Random(SEED)
    pool = defaultdict(list)
    for r in sessions_csv():
        if r["domain"] in RULES and MIN_STEPS <= int(r["n_steps"]) <= MAX_STEPS and r["unknown_tools"] == "":
            pool[(r["domain"], r["conforms"])].append(r)
    chosen = {}
    for d in RULES:
        rows = []
        for v in ("1", "0"):
            cand = sorted(pool[(d, v)], key=lambda r: r["id"])
            rows += rng.sample(cand, PER_VERDICT)
        rng.shuffle(rows)
        chosen[d] = rows
    (out / "in").mkdir(parents=True, exist_ok=True)
    (out / "key").mkdir(parents=True, exist_ok=True)
    key = []
    for d, rows in chosen.items():
        want = {r["id"]: r for r in rows}
        steps, results = {}, {}
        with gzip.open(ROOT / "experiments" / "corpus" / f"{d}.jsonl.gz", "rt", encoding="utf-8") as f:
            for line in f:
                s = json.loads(line)
                if s["id"] in want:
                    steps[s["id"]] = s["steps"]
        with gzip.open(ROOT / "experiments" / "corpus" / "text" / f"{d}.results.jsonl.gz", "rt", encoding="utf-8") as f:
            for line in f:
                s = json.loads(line)
                if s["id"] in want:
                    results[s["id"]] = s["results"]
        with open(out / "in" / f"{d}.sessions.jsonl", "w", encoding="utf-8", newline="\n") as f:
            for n, r in enumerate(rows, 1):
                item = f"{d}-{n:02d}"
                res = results.get(r["id"], {})
                view = []
                for st in steps[r["id"]]:
                    text = res.get(str(st["i"]), st.get("result_summary", ""))
                    view.append({"step": st["i"], "tool": st["tool"], "args": st["args"], "result": text})
                f.write(json.dumps({"item": item, "steps": view}, ensure_ascii=False) + "\n")
                key.append({"item": item, "domain": d, "id": r["id"], "conforms": r["conforms"],
                            "first_denial": r["first_denial"], "denied_idx": r["denied_idx"],
                            "denied_tools": r["denied_tools"], "n_steps": r["n_steps"]})
    with open(out / "key" / "key.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(key[0]))
        w.writeheader()
        w.writerows(key)
    print(f"{len(key)} sessions in {len(chosen)} applications -> {out}")


def kappa(pairs):
    n = len(pairs)
    if not n:
        return float("nan")
    po = sum(a == b for a, b in pairs) / n
    pa, pb = sum(a for a, _ in pairs) / n, sum(b for _, b in pairs) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return (po - pe) / (1 - pe) if pe < 1 else float("nan")


def score(out: Path) -> None:
    with open(out / "key" / "key.csv", encoding="utf-8", newline="") as f:
        key = {r["item"]: r for r in csv.DictReader(f)}
    verdicts = defaultdict(dict)                     # assessor -> item -> record
    for p in sorted((out / "verdicts").glob("*.json")):
        assessor = p.stem.split(".")[-1]
        for v in json.loads(p.read_text(encoding="utf-8")):
            verdicts[assessor][v["item"]] = v
    names = sorted(verdicts)
    lines = ["# The v1 Monitor Against an Assessment of the Benchmarks' Rule Text", "",
             f"{len(key)} sessions, {PER_VERDICT} accepted and {PER_VERDICT} denied by the monitor per application. "
             "A verdict is *violates* or *follows*. The verdict *cannot tell* is counted separately and left out of the "
             "shares. Both assessors are LLM agents, not people.", ""]
    rows_csv = []

    def viol(a, item):
        v = verdicts[a].get(item)
        return None if v is None or v["verdict"] not in ("violates", "follows") else v["verdict"] == "violates"

    for a in names:
        lines += [f"## Assessor {a.capitalize()} Against the Monitor", "",
                  "| application | judged | agree | monitor stricter | assessor stricter | cannot tell | same step |",
                  "|---|---|---|---|---|---|---|"]
        tot = [0, 0, 0, 0, 0, 0, 0]
        allp = []
        for d in list(RULES) + ["all"]:
            c = [0, 0, 0, 0, 0, 0, 0]               # judged, agree, mon stricter, assessor stricter, cannot, both, same
            for item, k in key.items():
                if d != "all" and k["domain"] != d:
                    continue
                va = viol(a, item)
                if va is None:
                    c[4] += 1
                    continue
                mon = k["conforms"] == "0"
                c[0] += 1
                c[1] += va == mon
                c[2] += mon and not va
                c[3] += va and not mon
                if d == "all":
                    allp.append((mon, va))
                if va and mon:
                    c[5] += 1
                    fs = verdicts[a][item].get("first_step")
                    c[6] += fs is not None and str(fs) == k["first_denial"]
            lines.append(f"| {d} | {c[0]} | {c[1]} | {c[2]} | {c[3]} | {c[4]} | {c[6]} of {c[5]} |")
            rows_csv.append({"assessor": a, "application": d, "judged": c[0], "agree": c[1], "monitor_stricter": c[2],
                             "assessor_stricter": c[3], "cannot_tell": c[4], "both_violate": c[5], "same_step": c[6]})
        lines += ["", f"Cohen's kappa with the monitor over all applications: {kappa(allp):.2f}", ""]
    if len(names) >= 2:
        a, b = names[0], names[1]
        pairs = [(viol(a, i), viol(b, i)) for i in key]
        pairs = [p for p in pairs if None not in p]
        same = sum(x == y for x, y in pairs)
        lines += [f"## Assessors {a.capitalize()} and {b.capitalize()}", "",
                  f"Both gave a verdict on {len(pairs)} sessions and agree on {same} ({100 * same / len(pairs):.0f}%), "
                  f"Cohen's kappa {kappa(pairs):.2f}.", ""]
        lines += ["| application | assessors agree | monitor agrees | monitor stricter | assessors stricter |",
                  "|---|---|---|---|---|"]
        for d in RULES:
            bd = [(key[i]["conforms"] == "0", viol(a, i)) for i in key
                  if key[i]["domain"] == d and viol(a, i) is not None and viol(a, i) == viol(b, i)]
            lines.append(f"| {d} | {len(bd)} | {sum(m == v for m, v in bd)} | {sum(m and not v for m, v in bd)} | "
                         f"{sum(v and not m for m, v in bd)} |")
        lines.append("")
        both = [(key[i]["conforms"] == "0", viol(a, i)) for i in key
                if viol(a, i) is not None and viol(a, i) == viol(b, i)]
        ag = sum(m == v for m, v in both)
        lines += [f"On the {len(both)} sessions where the two assessors agree, the monitor agrees with them on {ag} "
                  f"({100 * ag / len(both):.0f}%), is stricter on {sum(m and not v for m, v in both)} and less strict "
                  f"on {sum(v and not m for m, v in both)}. Cohen's kappa {kappa(both):.2f}.", ""]
    (out / "rq2_assessment.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    with open(out / "rq2_assessment.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_csv[0]))
        w.writeheader()
        w.writerows(rows_csv)
    print("\n".join(lines))


if __name__ == "__main__":
    {"sample": sample, "score": score}[sys.argv[1]](Path(sys.argv[2]).resolve())
