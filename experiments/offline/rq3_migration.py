"""Migration of in-flight sessions (RQ2 of the full paper) under S0 (reset), S1 (copy-by-name), S2 (checked replay, ours) and
S3 (unchecked history replay) and S4 (refuse unless identical).

For each pair (bench/pairs + real tau1->tau2 pairs) take sessions accepted in full by the pair's old bundle
(corpus sessions; cap 300 per domain, seeded; generated random conformant runs when there is no corpus), cut at
every point k = 1..|w|, migrate with every strategy and compare against the canonical marking delta_G'(M0', u),
u = alpha_mu'(rho(w[:k])).

Continuations (run through an enforcer for (H', G', mu') started from the migrated marking):
  own  = the session's own remaining steps w[k:] translated via rho;
  rand = a seeded random 5-step continuation; each step is drawn uniformly from the concrete v2 actions the
         migrated enforcer allows at that point (a permissive random agent).
violations_admitted: continuation fully allowed AND Stop allowed (migrated marking accepting at the end) AND
  (u.v not in L(G') OR alpha_mu(w[:k]).eta(v) not in L(G)).
unsafe_steps_admitted (prefix-level, superset): continuation steps allowed although u.v is not a run of G' or the
  eta-projection is not a run of G.
obligations_lost / spurious_blocks: from enforcer.migrate (only defined when u is replayable).
spurious_block_own: a step of the own (v1-conformant) continuation denied by the migrated enforcer although S2's
  enforcer (canonical marking) allows the whole own continuation.
deadlock_introduced: status migrated, no accepting marking reachable from the migrated marking, although one is
  reachable from the v1 marking in G.
non_migratable (S2): status non_migratable or refused_liveness.  silent_migration (S0/S1/S3): status migrated
  although S2 refuses.
Outcomes: every session carries its results (common.corpus_results: turns text, else
  result_summary; generated runs: sampled results).  The v1 session is built through the enforcer with the post-call
  hook (cut k = after step k and its result), so the migrated log carries results; migrate() translates them
  (rho.translate_results) and S2's checked replay executes the outcome events -- a translated outcome event that
  is not enabled fails the replay (non_migratable; counted in non_migratable_outcome).  The own continuation is
  replayed with its translated results; the random continuation samples a result per call (outcome under mu').
  model_errors_own: migrated cuts whose own continuation hits an outcome event that is not enabled.

Output: results/rq3/{rq3_pairs.csv (pair x strategy), rq3_summary.md, rq3_metrics.json, fig_rq3_*.pdf}.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import common as C
from harnex.enforcer import Enforcer, Session, migrate
from harnex.refine import normalize_eta, project
from harnex.upgrade import check_upgrade

OUT = C.RESULTS / "rq3"
PARTS = OUT / "parts"
STRATS = ["S0", "S1", "S2", "S3", "S4"]
ENGINE_STRATS = ["S0", "S1", "S2", "S3"]
CAP = 300
RAND_LEN = 5
METRICS = ["cuts", "migrated", "violations_admitted_own", "violations_admitted_rand", "violations_admitted",
           "unsafe_steps_admitted_own", "unsafe_steps_admitted_rand", "violations_vs_old_history", "obligations_lost", "obligations_lost_events",
           "spurious_blocks", "spurious_blocks_events", "spurious_block_own", "deadlock_introduced", "not_live",
           "non_migratable", "refused_liveness", "silent_migration", "replayable", "accepted_own", "accepted_rand",
           "non_migratable_outcome", "model_errors_own"]


def sessions_for(domain: str, old_dir: Path) -> tuple[list[tuple[list, list]], str]:
    """Up to CAP v1-accepted sessions with their results: (actions, results) each (common.corpus_results for
    corpus sessions; sampled results for generated runs)."""
    corpus = C.corpus_for(domain, old_dir)
    if corpus is not None:
        acc = C.v1_accepted(domain, old_dir, corpus)
        if acc:
            rng = random.Random(C.stable_seed("rq3", domain, old_dir.name))
            pick = sorted(rng.sample(acc, min(CAP, len(acc))))
            sess = C.load_corpus(str(corpus))
            res = C.corpus_results(str(corpus))
            return [(sess[k].actions, res[k]) for k in pick], "corpus"
    return C.random_conformant_runs_r(str(old_dir), CAP, C.stable_seed("rq3gen", domain, old_dir.name)), "generated"


def run_cont(enf: Enforcer, start, actions, results=None) -> C.Replay:
    return C.replay(enf, actions, start=start, results=results)


def rand_cont(enf: Enforcer, cat: C.Catalog, start, rng: random.Random, path: str | None = None) -> C.Replay:
    """Seeded random continuation: each step a concrete v2 action the migrated enforcer allows (an enabled event's
    action or a tau action) with a sampled result whose outcome event (mu' post rules) is executed as well."""
    g = enf.graph
    m = start
    evs: list[str] = []
    for _ in range(RAND_LEN):
        en = [e for e in g.enabled_events(m) if e in cat.by_event]
        choices = en + (["<tau>"] if cat.tau else [])
        if not choices:
            break
        e = rng.choice(choices)
        if e == "<tau>":
            a = rng.choice(cat.tau)
        else:
            a = rng.choice(cat.by_event[e])
            m = g.execute(m, e)
            evs.append(e)
        if path is not None:
            m, o = C.apply_outcome(path, m, a, C.sample_result(path, a, rng))
            if o is not None:
                evs.append(o)
    return C.Replay([], [], evs, m, g.accepting(m))


def check_viol(gp, g, eta, u, v, complete: bool) -> tuple[bool, str]:
    """Membership check of an ADMITTED continuation v (abstract events) after the reference history u:
    prefix case  u.v in R(G') and eta(u.v) in R(G);
    complete case (continuation ends with an allowed `end`, i.e. the migrated marking is accepting)
                 additionally u.v in L(G') and eta(u.v) in L(G).
    Returns (violation, which membership fails)."""
    r1 = gp.replay(u + v)
    if not r1.ok:
        return True, "u.v not in R(G')"
    r2 = g.replay(project(u + v, eta))
    if not r2.ok:
        return True, "eta(u.v) not in R(G)"
    if complete:
        if not gp.accepting(r1.marking):
            return True, "u.v not in L(G')"
        if not g.accepting(r2.marking):
            return True, "eta(u.v) not in L(G)"
    return False, ""


def s4(r2, identical: bool, old_marking):
    """S4 'refuse unless identical' (ETAS-style): migrate (keep the marking) only if the v2 bundle is
    byte-identical to v1 and rho is empty; otherwise quarantine. Trivially sound."""
    import copy
    from harnex.enforcer import MigrationResult
    if not identical:
        return MigrationResult("S4", "non_migratable", None, "quarantined: bundle changed", None,
                               replayable=r2.replayable)
    r = copy.copy(r2)
    r.strategy, r.marking, r.status = "S4", old_marking, "migrated"
    r.live = r2.live
    return r


def task(pid: str, domain: str, old_dir: str, new_dir: str, upath: str) -> dict:
    p_old, p_new = C.bundle(old_dir), C.bundle(new_dir)
    from harnex.upgrade import load_upgrade
    up = load_upgrade(upath)
    g, gp = p_old.graph, p_new.graph
    eta = normalize_eta(gp, g, up.eta)
    engine_cls = check_upgrade(p_old, p_new, up).classification
    cls = "conformant" if engine_cls == "conformant_sampled" else engine_cls   # population A = O1-O4 hold
    sessions, src = sessions_for(domain, Path(old_dir))
    identical = C.bundle_hash(Path(old_dir)) == C.bundle_hash(Path(new_dir)) and not up.rho.rules         and not up.rho.agent_renames
    enf1 = Enforcer(g, p_old.mapping, p_old.harness)
    enf2 = Enforcer(gp, p_new.mapping, p_new.harness)
    cat2 = C.catalog(new_dir)
    agg = {s: Counter() for s in STRATS}
    witnesses: list[dict] = []
    by_pos = {s: defaultdict(Counter) for s in STRATS}   # relative cut position decile -> counters
    for si, (w, wres) in enumerate(sessions):
        sid = f"m{si}"
        enf1.put_session(Session(sid, g.m0, spec=g.name))
        for k in range(1, len(w) + 1):
            # the cut follows step k and its result (post-call hook): the log has no open call
            d, _ = C.feed(enf1, sid, w[k - 1], wres[k - 1])
            assert d.allow, "session must be accepted by v1"
            s = enf1.session(sid)
            snap = Session(s.session_id, s.marking, [dict(x) for x in s.log], spec=g.name,
                           model_errors=list(s.model_errors))
            hist_old = p_old.mapping.alpha(snap.actions(), p_old.harness, snap.results()).events
            v1_live = C.accepting_reachable(g, snap.marking)
            tr_own, own_res = up.rho.translate_results(w[k:], wres[k:], None)
            own = tr_own.actions
            res = {st: migrate(snap, g, p_old.mapping, p_old.harness, gp, p_new.mapping, p_new.harness, up.rho,
                               up.eta, st) for st in ENGINE_STRATS}
            res["S4"] = s4(res["S2"], identical, snap.marking)
            s2_ok = res["S2"].status == "migrated"
            s2_own_ok = None
            if s2_ok:
                s2_own_ok = not run_cont(enf2, res["S2"].marking, own, own_res).denied
            dec = min(9, int(10 * (k - 1) / max(1, len(w))))
            for st, r in res.items():
                c = agg[st]
                c["cuts"] += 1
                c["replayable"] += int(bool(r.replayable))
                if r.status != "migrated":
                    c["non_migratable"] += 1
                    if r.status == "refused_liveness":
                        c["refused_liveness"] += 1
                    if "(outcome event)" in (r.reason or ""):     # u fails at an outcome event (engine reason)
                        c["non_migratable_outcome"] += 1
                    by_pos[st][dec]["non_migratable"] += 1
                    by_pos[st][dec]["cuts"] += 1
                    continue
                c["migrated"] += 1
                by_pos[st][dec]["cuts"] += 1
                if st not in ("S2", "S4") and not s2_ok:
                    c["silent_migration"] += 1
                    by_pos[st][dec]["silent_migration"] += 1
                if r.obligations_lost:
                    c["obligations_lost"] += 1
                    c["obligations_lost_events"] += len(r.obligations_lost)
                if r.spurious_blocks:
                    c["spurious_blocks"] += 1
                    c["spurious_blocks_events"] += len(r.spurious_blocks)
                if not r.live:
                    c["not_live"] += 1
                    if v1_live:
                        c["deadlock_introduced"] += 1
                if r.abstract_new:
                    u = list(r.abstract_new)
                else:
                    tr_h, res_h = up.rho.translate_results(snap.actions(), snap.results(), None)
                    u = p_new.mapping.alpha(tr_h.actions, p_new.harness, res_h).events
                # own continuation (with its results): admitted part = steps before the first denial
                ro = run_cont(enf2, r.marking, own, own_res)
                c["model_errors_own"] += int(bool(ro.model_errors))
                if not ro.denied:
                    c["accepted_own"] += 1
                    v_own, complete_own = ro.allowed_events, ro.accepting
                else:
                    if s2_own_ok:
                        c["spurious_block_own"] += 1
                    rp = run_cont(enf2, r.marking, own[:ro.denied[0]], own_res[:ro.denied[0]])
                    v_own, complete_own = rp.allowed_events, False
                viol, why = check_viol(gp, g, eta, u, v_own, complete_own)
                c["violations_admitted_own"] += int(viol)
                c["unsafe_steps_admitted_own"] += int(viol and "R(" in why)
                # against the real old history alpha_mu(w[:k]) instead of eta(u) (differs when u is not replayable)
                rh = g.replay(hist_old + project(v_own, eta))
                c["violations_vs_old_history"] += int(not rh.ok or (complete_own and not g.accepting(rh.marking)))
                # random continuation (every step admitted by construction)
                rng = random.Random(C.stable_seed("rq3r", pid, si, k, st))
                rr = rand_cont(enf2, cat2, r.marking, rng, new_dir)
                c["accepted_rand"] += int(rr.accepting)
                viol_r, why_r = check_viol(gp, g, eta, u, rr.allowed_events, rr.accepting)
                c["violations_admitted_rand"] += int(viol_r)
                c["unsafe_steps_admitted_rand"] += int(viol_r and "R(" in why_r)
                c["violations_admitted"] += int(viol or viol_r)
                if viol or viol_r:
                    by_pos[st][dec]["violations_admitted"] += 1
                    if st == "S2" and cls == "conformant" and len(witnesses) < 20:
                        witnesses.append({"pair": pid, "session_index": si, "cut": k, "u": u,
                                          "continuation": v_own if viol else rr.allowed_events,
                                          "kind": "own" if viol else "random",
                                          "complete": complete_own if viol else rr.accepting,
                                          "fails": why if viol else why_r,
                                          "prefix_tools": [a.tool for a in w[:k]]})
        enf1._sessions.pop(sid, None)
        enf1._locks.pop(sid, None)
    rows = []
    for st in STRATS:
        r = {"pair": pid, "domain": domain, "classification": cls, "engine_class": engine_cls, "strategy": st, "sessions": len(sessions),
             "session_source": src}
        r.update({m: agg[st][m] for m in METRICS})
        rows.append(r)
    return {"rows": rows, "witnesses": witnesses,
            "by_pos": {st: {str(d): dict(c) for d, c in by_pos[st].items()} for st in STRATS}}


def pair_tasks() -> list[tuple]:
    out = []
    for p in C.discover_pairs():
        hsh = hashlib.sha256()
        for f in [p.upgrade_path] + [d / n for d in (p.old_dir, p.new_dir)
                                     for n in ("harness.json", "spec.dcr.json", "mapping.json")]:
            hsh.update(f.read_bytes())
        tag = p.pid.replace("/", "_").replace(":", "_")
        out.append((f"{tag}__{hsh.hexdigest()[:12]}.json",
                    (p.pid, p.domain, str(p.old_dir), str(p.new_dir), str(p.upgrade_path))))
    return out


def summarize(rows: list[dict], by_pos_all: list[dict]) -> dict:
    S: dict = {"by_strategy": {}, "by_strategy_class": {}, "by_domain": {}}
    def tot(rs):
        c = Counter()
        for r in rs:
            for m in METRICS:
                c[m] += int(r[m])
        d = dict(c)
        cuts = max(1, c["cuts"])
        mig = max(1, c["migrated"])
        d.update({"violations_admitted_rate": c["violations_admitted"] / mig,
                  "obligations_lost_rate": c["obligations_lost"] / mig,
                  "spurious_blocks_rate": c["spurious_blocks"] / mig,
                  "spurious_block_own_rate": c["spurious_block_own"] / mig,
                  "deadlock_introduced_rate": c["deadlock_introduced"] / mig,
                  "non_migratable_rate": c["non_migratable"] / cuts,
                  "silent_migration_rate": c["silent_migration"] / cuts,
                  "replayable_rate": c["replayable"] / cuts})
        return d
    for st in STRATS:
        S["by_strategy"][st] = tot([r for r in rows if r["strategy"] == st])
        for cl in sorted({r["classification"] for r in rows}):
            S["by_strategy_class"][f"{st}|{cl}"] = tot([r for r in rows if r["strategy"] == st and r["classification"] == cl])
        for dom in sorted({r["domain"] for r in rows}):
            S["by_domain"][f"{dom}|{st}"] = tot([r for r in rows if r["strategy"] == st and r["domain"] == dom])
    pos = {st: defaultdict(Counter) for st in STRATS}
    for bp in by_pos_all:
        for st in STRATS:
            for d, c in bp.get(st, {}).items():
                pos[st][int(d)].update(c)
    S["by_position"] = {st: {d: dict(pos[st][d]) for d in sorted(pos[st])} for st in STRATS}
    return S


def figures(S: dict) -> None:
    plt = C.mpl()
    import numpy as np
    mets = ["violations_admitted_rate", "obligations_lost_rate", "spurious_blocks_rate", "deadlock_introduced_rate",
            "silent_migration_rate", "non_migratable_rate"]
    lab = ["violations\nadmitted", "obligations\nlost", "spurious\nblocks", "deadlock\nintroduced",
           "silent\nmigration", "non-\nmigratable"]
    fig, ax = plt.subplots(figsize=(6.5, 2.4))
    x = np.arange(len(mets))
    for k, st in enumerate(STRATS):
        vals = [S["by_strategy"][st].get(m, 0) for m in mets]
        ax.bar(x + (k - 2) * 0.16, vals, 0.16, label=st, color=C.PALETTE[k])
    ax.set_xticks(x, lab); ax.set_ylabel("fraction of cut points"); ax.legend(ncol=4, frameon=False)
    fig.tight_layout(); fig.savefig(OUT / "fig_rq3_strategies.pdf"); plt.close(fig)
    fig, ax = plt.subplots(figsize=(3.3, 2.2))
    for k, st in enumerate(STRATS):
        bp = S["by_position"][st]
        xs = sorted(bp)
        if st in ("S2", "S4"):
            ys = [bp[d].get("non_migratable", 0) / max(1, bp[d].get("cuts", 0)) for d in xs]
            ax.plot([(d + 0.5) / 10 for d in xs], ys, marker="o", ms=3, color=C.PALETTE[k], label=f"{st} non-migratable")
        else:
            ys = [bp[d].get("silent_migration", 0) / max(1, bp[d].get("cuts", 0)) for d in xs]
            ax.plot([(d + 0.5) / 10 for d in xs], ys, marker="^", ms=3, color=C.PALETTE[k], label=f"{st} silent")
    ax.set_xlabel("relative cut position k/|w|"); ax.set_ylabel("fraction of cuts"); ax.legend(frameon=False, fontsize=6)
    fig.tight_layout(); fig.savefig(OUT / "fig_rq3_position.pdf"); plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=max(1, min(12, (os.cpu_count() or 2) - 2)))
    ap.add_argument("--fresh", action="store_true")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    PARTS.mkdir(parents=True, exist_ok=True)
    if a.fresh:
        for f in PARTS.iterdir():
            f.unlink()
    t0 = time.time()
    jobs = pair_tasks()
    todo = [j for j in jobs if not (PARTS / j[0]).exists()]
    C.log(f"migration start: {len(jobs)} pairs, {len(todo)} to run", "rq3")
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(task, *j[1]): j for j in todo}
        for f in as_completed(futs):
            j = futs[f]
            try:
                res = f.result()
            except Exception as e:
                import traceback
                C.log(f"migration task {j[0]} failed: {type(e).__name__}: {e} {traceback.format_exc(limit=2)}", "rq3")
                continue
            (PARTS / j[0]).write_text(json.dumps(res), encoding="utf-8")
            print(f"  done {j[0]} ({time.time()-t0:.0f}s)", flush=True)
    rows, bps, wits = [], [], []
    for j in jobs:
        f = PARTS / j[0]
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            rows += d["rows"]
            bps.append(d["by_pos"])
            wits += d.get("witnesses", [])
    wf = C.OFF / "S2-VIOLATION-WITNESS.md"
    if wits:
        L = ["# S2 violation witnesses on CONFORMANT pairs (migration run stopped)", "",
             "Each: pair, session index (in the seeded v1-accepted sample), cut point k, u = alpha_mu'(rho(w[:k])), "
             "admitted continuation (abstract events), which membership fails.", ""]
        L += [f"- `{json.dumps(x)}`" for x in wits]
        wf.write_text(chr(10).join(L) + chr(10), encoding="utf-8")
        C.log(f"migration STOPPED: {len(wits)} S2 violation witnesses on conformant pairs -> {wf}", "rq3")
        sys.exit(3)
    elif wf.exists():
        wf.unlink()
    import csv
    fields = ["pair", "domain", "classification", "engine_class", "strategy", "sessions", "session_source"] + METRICS
    with open(OUT / "rq3_pairs.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    S = summarize(rows, bps)
    S["pairs"] = len(jobs)
    S["pairs_done"] = len(bps)
    S["complete"] = C.bench_complete()
    C.write_json(OUT / "rq3_metrics.json", S)
    cols = ["strategy", "cuts", "migrated", "violations_admitted", "violations_admitted_own",
            "violations_admitted_rand", "unsafe_steps_admitted_own", "unsafe_steps_admitted_rand", "violations_vs_old_history",
            "obligations_lost", "spurious_blocks", "spurious_block_own", "deadlock_introduced",
            "non_migratable", "refused_liveness", "non_migratable_outcome", "silent_migration", "model_errors_own"]
    rates = ["strategy", "violations_admitted_rate", "obligations_lost_rate", "spurious_blocks_rate",
             "spurious_block_own_rate", "deadlock_introduced_rate", "non_migratable_rate", "silent_migration_rate",
             "replayable_rate"]
    tab = [dict(S["by_strategy"][st], strategy=st) for st in STRATS]
    L = ["# Migration of In-Flight Sessions (RQ2 of the Full Paper)", "",
         ("Benchmark complete." if C.bench_complete() else "**PARTIAL: benchmark not complete when this ran.**"), "",
         f"Pairs: {S['pairs_done']}/{S['pairs']}; sessions per pair: up to {CAP} v1-accepted sessions (seeded); "
         f"cut points k = 1..|w|; random continuation length {RAND_LEN}.", "",
         "## Counts (all pairs)", "", C.md_table(tab, cols), "", "## Rates", "",
         "(violations/obligations/spurious/deadlock: per migrated cut; non_migratable/silent: per cut)", "",
         C.md_table(tab, rates), "", "## By upgrade classification", ""]
    tab2 = []
    for key, d in S["by_strategy_class"].items():
        st, cl = key.split("|")
        tab2.append(dict(d, strategy=st, classification=cl))
    tab2.sort(key=lambda r: (r["classification"], r["strategy"]))
    L.append(C.md_table(tab2, ["classification", "strategy", "cuts", "violations_admitted", "obligations_lost",
                               "spurious_blocks", "deadlock_introduced", "non_migratable", "silent_migration"]))
    L += ["", "## By domain", ""]
    tab3 = []
    for key, d in S["by_domain"].items():
        dom, st = key.split("|")
        tab3.append(dict(d, strategy=st, domain=dom))
    L.append(C.md_table(tab3, ["domain", "strategy", "cuts", "violations_admitted", "obligations_lost",
                               "spurious_blocks", "deadlock_introduced", "non_migratable", "silent_migration"]))
    (OUT / "rq3_summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    figures(S)
    s2 = S["by_strategy"]["S2"]
    C.log(f"migration done: {len(bps)} pairs; S2 violations_admitted={s2['violations_admitted']} non_migratable_rate="
          f"{C.fmt(s2['non_migratable_rate'])}; silent S3={S['by_strategy']['S3']['silent_migration']}; "
          f"{time.time()-t0:.0f}s", "rq3")


if __name__ == "__main__":
    main()
