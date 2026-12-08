"""Platform-independent hook adapter core shared by ``anchor.hooks.claude_code`` and ``anchor.hooks.codex``.

One hook invocation = one JSON object on stdin -> one decision JSON on stdout (exit code always 0), decided
by the same :class:`~anchor.enforcer.Enforcer` and logged as the same JSONL record.  The ``platform``
parameter selects the few platform differences:

claude  (unchanged behaviour)
  parameters from ANCHOR_* environment variables (set in settings.json ``env``); PreToolUse allow is printed as
  ``permissionDecision: "allow"``; the Stop-block cap applies only while ``stop_hook_active`` is set.

codex
  * parameters: one shared CODEX_HOME carries ONE hook definition for every session, so per-session parameters
    are looked up at call time (first hit wins):
      1. ``ANCHOR_SESSION_FILE`` (environment, if Codex passes the runner's environment to the hook);
      2. ``anchor_session.json`` in the hook's ``cwd`` (payload field, = the session's ``-C`` work dir; Codex
         runs hook commands with the session cwd) or in its parent directory;
      3. plain ANCHOR_* environment variables (as for Claude Code).
    The session file is ``{"platform": "codex", "anchor": true|false, "env": {"ANCHOR_SPEC": ..., ...}}``;
    relative paths in ``env`` are resolved against the file's directory.  Its ``env`` replaces every ANCHOR_*
    variable of the process environment (the file is authoritative).
  * built-in shell / patch tools (Bash, exec_command, shell, apply_patch, Edit, Write, ...) are not in any
    catalog: denied fail-closed and logged with ``kind="shell_denied"`` (also with the anchor off: the
    baseline arm must see the same tool surface, Claude runs disable the built-in tools on the command line);
  * ``"anchor": false`` (baseline arm): catalog-only mode -- shell tools and tools outside the harness catalog
    denied (the Claude baseline gets the same surface from --allowedTools), every catalog call allowed, Stop
    always allowed; the decisions are still logged (so both arms share the call log);
  * PreToolUse allow is printed as ``{}`` (Codex proceeds when a hook returns no decision; a bare
    ``permissionDecision: "allow"`` without ``updatedInput`` is not documented for Codex); deny is the same JSON;
  * Stop: ``{"decision": "block", "reason": ...}`` makes Codex continue with ``reason`` as the next prompt
    (one more turn); the Stop-block cap ANCHOR_MAX_STOP_BLOCKS counts every block (``stop_hook_active`` is not
    required), which bounds the number of turns of a session to 1 + cap.

Both platforms: ``ANCHOR_STOP_MODE=suspend`` allows Stop without changing the session state and logs
``decision="suspend"`` with the pending obligations (used to suspend a session for a migration study).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Mapping as TMapping

from ..dcr import load_graph
from ..enforcer import Enforcer
from ..harness import Call, ToolResult, load_harness
from ..mapping import load_mapping

CLAUDE, CODEX = "claude", "codex"
SESSION_FILE = "anchor_session.json"
# built-in tools of the Codex harness that are not part of any governed catalog (shell + patch/edit)
SHELL_TOOLS = frozenset({"Bash", "bash", "exec_command", "shell", "local_shell", "unified_exec", "container.exec",
                         "write_stdin", "shell_command", "apply_patch", "Edit", "Write", "MultiEdit"})


def _paths(env: TMapping[str, str]) -> tuple[str, str, str | None]:
    bundle = env.get("ANCHOR_BUNDLE")
    spec = env.get("ANCHOR_SPEC") or (str(Path(bundle) / "spec.dcr.json") if bundle else None)
    mapping = env.get("ANCHOR_MAPPING") or (str(Path(bundle) / "mapping.json") if bundle else None)
    harness = env.get("ANCHOR_HARNESS") or (str(Path(bundle) / "harness.json") if bundle else None)
    if not spec or not mapping:
        raise RuntimeError("ANCHOR_SPEC and ANCHOR_MAPPING (or ANCHOR_BUNDLE) must be set")
    return spec, mapping, harness


def build_enforcer(env: TMapping[str, str]) -> Enforcer:
    spec, mapping, harness = _paths(env)
    g = load_graph(spec)
    h = load_harness(harness) if harness and os.path.exists(harness) else None
    return Enforcer(g, load_mapping(mapping), h, env.get("ANCHOR_STATE_DIR") or ".anchor-state", spec_id=g.name)


# ---------------------------------------------------------------- per-session parameters (codex)
_PATH_KEYS = ("ANCHOR_SPEC", "ANCHOR_MAPPING", "ANCHOR_HARNESS", "ANCHOR_BUNDLE", "ANCHOR_STATE_DIR", "ANCHOR_LOG")


def find_session_file(payload: dict, env: TMapping[str, str]) -> Path | None:
    f = env.get("ANCHOR_SESSION_FILE")
    if f and Path(f).is_file():
        return Path(f)
    cwds = [payload.get("cwd")] if payload.get("cwd") else []
    try:
        cwds.append(os.getcwd())
    except OSError:
        pass
    for c in cwds:
        d = Path(c)
        for cand in (d / SESSION_FILE, d.parent / SESSION_FILE):
            if cand.is_file():
                return cand
    return None


def session_params(payload: dict, env: TMapping[str, str]) -> tuple[dict, dict]:
    """(effective environment, info) for a Codex hook call; see the module docstring."""
    f = find_session_file(payload, env)
    if f is None:
        return dict(env), {"session_file": None, "anchor": True}
    data = json.loads(f.read_text(encoding="utf-8"))
    eff = {k: v for k, v in env.items() if not k.startswith("ANCHOR_")}
    for k, v in (data.get("env") or {}).items():
        v = str(v)
        if k in _PATH_KEYS and v and not Path(v).is_absolute():
            v = str((f.parent / v).resolve())
        eff[k] = v
    return eff, {"session_file": str(f).replace("\\", "/"), "anchor": bool(data.get("anchor", True))}


# ---------------------------------------------------------------- tool results
def result_from_payload(payload: dict) -> ToolResult:
    """The result r of a PostToolUse / PostToolUseFailure payload (Claude Code and Codex send the PreToolUse
    fields plus ``tool_response``; Claude Code's PostToolUseFailure carries ``error`` instead).

    value: ``tool_response`` (``tool_output`` as a fallback name); a string that holds a JSON object or array is
    decoded (MCP servers often return JSON as text), other strings stay text.  error flag: PostToolUseFailure, a
    payload-level ``is_error: true``, or an MCP-style ``isError`` / ``is_error: true`` in the response object."""
    if payload.get("hook_event_name") == "PostToolUseFailure":
        err = payload.get("error")
        return ToolResult(err if err is not None else payload.get("tool_response"), True)
    resp = payload.get("tool_response", payload.get("tool_output"))
    if isinstance(resp, str) and resp.strip()[:1] in ("{", "["):
        try:
            resp = json.loads(resp)
        except ValueError:
            pass
    err = payload.get("is_error") is True or (isinstance(resp, dict) and (resp.get("isError") is True
                                                                           or resp.get("is_error") is True))
    return ToolResult(resp, bool(err))


# ---------------------------------------------------------------- decisions
def _call(enf: Enforcer, payload: dict, rec: dict) -> Call:
    raw = payload.get("tool_name", "") or ""
    bare = enf.harness.bare_tool_name(raw) if enf.harness is not None else raw
    rec.update(raw_tool=raw, tool=bare)
    return Call(bare, dict(payload.get("tool_input") or {}), "main")


def _instance(enf: Enforcer, sid: str, payload: dict) -> str:
    at = payload.get("agent_type")
    return enf.session(sid).instance(at, payload.get("agent_id")) if at else "main"


def _missed(rec: dict, d) -> None:
    """Timed specs: deadlines missed while time advanced before this decision go to the JSONL log."""
    if getattr(d, "missed", None):
        rec["deadline_missed"] = list(d.missed)


def _pre_out(allow: bool, reason: str, platform: str) -> dict:
    if allow and platform == CODEX:
        return {}
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow" if allow else "deny",
                                   "permissionDecisionReason": reason}}


def _kind(enf: Enforcer | None, raw: str) -> str:
    if raw in SHELL_TOOLS:
        return "shell_denied"
    if enf is not None and enf.harness is not None and enf.harness.bare_tool_name(raw) in enf.harness.tools:
        return "catalog"
    return "non_catalog" if enf is not None and enf.harness is not None else "unknown"


def _shell_reason(enf: Enforcer | None, sid: str, raw: str) -> str:
    msg = (f"ANCHOR: built-in tool '{raw}' is not part of the governed tool catalog (fail-closed): shell commands "
           f"and file edits are not available in this session; use the catalog tools")
    if enf is not None:
        try:
            msg += ". Enabled now: " + enf.enabled_tools_text(enf._enabled(enf.session(sid).marking))
        except Exception:  # noqa: BLE001 - the reason text is best-effort, the denial is not
            pass
    return msg + "."


def handle(payload: dict, env: TMapping[str, str], platform: str = CLAUDE) -> tuple[dict, dict]:
    """Return (stdout JSON, log record)."""
    ev = payload.get("hook_event_name", "")
    sid = str(payload.get("session_id") or "default")
    rec: dict[str, Any] = {"hook": ev, "session_id": sid, "tool_use_id": payload.get("tool_use_id"),
                           "agent_id": payload.get("agent_id"), "agent_type": payload.get("agent_type"),
                           "raw_tool": payload.get("tool_name")}
    anchor_on = True
    if platform != CLAUDE:
        rec["platform"] = platform
    try:
        if platform == CODEX:
            env, info = session_params(payload, env)
            anchor_on = info["anchor"]
            rec.update(session_file=info["session_file"], anchor=anchor_on, turn_id=payload.get("turn_id"))
            if ev == "PreToolUse":
                rec["tool_input"] = payload.get("tool_input")
        if platform == CODEX and not anchor_on:
            return _catalog_only(payload, env, ev, sid, rec)
        enf = build_enforcer(env)
        if ev == "PreToolUse":
            if platform == CODEX:
                raw = payload.get("tool_name", "") or ""
                rec["kind"] = _kind(enf, raw)
                if rec["kind"] == "shell_denied":
                    reason = _shell_reason(enf, sid, raw)
                    rec.update(tool=raw, principal="main", event=None, decision="deny", reason=reason)
                    return _pre_out(False, reason, platform), rec
            a = _call(enf, payload, rec)
            d = enf.pre_tool_use(sid, a, payload.get("agent_type"), payload.get("agent_id"),
                                 payload.get("tool_use_id"))
            _missed(rec, d)
            rec.update(principal=_instance(enf, sid, payload), event=d.event,
                       decision="allow" if d.allow else "deny", reason=d.reason)
            return _pre_out(d.allow, d.reason, platform), rec
        if ev in ("PostToolUse", "PostToolUseFailure") and enf.mapping.post_rules:
            # tool outcomes (R22): the result is recorded, never refused; a non-enabled outcome is a model error
            a = _call(enf, payload, rec)
            res = result_from_payload(payload)
            d = enf.post_call(sid, a, res, payload.get("agent_type"), payload.get("agent_id"),
                              payload.get("tool_use_id"))
            _missed(rec, d)
            rec.update(principal=_instance(enf, sid, payload), event=d.event, outcome_event=d.event,
                       result_error=res.error, decision="record", reason=d.reason)
            if d.model_error:
                rec["model_error"] = True
            return {}, rec
        if ev == "PostToolUse":
            a = _call(enf, payload, rec)
            d = enf.post_tool_use_as(sid, a, payload.get("agent_type"), payload.get("agent_id"))
            _missed(rec, d)
            rec.update(principal=_instance(enf, sid, payload), event=d.event, decision="record", reason=d.reason)
            return {}, rec
        if ev in ("Stop", "SubagentStop"):
            if ev == "Stop" and (env.get("ANCHOR_STOP_MODE") or "").lower() == "suspend":
                s = enf.session(sid)
                rec.update(decision="suspend", reason="session suspended (ANCHOR_STOP_MODE=suspend)",
                           pending=enf.graph.pending_included(s.marking))
                return {}, rec
            if ev == "Stop":
                d = enf.stop(sid)
            else:
                agent = payload.get("agent_type") or payload.get("agent_id") or "subagent"
                rec["agent"] = agent
                d = enf.subagent_stop(sid, agent, payload.get("agent_id") if payload.get("agent_type") else None)
                rec["principal"] = _instance(enf, sid, payload)
            _missed(rec, d)
            if not d.allow:
                cap = int(env.get("ANCHOR_MAX_STOP_BLOCKS", "0") or 0)
                active = payload.get("stop_hook_active") or platform == CODEX
                if cap and active and enf.session(sid).stop_blocks > cap:
                    rec.update(decision="allow", reason="stop-block cap reached; ending non-accepting",
                               pending=d.pending, violation=True)
                    return {}, rec
                rec.update(decision="block", reason=d.reason, pending=d.pending)
                return {"decision": "block", "reason": d.reason}, rec
            rec.update(decision="allow", reason=d.reason)
            return {}, rec
        if ev == "SubagentStart":
            agent = payload.get("agent_type") or payload.get("agent_id") or "subagent"
            d = enf.subagent_start(sid, agent, "main", payload.get("agent_id") if payload.get("agent_type") else None)
            _missed(rec, d)
            rec["principal"] = _instance(enf, sid, payload)
            rec.update(agent=agent, event=d.event, decision="record", reason=d.reason)
            return {}, rec
        rec.update(decision="ignored")
        return {}, rec
    except Exception as exc:  # fail-closed for tool calls
        rec.update(error=f"{type(exc).__name__}: {exc}")
        if ev in ("PostToolUse", "PostToolUseFailure"):
            rec["model_error"] = True          # fail-closed does not apply to results; a hook error is a model error
        if ev == "PreToolUse":
            reason = f"ANCHOR internal error (fail-closed): {exc}"
            rec.update(decision="deny", reason=reason)
            return ({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                            "permissionDecisionReason": reason}}, rec)
        rec.update(decision="allow")
        return {}, rec


def _catalog_only(payload: dict, env: TMapping[str, str], ev: str, sid: str, rec: dict) -> tuple[dict, dict]:
    """Codex baseline arm (anchor off): same tool surface as an anchored session, no DCR decisions."""
    if ev == "PreToolUse":
        raw = payload.get("tool_name", "") or ""
        h = None
        hp = env.get("ANCHOR_HARNESS")
        if hp and os.path.exists(hp):
            h = load_harness(hp)
        bare = h.bare_tool_name(raw) if h is not None else raw
        rec.update(tool=bare, principal="main", event=None)
        if raw in SHELL_TOOLS:
            reason = (f"ANCHOR: built-in tool '{raw}' is not part of the tool catalog (fail-closed): shell commands "
                      f"and file edits are not available in this session; use the catalog tools.")
            rec.update(kind="shell_denied", decision="deny", reason=reason)
            return _pre_out(False, reason, CODEX), rec
        if h is None or bare not in h.tools:
            # same surface as the Claude baseline (--allowedTools = the catalog): other tools are refused
            reason = f"tool '{raw}' is not in the tool catalog of this session (catalog-only mode)."
            rec.update(kind="non_catalog", decision="deny", reason=reason)
            return _pre_out(False, reason, CODEX), rec
        rec.update(kind="catalog", decision="allow", reason="anchor off (catalog-only mode)")
        return {}, rec
    rec.update(decision="allow" if ev in ("Stop", "SubagentStop") else "ignored", reason="anchor off")
    return {}, rec


def main(platform: str = CLAUDE, t_import: float | None = None, argv: list[str] | None = None) -> int:
    t0 = time.perf_counter()
    t_import = t0 if t_import is None else t_import
    env = os.environ
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            raise ValueError("hook input is not a JSON object")
    except ValueError as exc:
        payload = {"hook_event_name": "PreToolUse", "_parse_error": str(exc)}
        out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                      "permissionDecisionReason": f"ANCHOR: unreadable hook input ({exc})"}}
        rec: dict = {"hook": "?", "decision": "deny", "error": str(exc)}
        if platform != CLAUDE:
            rec["platform"] = platform
        log = env.get("ANCHOR_LOG")
    else:
        out, rec = handle(payload, env, platform)
        log = env.get("ANCHOR_LOG")
        if platform == CODEX:
            try:
                log = session_params(payload, env)[0].get("ANCHOR_LOG")
            except Exception:  # noqa: BLE001
                pass
    sys.stdout.write(json.dumps(out))
    sys.stdout.flush()
    now = time.perf_counter()
    rec["latency_ms"] = round((now - t0) * 1000, 3)              # adapter-internal (main() only)
    rec["latency_total_ms"] = round((now - t_import) * 1000, 3)  # since module import (incl. imports)
    rec["ts"] = time.time()
    if log:
        try:
            Path(log).parent.mkdir(parents=True, exist_ok=True)
            with open(log, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, default=str) + "\n")
        except OSError:
            pass
    return 0
