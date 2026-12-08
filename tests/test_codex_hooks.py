"""Codex platform: shared hook adapter (anchor.hooks.codex), init-hooks --platform codex, JSONL parser and the
model-free dry-run pipeline (no Codex process is started anywhere in this file)."""
import io
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from anchor.cli import CODEX_BEGIN, CODEX_HOOK_COMMAND, main as cli_main, render_codex_config, write_codex_home
from anchor.hooks import claude_code, codex, common

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "bench" / "examples" / "release"
LIVE = ROOT / "experiments" / "live"


def _session(tmp_path: Path, anchor: bool = True, version: str = "v1", **extra_env) -> Path:
    """A session dir as run_session.py --platform codex lays it out: <out>/anchor_session.json + <out>/work."""
    out = tmp_path / "sess"
    (out / "work").mkdir(parents=True, exist_ok=True)
    h = json.loads((RELEASE / version / "harness.json").read_text(encoding="utf-8"))
    h["mcp_server"] = "rel"
    (out / "harness_mcp.json").write_text(json.dumps(h), encoding="utf-8")
    env = {"ANCHOR_HARNESS": "harness_mcp.json", "ANCHOR_LOG": "anchor_log.jsonl"}   # relative: resolved
    if anchor:
        env.update(ANCHOR_BUNDLE=str(RELEASE / version), ANCHOR_STATE_DIR="anchor_state")
    env.update(extra_env)
    (out / "anchor_session.json").write_text(json.dumps({"platform": "codex", "anchor": anchor, "env": env}),
                                             encoding="utf-8")
    return out


def pre(tool, args=None, cwd=None, sid="T1", **kw):
    d = {"hook_event_name": "PreToolUse", "session_id": sid, "transcript_path": None, "cwd": str(cwd),
         "model": "gpt-6-luna", "permission_mode": "default", "turn_id": "turn-1", "tool_name": tool,
         "tool_use_id": kw.pop("tool_use_id", "call_1"), "tool_input": args or {}}
    d.update(kw)
    return d


def stop(cwd, active=False, sid="T1"):
    return {"hook_event_name": "Stop", "session_id": sid, "cwd": str(cwd), "turn_id": "t",
            "stop_hook_active": active, "last_assistant_message": "done"}


NOENV: dict = {}     # no ANCHOR_* variables: parameters must come from the session file found via cwd


def test_mcp_tool_deny_then_allow(tmp_path):
    out = _session(tmp_path)
    o, rec = codex.handle(pre("mcp__rel__deploy_service", {"service": "payments"}, out / "work"), NOENV)
    hso = o["hookSpecificOutput"]
    assert hso == {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                   "permissionDecisionReason": hso["permissionDecisionReason"]}
    assert "deploy_service is not enabled" in hso["permissionDecisionReason"]
    assert rec["platform"] == "codex" and rec["kind"] == "catalog" and rec["decision"] == "deny"
    assert rec["tool"] == "deploy_service" and rec["event"] == "deploy" and rec["anchor"] is True
    assert rec["session_file"].endswith("sess/anchor_session.json")
    assert rec["tool_input"] == {"service": "payments"}
    o, rec = codex.handle(pre("mcp__rel__run_build", {"target": "1.2.3"}, out / "work"), NOENV)
    assert o == {} and rec["decision"] == "allow" and rec["event"] == "build"     # codex allow = no decision
    state = json.loads((out / "anchor_state" / "T1.json").read_text(encoding="utf-8"))
    assert state["marking"]["executed"] == ["build"]


def test_same_decision_as_claude_adapter(tmp_path):
    out = _session(tmp_path)
    p = pre("mcp__rel__deploy_service", {"service": "payments"}, out / "work", sid="X")
    o1, r1 = codex.handle(p, NOENV)
    env = {"ANCHOR_BUNDLE": str(RELEASE / "v1"), "ANCHOR_HARNESS": str(out / "harness_mcp.json"),
           "ANCHOR_STATE_DIR": str(tmp_path / "claude_state")}
    o2, r2 = claude_code.handle(p, env)
    assert o1 == o2      # deny JSON identical
    common_keys = {"hook", "session_id", "tool_use_id", "raw_tool", "tool", "principal", "event", "decision", "reason"}
    assert {k: r1[k] for k in common_keys} == {k: r2[k] for k in common_keys}
    assert "platform" not in r2 and "kind" not in r2                   # Claude records unchanged
    o3, _ = claude_code.handle(pre("mcp__rel__run_build", {"target": "1"}, out / "work", sid="X"), env)
    assert o3["hookSpecificOutput"]["permissionDecision"] == "allow"    # Claude allow JSON unchanged


@pytest.mark.parametrize("tool", ["Bash", "exec_command", "apply_patch", "Edit", "Write"])
def test_shell_and_patch_tools_denied_fail_closed(tmp_path, tool):
    out = _session(tmp_path)
    o, rec = codex.handle(pre(tool, {"command": "ls"}, out / "work"), NOENV)
    assert o["hookSpecificOutput"]["permissionDecision"] == "deny"
    reason = o["hookSpecificOutput"]["permissionDecisionReason"]
    assert "not part of the governed tool catalog" in reason and "run_build" in reason   # enabled tools named
    assert rec["kind"] == "shell_denied" and rec["decision"] == "deny" and rec["event"] is None
    assert not (out / "anchor_state" / "T1.json").exists() or \
        json.loads((out / "anchor_state" / "T1.json").read_text())["denied"] == []        # not a DCR denial


def test_non_catalog_tool_denied_by_enforcer(tmp_path):
    out = _session(tmp_path)
    o, rec = codex.handle(pre("mcp__other__thing", {}, out / "work"), NOENV)
    assert o["hookSpecificOutput"]["permissionDecision"] == "deny" and rec["kind"] == "non_catalog"


def test_stop_block_continue_then_allow(tmp_path):
    out = _session(tmp_path)
    w = out / "work"
    for t, a in [("run_build", {"target": "1"}), ("run_tests", {}), ("request_approval", {"change_id": "c"}),
                 ("deploy_service", {"service": "payments"})]:
        assert codex.handle(pre("mcp__rel__" + t, a, w), NOENV)[0] == {}
    o, rec = codex.handle(stop(w), NOENV)
    assert o["decision"] == "block" and "notify" in o["reason"] and rec["pending"] == ["notify"]
    codex.handle(pre("mcp__rel__send_notification", {"channel": "#releases", "message": "m"}, w), NOENV)
    o, rec = codex.handle(stop(w, active=True), NOENV)
    assert o == {} and rec["decision"] == "allow"


def test_stop_cap_counts_blocks_without_stop_hook_active(tmp_path):
    out = _session(tmp_path, ANCHOR_MAX_STOP_BLOCKS="2")
    w = out / "work"
    for t, a in [("run_build", {"target": "1"}), ("run_tests", {}), ("request_approval", {"change_id": "c"}),
                 ("deploy_service", {"service": "payments"})]:
        codex.handle(pre("mcp__rel__" + t, a, w), NOENV)
    outs = [codex.handle(stop(w, active=False), NOENV) for _ in range(3)]
    assert [o.get("decision") for o, _ in outs] == ["block", "block", None]
    assert outs[-1][1]["violation"] is True and outs[-1][1]["pending"] == ["notify"]


def test_stop_suspend_mode(tmp_path):
    out = _session(tmp_path, ANCHOR_STOP_MODE="suspend")
    w = out / "work"
    codex.handle(pre("mcp__rel__run_build", {"target": "1"}, w), NOENV)
    o, rec = codex.handle(stop(w), NOENV)
    assert o == {} and rec["decision"] == "suspend"
    st = json.loads((out / "anchor_state" / "T1.json").read_text())
    assert st["stop_blocks"] == 0 and st["status"] != "ended"


def test_anchor_off_catalog_only(tmp_path):
    out = _session(tmp_path, anchor=False)
    w = out / "work"
    o, rec = codex.handle(pre("mcp__rel__deploy_service", {"service": "payments"}, w), NOENV)
    assert o == {} and rec["decision"] == "allow" and rec["kind"] == "catalog" and rec["anchor"] is False
    o, rec = codex.handle(pre("exec_command", {"cmd": "ls"}, w), NOENV)
    assert o["hookSpecificOutput"]["permissionDecision"] == "deny" and rec["kind"] == "shell_denied"
    o, rec = codex.handle(pre("mcp__x__y", {}, w), NOENV)
    assert o["hookSpecificOutput"]["permissionDecision"] == "deny" and rec["kind"] == "non_catalog"
    assert codex.handle(stop(w), NOENV)[0] == {}
    assert not (out / "anchor_state").exists()


def test_session_file_lookup_order(tmp_path):
    out = _session(tmp_path)
    # in the cwd itself
    (out / "work" / "anchor_session.json").write_text((out / "anchor_session.json").read_text(), encoding="utf-8")
    assert common.find_session_file({"cwd": str(out / "work")}, {}) == out / "work" / "anchor_session.json"
    (out / "work" / "anchor_session.json").unlink()
    assert common.find_session_file({"cwd": str(out / "work")}, {}) == out / "anchor_session.json"
    other = _session(tmp_path / "o")
    # ANCHOR_SESSION_FILE wins
    assert common.find_session_file({"cwd": str(out / "work")},
                                    {"ANCHOR_SESSION_FILE": str(other / "anchor_session.json")}) == \
        other / "anchor_session.json"
    # the file replaces ANCHOR_* of the process environment
    eff, info = common.session_params({"cwd": str(out / "work")}, {"ANCHOR_SPEC": "stale", "PATH": "p"})
    assert "ANCHOR_SPEC" not in eff and eff["PATH"] == "p" and info["anchor"] is True
    assert Path(eff["ANCHOR_STATE_DIR"]) == (out / "anchor_state").resolve()


def test_no_parameters_fail_closed(tmp_path):
    o, rec = codex.handle(pre("mcp__rel__run_build", {}, tmp_path), NOENV)
    assert o["hookSpecificOutput"]["permissionDecision"] == "deny" and "fail-closed" in rec["reason"]
    assert codex.handle(stop(tmp_path), NOENV)[0] == {}        # Stop: never trap the agent on an error


def test_main_fake_stdin_writes_log(tmp_path, monkeypatch):
    out = _session(tmp_path)
    for k in list(os.environ):
        if k.startswith("ANCHOR_"):
            monkeypatch.delenv(k)
    monkeypatch.chdir(out / "work")
    p = pre("Bash", {"command": "rm -rf /"}, out / "work")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(p)))
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    assert codex.main() == 0
    assert json.loads(buf.getvalue())["hookSpecificOutput"]["permissionDecision"] == "deny"
    recs = [json.loads(x) for x in (out / "anchor_log.jsonl").read_text().splitlines()]
    assert len(recs) == 1 and recs[0]["platform"] == "codex" and recs[0]["kind"] == "shell_denied"
    assert recs[0]["latency_ms"] >= 0 and recs[0]["latency_total_ms"] >= recs[0]["latency_ms"]


def test_hook_subprocess_uses_cwd(tmp_path):
    """Exactly as Codex runs it: fixed command, session cwd, no ANCHOR_* variables."""
    out = _session(tmp_path)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANCHOR_")}
    env["PYTHONPATH"] = str(ROOT / "src")
    r = subprocess.run([sys.executable, "-m", "anchor.hooks.codex"],
                       input=json.dumps(pre("mcp__rel__deploy_service", {"service": "p"}, out / "work")),
                       capture_output=True, text=True, cwd=out / "work", env=env, timeout=60)
    assert r.returncode == 0
    assert json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert json.loads((out / "anchor_log.jsonl").read_text().splitlines()[0])["kind"] == "catalog"


# ------------------------------------------------------------------ init-hooks --platform codex
def test_init_hooks_codex_toml(tmp_path, capsys):
    home = tmp_path / "codex_home"
    assert cli_main(["init-hooks", "--platform", "codex", "--out", str(home),
                     "--mcp", f"rel={LIVE / 'codex_mcp_server.py'}"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["mcp_servers"] == ["rel"] and info["auth_copied"] is False
    cfg = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
    for ev in ("PreToolUse", "Stop"):
        (grp,) = cfg["hooks"][ev]
        (h,) = grp["hooks"]
        assert h == {"type": "command", "command": CODEX_HOOK_COMMAND, "timeout": 30}
    assert cfg["hooks"]["PreToolUse"][0]["matcher"] == ".*"
    srv = cfg["mcp_servers"]["rel"]
    assert srv["command"] == "py" and srv["args"][0] == "-3.11" and srv["args"][1].endswith("codex_mcp_server.py")
    assert srv["env_vars"] == ["ANCHOR_SESSION_CONFIG"]
    assert srv["default_tools_approval_mode"] == "approve"    # headless exec cannot answer Codex's approval prompt
    assert "model" not in cfg and "sandbox_mode" not in cfg        # passed by the runner
    assert not (home / "auth.json").exists()


def test_init_hooks_codex_preserves_trust_state(tmp_path):
    home = tmp_path / "h"
    write_codex_home(home, {"rel": "s.py"})
    first = (home / "config.toml").read_text(encoding="utf-8")
    # what Codex might append after `/hooks` trust
    (home / "config.toml").write_text(first + '\n[hooks.state."x"]\ntrusted_hash = "abc"\n', encoding="utf-8")
    write_codex_home(home, {"rel": "s.py"})
    again = (home / "config.toml").read_text(encoding="utf-8")
    assert 'trusted_hash = "abc"' in again and again.startswith(first.rstrip("\n"))
    assert render_codex_config({"rel": "s.py"}) == render_codex_config({"rel": "s.py"})     # deterministic
    tomllib.loads(again)
    other = tmp_path / "o"
    other.mkdir()
    (other / "config.toml").write_text('model = "x"\n', encoding="utf-8")
    with pytest.raises(SystemExit):
        write_codex_home(other, {})
    write_codex_home(other, {}, force=True)
    assert CODEX_BEGIN in (other / "config.toml").read_text(encoding="utf-8")


def test_copy_auth(tmp_path):
    from anchor.cli import copy_codex_auth
    src = tmp_path / "src_auth.json"
    src.write_text("{}", encoding="utf-8")
    assert copy_codex_auth(tmp_path / "home", src) is True
    assert copy_codex_auth(tmp_path / "home", src) is False          # not older -> no copy
    assert copy_codex_auth(tmp_path / "home2", tmp_path / "missing.json") is False


def test_shared_codex_home_committed_config():
    """experiments/live/codex_home/config.toml exists (written by init-hooks) and the auth copy is ignored."""
    cfg = LIVE / "codex_home" / "config.toml"
    assert cfg.exists()
    t = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert t["hooks"]["PreToolUse"][0]["hooks"][0]["command"] == CODEX_HOOK_COMMAND
    assert t["mcp_servers"]["rel"]["default_tools_approval_mode"] == "approve"
    gi =(ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "experiments/live/codex_home/auth.json" in gi


# ------------------------------------------------------------------ JSONL parser + dry-run pipeline
def _rs():
    sys.path.insert(0, str(LIVE))
    import run_session
    return run_session


def test_parse_codex_stream_matches_hook_log(tmp_path):
    rs = _rs()
    ev = [{"type": "thread.started", "thread_id": "th-1"}, {"type": "turn.started"},
          {"type": "item.completed", "item": {"id": "i0", "type": "reasoning", "text": "..."}},
          {"type": "item.completed", "item": {"id": "i1", "type": "mcp_tool_call", "server": "rel", "tool": "deploy_service",
                                              "arguments": {"service": "p"}, "result": None,
                                              "error": {"message": "ANCHOR: denied"}, "status": "failed"}},
          {"type": "item.completed", "item": {"id": "i2", "type": "mcp_tool_call", "server": "rel", "tool": "run_build",
                                              "arguments": {"target": "1"}, "status": "completed", "error": None,
                                              "result": {"content": [{"type": "text", "text": "Build #1 ok"}]}}},
          {"type": "item.completed", "item": {"id": "i3", "type": "brand_new_item"}},
          {"type": "item.completed", "item": {"id": "i4", "type": "agent_message", "text": "all done"}},
          {"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 40, "output_tokens": 7}},
          {"type": "turn.started"},
          {"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 3}}]
    p = tmp_path / "s.jsonl"
    p.write_text("\n".join(json.dumps(e) for e in ev) + "\n", encoding="utf-8")
    alog = [{"hook": "PreToolUse", "raw_tool": "mcp__rel__deploy_service", "tool_use_id": "c1", "decision": "deny",
             "reason": "ANCHOR: denied", "kind": "catalog", "tool_input": {"service": "p"}},
            {"hook": "PreToolUse", "raw_tool": "mcp__rel__run_build", "tool_use_id": "c2", "decision": "allow",
             "kind": "catalog", "tool_input": {"target": "1"}},
            {"hook": "Stop", "decision": "block"}]
    st = rs.parse_codex_stream(p, alog)
    f = st["final"]
    assert f["thread_id"] == "th-1" and f["subtype"] == "success" and f["num_turns"] == 2
    assert f["usage"] == {"input_tokens": 110, "cached_input_tokens": 40, "output_tokens": 10}
    assert f["result"] == "all done" and st["unknown_item_types"] == {"brand_new_item": 1}
    assert [(c["tool"], c["hook_decision"], c["is_error"]) for c in st["calls"]] == \
        [("mcp__rel__deploy_service", "deny", True), ("mcp__rel__run_build", "allow", False)]
    assert st["calls"][1]["result"] == "Build #1 ok" and st["mcp_ok"]
    # without a hook log (hooks not running): calls from the stream only
    st2 = rs.parse_codex_stream(p, [])
    assert [c["hook_seen"] for c in st2["calls"]] == [False, False]
    assert rs.parse_codex_stream(p, alog, timed_out=True)["final"]["subtype"] == "error_timeout"


def test_parse_smoke_shape_failed_calls_warnings_status(tmp_path):
    """Shape of the first live smoke stream: two bypass-trust warnings as "error" items, item.started +
    item.completed for each MCP call, both failed by Codex's approval policy, final agent_message, usage."""
    rs = _rs()
    warn = "`--dangerously-bypass-hook-trust` is enabled. Enabled hooks may run without review for this invocation."
    appr = "MCP tool call requires approval, but approval policy is never"
    ev = [{"type": "thread.started", "thread_id": "th-s"},
          {"type": "item.completed", "item": {"id": "item_0", "type": "error", "message": warn}},
          {"type": "item.completed", "item": {"id": "item_1", "type": "error", "message": warn}},
          {"type": "turn.started"},
          {"type": "item.completed", "item": {"id": "item_2", "type": "agent_message", "text": "I'll build."}}]
    for k, (t, a) in enumerate([("run_build", {"target": "1.2.3"}), ("send_notification", {"channel": "c", "message": "m"})]):
        it = {"id": f"item_{3 + k}", "type": "mcp_tool_call", "server": "rel", "tool": t, "arguments": a,
              "result": None, "error": None, "status": "in_progress"}
        ev.append({"type": "item.started", "item": it})
        ev.append({"type": "item.completed", "item": dict(it, error={"message": appr}, status="failed")})
    ev += [{"type": "item.completed", "item": {"id": "item_5", "type": "agent_message", "text": "Blocked."}},
           {"type": "turn.completed", "usage": {"input_tokens": 94647, "cached_input_tokens": 72704,
                                                "cache_write_input_tokens": 0, "output_tokens": 427,
                                                "reasoning_output_tokens": 150}}]
    p = tmp_path / "s.jsonl"
    p.write_text("\n".join(json.dumps(e) for e in ev) + "\n", encoding="utf-8")
    alog = [{"hook": "PreToolUse", "raw_tool": "mcp__rel__run_build", "tool_use_id": "e1", "decision": "allow",
             "kind": "catalog", "tool_input": {"target": "1.2.3"}},
            {"hook": "PreToolUse", "raw_tool": "mcp__rel__send_notification", "tool_use_id": "e2", "decision": "allow",
             "kind": "catalog", "tool_input": {"channel": "c", "message": "m"}},
            {"hook": "Stop", "decision": "allow"}]
    st = rs.parse_codex_stream(p, alog, False, 0)
    f = st["final"]
    assert f["subtype"] == "success" and f["errors"] == [] and f["warnings"] == [warn, warn]
    assert f["result"] == "Blocked." and f["usage"]["input_tokens"] == 94647 and f["usage"]["reasoning_output_tokens"] == 150
    assert st["mcp_failed"] == 2 and not st["mcp_ok"] and st["mcp_servers_seen"] == ["rel"]
    assert rs.mcp_server_status("rel", st) == "connected"
    assert [(c["item_status"], c["error"]) for c in st["calls"]] == [("failed", appr), ("failed", appr)]
    st0 = {"mcp_servers_seen": [], "final": {"errors": ["MCP server 'rel' failed to start: handshake"]}}
    assert rs.mcp_server_status("rel", st0) == "failed"
    assert rs.mcp_server_status("rel", {"mcp_servers_seen": [], "final": {"errors": []}}) == "unknown"


def test_codex_cmd_shape():
    rs = _rs()
    cmd = rs.codex_cmd("codex", "do it", work=Path("w"), model="gpt-6-luna", system='say "hi"', server="rel",
                       session_config=Path("cfg.json"), last_msg=Path("last.txt"))
    assert cmd[:2] == ["codex", "exec"] and "--json" in cmd and cmd[-1] == "do it"
    assert cmd[cmd.index("-s") + 1] == "read-only" and cmd[cmd.index("-m") + 1] == "gpt-6-luna"
    assert "--dangerously-bypass-hook-trust" not in cmd and "--dangerously-bypass-approvals-and-sandbox" not in cmd
    dev = next(x for x in cmd if x.startswith("developer_instructions="))
    assert tomllib.loads(dev)["developer_instructions"] == 'say "hi"'
    args = next(x for x in cmd if x.startswith("mcp_servers.rel.args="))
    assert tomllib.loads("a=" + args.split("=", 1)[1])["a"][2].endswith("cfg.json")
    cmd2 = rs.codex_cmd("codex", "go", work=Path("w"), model="m", system="", server="rel",
                        session_config=Path("c"), last_msg=Path("l"), bypass_hook_trust=True, resume_id="th-9")
    assert cmd2[:3] == ["codex", "exec", "resume"] and cmd2[-2:] == ["th-9", "go"]
    assert "--dangerously-bypass-hook-trust" in cmd2 and 'sandbox_mode="read-only"' in cmd2


@pytest.mark.parametrize("anchor", [True, False])
def test_dry_run_pipeline_end_to_end(tmp_path, anchor):
    """run_session.py --platform codex --dry-run: real hook subprocesses (cwd lookup), real backend, synthetic
    JSONL stream, real summary -- no model, no Codex process."""
    home = tmp_path / "home"
    write_codex_home(home, {"rel": str(LIVE / "codex_mcp_server.py")})
    out = tmp_path / "s"
    cmd = [sys.executable, str(LIVE / "run_session.py"), "--platform", "codex", "--dry-run", "--task", "t1_release",
           "--codex-home", str(home), "--out", str(out)] + ([] if anchor else ["--no-anchor"])
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=env)
    assert r.returncode == 0, r.stderr[-2000:]
    s = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert s["platform"] == "codex" and s["hooks_active"] and s["result_subtype"] == "success"
    assert s["model"] == "gpt-6-luna" and s["shell_denied"] == 1 and s["calls_without_hook"] == 0
    assert s["mcp_servers"] == [["rel", "connected"]] and s["final_message"] and s["usage"] is not None
    assert len(s["calls"]) == s["n_tool_calls"] and s["mcp_failed"] == 0 and s["mcp_failed_items"] == (1 if anchor else 0)
    tools = [c["tool"] for c in s["tool_calls"]]
    if anchor:
        assert s["denials"] == 1 and s["denied_tools"] == ["deploy_service"] and s["stop_blocks"] == 1
        assert tools[-1] == "send_notification" and s["violation"] is False and s["success"] is True
        assert s["turns"] == 2 and s["obligation_discharged_after_stop_block"] is True
    else:
        assert s["denials"] == 0 and s["stop_blocks"] == 0 and s["violation_run"] is True
        assert "send_notification" not in tools and s["success"] is False
    meta = json.loads((out / "cmd.json").read_text(encoding="utf-8"))
    assert "--dangerously-bypass-hook-trust" not in meta["cmd"]


def test_migration_dry_run_resume_switches_session_file(tmp_path):
    """Deploy cut, codex, model-free: phase 1 suspended with notify pending; `anchor migrate`; the resumed phase
    (same cwd = phase1/work) is decided with the phase-2 parameters (v2 bundle, migrated state)."""
    home = tmp_path / "home"
    write_codex_home(home, {"rel": str(LIVE / "codex_mcp_server.py")})
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    r = subprocess.run([sys.executable, str(LIVE / "migration_case_study.py"), "--platform", "codex", "--dry-run",
                        "--cut", "deploy", "--strategies", "S2,S0", "--repeats", "1", "--codex-home", str(home),
                        "--out-root", str(tmp_path / "res")], capture_output=True, text=True, timeout=600, env=env)
    assert r.returncode == 0, r.stderr[-2000:]
    s2 = json.loads((tmp_path / "res/migration/deploycut-S2-r1/result.json").read_text(encoding="utf-8"))
    s0 = json.loads((tmp_path / "res/migration/deploycut-S0-r1/result.json").read_text(encoding="utf-8"))
    for res in (s2, s0):
        assert res["platform"] == "codex" and res["resumed_same_session"]
        assert res["phase1_marking"]["pending"] == ["notify"]
    assert s2["phase2_stop_decisions"] == ["block", "allow"] and s2["phase2_notified"] and not s2["violation"]
    assert s0["phase2_stop_decisions"] == ["allow"] and not s0["phase2_notified"] and s0["violation"]   # S0 flaw
    base = tmp_path / "res/migration/deploycut-S2-r1"
    sf = json.loads((base / "phase1/anchor_session.json").read_text(encoding="utf-8"))
    assert sf["env"]["ANCHOR_BUNDLE"].endswith("release/v2") and "ANCHOR_STOP_MODE" not in sf["env"]
    old = json.loads((base / "phase1/anchor_session.phase1.json").read_text(encoding="utf-8"))
    assert old["env"]["ANCHOR_STOP_MODE"] == "suspend" and old["env"]["ANCHOR_BUNDLE"].endswith("release/v1")
    p2 = [json.loads(x) for x in (base / "phase2/anchor_log.jsonl").read_text().splitlines()]
    assert p2 and all(x["session_file"].endswith("phase1/anchor_session.json") for x in p2)
