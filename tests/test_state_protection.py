"""Protection of the monitor's own state in the hook layer: tamper evidence for a deleted session state file
(fail-closed instead of a restart from the initial marking) and the built-in guard on paths of the state directory,
the log, harnex_session.json, the bundle and the hook configuration."""
import json
import subprocess
import sys
from pathlib import Path

from harnex.hooks import common
from harnex.hooks.common import STATE_GUARD, STATE_LOST, handle

SRC = str(Path(__file__).resolve().parents[1] / "src")


def _env(release_dir, tmp_path, log=True, **extra):
    e = {"HARNEX_SPEC": str(release_dir / "v1" / "spec.dcr.json"),
         "HARNEX_MAPPING": str(release_dir / "v1" / "mapping.json"),
         "HARNEX_HARNESS": str(release_dir / "v1" / "harness.json"),
         "HARNEX_STATE_DIR": str(tmp_path / "state"), "CODEX_HOME": str(tmp_path / "codex_home")}
    if log:
        e["HARNEX_LOG"] = str(tmp_path / "log.jsonl")
    e.update(extra)
    return e


def run(payload, env, platform=common.CLAUDE):
    """handle() plus the log line that main() appends."""
    out, rec = handle(payload, env, platform)
    if env.get("HARNEX_LOG"):
        with open(env["HARNEX_LOG"], "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, default=str) + "\n")
    return out, rec


def pre(tool, args=None, sid="S1", cwd=None, **extra):
    d = {"hook_event_name": "PreToolUse", "session_id": sid, "tool_name": tool, "tool_input": args or {}}
    if cwd is not None:
        d["cwd"] = str(cwd)
    d.update(extra)
    return d


def decision(out):
    return out["hookSpecificOutput"]["permissionDecision"]


def test_deleted_state_fails_closed_and_recovers(release_dir, tmp_path):
    env = _env(release_dir, tmp_path)
    assert decision(run(pre("run_build"), env)[0]) == "allow"
    st = tmp_path / "state" / "S1.json"
    saved = st.read_text(encoding="utf-8")
    st.unlink()
    out, rec = run(pre("run_tests"), env)                     # enabled after build: would be allowed
    assert decision(out) == "deny" and rec["kind"] == STATE_LOST and "missing" in rec["reason"]
    out, rec = run(pre("run_build"), env)                     # a restart would allow build again
    assert decision(out) == "deny" and rec["kind"] == STATE_LOST
    out, rec = run(pre("read_logs"), env)                     # tau: no effect on the specification
    assert decision(out) == "allow" and rec["kind"] == STATE_LOST
    out, rec = run({"hook_event_name": "Stop", "session_id": "S1"}, env)
    assert out["decision"] == "block" and rec["kind"] == STATE_LOST
    assert not st.exists()                                   # the lost state is not re-created
    st.write_text(saved, encoding="utf-8")                   # restored: decided from the restored marking
    out, rec = run(pre("run_tests"), env)
    assert decision(out) == "allow" and "kind" not in rec


def test_new_session_and_no_log_unchanged(release_dir, tmp_path):
    env = _env(release_dir, tmp_path)
    run(pre("run_build", sid="other"), env)
    out, rec = run(pre("run_build", sid="fresh"), env)        # log has decisions of another session only
    assert decision(out) == "allow" and "kind" not in rec
    assert (tmp_path / "state" / "fresh.json").exists()
    env2 = _env(release_dir, tmp_path / "nolog", log=False)  # without a log: as before (restart)
    assert decision(run(pre("run_build"), env2)[0]) == "allow"
    (tmp_path / "nolog" / "state" / "S1.json").unlink()
    out, rec = run(pre("run_build"), env2)
    assert decision(out) == "allow" and "kind" not in rec


def test_unreadable_log_behaves_as_before(release_dir, tmp_path):
    env = _env(release_dir, tmp_path)
    run(pre("run_build"), env)
    (tmp_path / "state" / "S1.json").unlink()
    bad = tmp_path / "log_is_a_dir"
    bad.mkdir()
    out, rec = handle(pre("run_build"), dict(env, HARNEX_LOG=str(bad)))
    assert decision(out) == "allow" and "kind" not in rec


def test_records_that_do_not_imply_a_saved_state():
    assert common._persisted({"hook": "PreToolUse", "decision": "allow"})
    assert common._persisted({"hook": "Stop", "decision": "block"})
    for r in [{"hook": "PreToolUse", "decision": "deny", "kind": "shell_denied"},
              {"hook": "PreToolUse", "decision": "deny", "kind": STATE_GUARD},
              {"hook": "PreToolUse", "decision": "deny", "kind": STATE_LOST},
              {"hook": "PreToolUse", "decision": "allow", "harnex": False},
              {"hook": "PreToolUse", "decision": "deny", "error": "boom"},
              {"hook": "Stop", "decision": "suspend"},
              {"hook": "Notification", "decision": "ignored"}]:
        assert not common._persisted(r), r


def test_lost_state_respects_stop_block_cap(release_dir, tmp_path):
    env = _env(release_dir, tmp_path, HARNEX_MAX_STOP_BLOCKS="2")
    run(pre("run_build"), env)
    (tmp_path / "state" / "S1.json").unlink()
    stop = {"hook_event_name": "Stop", "session_id": "S1", "stop_hook_active": True}
    assert run(stop, env)[0]["decision"] == "block"
    assert run(stop, env)[0]["decision"] == "block"
    out, rec = run(stop, env)
    assert out == {} and rec["decision"] == "allow" and rec["violation"] is True


def test_guard_denies_paths_of_the_monitor(release_dir, tmp_path):
    env = _env(release_dir, tmp_path, HARNEX_STATE_DIR=str(tmp_path / ".harnex-state"))
    run(pre("run_build"), env)
    cwd = tmp_path / "work"
    cwd.mkdir()
    cases = [("Write", {"file_path": str(tmp_path / ".harnex-state" / "S1.json"), "content": "{}"}),
             ("Edit", {"file_path": str(tmp_path / "log.jsonl"), "old_string": "a", "new_string": "b"}),
             ("MultiEdit", {"file_path": str(tmp_path / ".harnex-state"), "edits": []}),
             ("NotebookEdit", {"notebook_path": str(tmp_path / "harnex_session.json")}),
             ("Write", {"file_path": "../harnex_session.json"}),
             ("Write", {"file_path": ".claude/settings.json"}),
             ("Write", {"file_path": str(release_dir / "v1" / "mapping.json")}),
             ("Write", {"file_path": str(tmp_path / "codex_home" / "config.toml")}),
             ("Bash", {"command": f"rm -rf {tmp_path / '.harnex-state'}"}),
             ("Bash", {"command": "rm .harnex-state/S1.json"}),
             ("Bash", {"command": "echo {} > " + str(tmp_path / "log.jsonl").replace("\\", "/")})]
    for tool, args in cases:
        out, rec = run(pre(tool, args, cwd=cwd), env)
        assert decision(out) == "deny" and rec["kind"] == STATE_GUARD, (tool, args, rec)
    for tool, args in [("Write", {"file_path": str(cwd / "notes.txt")}), ("Bash", {"command": "ls -la"})]:
        out, rec = run(pre(tool, args, cwd=cwd), env)        # decided by the interpretation as before
        assert rec.get("kind") != STATE_GUARD
    assert json.loads((tmp_path / ".harnex-state" / "S1.json").read_text())["marking"]["executed"] == ["build"]


def test_guard_codex_shell_tools_keep_their_record(release_dir, tmp_path):
    """Codex: the built-in shell tools are denied as before (kind shell_denied), the guard comes after."""
    env = _env(release_dir, tmp_path)
    out, rec = run(pre("exec_command", {"cmd": f"rm -rf {tmp_path / 'state'}"}), env, common.CODEX)
    assert decision(out) == "deny" and rec["kind"] == "shell_denied"


def test_lost_state_through_the_hook_process(release_dir, tmp_path):
    env = dict(__import__("os").environ, PYTHONPATH=SRC, **_env(release_dir, tmp_path))

    def hook(payload):
        p = subprocess.run([sys.executable, "-m", "harnex.hooks.claude_code"], input=json.dumps(payload),
                           capture_output=True, text=True, env=env, timeout=60)
        return json.loads(p.stdout)

    assert decision(hook(pre("run_build"))) == "allow"
    (tmp_path / "state" / "S1.json").unlink()
    out = hook(pre("run_build"))
    assert decision(out) == "deny" and "missing" in out["hookSpecificOutput"]["permissionDecisionReason"]
    recs = [json.loads(x) for x in (tmp_path / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [r.get("kind") for r in recs] == [None, STATE_LOST]
