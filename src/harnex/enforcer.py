"""The enforcer of a harness governed by a DCR specification (H, G, mu) and in-flight session migration.

* PreToolUse(a): mu(a) = tau -> allow; else e = mu(a): enabled -> allow + execute; else deny with the
  blocking relation and the enabled set.  Unmapped effectful actions are denied (fail-closed).
* Stop: allow iff accepting(M).  SubagentStop(a): allow iff no included pending event has role a.
* Check-and-execute is a critical section: a per-session threading lock, plus (when a state
  directory is used) a per-session lock file so concurrent hook *processes* are serialised too.
* Session state (marking + concrete log) is persisted as JSON, one file per session id, written
  atomically (temp file + os.replace).

Migration strategies: S0 reset, S1 copy-by-name, S2 replay via rho and mu' (ours).

Timed graphs: the session stores ``last_time``; before every decision the enforcer lets
n = floor((now - last_time) / time_unit) units pass with :meth:`Graph.advance` (time cannot be refused at run
time), records missed deadlines in ``violations`` (kind ``deadline_missed``) and on the decision, then decides
as usual.  With ``time_source: "steps"`` one unit passes after every executed event instead.  Migration
replays translated histories with the recorded timestamps (or one tick per event for ``steps``).
"""
from __future__ import annotations

import fnmatch
import json
import math
import os
import re
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .dcr import TICK, Graph, Marking, accepting_reachable
from .harness import (Action, Call, Harness, Spawn, StopAgent, ToolResult, action_from_json, action_to_json,
                      agent_type_of, as_result, principal_matches, result_of_record)
from .mapping import Mapping

S0, S1, S2, S3 = "S0", "S1", "S2", "S3"


@dataclass
class Decision:
    allow: bool
    kind: str                          # pre | post | stop | subagent_stop | subagent_start
    event: str | None = None
    reason: str = ""
    enabled: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)
    blocking: dict | None = None
    missed: list[str] = field(default_factory=list)      # timed: deadlines missed while time advanced
    model_error: bool = False                            # post: outcome event not enabled (fault of the model)

    def to_json(self) -> dict:
        d = dict(self.__dict__)
        if not d["missed"]:
            d.pop("missed")
        if not d["model_error"]:
            d.pop("model_error")
        return d


@dataclass
class Session:
    session_id: str
    marking: Marking
    log: list[dict] = field(default_factory=list)          # allowed concrete actions (incl. tau ones)
    denied: list[dict] = field(default_factory=list)
    status: str = "active"                                 # active | ended | quarantined
    spec: str = ""
    migrations: list[dict] = field(default_factory=list)
    stop_blocks: int = 0
    violations: list[dict] = field(default_factory=list)   # uncontrollable events that were not enabled
    agents: dict[str, list[str]] = field(default_factory=dict)   # agent_type -> distinct agent_ids, first-seen order
    last_time: float | None = None                         # timed graphs: wall-clock time already accounted for
    overdue: list[str] = field(default_factory=list)       # timed: missed deadlines already reported
    model_errors: list[dict] = field(default_factory=list) # outcomes: outcome events that were not enabled etc.

    def instance(self, agent_type: str, agent_id: str | None) -> str:
        """Instance principal '<agent_type>#<i>' (i = 1-based index of agent_id among its type)."""
        if not agent_id:
            return agent_type
        ids = self.agents.setdefault(agent_type, [])
        if agent_id not in ids:
            ids.append(agent_id)
        return f"{agent_type}#{ids.index(agent_id) + 1}"

    def actions(self) -> list[Action]:
        return [action_from_json(x["action"]) for x in self.log]

    def results(self) -> list[ToolResult | None]:
        """The recorded result of every log entry (None for entries without one: old records, open calls,
        lifecycle actions); see :func:`harnex.harness.result_of_record`."""
        return [result_of_record(x) for x in self.log]

    def history(self) -> list[tuple[Action, ToolResult | None]]:
        """The admitted history with results: (action, result) per log entry."""
        return list(zip(self.actions(), self.results()))

    def open_call(self) -> int | None:
        """Index of the open call (admitted under post rules, result not yet recorded), if any."""
        for k in range(len(self.log) - 1, -1, -1):
            if self.log[k].get("open"):
                return k
        return None

    def to_json(self, g: Graph) -> dict:
        return {"session_id": self.session_id, "spec": self.spec, "status": self.status,
                "marking": g.describe(self.marking), "log": self.log, "denied": self.denied,
                "migrations": self.migrations, "stop_blocks": self.stop_blocks, "violations": self.violations,
                "agents": self.agents,
                **({"last_time": self.last_time, "overdue": self.overdue}
                   if (g.timed or self.last_time is not None) else {}),
                **({"model_errors": self.model_errors} if self.model_errors else {})}

    @staticmethod
    def from_json(d: dict, g: Graph) -> "Session":
        return Session(d["session_id"], g.marking_from_dict(d["marking"]), list(d.get("log", [])),
                       list(d.get("denied", [])), d.get("status", "active"), d.get("spec", ""),
                       list(d.get("migrations", [])), int(d.get("stop_blocks", 0)),
                       list(d.get("violations", [])), {k: list(v) for k, v in d.get("agents", {}).items()},
                       d.get("last_time"), list(d.get("overdue", [])), list(d.get("model_errors", [])))


def _safe_name(sid: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", sid)[:200] or "_"


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(50):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:          # Windows: target briefly open by a reader
                time.sleep(0.005 * (attempt + 1))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class FileLock:
    """Portable inter-process lock via exclusive creation of a lock file."""

    def __init__(self, path: Path, timeout: float = 15.0, stale: float = 30.0) -> None:
        self.path, self.timeout, self.stale = path, timeout, stale

    def __enter__(self) -> "FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > self.stale:
                        os.unlink(self.path)
                        continue
                except OSError:
                    pass
                if time.monotonic() > deadline:
                    raise TimeoutError(f"could not acquire {self.path}")
                time.sleep(0.002)
            except PermissionError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.002)

    def __exit__(self, *exc: object) -> None:
        try:
            os.unlink(self.path)
        except OSError:
            pass


class Enforcer:
    def __init__(self, graph: Graph, mapping: Mapping, harness: Harness | None = None,
                 state_dir: str | Path | None = None, spec_id: str = "",
                 clock: Callable[[], float] | None = None) -> None:
        self.graph, self.mapping, self.harness = graph, mapping, harness
        self.clock: Callable[[], float] = clock or time.time      # injectable (tests: fake clock)
        self.state_dir = Path(state_dir) if state_dir is not None else None
        self.spec_id = spec_id or graph.name
        self._sessions: dict[str, Session] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._global = threading.Lock()

    # --------------------------------------------------------- state handling
    def _lock(self, sid: str) -> threading.Lock:
        with self._global:
            return self._locks.setdefault(sid, threading.Lock())

    def state_path(self, sid: str) -> Path:
        assert self.state_dir is not None
        return self.state_dir / f"{_safe_name(sid)}.json"

    def _load(self, sid: str) -> Session:
        if self.state_dir is not None:
            p = self.state_path(sid)
            if p.exists():
                with open(p, encoding="utf-8") as f:
                    return Session.from_json(json.load(f), self.graph)
            return Session(sid, self.graph.m0, spec=self.spec_id)
        s = self._sessions.get(sid)
        if s is None:
            s = Session(sid, self.graph.m0, spec=self.spec_id)
            self._sessions[sid] = s
        return s

    def _save(self, s: Session) -> None:
        if self.state_dir is not None:
            atomic_write_json(self.state_path(s.session_id), s.to_json(self.graph))
        else:
            self._sessions[s.session_id] = s

    def _critical(self, sid: str, fn):
        with self._lock(sid):
            if self.state_dir is not None:
                with FileLock(self.state_dir / f"{_safe_name(sid)}.lock"):
                    s = self._load(sid)
                    out = fn(s)
                    self._save(s)
                    return out
            s = self._load(sid)
            out = fn(s)
            self._save(s)
            return out

    def session(self, sid: str) -> Session:
        with self._lock(sid):
            return self._load(sid)

    def put_session(self, s: Session) -> None:
        with self._lock(s.session_id):
            self._save(s)

    # ----------------------------------------------------------------- time
    def _enabled(self, m: Marking) -> list[str]:
        """Enabled events shown to the agent (the time step is not an action)."""
        return [e for e in self.graph.enabled_events(m) if e != TICK]

    def _record_missed(self, s: Session, missed: list[str], now: float) -> list[str]:
        new = []
        for e in missed:
            if e not in s.overdue:
                s.overdue.append(e)
                s.violations.append({"kind": "deadline_missed", "event": e, "ts": now})
                new.append(e)
        return new

    def _refresh_overdue(self, s: Session) -> None:
        if s.overdue:
            still = set(self.graph.overdue(s.marking))
            s.overdue = [e for e in s.overdue if e in still]

    def _advance_clock(self, s: Session, now: float) -> list[str]:
        """Let the wall-clock time since ``s.last_time`` pass (timed graphs); returns newly missed deadlines."""
        g = self.graph
        if not g.timed:
            return []
        if s.last_time is None:
            s.last_time = now
            return []
        if g.time_source == "steps":
            return []
        n = math.floor((now - s.last_time) / g.time_unit)
        if n <= 0:
            return []
        s.marking, missed = g.advance(s.marking, n)
        s.last_time += n * g.time_unit                 # keep the fractional remainder
        return self._record_missed(s, missed, now)

    def _after_event(self, s: Session, now: float) -> list[str]:
        """time_source 'steps': one time unit passes after every executed event."""
        g = self.graph
        self._refresh_overdue(s)
        if not g.timed or g.time_source != "steps":
            return []
        s.marking, missed = g.advance(s.marking, 1)
        s.last_time = now
        return self._record_missed(s, missed, now)

    @staticmethod
    def _missed_note(missed: list[str]) -> str:
        return f" [Harnex: deadline missed for {missed}]" if missed else ""

    # ---------------------------------------------------------------- hooks
    def pre_tool_use(self, sid: str, a: Action, agent_type: str | None = None,
                     agent_id: str | None = None, tool_use_id: str | None = None) -> Decision:
        """Check-and-execute.  With ``agent_type`` (and ``agent_id``) the call's principal is resolved to the
        instance principal '<agent_type>#<i>' from the session's agent registry (inside the critical section).
        With post rules, an admitted call is logged as *open* (``"open": true``, plus ``tool_use_id`` if given)
        until :meth:`post_call` records its result."""
        def fn(s: Session) -> Decision:
            b = a
            if agent_type and isinstance(a, Call):
                b = Call(a.tool, a.args, s.instance(agent_type, agent_id))
            return self._pre(s, b, tool_use_id)
        return self._critical(sid, fn)

    def post_tool_use_as(self, sid: str, a: Call, agent_type: str | None = None,
                         agent_id: str | None = None) -> Decision:
        if agent_type:
            a = Call(a.tool, a.args, self._resolve(sid, agent_type, agent_id))
        return self.post_tool_use(sid, a)

    def _resolve(self, sid: str, agent_type: str, agent_id: str | None) -> str:
        return self._critical(sid, lambda s: s.instance(agent_type, agent_id))

    def _open(self, s: Session, a: Action, entry: dict, tool_use_id: str | None, now: float) -> None:
        """Outcomes: mark an admitted call as open; a call admitted while another one is open means that complete
        mediation of results (R22/R24) does not hold (e.g. parallel calls): recorded as a model error."""
        if not self.mapping.post_rules or not isinstance(a, Call):
            return
        k = s.open_call()
        if k is not None:
            s.model_errors.append({"kind": "result_not_mediated", "open_call": s.log[k]["action"],
                                   "action": action_to_json(a), "ts": now})
        entry["open"] = True
        if tool_use_id:
            entry["tool_use_id"] = tool_use_id

    def _pre(self, s: Session, a: Action, tool_use_id: str | None = None) -> Decision:
        g = self.graph
        r = self.mapping.mu(a, self.harness)
        now = self.clock()
        missed = self._advance_clock(s, now)
        note = self._missed_note(missed)
        entry = {"action": action_to_json(a), "event": r.event, "ts": now}
        if r.kind == "end" and self.mapping.post_rules and s.open_call() is not None:
            s.model_errors.append({"kind": "end_with_open_call", "open_call": s.log[s.open_call()]["action"],
                                   "ts": now})
        if r.kind in ("tau", "end"):
            if r.kind == "tau":
                self._open(s, a, entry, tool_use_id, now)
            s.log.append(entry)
            return Decision(True, "pre", None, r.reason + note, self._enabled(s.marking), missed=missed)
        if r.kind == "deny":
            s.denied.append(dict(entry, reason=r.reason))
            return Decision(False, "pre", None, "Harnex: " + r.reason + note, self._enabled(s.marking),
                            g.pending_included(s.marking), missed=missed)
        e = r.event
        assert e is not None
        if e not in g.index:
            reason = f"Harnex: mapping targets unknown event {e!r} (fail-closed)"
            s.denied.append(dict(entry, reason=reason))
            return Decision(False, "pre", e, reason + note, self._enabled(s.marking), missed=missed)
        if g.enabled(s.marking, e):
            s.marking = g.execute(s.marking, e)
            self._open(s, a, entry, tool_use_id, now)
            s.log.append(entry)
            missed = missed + self._after_event(s, now)
            note = self._missed_note(missed)
            return Decision(True, "pre", e, f"event {e!r} enabled ({r.reason})" + note, self._enabled(s.marking),
                            g.pending_included(s.marking), missed=missed)
        b = g.blocking(s.marking, e)
        en = self._enabled(s.marking)
        parts = []
        if b["excluded"]:
            parts.append(f"step '{e}' is currently excluded (not available at this point of the process)")
        for c in b["missing_conditions"]:
            parts.append(f"condition '{c}' not executed (run: {self.tools_text(c)})")
        for m_ in b["blocking_milestones"]:
            parts.append(f"milestone: pending '{m_}' must be done first (run: {self.tools_text(m_)})")
        for dc in b.get("delayed_conditions", []):
            wait = dc["delay"] - dc["elapsed"]
            parts.append(f"condition '{dc['event']}' was executed only {dc['elapsed']} time unit(s) ago; "
                         f"{dc['delay']} required (wait {wait} more unit(s) of {g.time_unit:g} s)")
        tool = getattr(a, "tool", str(a))
        reason = (f"Harnex: {tool} is not enabled: " + "; ".join(parts)
                  + f". Enabled now: {self.enabled_tools_text(en)}."
                  + f" || event detail: {tool} -> {e!r}; excluded={b['excluded']}; "
                    f"missing_conditions={b['missing_conditions']}; blocking_milestones={b['blocking_milestones']}; "
                  + (f"delayed_conditions={b['delayed_conditions']}; " if "delayed_conditions" in b else "")
                  + f"enabled_events={en}" + note)
        s.denied.append(dict(entry, reason=reason))
        return Decision(False, "pre", e, reason, en, g.pending_included(s.marking), b, missed=missed)

    # ------------------------------------------------- tool-level feedback (inverse mu)
    def tools_for_event(self, e: str) -> list[str]:
        """Harness tools whose mapping rules can produce ``e`` (inverse mu over the catalog)."""
        cache = getattr(self, "_inv_cache", None)
        if cache is None:
            cache = {}
            names = list(self.harness.tools) if self.harness is not None else []
            for r in self.mapping.rules:
                if r.event in ("tau", "deny") or r.phase != "pre":
                    continue
                if names:
                    hits = [t for t in names if fnmatch.fnmatchcase(t, r.tool)]
                elif not any(ch in r.tool for ch in "*?["):
                    hits = [r.tool]
                else:
                    hits = []
                lst = cache.setdefault(r.event, [])
                lst.extend(t for t in hits if t not in lst)
            self._inv_cache = cache
        return cache.get(e, [])

    def tools_text(self, e: str) -> str:
        ts = self.tools_for_event(e)
        return " or ".join(ts) if ts else f"[{e}]"

    def enabled_tools_text(self, events: list[str]) -> str:
        out: list[str] = []
        for e in events:
            if self.mapping.post_rules and not self.tools_for_event(e) and self.mapping.is_outcome_event(e):
                continue                          # outcome events are recorded from results, not called
            ts = self.tools_for_event(e) or [f"[{e}]"]
            out.extend(t for t in ts if t not in out)
        return ", ".join(out) if out else "(none)"

    def post_tool_use(self, sid: str, a: Action) -> Decision:
        """Records uncontrollable events mapped by ``phase: post`` rules (never denies)."""
        def fn(s: Session) -> Decision:
            now = self.clock()
            missed = self._advance_clock(s, now)
            r = self.mapping.mu(a, self.harness, phase="post")
            if r.kind != "event" or r.event is None:
                return Decision(True, "post", missed=missed)
            g = self.graph
            if r.event in g.index and g.enabled(s.marking, r.event):
                s.marking = g.execute(s.marking, r.event)
                s.log.append({"action": action_to_json(a), "event": r.event, "ts": now, "phase": "post"})
                missed = missed + self._after_event(s, now)
                return Decision(True, "post", r.event, "uncontrollable event recorded", missed=missed)
            s.violations.append({"action": action_to_json(a), "event": r.event, "ts": now})
            return Decision(True, "post", r.event, "uncontrollable event not enabled (recorded as violation)",
                            missed=missed)
        return self._critical(sid, fn)

    # ---------------------------------------------------------- tool outcomes (post-call hook)
    @staticmethod
    def _match_entry(s: Session, a: Call, tool_use_id: str | None) -> int | None:
        """The open log entry answered by this result: by ``tool_use_id`` if given and recorded, else the latest
        open entry with the same action."""
        aj = action_to_json(a)
        if tool_use_id:
            for k in range(len(s.log) - 1, -1, -1):
                if s.log[k].get("open") and s.log[k].get("tool_use_id") == tool_use_id:
                    return k
        for k in range(len(s.log) - 1, -1, -1):
            if s.log[k].get("open") and s.log[k]["action"] == aj:
                return k
        return None

    def close_without_result(self, sid: str) -> None:
        """Close the open call without a result (a replayed record of the old format that carries none): no
        outcome step, no model error."""
        def fn(s: Session) -> None:
            k = s.open_call()
            if k is not None:
                s.log[k].pop("open", None)
        self._critical(sid, fn)

    def post_call(self, sid: str, call: Call, result: Any, agent_type: str | None = None,
                  agent_id: str | None = None, tool_use_id: str | None = None) -> Decision:
        """Post-call hook with the call's result (FORMAL-STATEMENTS R22).  Applies the time steps due now,
        records the result on the call's log entry (``result``, ``error``, ``result_ts``, ``outcome_event``) and
        lets o = mu_post(a, r): tau -> marking unchanged; o enabled -> executed; otherwise the effect of o is
        applied nevertheless (exec!) and a *model error* is recorded (``model_errors``, ``Decision.model_error``),
        never an agent violation.  Never denies.  Outcome events add no time step (``time_source: steps``).
        Without post rules this is the legacy :meth:`post_tool_use` (uncontrollable ``phase: post`` rules)."""
        if not self.mapping.post_rules:
            return self.post_tool_use_as(sid, call, agent_type, agent_id)
        res = as_result(result) or ToolResult(None)

        def fn(s: Session) -> Decision:
            g = self.graph
            b = call
            if agent_type:
                b = Call(call.tool, call.args, s.instance(agent_type, agent_id))
            now = self.clock()
            missed = self._advance_clock(s, now)
            note = self._missed_note(missed)
            self._refresh_overdue(s)
            k = self._match_entry(s, b, tool_use_id)
            r = self.mapping.post_mu(b, res, self.harness)
            o = r.event if r.kind == "event" else None
            if k is None:
                s.model_errors.append({"kind": "result_without_open_call", "action": action_to_json(b),
                                       "event": o, "ts": now})
                return Decision(True, "post", o, "Harnex model error: result of a call that is not open "
                                "(not admitted, or already answered); not recorded" + note, missed=missed,
                                model_error=True)
            entry = s.log[k]
            entry.pop("open", None)
            entry.update(res.to_json())
            entry["result_ts"] = now
            entry["outcome_event"] = o
            if o is None:
                return Decision(True, "post", None, f"no outcome event ({r.reason})" + note,
                                self._enabled(s.marking), g.pending_included(s.marking), missed=missed)
            if o not in g.index:
                s.model_errors.append({"kind": "unknown_outcome_event", "action": action_to_json(b), "event": o,
                                       "ts": now})
                return Decision(True, "post", o, f"Harnex model error: outcome event {o!r} is not an event of "
                                f"the spec" + note, self._enabled(s.marking), missed=missed, model_error=True)
            if g.enabled(s.marking, o):
                s.marking = g.execute(s.marking, o)
                return Decision(True, "post", o, f"outcome event {o!r} recorded ({r.reason})" + note,
                                self._enabled(s.marking), g.pending_included(s.marking), missed=missed)
            blk = g.blocking(s.marking, o)
            s.marking = g.execute_idx(s.marking, g.index[o])          # exec!: the effect is applied anyway
            s.model_errors.append({"kind": "outcome_not_enabled", "action": action_to_json(b), "event": o,
                                   "blocking": blk, "ts": now})
            return Decision(True, "post", o, f"Harnex model error: outcome event {o!r} was not enabled "
                            f"(excluded={blk['excluded']}, missing_conditions={blk['missing_conditions']}, "
                            f"blocking_milestones={blk['blocking_milestones']}); its effect was applied" + note,
                            self._enabled(s.marking), g.pending_included(s.marking), blk, missed=missed,
                            model_error=True)
        return self._critical(sid, fn)

    def stop(self, sid: str) -> Decision:
        def fn(s: Session) -> Decision:
            g = self.graph
            if self.mapping.post_rules and s.open_call() is not None:
                s.model_errors.append({"kind": "end_with_open_call", "open_call": s.log[s.open_call()]["action"],
                                       "ts": self.clock()})
            missed = self._advance_clock(s, self.clock())
            note = self._missed_note(missed)
            pend = g.pending_included(s.marking)
            if not pend:
                s.status = "ended"
                return Decision(True, "stop", reason="accepting marking" + note, enabled=self._enabled(s.marking),
                                missed=missed)
            s.stop_blocks += 1
            en = self._enabled(s.marking)
            todo = "; ".join(f"'{p}' (run: {self.tools_text(p)})" for p in pend)
            over = g.overdue(s.marking)
            return Decision(False, "stop", reason=(f"Harnex: the process is not finished; pending obligations "
                                                   f"must be completed before stopping: {todo}. Enabled now: "
                                                   f"{self.enabled_tools_text(en)}. || event detail: pending={pend}; "
                                                   f"enabled_events={en}"
                                                   + (f"; overdue={over}" if over else "") + note),
                            enabled=en, pending=pend, missed=missed)
        return self._critical(sid, fn)

    @staticmethod
    def role_matches(role: str, principal: str) -> bool:
        """A role without '#' ('reviewer') covers every instance of that type; 'reviewer#2' or a glob
        ('reviewer#*') is matched against the instance principal."""
        return principal_matches(principal, role)

    def subagent_stop(self, sid: str, agent: str, agent_id: str | None = None) -> Decision:
        def fn(s: Session) -> Decision:
            g = self.graph
            missed = self._advance_clock(s, self.clock())
            note = self._missed_note(missed)
            principal = s.instance(agent, agent_id)
            pend = [e for e in g.pending_included(s.marking)
                    if any(self.role_matches(r, principal) for r in g.roles.get(e, []))]
            if not pend:
                return Decision(True, "subagent_stop", reason=f"sub-agent {principal!r} has no pending obligations"
                                + note, missed=missed)
            en = self._enabled(s.marking)
            todo = "; ".join(f"'{p}' (run: {self.tools_text(p)})" for p in pend)
            return Decision(False, "subagent_stop", reason=(f"Harnex: sub-agent {principal!r} still has pending "
                                                            f"obligations: {todo}. Enabled now: "
                                                            f"{self.enabled_tools_text(en)}. || event detail: "
                                                            f"pending={pend}; enabled_events={en}" + note),
                            enabled=en, pending=pend, missed=missed)
        return self._critical(sid, fn)

    def subagent_start(self, sid: str, agent: str, principal: str = "main", agent_id: str | None = None) -> Decision:
        """Lifecycle spawn: registers the instance and executes a mapped ``spawn:<agent>#<i>`` event when
        enabled (Claude Code cannot block SubagentStart; a denial is recorded)."""
        def fn(s: Session) -> Decision:
            return self._pre(s, Spawn(s.instance(agent, agent_id), principal))
        return self._critical(sid, fn)


# =================================================================== migration
@dataclass
class MigrationResult:
    strategy: str
    status: str                      # migrated | non_migratable | refused_liveness
    marking: Marking | None
    reason: str = ""
    live: bool | None = None
    translated: list[dict] = field(default_factory=list)
    abstract_old: list[str] = field(default_factory=list)
    abstract_new: list[str] = field(default_factory=list)
    session: Session | None = None
    skipped: list[str] = field(default_factory=list)          # S3: events of u skipped because not enabled
    replayable: bool | None = None                            # u = alpha_mu'(rho(w)) in R(G')?
    obligations_lost: list[str] | None = None                 # pending in delta(M0',u) but not in the result
    spurious_blocks: list[str] | None = None                  # enabled in delta(M0',u) but not in the result
    # timed G' only (omitted from to_json otherwise):
    timed_word: list[str] | None = None                       # u with the inserted ticks (what was replayed)
    ticks: list[int] | None = None                            # ticks inserted before each event of u, + trailing
    missed: list[str] | None = None                           # S3: deadlines missed while advancing time
    time_warnings: list[str] | None = None                    # e.g. log entries without timestamps

    def to_json(self, g_new: Graph | None = None) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k not in ("session", "marking")
             and not (k in _TIMED_RESULT_KEYS and v is None)}
        if self.marking is not None and g_new is not None:
            d["marking"] = g_new.describe(self.marking)
        return d


_TIMED_RESULT_KEYS = ("timed_word", "ticks", "missed", "time_warnings")


def _ticks_of(word: list[str]) -> list[int]:
    """Ticks before each event of a timed word, then the trailing ones."""
    out, n = [], 0
    for x in word:
        if x == TICK:
            n += 1
        else:
            out.append(n)
            n = 0
    return out + [n]


def timed_history(session: Session, tr, ar, g2: Graph,
                  result_src: list | None = None) -> tuple[list[str], list[int], float | None, list[str]]:
    """Insert time steps into u = alpha_mu'(rho(w)) for a timed G'.

    ``time_source: "timestamps"``: the time of an event of u is the "ts" of the (last) source log entry its
    translated action came from; with t0 = ts of the first log entry, floor((ts_i - t0)/unit) -
    floor((ts_{i-1} - t0)/unit) ticks precede event i, and trailing ticks account for the time up to the last
    log entry.  ``"steps"``: one tick after each event.  Returns (timed word, ticks per gap (len(u)+1),
    last_time for the migrated session, warnings).

    Outcome events (``ar.outcome``): with timestamps, an outcome event takes the time of the result it was
    computed from (``result_ts`` of the source entry named by ``result_src``, else that entry's ``ts``); with
    ``steps``, outcome events add no time step (R22: one unit per executed *call* event)."""
    u = ar.events
    outc = list(ar.outcome) if len(ar.outcome) == len(u) else [False] * len(u)
    warnings: list[str] = []
    if g2.time_source == "steps":
        word: list[str] = []
        for e, o in zip(u, outc):
            word += [e] if o else [e, TICK]
        return word, _ticks_of(word), None, warnings
    src_of: list[int] = []                       # translated action index -> source log index
    for sg in tr.segments:
        src_of.extend([max(sg.start, sg.end - 1)] * len(sg.new))
    log = session.log
    ts_all = [x.get("ts") for x in log]
    known = [t for t in ts_all if isinstance(t, (int, float))]
    if not known:
        warnings.append("log has no timestamps: no time steps inserted (use time_source 'steps')")
        return list(u), [0] * (len(u) + 1), None, warnings
    t0 = known[0]
    unit = g2.time_unit

    def slot(t: float) -> int:
        return math.floor((t - t0) / unit)

    word, ticks = [], []
    prev = 0
    last_ts = t0
    for k, e in enumerate(u):
        src = src_of[ar.positions[k]] if ar.positions[k] < len(src_of) else len(log) - 1
        t = ts_all[src] if 0 <= src < len(ts_all) else None
        if outc[k] and result_src is not None and ar.positions[k] < len(result_src) \
                and result_src[ar.positions[k]] is not None:
            rs = result_src[ar.positions[k]]
            t = log[rs].get("result_ts", log[rs].get("ts")) if 0 <= rs < len(log) else t
        if not isinstance(t, (int, float)):
            warnings.append(f"event #{k} ({e}) has no timestamp: no time steps before it")
            t = last_ts
        t = max(t, last_ts)                      # timestamps are monotone in a log; guard anyway
        cur = slot(t)
        ticks.append(cur - prev)
        word += [TICK] * (cur - prev) + [e]
        prev, last_ts = cur, t
    rts = [x["result_ts"] for x in log if isinstance(x.get("result_ts"), (int, float))]
    end = slot(max([known[-1], last_ts] + rts))
    ticks.append(end - prev)
    word += [TICK] * (end - prev)
    return word, ticks, t0 + end * unit, warnings


def migrate(session: Session, old_graph: Graph, old_mapping: Mapping, old_harness: Harness | None,
            new_graph: Graph, new_mapping: Mapping, new_harness: Harness | None,
            rho, eta: dict[str, str | None] | None = None, strategy: str = S2) -> MigrationResult:
    """Migrate an in-flight session of (H, G, mu) to (H', G', mu').

    S0 reset; S1 copy-by-name; S2 checked replay (replayability + liveness, ours);
    S3 unchecked history replay (skip events of u that are not enabled, no checks).
    For every strategy the result reports, relative to the reference marking delta(M0', u) when u is
    replayable: ``obligations_lost`` (included pending events of the reference that are not included-pending
    in the migrated marking) and ``spurious_blocks`` (events enabled in the reference but not in the migrated
    marking)."""
    from .refine import normalize_eta, project
    w = session.actions()
    res_old = session.results()            # outcomes (R27): the recorded result of every call (None if none)
    alpha_old = old_mapping.alpha(w, old_harness, res_old).events
    tr, rsrc = rho.translate_results(w, [k if res_old[k] is not None else None for k in range(len(w))],
                                     new_harness)
    res_new = [res_old[i] if i is not None else None for i in rsrc]
    trans_json = [action_to_json(a) for a in tr.actions]
    g2 = new_graph
    ar = new_mapping.alpha(tr.actions, new_harness, res_new)
    u = ar.events
    timed = g2.timed
    uw, ticks, last_time, twarn = (timed_history(session, tr, ar, g2, rsrc) if timed else (u, None, None, None))
    ref = g2.replay(uw) if tr.ok and ar.ok else None
    replayable = bool(ref is not None and ref.ok)
    open_k = session.open_call() if (old_mapping.post_rules or new_mapping.post_rules) else None

    def failed_kind(ix: int | None) -> str:
        if ix is None:
            return ""
        j = sum(1 for x in uw[:ix] if x != TICK) if timed else ix
        return " (outcome event)" if uw[ix] != TICK and j < len(ar.outcome) and ar.outcome[j] else ""

    def finish(res: MigrationResult) -> MigrationResult:
        res.replayable = replayable
        if timed:
            res.timed_word, res.ticks, res.time_warnings = list(uw), ticks, twarn
        if replayable and res.marking is not None:
            assert ref is not None
            rm, mm = ref.marking, res.marking
            res.obligations_lost = g2.names((rm.re & rm.inc) & ~(mm.re & mm.inc))
            res.spurious_blocks = g2.names(g2.enabled_mask(rm) & ~g2.enabled_mask(mm))
        return res

    new_log: list[dict] = []
    skipped: list[str] = []
    missed: list[str] = []
    if strategy == S0:
        m2: Marking | None = g2.m0
        status, reason = "migrated", "reset to initial marking"
    elif strategy == S1:
        old = old_graph.describe(session.marking)
        inc0 = set(g2.describe(g2.m0)["included"])
        inc_old = set(old["included"])
        included = [e for e in g2.events if (e in inc_old if e in old_graph.index else e in inc0)]
        # timed G': elapsed / deadline values copied by event name (defaults: elapsed 0, no deadline)
        m2 = g2.marking([e for e in old["executed"] if e in g2.index],
                        [e for e in old["pending"] if e in g2.index], included,
                        {e: v for e, v in old.get("elapsed", {}).items() if e in g2.index},
                        {e: v for e, v in old.get("deadlines", {}).items() if e in g2.index})
        status, reason = "migrated", "copied marking by event name"
    elif strategy == S3:
        m2 = g2.m0
        for e in uw:
            if e == TICK:                         # time cannot be refused: advance, record missed deadlines
                m2, mi = g2.advance(m2, 1)
                missed += [x for x in mi if x not in missed]
            elif e in g2.index and g2.enabled(m2, e):
                m2 = g2.execute(m2, e)
            else:
                skipped.append(e)
        status = "migrated"
        reason = "unchecked history replay" + (f" (skipped {skipped})" if skipped else "")
        if missed:
            reason += f" (deadlines missed: {missed})"
    elif strategy == S2:
        if open_k is not None:
            return finish(MigrationResult(S2, "non_migratable", None,
                                          f"log ends in an open call (entry #{open_k}, result not yet recorded): a "
                                          f"log with an open call does not group; migrate after its result",
                                          None, trans_json, alpha_old))
        if not tr.ok:
            return finish(MigrationResult(S2, "non_migratable", None, "; ".join(tr.issues), None, trans_json,
                                          alpha_old))
        if not ar.ok:
            return finish(MigrationResult(S2, "non_migratable", None,
                                          f"translated actions {ar.denied} unmapped under mu'", None, trans_json,
                                          alpha_old))
        assert ref is not None
        if not ref.ok:
            return finish(MigrationResult(S2, "non_migratable", None,
                                          f"u = alpha_mu'(rho(w)) not a run of G': step {ref.failed_at}"
                                          + (" of the timed history" if timed else "") + f": {ref.reason}"
                                          + failed_kind(ref.failed_at),
                                          None, trans_json, alpha_old, u))
        m2 = ref.marking
        status, reason = "migrated", "replayed translated trace"
        outc = ar.outcome if len(ar.outcome) == len(ar.events) else [False] * len(ar.events)
        evmap = {p: e for p, e, o in zip(ar.positions, ar.events, outc) if not o}
        outmap = {p: e for p, e, o in zip(ar.positions, ar.events, outc) if o}
        new_log = [{"action": action_to_json(a), "event": evmap.get(k), "ts": time.time(), "migrated": True}
                   for k, a in enumerate(tr.actions)]
        for k, x in enumerate(new_log):           # results carried by the translated calls (R25 carriers)
            if res_new[k] is not None:
                x.update(res_new[k].to_json())
                x["outcome_event"] = outmap.get(k)
                rt = session.log[rsrc[k]].get("result_ts")
                if isinstance(rt, (int, float)):
                    x["result_ts"] = rt
        if timed:                                 # keep the recorded timestamps (needed by later migrations)
            src_of = [max(sg.start, sg.end - 1) for sg in tr.segments for _ in sg.new]
            for k, x in enumerate(new_log):
                t = session.log[src_of[k]].get("ts") if k < len(src_of) and src_of[k] < len(session.log) else None
                if isinstance(t, (int, float)):
                    x["ts"] = t
        if eta is not None:
            eta_n = normalize_eta(g2, old_graph, eta)
            if project(u, eta_n) != alpha_old:
                reason += f" (warning: eta(u) = {project(u, eta_n)} differs from alpha_mu(w) = {alpha_old})"
    else:
        raise ValueError(f"unknown strategy {strategy!r}")
    assert m2 is not None
    live = accepting_reachable(g2, m2)
    if strategy == S2 and not live:
        return finish(MigrationResult(S2, "refused_liveness", m2, "no accepting marking reachable after migration",
                                      live, trans_json, alpha_old, u))
    new_s = Session(session.session_id, m2, new_log, [], session.status, new_graph.name,
                    session.migrations + [{"strategy": strategy, "ts": time.time(), "from": session.spec,
                                           "to": new_graph.name, "old_log": session.log}],
                    0, list(session.violations), model_errors=list(session.model_errors))
    if timed:
        now = time.time()
        # time already accounted for by the replay; the enforcer advances from here at the next hook
        if strategy in (S2, S3) and last_time is not None:
            new_s.last_time = last_time
        elif strategy == S0 or session.last_time is None:
            new_s.last_time = now
        else:
            new_s.last_time = session.last_time
        new_s.overdue = [e for e in missed if e in g2.overdue(m2)]
        new_s.violations += [{"kind": "deadline_missed", "event": e, "ts": now, "migration": strategy}
                             for e in missed]
    res = MigrationResult(strategy, status, m2, reason, live, trans_json, alpha_old, u, new_s, skipped)
    if timed and strategy == S3:
        res.missed = missed
    return finish(res)


def migrate_bundle(session: Session, old, new, upgrade, strategy: str = S2) -> MigrationResult:
    """Convenience wrapper over :func:`migrate` for :class:`harnex.upgrade.Bundle` / ``Upgrade``."""
    return migrate(session, old.graph, old.mapping, old.harness, new.graph, new.mapping, new.harness,
                   upgrade.rho, upgrade.eta, strategy)
