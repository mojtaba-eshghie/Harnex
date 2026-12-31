"""Shared helpers for the TIMED offline experiments (timed_rq1.py, timed_rq3.py, timed_rq4.py).

Timed reference specifications: bench/domains/<d>/v1t (v1 + timing constants, bench/scripts/build_timed.py); timed pairs:
bench/pairs/<d>/T_* (bench/scripts/gen_pairs.py --timed). Semantics: the timed DCR graphs of appendix/appendix.pdf.

Sessions are timed words of concrete actions: (actions, ts) with ts = None for corpus sessions (the corpora carry
no timestamps; the v1t reference specifications of the corpus domains use time_source "steps": one unit after every executed
event) and a list of synthetic timestamps for the generated runs of release / coding_agent (time_source
"timestamps", 60 s per unit).

Synthetic timestamps (generated runs): the seeded random policy of common.random_conformant_runs (same p_tau and
max_len; stop probability P_STOP = 0.05 instead of 0.3, because with 0.3 the generated release runs almost never
reach a rollout -- 0 of 300 runs deploy, so no deadline would ever be exercised), with the time step as one more choice: with probability P_TICK (when the time step is enabled
in G) one unit passes before the next action. Every action is stamped t0 + c*unit + j*1 ms, c = units elapsed, j
= index of the action within its unit, so floor((ts - ts_first)/unit) = c exactly (the enforcer's and the
migration replay's tick count). The run is validated by replaying it through the v1t enforcer under a fake clock
that follows the stamps (no denial, accepting at the end, no deadline missed).

Outcomes: every session carries its results (corpus: common.corpus_results, full turns text else result_summary;
generated runs: common.sample_result per call). treplay passes each allowed call's result through
Enforcer.post_call at the call's time; outcome events add no time step (R22), so in steps mode the word is
e TICK o (the enforcer ticks after the call event, the result arrives after that) -- the same word
harnex.enforcer.timed_word builds for the live monitor and for the migration replay.

Time convention (harnex.enforcer, one rule for the live monitor and the replay of a log): the origin of a session
is the clock value of its first hook, the time steps applied up to a hook at clock value t are
harnex.dcr.slot_of(t, origin, unit), and the observation time never goes back.  treplay reconstructs its model word
with the same slot_of; it does not have a time rule of its own.  Translated calls take their times from
Correspondence.translate_history (the only place where the time of a translated call is defined).

Replays are deterministic: the enforcer's clock is a fake clock set to the action's timestamp before every hook
(steps mode ignores it). Seeds are location independent (common._seed_path / stable_seed on repo-relative names).
"""
from __future__ import annotations

import functools
import json
import math
import random
from dataclasses import dataclass, field
from pathlib import Path

import common as C
from harnex.dcr import TICK, Graph, Marking, slot_of
from harnex.enforcer import Enforcer, Session

P_TICK = 0.3
P_STOP = 0.05           # untimed generator: 0.3 (see module doc)
T0 = 1_000_000.0           # base of the synthetic timestamps (any constant; only differences matter)
CAP = 300
OUT = C.ROOT / "results" / "timed"
TABLES = C.ROOT / "results" / "tables"
LOGS = {"offline": C.OFF / "LOG.md"}


def log(msg: str, tag: str = "timed") -> None:
    C.log(msg, tag)


class FakeClock:
    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


@dataclass
class TReplay:
    denied: list[int]
    reasons: list[str]
    events: list[str]                 # executed abstract events
    word: list[str]                   # executed events with the ticks the enforcer applied (model word)
    missed: list[str]                 # deadlines reported missed (deadline_missed)
    missed_at: int | None             # index of the action before which the first miss was reported
    marking: Marking
    accepting: bool
    session: Session | None = None
    model_errors: list[dict] = field(default_factory=list)   # outcome events that were not enabled (engine)

    @property
    def accepted_in_full(self) -> bool:
        return not self.denied and self.accepting and not self.missed


def v1t_dir(domain: str) -> Path:
    return C.BENCH / "domains" / domain / "v1t"


@functools.lru_cache(maxsize=None)
def bundle(path: str):
    return C.bundle(path)


def _ticks_applied(g: Graph, m: Marking, n: int) -> tuple[Marking, int, bool]:
    """Simulate Graph.advance: number of ticks applied while enabled; blocked=True if a deadline blocks."""
    k = 0
    for _ in range(n):
        if not g.tick_enabled(m):
            return m, k, True
        nm = g.tick(m)
        k += 1
        if nm == m:
            # stationary: the enforcer stops early; the remaining units are model ticks with no effect
            return m, n, False
        m = nm
    return m, k, False


_sid = [0]


def treplay(path: str, actions: list, ts: list | None, start: Session | None = None,
            start_time: float | None = None, results: list | None = None) -> TReplay:
    """Replay a timed action sequence through the enforcer of bundle `path` (denied steps are skipped).
    ``start`` is a session to continue from (a migrated session): it is copied with all its time fields (origin,
    observation time, time steps applied), so the continuation runs on the session's own grid.
    The model word (`word`) is reconstructed alongside: for timestamps, slot_of(now, origin, unit) minus the time
    steps already applied (ticks while enabled; the first blocked tick is a missed deadline, after which the word
    is cut); for steps, one tick after every executed call event. Consistency with the enforcer's marking is
    asserted.
    With ``results`` (aligned with ``actions``) the result of every allowed call passes Enforcer.post_call at the
    call's time (outcome events add no time step, R22): the word gets the outcome event after the call event (and
    after its tick in steps mode, which is where the enforcer applies it).  A non-enabled outcome event is applied
    anyway by the engine (model error); the consistency assertion is then skipped."""
    b = bundle(path)
    g = b.graph
    clk = FakeClock(ts[0] if ts else 0.0)
    enf = Enforcer(g, b.mapping, b.harness, clock=clk)
    _sid[0] += 1
    sid = f"t{_sid[0]}"
    if start is not None:
        s0 = start.copy()
        s0.session_id, s0.spec, s0.model_errors = sid, enf.spec_id, []
        if start_time is not None and s0.time_origin is None and s0.last_time is None:
            s0.time_origin = s0.observed = s0.last_time = start_time
        enf.put_session(s0)
    denied, reasons, evs, word, missed = [], [], [], [], []
    missed_at = None
    cut = False
    for k, a in enumerate(actions):
        now = ts[k] if ts else 0.0
        clk.t = now
        s = enf.session(sid)
        m_before, org, obs, done = s.marking, s.time_origin, s.observed, s.ticks
        d = enf.pre_tool_use(sid, a)
        if not cut and g.timed and g.time_source != "steps" and org is not None:
            n = slot_of(now if obs is None else max(now, obs), org, g.time_unit) - done
            if n > 0:
                _, applied, blocked = _ticks_applied(g, m_before, n)
                word += [TICK] * applied
                if blocked:
                    cut = True
        if not d.allow:
            denied.append(k)
            reasons.append(d.reason)
        elif d.event is not None:
            evs.append(d.event)
            if not cut:
                word.append(d.event)
                if g.timed and g.time_source == "steps":
                    if d.missed:              # the unit after the event was blocked by an expired deadline
                        cut = True
                    else:
                        word.append(TICK)
        if d.missed:
            missed += [x for x in d.missed if x not in missed]
            if missed_at is None:
                missed_at = k
            cut = True
        if d.allow and isinstance(a, C.Call):
            r = results[k] if results is not None and k < len(results) else None
            if r is None or not b.mapping.post_rules:        # the recorded call has returned: not left open
                enf.close_without_result(sid)
            else:
                dp = enf.post_call(sid, a, r)
                if dp.missed:
                    missed += [x for x in dp.missed if x not in missed]
                    if missed_at is None:
                        missed_at = k
                    cut = True
                if dp.event is not None and dp.event in g.index:
                    evs.append(dp.event)
                    if not cut:
                        word.append(dp.event)
    s = enf.session(sid)
    merr = list(s.model_errors)              # the replay session starts without the start session's errors
    if not cut and not merr:                  # consistency: the reconstructed word reaches the enforcer's marking
        if start is None:
            rp = g.replay(word)
            assert rp.ok and rp.marking == s.marking, (path, word, rp.reason)
    return TReplay(denied, reasons, evs, word, missed, missed_at, s.marking, g.accepting(s.marking), s, merr)


def timed_random_runs(path: str, n: int, seed: int, max_len: int | None = None, p_tau: float = 0.15,
                      p_stop: float = P_STOP, p_tick: float = P_TICK,
                      max_attempts: int = 50) -> list[tuple[list, list | None, list]]:
    """n random timed runs of G (bundle `path`) as concrete actions with synthetic timestamps (see module doc) and
    a sampled result per call (common.sample_result; its outcome event is executed in the walk at the call's
    time); each is accepted in full by the timed enforcer (no denial, accepting, no deadline missed).
    Returns (actions, timestamps or None, results) per run."""
    b = bundle(path)
    g = b.graph
    cat = C.catalog(path)
    rng = random.Random(seed)
    max_len = max_len or (2 * g.n + 6)
    steps_mode = g.time_source == "steps"
    unit = g.time_unit
    runs: list[tuple[list, list | None, list]] = []
    for _ in range(n * max_attempts):
        if len(runs) >= n:
            break
        m = g.m0
        w: list = []
        rs: list = []
        ts: list[float] = []
        c, j = 0, 0
        while len(w) < max_len:
            if g.accepting(m) and w and rng.random() < p_stop:
                break
            if not steps_mode and w and g.tick_enabled(m) and rng.random() < p_tick:
                m = g.tick(m)
                c += 1
                j = 0
                continue
            en = [e for e in g.enabled_events(m) if e != TICK and e in cat.by_event]
            if cat.tau and (rng.random() < p_tau or not en):
                a = rng.choice(cat.tau)
                w.append(a)
                ts.append(T0 + c * unit + j * 1e-3)
                j += 1
                r = C.sample_result(path, a, rng)
                rs.append(r)
                m, _ = C.apply_outcome(path, m, a, r)
                if not en:
                    break
                continue
            if not en:
                break
            e = rng.choice(en)
            a = rng.choice(cat.by_event[e])
            w.append(a)
            ts.append(T0 + c * unit + j * 1e-3)
            j += 1
            m = g.execute(m, e)
            r = C.sample_result(path, a, rng)
            rs.append(r)
            if steps_mode:
                if not g.tick_enabled(m):
                    break
                m = g.tick(m)
            m, _ = C.apply_outcome(path, m, a, r)       # the outcome step follows the call's time step
        if not w:
            continue
        rs += [None] * (len(w) - len(rs))
        tsl = None if steps_mode else ts
        if g.accepting(m) and treplay(path, w, tsl, results=rs).accepted_in_full:
            runs.append((w, tsl, rs))
    return runs


def v1t_accepted(domain: str, path: Path, corpus: Path) -> list[int]:
    """Indices of corpus sessions accepted in full by the timed reference specification (steps mode; no deadline missed)."""
    key = C.bundle_hash(path) + f"_{corpus.stat().st_size}_res{C._results_key(corpus)}"
    cp = C.CACHE / f"accepted_timed_{domain}_{path.name}_{key}.json"
    if cp.exists():
        return json.loads(cp.read_text())
    sess = C.load_corpus(str(corpus))
    res = C.corpus_results(str(corpus))
    idx = [k for k, s in enumerate(sess)
           if s.actions and treplay(str(path), s.actions, None, results=res[k]).accepted_in_full]
    C.CACHE.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(idx))
    return idx


def timed_sessions(domain: str, path: Path, n: int, purpose: str) -> tuple[list[tuple[list, list | None, list]], str]:
    """Up to n v1t-accepted timed sessions as (actions, timestamps or None, results): corpus sessions (steps mode,
    no timestamps; results from common.corpus_results) when the domain has a
    corpus, else seeded generated runs with synthetic timestamps and sampled results. `purpose` in {"b2", "rq3"} selects the seed and
    the selection rule (b2: shuffled prefix, nested in n; rq3: sorted seeded sample of at most n)."""
    corpus = C.corpus_for(domain, C.BENCH / "domains" / domain / "v1")
    if corpus is not None:
        acc = v1t_accepted(domain, path, corpus)
        if acc:
            sess = C.load_corpus(str(corpus))
            res = C.corpus_results(str(corpus))
            if purpose == "b2":
                order = list(acc)
                random.Random(C.stable_seed("tb2", domain, path.name)).shuffle(order)
                pick = order[:n]
            else:
                pick = sorted(random.Random(C.stable_seed("trq3", domain, path.name)).sample(acc, min(n, len(acc))))
            return [(sess[k].actions, None, res[k]) for k in pick], "corpus"
    seed = C.stable_seed("tgen" if purpose == "b2" else "trq3gen", domain, path.name)
    return timed_random_runs(str(path), n, seed), "generated"


def translate_ts(rho, actions: list, ts: list | None, harness):
    """rho(w) with timestamps: the time of every translated call as Correspondence.translate_history defines it
    (the result of a call is taken to arrive at the call's own time, as treplay delivers it)."""
    tr, _, ts2 = translate_tsr(rho, actions, ts, None, harness)
    return tr, ts2


def translate_tsr(rho, actions: list, ts: list | None, results: list | None, harness):
    """translate_ts with results: (translation, timestamps or None, translated results) -- the result rides on
    the carrier call of its segment; times and results both come from rho.translate_history."""
    times = None if ts is None else [(t, t) for t in ts]
    tr, res2, tms = rho.translate_history(list(actions), results, times, harness)
    return tr, (None if ts is None else [c for c, _ in tms]), res2


def is_timed_pair_dir(d: Path) -> bool:
    return d.name.startswith(C.TIMED_PREFIX)
