import json
import threading

from harnex.enforcer import S0, S1, S2, Enforcer, Session, migrate, migrate_bundle
from harnex.harness import Call, Correspondence, harness_from_json
from harnex.mapping import Mapping
from harnex.upgrade import load_bundle, load_upgrade
from conftest import G


def release_enforcer(release_dir, state_dir=None):
    b = load_bundle(release_dir / "v1")
    return Enforcer(b.graph, b.mapping, b.harness, state_dir), b


def test_allow_deny_with_reasons(release_dir):
    enf, b = release_enforcer(release_dir)
    d = enf.pre_tool_use("s", Call("deploy_service", {"service": "api"}))
    assert not d.allow and d.event == "deploy"
    assert set(d.blocking["missing_conditions"]) == {"test", "approve"}
    assert d.reason.startswith("Harnex: deploy_service is not enabled: ")
    assert "condition 'test' not executed (run: run_tests)" in d.reason
    assert "condition 'approve' not executed (run: request_approval)" in d.reason
    assert "Enabled now: run_build, request_approval, send_notification." in d.reason
    assert " || event detail: " in d.reason and "enabled_events=['build', 'approve', 'notify']" in d.reason
    assert "build" in d.enabled
    assert enf.pre_tool_use("s", Call("run_build", {"target": "x"})).allow
    assert enf.pre_tool_use("s", Call("read_logs", {"service": "x"})).allow     # tau
    s = enf.session("s")
    assert [x["event"] for x in s.log] == ["build", None]
    assert len(s.denied) == 1


def test_excluded_and_milestone_reasons():
    g = G(["a", "b", "c"], ["a ->% b", "c -><> a"], pending=["c"])
    m = Mapping.from_json({"rules": [{"tool": "*", "event": "a"}]})
    enf = Enforcer(g, m)
    d = enf.pre_tool_use("s", Call("any", {}))
    assert not d.allow and "milestone" in d.reason and d.blocking["blocking_milestones"] == ["c"]
    g2 = G(["a", "b"], [], excluded=["a"])
    d2 = Enforcer(g2, m).pre_tool_use("s", Call("any", {}))
    assert not d2.allow and "excluded" in d2.reason


def test_fail_closed_unmapped(release_dir):
    enf, _ = release_enforcer(release_dir)
    d = enf.pre_tool_use("s", Call("Bash", {"command": "rm -rf /"}))
    assert not d.allow and "fail-closed" in d.reason
    g = G(["a"])
    enf2 = Enforcer(g, Mapping.from_json({"rules": [{"tool": "x", "event": "ghost"}]}))
    assert not enf2.pre_tool_use("s", Call("x", {})).allow


def test_stop_requires_accepting(release_dir):
    enf, _ = release_enforcer(release_dir)
    for t in ["run_build", "run_tests", "request_approval", "deploy_service"]:
        assert enf.pre_tool_use("s", Call(t, {})).allow, t
    d = enf.stop("s")
    assert not d.allow and d.pending == ["notify"] and "notify" in d.reason
    assert enf.pre_tool_use("s", Call("send_notification", {"channel": "c", "message": "m"})).allow
    assert enf.stop("s").allow
    assert enf.session("s").status == "ended" and enf.session("s").stop_blocks == 1


def test_subagent_stop_roles():
    g = G(["approve", "work"], ["work *-> approve", "work *-> work"], roles={"approve": ["reviewer"]})
    m = Mapping.from_json({"rules": [{"tool": "w", "event": "work"}, {"tool": "ap", "event": "approve"}]})
    enf = Enforcer(g, m)
    enf.pre_tool_use("s", Call("w", {}))
    d = enf.subagent_stop("s", "reviewer")
    assert not d.allow and d.pending == ["approve"]
    assert enf.subagent_stop("s", "other").allow       # 'work' has no role -> main's obligation
    enf.pre_tool_use("s", Call("ap", {}, "reviewer"))
    assert enf.subagent_stop("s", "reviewer").allow
    assert not enf.stop("s").allow                      # work still pending


def test_post_tool_use_uncontrollable():
    g = G(["call", "result"], ["call ->* result"], uncontrollable=["result"])
    m = Mapping.from_json({"rules": [{"tool": "api", "event": "call"},
                                     {"tool": "api", "event": "result", "phase": "post"}]})
    enf = Enforcer(g, m)
    assert enf.post_tool_use("s", Call("api", {})).allow
    assert enf.session("s").violations
    enf.pre_tool_use("s", Call("api", {}))
    d = enf.post_tool_use("s", Call("api", {}))
    assert d.event == "result" and "recorded" in d.reason


def test_persistence_atomic_files(release_dir, tmp_path):
    enf, b = release_enforcer(release_dir, tmp_path)
    enf.pre_tool_use("sess/1:x", Call("run_build", {}))
    files = sorted(p.name for p in tmp_path.iterdir())
    assert files == ["sess_1_x.json"]
    data = json.loads((tmp_path / "sess_1_x.json").read_text())
    assert data["marking"]["executed"] == ["build"]
    enf2 = Enforcer(b.graph, b.mapping, b.harness, tmp_path)   # fresh process view
    assert enf2.pre_tool_use("sess/1:x", Call("run_tests", {})).allow
    assert enf2.session("sess/1:x").marking == b.graph.marking(["build", "test"], [],
                                                               [e for e in b.graph.events if e not in ("rollback", "deploy")])
    assert Session.from_json(data, b.graph).log[0]["event"] == "build"


def _race(enf, n=24):
    results = []
    barrier = threading.Barrier(n)

    def go():
        barrier.wait()
        results.append(enf.pre_tool_use("s", Call("pay", {})).allow)
    ts = [threading.Thread(target=go) for _ in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return results


def test_lock_serialises_one_shot_event(tmp_path):
    g = G(["pay"], ["pay ->% pay"])
    m = Mapping.from_json({"rules": [{"tool": "pay", "event": "pay"}]})
    assert _race(Enforcer(g, m)).count(True) == 1
    assert _race(Enforcer(g, m, state_dir=tmp_path)).count(True) == 1
    assert len(Enforcer(g, m, state_dir=tmp_path).session("s").log) == 1


# ------------------------------------------------------------------ migration
def _inflight(release_dir, b):
    d = json.loads((release_dir / "sessions" / "inflight.json").read_text())
    return Session.from_json(d, b.graph)


def test_migration_s2_replay(release_dir):
    old, new = load_bundle(release_dir / "v1"), load_bundle(release_dir / "v2")
    up = load_upgrade(release_dir / "upgrades" / "v1_to_v2.json")
    s = _inflight(release_dir, old)
    r = migrate_bundle(s, old, new, up, S2)
    assert r.status == "migrated" and r.live
    assert set(new.graph.names(r.marking.ex)) == {"build", "unit", "integ"}
    assert [a["tool"] for a in r.translated] == ["run_build", "read_logs", "unit_tests", "integration_tests"]
    assert r.abstract_old == ["build", "test"] and r.abstract_new == ["build", "unit", "integ"]
    assert "warning" not in r.reason
    # continuation under the new enforcer: approve + release now allowed (history preserved)
    enf = Enforcer(new.graph, new.mapping, new.harness)
    enf.put_session(r.session)
    assert enf.pre_tool_use(s.session_id, Call("request_approval", {"change_id": "1"})).allow
    assert enf.pre_tool_use(s.session_id, Call("release", {"service": "api", "env": "prod"})).allow


def test_migration_s1_loses_history_s0_resets(release_dir):
    old, new = load_bundle(release_dir / "v1"), load_bundle(release_dir / "v2")
    up = load_upgrade(release_dir / "upgrades" / "v1_to_v2.json")
    s = _inflight(release_dir, old)
    r1 = migrate_bundle(s, old, new, up, S1)
    assert set(new.graph.names(r1.marking.ex)) == {"build"}       # test not in E': history lost
    assert "rollback" not in new.graph.names(r1.marking.inc)
    r0 = migrate_bundle(s, old, new, up, S0)
    assert r0.marking == new.graph.m0 and r0.live


def test_s1_copies_inclusion_for_shared_events():
    g1 = G(["a", "b"], ["a ->+ b"], excluded=["b"])
    g2 = G(["a", "b", "c"], [], excluded=["b", "c"])
    m = Mapping.from_json({"rules": [{"tool": "a", "event": "a"}]})
    s = Session("x", g1.execute(g1.m0, "a"), [{"action": {"kind": "call", "tool": "a", "args": {}}, "event": "a"}])
    r = migrate(s, g1, m, None, g2, m, None, Correspondence(), None, S1)
    assert g2.names(r.marking.inc) == ["a", "b"] and g2.names(r.marking.ex) == ["a"]


def test_s2_non_migratable_detection():
    h = harness_from_json({"tools": [{"name": "a"}, {"name": "b"}]})
    g1 = G(["a", "b"])
    m = Mapping.from_json({"rules": [{"tool": "a", "event": "a"}, {"tool": "b", "event": "b"}]})
    s = Session("x", g1.replay(["b", "a"]).marking,
                [{"action": {"kind": "call", "tool": t, "args": {}}, "event": t} for t in ["b", "a"]])
    # (1) history not a run of G'  (new spec requires a before b)
    g2 = G(["a", "b"], ["a ->* b"])
    r = migrate(s, g1, m, h, g2, m, h, Correspondence(), None, S2)
    assert r.status == "non_migratable" and "not a run" in r.reason
    # (2) translated action unknown in H'
    h2 = harness_from_json({"tools": [{"name": "a"}]})
    r2 = migrate(s, g1, m, h, g1, m, h2, Correspondence(), None, S2)
    assert r2.status == "non_migratable"
    # (3) liveness: after migration no accepting marking reachable
    g3 = G(["a", "b", "c"], ["a *-> c", "c ->* c"])
    r3 = migrate(s, g1, m, h, g3, m, h, Correspondence(), None, S2)
    assert r3.status == "refused_liveness" and r3.live is False
    # S1 on the same session does not detect it (baseline)
    r4 = migrate(s, g1, m, h, g2, m, h, Correspondence(), None, S1)
    assert r4.status == "migrated"


# ------------------------------------------------------- S3 and uniform session migration metrics
from harnex.enforcer import S3  # noqa: E402


def test_s3_equals_s2_on_replayable_history(release_dir):
    old, new = load_bundle(release_dir / "v1"), load_bundle(release_dir / "v2")
    up = load_upgrade(release_dir / "upgrades" / "v1_to_v2.json")
    s = _inflight(release_dir, old)
    r2, r3 = migrate_bundle(s, old, new, up, S2), migrate_bundle(s, old, new, up, S3)
    assert r3.status == "migrated" and r3.marking == r2.marking and r3.skipped == []
    for r in (r2, r3):
        assert r.replayable and r.obligations_lost == [] and r.spurious_blocks == []


def test_s1_spurious_block_metric(release_dir):
    old, new = load_bundle(release_dir / "v1"), load_bundle(release_dir / "v2")
    up = load_upgrade(release_dir / "upgrades" / "v1_to_v2.json")
    r1 = migrate_bundle(_inflight(release_dir, old), old, new, up, S1)
    assert r1.spurious_blocks == ["integ"] and r1.obligations_lost == []


def test_s3_silently_migrates_non_replayable_history():
    h = harness_from_json({"tools": [{"name": "a"}, {"name": "b"}]})
    g1 = G(["a", "b"])
    m = Mapping.from_json({"rules": [{"tool": "a", "event": "a"}, {"tool": "b", "event": "b"}]})
    s = Session("x", g1.replay(["b", "a"]).marking,
                [{"action": {"kind": "call", "tool": t, "args": {}}, "event": t} for t in ["b", "a"]])
    g2 = G(["a", "b"], ["a ->* b"])
    r2 = migrate(s, g1, m, h, g2, m, h, Correspondence(), None, S2)
    r3 = migrate(s, g1, m, h, g2, m, h, Correspondence(), None, S3)
    assert r2.status == "non_migratable" and r3.status == "migrated"
    assert r3.skipped == ["b"] and g2.names(r3.marking.ex) == ["a"] and r3.live
    assert r3.replayable is False and r3.obligations_lost is None and r3.spurious_blocks is None


def test_s0_obligations_lost_metric():
    g = G(["a", "b"], ["a *-> b"])
    m = Mapping.from_json({"rules": [{"tool": "a", "event": "a"}, {"tool": "b", "event": "b"}]})
    s = Session("x", g.execute(g.m0, "a"), [{"action": {"kind": "call", "tool": "a", "args": {}}, "event": "a"}])
    r0 = migrate(s, g, m, None, g, m, None, Correspondence(), None, S0)
    assert r0.obligations_lost == ["b"] and r0.spurious_blocks == []
    r3 = migrate(s, g, m, None, g, m, None, Correspondence(), None, S3)
    assert r3.obligations_lost == [] and r3.marking == s.marking


def test_cli_migrate_s3(release_dir, capsys):
    from harnex.cli import main as cli_main
    rc = cli_main(["migrate", "--session", str(release_dir / "sessions" / "inflight.json"),
                   "--upgrade", str(release_dir / "upgrades" / "v1_to_v2.json"), "--strategy", "S3"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["strategy"] == "S3" and out["skipped"] == [] and out["spurious_blocks"] == []


# ------------------------------------------------------- tool-level denial feedback (inverse mu)
def test_denial_names_tools_and_brackets_unmapped_events():
    h = harness_from_json({"tools": [{"name": "t_a"}, {"name": "t_a2"}, {"name": "t_b"}]})
    g = G(["a", "b", "c"], ["a ->* b", "c -><> b"], pending=["c"])
    m = Mapping.from_json({"rules": [{"tool": "t_a*", "event": "a"}, {"tool": "t_b", "event": "b"}]})
    enf = Enforcer(g, m, h)
    assert enf.tools_for_event("a") == ["t_a", "t_a2"] and enf.tools_for_event("c") == []
    d = enf.pre_tool_use("s", Call("t_b", {}))
    assert "condition 'a' not executed (run: t_a or t_a2)" in d.reason
    assert "milestone: pending 'c' must be done first (run: [c])" in d.reason
    assert "Enabled now: t_a, t_a2, [c]." in d.reason
    st = enf.stop("s")
    assert "'c' (run: [c])" in st.reason and "Enabled now: t_a, t_a2, [c]" in st.reason


def test_stop_reason_names_tools(release_dir):
    enf, _ = release_enforcer(release_dir)
    for t in ["run_build", "run_tests", "request_approval", "deploy_service"]:
        enf.pre_tool_use("s", Call(t, {}))
    d = enf.stop("s")
    assert "'notify' (run: send_notification)" in d.reason and "pending=['notify']" in d.reason


# ------------------------------------------------- sub-agent instances (bounded copies S.1..S.k)
from harnex.dcr import graph_from_json  # noqa: E402

_INST_SPEC = {"events": ["plan", "start", "review", "merge"],
              "relations": [{"type": "condition", "src": "plan", "dst": "start"},
                            {"type": "condition", "src": "start", "dst": "review"},
                            {"type": "response", "src": "start", "dst": "review"},
                            {"type": "condition", "src": "review", "dst": "merge"}],
              "roles": {"review": ["reviewer"]},
              "subprocesses": [{"name": "R", "events": ["start", "review"], "instances": 2,
                                "instance_roles": True}]}


def _inst_enforcer(tmp_path=None, templated=False):
    g = graph_from_json(_INST_SPEC)
    if templated:
        rules = [{"tool": "spawn:reviewer#*", "event": "R.{i}.start"},
                 {"tool": "review", "principal": "reviewer#*", "event": "R.{i}.review"}]
    else:
        rules = [{"tool": "spawn:reviewer#1", "event": "R.1.start"}, {"tool": "spawn:reviewer#2", "event": "R.2.start"},
                 {"tool": "review", "principal": "reviewer#1", "event": "R.1.review"},
                 {"tool": "review", "principal": "reviewer#2", "event": "R.2.review"}]
    rules += [{"tool": "plan", "event": "plan"}, {"tool": "merge", "event": "merge"}]
    h = harness_from_json({"tools": [{"name": "plan"}, {"name": "review"}, {"name": "merge"}],
                           "subagents": [{"name": "reviewer", "tools": ["review"]}]})
    return Enforcer(g, Mapping.from_json({"rules": rules}), h, tmp_path), g


def test_two_instances_map_to_distinct_events():
    for templated in (False, True):
        enf, g = _inst_enforcer(templated=templated)
        assert enf.pre_tool_use("s", Call("plan", {})).allow
        assert enf.subagent_start("s", "reviewer", agent_id="A").event == "R.1.start"
        assert enf.subagent_start("s", "reviewer", agent_id="B").event == "R.2.start"
        d2 = enf.pre_tool_use("s", Call("review", {}), agent_type="reviewer", agent_id="B")
        assert d2.allow and d2.event == "R.2.review"
        d1 = enf.pre_tool_use("s", Call("review", {}), agent_type="reviewer", agent_id="A")
        assert d1.allow and d1.event == "R.1.review"
        assert enf.session("s").agents == {"reviewer": ["A", "B"]}


def test_instance_beyond_k_is_denied():
    enf, g = _inst_enforcer(templated=True)
    enf.pre_tool_use("s", Call("plan", {}))
    enf.subagent_start("s", "reviewer", agent_id="A")
    enf.subagent_start("s", "reviewer", agent_id="B")
    d = enf.subagent_start("s", "reviewer", agent_id="C")
    assert not d.allow and d.event == "R.3.start" and "unknown event" in d.reason
    d = enf.pre_tool_use("s", Call("review", {}), agent_type="reviewer", agent_id="C")
    assert not d.allow and d.event == "R.3.review"
    enf2, _ = _inst_enforcer(templated=False)          # per-index rules: no rule for #3 -> fail-closed
    assert enf2.pre_tool_use("s2", Call("review", {}), agent_type="reviewer", agent_id="X").event == "R.1.review"
    assert enf2.pre_tool_use("s2", Call("review", {}), agent_type="reviewer", agent_id="Y").event == "R.2.review"
    d5 = enf2.pre_tool_use("s2", Call("review", {}), agent_type="reviewer", agent_id="W")
    assert not d5.allow and d5.event is None and "fail-closed" in d5.reason


def test_instance_registry_persisted_and_subagent_stop_per_instance(tmp_path):
    enf, g = _inst_enforcer(tmp_path, templated=True)
    enf.pre_tool_use("s", Call("plan", {}))
    enf.subagent_start("s", "reviewer", agent_id="A")
    enf.subagent_start("s", "reviewer", agent_id="B")
    data = json.loads((tmp_path / "s.json").read_text())
    assert data["agents"] == {"reviewer": ["A", "B"]}
    enf2, _ = _inst_enforcer(tmp_path, templated=True)      # fresh process view
    assert enf2.pre_tool_use("s", Call("review", {}), agent_type="reviewer", agent_id="B").event == "R.2.review"
    assert enf2.subagent_stop("s", "reviewer", "B").allow             # #2 discharged its review
    d = enf2.subagent_stop("s", "reviewer", "A")
    assert not d.allow and d.pending == ["R.1.review"]
    assert g.roles["R.2.review"] == ["reviewer#2"]
    assert Enforcer.role_matches("reviewer", "reviewer#7") and Enforcer.role_matches("reviewer#*", "reviewer#7")
    assert not Enforcer.role_matches("reviewer#1", "reviewer#2")


def test_coverage_with_instance_principals():
    from harnex.mapping import coverage, instance_principals
    enf, g = _inst_enforcer(templated=False)
    assert instance_principals(enf.mapping, enf.harness, "review") == ["main", "reviewer#1", "reviewer#2", "reviewer#3"]
    rep = coverage(enf.mapping, enf.harness, g.events)
    bad = sorted((t.tool, t.principal) for t in rep.tools if not t.covered)
    assert bad == [("review", "main"), ("review", "reviewer#3")]        # instance beyond k is uncovered
