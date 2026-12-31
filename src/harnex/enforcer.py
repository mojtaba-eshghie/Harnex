"""The enforcer of a harness governed by a DCR specification (H, G, mu) and in-flight session migration.

* PreToolUse(a): mu(a) = tau -> allow; else e = mu(a): enabled -> allow + execute; else deny with the
  blocking relation and the enabled set.  Unmapped effectful actions are denied (fail-closed).
* Stop: allow iff accepting(M).  SubagentStop(a): allow iff no included pending event has role a.
* Check-and-execute is a critical section: a per-session threading lock, plus (when a state
  directory is used) a per-session lock file so concurrent hook *processes* are serialised too.
* Session state (marking + concrete log) is persisted as JSON, one file per session id, written
  atomically (temp file + os.replace).

Migration strategies: S0 reset, S1 copy-by-name, S2 replay via rho and mu' (ours).

Time (one convention for the live monitor and for every replay of a log):

* The *time origin* of a session (``Session.time_origin``) is the clock value of its first hook, whatever that
  hook is (an admitted call, a denied call, a result, a stop request).  It never changes, also not at a migration.
* The *observation time* (``Session.observed``) is the largest clock value seen at a hook so far.  A hook whose
  clock reads less than that is treated as happening at the observation time (the monitor's time is monotone).
* The *slot* of a time point t is ``slot_of(t, origin, unit) = floor((t - origin) / unit)``
  (:func:`harnex.dcr.slot_of`), computed from the origin every time, so fractional time is never rounded away.
  ``Session.ticks`` is the number of time steps applied to the marking, which is the slot of the observation time.
  ``last_time = origin + ticks * unit`` is derived and kept for readers of the earlier format.
* At every hook the monitor first lets ``slot(now) - ticks`` time steps pass with :meth:`Graph.advance` (time
  cannot be refused at run time; a missed deadline is recorded in ``violations`` with kind ``deadline_missed``
  and on the decision) and then decides.  A log entry's ``ts`` is this ``now``; ``result_ts`` is the ``now`` of the
  post-call hook that recorded the result.  ``seq`` / ``result_seq`` number the decisions of a session in order.
* With ``time_source: "steps"`` the clock is not used: one time step passes after every executed call event.
* The *timed abstraction* of a log relative to an observation time t (:func:`log_history`, :func:`timed_word`)
  puts every event into its slot and ends with the time steps up to slot(t).  The invariant, checked by the tests:
  after every hook the stored marking equals ``Graph.forced_replay`` of the timed abstraction at that hook's time.

Migration (:func:`migrate`) takes the observation time of the migration, keeps the origin and the grid, and replays
up to that time.  See :class:`MigrationResult` for the outcome codes of checked replay.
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

from .dcr import TICK, DCRError, Graph, Marking, accepting_reachable, slot_of
from .harness import (Action, Call, Harness, Spawn, StopAgent, ToolResult, action_from_json, action_to_json,
                      agent_type_of, as_result, principal_matches, result_of_record)
from .mapping import Mapping

S0, S1, S2, S3 = "S0", "S1", "S2", "S3"


def _num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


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
    time_origin: float | None = None                       # clock value of the session's first hook (never changes)
    observed: float | None = None                          # observation time: largest clock value seen at a hook
    ticks: int = 0                                         # time steps applied to the marking so far
    seq: int = 0                                           # number of recorded decisions (next "seq" of an entry)

    def copy(self) -> "Session":
        """An independent copy (log entries and records are copied one level deep)."""
        return Session(self.session_id, self.marking, [dict(x) for x in self.log], [dict(x) for x in self.denied],
                       self.status, self.spec, [dict(x) for x in self.migrations], self.stop_blocks,
                       [dict(x) for x in self.violations], {k: list(v) for k, v in self.agents.items()},
                       self.last_time, list(self.overdue), [dict(x) for x in self.model_errors],
                       self.time_origin, self.observed, self.ticks, self.seq)

    def recorded_times(self) -> list[float]:
        """Every time recorded in the session: ``ts`` / ``result_ts`` of log entries and ``ts`` of denied calls."""
        out = [x.get(k) for x in self.log for k in ("ts", "result_ts")] + [x.get("ts") for x in self.denied]
        return [t for t in out if _num(t)]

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
        """Index of the latest open call, if any.  A tool call is open from its admission until the monitor learns
        that it has been answered (see :meth:`Enforcer._open`)."""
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
                **({"time_origin": self.time_origin, "observed": self.observed, "ticks": self.ticks,
                    "seq": self.seq} if self.time_origin is not None else {}),
                **({"model_errors": self.model_errors} if self.model_errors else {})}

    @staticmethod
    def from_json(d: dict, g: Graph) -> "Session":
        return Session(d["session_id"], g.marking_from_dict(d["marking"]), list(d.get("log", [])),
                       list(d.get("denied", [])), d.get("status", "active"), d.get("spec", ""),
                       list(d.get("migrations", [])), int(d.get("stop_blocks", 0)),
                       list(d.get("violations", [])), {k: list(v) for k, v in d.get("agents", {}).items()},
                       d.get("last_time"), list(d.get("overdue", [])), list(d.get("model_errors", [])),
                       d.get("time_origin"), d.get("observed"), int(d.get("ticks", 0) or 0),
                       int(d.get("seq", 0) or 0))


def time_state(s: Session, g: Graph) -> tuple[float | None, float | None, int]:
    """(time origin, observation time, time steps applied) of a session under graph ``g``.

    Sessions written by this version carry the three values.  For a session without ``time_origin`` (written by an
    earlier version, or built by hand) the documented defaults are:

    * timed graph with timestamps and a stored ``last_time``: the origin is the latest point of the grid through
      ``last_time`` that is not after the earliest recorded time (so the grid keeps its phase), the number of
      applied steps is the distance from that origin to ``last_time``, and the observation time is the latest
      recorded time or ``last_time`` if that is later;
    * otherwise, with recorded times: the origin is the earliest and the observation time the latest recorded time
      (the state as of the last record);
    * with ``last_time`` only: origin = observation time = ``last_time``;
    * with no time at all: (None, None, 0), and the first hook sets the origin."""
    if s.time_origin is not None:
        return s.time_origin, (s.observed if s.observed is not None else s.time_origin), s.ticks
    rec = s.recorded_times()
    stamps = g.timed and g.time_source != "steps"
    steps = sum(1 for x in s.log if x.get("event")) if (g.timed and not stamps) else 0
    lt = s.last_time if _num(s.last_time) else None
    if lt is not None and stamps:
        k = max(0, math.ceil((lt - min(rec)) / g.time_unit - 1e-9)) if rec else 0
        return lt - k * g.time_unit, max(rec + [lt]), k
    if rec:
        origin, obs = min(rec), max(rec + ([lt] if lt is not None else []))
        return origin, obs, (slot_of(obs, origin, g.time_unit) if stamps else steps)
    if lt is not None:
        return lt, lt, steps
    return None, None, steps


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

    def _observe(self, s: Session) -> float:
        """The observation time of the hook being handled: the clock, but never earlier than the session's
        observation time so far.  Sets the time origin at the first hook and fills the time fields of a session
        stored before they existed (:func:`time_state`)."""
        if s.time_origin is None:
            s.time_origin, s.observed, s.ticks = time_state(s, self.graph)
        now = self.clock()
        if s.observed is not None and now < s.observed:
            now = s.observed
        if s.time_origin is None:
            s.time_origin = now
        s.observed = now
        return now

    def _advance_clock(self, s: Session, now: float) -> list[str]:
        """Let the time up to ``now`` (the hook's observation time, from :meth:`_observe`) pass on a timed graph:
        slot(now) - ticks time steps.  Returns the newly missed deadlines."""
        g = self.graph
        if not g.timed:
            return []
        if g.time_source == "steps":
            if s.last_time is None:
                s.last_time = now
            return []
        assert s.time_origin is not None
        target = slot_of(now, s.time_origin, g.time_unit)
        missed: list[str] = []
        if target > s.ticks:
            s.marking, missed = g.advance(s.marking, target - s.ticks)
            s.ticks = target
        s.last_time = s.time_origin + s.ticks * g.time_unit      # derived; the fractional remainder is kept
        return self._record_missed(s, missed, now)

    @staticmethod
    def _log(s: Session, entry: dict) -> None:
        entry["seq"] = s.seq
        s.seq += 1
        s.log.append(entry)

    @staticmethod
    def _deny(s: Session, entry: dict) -> None:
        entry["seq"] = s.seq
        s.seq += 1
        s.denied.append(entry)

    def _after_event(self, s: Session, now: float) -> list[str]:
        """time_source 'steps': one time unit passes after every executed event."""
        g = self.graph
        self._refresh_overdue(s)
        if not g.timed or g.time_source != "steps":
            return []
        s.marking, missed = g.advance(s.marking, 1)
        s.ticks += 1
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
                         agent_id: str | None = None, tool_use_id: str | None = None) -> Decision:
        if agent_type:
            a = Call(a.tool, a.args, self._resolve(sid, agent_type, agent_id))
        return self.post_tool_use(sid, a, tool_use_id)

    def _resolve(self, sid: str, agent_type: str, agent_id: str | None) -> str:
        return self._critical(sid, lambda s: s.instance(agent_type, agent_id))

    def _open(self, s: Session, a: Action, entry: dict, tool_use_id: str | None, now: float) -> None:
        """Mark an admitted tool call as open.  It stays open until the monitor learns that it has been answered:

        * the post-call hook of the call arrives (:meth:`post_call`; with post rules the result is recorded, without
          them only the mark is removed, because the interpretation does not read results);
        * only for an interpretation WITHOUT post rules: a later pre-call hook of the same principal or a stop
          request of the session arrives (:meth:`_answered`): an agent makes its next move only after its previous
          call has returned.  Nothing is recorded for the result;
        * :meth:`close_without_result` is called (replays of records without a result).

        With post rules a call admitted while another one is open means that complete mediation of results
        (R22/R24) does not hold (e.g. parallel calls): recorded as a model error, and the earlier call stays open.
        Checked replay does not migrate a session with an open call when the old or the new interpretation reads
        results (:func:`migrate`, check (a))."""
        if not isinstance(a, Call):
            return
        if self.mapping.post_rules:
            k = s.open_call()
            if k is not None:
                s.model_errors.append({"kind": "result_not_mediated", "open_call": s.log[k]["action"],
                                       "action": action_to_json(a), "ts": now})
        entry["open"] = True
        if tool_use_id:
            entry["tool_use_id"] = tool_use_id

    def _answered(self, s: Session, principal: str | None) -> None:
        """Interpretation without post rules: a hook of ``principal`` (None: a stop request, every principal) shows
        that the earlier calls of that principal have returned, so their open marks are removed.

        Every open call of the principal is closed, wherever it lies in the log.  The scan does not stop at the
        latest entry of the principal: a spawn entry carries the principal of the spawning agent, and an end or
        stop entry has no principal and reads as ``main``, so such an entry can lie between the hook and the call
        it answers (main calls ``Task``, the SubagentStart hook logs the spawn, main calls again).  Only the
        principal's own calls are closed.  A call of main that started a sub-agent stays open while the sub-agent
        makes its calls, and the calls of a sub-agent are closed by that sub-agent's next call or by a stop
        request, never by a hook of another calling agent."""
        if self.mapping.post_rules:
            return
        for x in s.log:
            if x.get("open") and (principal is None
                                  or (x.get("action") or {}).get("principal", "main") == principal):
                x.pop("open", None)

    def _pre(self, s: Session, a: Action, tool_use_id: str | None = None) -> Decision:
        g = self.graph
        r = self.mapping.mu(a, self.harness)
        now = self._observe(s)
        missed = self._advance_clock(s, now)
        note = self._missed_note(missed)
        entry = {"action": action_to_json(a), "event": r.event, "ts": now}
        if isinstance(a, Call):
            self._answered(s, entry["action"].get("principal", "main"))
        if r.kind == "end" and self.mapping.post_rules and s.open_call() is not None:
            s.model_errors.append({"kind": "end_with_open_call", "open_call": s.log[s.open_call()]["action"],
                                   "ts": now})
        if r.kind in ("tau", "end"):
            if r.kind == "tau":
                self._open(s, a, entry, tool_use_id, now)
            self._log(s, entry)
            return Decision(True, "pre", None, r.reason + note, self._enabled(s.marking), missed=missed)
        if r.kind == "deny":
            self._deny(s, dict(entry, reason=r.reason))
            return Decision(False, "pre", None, "Harnex: " + r.reason + note, self._enabled(s.marking),
                            g.pending_included(s.marking), missed=missed)
        e = r.event
        assert e is not None
        if e not in g.index:
            reason = f"Harnex: mapping targets unknown event {e!r} (fail-closed)"
            self._deny(s, dict(entry, reason=reason))
            return Decision(False, "pre", e, reason + note, self._enabled(s.marking), missed=missed)
        if g.enabled(s.marking, e):
            s.marking = g.execute(s.marking, e)
            self._open(s, a, entry, tool_use_id, now)
            self._log(s, entry)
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
        self._deny(s, dict(entry, reason=reason))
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

    def post_tool_use(self, sid: str, a: Action, tool_use_id: str | None = None) -> Decision:
        """Post-call hook of an interpretation without post rules: the call is marked answered (its open mark is
        removed; no result is recorded) and uncontrollable events mapped by legacy ``phase: post`` rules are
        recorded (never denies)."""
        def fn(s: Session) -> Decision:
            now = self._observe(s)
            missed = self._advance_clock(s, now)
            if isinstance(a, Call):
                k = self._match_entry(s, a, tool_use_id)
                if k is not None:
                    s.log[k].pop("open", None)
            r = self.mapping.mu(a, self.harness, phase="post")
            if r.kind != "event" or r.event is None:
                return Decision(True, "post", missed=missed)
            g = self.graph
            if r.event in g.index and g.enabled(s.marking, r.event):
                s.marking = g.execute(s.marking, r.event)
                self._log(s, {"action": action_to_json(a), "event": r.event, "ts": now, "phase": "post"})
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
        """Close the open call without a result (a replayed record that carries none, or a call of an interpretation
        without post rules that is known to have returned): no outcome step, no model error."""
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
            return self.post_tool_use_as(sid, call, agent_type, agent_id, tool_use_id)
        res = as_result(result) or ToolResult(None)

        def fn(s: Session) -> Decision:
            g = self.graph
            b = call
            if agent_type:
                b = Call(call.tool, call.args, s.instance(agent_type, agent_id))
            now = self._observe(s)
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
            entry["result_seq"] = s.seq
            s.seq += 1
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
                self._refresh_overdue(s)
                return Decision(True, "post", o, f"outcome event {o!r} recorded ({r.reason})" + note,
                                self._enabled(s.marking), g.pending_included(s.marking), missed=missed)
            blk = g.blocking(s.marking, o)
            s.marking = g.execute_idx(s.marking, g.index[o])          # exec!: the effect is applied anyway
            self._refresh_overdue(s)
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
            now = self._observe(s)
            if self.mapping.post_rules and s.open_call() is not None:
                s.model_errors.append({"kind": "end_with_open_call", "open_call": s.log[s.open_call()]["action"],
                                       "ts": now})
            self._answered(s, None)
            missed = self._advance_clock(s, now)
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
            missed = self._advance_clock(s, self._observe(s))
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


# =================================================================== histories and their timed abstraction
@dataclass
class HistoryItem:
    """One abstract event of a history: the event, the time it was decided at (None if not recorded), whether it
    is an outcome event, and the index of the log entry (or translated call) it comes from."""
    event: str
    time: float | None
    outcome: bool
    entry: int


@dataclass
class LogHistory:
    items: list[HistoryItem]          # the abstract events in decision order
    denied: list[int]                 # log entries the interpretation does not admit (an admitted log has none)
    legacy: list[int]                 # entries recorded by a legacy "phase: post" rule
    interleaved: bool                 # a result was recorded after a later call was admitted


def log_history(log: list[dict], mapping: Mapping, harness: Harness | None) -> LogHistory:
    """The abstraction alpha_mu of a session log, in the order the monitor decided.

    Every log entry gives a call step (time ``ts``) and, if a result is recorded on it, a result step (time
    ``result_ts``, else ``ts``).  The steps are ordered by ``seq`` / ``result_seq`` when every step has one, else
    in log order with each result directly after its call (the order of a log with complete mediation).  A call
    step contributes mu(a), a result step mu_post(a, r); tau contributes nothing.  The events are recomputed from
    the recorded calls and results; the ``event`` fields of the log are not trusted."""
    steps: list[tuple[Any, int, str]] = []
    for k, x in enumerate(log):
        steps.append((x.get("seq"), k, "call"))
        if result_of_record(x) is not None:
            steps.append((x.get("result_seq"), k, "result"))
    interleaved = False
    if steps and all(_num(q) for q, _, _ in steps):
        ordered = sorted(steps, key=lambda z: z[0])
        interleaved = ordered != steps
        steps = ordered
    items: list[HistoryItem] = []
    denied: list[int] = []
    legacy: list[int] = []
    for _, k, kind in steps:
        x = log[k]
        a = action_from_json(x["action"])
        ts = x.get("ts") if _num(x.get("ts")) else None
        if x.get("phase") == "post":                       # legacy uncontrollable event, recorded from the call
            legacy.append(k)
            r = mapping.mu(a, harness, phase="post")
            if r.kind == "event" and r.event is not None:
                items.append(HistoryItem(r.event, ts, False, k))
            continue
        if kind == "call":
            r = mapping.mu(a, harness)
            if r.kind == "event" and r.event is not None:
                items.append(HistoryItem(r.event, ts, False, k))
            elif r.kind == "deny":
                denied.append(k)
        elif mapping.post_rules and k not in denied:
            o = mapping.post_mu(a, result_of_record(x), harness)
            if o.kind == "event" and o.event is not None:
                rt = x.get("result_ts")
                items.append(HistoryItem(o.event, rt if _num(rt) else ts, True, k))
    return LogHistory(items, denied, legacy, interleaved)


def time_convention(g: Graph) -> tuple | None:
    """None for an untimed graph, ("steps",) or ("timestamps", unit) for a timed one."""
    if not g.timed:
        return None
    return ("steps",) if g.time_source == "steps" else ("timestamps", g.time_unit)


def timed_word(items: list[HistoryItem], conv: tuple | None, origin: float | None,
               observed: float | None) -> tuple[list[str], list[str]]:
    """The timed abstraction of a history relative to the observation time ``observed``: (word, warnings).

    * ``conv`` None (untimed): the events.
    * ("steps",): one time step after every event that is not an outcome event.
    * ("timestamps", unit): every event is preceded by the time steps from the previous slot to its own slot
      ``slot_of(time, origin, unit)`` (the first one from slot 0, the origin), and the word ends with the time
      steps up to ``slot_of(observed, origin, unit)``.  Times are taken monotone (an event without a recorded time,
      or with an earlier time than its predecessor, takes the predecessor's time)."""
    warnings: list[str] = []
    if conv is None:
        return [it.event for it in items], warnings
    if conv[0] == "steps":
        word: list[str] = []
        for it in items:
            word += [it.event] if it.outcome else [it.event, TICK]
        return word, warnings
    unit = conv[1]
    if origin is None:
        warnings.append("session has no recorded time: no time steps inserted (use time_source 'steps')")
        return [it.event for it in items], warnings
    word, prev, last = [], 0, origin
    for k, it in enumerate(items):
        t = it.time
        if not _num(t):
            warnings.append(f"event #{k} ({it.event}) has no timestamp: no time steps before it")
            t = last
        t = max(t, last)
        cur = max(slot_of(t, origin, unit), prev)
        word += [TICK] * (cur - prev) + [it.event]
        prev, last = cur, t
    if _num(observed):
        end = max(slot_of(max(observed, last), origin, unit), prev)
        word += [TICK] * (end - prev)
    return word, warnings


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


def live_word(session: Session, graph: Graph, mapping: Mapping, harness: Harness | None,
              observed: float | None = None) -> list[str]:
    """alpha_mu(log, t) in the time convention of ``graph``: the timed abstraction of the session's log relative
    to the observation time ``observed`` (default: the session's own observation time)."""
    origin, obs, _ = time_state(session, graph)
    t = obs if observed is None else (observed if obs is None else max(observed, obs))
    return timed_word(log_history(session.log, mapping, harness).items, time_convention(graph), origin, t)[0]


# =================================================================== migration
MIGRATED = "migrated"
OPEN_CALL = "open_call"                              # (a) the history is not closed: migrate after the result
INVALID_LOG = "invalid_log"                          # the old interpretation does not admit the recorded log
UNTRANSLATABLE = "untranslatable"                    # (b) rho is undefined on the history
DENIED = "denied"                                    # (c) mu' denies a translated call
INTERPRETATION_MISMATCH = "interpretation_mismatch"  # (d) eta(u, t) differs from alpha_mu(w, t)
NON_REPLAYABLE = "non_replayable"                    # (e) u with its time steps is not a run of G'
RECORDED_MISS = "recorded_miss"                      # a deadline already missed under G is still owed under G'
NO_COMPLETION = "no_completion"                      # (f) no accepting marking is reachable
REFUSAL_CODES = (OPEN_CALL, INVALID_LOG, UNTRANSLATABLE, DENIED, INTERPRETATION_MISMATCH, NON_REPLAYABLE,
                 RECORDED_MISS, NO_COMPLETION)


def status_of(code: str) -> str:
    """The coarse status of earlier versions: migrated | non_migratable | refused_liveness."""
    return MIGRATED if code == MIGRATED else ("refused_liveness" if code == NO_COMPLETION else "non_migratable")


@dataclass
class MigrationResult:
    """Outcome of :func:`migrate`.

    ``code`` is the machine-readable outcome: ``migrated`` or, for checked replay (S2), the first refusal that
    applies, in the order of :data:`REFUSAL_CODES`.  ``status`` is the coarse value of earlier versions
    (:func:`status_of`).

    The histories are kept apart.  ``abstract_old`` is alpha_mu(w), the real history of the session under the old
    interpretation, and ``old_timed_word`` is alpha_mu(w, t) with its time steps; both are always given.
    ``abstract_new`` is u = alpha_mu'(rho(w)) and is given only when ``history_translated`` is true, that is when
    rho translates the whole log and mu' interprets every translated call.  Otherwise ``abstract_new`` is empty,
    ``translated_prefix`` holds the events of the longest prefix of the translated calls that is defined, and
    ``untranslated`` lists the translated calls that have no interpretation.  ``replay_input`` is the word a
    replaying strategy actually ran (S2: u with time steps; S3: the interpretable translated events with time
    steps, which is a truncation of the history when ``history_translated`` is false)."""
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
    replayable: bool | None = None                            # history translated and u (timed) in R(G')?
    obligations_lost: list[str] | None = None                 # pending in delta(M0',u) but not in the result
    spurious_blocks: list[str] | None = None                  # enabled in delta(M0',u) but not in the result
    # timed G' only (omitted from to_json otherwise):
    timed_word: list[str] | None = None                       # u with the inserted ticks (what was replayed)
    ticks: list[int] | None = None                            # ticks inserted before each event of u, + trailing
    missed: list[str] | None = None                           # S3: deadlines missed while advancing time
    time_warnings: list[str] | None = None                    # e.g. log entries without timestamps
    # outcome code and the separated histories:
    code: str = ""
    history_translated: bool | None = None
    interpretation_ok: bool | None = None                     # (d) holds; None when u is not defined
    old_timed_word: list[str] | None = None                   # alpha_mu(w, t) in the convention of the comparison
    old_live_word: list[str] | None = None                    # alpha_mu(w, t) in the convention of G (G timed)
    translated_prefix: list[str] | None = None                # only when history_translated is false
    untranslated: list[int] | None = None                     # translated calls without interpretation
    replay_input: list[str] | None = None
    possible_completion: bool | None = None                   # (f), kept apart from the replay verdict
    observed_at: float | None = None                          # observation time t of the migration
    time_origin: float | None = None
    old_missed: list[str] | None = None        # deadlines of G missed between the last hook and t (not yet reported)
    old_overdue: list[str] | None = None       # misses under G in force at t
    detail: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.code:
            self.code = MIGRATED if self.status == MIGRATED else (
                NO_COMPLETION if self.status == "refused_liveness" else "")

    def to_json(self, g_new: Graph | None = None) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k not in ("session", "marking")
             and not (k in _OPTIONAL_RESULT_KEYS and (v is None or v == {}))}
        if self.marking is not None and g_new is not None:
            d["marking"] = g_new.describe(self.marking)
        return d


_TIMED_RESULT_KEYS = ("timed_word", "ticks", "missed", "time_warnings")
_OPTIONAL_RESULT_KEYS = _TIMED_RESULT_KEYS + (
    "history_translated", "interpretation_ok", "old_timed_word", "old_live_word", "translated_prefix", "untranslated",
    "replay_input", "possible_completion", "observed_at", "time_origin", "old_missed", "old_overdue", "detail")


def migrate(session: Session, old_graph: Graph, old_mapping: Mapping, old_harness: Harness | None,
            new_graph: Graph, new_mapping: Mapping, new_harness: Harness | None,
            rho, eta: dict[str, str | None] | None = None, strategy: str = S2,
            now: float | None = None) -> MigrationResult:
    """Migrate an in-flight session of (H, G, mu) to (H', G', mu') at the observation time ``now``.

    ``now`` is the time of the migration on the session's clock.  It is never taken earlier than the session's
    observation time; ``None`` means the session's observation time itself (the instant of its last hook), which
    makes the call deterministic.  A deployment that migrates a suspended session passes its clock.  The session's
    time origin and grid are kept; every strategy uses the same time convention and the same observation time.

    S2, checked replay.  With w the recorded log, t the observation time, u = alpha_mu'(rho(w)) and u_t the timed
    word of u relative to t (translated calls take their times from the old calls, see
    ``Correspondence._carry_times``), S2 refuses with the first code that applies:

    (a) ``open_call``: the log has an open call (admitted, not yet known to be answered) and the old or the new
        interpretation has post-call rules (``post_rules`` or legacy ``phase: post`` rules, see
        :attr:`Mapping.reads_results`), so that the result still to come would be read by one of them.  When
        neither interpretation reads results the session is migrated, and the open mark (with its ``tool_use_id``)
        moves to the last translated call of the open call, so that a later migration still sees it;
        ``invalid_log``: mu does not admit a recorded call (the log is not a log of the old triple), or the
        session was migrated by one of the baseline strategies, whose log is not the history of its marking, or
        the stored marking is not the one the log gives (sessions that carry a time origin only);
    (b) ``untranslatable``: a translated call uses a tool or sub-agent that the new harness does not have, or the
        log has an entry of a legacy ``phase: post`` rule, which rho does not translate;
    (c) ``denied``: mu' denies a translated call;
    (d) ``interpretation_mismatch``: eta(u_t) differs from alpha_mu(w, t).  Both words are built in the time
        convention of G' on the session's grid: with timestamps every time step is compared in position; with
        ``steps`` the time steps are compared when G also uses ``steps``; when G' is untimed, or G' uses ``steps``
        and G is untimed, the event words are compared exactly.  Two timed graphs with different conventions
        (time source or unit) have no common time step, and S2 refuses with this code;
    (e) ``non_replayable``: u_t is not a run of G' (an event is not enabled, or a deadline forbids a time step);
        ``recorded_miss``: a deadline of G that the old monitor has missed by time t and that is still in force
        belongs to an event that some event of G' stands for (eta) and that is still pending under G';
    (f) ``no_completion``: no accepting marking is reachable from the replayed marking.

    Otherwise the session continues from delta(M0', u_t).  Check (d) is exact for this session, so the result does
    not rely on the sampled obligation O2 of the static check.

    The other strategies are reconstructions used in the experiments and always migrate: S0 resets to M0';
    S1 copies the old marking as of time t by event name; S3 runs ``replay_input`` from M0', letting time pass as
    the run-time monitor does and skipping each event that is not enabled.  On a history that does not translate
    S3 replays only the translated calls that mu' interprets; the result says so (``history_translated`` false,
    ``abstract_new`` empty).  For every strategy the result reports, relative to delta(M0', u_t) when u_t is a
    run: ``obligations_lost`` and ``spurious_blocks``.

    Records are never dropped: the session's ``violations`` and ``model_errors`` are carried over unchanged; a
    deadline of G missed between the last hook and t is added (``old_missed``); a miss found again while S3
    replays the history is matched with the record it repeats and not added a second time."""
    from .refine import normalize_eta, project
    if strategy not in (S0, S1, S2, S3):
        raise ValueError(f"unknown strategy {strategy!r}")
    g1, g2 = old_graph, new_graph
    log = session.log
    origin, obs0, ticks0 = time_state(session, g1)
    t_obs = obs0 if now is None else (now if obs0 is None else max(now, obs0))
    if origin is None:
        origin = t_obs
    conv1, conv2 = time_convention(g1), time_convention(g2)
    # the convention in which the two histories are compared (d): that of G'.  When G' counts steps and G does not
    # observe time, only the events can be compared.  Two timed graphs with different conventions (source or unit)
    # have no common time step: their timed histories are not comparable and S2 refuses.
    conv_clash = conv1 is not None and conv2 is not None and conv1 != conv2
    cmp_conv = conv2 if (conv2 is None or conv2[0] == "timestamps" or conv1 == conv2) else None
    timed = g2.timed

    # ---- the real old history alpha_mu(w, t)
    hist = log_history(log, old_mapping, old_harness)
    alpha_old = [it.event for it in hist.items]
    old_cmp, _ = timed_word(hist.items, cmp_conv, origin, t_obs)
    old_missed: list[str] = []
    old_overdue: list[str] = [e for e in session.overdue]
    old_live: list[str] | None = None
    if conv1 is not None:
        old_live = timed_word(hist.items, conv1, origin, t_obs)[0]
        fr_now = g1.forced_replay(old_live)
        seen = len(g1.forced_replay(timed_word(hist.items, conv1, origin, obs0)[0]).missed)
        old_missed = [e for _, e in fr_now.missed[seen:]]
        old_overdue += [e for e in fr_now.overdue if e not in old_overdue]

    # ---- translation by rho with results and times; interpretation by mu'
    keep = [k for k in range(len(log)) if k not in hist.legacy]
    w = [action_from_json(log[k]["action"]) for k in keep]
    res_old = [result_of_record(log[k]) for k in keep]
    times = []
    for k, r in zip(keep, res_old):
        tc = log[k].get("ts") if _num(log[k].get("ts")) else None
        rt = log[k].get("result_ts")
        times.append((tc, (rt if _num(rt) else tc) if r is not None else None))
    tr, res_new, tms = rho.translate_history(w, res_old, times, new_harness)
    trans_json = [action_to_json(a) for a in tr.actions]
    ar = new_mapping.alpha(tr.actions, new_harness, res_new)
    outc = list(ar.outcome) if len(ar.outcome) == len(ar.events) else [False] * len(ar.events)
    u_items = [HistoryItem(e, tms[p][1] if o else tms[p][0], o, p) for e, p, o in zip(ar.events, ar.positions, outc)]
    bad = sorted(set(getattr(tr, "bad", []) or []) | set(ar.denied))
    open_k = session.open_call()
    # post-call rules in either format: a legacy "phase: post" rule records an event when the call returns too
    reads_results = old_mapping.reads_results or new_mapping.reads_results
    translated_ok = tr.ok and ar.ok and not hist.legacy and not hist.denied
    u = list(ar.events)
    uw, twarn = timed_word(u_items, conv2, origin, t_obs)
    ticks = _ticks_of(uw) if timed else None
    ref = g2.replay(uw) if translated_ok else None
    replayable = bool(ref is not None and ref.ok)
    eta_n: dict | None
    eta_err = ""
    try:
        eta_n = normalize_eta(g2, g1, eta)
    except DCRError as ex:
        eta_n, eta_err = None, str(ex)
    interp_ok: bool | None = None
    proj: list[str] | None = None
    if translated_ok and eta_n is not None and not conv_clash:
        proj = project(uw if cmp_conv == conv2 else timed_word(u_items, cmp_conv, origin, t_obs)[0], eta_n)
        interp_ok = proj == old_cmp

    def base(code: str, marking: Marking | None, reason: str, live: bool | None = None) -> MigrationResult:
        r = MigrationResult(strategy, status_of(code), marking, reason, live, trans_json, alpha_old,
                            u if translated_ok else [], code=code)
        r.history_translated = translated_ok
        r.interpretation_ok = interp_ok
        r.replayable = replayable
        r.old_timed_word = list(old_cmp) if cmp_conv is not None else None
        r.old_live_word = old_live
        if not translated_ok:
            first = bad[0] if bad else len(tr.actions)
            r.translated_prefix = [e for e, p in zip(ar.events, ar.positions) if p < first]
            r.untranslated = bad
        r.observed_at, r.time_origin = t_obs, origin
        r.old_missed = old_missed or None
        r.old_overdue = old_overdue or None
        if hist.interleaved:
            r.detail["interleaved_results"] = True
        if hist.legacy:
            r.detail["legacy_post_entries"] = hist.legacy
        if hist.denied:
            r.detail["old_denied_entries"] = hist.denied
        if tr.issues:
            r.detail["translation_issues"] = list(tr.issues)
        if timed:
            r.timed_word, r.ticks, r.time_warnings = list(uw), ticks, twarn
        return r

    def finish(r: MigrationResult) -> MigrationResult:
        if replayable and r.marking is not None:
            assert ref is not None
            rm, mm = ref.marking, r.marking
            r.obligations_lost = g2.names((rm.re & rm.inc) & ~(mm.re & mm.inc))
            r.spurious_blocks = g2.names(g2.enabled_mask(rm) & ~g2.enabled_mask(mm))
        return r

    def failed_kind(ix: int | None) -> str:
        if ix is None or uw[ix] == TICK:
            return ""
        j = sum(1 for x in uw[:ix] if x != TICK)
        return " (outcome event)" if j < len(outc) and outc[j] else ""

    new_log: list[dict] = []
    skipped: list[str] = []
    replay_missed: list[str] = []          # deadlines of G' missed while a baseline replays the history
    overdue_new: list[str] = []
    replay_input: list[str] | None = None
    if strategy == S0:
        m2: Marking | None = g2.m0
        code, reason = MIGRATED, "reset to initial marking"
    elif strategy == S1:
        m_old = session.marking
        if conv1 is not None and conv1[0] == "timestamps" and _num(t_obs) and origin is not None:
            m_old, _ = g1.advance(m_old, slot_of(t_obs, origin, g1.time_unit) - ticks0)   # the old state at time t
        old = g1.describe(m_old)
        inc0 = set(g2.describe(g2.m0)["included"])
        inc_old = set(old["included"])
        included = [e for e in g2.events if (e in inc_old if e in g1.index else e in inc0)]
        # timed G': elapsed / deadline values copied by event name (defaults: elapsed 0, no deadline)
        m2 = g2.marking([e for e in old["executed"] if e in g2.index],
                        [e for e in old["pending"] if e in g2.index], included,
                        {e: v for e, v in old.get("elapsed", {}).items() if e in g2.index},
                        {e: v for e, v in old.get("deadlines", {}).items() if e in g2.index})
        overdue_new = [e for e in old_overdue if e in g2.index and e in g2.overdue(m2)]
        code, reason = MIGRATED, "copied marking by event name"
    elif strategy == S3:
        m2 = g2.m0
        replay_input = list(uw)
        for e in uw:
            if e == TICK:                         # time cannot be refused: advance, record missed deadlines
                m2, mi = g2.advance(m2, 1)
                for x in mi:
                    if x not in overdue_new:
                        overdue_new.append(x)
                        replay_missed.append(x)
            elif e in g2.index and g2.enabled(m2, e):
                m2 = g2.execute(m2, e)
                if overdue_new:
                    still = set(g2.overdue(m2))
                    overdue_new = [x for x in overdue_new if x in still]
            else:
                skipped.append(e)
        code = MIGRATED
        reason = "unchecked history replay" + (f" (skipped {skipped})" if skipped else "")
        if not translated_ok:
            reason += " (history not translated: only the interpretable translated calls were replayed)"
        if replay_missed:
            reason += f" (deadlines missed: {replay_missed})"
    else:
        if open_k is not None and reads_results:
            return finish(base(OPEN_CALL, None,
                               f"the log has an open call (entry #{open_k}, not yet known to be answered) and "
                               f"the {'old' if old_mapping.reads_results else 'new'} interpretation reads results: "
                               f"migrate after its result (post-call hook), or after the next call or stop "
                               f"request of the session when the old interpretation has no post-call rules"))
        if hist.denied:
            return finish(base(INVALID_LOG, None, f"log entries {hist.denied} are not admitted by the old "
                                                  f"interpretation mu: not a log of the old harness"))
        prev = session.migrations[-1].get("strategy") if session.migrations else None
        if prev in (S0, S1, S3):
            return finish(base(INVALID_LOG, None,
                               f"the session was migrated by the baseline strategy {prev}: its log is not the "
                               f"history of its marking, so checked replay has nothing to check"))
        if session.time_origin is not None and not hist.legacy:
            stored = g1.forced_replay(timed_word(hist.items, conv1, origin, obs0)[0]).marking
            if stored != session.marking:
                return finish(base(INVALID_LOG, None,
                                   "the stored marking is not the marking that the recorded log gives under the "
                                   "old specification and interpretation: the session file and the log disagree"))
        if hist.legacy or not tr.ok:
            why = list(tr.issues)
            if hist.legacy:
                why.append(f"log entries {hist.legacy} were recorded by legacy 'phase: post' rules, which the "
                           f"call correspondence does not translate")
            return finish(base(UNTRANSLATABLE, None, "; ".join(why)))
        if not ar.ok:
            return finish(base(DENIED, None, f"translated actions {ar.denied} unmapped under mu'"))
        if not interp_ok:
            if eta_n is None:
                why = f"event correspondence not usable: {eta_err}"
            elif conv_clash:
                why = (f"the two specifications measure time differently (old: {conv1}, new: {conv2}), so the "
                       f"timed histories cannot be compared")
            else:
                why = (f"eta(u) = {proj} differs from alpha_mu(w) = {old_cmp}"
                       + (" (timed words at the migration time)" if cmp_conv is not None else ""))
            return finish(base(INTERPRETATION_MISMATCH, None, "interpretation mismatch: " + why))
        assert ref is not None and eta_n is not None
        if not ref.ok:
            return finish(base(NON_REPLAYABLE, None,
                               f"u = alpha_mu'(rho(w)) not a run of G': step {ref.failed_at}"
                               + (" of the timed history" if timed else "") + f": {ref.reason}"
                               + failed_kind(ref.failed_at)))
        m2 = ref.marking
        replay_input = list(uw)
        owed = sorted({e2 for e2 in g2.pending_included(m2) if eta_n.get(e2) in old_overdue})
        if owed:
            return finish(base(RECORDED_MISS, None,
                               f"deadline already missed under the old specification for {sorted(set(old_overdue))} "
                               f"and still pending under the new one ({owed}): a recorded miss is not migrated away"))
        code, reason = MIGRATED, "replayed translated trace"
        evmap = {p: e for p, e, o in zip(ar.positions, ar.events, outc) if not o}
        outmap = {p: e for p, e, o in zip(ar.positions, ar.events, outc) if o}
        nseq = 0
        for k, a in enumerate(tr.actions):
            x: dict = {"action": action_to_json(a), "event": evmap.get(k), "migrated": True}
            if _num(tms[k][0]):
                x["ts"] = tms[k][0]                  # the time of the old call(s) this call stands for
            x["seq"] = nseq
            nseq += 1
            if res_new[k] is not None:               # results carried by the translated calls (R25 carriers)
                x.update(res_new[k].to_json())
                x["outcome_event"] = outmap.get(k)
                if _num(tms[k][1]):
                    x["result_ts"] = tms[k][1]
                x["result_seq"] = nseq
                nseq += 1
            new_log.append(x)
        # an open call of a session whose interpretations do not read results: the mark moves to the last
        # translated call of that call, so that a later migration to an interpretation with post rules sees it
        for j in (j for j in range(len(log)) if log[j].get("open")):
            pos = keep.index(j) if j in keep else None
            sg = next((s_ for s_ in tr.segments if pos is not None and s_.start <= pos < s_.end), None)
            if sg is None or not sg.new:
                continue
            last = sum(len(s_.new) for s_ in tr.segments if s_.start < sg.start) + len(sg.new) - 1
            if 0 <= last < len(new_log) and new_log[last].get("action", {}).get("kind") == "call":
                new_log[last]["open"] = True
                if log[j].get("tool_use_id"):
                    new_log[last]["tool_use_id"] = log[j]["tool_use_id"]
    assert m2 is not None
    live = accepting_reachable(g2, m2)
    if strategy == S2 and not live:
        r = base(NO_COMPLETION, m2, "no accepting marking reachable after migration", live)
        r.possible_completion = False
        return finish(r)
    carried = [dict(v) for v in session.violations]
    carried += [{"kind": "deadline_missed", "event": e, "ts": t_obs, "spec": g1.name, "at": "migration"}
                for e in old_missed]
    avail: dict[str, int] = {}
    for v in carried:
        if v.get("kind") == "deadline_missed":
            avail[v.get("event")] = avail.get(v.get("event"), 0) + 1
    for e in replay_missed:                          # a miss replayed from the history: recorded once
        key = (eta_n or {}).get(e) or e
        if avail.get(key, 0) > 0:
            avail[key] -= 1
        else:
            carried.append({"kind": "deadline_missed", "event": e, "ts": t_obs, "migration": strategy})
    new_s = Session(session.session_id, m2, new_log, [], session.status, g2.name,
                    session.migrations + [{"strategy": strategy, "ts": time.time(), "at": t_obs,
                                           "from": session.spec, "to": g2.name, "old_log": session.log,
                                           "old_denied": session.denied}],
                    0, carried, {rho._agent(k): list(v) for k, v in session.agents.items()},
                    model_errors=[dict(x) for x in session.model_errors])
    new_s.time_origin, new_s.observed = origin, t_obs
    new_s.seq = sum(2 if "result_seq" in y else 1 for y in new_log)
    if timed:
        if conv2 == ("steps",):
            new_s.ticks = sum(1 for x in (replay_input or []) if x == TICK)
            new_s.last_time = t_obs
        elif origin is not None:
            new_s.ticks = slot_of(t_obs, origin, g2.time_unit)        # the grid of the session is kept
            new_s.last_time = origin + new_s.ticks * g2.time_unit
        new_s.overdue = [e for e in overdue_new if e in g2.overdue(m2)]
    r = base(code, m2, reason, live)
    r.session, r.skipped, r.possible_completion, r.replay_input = new_s, skipped, live, replay_input
    if timed and strategy == S3:
        r.missed = replay_missed
    return finish(r)


def migrate_bundle(session: Session, old, new, upgrade, strategy: str = S2,
                   now: float | None = None) -> MigrationResult:
    """Convenience wrapper over :func:`migrate` for :class:`harnex.upgrade.Bundle` / ``Upgrade``."""
    return migrate(session, old.graph, old.mapping, old.harness, new.graph, new.mapping, new.harness,
                   upgrade.rho, upgrade.eta, strategy, now)
