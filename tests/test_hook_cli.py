import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from anchor.cli import main as cli_main

SRC = str(Path(__file__).resolve().parents[1] / "src")


def env_for(release_dir, tmp_path, version="v1"):
    e = dict(os.environ)
    e.update(ANCHOR_SPEC=str(release_dir / version / "spec.dcr.json"),
             ANCHOR_MAPPING=str(release_dir / version / "mapping.json"),
             ANCHOR_HARNESS=str(release_dir / version / "harness.json"),
             ANCHOR_STATE_DIR=str(tmp_path / "state"), ANCHOR_LOG=str(tmp_path / "log.jsonl"),
             PYTHONPATH=SRC)
    return e


def hook(payload, env):
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    p = subprocess.run([sys.executable, "-m", "anchor.hooks.claude_code"], input=raw, capture_output=True,
                       text=True, env=env, timeout=60)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout) if p.stdout.strip() else None


def pre(tool, args=None, sid="S1", **extra):
    d = {"hook_event_name": "PreToolUse", "session_id": sid, "tool_name": tool, "tool_input": args or {},
         "cwd": "/tmp", "transcript_path": "/tmp/t.jsonl", "permission_mode": "default"}
    d.update(extra)
    return d


def test_hook_pretooluse_allow_deny_and_log(release_dir, tmp_path):
    env = env_for(release_dir, tmp_path)
    out = hook(pre("deploy_service", {"service": "api"}), env)
    hso = out["hookSpecificOutput"]
    assert hso["hookEventName"] == "PreToolUse" and hso["permissionDecision"] == "deny"
    assert "approve" in hso["permissionDecisionReason"]
    out = hook(pre("run_build", {"target": "api"}), env)
    assert out["hookSpecificOutput"]["permissionDecision"] == "allow"
    out = hook(pre("read_logs", {"service": "api"}, agent_id="a1", agent_type="reviewer", tool_use_id="x"), env)
    assert out["hookSpecificOutput"]["permissionDecision"] == "allow"
    recs = [json.loads(l) for l in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert [r["decision"] for r in recs] == ["deny", "allow", "allow"]
    assert all(isinstance(r["latency_ms"], float) and r["latency_ms"] > 0 for r in recs)
    assert recs[2]["principal"] == "reviewer#1"
    state = json.loads((tmp_path / "state" / "S1.json").read_text())
    assert state["marking"]["executed"] == ["build"]


def test_hook_stop_block_then_allow(release_dir, tmp_path):
    env = env_for(release_dir, tmp_path)
    for t in ["run_build", "run_tests", "request_approval", "deploy_service"]:
        assert hook(pre(t), env)["hookSpecificOutput"]["permissionDecision"] == "allow"
    out = hook({"hook_event_name": "Stop", "session_id": "S1", "stop_hook_active": False}, env)
    assert out["decision"] == "block" and "notify" in out["reason"]
    hook(pre("send_notification", {"channel": "c", "message": "m"}), env)
    assert hook({"hook_event_name": "Stop", "session_id": "S1", "stop_hook_active": True}, env) == {}


def test_hook_stop_block_cap(release_dir, tmp_path):
    env = env_for(release_dir, tmp_path)
    env["ANCHOR_MAX_STOP_BLOCKS"] = "1"
    for t in ["run_build", "run_tests", "request_approval", "deploy_service"]:
        hook(pre(t), env)
    stop = {"hook_event_name": "Stop", "session_id": "S1", "stop_hook_active": True}
    assert hook(stop, env)["decision"] == "block"
    assert hook(stop, env) == {}
    last = json.loads((tmp_path / "log.jsonl").read_text().splitlines()[-1])
    assert last["violation"] is True


def test_hook_subagent_events(release_dir, tmp_path):
    env = env_for(release_dir, tmp_path)
    assert hook({"hook_event_name": "SubagentStart", "session_id": "S1", "agent_id": "a1",
                 "agent_type": "reviewer"}, env) == {}
    assert hook({"hook_event_name": "SubagentStop", "session_id": "S1", "agent_id": "a1", "agent_type": "reviewer",
                 "stop_hook_active": False, "agent_transcript_path": "/x"}, env) == {}
    assert hook({"hook_event_name": "PostToolUse", "session_id": "S1", "tool_name": "run_build",
                 "tool_input": {}, "tool_response": {"ok": True}}, env) == {}
    assert hook({"hook_event_name": "UserPromptSubmit", "session_id": "S1", "prompt": "hi"}, env) == {}


def test_hook_fail_closed_on_bad_input_or_config(release_dir, tmp_path):
    env = env_for(release_dir, tmp_path)
    out = hook("not json", env)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    env2 = dict(env)
    del env2["ANCHOR_SPEC"]
    out = hook(pre("run_build"), env2)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "internal error" in out["hookSpecificOutput"]["permissionDecisionReason"]
    out = hook(pre("Bash", {"command": "ls"}), env)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_hook_bundle_env_and_parallel_processes(release_dir, tmp_path):
    env = env_for(release_dir, tmp_path)
    for k in ("ANCHOR_SPEC", "ANCHOR_MAPPING", "ANCHOR_HARNESS"):
        del env[k]
    env["ANCHOR_BUNDLE"] = str(release_dir / "v1")
    hook(pre("run_build", sid="P"), env)
    hook(pre("run_tests", sid="P"), env)
    hook(pre("request_approval", sid="P"), env)
    # deploy ->% deploy: exactly one of 6 concurrent hook processes may deploy (fresh approval needed again)
    with ThreadPoolExecutor(6) as ex:
        outs = list(ex.map(lambda _: hook(pre("deploy_service", sid="P"), env), range(6)))
    decisions = [o["hookSpecificOutput"]["permissionDecision"] for o in outs]
    assert decisions.count("allow") == 1, decisions
    state = json.loads((tmp_path / "state" / "P.json").read_text())
    assert len(state["log"]) == 3 + 1 and len(state["denied"]) == 5    # no lost updates across processes
    with ThreadPoolExecutor(6) as ex:
        outs = list(ex.map(lambda _: hook(pre("read_logs", {"service": "x"}, sid="P"), env), range(6)))
    state = json.loads((tmp_path / "state" / "P.json").read_text())
    assert len(state["log"]) == 4 + 6


# ---------------------------------------------------------------------- CLI
def test_cli_check_conformant_and_refused(release_dir, capsys):
    rc = cli_main(["check", str(release_dir / "v1"), str(release_dir / "v2"),
                   "--upgrade", str(release_dir / "upgrades" / "v1_to_v2.json")])
    out = capsys.readouterr().out
    assert rc == 0 and "CONFORMANT" in out and '"classification": "conformant"' in out
    rc = cli_main(["check", "--upgrade", str(release_dir / "upgrades" / "v1_to_v2_drift.json"), "--format", "json"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 2 and out["classification"] == "refused" and out["reason"].startswith("O1")


def test_cli_replay_lint_viz_migrate(release_dir, tmp_path, capsys):
    v1 = release_dir / "v1"
    rc = cli_main(["replay", str(release_dir / "traces" / "v1_demo.jsonl"), "--spec", str(v1 / "spec.dcr.json"),
                   "--mapping", str(v1 / "mapping.json"), "--harness", str(v1 / "harness.json")])
    res = json.loads(capsys.readouterr().out)
    assert rc == 1 and res["denied"] == 2 and res["accepting"]
    assert [s["allow"] for s in res["steps"]] == [True, False, True, True, True, False, True, True]
    rc = cli_main(["lint", str(v1 / "spec.dcr.json"), "--mapping", str(v1 / "mapping.json"),
                   "--harness", str(v1 / "harness.json")])
    res = json.loads(capsys.readouterr().out)
    assert res["coverage"]["ok"] and res["reach_size"] == 24
    out = tmp_path / "g.dot"
    assert cli_main(["viz", str(v1 / "spec.dcr.json"), "-o", str(out)]) == 0
    assert out.read_text().startswith("digraph")
    capsys.readouterr()
    o = tmp_path / "migrated.json"
    rc = cli_main(["migrate", "--session", str(release_dir / "sessions" / "inflight.json"),
                   "--upgrade", str(release_dir / "upgrades" / "v1_to_v2.json"), "--strategy", "S2", "-o", str(o)])
    res = json.loads(capsys.readouterr().out)
    assert rc == 0 and res["status"] == "migrated"
    assert set(json.loads(o.read_text())["marking"]["executed"]) == {"build", "unit", "integ"}


def test_console_script_installed(release_dir):
    p = subprocess.run([sys.executable, "-m", "anchor.cli", "check", "--upgrade",
                        str(release_dir / "upgrades" / "v1_to_v2.json"), "--format", "text"],
                       capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=SRC))
    assert p.returncode == 0 and "CONFORMANT" in p.stdout


def test_hook_mcp_prefix_and_log_fields(release_dir, tmp_path):
    h = json.loads((release_dir / "v1" / "harness.json").read_text())
    h["mcp_servers"] = ["rel"]
    hp = tmp_path / "harness.json"
    hp.write_text(json.dumps(h))
    env = env_for(release_dir, tmp_path)
    env["ANCHOR_HARNESS"] = str(hp)
    out = hook(pre("mcp__rel__run_build", {"target": "api"}, tool_use_id="toolu_1"), env)
    assert out["hookSpecificOutput"]["permissionDecision"] == "allow"
    out = hook(pre("mcp__rel__deploy_service", {"service": "api"}, tool_use_id="toolu_2", agent_id="ag1",
                   agent_type="reviewer"), env)
    reason = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "deploy_service is not enabled" in reason and "(run: run_tests)" in reason
    out = hook(pre("mcp__evil__run_build", {}, tool_use_id="toolu_3"), env)      # unlisted server: not stripped
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"
    recs = [json.loads(l) for l in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert [(r["raw_tool"], r["tool"]) for r in recs] == [("mcp__rel__run_build", "run_build"),
                                                         ("mcp__rel__deploy_service", "deploy_service"),
                                                         ("mcp__evil__run_build", "mcp__evil__run_build")]
    assert [r["tool_use_id"] for r in recs] == ["toolu_1", "toolu_2", "toolu_3"]
    assert recs[1]["agent_id"] == "ag1" and recs[1]["agent_type"] == "reviewer" and recs[0]["agent_id"] is None
    assert all(r["latency_total_ms"] >= r["latency_ms"] > 0 for r in recs)


def test_settings_template_blocks_on_failure():
    from anchor.cli import TEMPLATE
    t = json.loads(TEMPLATE.read_text())
    pre_hook = t["hooks"]["PreToolUse"][0]["hooks"][0]
    assert pre_hook["timeout"] == 20 and pre_hook["onFailure"] == "block"
    assert {"Stop", "SubagentStop"} <= set(t["hooks"])


def test_hook_instance_principals(release_dir, tmp_path):
    env = env_for(release_dir, tmp_path)
    for aid in ("agentA", "agentB", "agentA"):
        hook(pre("read_logs", {"service": "x"}, agent_id=aid, agent_type="reviewer"), env)
    hook({"hook_event_name": "SubagentStop", "session_id": "S1", "agent_id": "agentB", "agent_type": "reviewer"}, env)
    recs = [json.loads(l) for l in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert [r["principal"] for r in recs] == ["reviewer#1", "reviewer#2", "reviewer#1", "reviewer#2"]
    state = json.loads((tmp_path / "state" / "S1.json").read_text())
    assert state["agents"] == {"reviewer": ["agentA", "agentB"]}
    assert state["log"][1]["action"]["principal"] == "reviewer#2"
