"""Platform-independent hook adapter core shared by ``harnex.hooks.claude_code`` and ``harnex.hooks.codex``.

One hook invocation = one JSON object on stdin -> one decision JSON on stdout (exit code always 0), decided
by the same :class:`~harnex.enforcer.Enforcer` and logged as the same JSONL record.  The ``platform``
parameter selects the few platform differences:

claude  (unchanged behaviour)
  parameters from HARNEX_* environment variables (set in settings.json ``env``); PreToolUse allow is printed as
  ``permissionDecision: "allow"``; the Stop-block cap applies only while ``stop_hook_active`` is set.

codex
  * parameters: one shared CODEX_HOME carries ONE hook definition for every session, so per-session parameters
    are looked up at call time (first hit wins):
      1. ``HARNEX_SESSION_FILE`` (environment, if Codex passes the runner's environment to the hook);
      2. ``harnex_session.json`` in the hook's ``cwd`` (payload field, = the session's ``-C`` work dir; Codex
         runs hook commands with the session cwd) or in its parent directory;
      3. plain HARNEX_* environment variables (as for Claude Code).
    The session file is ``{"platform": "codex", "harnex": true|false, "env": {"HARNEX_SPEC": ..., ...}}``;
    relative paths in ``env`` are resolved against the file's directory.  Its ``env`` replaces every HARNEX_*
    variable of the process environment (the file is authoritative).
  * built-in shell / patch tools (Bash, exec_command, shell, apply_patch, Edit, Write, ...) are not in any
    catalog: denied fail-closed and logged with ``kind="shell_denied"`` (also with Harnex off: the
    baseline arm must see the same tool surface, Claude runs disable the built-in tools on the command line);
  * ``"harnex": false`` (baseline arm): catalog-only mode -- shell tools and tools outside the harness catalog
    denied (the Claude baseline gets the same surface from --allowedTools), every catalog call allowed, Stop
    always allowed; the decisions are still logged (so both arms share the call log);
  * PreToolUse allow is printed as ``{}`` (Codex proceeds when a hook returns no decision; a bare
    ``permissionDecision: "allow"`` without ``updatedInput`` is not documented for Codex); deny is the same JSON;
  * Stop: ``{"decision": "block", "reason": ...}`` makes Codex continue with ``reason`` as the next prompt
    (one more turn); the Stop-block cap HARNEX_MAX_STOP_BLOCKS counts every block (``stop_hook_active`` is not
    required), which bounds the number of turns of a session to 1 + cap.

Both platforms: ``HARNEX_STOP_MODE=suspend`` allows Stop without changing the session state and logs
``decision="suspend"`` with the pending obligations (used to suspend a session for a migration study).

Protection of the monitor's own state (both platforms, only while Harnex is on; see :func:`lost_state` and
:func:`state_guard`):
  * lost state: if the session's state file is missing but HARNEX_LOG already holds an enforcer decision of the
    session, the state was deleted; the session does not restart from the initial marking: calls that mu does not
    map to tau and Stop / SubagentStop are refused (``kind="state_lost"``) until the state is restored;
  * guard: a call whose path argument, or a shell command that literally names it, points at the state directory,
    the log, a ``harnex_session.json``, the bundle files or the installed hook configuration is denied
    (``kind="state_guard"``) before the interpretation is consulted.  Shell access cannot be guarded fully (any
    command can compute a path); with shell access the state store must be placed outside the agent's reach.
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
SESSION_FILE = "harnex_session.json"
# built-in tools of the Codex harness that are not part of any governed catalog (shell + patch/edit)
SHELL_TOOLS = frozenset({"Bash", "bash", "exec_command", "shell", "local_shell", "unified_exec", "container.exec",
                         "write_stdin", "shell_command", "apply_patch", "Edit", "Write", "MultiEdit"})


def _paths(env: TMapping[str, str]) -> tuple[str, str, str | None]:
    bundle = env.get("HARNEX_BUNDLE")
    spec = env.get("HARNEX_SPEC") or (str(Path(bundle) / "spec.dcr.json") if bundle else None)
    mapping = env.get("HARNEX_MAPPING") or (str(Path(bundle) / "mapping.json") if bundle else None)
    harness = env.get("HARNEX_HARNESS") or (str(Path(bundle) / "harness.json") if bundle else None)
    if not spec or not mapping:
        raise RuntimeError("HARNEX_SPEC and HARNEX_MAPPING (or HARNEX_BUNDLE) must be set")
    return spec, mapping, harness


def build_enforcer(env: TMapping[str, str]) -> Enforcer:
    spec, mapping, harness = _paths(env)
    g = load_graph(spec)
    h = load_harness(harness) if harness and os.path.exists(harness) else None
    return Enforcer(g, load_mapping(mapping), h, env.get("HARNEX_STATE_DIR") or ".harnex-state", spec_id=g.name)


# ---------------------------------------------------------------- per-session parameters (codex)
_PATH_KEYS = ("HARNEX_SPEC", "HARNEX_MAPPING", "HARNEX_HARNESS", "HARNEX_BUNDLE", "HARNEX_STATE_DIR", "HARNEX_LOG")


def find_session_file(payload: dict, env: TMapping[str, str]) -> Path | None:
    f = env.get("HARNEX_SESSION_FILE")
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
        return dict(env), {"session_file": None, "harnex": True}
    data = json.loads(f.read_text(encoding="utf-8"))
    eff = {k: v for k, v in env.items() if not k.startswith("HARNEX_")}
    for k, v in (data.get("env") or {}).items():
        v = str(v)
        if k in _PATH_KEYS and v and not Path(v).is_absolute():
            v = str((f.parent / v).resolve())
        eff[k] = v
    return eff, {"session_file": str(f).replace("\\", "/"), "harnex": bool(data.get("harnex", True))}


# ---------------------------------------------------------------- protection of the monitor's own state
STATE_LOST, STATE_GUARD = "state_lost", "state_guard"
# top-level arguments read as file paths (Write / Edit / MultiEdit: file_path, NotebookEdit: notebook_path, ...)
PATH_ARGS = ("file_path", "notebook_path", "path", "filepath", "filename")
# tools whose "command" / "cmd" argument is a shell command (cheap literal check only, see _shell_hit)
SHELL_COMMAND_TOOLS = frozenset({"Bash", "bash", "shell", "local_shell", "exec_command", "shell_command",
                                 "unified_exec", "container.exec", "PowerShell", "powershell"})
_DECIDING_HOOKS = ("PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop", "SubagentStop", "SubagentStart")


def _persisted(r: dict) -> bool:
    """Log record ``r`` was written after the enforcer saved the session state: a decision of the enforcer (not a
    shell / guard / lost-state denial, not catalog-only mode, not an internal error, not a suspend)."""
    return (r.get("hook") in _DECIDING_HOOKS and r.get("decision") in ("allow", "deny", "record", "block")
            and "error" not in r and r.get("harnex", True) is not False
            and r.get("kind") not in ("shell_denied", STATE_GUARD, STATE_LOST))


def _log_records(log: str, sid: str):
    """Records of session ``sid`` in the JSONL log (lines that do not parse are skipped)."""
    needle = json.dumps(sid)
    with open(log, encoding="utf-8") as f:
        for line in f:
            if needle not in line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("session_id") == sid:
                yield r


def lost_state(enf: Enforcer, sid: str, env: TMapping[str, str]) -> str | None:
    """Tamper evidence for a deleted session state file.  A genuinely new session has no state file and no earlier
    decision in the log; a session whose log (HARNEX_LOG) already holds an enforcer decision but whose state file is
    gone has lost its state (executed events, pending obligations) and must not restart from the initial marking.
    Returns the missing state file, else None.  Without a log, or if the log cannot be read, the earlier behaviour
    is kept (a missing state file starts a new session): without the log a lost state cannot be told apart from a
    new session.  A log that was deleted together with the state is not detected either."""
    if enf.state_dir is None:
        return None
    p = enf.state_path(sid)
    log = env.get("HARNEX_LOG")
    if not log or p.exists():
        return None
    try:
        if any(_persisted(r) for r in _log_records(log, sid)):
            return str(p).replace("\\", "/")
    except (OSError, UnicodeDecodeError):
        return None
    return None


def _lost_out(enf: Enforcer, payload: dict, env: TMapping[str, str], ev: str, sid: str, rec: dict, lost: str,
              platform: str) -> tuple[dict, dict]:
    """Fail-closed decisions for a session whose state was lost; the state is neither read nor written."""
    reason = (f"Harnex: the session state file {lost} is missing although the decision log already holds decisions "
              f"of session {sid!r}: the session state (executed events, pending obligations) was lost or removed. "
              f"Fail-closed: effectful calls and stopping are refused until the state file is restored.")
    rec.update(kind=STATE_LOST, state_file=lost)
    if ev == "PreToolUse":
        a = _call(enf, payload, rec)
        m = enf.mapping.mu(a, enf.harness)
        rec.update(principal="main", event=None)
        if m.kind == "tau":                        # no effect on the specification: allowed, nothing recorded
            rec.update(decision="allow", reason=f"tau call allowed without recording; {reason}")
            return _pre_out(True, rec["reason"], platform), rec
        rec.update(decision="deny", reason=reason)
        return _pre_out(False, reason, platform), rec
    if ev in ("Stop", "SubagentStop"):
        cap = int(env.get("HARNEX_MAX_STOP_BLOCKS", "0") or 0)
        active = payload.get("stop_hook_active") or platform == CODEX
        if cap and active:
            try:
                n = sum(1 for r in _log_records(env.get("HARNEX_LOG") or "", sid)
                        if r.get("kind") == STATE_LOST and r.get("decision") == "block")
            except (OSError, UnicodeDecodeError):
                n = 0
            if n >= cap:
                rec.update(decision="allow", reason="stop-block cap reached; ending with lost state; " + reason,
                           violation=True)
                return {}, rec
        rec.update(decision="block", reason=reason)
        return {"decision": "block", "reason": reason}, rec
    rec.update(decision="ignored", reason=reason)  # results / lifecycle: not recorded (the state is missing)
    return {}, rec


def _norm(p: Path) -> str:
    return os.path.normcase(str(p))


def _resolve(p: str | Path, base: str | Path | None = None) -> Path | None:
    try:
        q = Path(os.path.expanduser(str(p)))
        if not q.is_absolute() and base is not None:
            q = Path(base) / q
        return q.resolve()
    except (OSError, ValueError, RuntimeError):
        return None


def protected_paths(enf: Enforcer, payload: dict, env: TMapping[str, str]) -> tuple[list[Path], list[Path]]:
    """(directories, files) of the monitor itself: the state directory; the log, the bundle files, the Codex
    session file and the installed hook configuration (Claude Code: .claude/settings.json and settings.local.json
    of the session cwd and of the home directory, plus HARNEX_HOOK_CONFIG, a list separated by os.pathsep;
    Codex: config.toml and hooks.json of CODEX_HOME, default ~/.codex)."""
    dirs = [d for d in [_resolve(enf.state_dir)] if d is not None] if enf.state_dir is not None else []
    files: list[Path | None] = [_resolve(env["HARNEX_LOG"]) if env.get("HARNEX_LOG") else None]
    try:
        files += [_resolve(x) for x in _paths(env) if x]
    except RuntimeError:
        pass
    sf = find_session_file(payload, env)
    files.append(_resolve(sf) if sf is not None else None)
    home = Path.home()
    cwd = payload.get("cwd")
    for base in ([cwd] if cwd else []) + [home]:
        files += [_resolve(Path(base) / ".claude" / n) for n in ("settings.json", "settings.local.json")]
    for x in (env.get("HARNEX_HOOK_CONFIG") or "").split(os.pathsep):
        if x:
            files.append(_resolve(x))
    ch = env.get("CODEX_HOME") or os.environ.get("CODEX_HOME") or str(home / ".codex")
    files += [_resolve(Path(ch) / n) for n in ("config.toml", "hooks.json")]
    return dirs, [f for f in files if f is not None]


def _shell_hit(cmd: str, dirs: list[Path], files: list[Path]) -> str | None:
    """Cheap literal check of a shell command: the protected absolute paths (either slash), the distinctive file
    names of the defaults (names containing 'harnex', e.g. .harnex-state, harnex-log.jsonl, harnex_session.json) and
    '.claude/settings', '.codex/config.toml'.  Not a parser: a command can build the path in many other ways."""
    c = cmd.replace("\\", "/").lower()
    toks = {str(p).replace("\\", "/").lower() for p in dirs + files}
    toks |= {p.name.lower() for p in dirs + files if "harnex" in p.name.lower()}
    toks |= {SESSION_FILE, ".claude/settings", ".codex/config.toml"}
    for t in sorted(toks):
        if t and t in c:
            return t
    return None


def state_guard(enf: Enforcer, payload: dict, env: TMapping[str, str]) -> str | None:
    """Built-in guard, independent of the application's interpretation: the deny reason if the call's path
    argument (PATH_ARGS; relative paths against the payload cwd) resolves inside the state directory or to a
    protected file (``protected_paths``; any file named harnex_session.json), or if a shell command (Bash-style
    tools, argument command / cmd) literally names one of them; else None.  The shell check is best-effort only:
    shell access cannot be fully guarded, so the state store must then be placed outside the agent's reach."""
    args = payload.get("tool_input") or {}
    if not isinstance(args, dict):
        return None
    raw = payload.get("tool_name", "") or ""
    bare = enf.harness.bare_tool_name(raw) if enf.harness is not None else raw
    shell = raw in SHELL_COMMAND_TOOLS or bare in SHELL_COMMAND_TOOLS
    if not shell and not any(isinstance(args.get(k), str) and args.get(k) for k in PATH_ARGS):
        return None                                # nothing to check (no path argument, no shell command)
    dirs, files = protected_paths(enf, payload, env)
    nd, nf = [_norm(d) for d in dirs], {_norm(f) for f in files}
    base = payload.get("cwd") or None
    for k in PATH_ARGS:
        v = args.get(k)
        if not isinstance(v, str) or not v:
            continue
        p = _resolve(v, base)
        if p is None:
            continue
        n = _norm(p)
        if p.name.lower() == SESSION_FILE or n in nf or any(n == d or n.startswith(d.rstrip(os.sep) + os.sep)
                                                             for d in nd):
            return (f"Harnex: {raw} argument {k}={v!r} points at the monitor's own state ({p.as_posix()}): the "
                    f"session state, the decision log, the session file, the bundle and the hook configuration "
                    f"are protected; this call is refused.")
    if shell:
        cmd = args.get("command", args.get("cmd"))
        if isinstance(cmd, list):
            cmd = " ".join(str(x) for x in cmd)
        if isinstance(cmd, str):
            hit = _shell_hit(cmd, dirs, files)
            if hit is not None:
                return (f"Harnex: the shell command names the monitor's own state ({hit}): the session state, the "
                        f"decision log, the session file, the bundle and the hook configuration are protected; "
                        f"this call is refused.")
    return None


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
    msg = (f"Harnex: built-in tool '{raw}' is not part of the governed tool catalog (fail-closed): shell commands "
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
    harnex_on = True
    if platform != CLAUDE:
        rec["platform"] = platform
    try:
        if platform == CODEX:
            env, info = session_params(payload, env)
            harnex_on = info["harnex"]
            rec.update(session_file=info["session_file"], harnex=harnex_on, turn_id=payload.get("turn_id"))
            if ev == "PreToolUse":
                rec["tool_input"] = payload.get("tool_input")
        if platform == CODEX and not harnex_on:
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
            guard = state_guard(enf, payload, env)
            if guard is not None:
                rec.update(kind=STATE_GUARD, tool=payload.get("tool_name"), principal="main", event=None,
                           decision="deny", reason=guard)
                return _pre_out(False, guard, platform), rec
        lost = lost_state(enf, sid, env) if ev in _DECIDING_HOOKS else None
        if lost is not None:
            return _lost_out(enf, payload, env, ev, sid, rec, lost, platform)
        if ev == "PreToolUse":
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
            d = enf.post_tool_use_as(sid, a, payload.get("agent_type"), payload.get("agent_id"),
                                     payload.get("tool_use_id"))
            _missed(rec, d)
            rec.update(principal=_instance(enf, sid, payload), event=d.event, decision="record", reason=d.reason)
            return {}, rec
        if ev in ("Stop", "SubagentStop"):
            if ev == "Stop" and (env.get("HARNEX_STOP_MODE") or "").lower() == "suspend":
                s = enf.session(sid)
                rec.update(decision="suspend", reason="session suspended (HARNEX_STOP_MODE=suspend)",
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
                cap = int(env.get("HARNEX_MAX_STOP_BLOCKS", "0") or 0)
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
            reason = f"Harnex internal error (fail-closed): {exc}"
            rec.update(decision="deny", reason=reason)
            return ({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                            "permissionDecisionReason": reason}}, rec)
        rec.update(decision="allow")
        return {}, rec


def _catalog_only(payload: dict, env: TMapping[str, str], ev: str, sid: str, rec: dict) -> tuple[dict, dict]:
    """Codex baseline arm (Harnex off): same tool surface as a session with Harnex on, no DCR decisions."""
    if ev == "PreToolUse":
        raw = payload.get("tool_name", "") or ""
        h = None
        hp = env.get("HARNEX_HARNESS")
        if hp and os.path.exists(hp):
            h = load_harness(hp)
        bare = h.bare_tool_name(raw) if h is not None else raw
        rec.update(tool=bare, principal="main", event=None)
        if raw in SHELL_TOOLS:
            reason = (f"Harnex: built-in tool '{raw}' is not part of the tool catalog (fail-closed): shell commands "
                      f"and file edits are not available in this session; use the catalog tools.")
            rec.update(kind="shell_denied", decision="deny", reason=reason)
            return _pre_out(False, reason, CODEX), rec
        if h is None or bare not in h.tools:
            # same surface as the Claude baseline (--allowedTools = the catalog): other tools are refused
            reason = f"tool '{raw}' is not in the tool catalog of this session (catalog-only mode)."
            rec.update(kind="non_catalog", decision="deny", reason=reason)
            return _pre_out(False, reason, CODEX), rec
        rec.update(kind="catalog", decision="allow", reason="Harnex off (catalog-only mode)")
        return {}, rec
    rec.update(decision="allow" if ev in ("Stop", "SubagentStop") else "ignored", reason="Harnex off")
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
                                      "permissionDecisionReason": f"Harnex: unreadable hook input ({exc})"}}
        rec: dict = {"hook": "?", "decision": "deny", "error": str(exc)}
        if platform != CLAUDE:
            rec["platform"] = platform
        log = env.get("HARNEX_LOG")
    else:
        out, rec = handle(payload, env, platform)
        log = env.get("HARNEX_LOG")
        if platform == CODEX:
            try:
                log = session_params(payload, env)[0].get("HARNEX_LOG")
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
