"""Migration of in-flight sessions (RQ2 of the full paper) under S0 (reset), S1 (copy-by-name), S2 (checked replay, ours),
S3 (unchecked history replay) and S4 (refuse unless identical).

For each pair (bench/pairs + real tau1->tau2 pairs) take sessions accepted in full by the pair's old bundle
(corpus sessions; cap 300 per domain, seeded; generated random conformant runs when there is no corpus), cut at
every point k = 1..|w| (after step k and its result), migrate with every strategy and judge the continuations the
migrated monitor admits.  How a cut is judged (history category, the two reference histories, what a violation is
at a cut whose history does not translate or whose interpretation does not match) is defined once in cut_eval.py
and used unchanged here, in rq3_exhaustive.py and in timed_rq3.py.

Observation time of a cut.  The old session is built through the enforcer under a logical clock that shows k at
step k (the pre-call hook and the post-call hook of step k both see k).  The cut is observed at the instant of
its last hook, so every strategy is run with now = k.  All upgrades of this experiment have untimed
specifications on both sides, so no number depends on the clock; it is fixed to make the logs reproducible.

Continuations (run through an enforcer for (H', G', mu') started from the migrated marking):
  own  = the session's own remaining steps w[k:] translated via rho;
  rand = a seeded random 5-step continuation; each step is drawn uniformly from the concrete v2 actions the
         migrated enforcer allows at that point (a permissive random agent).

Counters.  Every counter is kept per upgrade, strategy and history category (rq3_categories.csv); rq3_pairs.csv
holds the sums over the categories.  Unit: cuts.
  cuts, migrated, non_migratable (refused), refused_liveness (S2 code no_completion)
  silent_migration      the strategy continued although S2 refuses the cut (category other than fine)
  violations_admitted   observed violation: the own or the random continuation is a violation (cut_eval.judge);
                        _own / _rand: by continuation
  viol_old_side         of those, the old side fails (real old history, then eta of the continuation)
  viol_new_side         of those, the new side fails (u_t, then the continuation); viol_history: u_t itself is
                        not a run of G'
  new_side_unjudged     migrated cuts whose history does not translate (no u_t; old side only)
  unsafe_steps_admitted_own / _rand   the violation is a run condition (R), not only acceptance (L)
  obligations_lost / spurious_blocks  from enforcer.migrate, relative to delta(M0', u_t); defined when u_t is a
                        run of G' (replayable)
  spurious_block_own    a step of the own continuation is denied although S2's enforcer allows the whole of it
  not_live              the migrated marking has no reachable accepting marking (possible-completion failure of
                        the strategy's own state); deadlock_introduced: and the old marking had one
  ref_no_completion     cut-level: u_t is a run of G' and delta(M0', u_t) has no reachable accepting marking
                        (possible-completion failure of the reference, whatever the category)
  non_migratable_outcome  S2 refuses as non_replayable and the failing step is an outcome event
  replayable            cut-level: the history translates and u_t is a run of G'
  old_history_not_run   cut-level: alpha_mu(w, t) is not a run of G (0: the sessions are accepted by G)
  legacy_silent / legacy_trivial   cut-level flags of the earlier scripts (cut_eval.legacy_flags), kept so that
                        the earlier counts can be located in the categories; *_migrated: among migrated cuts
  legacy_migrated, legacy_violations_admitted, legacy_silent_migration   the same cut judged by the rule of the
                        scripts before the migration-time repair (cut_eval.legacy_violation: one word u on both
                        sides, calls mu' denies left out; S2 migrating whenever the history replays and a
                        completion exists).  They reproduce the earlier counts on the same cuts, so that every
                        difference can be attributed to a category (compare_migration.py).
  accepted_own / accepted_rand, model_errors_own   as before.
  violations_spec_error   among violations_admitted: cuts with a violating continuation inside which the monitor
                        reported a specification error (an outcome event applied by force).  Such a continuation
                        is not admitted in the strict sense of the formal record; it is judged and counted all the
                        same.  violations_spec_error_only: cuts whose every violating continuation is of this
                        kind, so violations_admitted - violations_spec_error_only are the cuts with a violating
                        continuation in which nothing was reported.
Outcomes: every session carries its results (common.corpus_results: turns text, else result_summary; generated
  runs: sampled results).  The v1 session is built through the enforcer with the post-call hook, so the migrated
  log carries results; migrate() translates them and S2's checked replay executes the outcome events.

Output: results/rq3/{rq3_pairs.csv (upgrade x strategy), rq3_categories.csv (upgrade x strategy x category),
rq3_summary.md, rq3_metrics.json, fig_rq3_*.pdf}.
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
import cut_eval as CE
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
           "viol_old_side", "viol_new_side", "viol_history", "new_side_unjudged",
           "unsafe_steps_admitted_own", "unsafe_steps_admitted_rand", "obligations_lost", "obligations_lost_events",
           "spurious_blocks", "spurious_blocks_events", "spurious_block_own", "deadlock_introduced", "not_live",
           "non_migratable", "refused_liveness", "silent_migration", "replayable", "accepted_own", "accepted_rand",
           "non_migratable_outcome", "model_errors_own", "violations_spec_error", "violations_spec_error_only",
           "ref_no_completion", "old_history_not_run",
           "legacy_silent", "legacy_trivial", "legacy_silent_migrated", "legacy_trivial_migrated",
           "legacy_migrated", "legacy_violations_admitted", "legacy_silent_migration"]
CATS = CE.CATS


class LogicalClock:
    """The clock of the old session in the untimed experiment: the step number (see the module text)."""
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t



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
    errs: list[dict] = []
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
            before = m
            m, o = C.apply_outcome(path, m, a, C.sample_result(path, a, rng))
            if o is not None:
                evs.append(o)
                if not g.enabled(before, o):         # applied by force: the monitor reports a specification error
                    errs.append({"kind": "outcome_not_enabled", "event": o})
    return C.Replay([], [], evs, m, g.accepting(m), errs)


def spec_error(model_errors) -> bool:
    """A specification error in the sense of the formal record: an outcome event that was applied by force."""
    return any(x.get("kind") == "outcome_not_enabled" for x in (model_errors or []))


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


def s4(r2, identical: bool, old_session):
    """S4 'refuse unless identical' (ETAS-style): continue (keep the old session and its marking) only if the v2
    bundle is byte-identical to v1 and rho is empty; otherwise refuse (code ``not_identical``).  Trivially sound."""
    import copy
    from harnex.enforcer import MIGRATED, MigrationResult
    if not identical:
        return MigrationResult("S4", "non_migratable", None, "quarantined: bundle changed", None,
                               replayable=r2.replayable, code="not_identical")
    r = copy.copy(r2)
    r.strategy, r.marking, r.status, r.code = "S4", old_session.marking, "migrated", MIGRATED
    r.session = old_session.copy()
    r.live = r2.live
    return r


def count_cut(c: Counter, r, ref: CE.CutRef, st: str, v1_live: bool, legacy: tuple[bool, bool],
              ref_live: bool | None) -> bool:
    """The counters of one cut and strategy that do not depend on a continuation.  Returns True when the strategy
    migrated the cut (its continuations are then judged by the caller)."""
    c["cuts"] += 1
    c["replayable"] += int(ref.u_run)
    c["old_history_not_run"] += int(not ref.old_strict)
    c["legacy_silent"] += int(legacy[0])
    c["legacy_trivial"] += int(legacy[1])
    c["ref_no_completion"] += int(ref_live is False)
    if r.status != "migrated":
        c["non_migratable"] += 1
        c["refused_liveness"] += int(r.status == "refused_liveness")
        c["non_migratable_outcome"] += int("(outcome event)" in (r.reason or ""))
        return False
    c["migrated"] += 1
    c["silent_migration"] += int(st != "S2" and ref.cat != CE.FINE)
    c["new_side_unjudged"] += int(not ref.translated)
    c["legacy_silent_migrated"] += int(legacy[0])
    c["legacy_trivial_migrated"] += int(legacy[1])
    c["legacy_migrated"] += 1
    c["legacy_silent_migration"] += int(st not in ("S2", "S4") and not (ref.u_run and ref_live))
    if r.obligations_lost:
        c["obligations_lost"] += 1
        c["obligations_lost_events"] += len(r.obligations_lost)
    if r.spurious_blocks:
        c["spurious_blocks"] += 1
        c["spurious_blocks_events"] += len(r.spurious_blocks)
    if not r.live:
        c["not_live"] += 1
        c["deadlock_introduced"] += int(v1_live)
    return True


def count_violation(c: Counter, d_own: CE.Verdict, d_rand: CE.Verdict, se_own: bool = False,
                    se_rand: bool = False) -> bool:
    """The observed-violation counters of one migrated cut from the verdicts on its two continuations.

    ``se_own`` / ``se_rand`` say whether the monitor reported a specification error (an outcome event applied by
    force) inside the judged continuation.  Such a continuation is not admitted in the strict sense of the formal
    record, but it is judged and counted like every other one.  ``violations_spec_error`` counts the cuts with a
    violating continuation of this kind, and ``violations_spec_error_only`` the cuts whose every violating
    continuation is of this kind (``violations_admitted`` minus this number are the cuts with a violating
    continuation in which nothing was reported)."""
    c["violations_spec_error"] += int((d_own.viol and se_own) or (d_rand.viol and se_rand))
    c["violations_spec_error_only"] += int((d_own.viol or d_rand.viol) and (se_own or not d_own.viol)
                                           and (se_rand or not d_rand.viol))
    c["violations_admitted_own"] += int(d_own.viol)
    c["unsafe_steps_admitted_own"] += int(d_own.viol and d_own.prefix)
    c["violations_admitted_rand"] += int(d_rand.viol)
    c["unsafe_steps_admitted_rand"] += int(d_rand.viol and d_rand.prefix)
    c["violations_admitted"] += int(d_own.viol or d_rand.viol)
    c["viol_old_side"] += int(d_own.old or d_rand.old)
    c["viol_new_side"] += int(d_own.new or d_rand.new)
    c["viol_history"] += int(d_own.history or d_rand.history)
    return d_own.viol or d_rand.viol


def rows_of(agg: dict, base: dict, metrics: list[str], strats: list[str]) -> tuple[list[dict], list[dict]]:
    """(upgrade x strategy rows, upgrade x strategy x category rows) from agg[strategy][category] counters."""
    rows, cat_rows = [], []
    for st in strats:
        tot = Counter()
        for cat in CATS:
            c = agg[st].get(cat)
            if not c:
                continue
            tot.update(c)
            cr = dict(base, strategy=st, category=cat)
            cr.update({m: c[m] for m in metrics})
            cat_rows.append(cr)
        r = dict(base, strategy=st)
        r.update({m: tot[m] for m in metrics})
        rows.append(r)
    return rows, cat_rows


def task(pid: str, domain: str, old_dir: str, new_dir: str, upath: str) -> dict:
    p_old, p_new = C.bundle(old_dir), C.bundle(new_dir)
    from harnex.upgrade import load_upgrade
    up = load_upgrade(upath)
    g, gp = p_old.graph, p_new.graph
    assert not g.timed and not gp.timed, "rq3_migration.py is the untimed experiment (timed pairs: timed_rq3.py)"
    eta = normalize_eta(gp, g, up.eta)
    engine_cls = check_upgrade(p_old, p_new, up).classification
    cls = "conformant" if engine_cls == "conformant_sampled" else engine_cls   # population A = O1-O4 hold
    sessions, src = sessions_for(domain, Path(old_dir))
    identical = C.bundle_hash(Path(old_dir)) == C.bundle_hash(Path(new_dir)) and not up.rho.rules \
        and not up.rho.agent_renames
    clk = LogicalClock()
    enf1 = Enforcer(g, p_old.mapping, p_old.harness, clock=clk)
    enf2 = Enforcer(gp, p_new.mapping, p_new.harness)
    cat2 = C.catalog(new_dir)
    agg = {s: defaultdict(Counter) for s in STRATS}      # strategy -> history category -> counters
    witnesses: list[dict] = []
    by_pos = {s: defaultdict(Counter) for s in STRATS}   # relative cut position decile -> counters
    for si, (w, wres) in enumerate(sessions):
        sid = f"m{si}"
        enf1.put_session(Session(sid, g.m0, spec=g.name))
        for k in range(1, len(w) + 1):
            # the cut follows step k and its result (post-call hook): the log has no open call
            clk.t = float(k)
            d, _ = C.feed(enf1, sid, w[k - 1], wres[k - 1])
            assert d.allow, "session must be accepted by v1"
            snap = enf1.session(sid).copy()
            now = clk.t                                   # observation time of the cut, the same for every strategy
            v1_live = C.accepting_reachable(g, snap.marking)
            tr_own, own_res = up.rho.translate_results(w[k:], wres[k:], None)
            own = tr_own.actions
            res = {st: migrate(snap, g, p_old.mapping, p_old.harness, gp, p_new.mapping, p_new.harness, up.rho,
                               up.eta, st, now=now) for st in ENGINE_STRATS}
            res["S4"] = s4(res["S2"], identical, snap)
            ref = CE.cut_ref(g, gp, res["S2"], res["S3"])
            assert ref.mg == snap.marking, "the old monitor's marking is not the forced replay of its history"
            legacy = CE.legacy_flags(g, gp, eta, ref)
            ref_live = C.accepting_reachable(gp, ref.mref) if ref.u_run else None
            lref = CE.legacy_ref(g, gp, eta, ref, ref_live)
            s2_own_ok = None
            if ref.cat == CE.FINE:
                s2_own_ok = not run_cont(enf2, res["S2"].marking, own, own_res).denied
            elif lref.s2_migrates:
                # the earlier S2 migrated this cut to delta(M0', u): its continuations, judged by the earlier rule
                c = agg["S2"][ref.cat]
                c["legacy_migrated"] += 1
                lo = run_cont(enf2, ref.mref, own, own_res)
                if lo.denied:
                    lv, lc = run_cont(enf2, ref.mref, own[:lo.denied[0]], own_res[:lo.denied[0]]).allowed_events, False
                else:
                    lv, lc = lo.allowed_events, lo.accepting
                lr = rand_cont(enf2, cat2, ref.mref, random.Random(C.stable_seed("rq3r", pid, si, k, "S2")), new_dir)
                c["legacy_violations_admitted"] += int(
                    CE.legacy_violation(g, gp, eta, lref, lv, lc)
                    or CE.legacy_violation(g, gp, eta, lref, lr.allowed_events, lr.accepting))
            dec = min(9, int(10 * (k - 1) / max(1, len(w))))
            for st, r in res.items():
                c = agg[st][ref.cat]
                bp = by_pos[st][dec]
                bp["cuts"] += 1
                if not count_cut(c, r, ref, st, v1_live, legacy, ref_live):
                    bp["non_migratable"] += 1
                    continue
                bp["silent_migration"] += int(st != "S2" and ref.cat != CE.FINE)
                # own continuation (with its results): admitted part = steps before the first denial
                ro = run_cont(enf2, r.marking, own, own_res)
                c["model_errors_own"] += int(bool(ro.model_errors))
                if not ro.denied:
                    c["accepted_own"] += 1
                    v_own, complete_own, se_own = ro.allowed_events, ro.accepting, spec_error(ro.model_errors)
                else:
                    if s2_own_ok:
                        c["spurious_block_own"] += 1
                    rp = run_cont(enf2, r.marking, own[:ro.denied[0]], own_res[:ro.denied[0]])
                    v_own, complete_own, se_own = rp.allowed_events, False, spec_error(rp.model_errors)
                d_own = CE.judge(ref, g, gp, p_old.mapping, eta, v_own, complete_own)
                # random continuation (every step admitted by construction)
                rng = random.Random(C.stable_seed("rq3r", pid, si, k, st))
                rr = rand_cont(enf2, cat2, r.marking, rng, new_dir)
                c["accepted_rand"] += int(rr.accepting)
                d_rand = CE.judge(ref, g, gp, p_old.mapping, eta, rr.allowed_events, rr.accepting)
                c["legacy_violations_admitted"] += int(
                    CE.legacy_violation(g, gp, eta, lref, v_own, complete_own)
                    or CE.legacy_violation(g, gp, eta, lref, rr.allowed_events, rr.accepting))
                if count_violation(c, d_own, d_rand, se_own, spec_error(rr.model_errors)):
                    bp["violations_admitted"] += 1
                    if st == "S2" and cls == "conformant" and len(witnesses) < 20:
                        dv = d_own if d_own.viol else d_rand
                        witnesses.append({"pair": pid, "session_index": si, "cut": k, "category": ref.cat,
                                          "u": ref.u, "alpha_old": ref.old_word,
                                          "continuation": v_own if d_own.viol else rr.allowed_events,
                                          "kind": "own" if d_own.viol else "random",
                                          "complete": complete_own if d_own.viol else rr.accepting,
                                          "fails": dv.why, "prefix_tools": [a.tool for a in w[:k]]})
        enf1._sessions.pop(sid, None)
        enf1._locks.pop(sid, None)
    base = {"pair": pid, "domain": domain, "classification": cls, "engine_class": engine_cls,
            "sessions": len(sessions), "session_source": src}
    rows, cat_rows = rows_of(agg, base, METRICS, STRATS)
    return {"rows": rows, "cat_rows": cat_rows, "witnesses": witnesses,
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
    plt = C.mpl_or_skip("RQ2 figures")
    if plt is None:
        return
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


FAILED: list[str] = []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=max(1, min(12, (os.cpu_count() or 2) - 2)))
    ap.add_argument("--fresh", action="store_true")
    C.add_shard_args(ap)
    a = ap.parse_args()
    global OUT, PARTS
    out = C.use_out(a)
    if out is not None:
        OUT, PARTS = out, out / "parts"
    OUT.mkdir(parents=True, exist_ok=True)
    PARTS.mkdir(parents=True, exist_ok=True)
    if a.fresh and not a.merge:
        for f in PARTS.iterdir():
            f.unlink()
    t0 = time.time()
    jobs = pair_tasks()
    if a.merge:
        C.require_parts(PARTS, [j[0] for j in jobs])
    todo = [j for j in C.take_shard(jobs, a) if not (PARTS / j[0]).exists()]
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
                FAILED.append(j[0])
                continue
            (PARTS / j[0]).write_text(json.dumps(res), encoding="utf-8")
            print(f"  done {j[0]} ({time.time()-t0:.0f}s)", flush=True)
    if a.shard is not None:
        C.log(f"migration shard {a.shard} of {a.of} done: {len(todo)} upgrades, {time.time()-t0:.0f}s", "rq3")
        return
    rows, cat_rows, bps, wits = [], [], [], []
    for j in jobs:
        f = PARTS / j[0]
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            rows += d["rows"]
            cat_rows += d["cat_rows"]
            bps.append(d["by_pos"])
            wits += d.get("witnesses", [])
    wf = (C.OFF if out is None else OUT) / "S2-VIOLATION-WITNESS.md"
    if wits:
        L = ["# S2 violation witnesses on CONFORMANT pairs (migration run stopped)", "",
             "Each: pair, session index (in the seeded v1-accepted sample), cut point k, history category, "
             "u = alpha_mu'(rho(w[:k])), the real old history alpha_mu(w[:k]), admitted continuation (abstract "
             "events), which membership fails (cut_eval.judge).", ""]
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
    cfields = fields[:5] + ["category"] + fields[5:]
    with open(OUT / "rq3_categories.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cfields)
        w.writeheader()
        for r in cat_rows:
            w.writerow(r)
    S = summarize(rows, bps)
    S["by_strategy_category"] = {}
    for st in STRATS:
        for cat in CATS:
            rs = [r for r in cat_rows if r["strategy"] == st and r["category"] == cat]
            if rs:
                S["by_strategy_category"][f"{st}|{cat}"] = {m: sum(int(r[m]) for r in rs) for m in METRICS}
    S["pairs"] = len(jobs)
    S["pairs_done"] = len(bps)
    S["complete"] = C.bench_complete()
    C.write_json(OUT / "rq3_metrics.json", S)
    cols = ["strategy", "cuts", "migrated", "violations_admitted", "violations_admitted_own",
            "violations_admitted_rand", "viol_old_side", "viol_new_side", "viol_history", "new_side_unjudged",
            "unsafe_steps_admitted_own", "unsafe_steps_admitted_rand",
            "obligations_lost", "spurious_blocks", "spurious_block_own", "deadlock_introduced", "not_live",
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
    L += ["", "## By history category (all pairs)", "",
          "History category = outcome code of checked replay on the cut (cut_eval.py); the categories are mutually "
          "exclusive and the rows of a strategy add up to its row above.", ""]
    tab4 = []
    for key, d in S["by_strategy_category"].items():
        st, cat = key.split("|")
        tab4.append(dict(d, strategy=st, category=cat))
    L.append(C.md_table(tab4, ["strategy", "category", "cuts", "migrated", "non_migratable", "silent_migration",
                               "violations_admitted", "viol_old_side", "viol_new_side", "viol_history",
                               "obligations_lost", "spurious_blocks", "not_live"]))
    (OUT / "rq3_summary.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    try:
        figures(S)
    except ImportError as e:                     # the figures need matplotlib and numpy; the numbers do not
        C.log(f"figures skipped ({e})", "rq3")
    s2 = S["by_strategy"]["S2"]
    C.log(f"migration done: {len(bps)} pairs; S2 violations_admitted={s2['violations_admitted']} non_migratable_rate="
          f"{C.fmt(s2['non_migratable_rate'])}; silent S3={S['by_strategy']['S3']['silent_migration']}; "
          f"{time.time()-t0:.0f}s", "rq3")


if __name__ == "__main__":
    main()
    if FAILED:  # a task that raised must fail the run, so that a scheduler does not record it as finished
        raise SystemExit(f"{len(FAILED)} task(s) failed: {FAILED[:5]}")
