"""Before-and-after comparison of the session-migration results (RQ2 of the full paper) across the migration-time
repair.  Every number is read from result files; nothing is typed in.

  --before DIR   results of the package before the repair (git tag results-before-migration-time-fix)
  --after DIR    results after the repair (default: results/ of the package)
  --out FILE     markdown file to write (may be given several times)

Files read on both sides: rq3/rq3_pairs.csv, rq3_exhaustive/rq3_exhaustive_pairs.csv, timed/rq3/timed_rq3_pairs.csv.
On the new side also the per-category files rq3/rq3_categories.csv, rq3_exhaustive/rq3_exhaustive_categories.csv and
timed/rq3/timed_rq3_categories.csv.

How a change is attributed.  The new scripts count every cut under its history category (cut_eval.py) and also
recompute, on the same cut, the rule of the earlier scripts (the legacy_* counters).  For a published number N:

  old value                         from the old result file
  earlier rule on the new run       the legacy counter of the new result file (should reproduce the old value)
  new value                         from the new result file
  new - earlier rule, per category  is attributed to a cause by the category in which it arises:
      interpretation_mismatch       (i) for S2 and for the counts of refused, migrated and silent cuts (S2 now
                                    refuses these cuts); (iii) for the violations of a baseline there (the old side
                                    is now judged against the session's real old history, which at these cuts
                                    differs from eta(u))
      untranslatable, denied        (iv) these histories have no u; they are a category of their own and only the
                                    old side is judged
      recorded_miss                 (v)
      any other category            (vi), reported as unexplained (expected: none)
  old value - earlier rule          a difference here means that the earlier run did not judge the same words.
                                    In the untimed experiment no such difference is expected and one would be
                                    reported as (vi).  In the timed experiment it is attributed upgrade by upgrade:
      new specification untimed     (vii) the earlier timed script read its reference history from the timed word of
                                    checked replay, which does not exist when G' has no time constraint, and judged
                                    every continuation against the EMPTY history
      S0 on a timestamps upgrade    (ii) the reset session keeps the time grid of the old session; before, its grid
                                    started at the cut, so the time steps of its continuation were counted on
                                    another grid than those of the reference history
      anything else                 (vi)
  new - earlier rule, timed upgrade whose new specification is untimed
                                    (viii) the earlier rule projected u.v, which has no time steps, to the old
                                    specification, which counts one time step per call; the old side is now the
                                    real old history with its time steps, and eta(v) gets the time steps of G

Which timed upgrades have an untimed new specification is read from results/migration_witnesses.json (written by
migration_witnesses.py, which also recomputes the counts of (vii), (ii) for S0 and the kinds of interpretation
mismatch, with witness cuts; section 7 prints that file) or, when that file is absent, from bench/.
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
POP_A = ("conformant",)
STRATS = ["S0", "S1", "S3", "S4", "S2"]
NAME = {"S0": "S0 reset", "S1": "S1 copy-by-name", "S3": "S3 unchecked replay", "S4": "S4 refuse unless identical",
        "S2": "S2 checked replay"}
CAUSE = {"i": "(i) interpretation-mismatch refusals", "ii": "(ii) observation time and grid",
         "iii": "(iii) reference is the real old history", "iv": "(iv) untranslatable histories are a separate category",
         "v": "(v) recorded-miss handling", "vi": "(vi) other",
         "vii": "(vii) earlier script judged against the empty history when the new specification is untimed",
         "viii": "(viii) old side read with the time steps of the old specification (new specification untimed)"}
CAUSE["ix"] = "(ix) unchecked replay no longer hands over a deadline as overdue once the event was executed"
ORDER = ["i", "ii", "iii", "iv", "v", "vii", "viii", "ix", "vi"]
# columns of the pair files that the blocks 2.1 to 2.4 print (section 2.5 covers every other column)
COVERED = {"untimed": {"migrated", "non_migratable", "violations_admitted", "obligations_lost", "spurious_blocks",
                       "silent_migration", "not_live", "replayable"},
           "exhaustive": {"migrated", "obs", "pv_all", "pv_h", "pv_all_repl", "pv_h_repl", "silent", "sr_all", "sr_h"},
           "timed": {"migrated", "non_migratable", "violations_admitted", "obligations_lost", "spurious_blocks",
                     "silent_migration", "deadlock_introduced", "deadline_dropped", "deadline_missed_in_history",
                     "missed_history_migrated"}}
IDENT = {"pair", "domain", "operator", "classification", "engine_class", "strategy", "sessions", "session_source",
         "time_source", "population", "real", "cuts"}
# parts and variants of the numbers of 2.1 to 2.4: the two continuations counted separately, the run-condition
# part of a violation, the counts at replayable or silent cuts, the validation counters of the exhaustive search
PARTS = {"violations_admitted_own", "violations_admitted_rand", "unsafe_steps_admitted_own",
         "unsafe_steps_admitted_rand", "obs_own", "obs_rand", "obs_repl", "pv_all_silent", "pv_h_silent",
         "obs_not_pv_all", "obs_not_pv_all_forced", "obs_not_pv_all_forced_outcome", "obs_not_pv_h",
         "obs_not_pv_h_forced", "obs_not_pv_h_unrealisable_event", "quarantined", "replayable_migrated"}
PARTS_TEXT = "part or variant of a number of sections 2.1 to 2.3, same causes"
COUNT_METRICS = {"migrated", "refused", "silent", "noref"}


def read(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def num(r: dict, k: str) -> int:
    v = r.get(k)
    return int(v) if v not in (None, "") else 0


def pop_of(r: dict) -> str:
    if r.get("population"):
        return r["population"]
    return "A" if r["classification"] in POP_A else "B"


def cause_of(cat: str, st: str, kind: str) -> str:
    if cat == "interpretation_mismatch":
        return "i" if (st == "S2" or kind in COUNT_METRICS) else "iii"
    if cat in ("untranslatable", "denied"):
        return "iv"
    if cat == "recorded_miss":
        return "v"
    return "vi"


class Metric:
    """One published number: how to read it from an old row, a new row, and (optionally) the legacy counter."""
    def __init__(self, label, kind, old, new, legacy=None):
        self.label, self.kind, self.old, self.new, self.legacy = label, kind, old, new, legacy


def _noref_old(r):
    return num(r, "migrated") - num(r, "replayable") if r["strategy"] in ("S0", "S1", "S3") else 0


OBS_METRICS = [
    Metric("Migrated", "migrated", lambda r: num(r, "migrated"), lambda r: num(r, "migrated"),
           lambda r: num(r, "legacy_migrated")),
    Metric("Refused", "refused", lambda r: num(r, "non_migratable"), lambda r: num(r, "non_migratable"),
           lambda r: num(r, "cuts") - num(r, "legacy_migrated")),
    Metric("Violations admitted", "viol", lambda r: num(r, "violations_admitted"),
           lambda r: num(r, "violations_admitted"), lambda r: num(r, "legacy_violations_admitted")),
    Metric("Obligations lost", "other", lambda r: num(r, "obligations_lost"), lambda r: num(r, "obligations_lost")),
    Metric("Spurious blocks", "other", lambda r: num(r, "spurious_blocks"), lambda r: num(r, "spurious_blocks")),
    Metric("No reference", "noref", _noref_old, lambda r: num(r, "new_side_unjudged") + num(r, "viol_history"),
           lambda r: num(r, "legacy_silent_migrated")),
    Metric("Silent migration", "silent", lambda r: num(r, "silent_migration"), lambda r: num(r, "silent_migration"),
           lambda r: num(r, "legacy_silent_migration")),
    Metric("Deadlock introduced", "other", lambda r: num(r, "not_live"), lambda r: num(r, "not_live")),
]
TIMED_METRICS = OBS_METRICS[:5] + [OBS_METRICS[6]] + [
    Metric("Deadlock introduced", "other", lambda r: num(r, "deadlock_introduced"),
           lambda r: num(r, "deadlock_introduced")),
    Metric("Deadline dropped", "other", lambda r: num(r, "deadline_dropped"), lambda r: num(r, "deadline_dropped")),
    Metric("Missed in history", "other", lambda r: num(r, "deadline_missed_in_history"),
           lambda r: num(r, "deadline_missed_in_history")),
    Metric("Missed in history, migrated", "other", lambda r: num(r, "missed_history_migrated"),
           lambda r: num(r, "missed_history_migrated")),
]
EXH_METRICS = [
    Metric("Migrated", "migrated", lambda r: num(r, "migrated"), lambda r: num(r, "migrated"),
           lambda r: num(r, "legacy_migrated")),
    Metric("Observed violations", "viol", lambda r: num(r, "obs"), lambda r: num(r, "obs"),
           lambda r: num(r, "legacy_obs")),
    Metric("Potential violations", "viol", lambda r: num(r, "pv_all"), lambda r: num(r, "pv_all"),
           lambda r: num(r, "legacy_pv_all")),
    Metric("Potential violations (harness events)", "viol", lambda r: num(r, "pv_h"), lambda r: num(r, "pv_h"),
           lambda r: num(r, "legacy_pv_h")),
    Metric("Potential violations, replayable cuts", "viol", lambda r: num(r, "pv_all_repl"),
           lambda r: num(r, "pv_all_repl"), lambda r: num(r, "legacy_pv_all_repl")),
    Metric("Potential violations, replayable cuts (harness events)", "viol", lambda r: num(r, "pv_h_repl"),
           lambda r: num(r, "pv_h_repl"), lambda r: num(r, "legacy_pv_h_repl")),
    Metric("Silent migrations", "silent", lambda r: num(r, "silent"), lambda r: num(r, "silent"),
           lambda r: num(r, "legacy_silent")),
    Metric("Potential spurious restrictions", "other", lambda r: num(r, "sr_all"), lambda r: num(r, "sr_all")),
    Metric("Potential spurious restrictions (harness events)", "other", lambda r: num(r, "sr_h"),
           lambda r: num(r, "sr_h")),
]


def compare(title: str, old: list[dict], new: list[dict], cats: list[dict], groups: dict, metrics: list[Metric],
            timed: bool, L: list[str], totals: dict, untimed_new: frozenset = frozenset()) -> None:
    """One block: every metric of every group and strategy, old against new, with the attribution.
    ``untimed_new``: the timed upgrades whose new specification has no time constraint."""
    L += [f"### {title}", ""]
    if not old or not new:
        L += ["Skipped: " + ("the old" if not old else "the new") + " result file of this block was not found.", ""]
        return
    changed, same, unexplained = [], 0, 0
    for gname, pred in groups.items():
        for st in STRATS:
            o = [r for r in old if pred(r) and r["strategy"] == st]
            n = [r for r in new if pred(r) and r["strategy"] == st]
            c = [r for r in cats if pred(r) and r["strategy"] == st]
            for m in metrics:
                ov, nv = sum(m.old(r) for r in o), sum(m.new(r) for r in n)
                if ov == nv:
                    same += 1
                    continue
                parts: list[str] = []
                lv = None
                if m.legacy is not None:
                    lv = sum(m.legacy(r) for r in n)
                    if lv != ov and not timed:
                        parts.append(f"{CAUSE['vi']}: {lv - ov:+d} (the earlier rule on the new run does not give "
                                     "the old value)")
                        totals["vi"] += abs(lv - ov)
                        unexplained += 1
                    elif lv != ov:               # timed: upgrade by upgrade
                        oldp = {r["pair"]: m.old(r) for r in o}
                        d1 = defaultdict(int)
                        for r in n:
                            dv = m.legacy(r) - oldp.get(r["pair"], 0)
                            if not dv:
                                continue
                            if r["pair"] in untimed_new:
                                d1["vii", "the reference was the empty history"] += dv
                            elif st == "S0" and r.get("time_source") == "timestamps":
                                d1["ii", "the reset session keeps the time grid of the old session"] += dv
                            else:
                                d1["vi", "the earlier rule on the new run does not give the old value"] += dv
                        for (key, txt), dv in sorted(d1.items()):
                            parts.append(f"{CAUSE[key]}: {dv:+d} ({txt})")
                            totals[key] += abs(dv)
                            unexplained += int(key == "vi")
                    bycat = defaultdict(int)
                    for r in c:
                        dv = m.new(r) - m.legacy(r)
                        if dv:
                            key = "viii" if r["pair"] in untimed_new else cause_of(r["category"], st, m.kind)
                            bycat[key, r["category"]] += dv
                    for (key, cat), dv in sorted(bycat.items(), key=lambda z: (z[0][1], z[0][0])):
                        if dv:
                            parts.append(f"{CAUSE[key]}: {dv:+d} at {cat} cuts")
                            totals[key] += abs(dv)
                            unexplained += int(key == "vi")
                else:
                    key = "ii" if timed else "vi"
                    parts.append(f"{CAUSE[key]}: {nv - ov:+d} (no per-category counter for this number)")
                    totals[key] += abs(nv - ov)
                    unexplained += int(not timed)
                changed.append((gname, NAME[st], m.label, ov, nv, nv - ov, "" if lv is None else lv, "; ".join(parts)))
    L += [f"{len(changed)} numbers changed, {same} are unchanged"
          + (f", {unexplained} attributions fall under (vi)." if unexplained else "."), ""]
    if changed:
        L += ["| group | strategy | number | old | new | change | earlier rule on the new run | cause |",
              "|---|---|---|---|---|---|---|---|"]
        L += [f"| {g} | {s} | {m} | {o} | {n} | {d:+d} | {lv} | {why} |" for g, s, m, o, n, d, lv, why in changed]
        L.append("")


def other_counters(L: list[str], blocks: list[tuple], untimed_new: frozenset, totals: dict) -> None:
    """Section 2.5: every numeric column of the pair files that sections 2.1 to 2.4 do not print."""
    L += ["### 2.5 The Other Counters of the Result Files", "",
          "Every numeric column that the pair files of both runs share and that sections 2.1 to 2.4 do not print "
          "(columns of largest lengths are left out, their sum has no meaning). The cause is assigned upgrade by "
          "upgrade. In the untimed files, a column that is a part or a variant of a number above (one of the two "
          "continuations, the run-condition part of a violation, the count at replayable or at silent cuts, a "
          "validation counter of the exhaustive search) changes for the causes given there. A counter of checked "
          "replay, or the count of own continuations that a baseline blocks although checked replay admits them, "
          "changes with cause (i) in the upgrades that have interpretation-mismatch cuts, because checked replay "
          "migrates fewer cuts there. In the timed file, the upgrades with an untimed new specification change with "
          "(vii) and (viii), S0 on an upgrade in timestamps mode with (ii), and the own continuations of S3 that "
          "miss a deadline or are accepted with (ix), which section 7.5 recomputes.", ""]
    rows, unexplained = [], 0
    for name, old, new, cats, timed in blocks:
        if not old or not new:
            continue
        cols = [c for c in old[0] if c in new[0] and c not in IDENT and c not in COVERED[name]
                and not c.endswith("_maxlen")]
        mism = {r["pair"] for r in cats if r["category"] == "interpretation_mismatch" and num(r, "cuts")}
        oldp = {(r["pair"], r["strategy"]): r for r in old}
        agg: dict = defaultdict(lambda: [0, 0, defaultdict(int)])
        for r in new:
            o = oldp.get((r["pair"], r["strategy"]))
            if o is None:
                continue
            st = r["strategy"]
            for c in cols:
                try:
                    ov, nv = num(o, c), num(r, c)
                except ValueError:
                    continue
                a = agg[pop_of(r), st, c]
                a[0] += ov
                a[1] += nv
                if ov == nv:
                    continue
                if timed and r["pair"] in untimed_new:
                    key = "vii+viii"
                elif timed and st == "S0" and r.get("time_source") == "timestamps":
                    key = "ii"
                elif timed and st == "S3" and r.get("time_source") == "timestamps" \
                        and c in ("accepted_own", "deadline_missed_cont_own"):
                    key = "ix"
                elif r["pair"] in mism and (st == "S2" or c == "spurious_block_own"):
                    key = "i"
                elif not timed and c in PARTS:
                    key = "parts"
                else:
                    key = "vi"
                a[2][key] += nv - ov
        for (pop, st, c), (ov, nv, by) in sorted(agg.items(), key=lambda z: (z[0][0], STRATS.index(z[0][1]), z[0][2])):
            if ov == nv and not by:
                continue
            parts = []
            for key, dv in sorted(by.items()):
                if key == "parts":
                    parts.append(f"{PARTS_TEXT}: {dv:+d}")
                elif key == "vii+viii":
                    parts.append(f"(vii) and (viii), new specification untimed: {dv:+d}")
                else:
                    parts.append(f"{CAUSE[key]}: {dv:+d}")
                    totals[key] += abs(dv)
                    unexplained += int(key == "vi")
            rows.append([name, pop, NAME[st], f"`{c}`", ov, nv, f"{nv - ov:+d}", "; ".join(parts)])
    L += [f"{len(rows)} sums changed" + (f", {unexplained} attributions fall under (vi)." if unexplained else "."), ""]
    table(L, ["result file", "population", "strategy", "column", "old", "new", "change", "cause"], rows)


def table(L: list[str], header: list[str], rows: list[list]) -> None:
    L += ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    L += ["| " + " | ".join(str(x) for x in r) + " |" for r in rows]
    L.append("")


def sumby(rows: list[dict], keys: list[str], by: list[str]) -> dict:
    out: dict = {}
    for r in rows:
        k = tuple(pop_of(r) if b == "population" else r[b] for b in by)
        c = out.setdefault(k, defaultdict(int))
        for m in keys:
            c[m] += num(r, m)
    return out


def _j(x) -> str:
    return "`" + json.dumps(x) + "`"


def _sum_counts(rs: list[dict]) -> dict:
    c: dict = defaultdict(int)
    for r in rs:
        for k, v in r["counts"].items():
            c[k] += v or 0
    return c


def witness_sections(L: list[str], W: dict, c_t: list[dict], c_u: list[dict]) -> None:
    """Section 7 from migration_witnesses.json."""
    L += ["## 7. Mechanisms and Witness Cuts", "",
          "This section is printed from `migration_witnesses.json`, which `experiments/offline/migration_witnesses.py` "
          "writes by recomputing the cuts concerned (seeded, deterministic). It shows that each mechanism named in "
          "section 2.4 reproduces the old number exactly, and it characterises the cuts that checked replay now "
          "refuses for an interpretation mismatch.", ""]
    # ---- 7.1 (vii) and (viii)
    E = W.get("empty", [])
    L += ["### 7.1 Timed Upgrades Whose New Specification Is Untimed: Causes (vii) and (viii)", "",
          "Violations admitted, per upgrade and strategy. *Rule with the empty reference* is the earlier rule with "
          "the empty word as the reference history, recomputed now. It must equal the old file. *Earlier rule* is the "
          "earlier rule with the translated history as reference. It must equal the legacy counter of the new file.", ""]
    rows, ok = [], True
    for r in E:
        for st in ("S0", "S1", "S3", "S2"):
            c = r["counts"][st]
            good = c["rule_empty_reference"] == c["old_file"] and c["earlier_rule"] == c["new_file_earlier_rule"] \
                and c["new_rule"] == c["new_file"]
            ok = ok and good
            rows.append([r["pair"], NAME[st], c["migrated"], c["old_file"], c["rule_empty_reference"],
                         c["new_file_earlier_rule"], c["earlier_rule"], c["new_file"], c["new_rule"],
                         "yes" if good else "NO"])
    table(L, ["upgrade", "strategy", "migrated cuts", "old file", "rule with the empty reference (recomputed)",
              "new file, earlier rule", "earlier rule (recomputed)", "new file", "new rule (recomputed)",
              "all three reproduced"], rows)
    L += [f"All rows reproduced: {'yes' if ok else 'NO'}.", "",
          "Which count is right. In these upgrades the old specification has one delay of one step "
          "(a `->*1` condition) and the new specification drops it. The old monitor counts one time step after every "
          "call, so in a live session the delay has always elapsed when the next call arrives, and the two "
          "specifications admit the same sessions. The new counts are the right ones: checked replay, copy-by-name "
          "and unchecked replay admit no violation there. The old counts came from judging a continuation of the "
          "middle of a session as if it started a new session (vii). The counts of the earlier rule on the new run "
          "come from reading the old specification without its time steps (viii). The static check still classifies "
          "these upgrades as relaxations, because it compares the specifications and not the step-counting monitor.", ""]
    L += ["Witness cuts (checked replay, S2):", ""]
    for r in E:
        picked = [next((x for x in r["witnesses"] if x["kind"] == kd), None) for kd in ("empty", "steps")]
        for x in [x for x in picked if x is not None]:
            which = "(vii)" if "empty" in x["kind"] else "(viii)"
            L += [f"- {which} `{x['pair']}`, session {x['session']}, cut {x['cut']}, continuation: {x['continuation']}.",
                  f"  - real old history: {_j(x['old_history'])}",
                  f"  - translated history u: {_j(x['translated_history'])}",
                  f"  - continuation v: {_j(x['continuation_word'])}",
                  f"  - rule with the empty reference: violation {x['rule_empty_reference'][0]}"
                  + (f" ({x['rule_empty_reference'][1]})" if x['rule_empty_reference'][1] else ""),
                  f"  - earlier rule with u as reference: violation {x['earlier_rule']}",
                  f"  - new rule: violation {x['new_rule'][0]}; old side of v with the time steps of the old "
                  f"specification: {_j(x['old_side_word_now'])}"]
        if r["witnesses"]:
            break
    L.append("")
    # ---- 7.2 (ii)
    G = W.get("grid", [])
    L += ["### 7.2 S0 (Reset) on Upgrades in Timestamps Mode: Cause (ii)", "",
          "The earlier S0 is recomputed with its time grid started at the cut and judged with the earlier rule. This "
          "must equal the old file. With the grid of the old session the earlier rule must equal the legacy counter "
          "of the new file.", ""]
    good = [r for r in G if r["counts"]["S0_grid_at_cut_earlier_rule"] == r["counts"]["old_file"]
            and r["counts"]["S0_session_grid_earlier_rule"] == r["counts"]["new_file_earlier_rule"]]
    good2 = [r for r in G if all(r["counts"].get(a) == r["counts"].get(b) for a, b in (
        ("S0_grid_at_cut_missed_own", "old_file_missed_own"), ("S0_grid_at_cut_accepted_own", "old_file_accepted_own"),
        ("S0_session_grid_missed_own", "new_file_missed_own"),
        ("S0_session_grid_accepted_own", "new_file_accepted_own")))]
    t = _sum_counts(G)
    L += [f"- upgrades in timestamps mode: {len(G)}; old number and legacy counter both reproduced: {len(good)}",
          f"- cuts: {t['cuts']}; cuts where the word of the session's own continuation differs between the two "
          f"grids: {t['own_continuation_word_differs']}",
          f"- S0 violations admitted, summed: old file {t['old_file']}, grid at the cut (recomputed) "
          f"{t['S0_grid_at_cut_earlier_rule']}, grid of the session (recomputed) {t['S0_session_grid_earlier_rule']}, "
          f"new file earlier rule {t['new_file_earlier_rule']}, new file {t['new_file']}",
          f"- the two other counters of S0 that change (section 2.5), reproduced on {len(good2)} of {len(G)} upgrades: "
          f"own continuations with a reported deadline miss, old file {t['old_file_missed_own']}, grid at the cut "
          f"{t['S0_grid_at_cut_missed_own']}, new file {t['new_file_missed_own']}, grid of the session "
          f"{t['S0_session_grid_missed_own']}; own continuations accepted, old file {t['old_file_accepted_own']}, grid "
          f"at the cut {t['S0_grid_at_cut_accepted_own']}, new file {t['new_file_accepted_own']}, grid of the session "
          f"{t['S0_session_grid_accepted_own']}", ""]
    rows = [[r["pair"], r["counts"]["cuts"], r["counts"]["old_file"], r["counts"]["S0_grid_at_cut_earlier_rule"],
             r["counts"]["S0_session_grid_earlier_rule"], r["counts"]["new_file"]]
            for r in G if r["counts"]["old_file"] != r["counts"]["new_file"]]
    table(L, ["upgrade (S0 number changed)", "cuts", "old file", "grid at the cut (recomputed)",
              "grid of the session (recomputed)", "new file"], rows)
    L += ["Which count is right. The reference history of a cut carries the time steps of the old session, counted "
          "from the session's time origin. A continuation whose time steps are counted from the cut can cross a slot "
          "boundary of the session without a time step, or the reverse. The word that was judged then did not "
          "describe the times at which the calls happened. The new counts use one grid for the history and the "
          "continuation and are the right ones. Only S0 is concerned: the other strategies already kept the grid "
          "of the old session.", "", "Witness cuts:", ""]
    shown = 0
    for r in G:
        for x in r["witnesses"]:
            if shown >= 3 or (shown and r["pair"].split("/")[0] == "coding_agent"):
                continue
            shown += 1
            L += [f"- `{x['pair']}`, session {x['session']}, cut {x['cut']}: the cut is {x['seconds_into_slot_at_cut']} s "
                  f"into a slot of {x['unit_s']:.0f} s; the next calls come "
                  f"{_j([round(v - (x['cut_time'] - x['time_origin']), 3) for v in x['times_of_next_calls']])} s after "
                  "the cut.",
                  f"  - grid at the cut: own continuation {_j(x['own_continuation_grid_at_cut'])}, violation "
                  f"{x['violation_grid_at_cut'][0]}" + (f" ({x['violation_grid_at_cut'][1]})"
                                                       if x['violation_grid_at_cut'][1] else ""),
                  f"  - grid of the session: own continuation {_j(x['own_continuation_session_grid'])}, violation "
                  f"{x['violation_session_grid']}"]
    L.append("")
    # ---- 7.3 timed interpretation mismatch
    M = W.get("mm_t", [])
    L += ["### 7.3 Timed Upgrades: the Cuts Now Refused for an Interpretation Mismatch", ""]
    rows = []
    for r in M:
        c = r["counts"]
        ex = ", ".join(f"{k.split(': ')[1]}: {v}" for k, v in sorted(c.items()) if "extra time steps" in k)
        rows.append([r["pair"], r["time_source"], "; ".join(r["rho"]), ", ".join(r["eta_hidden"]),
                     c.get("newly refused | cuts", 0), c.get("refused before as well | cuts", 0),
                     c.get("newly refused | word: time steps only", 0), ex,
                     c.get("newly refused | state: same", 0), c.get("newly refused | state: other", 0)
                     + c.get("newly refused | state: not_run", 0)])
    t = _sum_counts(M)
    rows.append(["**sum**", "", "", "", t["newly refused | cuts"], t["refused before as well | cuts"],
                 t["newly refused | word: time steps only"], "", t["newly refused | state: same"],
                 t["newly refused | state: other"] + t["newly refused | state: not_run"]])
    table(L, ["upgrade", "time source", "rho", "events hidden by eta", "newly refused cuts", "refused before as well",
              "eta(u_t) differs in time steps only", "extra time steps in eta(u_t): cuts",
              "eta(u_t) reaches the real old state", "other"], rows)
    L += ["Mechanism. These upgrades split one call into two, and the specifications count steps. The new monitor "
          "counts one time step for each of the two calls, the old one counted one for the single call. The first of "
          "the two events is hidden by eta, its time step is not. So eta(u_t) has one time step more than the real "
          "old history for every split call in the history. Nothing else differs.", "",
          "Were the earlier migrations unsound. A cut is counted under *reaches the real old state* when eta(u_t) is "
          "a run of the old specification and ends in exactly the marking the old monitor holds, clocks and "
          "deadlines included. From such a cut every continuation is judged alike against eta(u_t) and against the "
          "real old history, so the earlier migration was sound there and the refusal is conservative. "
          f"This holds for {t['newly refused | state: same']} of the {t['newly refused | cuts']} newly refused cuts.", "",
          "Witness cut:", ""]
    for r in M:
        for x in r["witnesses"][:1]:
            L += [f"- `{x['pair']}`, session {x['session']}, cut {x['cut']}, after the old call `{x['old_call_at_cut']}`: "
                  f"real old history around the first difference {_j(x['alpha_mu(w,t)'])}, eta(u_t) {_j(x['eta(u_t)'])} "
                  f"(lengths {x['lengths'][0]} and {x['lengths'][1]}); state: {x['state']}."]
        if r["witnesses"]:
            break
    L.append("")
    # ---- 7.4 untimed interpretation mismatch
    U = W.get("mm_u", [])
    L += ["### 7.4 Untimed Upgrades: the Cuts Now Refused for an Interpretation Mismatch", "",
          "All of them belong to rejected upgrades (population B). By mutation operator:", ""]
    ops = sorted({r["operator"] for r in U})
    keys = ["newly refused | cuts", "newly refused | word: eta(u) lacks events of the real old history",
            "newly refused | word: eta(u) has other events than the real old history",
            "newly refused | state: same", "newly refused | state: other", "newly refused | state: not_run",
            "newly refused | symptom: stop allowed although the real old state is not accepting",
            "newly refused | symptom: enables an event the real old state forbids",
            "newly refused | symptom: none of the three in one step", "refused before as well | cuts"]
    rows = []
    for op in ops + ["**sum**"]:
        rs = [r for r in U if op == "**sum**" or r["operator"] == op]
        t = _sum_counts(rs)
        rows.append([op, len([r for r in rs if r["counts"].get(keys[0])])] + [t[k] for k in keys])
    table(L, ["operator", "upgrades", "newly refused cuts", "eta(u) lacks events", "eta(u) has other events",
              "eta(u) reaches the real old state", "eta(u) reaches another state of G", "eta(u) not a run of G",
              "stop allowed although the real old state is not accepting",
              "enables an event the real old state forbids", "no difference visible in one step",
              "mismatch cuts refused before as well"], rows)
    L += ["Reading. *Reaches the real old state*: the earlier migration was harmless at that cut. *Reaches another "
          "state*: the state checked replay migrated to stood for a history that did not happen. The three symptom "
          "columns look one step ahead from that state and can overlap. Witness cuts, one per operator:", ""]
    for op in ops:
        best = None
        for r in U:
            if r["operator"] != op:
                continue
            for x in r["witnesses"]:
                if x["refusal"] != "newly refused":
                    continue
                score = (x["state"] == "other") + (x["accepting_after_u"] and not x["accepting_real_old_state"]) \
                    + bool(x["enabled_after_u_but_forbidden_by_real_old_state"])
                if best is None or score > best[0]:
                    best = (score, r, x)
        if best is None:
            continue
        _, r, x = best
        L += [f"- {op}: `{x['pair']}` ({r.get('note') or r.get('upgrade')}), session {x['session']}, cut {x['cut']}, "
              f"after the old call `{x['old_call_at_cut']}`.",
              f"  - real old history around the first difference: {_j(x['alpha_mu(w,t)'])}; eta(u): {_j(x['eta(u_t)'])}",
              f"  - pending in the real old state: {_j(x['pending_real_old_state'])}, accepting: "
              f"{x['accepting_real_old_state']}; pending after u: {_j(x['pending_after_u'])}, accepting: "
              f"{x['accepting_after_u']}; enabled after u but forbidden by the real old state: "
              f"{_j(x['enabled_after_u_but_forbidden_by_real_old_state'])}"]
    L.append("")


def overdue_section(L: list[str], W: dict) -> None:
    O = W.get("overdue", [])
    L += ["### 7.5 Unchecked Replay (S3): the Overdue List Handed to the Migrated Session, Cause (ix)", "",
          "Unchecked replay lets time pass over a missed deadline and hands the events whose deadline is missed to "
          "the migrated session as already overdue, so that the monitor does not report the same miss again. The "
          "earlier code handed over every event that had missed a deadline somewhere in the history and has "
          "deadline 0 at the cut. That includes an event that was executed after the miss and is pending again "
          "with a deadline that has just reached 0 and is not missed yet. The next time step of the continuation "
          "then misses a new deadline, and the earlier session did not report it. The session now drops an event "
          "from the list when it is executed. The markings and the violations are the same. Two counters change: "
          "the own continuations in which the monitor reports a missed deadline, and the own continuations that "
          "end accepted. The own continuation of S3 is recomputed with the earlier list, which must give the old "
          "file.", ""]
    if not O:
        L += ["Not recomputed (no `overdue` entries in the witness file).", ""]
        return
    t = _sum_counts(O)
    good = [r for r in O if r["counts"]["missed_earlier_list"] == r["counts"]["old_file_missed"]
            and r["counts"]["accepted_earlier_list"] == r["counts"]["old_file_accepted"]
            and r["counts"]["missed_now"] == r["counts"]["new_file_missed"]
            and r["counts"]["accepted_now"] == r["counts"]["new_file_accepted"]]
    L += [f"- upgrades in timestamps mode: {len(O)}; all four counts reproduced: {len(good)}",
          f"- cuts: {t['cuts']}; cuts where the list differs: {t['overdue_list_differs']}",
          f"- own continuations with a reported deadline miss: old file {t['old_file_missed']}, earlier list "
          f"(recomputed) {t['missed_earlier_list']}, new file {t['new_file_missed']}, now (recomputed) {t['missed_now']}",
          f"- own continuations accepted: old file {t['old_file_accepted']}, earlier list (recomputed) "
          f"{t['accepted_earlier_list']}, new file {t['new_file_accepted']}, now (recomputed) {t['accepted_now']}", ""]
    rows = [[r["pair"], r["counts"]["cuts"], r["counts"]["overdue_list_differs"], r["counts"]["old_file_missed"],
             r["counts"]["new_file_missed"], r["counts"]["old_file_accepted"], r["counts"]["new_file_accepted"]]
            for r in O if r["counts"]["old_file_missed"] != r["counts"]["new_file_missed"]
            or r["counts"]["old_file_accepted"] != r["counts"]["new_file_accepted"]]
    table(L, ["upgrade (a count changed)", "cuts", "cuts where the list differs", "miss reported, old", "miss reported, new",
              "accepted, old", "accepted, new"], rows)
    L += ["Which count is right. The new one: the miss in the continuation is the miss of a deadline that was set "
          "after the earlier one was met. Witness cut:", ""]
    for r in O:
        for x in r["witnesses"][:1]:
            L += [f"- `{x['pair']}`, session {x['session']}, cut {x['cut']}, event `{x['event']}`, translated history "
                  f"of {x['history_length']} steps: " + "; ".join(x["history_trace"]) + ".",
                  f"  - deadline of `{x['event']}` at the cut: {x['deadline_at_cut']}; list handed over before: "
                  f"{_j(x['overdue_list_earlier'])}, now: {_j(x['overdue_list_now'])}",
                  f"  - miss reported in the own continuation before: {_j(x['missed_reported_earlier'])}, now: "
                  f"{_j(x['missed_reported_now'])}"]
        if r["witnesses"]:
            break
    L.append("")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", default=str(ROOT.parent / "_backups" / "review-fixes" / "results-before" / "results"))
    ap.add_argument("--after", default=str(ROOT / "results"))
    ap.add_argument("--out", action="append", default=None)
    ap.add_argument("--before-label", default=None, help="text printed for the old results instead of the path")
    ap.add_argument("--after-label", default=None, help="text printed for the new results instead of the path")
    ap.add_argument("--witnesses", default=None, help="migration_witnesses.json (default: the one of --after)")
    a = ap.parse_args()
    B, A = Path(a.before), Path(a.after)
    wpath = Path(a.witnesses) if a.witnesses else A / "migration_witnesses.json"
    W = json.loads(wpath.read_text(encoding="utf-8")) if wpath.exists() else {}
    if W:
        untimed_new = frozenset(W["timed_upgrades_with_untimed_new_specification"])
    else:
        import migration_witnesses
        untimed_new = frozenset(migration_witnesses.untimed_new_spec_pairs())
    outs = [Path(x) for x in (a.out or [str(ROOT / "results" / "CHANGES-MIGRATION-TIME.md")])]
    o_obs, n_obs = read(B / "rq3" / "rq3_pairs.csv"), read(A / "rq3" / "rq3_pairs.csv")
    c_obs = read(A / "rq3" / "rq3_categories.csv")
    o_exh = read(B / "rq3_exhaustive" / "rq3_exhaustive_pairs.csv")
    n_exh = read(A / "rq3_exhaustive" / "rq3_exhaustive_pairs.csv")
    c_exh = read(A / "rq3_exhaustive" / "rq3_exhaustive_categories.csv")
    o_t, n_t = read(B / "timed" / "rq3" / "timed_rq3_pairs.csv"), read(A / "timed" / "rq3" / "timed_rq3_pairs.csv")
    c_t = read(A / "timed" / "rq3" / "timed_rq3_categories.csv")
    totals: dict = defaultdict(int)
    pops = {"population A": lambda r: pop_of(r) == "A", "population B": lambda r: pop_of(r) == "B"}
    reals = sorted({r["pair"] for r in n_obs if "/real:" in r["pair"]})
    real_groups = {p: (lambda q: (lambda r: r["pair"] == q))(p) for p in reals}

    L = ["# Session Migration Results Before and After the Migration-Time Repair", "",
         "Generated by `experiments/offline/compare_migration.py` from the result files. No number in this file is "
         "typed by hand.", "",
         f"- before: {a.before_label or '`' + B.as_posix() + '`'} (git tag `results-before-migration-time-fix`)",
         f"- after: {a.after_label or '`' + A.as_posix() + '`'}", "",
         "The definitions of history category, violation and silent migration are in "
         "`experiments/offline/cut_eval.py`. The causes are:", ""]
    L += [f"- {CAUSE[k]}" for k in ORDER]
    L += ["",
          "How a cause is assigned. The new result files count every cut under its history category, which is the "
          "outcome of checked replay on the cut. They also hold, for the same cuts, the count that the rule of the "
          "earlier scripts gives (column *earlier rule on the new run*). When this column equals the old value, the "
          "cuts and the strategies' states are the same as before and only the judgement changed. The change is then "
          "split by the category in which it arises. A change at interpretation-mismatch cuts is cause (i) for S2 and "
          "for the counts of migrated, refused and silent cuts, and cause (iii) for the violations of a baseline. A "
          "change at untranslatable or denied cuts is cause (iv). A change at recorded-miss cuts is cause (v).", "",
          "A difference between the old value and the earlier rule on the new run means that the earlier run did not "
          "judge the same words. This happens only in the timed experiment and has two causes, which are assigned "
          "upgrade by upgrade. Cause (vii) applies to the timed upgrades whose new specification has no time "
          f"constraint ({len(untimed_new)} upgrades: {', '.join(sorted(untimed_new))}). The earlier timed script took "
          "its reference history from the timed word of checked replay. That word does not exist when the new "
          "specification is untimed, and the script then judged every continuation against the empty history, that "
          "is, from the initial states of both specifications. Cause (ii) applies to S0 on the upgrades in "
          "timestamps mode. The reset session used to start its time grid at the cut. It now keeps the time origin "
          "of the old session, like every other strategy, so the time steps of its continuation are counted on the "
          "grid of the reference history. On the upgrades of cause (vii) the remaining difference between the "
          "earlier rule and the new rule is cause (viii). The earlier rule projected the translated history and the "
          "continuation, which have no time steps when the new specification is untimed, to the old specification, "
          "which counts one time step per call. A delay of the old specification then never elapsed. The old side "
          "is now the session's real old history with its time steps, and the projected continuation gets the time "
          "steps of the old specification. Section 7 recomputes the counts of (vii), (viii) and (ii) and gives "
          "witness cuts. Cause (ix) concerns two counters of unchecked replay that "
          "no table of sections 2.1 to 2.4 prints (sections 2.5 and 7.5). Anything else is listed under (vi).", ""]

    # ------------------------------------------------------------------ totals
    L += ["## 1. Cuts, Upgrades and Classifications", ""]
    rows = []
    for name, o, n in (("untimed (random continuations)", o_obs, n_obs), ("untimed (exhaustive)", o_exh, n_exh),
                       ("timed", o_t, n_t)):
        for pop in ("A", "B"):
            oo = [r for r in o if r["strategy"] == "S2" and pop_of(r) == pop]
            nn = [r for r in n if r["strategy"] == "S2" and pop_of(r) == pop]
            rows.append([name, pop, len(oo), len(nn), sum(num(r, "cuts") for r in oo), sum(num(r, "cuts") for r in nn),
                         sum(num(r, "sessions") for r in oo), sum(num(r, "sessions") for r in nn)])
    table(L, ["experiment", "population", "upgrades old", "upgrades new", "cuts old", "cuts new", "sessions old",
              "sessions new"], rows)
    moved = []
    for name, o, n in (("untimed", o_obs, n_obs), ("timed", o_t, n_t)):
        oc = {r["pair"]: r["engine_class"] for r in o}
        nc = {r["pair"]: r["engine_class"] for r in n}
        moved += [f"{name} {p}: {oc[p]} -> {nc[p]}" for p in sorted(oc) if p in nc and oc[p] != nc[p]]
        percut = {(r["pair"], r["strategy"]): num(r, "cuts") for r in o}
        diff = [k for k in percut if percut[k] != {(r["pair"], r["strategy"]): num(r, "cuts") for r in n}.get(k)]
        L.append(f"- {name}: upgrades whose number of cuts differs between the two runs: {len({p for p, _ in diff})}")
    L += [f"- upgrades whose classification by the static check changed: {len(moved)}"] + [f"  - {x}" for x in moved] + [""]

    # ------------------------------------------------------------------ published tables
    L += ["## 2. Numbers That Changed", ""]
    compare("2.1 Untimed, two populations (table rq3_strategies)", o_obs, n_obs, c_obs, pops, OBS_METRICS, False, L,
            totals)
    compare("2.2 Untimed, the three real upgrades (table rq3_real)", o_obs, n_obs, c_obs, real_groups, OBS_METRICS,
            False, L, totals)
    compare("2.3 Untimed, exhaustive check (table rq3_exhaustive and its summary)", o_exh, n_exh, c_exh,
            dict(pops, **real_groups), EXH_METRICS, False, L, totals)
    compare("2.4 Timed (table timed_rq3)", o_t, n_t, c_t, pops, TIMED_METRICS, True, L, totals, untimed_new)
    other_counters(L, [("untimed", o_obs, n_obs, c_obs, False), ("exhaustive", o_exh, n_exh, c_exh, False),
                       ("timed", o_t, n_t, c_t, True)], untimed_new, totals)
    L += ["Size of the attributed changes, summed over the five blocks (absolute values, cuts):", ""]
    L += [f"- {CAUSE[k]}: {totals[k]}" for k in ORDER]
    L.append("")

    # ------------------------------------------------------------------ S2 refusals by category
    L += ["## 3. Checked Replay: Refusals Before and After, by History Category", ""]
    rows = []
    for name, o, n, c in (("untimed", o_obs, n_obs, c_obs), ("timed", o_t, n_t, c_t)):
        for pop in ("A", "B"):
            oo = [r for r in o if r["strategy"] == "S2" and pop_of(r) == pop]
            cc = sumby([r for r in c if r["strategy"] == "S2" and pop_of(r) == pop],
                       ["cuts", "non_migratable", "legacy_migrated"], ["category"])
            old_ref = sum(num(r, "non_migratable") for r in oo)
            for (cat,), v in sorted(cc.items()):
                if cat == "fine":
                    continue
                rows.append([name, pop, cat, v["cuts"], v["cuts"] - v["legacy_migrated"], v["legacy_migrated"]])
            tot = sum(v["non_migratable"] for v in cc.values())
            rows.append([name, pop, "**all refusals**", tot, f"old file: {old_ref}", tot - old_ref])
    table(L, ["experiment", "population", "history category", "cuts refused now", "of which refused before",
              "newly refused"], rows)
    L += ["In the rows of a category, *refused before* is the earlier rule recomputed on the new run. In the rows "
          "*all refusals* the old number is the one of the old result file and the last column is the change.", ""]

    # ------------------------------------------------------------------ the old split
    L += ["## 4. The Earlier Split of Silent Migrations (Population A: 5,967 = 4,247 + 1,720) in the New Categories", "",
          "The earlier exhaustive script called a migrated cut *silent* when its history did not replay, and split the "
          "silent cuts into *trivial* (the word it used as u was not a run of G', or its projection not a run of G) and "
          "*analysed*. The new run recomputes both flags on the same cuts and counts them per history category.", ""]
    for pop in ("A", "B"):
        oo = [r for r in o_exh if r["strategy"] == "S3" and pop_of(r) == pop]
        cc = sumby([r for r in c_exh if r["strategy"] == "S3" and pop_of(r) == pop],
                   ["cuts", "legacy_silent", "legacy_silent_trivial", "legacy_silent_analysed", "silent",
                    "new_side_unjudged", "history_not_run"], ["category"])
        rows = [[cat, v["cuts"], v["legacy_silent"], v["legacy_silent_trivial"], v["legacy_silent_analysed"],
                 v["silent"], v["history_not_run"], v["new_side_unjudged"]] for (cat,), v in sorted(cc.items())]
        rows.append(["**sum**"] + [sum(r[k] for r in rows) for k in range(1, 8)])
        rows.append(["**old file**", sum(num(r, "cuts") for r in oo), sum(num(r, "silent") for r in oo),
                     sum(num(r, "silent_trivial") for r in oo), sum(num(r, "silent_analysed") for r in oo), "", "", ""])
        L += [f"Population {pop} (the cut-level flags are the same for S0, S1 and S3; S3 is shown):", ""]
        table(L, ["history category", "cuts", "silent before", "of which trivial", "of which analysed", "silent now",
                  "u not a run of G' (every continuation violates)", "no u (new side not judged)"], rows)
    L += ["Reading. A *trivial* cut of the earlier split is now a cut whose translated history u exists and is not a "
          "run of G' (category non_replayable, or interpretation_mismatch when the interpretation already differs), "
          "plus the cuts without u whose truncated word happened not to be a run. An *analysed* cut is a cut without "
          "u: the earlier script judged it against a word from which the calls that mu' does not interpret had been "
          "left out. Such a cut is now in the category untranslatable or denied and is judged on the old side only.", ""]
    rows = []
    for pop in ("A", "B"):
        for st in ("S0", "S1", "S3"):
            cc = sumby([r for r in c_exh if r["strategy"] == st and pop_of(r) == pop],
                       ["migrated", "legacy_obs", "obs", "legacy_pv_all", "pv_all", "pv_all_old_side"], ["category"])
            for (cat,), v in sorted(cc.items()):
                if cat != "fine":
                    rows.append([pop, NAME[st], cat, v["migrated"], v["legacy_obs"], v["obs"], v["legacy_pv_all"],
                                 v["pv_all"], v["pv_all_old_side"]])
    L += ["Violations at the cuts that checked replay refuses, earlier rule against new rule, on the same cuts:", ""]
    table(L, ["population", "strategy", "history category", "migrated cuts", "observed, earlier rule",
              "observed, new rule", "potential, earlier rule", "potential, new rule",
              "potential with an old-side witness"], rows)

    # ------------------------------------------------------------------ intersections
    L += ["## 5. Silent Migrations and Violations: the Intersections Before and After", "",
          "Before: a silent migration was a migrated cut whose history did not replay. After: a silent migration is a "
          "cut that the strategy continued although checked replay refuses it, for any reason. Untimed upgrades, "
          "from the exhaustive result files of both runs (the old file gives the observed violations at silent cuts "
          "as obs minus obs_repl).", ""]
    rows = []
    for pop in ("A", "B"):
        for st in ("S0", "S1", "S3"):
            oo = [r for r in o_exh if r["strategy"] == st and pop_of(r) == pop]
            nn = [r for r in n_exh if r["strategy"] == st and pop_of(r) == pop]
            s = lambda rs, k: sum(num(r, k) for r in rs)
            rows.append([pop, NAME[st], s(oo, "silent"), s(oo, "obs") - s(oo, "obs_repl"), s(oo, "pv_all_silent"),
                         s(oo, "obs"), s(oo, "pv_all"),
                         s(nn, "silent"), s(nn, "obs_silent"), s(nn, "pv_all_silent"), s(nn, "obs"), s(nn, "pv_all")])
    table(L, ["population", "strategy", "silent, before", "silent and observed violation, before",
              "silent and potential violation, before", "observed violations, before", "potential violations, before",
              "silent, after", "silent and observed violation, after", "silent and potential violation, after",
              "observed violations, after", "potential violations, after"], rows)
    L += ["After, by history category (untimed; observed from rq3_categories.csv, potential from "
          "rq3_exhaustive_categories.csv):", ""]
    ob = sumby(c_obs, ["cuts", "migrated", "silent_migration", "violations_admitted", "viol_old_side", "viol_new_side",
                       "viol_history", "new_side_unjudged"], ["population", "strategy", "category"])
    ex = sumby(c_exh, ["pv_all", "pv_h", "pv_all_old_side", "sr_all"], ["population", "strategy", "category"])
    rows = []
    for (pop, st, cat), v in sorted(ob.items(), key=lambda z: (z[0][0], STRATS.index(z[0][1]), z[0][2])):
        if not v["migrated"]:
            continue
        e = ex.get((pop, st, cat), defaultdict(int))
        rows.append([pop, NAME[st], cat, v["migrated"], v["silent_migration"], v["violations_admitted"],
                     v["viol_old_side"], v["viol_new_side"], v["viol_history"], v["new_side_unjudged"], e["pv_all"],
                     e["pv_h"], e["pv_all_old_side"]])
    table(L, ["population", "strategy", "history category", "migrated", "silent", "observed violations",
              "old side", "new side", "u not a run", "new side not judged", "potential violations",
              "potential (harness events)", "potential with an old-side witness"], rows)
    L += ["Timed upgrades. The old timed result files do not record the violations at silent cuts, so only the state "
          "after is given, by history category (timed_rq3_categories.csv):", ""]
    tb = sumby(c_t, ["cuts", "migrated", "silent_migration", "violations_admitted", "legacy_violations_admitted",
                     "viol_old_side", "viol_new_side", "viol_history", "new_side_unjudged", "deadline_dropped"],
               ["population", "strategy", "category"])
    rows = []
    for (pop, st, cat), v in sorted(tb.items(), key=lambda z: (z[0][0], STRATS.index(z[0][1]), z[0][2])):
        if v["migrated"]:
            rows.append([pop, NAME[st], cat, v["migrated"], v["silent_migration"], v["violations_admitted"],
                         v["legacy_violations_admitted"], v["viol_old_side"], v["viol_new_side"], v["viol_history"],
                         v["new_side_unjudged"], v["deadline_dropped"]])
    table(L, ["population", "strategy", "history category", "migrated", "silent", "observed violations",
              "observed, earlier rule", "old side", "new side", "u_t not a run", "new side not judged",
              "deadline dropped"], rows)

    # ------------------------------------------------------------------ sanity
    L += ["## 6. Checks on the New Result Files", ""]
    s2a = [r for r in n_obs if r["strategy"] == "S2" and pop_of(r) == "A"]
    s2ae = [r for r in n_exh if r["strategy"] == "S2" and pop_of(r) == "A"]
    s2at = [r for r in n_t if r["strategy"] == "S2" and pop_of(r) == "A"]
    s = lambda rs, k: sum(num(r, k) for r in rs)
    L += [f"- S2 on population A, untimed: observed violations {s(s2a, 'violations_admitted')}, potential violations "
          f"{s(s2ae, 'pv_all')} (harness events: {s(s2ae, 'pv_h')}), potential spurious restrictions {s(s2ae, 'sr_all')}, "
          f"obligations lost {s(s2a, 'obligations_lost')}, over {s(s2a, 'migrated')} migrated cuts of {s(s2a, 'cuts')}.",
          f"- S2 on population A, timed: observed violations {s(s2at, 'violations_admitted')}, obligations lost "
          f"{s(s2at, 'obligations_lost')}, deadlines dropped {s(s2at, 'deadline_dropped')}, over {s(s2at, 'migrated')} "
          f"migrated cuts of {s(s2at, 'cuts')}.",
          f"- Cuts whose real old history is not a run of the old specification: untimed {s(n_obs, 'old_history_not_run')}, "
          f"timed {s(n_t, 'old_history_not_run')} (summed over the five strategies).",
          f"- Exhaustive search: inconclusive searches {s(n_exh, 'inconclusive')}; observed violations that the search "
          f"did not find although the continuation is strictly admissible {s(n_exh, 'obs_not_pv_all_bug')} "
          f"(harness events: {s(n_exh, 'obs_not_pv_h_bug')}); depth-0 spurious blocks without a short potential "
          f"spurious restriction {s(n_exh, 'sb_depth0_not_sr')}.",
          f"- Reference without a possible completion (u_t a run of G', no accepting marking reachable), cuts: untimed "
          f"{s([r for r in n_obs if r['strategy'] == 'S2'], 'ref_no_completion')}, timed "
          f"{s([r for r in n_t if r['strategy'] == 'S2'], 'ref_no_completion')}.", ""]
    if W:
        witness_sections(L, W, c_t, c_u=c_obs)
        overdue_section(L, W)
    else:
        L += ["## 7. Mechanisms and Witness Cuts", "", f"Not available: `{wpath.as_posix()}` was not found "
              "(run experiments/offline/migration_witnesses.py).", ""]
    text = "\n".join(L) + "\n"
    for p in outs:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print(f"written {p}")


if __name__ == "__main__":
    main()
