"""Overhead experiment of the tool paper: cost micro-benchmarks.

1. Enforcer check-and-execute latency per call (Enforcer.pre_tool_use, in-memory state) over 100k replayed corpus
   steps (round-robin over all domains with a corpus; generated runs for corpus-less domains), p50/p95/p99; plus a
   5k-step sample with the file-backed state directory used by the hooks (lock file + atomic JSON write).
   Outcomes: after every allowed call the step's recorded result (common.corpus_results; sampled for generated
   runs) passes Enforcer.post_call (or the call is closed when none was recorded), timed separately ("post" rows);
   the pre-call numbers stay the headline decision latency.  The hook benchmark sends the result of every allowed
   call through a PostToolUse process as well.
2. Hook adapter end-to-end latency: 200 PreToolUse payloads piped through `py -3.11 -m harnex.hooks.claude_code`
   (fresh process each, as Claude Code does), wall-clock and the adapter's own latency_ms from HARNEX_LOG.
3. Checker time vs |E| and product size over all pairs (from results/rq1/rq1_pairs.csv), scatter.
4. Peak memory (tracemalloc) of the checker on the largest pair and of a 10k-step replay.

Output: results/rq4/{rq4_enforcer_latency.csv, rq4_hook_latency.csv, rq4_summary.md, rq4_metrics.json,
fig_rq4_*.pdf}. Seeded; re-running overwrites (cheap).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

import common as C
from harnex.enforcer import Enforcer
from harnex.harness import Call
from harnex.upgrade import check_upgrade

OUT = C.RESULTS / "rq4"


def pct(xs: list[float], q: float) -> float:
    if not xs:
        return float("nan")
    s = sorted(xs)
    i = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[i]


def stats(xs: list[float]) -> dict:
    return {"n": len(xs), "mean": statistics.fmean(xs) if xs else float("nan"), "p50": pct(xs, .5),
            "p95": pct(xs, .95), "p99": pct(xs, .99), "max": max(xs) if xs else float("nan")}


def workload(total: int) -> list[tuple[str, list[Call], list]]:
    """(bundle dir, session actions, session results) round-robin over domains until `total` steps (corpus results:
    common.corpus_results; generated runs: sampled results)."""
    per_dom = []
    for d in C.discover_domains():
        if d.corpus is not None:
            res = C.corpus_results(str(d.corpus))
            sess = [(s.actions, res[k]) for k, s in enumerate(C.load_corpus(str(d.corpus))) if s.actions]
            random.Random(C.stable_seed("rq4", d.name)).shuffle(sess)
        else:
            sess = C.random_conformant_runs_r(str(d.v1_dir), 200, C.stable_seed("rq4gen", d.name))
        if sess:
            per_dom.append((str(d.v1_dir), sess))
    out, n, i = [], 0, 0
    while n < total and per_dom:
        b, sess = per_dom[i % len(per_dom)]
        w, res = sess[(i // len(per_dom)) % len(sess)]
        out.append((b, w, res))
        n += len(w)
        i += 1
    return out


def _decide(enf: Enforcer, sid: str, a, r, rows: list, lat: list, lat_post: list, mode: str, b: str) -> None:
    """One step: the pre-call decision, then (allowed calls of bundles with post rules) the post-call hook with
    the step's result (or closing the call without one), each timed separately."""
    t = time.perf_counter_ns()
    d = enf.pre_tool_use(sid, a)
    dt = (time.perf_counter_ns() - t) / 1000.0
    lat.append(dt)
    rows.append({"mode": mode, "hook": "pre", "bundle": Path(b).parent.name, "tool": a.tool, "allow": int(d.allow),
                 "latency_us": dt})
    if not d.allow or not isinstance(a, Call) or not enf.mapping.post_rules:
        return
    t = time.perf_counter_ns()
    if r is None:
        enf.close_without_result(sid)
        ev = ""
    else:
        ev = enf.post_call(sid, a, r).event or ""
    dt = (time.perf_counter_ns() - t) / 1000.0
    lat_post.append(dt)
    rows.append({"mode": mode, "hook": "post" if r is not None else "post_no_result", "bundle": Path(b).parent.name,
                 "tool": a.tool, "allow": 1, "latency_us": dt, "outcome_event": ev})


def bench_enforcer(total: int, file_steps: int) -> tuple[list[dict], dict]:
    wl = workload(total)
    enfs: dict[str, Enforcer] = {}
    rows = []
    lat_mem: list[float] = []
    post_mem: list[float] = []
    sid = 0
    for b, w, res in wl:
        bb = C.bundle(b)
        enf = enfs.setdefault(b, Enforcer(bb.graph, bb.mapping, bb.harness))
        sid += 1
        s = f"s{sid}"
        for a, r in zip(w, res):
            _decide(enf, s, a, r, rows, lat_mem, post_mem, "memory", b)
        enf._sessions.pop(s, None)
        enf._locks.pop(s, None)
    lat_file: list[float] = []
    post_file: list[float] = []
    tmp = Path(tempfile.mkdtemp(prefix="harnex_rq4_"))
    try:
        fenfs: dict[str, Enforcer] = {}
        n = 0
        for b, w, res in wl:
            if n >= file_steps:
                break
            bb = C.bundle(b)
            enf = fenfs.setdefault(b, Enforcer(bb.graph, bb.mapping, bb.harness, state_dir=tmp))
            sid += 1
            for a, r in zip(w, res):
                _decide(enf, f"f{sid}", a, r, rows, lat_file, post_file, "file", b)
                n += 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    post_res_mem = [r["latency_us"] for r in rows if r["mode"] == "memory" and r.get("hook") == "post"]
    return rows, {"memory_us": stats(lat_mem), "file_us": stats(lat_file), "post_memory_us": stats(post_mem),
                  "post_file_us": stats(post_file), "post_with_result_memory_us": stats(post_res_mem),
                  "outcome_events_memory": sum(1 for r in rows if r["mode"] == "memory" and r.get("outcome_event"))}


def bench_hook(n: int) -> tuple[list[dict], dict]:
    """Pipe PreToolUse payloads through the hook adapter in a fresh interpreter each time."""
    rel = C.BENCH / "domains" / "tau2_airline" / "v1"
    if not C.is_bundle(rel):
        rel = C.BENCH / "examples" / "release" / "v1"
    corpus = C.corpus_for("tau2_airline") if "tau2_airline" in str(rel) else None
    if corpus:
        cres = C.corpus_results(str(corpus))
        acts = [(a, cres[k][i]) for k, s in enumerate(C.load_corpus(str(corpus))[:200]) for i, a in enumerate(s.actions)]
    else:
        acts = [x for w, rs in C.random_conformant_runs_r(str(rel), 50, 1) for x in zip(w, rs)]
    tmp = Path(tempfile.mkdtemp(prefix="harnex_hook_"))
    logp = tmp / "decisions.jsonl"
    env = dict(os.environ, HARNEX_BUNDLE=str(rel), HARNEX_STATE_DIR=str(tmp / "state"), HARNEX_LOG=str(logp))
    rows = []
    wall = []
    post_wall = []
    try:
        for k in range(n):
            a, res = acts[k % len(acts)]
            payload = {"hook_event_name": "PreToolUse", "session_id": f"hook-{k // 10}", "tool_name": a.tool,
                       "tool_input": a.args, "tool_use_id": f"t{k}", "cwd": str(tmp)}
            t = time.perf_counter()
            p = subprocess.run(["py", "-3.11", "-m", "harnex.hooks.claude_code"], input=json.dumps(payload),
                               capture_output=True, text=True, env=env, timeout=60)
            dt = (time.perf_counter() - t) * 1000
            wall.append(dt)
            try:
                dec = json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"]
            except Exception:
                dec = "error:" + (p.stderr or p.stdout)[:80]
            rows.append({"k": k, "hook": "PreToolUse", "tool": a.tool, "decision": dec, "wall_ms": dt})
            if dec == "allow" and res is not None:
                # the call's recorded result through the PostToolUse hook (fresh process, as Claude Code does)
                pp = dict(payload, hook_event_name="PostToolUse", tool_response=res.value)
                t = time.perf_counter()
                p = subprocess.run(["py", "-3.11", "-m", "harnex.hooks.claude_code"], input=json.dumps(pp),
                                   capture_output=True, text=True, env=env, timeout=60)
                dt = (time.perf_counter() - t) * 1000
                post_wall.append(dt)
                rows.append({"k": k, "hook": "PostToolUse", "tool": a.tool,
                             "decision": "ok" if p.returncode == 0 else f"exit {p.returncode}", "wall_ms": dt})
        internal, internal_post = [], []
        if logp.exists():
            for line in logp.read_text(encoding="utf-8").splitlines():
                try:
                    rec = json.loads(line)
                    v = rec.get("latency_ms")
                    if v is not None:
                        (internal_post if str(rec.get("hook", "")).startswith("Post") else internal).append(float(v))
                except Exception:
                    pass
        for r, v in zip([r for r in rows if r["hook"] == "PreToolUse"], internal):
            r["internal_ms"] = v
        for r, v in zip([r for r in rows if r["hook"] == "PostToolUse"], internal_post):
            r["internal_ms"] = v
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # interpreter start-up baseline
    base = []
    for _ in range(20):
        t = time.perf_counter()
        subprocess.run(["py", "-3.11", "-c", "pass"], capture_output=True)
        base.append((time.perf_counter() - t) * 1000)
    imp = []
    for _ in range(20):
        t = time.perf_counter()
        subprocess.run(["py", "-3.11", "-c", "import harnex.hooks.claude_code"], capture_output=True)
        imp.append((time.perf_counter() - t) * 1000)
    pre = [r for r in rows if r["hook"] == "PreToolUse"]
    return rows, {"bundle": str(rel.relative_to(C.ROOT)), "wall_ms": stats(wall), "internal_ms": stats(internal),
                  "post_wall_ms": stats(post_wall), "post_internal_ms": stats(internal_post),
                  "python_startup_ms": stats(base), "python_import_harnex_ms": stats(imp),
                  "decisions": {d: sum(r["decision"] == d for r in pre) for d in {r["decision"] for r in pre}}}


def checker_scatter() -> dict:
    rows = [r for r in C.read_csv(C.RESULTS / "rq1" / "rq1_pairs.csv") if not r.get("error")]
    if not rows:
        return {}
    plt = C.mpl()
    ev = [int(r["events_new"]) for r in rows]
    tf = [float(r["harnex_full_time_s"]) * 1000 for r in rows]
    ta = [float(r["harnex_time_s"]) * 1000 for r in rows]
    ps = [max(1, int(float(r["product_size"] or 0))) for r in rows]
    fig, axs = plt.subplots(1, 2, figsize=(6.5, 2.3))
    axs[0].scatter(ev, tf, s=9, color=C.PALETTE[0], label="full (product BFS)")
    axs[0].scatter(ev, ta, s=9, marker="^", color=C.PALETTE[1], label="default (fast path when applicable)")
    axs[0].set_yscale("log"); axs[0].set_xlabel("|E'| (events of G')"); axs[0].set_ylabel("checker time (ms)")
    axs[0].legend(frameon=False, fontsize=6)
    axs[1].scatter(ps, tf, s=9, color=C.PALETTE[2])
    axs[1].set_xscale("log"); axs[1].set_yscale("log"); axs[1].set_xlabel("product size (marking pairs)")
    axs[1].set_ylabel("checker time (ms)")
    fig.tight_layout(); fig.savefig(OUT / "fig_rq4_checker.pdf"); plt.close(fig)
    import numpy as np
    corr = float(np.corrcoef(np.log(ps), np.log(tf))[0, 1]) if len(rows) > 2 else float("nan")
    return {"pairs": len(rows), "time_full_ms": stats(tf), "time_default_ms": stats(ta),
            "product_size": stats([float(x) for x in ps]), "events_new": stats([float(x) for x in ev]),
            "log_corr_time_product": corr}


def memory() -> dict:
    out = {}
    pairs = C.discover_pairs()
    rows = {r["pair"]: r for r in C.read_csv(C.RESULTS / "rq1" / "rq1_pairs.csv") if not r.get("error")}
    if pairs:
        def size(p):
            r = rows.get(p.pid)
            return float(r["product_size"] or 0) if r else 0
        p = max(pairs, key=size)
        old, new, up = p.load()
        tracemalloc.start()
        t = time.perf_counter()
        rep = check_upgrade(old, new, up, full=True)
        dt = time.perf_counter() - t
        cur, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        out["checker_largest_pair"] = {"pair": p.pid, "product_size": rep.stats["product_size"],
                                       "peak_mb": peak / 2**20, "seconds": dt}
    wl = workload(10_000)
    tracemalloc.start()
    enfs = {}
    for k, (b, w, res) in enumerate(wl):
        bb = C.bundle(b)
        enf = enfs.setdefault(b, Enforcer(bb.graph, bb.mapping, bb.harness))
        C.replay(enf, w, results=res)
    cur, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    out["enforcer_replay_10k"] = {"peak_mb": peak / 2**20, "bundles": len(enfs)}
    return out


def certs_available() -> bool:
    """Certificates are part of the engine (harnex.refine.verify_certificate)."""
    import harnex.refine as _r
    return hasattr(_r, "verify_certificate")


def certificates() -> tuple[list[dict], dict]:
    """Certificate size / generation vs verification time over all pairs, and chained checks."""
    from harnex.upgrade import check_chain, load_bundle, load_upgrade
    rows = []
    for p in C.discover_pairs():
        try:
            old, new, up = p.load()
            rep = check_upgrade(old, new, up, full=True, certificate=True)
        except Exception as e:
            rows.append({"pair": p.pid, "error": f"{type(e).__name__}: {e}"[:200]})
            continue
        st = rep.stats
        rows.append({"pair": p.pid, "operator": p.operator, "classification": rep.classification,
                     "o3": rep.o3.holds, "product_size": st["product_size"],
                     "cert_pairs": st.get("cert_pairs"), "cert_bytes": st.get("cert_bytes"),
                     "cert_gen_seconds": st.get("cert_gen_seconds"), "cert_verify_seconds": st.get("cert_verify_seconds"),
                     "cert_verified": st.get("cert_verified"), "check_seconds_total": st["seconds_total"]})
    ok = [r for r in rows if r.get("cert_pairs") is not None]
    S: dict = {"pairs": len(rows), "with_certificate": len(ok),
               "verified": sum(bool(r["cert_verified"]) for r in ok),
               "cert_pairs": stats([float(r["cert_pairs"]) for r in ok]),
               "cert_bytes": stats([float(r["cert_bytes"]) for r in ok]),
               "gen_ms": stats([1000 * r["cert_gen_seconds"] for r in ok]),
               "verify_ms": stats([1000 * r["cert_verify_seconds"] for r in ok]),
               "verify_over_gen": stats([r["cert_verify_seconds"] / r["cert_gen_seconds"] for r in ok
                                         if r["cert_gen_seconds"]]),
               "errors": [r["pair"] for r in rows if r.get("error")]}
    # chains
    chains = []
    rel = C.BENCH / "examples" / "release"
    specs = [("release v1->v2->v3", [rel / "v1", rel / "v2", rel / "v3"],
              [rel / "upgrades" / "v1_to_v2.json", rel / "upgrades" / "v2_to_v3.json"])]
    for p in C.discover_pairs():
        if p.real:
            specs.append((p.pid, [p.old_dir, p.new_dir], [p.upgrade_path]))
    for name, bs, ups in specs:
        try:
            t = time.perf_counter()
            out = check_chain([load_bundle(b) for b in bs], [load_upgrade(u) for u in ups], against_reference=True,
                              certificate=True)
            dt = time.perf_counter() - t
            cc = out.get("composed_certificate", {})
            chains.append({"chain": name, "steps": len(ups), "all_conformant": out["all_conformant"],
                           "against_reference": ";".join(s.get("against_reference", {}).get("classification", "?")
                                                      for s in out["steps"]),
                           "composed_cert_verified": cc.get("verified"), "composed_cert_pairs": cc.get("pairs"),
                           "composed_cert_bytes": cc.get("bytes"), "seconds": dt})
        except Exception as e:
            chains.append({"chain": name, "error": f"{type(e).__name__}: {e}"[:200]})
    # CLI cross-check on the release chain (check-chain --against-reference)
    try:
        cmd = ["py", "-3.11", "-m", "harnex.cli", "check-chain", *map(str, specs[0][1]), "--upgrades",
               *map(str, specs[0][2]), "--against-reference", "--certs", "--format", "json"]
        pr = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        S["cli_release_chain_exit"] = pr.returncode
        try:
            S["cli_release_chain_all_conformant"] = json.loads(pr.stdout).get("all_conformant")
        except Exception:
            S["cli_release_chain_stdout"] = pr.stdout[:200] + pr.stderr[:200]
    except Exception as e:
        S["cli_release_chain_error"] = str(e)
    S["chains"] = chains
    return rows, S


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=100_000)
    ap.add_argument("--file-steps", type=int, default=5_000)
    ap.add_argument("--hook-calls", type=int, default=200)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    C.log("overhead start", "rq4")
    rows, enf_stats = bench_enforcer(a.steps, a.file_steps)
    import csv
    with open(OUT / "rq4_enforcer_latency.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["mode", "hook", "bundle", "tool", "allow", "latency_us", "outcome_event"])
        w.writeheader()
        for r in rows:
            w.writerow({k: C._fmt(v) for k, v in r.items()})
    hrows, hook_stats = bench_hook(a.hook_calls)
    with open(OUT / "rq4_hook_latency.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["k", "hook", "tool", "decision", "wall_ms", "internal_ms"])
        w.writeheader()
        for r in hrows:
            w.writerow({k: C._fmt(v) for k, v in r.items()})
    chk = checker_scatter()
    cert_rows, cert = ([], None)
    if certs_available():
        cert_rows, cert = certificates()
        with open(OUT / "rq4_certificates.csv", "w", newline="", encoding="utf-8") as fh:
            fl = list(dict.fromkeys(k for r in cert_rows for k in r))
            w = csv.DictWriter(fh, fieldnames=fl)
            w.writeheader()
            for r in cert_rows:
                w.writerow({k: C._fmt(v) for k, v in r.items()})
    mem = memory()
    # latency figure
    plt = C.mpl()
    import numpy as np
    mem_l = [r["latency_us"] for r in rows if r["mode"] == "memory" and r["hook"] == "pre"]
    file_l = [r["latency_us"] for r in rows if r["mode"] == "file" and r["hook"] == "pre"]
    post_l = [r["latency_us"] for r in rows if r["mode"] == "memory" and r["hook"] == "post"]
    fig, axs = plt.subplots(1, 2, figsize=(6.5, 2.2))
    for xs, col, lab in ((mem_l, C.PALETTE[0], "in-memory enforcer"), (file_l, C.PALETTE[1], "file-backed state"),
                         (post_l, C.PALETTE[4], "post-call (result), in-memory")):
        if xs:
            s = np.sort(xs)
            axs[0].plot(s, np.arange(1, len(s) + 1) / len(s), color=col, label=lab)
    axs[0].set_xscale("log"); axs[0].set_xlabel("check-and-execute latency (us)"); axs[0].set_ylabel("CDF")
    axs[0].legend(frameon=False, fontsize=6)
    hw = [r["wall_ms"] for r in hrows if r["hook"] == "PreToolUse"]
    if hw:
        s = np.sort(hw)
        axs[1].plot(s, np.arange(1, len(s) + 1) / len(s), color=C.PALETTE[2], label="hook end-to-end (wall)")
    hi = [r.get("internal_ms") for r in hrows if r.get("internal_ms") is not None and r["hook"] == "PreToolUse"]
    if hi:
        s = np.sort(hi)
        axs[1].plot(s, np.arange(1, len(s) + 1) / len(s), color=C.PALETTE[3], label="hook internal (latency_ms)")
    axs[1].set_xscale("log"); axs[1].set_xlabel("latency (ms)"); axs[1].legend(frameon=False, fontsize=6)
    fig.tight_layout(); fig.savefig(OUT / "fig_rq4_latency.pdf"); plt.close(fig)
    S = {"enforcer": enf_stats, "hook": hook_stats, "checker": chk, "memory": mem, "complete": C.bench_complete(),
         "certificates": cert}
    C.write_json(OUT / "rq4_metrics.json", S)
    e, f, hk = enf_stats["memory_us"], enf_stats["file_us"], hook_stats
    L = ["# Cost (Overhead Experiment of the Tool Paper)", "",
         ("Benchmark complete." if C.bench_complete() else "**PARTIAL: benchmark not complete when this ran.**"), "",
         f"Machine: {sys.platform}, Python {sys.version.split()[0]}, {os.cpu_count()} logical CPUs.", "",
         "## Enforcer check-and-execute latency (us per PreToolUse call)", "",
         C.md_table([dict(e, mode="in-memory"), dict(f, mode="file-backed (hook state dir)")],
                    ["mode", "n", "mean", "p50", "p95", "p99", "max"], 1), "",
         "## Post-call hook latency (us per allowed call: Enforcer.post_call with the recorded result, or closing the "
         "call when none was recorded)", "",
         C.md_table([dict(enf_stats["post_memory_us"], mode="in-memory, all"),
                     dict(enf_stats["post_with_result_memory_us"], mode="in-memory, with a result"),
                     dict(enf_stats["post_file_us"], mode="file-backed (hook state dir)")],
                    ["mode", "n", "mean", "p50", "p95", "p99", "max"], 1), "",
         f"Outcome events executed in the in-memory workload: {enf_stats['outcome_events_memory']}.", "",
         f"## Hook adapter end-to-end ({hk['wall_ms']['n']} calls, bundle {hk['bundle']}, fresh `py -3.11` process each)", "",
         C.md_table([dict(hk["wall_ms"], what="end-to-end wall (ms)"), dict(hk["internal_ms"], what="adapter internal latency_ms"),
                     dict(hk["post_wall_ms"], what="PostToolUse end-to-end wall (ms)"),
                     dict(hk["post_internal_ms"], what="PostToolUse adapter internal latency_ms"),
                     dict(hk["python_startup_ms"], what="bare `py -3.11 -c pass` (ms)"),
                     dict(hk["python_import_harnex_ms"], what="`import harnex.hooks.claude_code` (ms)")],
                    ["what", "n", "mean", "p50", "p95", "p99", "max"], 1), "",
         f"Decisions: {hk['decisions']}", "",
         "## Checker time vs size (all RQ1 pairs)", ""]
    if chk:
        L += [C.md_table([dict(chk["time_full_ms"], what="full check (ms)"), dict(chk["time_default_ms"], what="default check (ms)"),
                          dict(chk["product_size"], what="product size"), dict(chk["events_new"], what="events of G'")],
                         ["what", "n", "mean", "p50", "p95", "p99", "max"], 2), "",
              f"corr(log time, log product size) = {C.fmt(chk['log_corr_time_product'])}"]
    L += ["", "## Certificates (Section K)", ""]
    if cert is None:
        L.append("Not run: certificate support unavailable.")
    else:
        L += [f"Pairs: {cert['pairs']}, with a certificate (O3 holds, full product check): {cert['with_certificate']}, "
              f"verified: {cert['verified']}; errors: {cert['errors'] or 'none'}.", "",
              C.md_table([dict(cert["cert_pairs"], what="certificate size (#pairs)"),
                          dict(cert["cert_bytes"], what="certificate size (bytes)"),
                          dict(cert["gen_ms"], what="generation (full check) ms"),
                          dict(cert["verify_ms"], what="verification ms"),
                          dict(cert["verify_over_gen"], what="verify / generate time")],
                         ["what", "n", "mean", "p50", "p95", "p99", "max"], 3), "",
              "Chained checks (`check_chain(..., against_reference=True, certificate=True)`):", "",
              C.md_table(cert["chains"], ["chain", "steps", "all_conformant", "against_reference",
                                          "composed_cert_verified", "composed_cert_pairs", "composed_cert_bytes",
                                          "seconds", "error"]), "",
              f"CLI `harnex check-chain --against-reference --certs` on release v1->v2->v3: exit "
              f"{cert.get('cli_release_chain_exit')}, all_conformant={cert.get('cli_release_chain_all_conformant')}"]
    L += ["", "## Peak memory (tracemalloc)", "", "```", json.dumps(mem, indent=1), "```"]
    (OUT / "rq4_summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    C.log(f"overhead done: enforcer p50={e['p50']:.1f}us p99={e['p99']:.1f}us; hook p50={hk['wall_ms']['p50']:.0f}ms; "
          f"{time.time()-t0:.0f}s", "rq4")


if __name__ == "__main__":
    main()
