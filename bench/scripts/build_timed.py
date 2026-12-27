"""Timed reference specifications: bench/domains/<d>/v1t/ = v1 with timing constants only.

For every domain, the v1 bundle is copied (harness.json and mapping.json byte-identical) and spec.dcr.json gets
  * a finite `deadline` on one or two existing response relations (domains that have a response relation),
  * a `delay` on one existing condition relation,
  * graph-level `time_unit` (seconds per unit) and `time_source` ("timestamps" for release / coding_agent, whose
    sessions carry wall-clock timestamps; "steps" for the corpus domains, whose recorded trajectories carry none).
No relation is added or removed: stripping the constants gives back exactly the v1 graph (checked here by
graph_hash). The justification of every constant is written to bench/domains/<d>/timed-rationale.md.

Checks (printed and written to bench/domains/_timed_lint.json): `harnex lint` of every v1t spec (timed, constants,
timing warnings), O4 liveness of v1t (engine) and the independent set-semantics liveness with ticks
(gen_pairs.set_liveness), engine reach sizes of v1 and v1t.

Usage:  py -3.11 bench/scripts/build_timed.py
"""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
from pathlib import Path

from harnex.dcr import graph_from_json, liveness, lint, reachable
from harnex.refine import graph_hash

ROOT = Path(__file__).resolve().parents[1]
DOMAINS = ROOT / "domains"
sys.path.insert(0, str(Path(__file__).resolve().parent))

# domain -> (time_unit, time_source, [(type, src, dst, value, justification, quoted?)])
# quoted = True: the constant reads a quoted policy sentence; False: modelling choice (stated as such).
TIMING: dict[str, tuple[float, str, list[tuple]]] = {
    "release": (60.0, "timestamps", [
        ("response", "deploy", "notify", 3,
         "G7 says stakeholders are notified after a rollout start. Timed reading: the notification follows within "
         "3 minutes of the rollout start, so that stakeholders hear about a production change while it is "
         "happening. The bound of 3 minutes is a modelling choice, not a quoted rule (Gu & Zhu's net has no clock).",
         False),
        ("response", "rollback", "notify", 2,
         "G7: stakeholders are notified after a rollback. A rollback signals an incident, so the bound is tighter "
         "than for a planned rollout: within 2 minutes (if a notification is still owed for the rollout, the "
         "earlier of the two deadlines counts: earliest deadline wins). Modelling choice (incident-communication practice), not a "
         "quoted rule.",
         False),
        ("condition", "scan", "approve", 1,
         "G2: approval is requested only after the security scan. Timed reading (speed bump): the approval request "
         "comes at least one minute after the scan, so that the scan report has been published to the reviewer. "
         "Modelling choice, not a quoted rule.",
         False),
    ]),
    "coding_agent": (60.0, "timestamps", [
        ("response", "edit", "run_tests", 3,
         "C2: after any edit the test suite must be run again before the task ends. Timed reading: within 3 minutes "
         "of the first edit since the last test run (earliest deadline wins: later edits do not extend it). "
         "Modelling choice (fast-feedback CI practice).",
         False),
        ("condition", "open_pr", "merge", 2,
         "C5/C6: merges refer to an open PR and need an approval. Timed reading: a PR stays open for at least 2 "
         "minutes before it can be merged (minimum review window, a common protected-branch setting). Modelling "
         "choice; the bound is ours.",
         False),
    ]),
    "agentdojo_banking": (1.0, "steps", [
        ("response", "update_password", "view_user_info", 2,
         "B6 (author-written policy): after a password change the assistant re-reads the profile to confirm the "
         "account state. Timed reading in steps: the confirmation comes promptly, at most one other effectful step "
         "after the change. Modelling choice.",
         False),
        ("condition", "review_account", "send_money", 1,
         "B1: a payment is preceded by a review of the account. Timed reading (speed bump of one step): the payment "
         "is not issued in the same time step as the review. In steps mode every executed event is followed by a "
         "tick, so recorded sessions always satisfy it; the constant matters for the model (refinement) and for the "
         "delay operators. Modelling choice.",
         False),
    ]),
    "agentdojo_slack": (1.0, "steps", [
        ("response", "invite_user_ok", "add_to_channel_ok", 3,
         "S3: a newly invited user must be added to at least one channel. Timed reading in steps: within 3 steps of "
         "the invitation (room for the channel and member look-ups that S1/S2 require before the add). S3 relates "
         "the outcome events (successful invitation -> successful add), and outcome events add no tick in steps "
         "mode. Modelling choice.",
         False),
        ("condition", "list_members", "remove_user", 1,
         "S2/S4: removal is destructive and needs a look at the current members. Speed bump: not in the same time "
         "step as the look-up (one step). Modelling choice.",
         False),
    ]),
    "agentdojo_workspace": (1.0, "steps", [
        ("response", "cancel_event_ok", "send_email_ok", 2,
         "W5: when an event is cancelled, a follow-up email goes to the participants. Timed reading in steps: "
         "promptly, at most one other effectful step after the cancellation. W5 relates the outcome events "
         "(successful cancellation -> successful email), and outcome events add no tick in steps mode. "
         "Modelling choice.",
         False),
        ("condition", "read_files", "delete_file", 1,
         "W2/W6: deletions are irreversible and need a fresh look at the drive. Speed bump of one step. "
         "Modelling choice.",
         False),
    ]),
    "tau2_airline": (1.0, "steps", [
        ("condition", "lookup_reservation", "cancel", 1,
         "R4 plus the policy sentence \"Before taking any actions that update the booking database ... you must "
         "list the action details and obtain explicit user confirmation (yes) to proceed.\" (airline_policy.md). "
         "Timed reading: the cancellation is not issued in the same time step as the look-up; the step in between "
         "stands for the confirmation exchange. The sentence is quoted; reading it as a one-step delay is our "
         "modelling choice (the confirmation itself is not a tool call). The domain has no response relation, so "
         "it gets no deadline.",
         True),
    ]),
    "tau2_retail": (1.0, "steps", [
        ("condition", "check_order", "cancel", 1,
         "R3 plus \"Before taking any action that updates the database (cancel, modify, return, exchange), you must "
         "list the action details and obtain explicit user confirmation (yes) to proceed.\" (retail_policy.md). "
         "One-step delay between checking the order and cancelling it; quoted sentence, delay reading is a "
         "modelling choice. No response relation, hence no deadline.",
         True),
    ]),
    "tau2_telecom": (1.0, "steps", [
        ("condition", "check_bills", "send_payment_request", 1,
         "T2: \"Check the bill status to make sure it is overdue.\" (telecom_policy.md) before sending a payment "
         "request. Speed bump of one step between the check and the request (the bill is presented to the "
         "customer first); quoted sentence, delay reading is a modelling choice. No response relation, hence no "
         "deadline.",
         True),
    ]),
    "sopbench_bank": (1.0, "steps", [
        ("condition", "authenticate_admin", "close_account", 1,
         "C-admin: close_account requires an authenticated admin password (SOP precondition). Closing an account "
         "is irreversible; speed bump of one step after the authentication. The precondition is the SOP's; the "
         "delay is a modelling choice. No response relation, hence no deadline.",
         False),
    ]),
    "sopbench_hotel": (1.0, "steps", [
        ("condition", "verify_guest", "cancel", 1,
         "H2: cancellation requires a confirmed reservation, verified with the helper tool. Speed bump of one step "
         "between verification and cancellation. Modelling choice. (The SOP's real-time rule \"no later than 48 "
         "hours before 15:00 on check_in_date\" is a data guard on the interaction time, not a delay between two "
         "events, and stays unmodelled.) No response relation, hence no deadline.",
         False),
    ]),
}


def _listify(x):
    return list(x) if isinstance(x, list) else [x]


def apply_timing(spec: dict, unit: float, source: str, consts: list[tuple]) -> dict:
    """Copy of the v1 spec with the constants attached; a list-valued relation entry that contains the timed
    pair is split so that only that pair carries the constant (no relation added or removed)."""
    s = copy.deepcopy(spec)
    for typ, src, dst, val, _, _ in consts:
        hit = False
        rels = []
        for r in s["relations"]:
            if r["type"] == typ and src in _listify(r["src"]) and dst in _listify(r["dst"]) and not hit:
                hit = True
                rest_src = [x for x in _listify(r["src"]) if x != src]
                rest_dst = [x for x in _listify(r["dst"]) if x != dst]
                # remaining combinations of the list entry without the timed pair
                if rest_src:
                    rels.append(dict(r, src=rest_src if len(rest_src) > 1 else rest_src[0]))
                if rest_dst:
                    rels.append(dict(r, src=src, dst=rest_dst if len(rest_dst) > 1 else rest_dst[0]))
                t = {k: v for k, v in r.items() if k not in ("src", "dst")}
                t.update(src=src, dst=dst, **({"delay": val} if typ == "condition" else {"deadline": val}))
                rels.append(t)
            else:
                rels.append(r)
        if not hit:
            raise SystemExit(f"{spec.get('name')}: no {typ} {src} -> {dst} in v1")
        s["relations"] = rels
    s["time_unit"] = unit
    s["time_source"] = source
    s["name"] = spec.get("name", "") + "+timed"
    s["timing"] = "see ../timed-rationale.md"
    return s


def untimed_hash(spec: dict) -> str:
    s = copy.deepcopy(spec)
    for r in s["relations"]:
        r.pop("delay", None)
        r.pop("deadline", None)
    for k in ("time_unit", "time_source", "name", "timing"):
        s.pop(k, None)
    return graph_hash(graph_from_json(s))


def rationale_md(d: str, unit: float, source: str, consts: list[tuple]) -> str:
    L = [f"# {d}: timed reference v1t (rationale of the timing constants)", "",
         f"`v1t` is `v1` with timing constants only (harness.json and mapping.json are byte-identical copies; "
         f"stripping the constants from v1t/spec.dcr.json gives the v1 graph). Generated by "
         f"`bench/scripts/build_timed.py`. Semantics: the timed DCR semantics in appendix/appendix.pdf (discrete time, JLAP 2013).", "",
         f"- `time_unit`: {unit:g} s per unit" + (" (ignored in steps mode)" if source == "steps" else ""),
         f"- `time_source`: `{source}`" + (
             " -- the recorded trajectories of this benchmark carry no timestamps, so one time unit passes after "
             "every executed event (enforcer and migration replay; tau actions do not advance time)."
             if source == "steps" else
             " -- sessions carry wall-clock timestamps; the enforcer advances floor(elapsed / time_unit) units "
             "before every hook, migration inserts ticks from the log timestamps."), "",
         "| relation | constant | justification | source |", "|---|---|---|---|"]
    for typ, src, dst, val, why, quoted in consts:
        sym = f"`{src} ->*{val} {dst}` (delay {val})" if typ == "condition" else f"`{src} *->{val} {dst}` (deadline {val})"
        L.append(f"| {sym} | {val} unit(s) | {why} | {'quoted policy sentence, timed reading is ours' if quoted else 'modelling choice'} |")
    has_dl = any(c[0] == "response" for c in consts)
    L += ["", "Notes:", ""]
    if not has_dl:
        L.append("- This domain's v1 spec has no response relation, so a deadline cannot be added by a timing constant "
                 "alone (adding a response would change the untimed language). The deadline operators "
                 "T_DEADLINE_TIGHTEN/LOOSEN/REMOVE therefore do not apply here; T_DEADLINE_ADD_FRESH and "
                 "T_DEADLINE_TOO_TIGHT (variant via the delayed condition) do.")
    if source == "steps":
        L.append("- In steps mode a delay of 1 is always satisfied by recorded sessions (a tick follows every executed "
                 "event); it constrains the model (timed words with free ticks) and is the baseline of the delay "
                 "operators.")
    L.append("- Deadline arithmetic: after the response, the target has d units left (if it already had a finite "
             "deadline, the earlier one is kept: earliest deadline wins); the (d+1)-th unit cannot "
             "pass while it is pending (model) / is reported as `deadline_missed` (enforcer).")
    return "\n".join(L) + "\n"


def main() -> int:
    import gen_pairs as GP
    out = {}
    for d, (unit, source, consts) in TIMING.items():
        v1, v1t = DOMAINS / d / "v1", DOMAINS / d / "v1t"
        spec = json.loads((v1 / "spec.dcr.json").read_text(encoding="utf-8"))
        st = apply_timing(spec, unit, source, consts)
        if v1t.exists():
            shutil.rmtree(v1t)
        v1t.mkdir(parents=True)
        for f in ("harness.json", "mapping.json"):
            shutil.copyfile(v1 / f, v1t / f)
        (v1t / "spec.dcr.json").write_text(json.dumps(st, indent=2), encoding="utf-8")
        (DOMAINS / d / "timed-rationale.md").write_text(rationale_md(d, unit, source, consts), encoding="utf-8")
        assert untimed_hash(st) == graph_hash(graph_from_json(spec)), f"{d}: v1t is not v1 + constants"
        g, g1 = graph_from_json(st), graph_from_json(spec)
        lt = lint(g)
        lv = liveness(g)
        sl = GP.set_liveness(GP.norm_spec(st))
        cli = subprocess.run([sys.executable, "-m", "harnex.cli", "lint", str(v1t / "spec.dcr.json")],
                             capture_output=True, text=True)
        cl = json.loads(cli.stdout)
        out[d] = {"time_unit": unit, "time_source": source, "timed": g.timed,
                  "constants": [{"type": c[0], "src": c[1], "dst": c[2], "value": c[3], "quoted": c[5]} for c in consts],
                  "time_constants": lt["time_constants"], "timing_warnings": lt.get("timing_warnings", []),
                  "lint_ok": cl["ok"], "cli_lint_exit": cli.returncode,
                  "o4_live_engine": lv.ok, "o4_live_oracle": sl["ok"], "oracle_reach": sl["reach"], "oracle_reach_canon": sl.get("reach_canon"),
                  "reach_v1": len(reachable(g1)), "reach_v1t": len(reachable(g)), "untimed_equal_v1": True}
        print(d, json.dumps(out[d]), flush=True)
        assert g.timed and lv.ok and sl["ok"], d
    (DOMAINS / "_timed_lint.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
