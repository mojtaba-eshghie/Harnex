"""Harness catalog, concrete actions, and the correspondence rho.

A harness H = (T, A, P, K): tool catalog T with parameter schemas and effect flags,
sub-agent definitions A (name -> tool globs), prompts P and hook configuration K.

Concrete actions: Call(principal, tool, args), Spawn(principal, agent), StopAgent(agent), End.

The correspondence rho : Act(H) -> Act(H')* is an ordered rule list (first match wins):
rename (1->1), split (1->n), merge (n->1 on a contiguous sequence), drop (1->0) and
rename_agent (sub-agent renames, applied to principals and lifecycle actions).
Unmatched actions translate to themselves (identity).
"""
from __future__ import annotations

import copy
import fnmatch
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Union

MAIN = "main"


def agent_type_of(principal: str) -> str:
    """'reviewer#2' -> 'reviewer' (instance principals are '<agent_type>#<i>', i 1-based)."""
    return principal.partition("#")[0]


def principal_matches(principal: str, pattern: str) -> bool:
    """Principal pattern semantics: glob on the principal; a pattern without '#' that names the agent type
    ('reviewer') also matches every instance 'reviewer#i'; a pattern with '#' ('reviewer#2', 'reviewer#*')
    keeps instance semantics."""
    if fnmatch.fnmatchcase(principal, pattern):
        return True
    return "#" not in pattern and "#" in principal and fnmatch.fnmatchcase(agent_type_of(principal), pattern)


def agent_index_of(principal: str) -> int | None:
    _, sep, idx = principal.partition("#")
    return int(idx) if sep and idx.isdigit() else None


# ------------------------------------------------------------------- actions
@dataclass(frozen=True)
class Call:
    tool: str
    args: dict = field(default_factory=dict, hash=False, compare=True)
    principal: str = MAIN


@dataclass(frozen=True)
class Spawn:
    agent: str
    principal: str = MAIN


@dataclass(frozen=True)
class StopAgent:
    agent: str


@dataclass(frozen=True)
class End:
    pass


Action = Union[Call, Spawn, StopAgent, End]


@dataclass(frozen=True)
class ToolResult:
    """The outcome r = (val(r), err(r)) of an admitted call (FORMAL-STATEMENTS R22): the tool's result (a JSON
    value or a text) and the harness error flag.  A status (exit or protocol code) is the top-level ``status``
    field of a JSON-object value; adapters that receive one place it there."""
    value: Any = field(default=None, hash=False, compare=True)
    error: bool = False

    def to_json(self) -> dict:
        return {"result": self.value, "error": self.error}


RESULT_KEYS = ("result", "result_text", "result_summary")


def as_result(x: Any, error: bool = False) -> "ToolResult | None":
    """None stays None (no result recorded); a ToolResult is kept; any other value becomes ToolResult(x, error)."""
    if x is None and not error:
        return None
    if isinstance(x, ToolResult):
        return x
    return ToolResult(x, bool(error))


def result_of_record(d: dict) -> "ToolResult | None":
    """The result recorded in a session-log / trace record, or None for records without one (old format).

    The fullest available field wins: ``result`` (full value), then ``result_text`` (full text, e.g. a turns side
    file), then ``result_summary`` (truncated summary of the corpus).  ``error`` is the harness error flag.  A
    record with only ``error: true`` is an error result without a value."""
    for k in RESULT_KEYS:
        if k in d:
            return ToolResult(d[k], bool(d.get("error", False)))
    if d.get("error") is True:
        return ToolResult(None, True)
    return None


def action_to_json(a: Action) -> dict:
    if isinstance(a, Call):
        return {"kind": "call", "tool": a.tool, "args": a.args, "principal": a.principal}
    if isinstance(a, Spawn):
        return {"kind": "spawn", "agent": a.agent, "principal": a.principal}
    if isinstance(a, StopAgent):
        return {"kind": "stop", "agent": a.agent}
    return {"kind": "end"}


def action_from_json(d: dict) -> Action:
    kind = d.get("kind", "call")
    if kind == "call":
        return Call(d["tool"], dict(d.get("args", {}) or {}), d.get("principal", MAIN) or MAIN)
    if kind == "spawn":
        return Spawn(d["agent"], d.get("principal", MAIN) or MAIN)
    if kind == "stop":
        return StopAgent(d["agent"])
    if kind == "end":
        return End()
    raise ValueError(f"unknown action kind {kind!r}")


def action_key(a: Action) -> str:
    """Pseudo tool name used by mapping rules: tools by name, lifecycle as spawn:<a>/stop:<a>."""
    if isinstance(a, Call):
        return a.tool
    if isinstance(a, Spawn):
        return f"spawn:{a.agent}"
    if isinstance(a, StopAgent):
        return f"stop:{a.agent}"
    return "end"


# ------------------------------------------------------------------- harness
@dataclass
class Tool:
    name: str
    params: dict[str, dict] = field(default_factory=dict)
    required: list[str] = field(default_factory=list)
    effect: str = "write"          # "none" = read-only (default tau); anything else = effectful
    description: str = ""
    result_schema: dict | None = None   # optional JSON schema of the tool's result (documentation; outcomes)

    @property
    def effectful(self) -> bool:
        return self.effect != "none"

    def to_json(self) -> dict:
        d = {"name": self.name, "effect": self.effect, "params": self.params,
             "required": self.required, "description": self.description}
        if self.result_schema is not None:
            d["result_schema"] = self.result_schema
        return d


@dataclass
class SubAgent:
    name: str
    tools: list[str] = field(default_factory=lambda: ["*"])   # globs over tool names
    description: str = ""


@dataclass
class Harness:
    name: str = ""
    version: str = ""
    tools: dict[str, Tool] = field(default_factory=dict)
    subagents: dict[str, SubAgent] = field(default_factory=dict)
    prompts: dict[str, Any] = field(default_factory=dict)
    hooks: dict[str, Any] = field(default_factory=dict)
    unknown_tools: str = "deny"   # policy for tools not in the catalog and not matched: "deny" | "tau"
    mcp_servers: list[str] = field(default_factory=list)   # strip "mcp__<server>__" for these servers
    strip_mcp_prefix: bool = False                         # strip the prefix for every MCP server

    def bare_tool_name(self, raw: str) -> str:
        """Normalise a Claude Code tool name: ``mcp__<server>__<tool>`` -> ``<tool>`` for listed servers
        (or all servers with ``strip_mcp_prefix``).  Exact catalog names always win."""
        if raw in self.tools or not raw.startswith("mcp__"):
            return raw
        parts = raw.split("__", 2)
        if len(parts) == 3 and parts[2] and (self.strip_mcp_prefix or parts[1] in self.mcp_servers):
            return parts[2]
        return raw

    def principals(self) -> list[str]:
        return [MAIN] + list(self.subagents)

    def principals_for(self, tool: str) -> list[str]:
        out = [MAIN]
        for a in self.subagents.values():
            if any(fnmatch.fnmatchcase(tool, g) for g in a.tools):
                out.append(a.name)
        return out

    def is_effectful(self, tool: str) -> bool | None:
        t = self.tools.get(tool)
        return None if t is None else t.effectful

    def to_json(self) -> dict:
        return {"name": self.name, "version": self.version,
                "tools": [t.to_json() for t in self.tools.values()],
                "subagents": [{"name": a.name, "tools": a.tools, "description": a.description}
                              for a in self.subagents.values()],
                "prompts": self.prompts, "hooks": self.hooks, "unknown_tools": self.unknown_tools,
                "mcp_servers": self.mcp_servers, "strip_mcp_prefix": self.strip_mcp_prefix}


def tool_from_json(d: dict) -> Tool:
    params = d.get("params")
    required = list(d.get("required", []))
    if params is None and "input_schema" in d:      # JSON-Schema / MCP style
        schema = d["input_schema"]
        params = schema.get("properties", {})
        required = list(schema.get("required", required))
    return Tool(d["name"], dict(params or {}), required, d.get("effect", "write"), d.get("description", ""),
                d.get("result_schema", d.get("output_schema")))


def harness_from_json(d: dict) -> Harness:
    tools_raw = d.get("tools", [])
    if isinstance(tools_raw, dict):
        tools_raw = [dict(v, name=k) for k, v in tools_raw.items()]
    tools = {t.name: t for t in map(tool_from_json, tools_raw)}
    subs_raw = d.get("subagents", [])
    if isinstance(subs_raw, dict):
        subs_raw = [dict(v, name=k) for k, v in subs_raw.items()]
    subs = {s["name"]: SubAgent(s["name"], list(s.get("tools", ["*"])), s.get("description", ""))
            for s in subs_raw}
    return Harness(d.get("name", ""), str(d.get("version", "")), tools, subs, d.get("prompts", {}),
                   d.get("hooks", {}), d.get("unknown_tools", "deny"),
                   [d["mcp_server"]] if "mcp_server" in d else list(d.get("mcp_servers", [])),
                   bool(d.get("strip_mcp_prefix", False)))


def load_harness(path: str | Path) -> Harness:
    with open(path, encoding="utf-8") as f:
        return harness_from_json(json.load(f))


# ----------------------------------------------------------- correspondence rho
def _lookup(args: Any, path: str) -> tuple[bool, Any]:
    cur = args
    for part in path.split(".") if path else []:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return False, None
    return True, cur


_MISSING = object()


def _resolve(tmpl: Any, ctx: Any) -> Any:
    if isinstance(tmpl, str):
        if tmpl.startswith("$$"):
            return tmpl[1:]
        if tmpl.startswith("$"):
            ok, v = _lookup(ctx, tmpl[1:])
            return copy.deepcopy(v) if ok else _MISSING
        return tmpl
    if isinstance(tmpl, dict):
        out = {}
        for k, v in tmpl.items():
            r = _resolve(v, ctx)
            if r is not _MISSING:
                out[k] = r
        return out
    if isinstance(tmpl, list):
        return [x for x in (_resolve(v, ctx) for v in tmpl) if x is not _MISSING]
    return copy.deepcopy(tmpl)


@dataclass
class ActionTemplate:
    """A target action of rho: tool plus argument projection.

    ``args`` maps new argument names to templates: ``"$path"`` reads the old argument (for merge
    rules ``"$i.path"`` reads the i-th old action's argument), ``"$$x"`` is the literal ``"$x"``,
    other JSON values are literals.  ``args=None`` copies the old arguments unchanged; ``keep=True``
    copies them and then applies the listed overrides."""
    tool: str
    args: dict | None = None
    keep: bool = False

    def instantiate(self, ctx_args: Any, merged_args: dict) -> dict:
        if self.args is None:
            return copy.deepcopy(merged_args)
        tmpl = dict(self.args)
        passthrough = tmpl.pop("*", None) == "*"
        if self.keep:
            base = copy.deepcopy(merged_args)
        elif passthrough:
            # pass through the old arguments that are not consumed by a "$name" key rename
            consumed = {v[1:].split(".")[0] for v in tmpl.values()
                        if isinstance(v, str) and v.startswith("$") and not v.startswith("$$")}
            base = {k: copy.deepcopy(v) for k, v in merged_args.items() if k not in consumed}
        else:
            base = {}
        base.update(_resolve(tmpl, ctx_args))
        return base

    @staticmethod
    def from_json(d: Any) -> "ActionTemplate":
        if isinstance(d, str):
            return ActionTemplate(d)
        return ActionTemplate(d["tool"], d.get("args"), bool(d.get("keep", False)))

    def to_json(self) -> dict:
        d: dict = {"tool": self.tool}
        if self.args is not None:
            d["args"] = self.args
        if self.keep:
            d["keep"] = True
        return d


@dataclass
class RhoRule:
    type: str                      # rename | split | merge | drop
    src: list[str]                 # old tool names (globs allowed for rename/split/drop; merge: exact sequence)
    dst: list[ActionTemplate]
    when: Any = None               # predicate over old args (rename/split/drop)
    principal: str = "*"
    result_carrier: Any = None     # split: target (tool name or index) that carries the recorded result (default
                                   # last); merge: source (tool name or index) whose result the merged call gets
                                   # (default last); "none": no call carries it

    def carrier_index(self) -> int | None:
        """Index of the carrier among dst (split/rename) or src (merge); None = no carrier."""
        names = self.src if self.type == "merge" else [t.tool for t in self.dst]
        c = self.result_carrier
        if not names or (isinstance(c, str) and c.lower() == "none"):
            return None
        if c is None:
            return len(names) - 1
        if isinstance(c, int) and not isinstance(c, bool):
            return c if 0 <= c < len(names) else None
        return names.index(c) if c in names else None

    def matches(self, a: Call) -> bool:
        from .mapping import eval_pred
        return (fnmatch.fnmatchcase(a.tool, self.src[0]) and principal_matches(a.principal, self.principal)
                and (self.when is None or eval_pred(self.when, a.args)))

    @staticmethod
    def from_json(d: dict) -> "RhoRule":
        t = d.get("type", d.get("kind"))
        src = d["from"] if isinstance(d["from"], list) else [d["from"]]
        to = d.get("to", [])
        if isinstance(to, str) and "args" in d:          # rule-level template: {"to": "tool", "args": {...}}
            to = {"tool": to, "args": d["args"], "keep": bool(d.get("keep", False))}
        if t == "drop":
            dst: list[ActionTemplate] = []
        elif t in ("rename", "merge"):
            if isinstance(to, list):
                raise ValueError(f"{t} rule must have a single target")
            dst = [ActionTemplate.from_json(to)]
        elif t == "split":
            dst = [ActionTemplate.from_json(x) for x in to]
        else:
            raise ValueError(f"unknown rho rule type {t!r}")
        if t != "merge" and len(src) != 1:
            raise ValueError(f"{t} rule must have a single source tool")
        rule = RhoRule(t, src, dst, d.get("when"), d.get("principal", "*"), d.get("result_carrier"))
        c = rule.result_carrier
        if c is not None and not (isinstance(c, str) and c.lower() == "none") and t != "drop" \
                and rule.carrier_index() is None:
            raise ValueError(f"{t} rule: result_carrier {c!r} names no {'source' if t == 'merge' else 'target'} "
                             f"of the rule")
        return rule

    def to_json(self) -> dict:
        d: dict = {"type": self.type, "from": self.src if self.type == "merge" else self.src[0]}
        if self.type == "split":
            d["to"] = [x.to_json() for x in self.dst]
        elif self.type != "drop":
            d["to"] = self.dst[0].to_json()
        if self.when is not None:
            d["when"] = self.when
        if self.principal != "*":
            d["principal"] = self.principal
        if self.result_carrier is not None:
            d["result_carrier"] = self.result_carrier
        return d


@dataclass
class Segment:
    """One step of a translation: old actions [start, end) became ``new``."""
    start: int
    end: int
    new: list[Action]
    rule: int | None   # index of the rho rule used (None = identity)


@dataclass
class Translation:
    actions: list[Action]
    segments: list[Segment]
    issues: list[str]
    bad: list[int] = field(default_factory=list)   # translated actions that the new harness does not have

    @property
    def ok(self) -> bool:
        return not self.issues


@dataclass
class Correspondence:
    rules: list[RhoRule] = field(default_factory=list)
    agent_renames: dict[str, str] = field(default_factory=dict)

    @staticmethod
    def from_json(rules: list[dict] | dict) -> "Correspondence":
        if isinstance(rules, dict) and "compose" in rules:
            return ComposedCorrespondence([Correspondence.from_json(p) for p in rules["compose"]])
        if len(rules) == 1 and rules[0].get("type") == "compose":
            return ComposedCorrespondence([Correspondence.from_json(p) for p in rules[0]["parts"]])
        rs, ren = [], {}
        for d in rules:
            if d.get("type", d.get("kind")) == "rename_agent":
                ren[d["from"]] = d["to"]
            else:
                rs.append(RhoRule.from_json(d))
        return Correspondence(rs, ren)

    def to_json(self) -> list[dict]:
        out = [r.to_json() for r in self.rules]
        out += [{"type": "rename_agent", "from": k, "to": v} for k, v in self.agent_renames.items()]
        return out

    def _agent(self, name: str) -> str:
        base, sep, idx = name.partition("#")            # instance principals "type#i" keep their index
        return self.agent_renames.get(base, base) + sep + idx

    def translate_action(self, a: Action) -> tuple[list[Action], int | None]:
        """rho on a single action (merge rules are not applied here)."""
        if isinstance(a, Spawn):
            return [Spawn(self._agent(a.agent), self._agent(a.principal))], None
        if isinstance(a, StopAgent):
            return [StopAgent(self._agent(a.agent))], None
        if isinstance(a, End):
            return [a], None
        p = self._agent(a.principal)
        for k, r in enumerate(self.rules):
            if r.type == "merge":
                continue
            if r.matches(a):
                return [Call(t.tool, t.instantiate(a.args, a.args), p) for t in r.dst], k
        return [Call(a.tool, copy.deepcopy(a.args), p)], None

    def _try_merge(self, w: list[Action], i: int) -> tuple[list[Action], int, int] | None:
        best = None
        for k, r in enumerate(self.rules):
            if r.type != "merge":
                continue
            n = len(r.src)
            seg = w[i:i + n]
            if len(seg) < n or not all(isinstance(x, Call) for x in seg):
                continue
            calls: list[Call] = seg  # type: ignore[assignment]
            if len({c.principal for c in calls}) != 1:
                continue
            if not all(fnmatch.fnmatchcase(c.tool, s) for c, s in zip(calls, r.src)):
                continue
            if not principal_matches(calls[0].principal, r.principal):
                continue
            if r.when is not None:
                from .mapping import eval_pred
                if not eval_pred(r.when, {str(j): c.args for j, c in enumerate(calls)}):
                    continue
            if best is None or n > best[2]:
                merged: dict = {}
                for c in calls:
                    merged.update(copy.deepcopy(c.args))
                ctx = {str(j): c.args for j, c in enumerate(calls)}
                t = r.dst[0]
                args = t.instantiate(ctx, merged)
                best = ([Call(t.tool, args, self._agent(calls[0].principal))], k, n)
        return best

    def translate(self, w: list[Action], new_harness: Harness | None = None) -> Translation:
        """rho(w): left-to-right, longest merge first, otherwise per-action rules."""
        out: list[Action] = []
        segs: list[Segment] = []
        issues: list[str] = []
        bad: list[int] = []
        i = 0
        while i < len(w):
            m = self._try_merge(w, i)
            if m is not None:
                new, k, n = m
                segs.append(Segment(i, i + n, new, k))
                out.extend(new)
                i += n
                continue
            new, k = self.translate_action(w[i])
            segs.append(Segment(i, i + 1, new, k))
            out.extend(new)
            i += 1
        if new_harness is not None:
            for k, a in enumerate(out):
                if isinstance(a, Call) and a.tool not in new_harness.tools \
                        and new_harness.unknown_tools != "tau":
                    issues.append(f"translated action #{k} uses tool {a.tool!r} not in new harness")
                    bad.append(k)
                if isinstance(a, (Spawn, StopAgent)) and agent_type_of(a.agent) not in new_harness.subagents:
                    issues.append(f"translated action #{k} refers to unknown sub-agent {a.agent!r}")
                    bad.append(k)
        return Translation(out, segs, issues, bad)

    def translate_results(self, w: list[Action], results: list | None,
                          new_harness: Harness | None = None) -> tuple[Translation, list]:
        """rho over (call, result) pairs: the translation of :meth:`translate` plus the result of every translated
        action.  The result of a translated call is the recorded result of the original call; in a split it is
        carried by ``result_carrier`` (default: the last call), in a merge the merged call gets the result of the
        ``result_carrier`` source (default: the last one); the other calls carry no result (None)."""
        tr = self.translate(w, new_harness)
        return tr, self._carry(tr, results if results is not None else [None] * len(w))

    def translate_history(self, w: list[Action], results: list | None, times: list | None,
                          new_harness: Harness | None = None) -> tuple[Translation, list, list]:
        """rho over a recorded history: :meth:`translate_results` plus the time of every translated call.

        ``times[k]`` is the pair (time of the decision that admitted old call k, time of its result or None).  The
        result is (translation, results of the translated calls, times of the translated calls).  The times follow
        :meth:`_carry_times`; they are the only place where the time of a translated call is defined."""
        res = list(results) if results is not None else [None] * len(w)
        tms = list(times) if times is not None else [(None, None)] * len(w)
        tr = self.translate(w, new_harness)
        return tr, self._carry(tr, res), self._carry_times(tr, tms)

    def _carry_times(self, tr: Translation, times: list) -> list:
        """Times of the translated calls, per segment of the translation.

        * A single old call (time c, result time r) translated to b_1..b_n whose result is carried by b_j: the
          calls b_1..b_j take c, the carried result takes r, and the calls after b_j take r (they follow the result
          in the translated history).  Without a carried result every b_i takes c.
        * A merge window translated to one call: the call takes the time of the LAST call of the window, and its
          carried result takes the result time of the carrier source, but not earlier than the call."""
        def later(a, b):
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                return max(a, b)
            return b if b is not None else a

        out: list = []
        for sg in tr.segments:
            n = len(sg.new)
            if n == 0:
                continue
            rule = self.rules[sg.rule] if sg.rule is not None and sg.rule < len(self.rules) else None
            if sg.end - sg.start > 1 or (rule is not None and rule.type == "merge"):
                tc = times[sg.end - 1][0]
                c = rule.carrier_index() if rule is not None and rule.type == "merge" else sg.end - 1 - sg.start
                trs = times[sg.start + c][1] if c is not None and sg.start + c < sg.end else None
                trs = later(tc, trs) if trs is not None else None
                out += [(tc, trs if k == n - 1 else None) for k in range(n)]
                continue
            tc, trs = times[sg.start]
            c = n - 1 if rule is None else rule.carrier_index()
            for k in range(n):
                if c is None or k < c:
                    out.append((tc, None))
                elif k == c:
                    out.append((tc, trs))
                else:
                    out.append((later(tc, trs), None))
        return out

    def _carry(self, tr: Translation, results: list) -> list:
        out: list = []
        for sg in tr.segments:
            n = len(sg.new)
            if sg.rule is None:
                out += [results[sg.end - 1] if k == n - 1 else None for k in range(n)]
                continue
            r = self.rules[sg.rule]
            c = r.carrier_index()
            if r.type == "merge":
                res = results[sg.start + c] if c is not None and sg.start + c < sg.end else None
                out += [res if k == n - 1 else None for k in range(n)]
            else:
                res = results[sg.start]
                out += [res if k == c else None for k in range(n)]
        return out


class ComposedCorrespondence(Correspondence):
    """rho_n o ... o rho_1 (Thm 6): translate with each part in turn.

    ``rules`` / ``agent_renames`` expose the first part (which is what matches *old* actions; used by the
    O2 vector generator)."""

    def __init__(self, parts: list[Correspondence]) -> None:
        flat: list[Correspondence] = []
        for p in parts:
            flat.extend(p.parts if isinstance(p, ComposedCorrespondence) else [p])
        super().__init__(list(flat[0].rules) if flat else [], dict(flat[0].agent_renames) if flat else {})
        self.parts = flat

    def translate_action(self, a: Action) -> tuple[list[Action], int | None]:
        acts: list[Action] = [a]
        rule: int | None = None
        for k, p in enumerate(self.parts):
            tr = p.translate(acts)
            if k == 0 and tr.segments:
                rule = tr.segments[0].rule
            acts = tr.actions
        return acts, rule

    def translate(self, w: list[Action], new_harness: Harness | None = None) -> Translation:
        cur = list(w)
        first: Translation | None = None
        for k, p in enumerate(self.parts):
            tr = p.translate(cur, new_harness if k == len(self.parts) - 1 else None)
            first = first or tr
            cur = tr.actions
            last = tr
        if not self.parts:
            return Translation(cur, [Segment(i, i + 1, [a], None) for i, a in enumerate(cur)], [])
        # per-segment view (exact unless a later part merges across first-part segments)
        segs: list[Segment] = []
        flat: list[Action] = []
        assert first is not None
        for sg in first.segments:
            acts = sg.new
            for p in self.parts[1:]:
                acts = p.translate(acts).actions
            segs.append(Segment(sg.start, sg.end, acts, sg.rule))
            flat.extend(acts)
        if flat != cur:
            segs = [Segment(0, len(w), cur, None)]
        return Translation(cur, segs, last.issues, list(last.bad))

    def translate_results(self, w: list[Action], results: list | None,
                          new_harness: Harness | None = None) -> tuple[Translation, list]:
        tr = self.translate(w, new_harness)
        cur, res = list(w), list(results) if results is not None else [None] * len(w)
        for p in self.parts:
            t, res = p.translate_results(cur, res)
            cur = t.actions
        return tr, res

    def translate_history(self, w: list[Action], results: list | None, times: list | None,
                          new_harness: Harness | None = None) -> tuple[Translation, list, list]:
        tr = self.translate(w, new_harness)
        cur = list(w)
        res = list(results) if results is not None else [None] * len(w)
        tms = list(times) if times is not None else [(None, None)] * len(w)
        for p in self.parts:
            t, res, tms = p.translate_history(cur, res, tms)
            cur = t.actions
        return tr, res, tms

    def _agent(self, name: str) -> str:
        for p in self.parts:
            name = p._agent(name)
        return name

    def to_json(self) -> list[dict]:
        return [{"type": "compose", "parts": [p.to_json() for p in self.parts]}]
