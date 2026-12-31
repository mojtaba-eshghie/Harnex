"""Event-level DCR graphs (the specifications).

Markings are represented as three integer bitmasks ``(ex, re, inc)`` over the
event index order of the graph.  All public functions accept event *names*;
index-based fast paths are used internally (reachability, refinement).

Semantics (Hildebrandt & Mukkamala 2010; Debois et al.):

* enabled(e)  iff e in In, every included condition of e is executed, and no
  included milestone of e is pending;
* execute(e)  Ex := Ex + e; Re := (Re - e) + responses(e);
  In := (In - excludes(e)) + includes(e)   (include wins over exclude);
* accepting   iff no included event is pending.

Timed DCR graphs (discrete time; Hildebrandt, Mukkamala, Slaats, Zanitti, JLAP 2013):
a condition may carry a delay k (e' ->*k e: e needs e' executed at least k time units ago), a response a
deadline d (e *->d e': e' becomes pending with d units left; the earliest deadline wins).  Markings of timed graphs
carry two more components, ``clk`` (elapsed time since the last execution per event, capped per event at
the largest delay of its outgoing conditions; 0 if not executed or uncapped) and ``dl`` (remaining deadline
per pending event, ``None`` = no deadline / not pending).  Time passes by the pseudo-event ``tick`` (one
unit), enabled iff no included pending event has deadline 0.  Untimed graphs keep 3-component markings and
never expose ``tick`` (in an untimed graph a tick is an always-enabled no-op).
"""
from __future__ import annotations

import dataclasses
import json
import math
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator, NamedTuple, Sequence

try:
    from collections import _tuplegetter  # type: ignore[attr-defined]
except ImportError:  # pragma: no cover
    from operator import itemgetter as _itemgetter

    def _tuplegetter(index: int, doc: str):  # type: ignore[no-redef]
        return property(_itemgetter(index), doc=doc)

TICK = "tick"                 # reserved pseudo-event: one unit of time passes
TIME_SOURCES = ("timestamps", "steps")
_tnew = tuple.__new__

RELATION_TYPES = ("condition", "response", "include", "exclude", "milestone")
_REL_ALIASES = {
    "condition": "condition", "->*": "condition", "cond": "condition",
    "response": "response", "*->": "response", "resp": "response",
    "include": "include", "->+": "include", "incl": "include",
    "exclude": "exclude", "->%": "exclude", "excl": "exclude",
    "milestone": "milestone", "-><>": "milestone", "mile": "milestone",
}


class DCRError(ValueError):
    """Malformed graph, unknown event, or execution of a disabled event."""


class Marking(tuple):
    """A marking: three bitmasks ``(ex, re, inc)`` over the graph's event order (untimed graphs), or
    ``(ex, re, inc, clk, dl)`` for timed graphs (``clk``/``dl``: tuples indexed by event).  A marking with
    empty time components *is* the 3-tuple, so untimed markings are exactly as before (equality, hashing,
    ``list(m)`` in certificates)."""
    __slots__ = ()

    def __new__(cls, ex: int, re: int, inc: int, clk: Sequence[int] = (), dl: Sequence[int | None] = ()):
        if clk or dl:
            return _tnew(cls, (ex, re, inc, tuple(clk), tuple(dl)))
        return _tnew(cls, (ex, re, inc))

    ex = _tuplegetter(0, "executed events (bitmask)")
    re = _tuplegetter(1, "pending events (bitmask)")
    inc = _tuplegetter(2, "included events (bitmask)")

    @property
    def clk(self) -> tuple:
        return self[3] if len(self) > 3 else ()

    @property
    def dl(self) -> tuple:
        return self[4] if len(self) > 4 else ()

    @property
    def timed(self) -> bool:
        return len(self) > 3

    def __getnewargs__(self):
        return tuple(self)

    def __repr__(self) -> str:
        if len(self) > 3:
            return f"Marking(ex={self[0]}, re={self[1]}, inc={self[2]}, clk={self[3]}, dl={self[4]})"
        return f"Marking(ex={self[0]}, re={self[1]}, inc={self[2]})"


def marking_to_json(m: Marking) -> list:
    """JSON form used in certificates: [ex, re, inc] or [ex, re, inc, [clk...], [dl...]]."""
    if len(m) > 3:
        return [m[0], m[1], m[2], list(m[3]), list(m[4])]
    return [m[0], m[1], m[2]]


def marking_from_json(x: Sequence) -> Marking:
    if len(x) > 3:
        return Marking(x[0], x[1], x[2], tuple(x[3]), tuple(x[4]))
    return Marking(*x)


@dataclass(frozen=True)
class Relation:
    type: str
    src: str
    dst: str
    delay: int = 0                  # condition only: src must have been executed >= delay time units ago
    deadline: int | None = None     # response only: dst becomes pending with this many time units left


@dataclass
class Graph:
    """A DCR graph G = (E, M0, ->*, *->, ->+, ->%, -><>) with optional roles/labels."""
    events: list[str]
    relations: list[Relation] = field(default_factory=list)
    initial: Marking | None = None
    roles: dict[str, list[str]] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    uncontrollable: list[str] = field(default_factory=list)
    name: str = ""
    external: list[str] = field(default_factory=list)   # realised by the environment, not by a harness tool
    time_unit: float = 1.0               # seconds per time unit (enforcement, timestamp replay)
    time_source: str = "timestamps"      # how replayed histories advance time: "timestamps" | "steps"

    def __post_init__(self) -> None:
        if len(set(self.events)) != len(self.events):
            raise DCRError("duplicate event names")
        if TICK in self.events:
            raise DCRError(f"event name {TICK!r} is reserved for the time step")
        if self.time_source not in TIME_SOURCES:
            raise DCRError(f"time_source must be one of {TIME_SOURCES}, got {self.time_source!r}")
        if isinstance(self.time_unit, bool) or not isinstance(self.time_unit, (int, float)) \
                or not self.time_unit > 0 or math.isinf(self.time_unit):
            raise DCRError(f"time_unit must be a positive number of seconds, got {self.time_unit!r}")
        self.index: dict[str, int] = {e: i for i, e in enumerate(self.events)}
        n = len(self.events)
        self.n = n
        self.all_mask = (1 << n) - 1
        # per-event masks: conditions_of[e] = {c | c ->* e}, milestones_of[e] = {m | m -><> e}
        self.conditions_of = [0] * n
        self.milestones_of = [0] * n
        self.responses = [0] * n
        self.includes = [0] * n
        self.excludes = [0] * n
        for r in self.relations:
            if r.type not in RELATION_TYPES:
                raise DCRError(f"unknown relation type {r.type!r}")
            for x in (r.src, r.dst):
                if x not in self.index:
                    raise DCRError(f"relation {r.type} {r.src}->{r.dst}: unknown event {x!r}")
            s, d = self.index[r.src], self.index[r.dst]
            if r.type == "condition":
                self.conditions_of[d] |= 1 << s
            elif r.type == "milestone":
                self.milestones_of[d] |= 1 << s
            elif r.type == "response":
                self.responses[s] |= 1 << d
            elif r.type == "include":
                self.includes[s] |= 1 << d
            else:
                self.excludes[s] |= 1 << d
        self._init_time()
        if self.initial is None:
            self.initial = Marking(0, 0, self.all_mask)
        if self.timed:
            self.initial = self.timed_marking(self.initial)
        for u in self.uncontrollable:
            if u not in self.index:
                raise DCRError(f"unknown uncontrollable event {u!r}")
        for u in self.external:
            if u not in self.index:
                raise DCRError(f"unknown external event {u!r}")

    # ------------------------------------------------------------------- time
    def _init_time(self) -> None:
        """Timing tables: delayed conditions per target, response deadlines per source, per-event clock caps."""
        n = self.n
        delay: dict[tuple[int, int], int] = {}
        deadline: dict[tuple[int, int], int | None] = {}
        for r in self.relations:
            for key, val in (("delay", r.delay), ("deadline", r.deadline)):
                if val is None or (key == "delay" and val == 0):
                    continue
                if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                    raise DCRError(f"relation {r.type} {r.src}->{r.dst}: {key} must be an integer >= 0, got {val!r}")
            if r.delay and r.type != "condition":
                raise DCRError(f"relation {r.type} {r.src}->{r.dst}: only conditions carry a delay")
            if r.deadline is not None and r.type != "response":
                raise DCRError(f"relation {r.type} {r.src}->{r.dst}: only responses carry a deadline")
            s, d = self.index[r.src], self.index[r.dst]
            if r.type == "condition":
                delay[(s, d)] = max(delay.get((s, d), 0), r.delay)          # duplicates: the largest delay
            elif r.type == "response":
                if (s, d) in deadline:                                       # duplicates: the smallest deadline
                    old = deadline[(s, d)]
                    deadline[(s, d)] = r.deadline if old is None else (old if r.deadline is None
                                                                       else min(old, r.deadline))
                else:
                    deadline[(s, d)] = r.deadline
        self.delay_conds: list[tuple[tuple[int, int], ...]] = [() for _ in range(n)]   # target -> ((src, k), ...)
        self.resp_targets: list[tuple[tuple[int, int | None], ...]] = [() for _ in range(n)]  # src -> ((dst, d), ...)
        self.cap = [0] * n                    # clock cap of an event = largest delay of its outgoing conditions
        for (s, d), k in sorted(delay.items()):
            if k > 0:
                self.delay_conds[d] += ((s, k),)
                self.cap[s] = max(self.cap[s], k)
        for (s, d), dd in sorted(deadline.items()):
            self.resp_targets[s] += ((d, dd),)
        finite = [dd for dd in deadline.values() if dd is not None]
        self.max_delay = max(self.cap, default=0)
        self.max_deadline: int | None = max(finite) if finite else None
        self.timed = self.max_delay > 0 or bool(finite)
        self.tick_idx = n                     # index of the pseudo-event 'tick' in edges / paths

    def time_constants(self) -> dict:
        return {"max_delay": self.max_delay, "max_deadline": self.max_deadline}

    def event_name(self, i: int) -> str:
        return TICK if i == self.n else self.events[i]

    def step_indices(self) -> range:
        """Event indices plus the tick index for timed graphs."""
        return range(self.n + 1) if self.timed else range(self.n)

    def timed_marking(self, m: Marking, elapsed: dict[str, int] | None = None,
                      deadlines: dict[str, int | None] | None = None) -> Marking:
        """Canonical timed marking of a timed graph from bitmasks (and optional elapsed/deadline values by
        event name; default elapsed 0, deadline none).  Clocks are 0 for non-executed / uncapped events and
        capped otherwise; deadlines are None for non-pending events."""
        if not self.timed:
            return Marking(m[0], m[1], m[2])
        ex, re = m[0], m[1]
        if len(m) > 3 and elapsed is None and deadlines is None:
            clk0, dl0 = m[3], m[4]
        else:
            clk0 = tuple((elapsed or {}).get(e, 0) for e in self.events)
            dl0 = tuple((deadlines or {}).get(e) for e in self.events)
        clk, dl = [], []
        for i in range(self.n):
            c, d = clk0[i], dl0[i]
            if c is None or isinstance(c, bool) or not isinstance(c, int) or c < 0:
                raise DCRError(f"elapsed time of {self.events[i]!r} must be an integer >= 0, got {c!r}")
            if d is not None and (isinstance(d, bool) or not isinstance(d, int) or d < 0):
                raise DCRError(f"deadline of {self.events[i]!r} must be an integer >= 0 or null, got {d!r}")
            clk.append(min(c, self.cap[i]) if (ex >> i) & 1 else 0)
            dl.append(d if (re >> i) & 1 else None)
        return _tnew(Marking, (m[0], m[1], m[2], tuple(clk), tuple(dl)))

    def tick_enabled(self, m: Marking) -> bool:
        """A time step is possible iff no included pending event has deadline 0 (always, if untimed)."""
        if not self.timed:
            return True
        live = m[1] & m[2]
        if not live:
            return True
        dl = m[4]
        for j in range(self.n):
            if dl[j] == 0 and (live >> j) & 1:
                return False
        return True

    def overdue(self, m: Marking) -> list[str]:
        """Included pending events whose deadline is 0 (they block the next tick)."""
        if not self.timed:
            return []
        live = m[1] & m[2]
        return [self.events[j] for j in range(self.n) if m[4][j] == 0 and (live >> j) & 1]

    def tick(self, m: Marking) -> Marking:
        """Effect of one time unit (no enabledness check): clocks of executed events +1 (capped), finite
        deadlines -1 (floored at 0).  Identity on untimed graphs."""
        if not self.timed:
            return m
        ex = m[0]
        cap = self.cap
        clk = tuple((c + 1 if c < cap[i] else c) if (ex >> i) & 1 else c for i, c in enumerate(m[3]))
        dl = tuple(None if d is None else (d - 1 if d > 0 else 0) for d in m[4])
        return _tnew(Marking, (ex, m[1], m[2], clk, dl))

    def advance(self, m: Marking, n: int) -> tuple[Marking, list[str]]:
        """Let ``n`` time units pass at run time (time cannot be refused): unit ticks while enabled; when a
        tick is disabled by included pending events with deadline 0 those events are *missed* (reported,
        deadline kept at 0) and time advances anyway.  Returns (marking, missed events in first-miss order)."""
        missed: list[str] = []
        if not self.timed or n <= 0:
            return m, missed
        for _ in range(n):
            if not self.tick_enabled(m):
                for e in self.overdue(m):
                    if e not in missed:
                        missed.append(e)
            nm = self.tick(m)
            if nm == m:                      # stationary: further units change nothing
                break
            m = nm
        return m, missed

    def forced_replay(self, word: Sequence[str], start: Marking | None = None) -> "ForcedReplay":
        """Run a word the way the run-time monitor does, without ever stopping: a time step that a deadline
        forbids passes anyway and the included pending events with deadline 0 are *missed* (as :meth:`advance`);
        an event that is not enabled has its effect applied anyway (the monitor does this for outcome events) and
        is listed in ``forced``; an unknown event is skipped and listed.  ``missed`` lists (position, event) once
        per miss: an event is reported again only after it stopped being overdue (the monitor's ``overdue``
        list); ``overdue`` is that list at the end.  When ``missed`` and ``forced`` are empty the word is a run
        and the marking equals that of :meth:`replay`."""
        m = self.m0 if start is None else start
        missed: list[tuple[int, str]] = []
        forced: list[tuple[int, str]] = []
        overdue: list[str] = []
        for k, e in enumerate(word):
            if e == TICK:
                if not self.tick_enabled(m):
                    for x in self.overdue(m):
                        if x not in overdue:
                            overdue.append(x)
                            missed.append((k, x))
                m = self.tick(m)
                continue
            i = self.index.get(e)
            if i is None:
                forced.append((k, e))
                continue
            if not self.enabled_idx(m, i):
                forced.append((k, e))
            m = self.execute_idx(m, i)
            if overdue:
                still = set(self.overdue(m))
                overdue = [x for x in overdue if x in still]
        return ForcedReplay(m, missed, overdue, forced)

    def step_enabled(self, m: Marking, i: int) -> bool:
        return self.tick_enabled(m) if i == self.n else self.enabled_idx(m, i)

    def step_idx(self, m: Marking, i: int) -> Marking:
        return self.tick(m) if i == self.n else self.execute_idx(m, i)

    # ------------------------------------------------------------------ masks
    def mask(self, names: Iterable[str]) -> int:
        m = 0
        for x in names:
            if x not in self.index:
                raise DCRError(f"unknown event {x!r}")
            m |= 1 << self.index[x]
        return m

    def names(self, mask: int) -> list[str]:
        return [e for i, e in enumerate(self.events) if mask >> i & 1]

    def marking(self, executed: Iterable[str] = (), pending: Iterable[str] = (),
                included: Iterable[str] | None = None, elapsed: dict[str, int] | None = None,
                deadlines: dict[str, int | None] | None = None) -> Marking:
        """Marking from event names.  For timed graphs ``elapsed`` (time since execution, default 0) and
        ``deadlines`` (remaining units of pending events, default none) may be given by event name."""
        inc = self.all_mask if included is None else self.mask(included)
        m = Marking(self.mask(executed), self.mask(pending), inc)
        if self.timed:
            for d, what in ((elapsed, "elapsed"), (deadlines, "deadlines")):
                for x in (d or {}):
                    if x not in self.index:
                        raise DCRError(f"{what}: unknown event {x!r}")
            return self.timed_marking(m, elapsed or {}, deadlines or {})
        return m

    @property
    def m0(self) -> Marking:
        assert self.initial is not None
        if self.timed and len(self.initial) == 3:          # an untimed marking assigned to a timed graph
            self.initial = self.timed_marking(self.initial)
        return self.initial

    # -------------------------------------------------------------- semantics
    def enabled_idx(self, m: Marking, i: int) -> bool:
        if not (m[2] >> i) & 1:
            return False
        if self.conditions_of[i] & m[2] & ~m[0]:
            return False
        if self.milestones_of[i] & m[2] & m[1]:
            return False
        if self.timed and self.delay_conds[i]:
            clk = m[3]
            for c, k in self.delay_conds[i]:
                if (m[2] >> c) & 1 and clk[c] < k:
                    return False
        return True

    def enabled_mask(self, m: Marking) -> int:
        out = 0
        if self.timed:
            for i in range(self.n):
                if self.enabled_idx(m, i):
                    out |= 1 << i
            return out
        ex, re, inc = m
        for i in range(self.n):
            if (inc >> i) & 1 and not (self.conditions_of[i] & inc & ~ex) \
                    and not (self.milestones_of[i] & inc & re):
                out |= 1 << i
        return out

    def execute_idx(self, m: Marking, i: int) -> Marking:
        bit = 1 << i
        ex, re, inc = (m[0] | bit, (m[1] & ~bit) | self.responses[i],
                       (m[2] & ~self.excludes[i]) | self.includes[i])
        if not self.timed:
            return _tnew(Marking, (ex, re, inc))
        clk = m[3]
        if clk[i]:
            clk = clk[:i] + (0,) + clk[i + 1:]
        dl = m[4]
        if dl[i] is not None or self.resp_targets[i]:
            dl_l = list(dl)
            dl_l[i] = None
            for j, d in self.resp_targets[i]:          # earliest deadline wins (SoSyM 2026 convention)
                cur = dl_l[j]
                if cur is None or (d is not None and d < cur):
                    dl_l[j] = d
            dl = tuple(dl_l)
        return _tnew(Marking, (ex, re, inc, clk, dl))

    def enabled(self, m: Marking, e: str) -> bool:
        if e == TICK:
            return self.tick_enabled(m)
        return self.enabled_idx(m, self._idx(e))

    def enabled_events(self, m: Marking) -> list[str]:
        """Enabled events; for timed graphs also ``'tick'`` when time may pass."""
        out = self.names(self.enabled_mask(m))
        if self.timed and self.tick_enabled(m):
            out.append(TICK)
        return out

    def execute(self, m: Marking, e: str) -> Marking:
        if e == TICK:
            if not self.tick_enabled(m):
                raise DCRError(f"time step not enabled: deadline expired for {self.overdue(m)}")
            return self.tick(m)
        i = self._idx(e)
        if not self.enabled_idx(m, i):
            raise DCRError(f"event {e!r} not enabled")
        return self.execute_idx(m, i)

    def accepting(self, m: Marking) -> bool:
        return (m.re & m.inc) == 0

    def pending_included(self, m: Marking) -> list[str]:
        return self.names(m.re & m.inc)

    def blocking(self, m: Marking, e: str) -> dict:
        """Explain why ``e`` is (not) enabled: which relation blocks it."""
        if e == TICK:
            return {"event": TICK, "expired_deadlines": self.overdue(m)}
        i = self._idx(e)
        out = {
            "event": e,
            "excluded": not (m.inc >> i) & 1,
            "missing_conditions": self.names(self.conditions_of[i] & m.inc & ~m.ex),
            "blocking_milestones": self.names(self.milestones_of[i] & m.inc & m.re),
        }
        if self.timed:
            out["delayed_conditions"] = [{"event": self.events[c], "delay": k, "elapsed": m[3][c]}
                                         for c, k in self.delay_conds[i]
                                         if (m[2] >> c) & 1 and (m[0] >> c) & 1 and m[3][c] < k]
        return out

    def _idx(self, e: str) -> int:
        try:
            return self.index[e]
        except KeyError:
            raise DCRError(f"unknown event {e!r}") from None

    # ------------------------------------------------------------------- runs
    def replay(self, word: Sequence[str], start: Marking | None = None) -> "ReplayResult":
        """Replay a word (events and ``'tick'`` time steps; on untimed graphs a tick is a no-op)."""
        m = self.m0 if start is None else start
        for k, e in enumerate(word):
            if e == TICK:
                if not self.tick_enabled(m):
                    return ReplayResult(False, m, k, f"time step not enabled: deadline expired for "
                                                     f"{self.overdue(m)}")
                m = self.tick(m)
                continue
            if e not in self.index:
                return ReplayResult(False, m, k, f"unknown event {e!r}")
            i = self.index[e]
            if not self.enabled_idx(m, i):
                return ReplayResult(False, m, k, f"event {e!r} not enabled")
            m = self.execute_idx(m, i)
        return ReplayResult(True, m, None, "")

    def is_run(self, word: Sequence[str]) -> bool:
        return self.replay(word).ok

    def accepts(self, word: Sequence[str]) -> bool:
        r = self.replay(word)
        return r.ok and self.accepting(r.marking)

    def describe(self, m: Marking) -> dict:
        d = {"executed": self.names(m.ex), "pending": self.names(m.re),
             "included": self.names(m.inc)}
        if self.timed and len(m) > 3:
            d["elapsed"] = {e: m[3][i] for i, e in enumerate(self.events) if (m[0] >> i) & 1 and self.cap[i]}
            d["deadlines"] = {e: m[4][i] for i, e in enumerate(self.events)
                              if (m[1] >> i) & 1 and m[4][i] is not None}
        return d

    def marking_from_dict(self, d: dict) -> Marking:
        return self.marking(d.get("executed", ()), d.get("pending", ()),
                            d.get("included", self.events), d.get("elapsed"), d.get("deadlines"))

    # ----------------------------------------------------------- JSON / dot
    def to_json(self) -> dict:
        rels = []
        for r in self.relations:
            rj: dict = {"type": r.type, "src": r.src, "dst": r.dst}
            if r.delay:
                rj["delay"] = r.delay
            if r.deadline is not None:
                rj["deadline"] = r.deadline
            rels.append(rj)
        d: dict = {"name": self.name, "events": list(self.events), "relations": rels,
                   "marking0": self.describe(self.m0)}
        if self.time_unit != 1.0:
            d["time_unit"] = self.time_unit
        if self.time_source != "timestamps":
            d["time_source"] = self.time_source
        if self.roles:
            d["roles"] = self.roles
        if self.labels:
            d["labels"] = self.labels
        if self.uncontrollable:
            d["uncontrollable"] = list(self.uncontrollable)
        if self.external:
            d["external"] = list(self.external)
        return d

    def to_dot(self) -> str:
        return to_dot(self)


class ReplayResult(NamedTuple):
    ok: bool
    marking: Marking
    failed_at: int | None
    reason: str


class ForcedReplay(NamedTuple):
    marking: Marking
    missed: list                 # (position in the word, event): deadlines missed at a time step
    overdue: list                # events whose miss is still in force at the end
    forced: list                 # (position, event): events that were not enabled (or unknown) when reached

    @property
    def ok(self) -> bool:
        return not self.missed and not self.forced


def slot_of(t: float, origin: float, unit: float) -> int:
    """The time slot of the time point ``t`` on the grid with the given origin and unit: floor((t - origin)/unit).

    This one function is the time convention of the tool.  The live monitor and every replay of a log call it with
    the same origin and unit, so a time point always falls into the same slot on both sides.  The slot is computed
    from the origin every time (cumulative floor); the fractional time since the last grid point is therefore
    never rounded away or accumulated."""
    return math.floor((t - origin) / unit)


# ---------------------------------------------------------------------- loading
def graph_from_json(d: dict) -> Graph:
    raw_events = d.get("events", [])
    events: list[str] = []
    roles: dict[str, list[str]] = {k: list(v) for k, v in d.get("roles", {}).items()}
    labels: dict[str, str] = dict(d.get("labels", {}))
    uncontrollable: list[str] = list(d.get("uncontrollable", []))
    external: list[str] = list(d.get("external", []))
    for ev in raw_events:
        if isinstance(ev, str):
            events.append(ev)
        else:
            eid = ev["id"]
            events.append(eid)
            if "roles" in ev:
                roles[eid] = list(ev["roles"])
            if "label" in ev:
                labels[eid] = ev["label"]
            if ev.get("uncontrollable"):
                uncontrollable.append(eid)
            if ev.get("external"):
                external.append(eid)
    rels: list[Relation] = []
    for r in d.get("relations", []):
        t = _REL_ALIASES.get(r["type"])
        if t is None:
            raise DCRError(f"unknown relation type {r['type']!r}")
        srcs = r["src"] if isinstance(r["src"], list) else [r["src"]]
        dsts = r["dst"] if isinstance(r["dst"], list) else [r["dst"]]
        delay = r.get("delay", 0)
        deadline = r.get("deadline")
        if delay is None:
            delay = 0
        for s in srcs:
            for t_ in dsts:
                rels.append(Relation(t, s, t_, delay, deadline))
    m0 = d.get("marking0", {})
    subs = d.get("subprocesses", [])
    if subs:
        events, rels, m0, roles, labels, uncontrollable = _unfold(events, rels, m0, roles, labels,
                                                                  uncontrollable, subs)
    external = [x for e in external for x in ([e] if e in events else
                                              [c for c in events if c.split(".")[-1] == e and "." in c])]
    g = Graph(events, rels, None, roles, labels, uncontrollable, d.get("name", ""), external,
              d.get("time_unit", 1.0), d.get("time_source", "timestamps"))
    included = m0.get("included")
    if included is None:
        excluded = set(m0.get("excluded", []))
        included = [e for e in events if e not in excluded]
    g.initial = g.marking(m0.get("executed", []), m0.get("pending", []), included,
                          m0.get("elapsed"), m0.get("deadlines"))
    return g


def _unfold(events, rels, m0, roles, labels, unc, subs):
    """Bounded sub-process instances: unfold each sub-graph S into k copies S.i.e."""
    events = list(events)
    m0 = {k: (dict(v) if isinstance(v, dict) else list(v)) for k, v in m0.items()}
    for sp in subs:
        name, members, k = sp["name"], list(sp["events"]), int(sp.get("instances", 1))
        mem = set(members)
        copies = {e: [f"{name}.{i}.{e}" for i in range(1, k + 1)] for e in members}
        new_events = [x for x in events if x not in mem]
        for e in members:
            new_events.extend(copies[e])
        new_rels: list[Relation] = []
        rep = dataclasses.replace
        for r in rels:
            s_in, d_in = r.src in mem, r.dst in mem
            if s_in and d_in:
                for i in range(k):
                    new_rels.append(rep(r, src=copies[r.src][i], dst=copies[r.dst][i]))
            elif s_in:
                new_rels.extend(rep(r, src=c) for c in copies[r.src])
            elif d_in:
                new_rels.extend(rep(r, dst=c) for c in copies[r.dst])
            else:
                new_rels.append(r)
        for key in ("executed", "pending", "included", "excluded"):
            if key in m0:
                lst = []
                for x in m0[key]:
                    lst.extend(copies.get(x, [x]))
                m0[key] = lst
        for key in ("elapsed", "deadlines"):          # timed marking components, by event name
            if isinstance(m0.get(key), dict):
                m0[key] = {c: v for x, v in m0[key].items() for c in copies.get(x, [x])}
        for e in members:
            for i, c in enumerate(copies[e], start=1):
                if e in roles:
                    # instance_roles: copy i of an event with role r is owned by sub-agent instance r#i
                    roles[c] = ([r if r == "main" else f"{r}#{i}" for r in roles[e]]
                                if sp.get("instance_roles") else list(roles[e]))
                labels[c] = labels.get(e, e)
            if e in unc:
                unc = [x for x in unc if x != e] + copies[e]
        for e in members:
            roles.pop(e, None)
            labels.pop(e, None)
        events, rels = new_events, new_rels
    return events, rels, m0, roles, labels, unc


def load_graph(path: str | Path) -> Graph:
    with open(path, encoding="utf-8") as f:
        return graph_from_json(json.load(f))


def save_graph(g: Graph, path: str | Path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(g.to_json(), f, indent=2)


# ------------------------------------------------------------------ reachability
@dataclass
class Reach:
    """Explicit reachable transition system of a DCR graph."""
    graph: Graph
    markings: list[Marking]
    index: dict[Marking, int]
    edges: list[list[tuple[int, int]]]  # per marking: (event index, successor id)
    parent: list[tuple[int, int] | None]  # BFS tree: (pred id, event index)
    truncated: bool = False

    def __len__(self) -> int:
        return len(self.markings)

    def path_to(self, k: int) -> list[str]:
        out: list[str] = []
        while self.parent[k] is not None:
            p, e = self.parent[k]  # type: ignore[misc]
            out.append(self.graph.event_name(e))
            k = p
        return out[::-1]

    def can_reach_accepting(self) -> list[bool]:
        """For each marking: is some accepting marking reachable from it?"""
        g = self.graph
        preds: list[list[int]] = [[] for _ in self.markings]
        for k, out in enumerate(self.edges):
            for _, s in out:
                preds[s].append(k)
        good = [g.accepting(m) for m in self.markings]
        q = deque(k for k, v in enumerate(good) if v)
        while q:
            k = q.popleft()
            for p in preds[k]:
                if not good[p]:
                    good[p] = True
                    q.append(p)
        return good


def reachable(g: Graph, start: Marking | None = None, limit: int | None = None) -> Reach:
    """BFS over reachable markings (bitmask based).  For timed graphs ticks are transitions too
    (edge label ``g.tick_idx``); clocks are capped, so the reachable set is finite."""
    s = g.m0 if start is None else start
    markings = [s]
    index = {s: 0}
    edges: list[list[tuple[int, int]]] = [[]]
    parent: list[tuple[int, int] | None] = [None]
    truncated = False
    k = 0
    n = g.n
    if g.timed:
        steps = g.step_indices()
        while k < len(markings):
            m = markings[k]
            out = edges[k]
            for i in steps:
                if not g.step_enabled(m, i):
                    continue
                nm = g.step_idx(m, i)
                j = index.get(nm)
                if j is None:
                    if limit is not None and len(markings) >= limit:
                        truncated = True
                        continue
                    j = len(markings)
                    index[nm] = j
                    markings.append(nm)
                    edges.append([])
                    parent.append((k, i))
                out.append((i, j))
            k += 1
        return Reach(g, markings, index, edges, parent, truncated)
    cond, mile, resp, incl, excl = g.conditions_of, g.milestones_of, g.responses, g.includes, g.excludes
    while k < len(markings):
        ex, re, inc = markings[k]
        out = edges[k]
        for i in range(n):
            if not (inc >> i) & 1 or cond[i] & inc & ~ex or mile[i] & inc & re:
                continue
            bit = 1 << i
            nm = _tnew(Marking, (ex | bit, (re & ~bit) | resp[i], (inc & ~excl[i]) | incl[i]))
            j = index.get(nm)
            if j is None:
                if limit is not None and len(markings) >= limit:
                    truncated = True
                    continue
                j = len(markings)
                index[nm] = j
                markings.append(nm)
                edges.append([])
                parent.append((k, i))
            out.append((i, j))
        k += 1
    return Reach(g, markings, index, edges, parent, truncated)


@dataclass
class LivenessReport:
    reach_size: int
    deadlocks: list[list[str]]       # witness runs to deadlocked markings
    livelocks: list[list[str]]       # witness runs to non-deadlocked markings with no accepting marking reachable
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return not self.deadlocks and not self.livelocks

    def to_json(self) -> dict:
        return {"ok": self.ok, "reach_size": self.reach_size, "deadlocks": self.deadlocks,
                "livelocks": self.livelocks, "truncated": self.truncated}


def liveness(g: Graph, start: Marking | None = None, limit: int | None = None,
             max_witnesses: int = 5) -> LivenessReport:
    """Deadlock: reachable non-accepting marking without enabled events.
    Livelock: reachable (non-deadlocked) marking from which no accepting marking is reachable."""
    r = reachable(g, start, limit)
    good = r.can_reach_accepting()
    dead: list[list[str]] = []
    live: list[list[str]] = []
    for k, m in enumerate(r.markings):
        if not g.accepting(m) and not r.edges[k]:
            if len(dead) < max_witnesses:
                dead.append(r.path_to(k))
        elif not good[k]:
            if len(live) < max_witnesses:
                live.append(r.path_to(k))
    return LivenessReport(len(r), dead, live, r.truncated)


def accepting_reachable(g: Graph, start: Marking) -> bool:
    r = reachable(g, start)
    return r.can_reach_accepting()[0]


def check_uncontrollable(g: Graph, limit: int | None = None) -> list[dict]:
    """Lint: an uncontrollable event must be enabled in every reachable marking where it is included."""
    if not g.uncontrollable:
        return []
    r = reachable(g, limit=limit)
    issues = []
    for u in g.uncontrollable:
        i = g.index[u]
        for k, m in enumerate(r.markings):
            if (m.inc >> i) & 1 and not g.enabled_idx(m, i):
                issues.append({"event": u, "witness": r.path_to(k), "blocking": g.blocking(m, u)})
                break
    return issues


def lint(g: Graph, limit: int | None = 200000) -> dict:
    """Static sanity checks on a spec."""
    r = reachable(g, limit=limit)
    ever_enabled = 0
    for m in r.markings:
        ever_enabled |= g.enabled_mask(m)
    lv = liveness(g, limit=limit)
    unc = check_uncontrollable(g, limit)
    dead_events = g.names(g.all_mask & ~ever_enabled)
    out = {
        "events": len(g.events),
        "relations": len(g.relations),
        "reach_size": len(r),
        "truncated": r.truncated,
        "dead_events": dead_events,
        "deadlocks": lv.deadlocks,
        "livelocks": lv.livelocks,
        "uncontrollable_issues": unc,
        "initially_accepting": g.accepting(g.m0),
        "ok": lv.ok and not unc and not dead_events,
        "timed": g.timed,
        "time_constants": g.time_constants(),
    }
    if g.timed:
        out["timing_warnings"] = timing_warnings(g)
    return out


def timing_warnings(g: Graph) -> list[str]:
    """Informational lint for timed relations (never affects ``ok``)."""
    warn: list[str] = []
    inc0 = g.m0.inc
    for r in g.relations:
        if not (r.delay or r.deadline is not None):
            continue
        what = f"delay {r.delay}" if r.type == "condition" else f"deadline {r.deadline}"
        if not (inc0 >> g.index[r.src]) & 1:
            warn.append(f"{r.type} {r.src}->{r.dst} ({what}): source initially excluded")
        if r.type == "response" and r.deadline is not None:
            # the target needs a delayed condition longer than the deadline: can only be met if already elapsed
            for c, k in g.delay_conds[g.index[r.dst]]:
                if k > r.deadline:
                    warn.append(f"response {r.src}->{r.dst} (deadline {r.deadline}) but {r.dst} needs "
                                f"{g.events[c]} executed {k} units before")
    return warn


def iter_runs(g: Graph, max_len: int) -> Iterator[list[str]]:
    """Enumerate all runs up to length ``max_len`` (exponential; tests only).  Runs of timed graphs
    contain ``'tick'``."""
    stack: list[tuple[Marking, list[str]]] = [(g.m0, [])]
    steps = g.step_indices()
    while stack:
        m, w = stack.pop()
        yield w
        if len(w) < max_len:
            for i in steps:
                if g.step_enabled(m, i):
                    stack.append((g.step_idx(m, i), w + [g.event_name(i)]))


# ------------------------------------------------------------------------- dot
_DOT_STYLE = {
    "condition": 'color="#d97706", arrowhead=dotnormal, label="->*"',
    "response": 'color="#2563eb", arrowtail=dot, dir=both, label="*->"',
    "include": 'color="#16a34a", label="+"',
    "exclude": 'color="#dc2626", label="%"',
    "milestone": 'color="#7c3aed", arrowhead=odiamond, label="<>"',
}


def to_dot(g: Graph, marking: Marking | None = None) -> str:
    m = g.m0 if marking is None else marking
    lines = [f'digraph "{g.name or "dcr"}" {{', "  rankdir=LR; node [shape=box, style=rounded];"]
    for i, e in enumerate(g.events):
        attrs = []
        label = g.labels.get(e, e)
        if e in g.roles:
            label += "\\n[" + ",".join(g.roles[e]) + "]"
        if not (m.inc >> i) & 1:
            attrs.append('style="rounded,dashed"')
        if (m.ex >> i) & 1:
            label = "(x) " + label
        if (m.re >> i) & 1:
            label = "! " + label
            attrs.append('color="#dc2626"')
        attrs.append(f'label="{label}"')
        lines.append(f'  "{e}" [{", ".join(attrs)}];')
    for r in g.relations:
        style = _DOT_STYLE[r.type]
        if r.delay:
            style = style.replace('label="->*"', f'label="->*{r.delay}"')
        if r.deadline is not None:
            style = style.replace('label="*->"', f'label="*->{r.deadline}"')
        lines.append(f'  "{r.src}" -> "{r.dst}" [{style}];')
    lines.append("}")
    return "\n".join(lines) + "\n"
