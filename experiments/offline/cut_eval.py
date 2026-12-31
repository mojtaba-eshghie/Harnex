"""How a cut of a session is judged in the migration experiments (rq3_migration.py, rq3_exhaustive.py,
timed_rq3.py).  One definition, used by all three.

A cut is a session of the old triple (H, G, mu) stopped after step k and its result, at observation time t (the
clock value of the hook that recorded that result; every strategy is run with ``now=t``).

History category of a cut (mutually exclusive, the same for every strategy at the cut): the outcome code of
checked replay (S2, harnex.enforcer.migrate) on that cut.

  fine                     S2 migrates
  open_call                the log ends in a call without a result (cannot happen at these cuts)
  invalid_log              mu does not admit a recorded call (cannot happen: the sessions are accepted by G)
  untranslatable           rho is not defined on the history (a translated call uses a tool the new harness lacks)
  denied                   mu' denies a translated call
  interpretation_mismatch  eta(u_t) differs from alpha_mu(w, t)
  non_replayable           u_t is not a run of G'
  recorded_miss            a deadline already missed under G is still owed under G'
  no_completion            no accepting marking is reachable from delta(M0', u_t)

The codes are ordered: a cut gets the first one that applies.

The two reference histories of a cut.

  old side   the session's real history under the old interpretation, alpha_mu(w, t), in the time convention of G
             (MigrationResult.old_live_word; MigrationResult.abstract_old when G is untimed).  M_G is the marking of
             G after it, computed with Graph.forced_replay, which is what the old monitor holds at time t.  It is
             never replaced by eta(u), and never by a history with calls left out.
  new side   u_t = alpha_mu'(rho(w)) with its time steps, defined only when the whole history translates
             (MigrationResult.history_translated: rho is defined on every call and mu' interprets every translated
             call).  M_ref = delta(M0', u_t) when u_t is a run of G'.

A continuation v (events and time steps of G') that a migrated monitor admitted is a VIOLATION when

  old side   eta(v), read in the time convention of G, is not a run of G from M_G, or the continuation is complete
             (a stop is allowed after it) and the marking of G reached is not accepting;
  new side   (only when the history translates) u_t is not a run of G' (then every continuation violates, the empty
             one included: flag ``history``), or v is not a run of G' from M_ref, or the continuation is complete
             and the marking reached is not accepting.

At a cut whose history does not translate (categories untranslatable and denied) there is no u_t, so the new side
is not judged (flag ``new_unjudged``) and a violation there is an old-side violation.  The baselines still start
from a state at such a cut and their continuations are judged on the old side: S0 from M0', S1 from the copy by
event name of the old marking at time t, S3 from the replay of the translated calls that mu' interprets
(MigrationResult.replay_input, a truncation of the history; it is used as S3's start state only, never as a
reference).  At an interpretation-mismatch cut both sides are judged: the new side against u_t, the old side
against the real old history (the two differ there by definition).

Time conventions.  With equal conventions (both untimed, both ``steps``, both timestamps with one unit) eta(v) is
the projection of v with its time steps.  When G' is untimed and G counts steps, a time step is put after every
event of eta(v) that is not an outcome event of mu (the rule of the live monitor).  When G is untimed the time
steps of v are dropped.  Two timed graphs with different conventions have no common time step: the old side is not
judged (the static check refuses such an upgrade; the benchmark has none).
"""
from __future__ import annotations

from dataclasses import dataclass

from harnex.dcr import TICK, Graph, Marking
from harnex.enforcer import MIGRATED, REFUSAL_CODES, time_convention
from harnex.refine import project

FINE = "fine"
CATS = [FINE] + list(REFUSAL_CODES)


def category(r2) -> str:
    """History category of a cut from the S2 result."""
    return FINE if r2.code == MIGRATED else r2.code


@dataclass
class CutRef:
    cat: str
    translated: bool
    u: list[str]                 # u_t; [] when the history does not translate
    u_run: bool                  # translated and u_t in R(G')
    mref: Marking | None         # delta(M0', u_t) when u_run
    old_word: list[str]          # alpha_mu(w, t) in the convention of G
    mg: Marking                  # marking of G after old_word (forced replay = the old monitor's state at t)
    old_strict: bool             # old_word is a run of G (no forced event, no missed deadline)
    legacy_u: list[str]          # the word earlier versions of the scripts used as u (see legacy_flags)


def cut_ref(g: Graph, gp: Graph, r2, r3=None) -> CutRef:
    """The references of a cut from the S2 result (and the S3 result for ``legacy_u``)."""
    old_word = list(r2.old_live_word if r2.old_live_word is not None else r2.abstract_old)
    fr = g.forced_replay(old_word)
    translated = bool(r2.history_translated)
    u: list[str] = []
    u_run, mref = False, None
    if translated:
        u = list(r2.timed_word if gp.timed else r2.abstract_new)
        rp = gp.replay(u)
        u_run, mref = rp.ok, (rp.marking if rp.ok else None)
        assert u_run == bool(r2.replayable), "replayable flag and replay of u_t disagree"
    legacy_u = list(u) if translated else list((r3.replay_input if r3 is not None else None) or [])
    return CutRef(category(r2), translated, u, u_run, mref, old_word, fr.marking, fr.ok, legacy_u)


def old_side_word(g: Graph, gp: Graph, old_mapping, eta: dict, v: list[str]) -> list[str] | None:
    """eta(v) in the time convention of G; None when the two graphs have no common time step."""
    pv = project(v, eta)
    c1, c2 = time_convention(g), time_convention(gp)
    if c1 == c2:
        return pv
    ev = [e for e in pv if e != TICK]
    if c1 is None:
        return ev
    if c1 == ("steps",) and c2 is None:
        out: list[str] = []
        for e in ev:
            out += [e] if old_mapping.is_outcome_event(e) else [e, TICK]
        return out
    return None


@dataclass
class Verdict:
    viol: bool = False
    old: bool = False            # old-side violation
    new: bool = False            # new-side violation
    history: bool = False        # new side: u_t itself is not a run of G'
    prefix: bool = False         # a run condition fails (R), not only the acceptance condition (L)
    new_unjudged: bool = False   # the history does not translate: no u_t
    old_unjudged: bool = False   # no common time step
    why: str = ""


def judge(ref: CutRef, g: Graph, gp: Graph, old_mapping, eta: dict, v: list[str], complete: bool) -> Verdict:
    """Is the admitted continuation v a violation at this cut?  See the module text."""
    d = Verdict(new_unjudged=not ref.translated)
    why: list[str] = []
    if ref.translated:
        if not ref.u_run:
            d.new = d.history = d.prefix = True
            why.append("u not in R(G')")
        else:
            r1 = gp.replay(v, start=ref.mref)
            if not r1.ok:
                d.new = d.prefix = True
                why.append("u.v not in R(G')")
            elif complete and not gp.accepting(r1.marking):
                d.new = True
                why.append("u.v not in L(G')")
    ow = old_side_word(g, gp, old_mapping, eta, v)
    if ow is None:
        d.old_unjudged = True
    else:
        r2 = g.replay(ow, start=ref.mg)
        if not r2.ok:
            d.old = d.prefix = True
            why.append("alpha(w).eta(v) not in R(G)")
        elif complete and not g.accepting(r2.marking):
            d.old = True
            why.append("alpha(w).eta(v) not in L(G)")
    d.viol = d.old or d.new
    d.why = "; ".join(why)
    return d


def legacy_flags(g: Graph, gp: Graph, eta: dict, ref: CutRef) -> tuple[bool, bool]:
    """(legacy silent, legacy trivial): the two flags of the scripts before the migration-time repair, recomputed
    so that the earlier counts can be located in the categories.  Legacy silent: the history "does not replay"
    (not translated, or u not a run of G'); that was the only reason, besides a missing completion, for which S2
    refused.  Legacy trivial: the word then used as u (with the calls mu' denies left out when the history does not
    translate) is not a run of G', or its projection is not a run of G."""
    silent = not ref.u_run
    r1 = gp.replay(ref.legacy_u)
    trivial = (not r1.ok) or (not g.replay(project(ref.legacy_u, eta)).ok)
    return silent, trivial


@dataclass
class LegacyRef:
    """The references of the scripts before the migration-time repair, recomputed on the same cut: one word
    ``u`` (ref.legacy_u) served both sides, the new side as u and the old side as eta(u)."""
    u: list[str]
    u_run: bool                  # u in R(G')
    mref: Marking | None
    etau_run: bool               # eta(u) in R(G)
    mg: Marking | None
    s2_migrates: bool = False    # the earlier S2 migrated the cut: the history replays and a completion exists

    @property
    def trivial(self) -> bool:
        return not self.u_run or not self.etau_run


def legacy_ref(g: Graph, gp: Graph, eta: dict, ref: CutRef, ref_live: bool | None) -> LegacyRef:
    r1 = gp.replay(ref.legacy_u)
    r2 = g.replay(project(ref.legacy_u, eta))
    return LegacyRef(ref.legacy_u, r1.ok, r1.marking if r1.ok else None, r2.ok, r2.marking if r2.ok else None,
                     bool(ref.u_run and ref_live))


def legacy_violation(g: Graph, gp: Graph, eta: dict, lref: LegacyRef, v: list[str], complete: bool) -> bool:
    """The violation test of the earlier scripts (check_viol): u.v not in R(G') or eta(u.v) not in R(G), or, for a
    complete continuation, not in L(G') / L(G), with the one word u on both sides."""
    r1 = gp.replay(lref.u + v)
    if not r1.ok:
        return True
    r2 = g.replay(project(lref.u + v, eta))
    if not r2.ok:
        return True
    return bool(complete and (not gp.accepting(r1.marking) or not g.accepting(r2.marking)))


# ---------------------------------------------------------------------------------------------- counting helpers
FLAG_KEYS = ["viol", "viol_old_side", "viol_new_side", "viol_history", "viol_prefix"]


def count_verdict(c, d: Verdict, suffix: str = "") -> None:
    c["viol" + suffix] += int(d.viol)
    c["viol_old_side" + suffix] += int(d.old)
    c["viol_new_side" + suffix] += int(d.new)
    c["viol_history" + suffix] += int(d.history)
    c["viol_prefix" + suffix] += int(d.prefix)
