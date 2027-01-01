"""RQ1 -- upgrade checking: Harnex (structural fast path + full product check) vs baselines B1-B4.

B1 syntactic diff:   accept iff tool-name sets equal AND spec JSON equal.
B2 regression gate:  replay N in {10,50,200} v1-conformant traces (corpus sessions accepted in full by the v1
                     specification; generated random conformant runs when the domain has no corpus) translated via rho
                     through v2; accept iff all are still accepted in full.  Outcomes: every trace carries its
                     results (common.corpus_results: full turns text, else result_summary; generated runs: sampled
                     results), translated with rho.translate_results and passed through the post-call hook of the
                     v1 replay (acceptance) and of the v2 replay.
B3 random fuzzing:   random walks over v2 actions allowed by the v2 enforcer, budget = Harnex wall-clock (x1, x10);
                     every chosen concrete call (tau calls included) gets a sampled result whose outcome event under
                     mu' is executed in G' and projected like any event;
                     reject iff a walk whose eta-projected abstract trace is not in L(G) (not a run, or G' accepting
                     where G is not) is found.
B4 Progent-style:    accept iff every v2 tool name exists in v1 with the identical mapping target set.

Output: results/rq1/{rq1_pairs.csv, rq1_summary.md, rq1_metrics.json, fig_rq1_*.pdf}. Resumable (key: pair id +
content hash), seeded.

Sharded runs (one batch job per shard): --shard i --of n --out DIR writes one part file per upgrade under
DIR/parts and nothing else; --merge --out DIR checks that every part file is there and writes the result files
under DIR (common.add_shard_args).  The figures are skipped with a message when matplotlib is not installed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import time
import traceback
from collections import defaultdict
from pathlib import Path

import common as C
from harnex.refine import normalize_eta
from harnex.upgrade import check_upgrade

OUT = C.RESULTS / "rq1"
NS = (10, 50, 200)
FIELDS = ["pair", "hash", "domain", "operator", "variant", "truth", "oracle_class", "real", "events_old", "events_new", "relations_new",
          "tools_old", "tools_new",
          "Harnex", "Harnex_strict", "harnex_class", "harnex_reason", "harnex_time_s", "fast_path", "structural_ok",
          "structural_reason", "harnex_full_class", "harnex_full_time_s", "product_size", "product_edges",
          "relax_product_size", "reach_old", "reach_new", "o1", "o2", "o3", "o4", "warnings",
          "B1", "B2_10", "B2_50", "B2_200", "B2_source", "B2_n_10", "B2_n_50", "B2_n_200", "B2_time_s_200",
          "B2_first_fail_reason", "B2_model_errors", "B3_x1", "B3_x10", "B3_x1_walks", "B3_x10_walks", "B3_x1_steps", "B3_x10_steps",
          "B3_witness", "B4", "B4_reason", "error"]
METHODS = ["Harnex", "Harnex_strict", "B1", "B2_10", "B2_50", "B2_200", "B3_x1", "B3_x10", "B4"]
METHOD_LABEL = {"Harnex": "Harnex", "Harnex_strict": "Harnex (G3 strict: sampled = reject)", "B1": "B1 syntactic", "B2_10": "B2 regr. N=10", "B2_50": "B2 regr. N=50",
                "B2_200": "B2 regr. N=200", "B3_x1": "B3 fuzz x1", "B3_x10": "B3 fuzz x10", "B4": "B4 Progent"}


def pair_hash(p: C.Pair) -> str:
    h = hashlib.sha256()
    for f in [p.upgrade_path, p.upgrade_path.parent / "truth.json"] + \
             [d / n for d in (p.old_dir, p.new_dir) for n in ("harness.json", "spec.dcr.json", "mapping.json")]:
        if f.exists():
            h.update(f.read_bytes())
    return h.hexdigest()[:12]


# ------------------------------------------------------------------ baselines
def _content(obj) -> str:
    """Canonical JSON of a bundle part without its labels (name, version), which differ in every upgrade."""
    d = dict(obj.to_json())
    for k in ("name", "version"):
        d.pop(k, None)
    return json.dumps(d, sort_keys=True)


def b1(old, new) -> str:
    """Unchanged interpretation: accept only if the harness (tools, sub-agents), the interpretation (pre-call and
    post-call rules) and the DCR specification are all unchanged, names and versions of the files aside."""
    same = all(_content(getattr(old, part)) == _content(getattr(new, part)) for part in ("harness", "mapping", "graph"))
    return "accept" if same else "reject"


def _targets(b, tool: str) -> frozenset:
    rules = b.mapping.rules_for(tool)
    if rules:
        return frozenset(r.event for _, r in rules)
    t = b.harness.tools.get(tool)
    return frozenset(["tau" if t is not None and not t.effectful else "deny"])


def b4(old, new) -> tuple[str, str]:
    for t in sorted(new.harness.tools):
        if t not in old.harness.tools:
            return "reject", f"expansion: new tool {t!r} not in v1"
        if _targets(old, t) != _targets(new, t):
            return "reject", f"expansion: {t!r} mapping target {sorted(_targets(old, t))} -> {sorted(_targets(new, t))}"
    return "accept", ""


def b2(p: C.Pair, old, new, up, traces: list, results: list | None = None) -> tuple[dict, str]:
    """``results``: per trace, the recorded (or sampled) result of every step; translated with
    rho.translate_results (the result rides on the carrier call) and passed through the v2 enforcer's post-call
    hook.  None = replay without results (the pre-outcome gate; kept for experiments/external)."""
    enf2 = C.enforcer_for(str(p.new_dir))
    ok_prefix: list[bool] = []
    first_fail = ""
    merr = 0
    for j, w in enumerate(traces):
        if results is not None:
            tr, res2 = up.rho.translate_results(w, results[j], new.harness)
        else:
            tr, res2 = up.rho.translate(w, new.harness), None
        if not tr.ok:
            ok = False
            reason = "translation: " + tr.issues[0]
        else:
            r = C.replay(enf2, tr.actions, results=res2)
            ok = r.accepted_in_full
            merr += len(r.model_errors)
            reason = "" if ok else (r.denied_reasons[0] if r.denied else "not accepting at end")
        if not ok and not first_fail:
            first_fail = reason[:200]
        ok_prefix.append(ok)
    out = {}
    for n in NS:
        sub = ok_prefix[:n]
        out[n] = ("accept" if all(sub) else "reject", len(sub))
    out["model_errors"] = merr          # outcome events not enabled in the v2 replays (engine: model error)
    return out, first_fail


def b3(p: C.Pair, old, new, up, budget_s: float, seed: int) -> tuple[str, int, int, str]:
    """Random walks over enabled v2 actions; reject iff an eta-projected abstract trace not in L(G) is found."""
    g, gp = old.graph, new.graph
    eta = normalize_eta(gp, g, up.eta)
    cat = C.catalog(str(p.new_dir))
    rng = random.Random(seed)
    max_len = 2 * gp.n + 2
    walks = steps = 0
    t_end = time.perf_counter() + budget_s
    tau = cat.tau
    if gp.accepting(gp.m0) and not g.accepting(g.m0):
        return "reject", 0, 0, "[] (initially accepting)"
    while time.perf_counter() < t_end:
        walks += 1
        mp, m = gp.m0, g.m0
        word: list[str] = []
        for _ in range(max_len):
            en = [e for e in gp.enabled_events(mp) if e in cat.by_event]
            choices = en + (["<tau>"] if tau else [])
            if not choices:
                break
            e = rng.choice(choices)
            steps += 1
            if e == "<tau>":
                a = rng.choice(tau)
                evs = []
            else:
                a = rng.choice(cat.by_event[e])  # concrete action: its sampled result gives the outcome step
                mp = gp.execute(mp, e)
                evs = [e]
            mp, oe = C.apply_outcome(str(p.new_dir), mp, a, C.sample_result(str(p.new_dir), a, rng))
            if oe is not None:
                evs.append(oe)
            bad = False
            for x in evs:
                word.append(x)
                o = eta.get(x)
                if o is not None:
                    if not g.enabled(m, o):
                        bad = True
                        break
                    m = g.execute(m, o)
            if bad or (evs and gp.accepting(mp) and not g.accepting(m)):
                return "reject", walks, steps, json.dumps(word)
            if time.perf_counter() >= t_end:
                break
    return "accept", walks, steps, ""


# ------------------------------------------------------------------ main loop
def run_pair(p: C.Pair, traces_cache: dict) -> dict:
    old, new, up = p.load()
    row = {"pair": p.pid, "domain": p.domain, "operator": p.operator, "truth": p.truth or "", "real": p.real,
           "variant": p.truth_raw.get("variant", ""), "oracle_class": p.truth_raw.get("oracle_class", ""),
           "events_old": old.graph.n, "events_new": new.graph.n, "relations_new": len(new.graph.relations),
           "tools_old": len(old.harness.tools), "tools_new": len(new.harness.tools)}
    def timed(full: bool, reps: int = 3):
        ts, rep = [], None
        for _ in range(reps):
            t = time.perf_counter()
            rep = check_upgrade(old, new, up, full=full)
            ts.append(time.perf_counter() - t)
        return rep, sorted(ts)[len(ts) // 2]          # median of 3 (first call includes warm-up)
    rep, t_fast = timed(False)
    full, t_full = timed(True)
    row.update(Harnex="accept" if rep.classification in ("conformant", "conformant_sampled") else "reject",
               Harnex_strict="accept" if rep.classification == "conformant" else "reject",
               harnex_class=rep.classification, harnex_reason=rep.reason[:200], harnex_time_s=t_fast,
               fast_path=rep.fast_path or "", structural_ok=rep.structural[0], structural_reason=rep.structural[1][:200],
               harnex_full_class=full.classification, harnex_full_time_s=t_full,
               product_size=full.stats["product_size"], product_edges=full.stats["product_edges"],
               relax_product_size=full.stats["relax_product_size"], reach_old=full.stats["reach_old"],
               reach_new=full.stats["reach_new"], o1=rep.o1.ok, o2=rep.o2.ok, o3=full.o3.holds, o4=rep.o4.ok,
               warnings=len(rep.warnings))
    row["B1"] = b1(old, new)
    row["B4"], row["B4_reason"] = b4(old, new)
    key = (p.domain, str(p.old_dir))
    if key not in traces_cache:
        traces_cache[key] = C.conformant_traces_r(p.domain, p.old_dir, max(NS))
    traces_r, src = traces_cache[key]
    t = time.perf_counter()
    res, ff = b2(p, old, new, up, [w for w, _ in traces_r], [r for _, r in traces_r])
    row["B2_time_s_200"] = time.perf_counter() - t
    row["B2_source"] = src
    row["B2_first_fail_reason"] = ff
    row["B2_model_errors"] = res["model_errors"]
    for n in NS:
        row[f"B2_{n}"], row[f"B2_n_{n}"] = res[n]
    wit = ""
    for mult in (1, 10):
        dec, walks, steps, w = b3(p, old, new, up, t_fast * mult, C.stable_seed("b3", p.pid, mult))
        row[f"B3_x{mult}"], row[f"B3_x{mult}_walks"], row[f"B3_x{mult}_steps"] = dec, walks, steps
        wit = wit or w
    row["B3_witness"] = wit[:300]
    return row


def summarize(rows: list[dict]) -> dict:
    lab = [r for r in rows if r["truth"] in ("breaking", "preserving") and not r.get("error")]
    out: dict = {"overall": {}, "by_operator": {}, "n_pairs": len(rows), "n_labelled": len(lab)}
    for m in METHODS:
        out["overall"][m] = C.prf([(r["truth"] == "breaking", r[m] == "reject") for r in lab])
    ops = sorted({r["operator"] for r in lab})
    for op in ops:
        sub = [r for r in lab if r["operator"] == op]
        out["by_operator"][op] = {m: C.prf([(r["truth"] == "breaking", r[m] == "reject") for r in sub]) for m in METHODS}
        out["by_operator"][op]["_n"] = len(sub)
        out["by_operator"][op]["_breaking"] = sum(r["truth"] == "breaking" for r in sub)
    ok = [r for r in rows if not r.get("error")]
    f = lambda k: [float(r[k]) for r in ok if r.get(k) not in ("", None)]
    ta, tf = f("harnex_time_s"), f("harnex_full_time_s")
    out["harnex_mean_time_s"] = sum(ta) / len(ta) if ta else float("nan")
    out["harnex_full_mean_time_s"] = sum(tf) / len(tf) if tf else float("nan")
    out["harnex_max_time_s"] = max(ta) if ta else float("nan")
    ps = f("product_size")
    out["product_size_mean"] = sum(ps) / len(ps) if ps else float("nan")
    out["product_size_max"] = max(ps) if ps else float("nan")
    out["fast_path_fraction"] = (sum(r["fast_path"] == "structural" for r in ok) / len(ok)) if ok else float("nan")
    out["fast_full_disagreements"] = [r["pair"] for r in ok if r["harnex_class"] != r["harnex_full_class"]]
    out["errors"] = [r["pair"] for r in rows if r.get("error")]
    out["b2_sources"] = sorted({f'{r["domain"]}:{r["B2_source"]}:{r["B2_n_200"]}' for r in ok})
    out["unlabelled"] = [(r["pair"], r["harnex_class"]) for r in rows if r["truth"] not in ("breaking", "preserving")]
    out["harnex_misclassified"] = [(r["pair"], r["truth"], r["harnex_class"], r["harnex_reason"]) for r in lab
                                   if (r["truth"] == "breaking") != (r["Harnex"] == "reject")]
    for m in METHODS:
        out.setdefault("mean_time_s", {})
    out["mean_time_s"] = {"Harnex": out["harnex_mean_time_s"],
                          "B2_200": (sum(f("B2_time_s_200")) / len(f("B2_time_s_200"))) if f("B2_time_s_200") else float("nan")}
    return out


def write_summary(rows: list[dict], S: dict, partial_note: str) -> None:
    lines = ["# RQ1 -- upgrade checking", "", partial_note, "",
             f"Pairs: {S['n_pairs']} (labelled: {S['n_labelled']}); positive class = breaking (reject = detection).", "",
             "## Overall", ""]
    tab = []
    for m in METHODS:
        d = dict(S["overall"][m]); d["method"] = METHOD_LABEL[m]; tab.append(d)
    lines.append(C.md_table(tab, ["method", "n", "tp", "fp", "fn", "tn", "precision", "recall", "f1",
                                  "accepted_but_breaking", "rejected_but_preserving"]))
    lines += ["", "## Per operator (recall on breaking / rejected_but_preserving)", ""]
    ops = list(S["by_operator"])
    tab = []
    for op in ops:
        d = {"operator": op, "n": S["by_operator"][op]["_n"], "breaking": S["by_operator"][op]["_breaking"]}
        for m in METHODS:
            x = S["by_operator"][op][m]
            d[m] = f"{C.fmt(x['recall'], 2)} / {x['rejected_but_preserving']}"
        tab.append(d)
    lines.append(C.md_table(tab, ["operator", "n", "breaking"] + METHODS))
    lines += ["", "## Harnex cost", "",
              f"- mean time (default, fast path on): {S['harnex_mean_time_s']*1000:.2f} ms; full product check: "
              f"{S['harnex_full_mean_time_s']*1000:.2f} ms; max {S['harnex_max_time_s']*1000:.2f} ms",
              f"- product size: mean {C.fmt(S['product_size_mean'], 1)}, max {C.fmt(S['product_size_max'], 0)}",
              f"- fast-path fraction (Thm 5 structural): {C.fmt(S['fast_path_fraction'])}",
              f"- fast vs full classification disagreements: {S['fast_full_disagreements'] or 'none'}",
              f"- B2 trace sources (domain:source:N available): {', '.join(S['b2_sources'])}",
              f"- errors: {S['errors'] or 'none'}", "",
              "## Harnex misclassifications vs truth.json", ""]
    lines += [f"- {a}: truth={b}, harnex={c} ({d})" for a, b, c, d in S["harnex_misclassified"]] or ["- none"]
    lines += ["", "## Unlabelled pairs (not in metrics)", ""]
    lines += [f"- {a}: harnex={b}" for a, b in S["unlabelled"]] or ["- none"]
    (OUT / "rq1_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def figures(rows: list[dict], S: dict) -> None:
    plt = C.mpl_or_skip("RQ1 figures")
    if plt is None:
        return
    import numpy as np
    # 1: overall P/R/F1 per method
    fig, ax = plt.subplots(figsize=(6.5, 2.4))
    x = np.arange(len(METHODS))
    for k, (met, col) in enumerate([("precision", C.PALETTE[0]), ("recall", C.PALETTE[1]), ("f1", C.PALETTE[2])]):
        vals = [S["overall"][m][met] for m in METHODS]
        vals = [0 if (v != v) else v for v in vals]
        ax.bar(x + (k - 1) * 0.27, vals, 0.27, label=met, color=col)
    ax.set_xticks(x, [METHOD_LABEL[m] for m in METHODS], rotation=20, ha="right")
    ax.set_ylim(0, 1.05); ax.set_ylabel("score (breaking = positive)"); ax.legend(ncol=3, frameon=False, loc="upper right")
    fig.tight_layout(); fig.savefig(OUT / "fig_rq1_methods.pdf"); plt.close(fig)
    # 2: per-operator accuracy heatmap
    ops = list(S["by_operator"])
    if ops:
        M = np.zeros((len(ops), len(METHODS)))
        for i, op in enumerate(ops):
            for j, m in enumerate(METHODS):
                d = S["by_operator"][op][m]
                M[i, j] = (d["tp"] + d["tn"]) / d["n"] if d["n"] else np.nan
        fig, ax = plt.subplots(figsize=(6.5, 0.3 * len(ops) + 1.0))
        im = ax.imshow(M, cmap="cividis", vmin=0, vmax=1, aspect="auto")
        ax.set_xticks(range(len(METHODS)), [METHOD_LABEL[m] for m in METHODS], rotation=20, ha="right")
        ax.set_yticks(range(len(ops)), [f"{op} (n={S['by_operator'][op]['_n']})" for op in ops])
        for i in range(len(ops)):
            for j in range(len(METHODS)):
                if M[i, j] == M[i, j]:
                    ax.text(j, i, f"{M[i, j]:.2f}", ha="center", va="center", fontsize=6,
                            color="white" if M[i, j] < 0.5 else "black")
        fig.colorbar(im, ax=ax, label="accuracy", fraction=0.03)
        fig.tight_layout(); fig.savefig(OUT / "fig_rq1_operators.pdf"); plt.close(fig)
    # 3: time vs |E'| and product size
    ok = [r for r in rows if not r.get("error")]
    if ok:
        fig, axs = plt.subplots(1, 2, figsize=(6.5, 2.4))
        ev = [int(r["events_new"]) for r in ok]
        tf = [float(r["harnex_full_time_s"]) * 1000 for r in ok]
        ta = [float(r["harnex_time_s"]) * 1000 for r in ok]
        fp = [r["fast_path"] == "structural" for r in ok]
        axs[0].scatter(ev, tf, s=10, marker="o", color=C.PALETTE[0], label="full product check")
        axs[0].scatter([e for e, f in zip(ev, fp) if f], [t for t, f in zip(ta, fp) if f], s=10, marker="^",
                       color=C.PALETTE[1], label="structural fast path")
        axs[0].set_yscale("log"); axs[0].set_xlabel("|E'|"); axs[0].set_ylabel("checker time (ms)")
        axs[0].legend(frameon=False, fontsize=6)
        ps = [max(1, int(float(r["product_size"] or 0))) for r in ok]
        axs[1].scatter(ps, tf, s=10, color=C.PALETTE[2])
        axs[1].set_xscale("log"); axs[1].set_yscale("log")
        axs[1].set_xlabel("product size (pairs)"); axs[1].set_ylabel("checker time (ms)")
        fig.tight_layout(); fig.savefig(OUT / "fig_rq1_time.pdf"); plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    C.add_shard_args(ap)
    a = ap.parse_args()
    global OUT
    out = C.use_out(a)
    if out is not None:
        OUT = out
    OUT.mkdir(parents=True, exist_ok=True)
    pairs = C.discover_pairs()
    if a.limit:
        pairs = pairs[:a.limit]
    C.log(f"RQ1 start: {len(pairs)} pairs (fixtures={C.use_fixtures()}, bench complete={C.bench_complete()})", "rq1")
    if a.shard is not None or a.merge:
        rows = run_shards(pairs, a)
        if rows is None:
            return
        finish(rows, time.time())
        return
    sink = C.CsvSink(OUT / "rq1_pairs.csv", FIELDS, ("pair", "hash"), fresh=a.fresh)
    traces_cache: dict = {}
    hashes = {}
    t0 = time.time()
    for k, p in enumerate(pairs):
        h = pair_hash(p)
        hashes[p.pid] = h
        if sink.has(p.pid, h):
            continue
        try:
            row = run_pair(p, traces_cache)
        except Exception as e:
            row = {"pair": p.pid, "domain": p.domain, "operator": p.operator, "truth": p.truth or "",
                   "error": f"{type(e).__name__}: {e}"[:300]}
            C.log(f"RQ1 error on {p.pid}: {traceback.format_exc(limit=3)}", "rq1")
            FAILED.append(p.pid)
        row["hash"] = h
        sink.write(row)
        if k % 25 == 0:
            print(f"  {k+1}/{len(pairs)} {p.pid} {time.time()-t0:.0f}s", flush=True)
    sink.close()
    rows = [r for r in C.read_csv(OUT / "rq1_pairs.csv") if hashes.get(r["pair"]) == r["hash"]]
    finish(rows, t0)


def run_shards(pairs: list, a) -> list[dict] | None:
    """--shard: run this shard's upgrades, one part file each (named by upgrade and content hash; an existing part
    file is kept, a failed upgrade writes none), and return None.  --merge: the rows of all part files, written
    to rq1_pairs.csv in the order of the upgrade list."""
    parts = OUT / "parts"
    parts.mkdir(parents=True, exist_ok=True)
    hashes = {p.pid: pair_hash(p) for p in pairs}
    name = lambda p: p.pid.replace("/", "_").replace(":", "_") + f"__{hashes[p.pid][:12]}.json"
    if a.merge:
        C.require_parts(parts, [name(p) for p in pairs])
        rows = [json.loads((parts / name(p)).read_text(encoding="utf-8")) for p in pairs]
        import csv
        with open(OUT / "rq1_pairs.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow({k: r.get(k, "") for k in FIELDS})
        return C.read_csv(OUT / "rq1_pairs.csv")
    todo = [p for p in C.take_shard(pairs, a) if a.fresh or not (parts / name(p)).exists()]
    traces_cache: dict = {}
    t0 = time.time()
    for k, p in enumerate(todo):
        try:
            row = run_pair(p, traces_cache)
        except Exception:
            C.log(f"RQ1 error on {p.pid}: {traceback.format_exc(limit=3)}", "rq1")
            FAILED.append(p.pid)                      # no part file: the merge then fails and a rerun retries it
            continue
        row["hash"] = hashes[p.pid]
        (parts / name(p)).write_text(json.dumps({k2: C._fmt(row.get(k2)) for k2 in FIELDS}), encoding="utf-8")
        print(f"  {k+1}/{len(todo)} {p.pid} {time.time()-t0:.0f}s", flush=True)
    C.log(f"RQ1 shard {a.shard} of {a.of} done: {len(todo)} upgrades, {time.time()-t0:.0f}s", "rq1")
    return None


def finish(rows: list[dict], t0: float) -> None:
    S = summarize(rows)
    note = ("**Benchmark complete** (bench/pairs/_summary.json present)." if C.bench_complete() else
            "**PARTIAL: benchmark not complete when this ran** (results cover the pairs that existed).")
    if C.use_fixtures():
        note += " Development fixtures (release example) included."
    write_summary(rows, S, note)
    C.write_json(OUT / "rq1_metrics.json", S)
    figures(rows, S)
    C.log(f"RQ1 done: {len(rows)} pairs; Harnex F1={C.fmt(S['overall']['Harnex']['f1'])}, "
          f"fast-path fraction={C.fmt(S['fast_path_fraction'])}, {time.time()-t0:.0f}s", "rq1")


FAILED: list[str] = []      # upgrades whose check raised: their rows carry the error and the run exits non-zero


if __name__ == "__main__":
    main()
    if FAILED:  # a task that raised must fail the run, so that a scheduler does not record it as finished
        raise SystemExit(f"{len(FAILED)} task(s) failed: {FAILED[:5]}")
