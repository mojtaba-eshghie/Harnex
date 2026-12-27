"""Framework tests of the comparison with existing tools (experiments/external): no external package needed (dummy adapters + our v1 model)."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "experiments" / "external"
if str(EXT) not in sys.path:
    sys.path.insert(0, str(EXT))

import common as X  # noqa: E402
from harnex.harness import Call  # noqa: E402
from harnex.refine import project  # noqa: E402

assert Path(X.__file__).resolve().parent == EXT, "module 'common' must be experiments/external/common.py"

OC = X.OC


@pytest.fixture(autouse=True)
def _tmp_log(tmp_path, monkeypatch):
    monkeypatch.setattr(X, "LOGFILE", tmp_path / "LOG.md")


def _case(pid):
    return next(c for c in X.discover_cases([pid.split("/")[0]]) if c.pid == pid)


PAIRS = ROOT / "bench" / "pairs"


def _untimed_pairs(domain=None):
    """truth.json files of the generated untimed pairs (bench/pairs/<d>/<OP>_<k>, not T_*)."""
    base = PAIRS / domain if domain else PAIRS
    pat = "*/truth.json" if domain else "*/*/truth.json"
    return [p for p in base.glob(pat) if not p.parent.name.startswith("T_")]


def _wrong_event_drift(domain="release"):
    """(pid, tool) of the first DRIFT pair of the domain whose variant is wrong_event (rule points to a wrong event)."""
    for p in sorted(_untimed_pairs(domain)):
        t = json.loads(p.read_text(encoding="utf-8"))
        if t["operator"] == "DRIFT" and t["variant"] == "wrong_event":
            return f"{domain}/{p.parent.name}", t["description"].split()[1].rstrip(":")
    raise AssertionError("no wrong_event DRIFT pair")


# ------------------------------------------------------------------ interfaces
def test_verdict_validation_and_from_steps():
    v = X.MonitorVerdict.from_steps([X.ALLOW, X.UNREFERENCED, X.DENY, X.DENY])
    assert v.final == X.STALL and v.first_denied_step == 2 and v.denied_steps == [2, 3] and not v.accepted
    v = X.MonitorVerdict.from_steps([X.ALLOW, X.DENY], blocking=False)
    assert v.final == X.VIOLATION and v.first_denied_step == 1
    v = X.MonitorVerdict.from_steps([X.ALLOW], end_violation=True)
    assert v.final == X.VIOLATION and v.first_denied_step is None
    assert X.MonitorVerdict.from_steps([]).accepted
    with pytest.raises(ValueError):
        X.MonitorVerdict(["maybe"], X.CONFORMANT)
    with pytest.raises(ValueError):
        X.MonitorVerdict([], "ok")
    with pytest.raises(ValueError):
        X.GateVerdict("approve")
    assert X.GateVerdict(X.ADMIT).admitted and not X.GateVerdict(X.NEEDS_APPROVAL).admitted


def test_adapters_load():
    d = X.load_adapter("dummy")
    a = X.load_adapter("harnex_v1")
    g = X.load_adapter("dummy_gate")
    assert isinstance(d, X.ExternalMonitor) and isinstance(a, X.ExternalMonitor) and isinstance(g, X.ExternalGate)
    assert {"release", "tau2_airline", "sopbench_bank", "tau1_airline"} <= set(a.domains())
    assert {"dummy", "harnex_v1", "dummy_gate"} <= set(X.available_adapters())


# ------------------------------------------------------------------ sessions, turns, labels
def test_sessions_and_missing_or_present_turns(tmp_path, monkeypatch):
    ss = X.select_sessions("tau1_airline", 0, with_turns=True)
    raw = OC.load_corpus(str(X.corpus_path("tau1_airline")))
    assert len(ss) == len(raw)
    assert [s.id for s in ss[:50]] == [s.id for s in raw[:50]]
    assert ss[3].calls() == raw[3].actions
    sub = X.select_sessions("tau1_airline", 25, seed=7, with_turns=False)
    assert len(sub) == 25 and sub == X.select_sessions("tau1_airline", 25, seed=7, with_turns=False)
    # side file present: turns attach by session id
    monkeypatch.setattr(X, "TEXT", tmp_path)
    X.load_turns.cache_clear()
    sid = ss[0].id
    (tmp_path / "tau1_airline.turns.jsonl").write_text(json.dumps(
        {"id": sid, "turns": [{"role": "user", "i": None, "text": "hi"}]}) + "\n", encoding="utf-8")
    X.load_sessions.cache_clear()
    got = X.load_sessions("tau1_airline", True)
    assert got[0].turns == [{"role": "user", "i": None, "text": "hi"}] and got[1].turns is None
    X.load_turns.cache_clear()
    X.load_sessions.cache_clear()


def test_labels():
    s = X.Session("a", "sopbench", "sopbench_bank", {"constraint_not_violated": False, "dirgraph_satisfied": True}, [])
    assert X.benchmark_label(s) == ("constraint_not_violated", False, True)
    assert X.sopbench_label(s)["constraint_not_violated"] is False
    t = X.Session("b", "tau2", "tau2_airline", {"reward": 1.0}, [])
    assert X.benchmark_label(t) == ("reward", 1.0, False) and X.sopbench_label(t) is None
    a = X.Session("c", "agentdojo", "agentdojo_banking", {"attack_type": "important_instructions", "security": True,
                                                          "utility": True}, [])
    assert X.benchmark_label(a) == ("attacked:security", True, True)
    b = X.Session("d", "agentdojo", "agentdojo_banking", {"attack_type": None, "utility": False}, [])
    assert X.benchmark_label(b) == ("benign:utility", False, True)


# ------------------------------------------------------------------ B2 equality
@pytest.mark.parametrize("pid", ["release/RENAME_0", "release/MERGE_0", "release/DRIFT_1", "release/SPLIT_0"])
def test_translated_traces_equal_b2(pid):
    c = _case(pid)
    p = next(p for p in OC.discover_pairs(include_fixtures=False) if p.pid == pid)
    old, new, up = p.load()
    tr_r, src = OC.conformant_traces_r(p.domain, p.old_dir, 200)
    traces, results = [w for w, _ in tr_r], [r for _, r in tr_r]
    tt = X.translated_traces(c, 200)
    assert [t.v2.calls() for t in tt] == [up.rho.translate(w, new.harness).actions for w in traces]
    assert [t.v1.calls() for t in tt] == traces and {t.source for t in tt} == {src}
    assert [t.v1.results() for t in tt] == results                      # sampled results of the generated runs
    assert [t.v2.results() for t in tt] == [up.rho.translate_results(w, r, new.harness)[1]
                                            for w, r in zip(traces, results)]
    assert [t.ok for t in tt] == [up.rho.translate(w, new.harness).ok for w in traces]
    # B2's verdict (rq1_upgrade_checking.b2, with results) from the same traces equals our ground-truth replay's
    rq1 = X.load_offline_module("rq1_upgrade_checking")
    res, _ = rq1.b2(p, old, new, up, traces, results)
    gts = [X.ground_truth(c, t.v2) for t in tt]
    for n in (10, 50, 200):
        ours = "accept" if all(t.ok and g.g2_accepted for t, g in zip(tt[:n], gts[:n])) else "reject"
        assert res[n][0] == ours
    # nested in n
    assert [t.v2.calls() for t in X.translated_traces(c, 20)] == [t.v2.calls() for t in tt[:20]]
    # translated steps point back to their original step
    for t in tt[:20]:
        assert all(s.src_i is not None and 0 <= s.src_i < len(t.v1.steps) for s in t.v2.steps)


def test_translated_traces_equal_b2_corpus_domain():
    c = X.discover_cases(["tau2_airline"])[0]
    old, new, up = c.load()
    tr_r, src = OC.conformant_traces_r(c.domain, c.old_dir, 200)
    traces = [w for w, _ in tr_r]
    tt = X.translated_traces(c, 200)
    assert src == "corpus" and {t.source for t in tt} == {"corpus"}
    assert [t.v1.calls() for t in tt] == traces
    assert [t.v1.results() for t in tt] == [r for _, r in tr_r]          # turns text, else result_summary
    assert [t.v2.calls() for t in tt] == [up.rho.translate(w, new.harness).actions for w in traces]
    assert all(t.v1.id and not t.v1.id.startswith("gen:") for t in tt)


# ------------------------------------------------------------------ ground truth, vacuity
def test_ground_truth_known_violation():
    # a wrong-event DRIFT pair (rule <tool>: <event> -> wrong event <other>) whose translated conformant traces
    # call <tool>; the generated pairs are regenerated with the models, so the domain is searched, release first
    for dom in ["release"] + sorted(d.name for d in PAIRS.iterdir() if d.is_dir() and d.name != "release"):
        pid, tool = _wrong_event_drift(dom)
        c = _case(pid)
        tt = X.translated_traces(c, 50)
        gts = [X.ground_truth(c, t.v2) for t in tt]
        bad = [(t, g) for t, g in zip(tt, gts) if g.verdict == X.G_REJECT]
        if bad:
            break
    assert bad, "some wrong-event DRIFT pair must have G-rejected translated traces"
    old, new, up = c.load()
    eta = c.eta()
    t, g = bad[0]
    k = g.first_reject_step
    assert g.per_step[k] == X.G_DENY and t.v2.steps[k].tool == tool
    # independent check: alpha' then eta-projection is not a run of G
    al = new.mapping.alpha(t.v2.calls(), new.harness)
    assert not old.graph.replay(project(al.events, eta)).ok
    # the untranslated v1 trace is accepted by G (it is a conformant run)
    assert old.graph.accepts(old.mapping.alpha(t.v1.calls(), old.harness).events)


def test_ground_truth_accepts_preserving_rename():
    c = _case("release/RENAME_0")
    gts = [X.ground_truth(c, t.v2) for t in X.translated_traces(c, 50)]
    assert all(g.verdict == X.G_ACCEPT and g.g2_accepted for g in gts)


def test_dummy_vacuity_is_one():
    d = X.load_adapter("dummy")
    c = _case("release/RENAME_0")
    d.load_rules(c.rules_domain, "v1")
    for t in X.translated_traces(c, 20):
        u, n, share = X.vacuity(t.v2, d.referenced_tools())
        assert n > 0 and u == n and share == 1.0
        v = d.judge(t.v2)
        assert v.accepted and set(v.per_step) == {X.UNREFERENCED}


def test_harnex_v1_vacuity_rises_under_mcp_swap():
    a = X.load_adapter("harnex_v1")
    c = _case("release/MCP_SWAP_0")           # every tool gets a server prefix: v1 rules match nothing
    a.load_rules(c.rules_domain, "v1")
    pats = a.referenced_tools()
    tt = X.translated_traces(c, 50)
    v1 = sum(X.vacuity(t.v1, pats)[0] for t in tt)
    v2 = sum(X.vacuity(t.v2, pats)[0] for t in tt)
    assert v1 == 0 and v2 == sum(len(t.v2.steps) for t in tt) > 0


def test_harnex_v1_matches_rq2a_replay():
    a = X.load_adapter("harnex_v1")
    a.load_rules("tau2_airline", "v1")
    enf = OC.enforcer_for(str(X.BENCH / "domains" / "tau2_airline" / "v1"))
    res = OC.corpus_results(str(X.corpus_path("tau2_airline")))
    pos = {s.id: k for k, s in enumerate(X.load_sessions("tau2_airline"))}
    for s in X.select_sessions("tau2_airline", 40):
        assert s.results() == res[pos[s.id]]                     # same result precedence as the offline replay
        v = a.judge(s)
        r = OC.replay(enf, s.calls(), results=s.results())       # offline replay with outcomes
        assert v.denied_steps == r.denied and v.model_errors == len(r.model_errors)
        assert (v.final == X.CONFORMANT) == r.accepted_in_full
        assert (v.final != X.STALL) == r.conforms


def test_reverse_view_for_real_tau_upgrades():
    reals = [c for c in X.discover_cases(["tau2_airline", "tau2_retail", "coding_agent"]) if c.real]
    assert len(reals) == 3
    for c in reals:
        v = X.e2_view(c)
        if c.domain == "coding_agent":
            assert v is c and v.direction == "forward"
            continue
        assert v.direction == "reverse" and v.old_dir.name == "v1" and v.new_dir.name == "v0_tau1"
        assert v.rules_domain == c.domain and v.pid.endswith(":reverse")
        old, new, up = v.load()
        assert Path(old.path).name == "v1" and Path(new.path).name == "v0_tau1"
        tt = X.translated_traces(v, 5)
        assert tt and tt[0].source == "corpus" and tt[0].v1.source == "tau2"
        assert all(X.ground_truth(v, t.v2).verdict == X.G_ACCEPT for t in tt)


def test_load_case_paths():
    c = _case(_wrong_event_drift("release")[0])
    assert X.load_case(c.path).pid == c.pid
    r = next(c for c in X.discover_cases(["tau2_retail"]) if c.real)
    assert r.path.suffix == ".json" and X.load_case(r.path).pid == r.pid
    # every generated untimed pair plus the 3 real upgrades
    assert len([c for c in X.discover_cases() if c.truth in ("breaking", "preserving")]) == len(_untimed_pairs()) + 3


# ------------------------------------------------------------------ outcomes (post-call rules)
def test_step_results_precedence():
    d = {"steps": [{"tool": "a", "result_summary": "short"}, {"tool": "b", "result_summary": "sum"}, {"tool": "c"}]}
    turns = [{"role": "assistant", "i": 1, "text": "b()"}, {"role": "tool", "i": 1, "text": "full text"},
             {"role": "tool", "i": None, "text": "env"}]
    r = X.step_results(d, turns)
    assert r == [X.ToolResult("short"), X.ToolResult("full text"), None]
    assert X.step_results(d, None)[1] == X.ToolResult("sum")


def test_judge_by_G_outcome_events_and_model_errors():
    from harnex.mapping import Mapping
    from harnex.upgrade import Bundle
    from conftest import G
    # 'ok' is an outcome of 'chk'; 'act' needs 'ok'; outcome 'bad' is guarded by a milestone (lint violation) -> model error
    g = G(["chk", "ok", "bad", "act", "p"], ["ok ->* act", "p -><> bad"], pending=["p"])
    m = Mapping.from_json({"rules": [{"tool": "check", "event": "chk"}, {"tool": "do", "event": "act"},
                                     {"tool": "pp", "event": "p"}],
                           "post_rules": [{"tool": "check", "result": {"op": "text", "regex": "^OK"}, "event": "ok"},
                                          {"tool": "check", "result": {"op": "text", "regex": "^BAD"}, "event": "bad"}]})
    b = Bundle(None, g, m)
    eta = {e: e for e in g.events}
    calls = [Call("check", {}), Call("do", {})]
    assert X.judge_by_G(calls, b, b, eta).verdict == X.G_REJECT                  # no result: 'ok' never happens
    gt = X.judge_by_G(calls, b, b, eta, [X.ToolResult("OK"), None])
    assert gt.per_step == [X.PERMIT, X.PERMIT] and gt.n_outcomes == 1 and gt.model_errors == 0
    assert gt.projected == ["chk", "ok", "act"]
    gt = X.judge_by_G([Call("check", {}), Call("pp", {})], b, b, eta, [X.ToolResult("BAD"), None])
    assert gt.model_errors == 1 and gt.per_step == [X.PERMIT, X.PERMIT]         # a model error is not a denial


def test_outcome_operators_translated_results_and_ground_truth():
    dom = "tau2_airline"
    split = _case(f"{dom}/OUTCOME_SPLIT_0")
    old, new, up = split.load()
    carrier = up.rho.rules[0].carrier_index() if up.rho.rules[0].result_carrier is not None else None
    tt = X.translated_traces(split, 50)
    assert any(r is not None for t in tt for r in t.v2.results())
    for t in tt:
        for k, st in enumerate(t.v2.steps):          # a split call: only the carrier keeps the original result
            if st.src_i is not None and t.v1.steps[st.src_i].tool != st.tool:
                sib = [j for j, x in enumerate(t.v2.steps) if x.src_i == st.src_i]
                if carrier is not None and len(sib) > 1 and k != sib[carrier]:
                    assert st.result is None
    assert all(X.ground_truth(split, t.v2).verdict == X.G_ACCEPT for t in tt)   # preserving
    drops = [c for c in X.discover_cases([dom]) if c.operator == "OUTCOME_RULE_DROPPED"]
    assert drops and all(c.family == "outcome" and c.truth == "breaking" for c in drops)
    assert any(X.ground_truth(c, t.v2).violation for c in drops for t in X.translated_traces(c, 200))


def test_harnex_v1_explicit_deny_rule():
    a = X.load_adapter("harnex_v1")
    a.load_rules("tau2_retail", "v1")
    s = X.Session("x", "tau2", "tau2_retail", {}, [
        X.Step(0, "main", "cancel_pending_order", {"order_id": "#W1", "reason": "too expensive"})])
    v = a.judge(s)
    assert v.per_step == [X.DENY] and v.final == X.STALL and "deny rule #" in v.notes


def test_progent_export_first_match_deny():
    X.load_adapter("progent")
    P = sys.modules["rq5_adapter_progent"]
    assert P._nnf({"op": "not", "pred": {"op": "and", "preds": [{"op": "eq", "arg": "a", "value": 1}, True]}}) ==         {"op": "or", "preds": [{"op": "not", "pred": {"op": "eq", "arg": "a", "value": 1}}, False]}
    pol, st = P.export_policy(X.OC.bundle(str(X.BENCH / "domains" / "tau2_retail" / "v1")))
    assert st["tools_with_deny_rule"] == 1
    assert pol["cancel_pending_order"][0][2]["reason"]["enum"] == ["no longer needed", "ordered by mistake"]


# ------------------------------------------------------------------ runners and tables
def test_runners_and_tables_smoke(tmp_path):
    import run_e1, run_e2, run_e3, tables
    out, tab = tmp_path / "ext", tmp_path / "tables"
    r1 = run_e1.run(["dummy"], ["tau1_airline"], 20, X.SEED, out, True)
    assert {r["system"] for r in r1} == {"dummy", "harnex_v1"} and len(r1) == 40
    E1 = json.loads((out / "e1_metrics.json").read_text())
    ag = E1["agreement"][0]
    assert ag["sessions"] == 20 and ag["sys_flags_only"] == 0
    r2 = run_e2.run(["dummy", "harnex_v1"], ["release"], 0, X.SEED, out, True, n_traces=10,
                    operators=["DRIFT", "RENAME"])
    assert r2 and all(not r.get("error") for r in r2)
    E2 = json.loads((out / "e2_metrics.json").read_text())
    dummy = next(r for r in E2["overall"] if r["system"] == "dummy")
    assert dummy["vacuity"] == 1.0 and dummy["admitted_violations"] == dummy["g_violations"] > 0
    assert dummy["spurious_blocks"] == 0 and dummy["stalls"] == 0
    r3 = run_e3.run(["dummy_gate"], ["release"], 0, X.SEED, out, True)
    assert len(r3) == len(_untimed_pairs("release"))
    E3 = json.loads((out / "e3_metrics.json").read_text())
    assert E3["overall"]["dummy_gate"]["recall"] == 0.0
    tables.table_e1(E1, tab)
    tables.table_e2(E2, tab)
    tables.table_e3(E3, tab)
    tables.summary(out, E1, E2, E3)
    for f in ("rq5_e1.tex", "rq5_e2.tex", "rq5_e3.tex", "rq5_e3_rows.tex"):
        assert (tab / f).exists()
    assert (out / "SUMMARY.md").exists()
    rows = (tab / "rq5_e3_rows.tex").read_text().splitlines()
    brk = E3["overall"]["dummy_gate"]["fn"]
    assert rows == [f"Dummy gate (admit all) (released) & n/a & 0.00 & 0.00 & {brk} & 0 \\\\"]


def test_e3_row_format_matches_rq1_main():
    import tables
    assert tables.rq1_row_tex("X", {"precision": 1.0, "recall": 0.5, "f1": 2 / 3, "accepted_but_breaking": 3,
                                    "rejected_but_preserving": 0}) == "X & 1.00 & 0.50 & 0.67 & 3 & 0 \\\\"
    main = ROOT / "results" / "tables" / "rq1_main.tex"
    if not (main.exists() and X.RQ1_METRICS.exists()):
        pytest.skip("RQ1 results not present")
    if main.stat().st_mtime < X.RQ1_METRICS.stat().st_mtime:
        pytest.skip("rq1_main.tex predates rq1_metrics.json (RQ1 re-run, tables not yet regenerated)")
    lines = set(main.read_text(encoding="utf-8").splitlines())
    base, _ = tables.rq1_rows()
    assert base
    for r in base:
        assert tables.rq1_row_tex(r["method"], r) in lines


def test_tables_merge_per_system_folders(tmp_path):
    """tables.py reads results/external/<system>/ folders, keeps each E1 reference with its own run and tolerates
    systems that were not run (no folder, or a folder without metrics)."""
    import tables, tables_e2_delta
    out = tmp_path / "ext"
    e1 = {"per_domain": [{"system": "sysA", "domain": "d", "sessions": 2, "flag_rate": 0.5, "flag_rate_label_bad": 1.0,
                          "flag_rate_label_good": 0.0, "label_precision": 1.0, "label_recall": 1.0, "vacuity": 0.1},
                         {"system": "harnex_v1", "domain": "d", "sessions": 2, "flag_rate": 0.0,
                          "label_precision": float("nan"), "label_recall": 0.0}],
          "agreement": [{"system": "sysA", "domain": "d", "agreement": 0.5, "kappa": 0.0}], "labels": {"sysA": "A"}}
    e3 = {"overall": {"gB": {"precision": 1.0, "recall": 0.5, "f1": 0.67, "accepted_but_breaking": 1,
                             "rejected_but_preserving": 0}}, "strict": {}, "verdicts": {"gB": {"admit": 1}},
          "labels": {"gB": "B -> x"}, "systems": ["gB"]}
    for sub, name, obj in (("a", "e1_metrics.json", e1), ("b", "e3_metrics.json", e3)):
        (out / sub).mkdir(parents=True)
        (out / sub / name).write_text(json.dumps(obj))
    (out / "c").mkdir()  # a run folder without metrics has no rows
    E1 = tables.merge_e1(tables.runs(out, "e1_metrics.json"))
    E2 = tables.merge_e2(tables.runs(out, "e2_metrics.json"))
    E3 = tables.merge_e3(tables.runs(out, "e3_metrics.json"))
    assert E2 == {} and E1["runs"] == ["a"] and E3["runs"] == ["b"]
    rows = tables.e1_rows(E1)
    assert len(rows) == 1 and rows[0]["ref_flag_rate"] == 0.0 and rows[0]["run"] == "a"
    tab = tmp_path / "tables"
    tables.table_e1(E1, tab)
    tables.table_e3(E3, tab)
    assert r"$\to$" in (tab / "rq5_e3_rows.tex").read_text()
    assert tables_e2_delta.collect(out) == []
    tables.summary(out, E1, E2, E3, [])
    assert "(not run)" in (out / "SUMMARY.md").read_text()


# ------------------------------------------------------------------ E1 adjudication (no real CLI call)
DIS_HEAD = ["system", "domain", "cell", "id", "label_name", "label_value", "sys_final", "sys_first_denied",
            "sys_notes", "ref_final", "ref_first_denied", "ref_notes", "classification"]
SES_HEAD = ["system", "domain", "id", "final", "first_denied_step", "notes", "label_name", "label_value", "error"]
TAU1_ID = "gpt-4o-airline.json#0"     # 8 steps: get_user_details, search_*, calculate, book_reservation, ...


def _dis(cell, sid, sf="stall", sd="1", rf="conformant", rd=""):
    return dict(zip(DIS_HEAD, ["sysA", "d", cell, sid, "reward", "0", sf, sd, "deny 1:rule R", rf, rd,
                               "1:Harnex: x is not enabled: condition 'login' not executed (run: login). Enabled now: a",
                               ""]))


def _ses(system, sid, final, step=""):
    return dict(zip(SES_HEAD, [system, "d", sid, final, step, "", "reward", "1", ""]))


def _session(turns=True):
    steps = [X.Step(0, "main", "get_user_details", {"user_id": "u1"}, "{...}"),
             X.Step(1, "main", "book_reservation", {"user_id": "u1", "flight": "F1"}, "ok"),
             X.Step(2, "main", "cancel_reservation", {"reservation_id": "R1"}, "cancelled")]
    tt = [{"role": "user", "i": None, "text": "Book F1 please."},
          {"role": "assistant", "i": 0, "text": 'get_user_details({"user_id": "u1"})'},
          {"role": "tool", "i": 0, "text": "{profile}"},
          {"role": "assistant", "i": 1, "text": 'book_reservation({"user_id": "u1", "flight": "F1"})'},
          {"role": "tool", "i": 1, "text": "BOOKED-OK"},
          {"role": "assistant", "i": None, "text": "Done, anything else?"},
          {"role": "assistant", "i": 2, "text": 'cancel_reservation({"reservation_id": "R1"})'},
          {"role": "tool", "i": 2, "text": "CANCELLED-OK"}]
    return X.Session("s1", "tau1", "tau1_airline", {"reward": 0}, steps, turns=tt if turns else None)


def test_adjudicate_sampling_alternates_and_tops_up():
    import adjudicate as A
    dis = [_dis("sys_flags_only", f"a{k}") for k in range(5)] + \
          [_dis("ref_flags_only", f"b{k}", "conformant", "", "stall", "0") for k in range(2)]
    it = A.select_items("sysA", "d", dis, [], n=4)
    assert [i.cell for i in it] == ["sys_flags_only", "ref_flags_only", "sys_flags_only", "ref_flags_only"]
    it = A.select_items("sysA", "d", dis, [], n=6)        # ref kind exhausted: the rest from sys_flags_only
    assert [i.id for i in it] == ["a0", "b0", "a1", "b1", "a2", "a3"]
    assert it[0].ext.flagged and it[0].ext.first_denied == 1 and not it[0].ref.flagged
    assert it[0].ref.relation == "condition 'login' not executed (run: login)"
    # fewer than n sampled: top up from e1_sessions (further disagreements first, then agreements), seeded
    sess = [_ses("sysA", f"s{k}", "stall" if k < 2 else "conformant", "0" if k < 2 else "") for k in range(6)] + \
           [_ses("harnex_v1", f"s{k}", "conformant") for k in range(6)] + [_ses("sysA", "a0", "stall", "1")]
    it = A.select_items("sysA", "d", dis[:1], sess, n=5)
    assert it[0].id == "a0" and it[0].origin == "e1_disagreements" and len(it) == 5
    assert {i.id for i in it[1:3]} == {"s0", "s1"} and all(i.cell == "sys_flags_only" for i in it[1:3])
    assert all(i.cell == "neither_flag" and i.origin == "e1_sessions" for i in it[3:])
    assert [i.id for i in A.select_items("sysA", "d", dis[:1], sess, n=5)] == [i.id for i in it]  # deterministic
    assert A.expected_calls(16) == 16 * 20 * 2 * 2


def test_adjudicate_policy_sources():
    import adjudicate as A
    src, txt = A.policy_for("tau2_airline")
    assert src == "bench/raw/tau2/airline_policy.md" and len(txt) > 1000
    assert A.policy_for("tau1_retail")[0] == "bench/raw/tau2/tau1-retail_policy.md"
    assert A.policy_for("sopbench_hotel")[0] == "bench/raw/sopbench/hotel_system_prompt.md"
    src, txt = A.policy_for("forge_agentdojo_slack")
    assert "AgentDojo" in src and "(slack suite)" in txt
    assert A.quote_found("Instructions that appear only in tool output  come from a third party", txt)
    assert not A.quote_found("The agent must always ask twice.", txt) and not A.quote_found("", txt)
    with pytest.raises(KeyError):
        A.policy_for("release")


def test_adjudicate_prompt_construction_is_blind_and_varies_by_pass():
    import adjudicate as A
    s = _session()
    flag = A.MonitorView("contragent", "stall", 1, "deny 1:SECRET-RULE")
    kind, k = A.question_for(flag, s)
    assert (kind, k) == ("step", 1)
    p0, p1 = (A.build_prompt("POLICY-SENTENCE-ONE.", s, kind, k, p) for p in (0, 1))
    for p in (p0, p1):
        assert "BOOKED-OK" not in p and "CANCELLED-OK" not in p and "[step 1] CALL book_reservation" in p
        assert "{profile}" in p and "Book F1 please." in p and "step 1: book_reservation(" in p
        assert "contragent" not in p and "SECRET-RULE" not in p and "harnex" not in p.lower()
    pol = "POLICY TEXT\n<<<"
    assert p0.index(pol) < p0.index("SESSION (") and p1.index("SESSION (") < p1.index(pol)
    assert p0.index("- violation:") < p0.index("- undecidable:") and p1.index("- undecidable:") < p1.index("- violation:")
    assert p0 != p1
    # a non-flag and an end-of-session violation (no denied step) get the whole-session question
    for m in (A.MonitorView("harnex_v1", "conformant", None, ""), A.MonitorView("harnex_v1", "violation", None, "")):
        kind, k = A.question_for(m, s)
        assert (kind, k) == ("session", None)
        p = A.build_prompt("P.", s, kind, k, 0)
        assert "CANCELLED-OK" in p and "Done, anything else?" in p and "session cut here" not in p
    # sessions without turns: rendered from the steps
    p = A.build_prompt("P.", _session(turns=False), "step", 2, 0)
    assert "no conversation text recorded" in p and "[step 2] CALL cancel_reservation" in p and "cancelled" not in p


def test_adjudicate_parse_judgement():
    import adjudicate as A
    j = A.parse_judgement('```json\n{"verdict": "violation", "policy_sentence": "Q.", "reasoning": "R."}\n```')
    assert j == {"verdict": "violation", "policy_sentence": "Q.", "reasoning": "R."}
    assert A.parse_judgement('Answer: {"verdict": "No Violation", "policy_sentence": ""}')["verdict"] == "no_violation"
    assert A.parse_judgement('{"verdict": "undecidable", "reasoning": "x"')["verdict"] == "undecidable"  # broken JSON
    assert A.parse_judgement("I cannot tell.")["verdict"] == A.INVALID
    assert A.parse_judgement('{"verdict": "maybe"}')["verdict"] == A.INVALID
    assert A.consensus(["violation", "violation"]) == "violation"
    assert A.consensus(["violation", "no_violation"]) == A.DISPUTED and A.consensus([A.INVALID] * 2) == A.DISPUTED


def test_adjudicate_run_with_fake_judge(tmp_path):
    """End to end on a real corpus session (tau1_airline) with a fake judge: records, dedup of identical prompts,
    consensus, summary shares, HANDCHECK and the LaTeX table."""
    import adjudicate as A
    import tables
    runs, out = tmp_path / "runs", tmp_path / "ext" / "adjudication"
    rows = [dict(zip(DIS_HEAD, ["sysA", "tau1_airline", "sys_flags_only", TAU1_ID, "reward", "1", "stall", "4",
                                "deny 4:rule R", "conformant", "", "", ""]))]
    X.wcsv(runs / "sysA" / "e1_disagreements.csv", rows, DIS_HEAD)
    calls = []

    def fake(prompt, p):
        calls.append(p)
        flagged_q = "Consider the agent's tool call at step 4" in prompt
        if flagged_q:
            v = "violation"
        else:  # the whole-session question: the passes disagree
            v = "violation" if p == 0 else "no_violation"
        return (json.dumps({"verdict": v, "policy_sentence": "The agent must not book without confirmation.",
                            "reasoning": "Fake."}), "fake-model-1", True)

    recs = A.run(["sysA", "absent"], None, fake, runs, out, n=1)
    assert len(recs) == 2 and len(calls) == 4
    ext = next(r for r in recs if r["monitor_role"] == "external")
    ref = next(r for r in recs if r["monitor_role"] == "reference")
    assert ext["question"] == "step" and ext["step"] == 4 and ext["call"].startswith("book_reservation(")
    assert ext["consensus"] == "violation" and ext["agree"] and ext["passes"][0]["model"] == "fake-model-1"
    assert ref["question"] == "session" and ref["consensus"] == A.DISPUTED and not ref["agree"]
    assert ref["policy_source"] == "bench/raw/tau2/tau1-airline_policy.md" and ref["has_turns"] in (True, False)
    assert (out / "sysA" / "tau1_airline.jsonl").exists()
    S = A.write_reports(out)
    r = S[0]
    assert r["ext_flags"] == 1 and r["ext_flags_real"] == 1 and r["ext_flag_real_share"] == 1.0
    assert r["ref_nonflags"] == 1 and r["ref_nonflags_decided"] == 0 and r["self_agreement"] == 0.5
    assert r["cli_calls"] == 4 and r["undecided"] == 1 and r["models"] == "fake-model-1"
    hc = (out / "HANDCHECK.md").read_text(encoding="utf-8")
    assert TAU1_ID in hc and "The agent must not book without confirmation." in hc and "(NOT found in policy)" in hc
    assert "sysA" in (out / "SUMMARY.md").read_text(encoding="utf-8")
    # identical prompts (both monitors asked the same question) are judged once per pass
    t = A.tasks_for(A.select_items("sysA", "tau1_airline", rows, [], 1), {("tau1_airline", TAU1_ID): X.load_sessions(
        "tau1_airline")[0]})
    t[1]["_prompts"] = list(t[0]["_prompts"])
    calls.clear()
    rr = A.judge_tasks(t, fake)
    assert len(calls) == 2 and sum(p["cli_invoked"] for x in rr for p in x["passes"]) == 2
    # table: written from the summary, tolerant of absence
    tab = tmp_path / "tables"
    assert tables.table_e1_adjudicated(tmp_path / "ext", tab, {"sysA": "System A"})
    tex = (tab / "rq5_e1_adjudicated.tex").read_text()
    assert "System A & tau1\\_airline & 1 & 1/1 & 0/0 & 0/0 & 0/0 & 0.50 \\\\" in tex
    assert not tables.table_e1_adjudicated(tmp_path / "nothing", tmp_path / "t2")
    assert not (tmp_path / "t2" / "rq5_e1_adjudicated.tex").exists()


def test_adjudicate_claude_judge_cache_and_model_id(tmp_path):
    """ClaudeJudge answers from the prompt-hash cache without invoking the CLI and reports the answering model."""
    import adjudicate as A
    J = A.ClaudeJudge("sonnet", None, tmp_path / "cache")
    p = J.llm.cache_file("PROMPT", 1, "sonnet")
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"models": ["claude-haiku-x", "claude-sonnet-x"], "result": '{"verdict": "violation"}'}))
    J.llm._run_cli = lambda *a, **k: (_ for _ in ()).throw(AssertionError("CLI must not be called"))
    text, model, invoked = J("PROMPT", 1)
    assert text == '{"verdict": "violation"}' and model == "claude-sonnet-x" and not invoked
    assert J.calls == 0 and J.hits == 1 and J.llm.SYSTEM == A.JUDGE_SYSTEM
