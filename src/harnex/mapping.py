"""Mapping mu : Act(H) -> E + {tau} (the interpretation) and coverage analysis (O1).

Rules (ordered, first match wins)::

    {"tool": <glob>, "principal": <glob, default "*">, "when": <predicate>, "event": <E> | "tau",
     "phase": "pre" | "post"}

Predicates (total: never raise; comparisons on absent or ill-typed arguments are false)::

    {"op": "eq"|"neq"|"lt"|"le"|"gt"|"ge"|"prefix"|"regex", "arg": <path>, "value": v}
    {"op": "in", "arg": <path>, "values": [v, ...]}
    {"op": "exists", "arg": <path>}
    {"op": "and"|"or", "preds": [p, ...]}      {"op": "not", "pred": p}      true | false

``path`` is a dotted path into the JSON arguments.  ``regex`` uses ``re.fullmatch``.

Default when no rule matches: deny (fail-closed) for effectful catalog tools; tau for tools
marked ``effect: none``; for tools outside the catalog ``harness.unknown_tools`` decides
(default deny); spawn/stop lifecycle actions default to tau.

Post-call rules (tool outcomes), key ``post_rules`` (ordered, first match wins, no match =
tau)::

    {"tool": <glob>, "principal": <glob>, "when": <argument predicate>, "result": <result predicate>,
     "event": <outcome event> | "tau"}

Result predicates (total) over a :class:`~harnex.harness.ToolResult`::

    {"op": "error"} / {"op": "error", "value": false}       the harness error flag
    {"op": "status", "values": [v, ...]}                     status in {...}
    {"op": <comparison>|"in"|"exists", "path": <path>, ...}  JSON path into the result value (as for arguments)
    {"op": "text", "regex": <re>}                            re.search on the result text
    and / or / not / true / false

The abstraction alpha over (call, result) pairs emits the pre-call event and then the outcome event.  The
legacy form ``"phase": "post"`` inside ``rules`` (uncontrollable event recorded from the call alone, no result)
is kept unchanged; a mapping must not mix it with ``post_rules``.
"""
from __future__ import annotations

import fnmatch
import itertools
import json
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

from .harness import (Action, Call, End, Harness, Spawn, StopAgent, Tool, ToolResult, _lookup, action_key,
                      agent_index_of, agent_type_of, as_result, principal_matches)

TAU = "tau"
DENY = "deny"                      # explicit forbidden target of a pre-call rule (the formal record's bottom)
DENY_ALIASES = ("deny", "forbidden")
COMPARISONS = ("eq", "neq", "lt", "le", "gt", "ge", "prefix", "regex")
OPS = COMPARISONS + ("in", "exists", "and", "or", "not")
RESULT_OPS = ("error", "status", "text")


class MappingError(ValueError):
    pass


# ---------------------------------------------------------------- predicates
def _is_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _same_kind(a: Any, b: Any) -> bool:
    if _is_num(a) and _is_num(b):
        return True
    return type(a) is type(b)


def validate_pred(p: Any) -> None:
    if isinstance(p, bool):
        return
    if not isinstance(p, dict) or "op" not in p:
        raise MappingError(f"malformed predicate {p!r}")
    op = p["op"]
    if op not in OPS:
        raise MappingError(f"unknown predicate op {op!r}")
    if op in ("and", "or"):
        if not isinstance(p.get("preds"), list):
            raise MappingError(f"{op} needs a 'preds' list")
        for q in p["preds"]:
            validate_pred(q)
    elif op == "not":
        validate_pred(p.get("pred"))
    else:
        if not isinstance(p.get("arg"), str):
            raise MappingError(f"{op} needs a string 'arg'")
        if op == "in" and not isinstance(p.get("values"), list):
            raise MappingError("in needs a 'values' list")
        if op in COMPARISONS and "value" not in p:
            raise MappingError(f"{op} needs a 'value'")
        if op == "regex":
            try:
                re.compile(p["value"])
            except (re.error, TypeError) as exc:
                raise MappingError(f"bad regex {p['value']!r}: {exc}") from None


def eval_pred(p: Any, args: Any) -> bool:
    """Evaluate a predicate on JSON arguments (total)."""
    if p is None or p is True:
        return True
    if p is False:
        return False
    op = p["op"]
    if op == "and":
        return all(eval_pred(q, args) for q in p["preds"])
    if op == "or":
        return any(eval_pred(q, args) for q in p["preds"])
    if op == "not":
        return not eval_pred(p["pred"], args)
    ok, x = _lookup(args, p["arg"])
    if op == "exists":
        return ok
    if not ok:
        return False
    if op == "in":
        return any(_same_kind(x, v) and x == v for v in p["values"])
    v = p["value"]
    try:
        if op == "eq":
            return _same_kind(x, v) and x == v
        if op == "neq":
            return not (_same_kind(x, v) and x == v)
        if op in ("lt", "le", "gt", "ge"):
            if not ((_is_num(x) and _is_num(v)) or (isinstance(x, str) and isinstance(v, str))):
                return False
            return {"lt": x < v, "le": x <= v, "gt": x > v, "ge": x >= v}[op]
        if op == "prefix":
            return isinstance(x, str) and isinstance(v, str) and x.startswith(v)
        if op == "regex":
            return isinstance(x, str) and re.fullmatch(v, x) is not None
    except (TypeError, re.error):
        return False
    return False


def atoms(p: Any) -> list[dict]:
    """All atomic sub-predicates (those with an 'arg' path)."""
    if not isinstance(p, dict):
        return []
    if p["op"] in ("and", "or"):
        return [a for q in p["preds"] for a in atoms(q)]
    if p["op"] == "not":
        return atoms(p["pred"])
    return [p]


# ------------------------------------------------------------ result predicates
def _norm_path(path: str) -> str:
    """'$.a.b' / '$a.b' / 'a.b' -> 'a.b'; '$' or '' = the whole result value."""
    if path.startswith("$"):
        path = path[1:]
    return path[1:] if path.startswith(".") else path


def validate_result_pred(p: Any) -> None:
    if isinstance(p, bool):
        return
    if not isinstance(p, dict) or "op" not in p:
        raise MappingError(f"malformed result predicate {p!r}")
    op = p["op"]
    if op in ("and", "or"):
        if not isinstance(p.get("preds"), list):
            raise MappingError(f"{op} needs a 'preds' list")
        for q in p["preds"]:
            validate_result_pred(q)
    elif op == "not":
        validate_result_pred(p.get("pred"))
    elif op == "error":
        if not isinstance(p.get("value", True), bool):
            raise MappingError("error: 'value' must be a boolean")
    elif op == "status":
        if not isinstance(p.get("values"), list):
            raise MappingError("status needs a 'values' list")
    elif op == "text":
        try:
            re.compile(p["regex"])
        except (KeyError, re.error, TypeError) as exc:
            raise MappingError(f"text needs a valid 'regex': {exc}") from None
    elif op in COMPARISONS + ("in", "exists"):
        if "arg" in p:
            raise MappingError(f"result predicate {op} uses 'path' (arguments go in 'when'): {p!r}")
        if not isinstance(p.get("path"), str):
            raise MappingError(f"result predicate {op} needs a string 'path'")
        validate_pred({**{k: v for k, v in p.items() if k != "path"}, "arg": _norm_path(p["path"])})
    else:
        raise MappingError(f"unknown result predicate op {op!r}")


def canonical_json(value: Any) -> str:
    """Canonical serialisation of a JSON value (sorted keys, no insignificant whitespace)."""
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def result_text(value: Any) -> str:
    """txt(r) of FORMAL-STATEMENTS R22: the text itself, or the canonical serialisation of the JSON value."""
    return value if isinstance(value, str) else canonical_json(value)


def result_status(res: ToolResult) -> tuple[bool, Any]:
    """(defined, st(r)): the top-level field ``status`` of a JSON-object result value (R22); undefined otherwise.
    Adapters that receive an exit or protocol code place it there."""
    v = res.value
    if isinstance(v, dict) and "status" in v:
        return True, v["status"]
    return False, None


def eval_result_pred(p: Any, res: ToolResult) -> bool:
    """Evaluate a result predicate (total: never raises)."""
    if p is None or p is True:
        return True
    if p is False:
        return False
    op = p["op"]
    if op == "and":
        return all(eval_result_pred(q, res) for q in p["preds"])
    if op == "or":
        return any(eval_result_pred(q, res) for q in p["preds"])
    if op == "not":
        return not eval_result_pred(p["pred"], res)
    if op == "error":
        return bool(res.error) == bool(p.get("value", True))
    if op == "status":
        ok, st = result_status(res)
        return ok and any(_same_kind(st, v) and st == v for v in p["values"])
    if op == "text":
        try:
            return re.search(p["regex"], result_text(res.value)) is not None
        except (re.error, TypeError):
            return False
    q = {k: v for k, v in p.items() if k != "path"}
    q["arg"] = _norm_path(p["path"])
    return eval_pred(q, res.value)        # absent path -> false (also for neq), as for arguments


def result_atoms(p: Any) -> list[dict]:
    """All atomic sub-predicates of a result predicate."""
    if not isinstance(p, dict):
        return []
    if p["op"] in ("and", "or"):
        return [a for q in p["preds"] for a in result_atoms(q)]
    if p["op"] == "not":
        return result_atoms(p["pred"])
    return [p]


# ---------------------------------------------------------------------- rules
@dataclass
class Rule:
    tool: str
    event: str
    principal: str = "*"
    when: Any = None
    phase: str = "pre"

    def matches(self, key: str, principal: str, args: Any) -> bool:
        return (fnmatch.fnmatchcase(key, self.tool) and principal_matches(principal, self.principal)
                and eval_pred(self.when, args))

    def to_json(self) -> dict:
        d: dict = {"tool": self.tool, "event": self.event}
        if self.principal != "*":
            d["principal"] = self.principal
        if self.when is not None:
            d["when"] = self.when
        if self.phase != "pre":
            d["phase"] = self.phase
        return d


@dataclass
class PostRule:
    """A post-call rule: (tool, principal, argument predicate, result predicate) -> outcome event | tau."""
    tool: str
    event: str
    principal: str = "*"
    when: Any = None
    result: Any = None

    def matches_call(self, key: str, principal: str, args: Any) -> bool:
        return (fnmatch.fnmatchcase(key, self.tool) and principal_matches(principal, self.principal)
                and eval_pred(self.when, args))

    def matches(self, key: str, principal: str, args: Any, res: ToolResult) -> bool:
        return self.matches_call(key, principal, args) and eval_result_pred(self.result, res)

    @property
    def unconditional(self) -> bool:
        """Matches every call of its tool pattern (any principal, any arguments, any result)."""
        return self.when is None and self.result is None and self.principal == "*"

    def to_json(self) -> dict:
        d: dict = {"tool": self.tool}
        if self.principal != "*":
            d["principal"] = self.principal
        if self.when is not None:
            d["when"] = self.when
        if self.result is not None:
            d["result"] = self.result
        d["event"] = self.event
        return d


def _instantiate(event: str, k: int, instance: str, what: str = "rule") -> "MapResult":
    """The target of rule #k for principal ``instance`` (event templates {i} / {agent})."""
    if event == TAU:
        return MapResult("tau", None, k, f"{what} #{k} maps to tau")
    if event == DENY:
        return MapResult("deny", None, k, f"{what} #{k} forbids this call", explicit=True)
    if "{" in event:
        idx = agent_index_of(instance)
        if idx is None:
            return MapResult("deny", None, k, f"{what} #{k}: event template {event!r} needs an "
                                              f"instance principal '<agent_type>#<i>' (got {instance!r})")
        try:
            ev = event.format(i=idx, agent=agent_type_of(instance))
        except (KeyError, IndexError, ValueError):
            return MapResult("deny", None, k, f"{what} #{k}: bad event template {event!r}")
        return MapResult("event", ev, k, f"{what} #{k} (instance {instance})")
    return MapResult("event", event, k, f"{what} #{k}")


@dataclass
class MapResult:
    kind: str                 # "event" | "tau" | "deny" | "end"
    event: str | None = None
    rule: int | None = None   # index of matching rule, None = default
    reason: str = ""
    explicit: bool = False    # deny: an explicit forbidden target ("event": "deny"), not a fail-closed default

    @property
    def is_event(self) -> bool:
        return self.kind == "event"


@dataclass
class AlphaResult:
    events: list[str]
    positions: list[int]          # index in the concrete trace of each abstract event
    denied: list[int]             # indices of actions with no admissible mapping
    outcome: list[bool] = field(default_factory=list)   # per event: an outcome event (from a post rule)?

    @property
    def ok(self) -> bool:
        return not self.denied


@dataclass
class Mapping:
    rules: list[Rule] = field(default_factory=list)
    name: str = ""
    version: str = ""
    post_rules: list[PostRule] = field(default_factory=list)   # post-call rules (tool outcomes)

    @staticmethod
    def from_json(d: dict | list) -> "Mapping":
        if isinstance(d, list):
            d = {"rules": d}
        rules = []
        for r in d.get("rules", []):
            if "tool" not in r or "event" not in r:
                raise MappingError(f"rule needs 'tool' and 'event': {r!r}")
            if r.get("when") is not None:
                validate_pred(r["when"])
            phase = r.get("phase", "pre")
            if phase not in ("pre", "post"):
                raise MappingError(f"bad phase {phase!r}")
            ev = r["event"]
            if ev in DENY_ALIASES:
                if phase == "post":
                    raise MappingError(f"a post rule cannot forbid (results cannot be refused): {r!r}")
                ev = DENY                     # canonical forbidden target
            rules.append(Rule(r["tool"], ev, r.get("principal", "*"), r.get("when"), phase))
        post = []
        for r in d.get("post_rules", []) or []:
            if not isinstance(r, dict) or "tool" not in r or "event" not in r:
                raise MappingError(f"post rule needs 'tool' and 'event': {r!r}")
            if r["event"] in ("deny", "forbidden"):
                raise MappingError(f"a post rule cannot forbid (results cannot be refused): {r!r}")
            if r.get("when") is not None:
                validate_pred(r["when"])
            if r.get("result") is not None:
                validate_result_pred(r["result"])
            post.append(PostRule(r["tool"], r["event"], r.get("principal", "*"), r.get("when"), r.get("result")))
        m = Mapping(rules, d.get("name", ""), str(d.get("version", "")), post)
        if post and any(r.phase == "post" for r in rules):
            raise MappingError("a mapping with 'post_rules' must not also use legacy 'phase: post' rules")
        both = sorted(m.call_events() & m.outcome_events())
        if both:
            raise MappingError(f"call events and outcome events must be disjoint (R22); both: {both}")
        return m

    def to_json(self) -> dict:
        d = {"name": self.name, "version": self.version, "rules": [r.to_json() for r in self.rules]}
        if self.post_rules:
            d["post_rules"] = [r.to_json() for r in self.post_rules]
        return d

    def events(self) -> set[str]:
        """Concrete target events (templated events such as ``R.{i}.review`` are excluded)."""
        return {r.event for r in self.rules if r.event not in (TAU, DENY) and "{" not in r.event}

    def call_events(self) -> set[str]:
        """E_call: concrete targets of pre-call rules (tau and the forbidden target excluded)."""
        return {r.event for r in self.rules if r.phase == "pre" and r.event not in (TAU, DENY)
                and "{" not in r.event}

    def outcome_events(self) -> set[str]:
        """E_out: concrete targets of post-call rules."""
        return {r.event for r in self.post_rules if r.event != TAU and "{" not in r.event}

    @property
    def reads_results(self) -> bool:
        """The interpretation records something when a call returns: it has post-call rules, in the current
        format (``post_rules``) or as legacy ``phase: post`` rules among ``rules``."""
        return bool(self.post_rules) or any(r.phase == "post" for r in self.rules)

    def is_outcome_event(self, e: str) -> bool:
        return e in self.outcome_events() or any("{" in r.event and _template_regex(r.event).fullmatch(e)
                                                 for r in self.post_rules)

    def post_rules_for(self, tool: str) -> list[tuple[int, PostRule]]:
        return [(k, r) for k, r in enumerate(self.post_rules) if fnmatch.fnmatchcase(tool, r.tool)]

    def post_mu(self, a: Action, result: Any, harness: Harness | None = None) -> MapResult:
        """mu_post(a, r): the target of the first post rule matching the call and its result; tau if none does
        (never forbidden).  ``result`` None (no result recorded) gives tau with reason 'no result'."""
        res = as_result(result)
        if res is None:
            return MapResult("tau", reason="no result")
        if not isinstance(a, Call):
            return MapResult("tau", reason="lifecycle action has no result")
        for k, r in enumerate(self.post_rules):
            if r.matches(a.tool, a.principal, a.args, res):
                m = _instantiate(r.event, k, a.principal, "post rule")
                return m if m.kind != "deny" else MapResult("tau", None, k, m.reason + " (read as tau)")
        return MapResult("tau", reason="no post rule")

    def interpret_result(self, call: Call, result: Any, harness: Harness | None = None) -> str | None:
        """The outcome event of ``call`` with ``result``, or None (tau)."""
        r = self.post_mu(call, result, harness)
        return r.event if r.kind == "event" else None

    def mu(self, a: Action, harness: Harness | None = None, phase: str = "pre") -> MapResult:
        if isinstance(a, End):
            return MapResult("end", reason="end is checked by the accepting condition")
        key = action_key(a)
        if isinstance(a, Call):
            principal, args = a.principal, a.args
            instance = principal
        elif isinstance(a, Spawn):
            principal, args = a.principal, {"agent": a.agent}
            instance = a.agent
        else:
            assert isinstance(a, StopAgent)
            principal, args = a.agent, {"agent": a.agent}
            instance = a.agent
        for k, r in enumerate(self.rules):
            if r.phase == phase and r.matches(key, principal, args):
                if r.event == TAU:
                    return MapResult("tau", None, k, f"rule #{k} maps to tau")
                if r.event == DENY:
                    return MapResult("deny", None, k, f"rule #{k} forbids this call", explicit=True)
                if "{" in r.event:
                    idx = agent_index_of(instance)
                    if idx is None:
                        return MapResult("deny", None, k, f"rule #{k}: event template {r.event!r} needs an "
                                                          f"instance principal '<agent_type>#<i>' (got {instance!r})")
                    try:
                        ev = r.event.format(i=idx, agent=agent_type_of(instance))
                    except (KeyError, IndexError, ValueError):
                        return MapResult("deny", None, k, f"rule #{k}: bad event template {r.event!r}")
                    return MapResult("event", ev, k, f"rule #{k} (instance {instance})")
                return MapResult("event", r.event, k, f"rule #{k}")
        if phase == "post":
            return MapResult("tau", reason="no post rule")
        if not isinstance(a, Call):
            return MapResult("tau", reason="lifecycle action without rule")
        tool = harness.tools.get(a.tool) if harness is not None else None
        if tool is not None:
            if not tool.effectful:
                return MapResult("tau", reason="read-only tool (effect: none)")
            return MapResult("deny", reason=f"no mapping rule for effectful tool {a.tool!r} (fail-closed)")
        if harness is not None and harness.unknown_tools == "tau":
            return MapResult("tau", reason="tool not in catalog; unknown_tools=tau")
        return MapResult("deny", reason=f"tool {a.tool!r} not in catalog and unmapped (fail-closed)")

    def alpha(self, w: Sequence[Action], harness: Harness | None = None,
              results: Sequence[Any] | None = None) -> AlphaResult:
        """alpha_mu over actions, or over (action, result) pairs when ``results`` is given (aligned with ``w``;
        None = no result recorded / no outcome step): each call contributes its pre-call event, then the outcome
        event of its result (each erased when tau).  Without ``results`` (or with all None) the word is the
        pre-call word of the original definition."""
        evs, pos, denied, out = [], [], [], []
        for k, a in enumerate(w):
            r = self.mu(a, harness)
            if r.kind == "event":
                assert r.event is not None
                evs.append(r.event)
                pos.append(k)
                out.append(False)
            elif r.kind == "deny":
                denied.append(k)
                continue
            res = results[k] if results is not None and k < len(results) else None
            if res is not None and self.post_rules:
                o = self.post_mu(a, res, harness)
                if o.kind == "event":
                    assert o.event is not None
                    evs.append(o.event)
                    pos.append(k)
                    out.append(True)
        return AlphaResult(evs, pos, denied, out)

    def rules_for(self, tool: str) -> list[tuple[int, Rule]]:
        return [(k, r) for k, r in enumerate(self.rules) if r.phase == "pre" and fnmatch.fnmatchcase(tool, r.tool)]


def load_mapping(path: str | Path) -> Mapping:
    with open(path, encoding="utf-8") as f:
        return Mapping.from_json(json.load(f))


# ----------------------------------------------------- argument vector generation
_ABSENT = object()


def _random_value(schema: dict, rng: random.Random) -> Any:
    t = schema.get("type", "string")
    if isinstance(t, list):
        t = t[0]
    if "enum" in schema:
        return rng.choice(schema["enum"])
    if t == "boolean":
        return rng.choice([True, False])
    if t == "integer":
        return rng.randint(-5, 1000)
    if t == "number":
        return round(rng.uniform(-5, 1000), 2)
    if t == "array":
        return []
    if t == "object":
        return {}
    return "".join(rng.choice("abcdefghijklmnopqrstuvwxyz/-_.") for _ in range(rng.randint(0, 8)))


def _default_value(schema: dict) -> Any:
    t = schema.get("type", "string")
    if isinstance(t, list):
        t = t[0]
    if "enum" in schema:
        return schema["enum"][0]
    return {"boolean": False, "integer": 0, "number": 0, "array": [], "object": {}}.get(t, "")


def _gen_regex(nodes, pick: int, extra: int, depth: int = 0) -> list[str] | None:
    """Strings for a parsed regex (``re._parser`` node list): repeats take their minimum (+ ``extra``, capped by the
    maximum), branches/char sets take alternative ``pick`` (mod the number of alternatives).  None if a construct is
    not supported (look-arounds, back-references)."""
    import re._constants as C  # noqa: PLC0415 - private but stable in CPython 3.11+
    out = [""]
    for op, av in nodes:
        if op is C.LITERAL:
            parts = [chr(av)]
        elif op is C.NOT_LITERAL:
            parts = ["x" if chr(av) != "x" else "y"]
        elif op is C.ANY:
            parts = ["x"]
        elif op is C.IN:
            parts = [_class_char(av, pick)]
            if parts[0] is None:
                return None
        elif op in (C.MAX_REPEAT, C.MIN_REPEAT, getattr(C, "POSSESSIVE_REPEAT", None)):
            lo, hi, sub = av
            n = lo + extra if hi is C.MAXREPEAT or lo + extra <= hi else hi
            sub_s = _gen_regex(sub, pick, extra, depth + 1)
            if sub_s is None:
                return None
            parts = [sub_s[0] * n]
        elif op is C.SUBPATTERN:
            sub_s = _gen_regex(av[-1], pick, extra, depth + 1)
            if sub_s is None:
                return None
            parts = sub_s
        elif op is C.BRANCH:
            alts = av[1]
            sub_s = _gen_regex(alts[pick % len(alts)], pick, extra, depth + 1)
            if sub_s is None:
                return None
            parts = sub_s
        elif op is C.AT:
            parts = [""]
        elif op is C.CATEGORY:
            parts = [_cat_char(av)]
        else:
            return None
        out = [o + p for o in out for p in parts[:1]]
    return out


def _cat_char(cat) -> str:
    n = str(cat)
    if "NOT_DIGIT" in n:
        return "a"
    if "DIGIT" in n:
        return "0"
    if "NOT_SPACE" in n:
        return "a"
    if "SPACE" in n:
        return " "
    if "NOT_WORD" in n:
        return " "
    return "a"


def _class_char(items, pick: int) -> str | None:
    import re._constants as C  # noqa: PLC0415
    neg = any(op is C.NEGATE for op, _ in items)
    cands: list[str] = []
    for op, av in items:
        if op is C.LITERAL:
            cands.append(chr(av))
        elif op is C.RANGE:
            cands += [chr(av[0]), chr(av[1])]
        elif op is C.CATEGORY:
            cands.append(_cat_char(av))
    if not neg:
        return cands[pick % len(cands)] if cands else None
    for c in "xa0Z_ -#":
        if not re.fullmatch("[" + "".join(re.escape(x) for x in cands) + "]", c) if cands else True:
            return c
    return None


def regex_samples(rx: str) -> tuple[list[str], list[str]]:
    """(matching, non-matching) sample strings for ``re.fullmatch(rx, s)``, built from the parsed pattern (minimal
    repeats, one more repetition, each branch / class alternative) and checked; either list may be empty when no
    sample could be constructed (look-arounds, back-references, contradictory patterns)."""
    try:
        import re._parser as P  # noqa: PLC0415
        tree = P.parse(rx)
    except (re.error, ImportError, TypeError):
        return [], []
    cands: list[str] = []
    for pick in range(4):
        for extra in (0, 1, 2):
            g = _gen_regex(list(tree), pick, extra)
            if g:
                cands += g
    match, seen = [], set()
    for s in cands:
        if s not in seen:
            seen.add(s)
            try:
                if re.fullmatch(rx, s):
                    match.append(s)
            except re.error:
                pass
    nonmatch = []
    for s in ["", "#", " ", "zz@@~"] + [m + "\x00#" for m in match[:1]] + ["\x00" + m for m in match[:1]] + \
            [m[:-1] for m in match[:1] if m]:
        try:
            if not re.fullmatch(rx, s) and s not in nonmatch:
                nonmatch.append(s)
        except re.error:
            pass
    return match[:4], nonmatch[:2]


def _outside(consts: list[Any]) -> str:
    """A string outside every given constant (and not a prefix-extension of one)."""
    s = "__harnex_other__"
    while s in consts:
        s += "_"
    return s


def _candidates_from_atoms(ats: list[dict]) -> list[Any]:
    out: list[Any] = []
    strs: list[Any] = []
    nums: list[Any] = []
    for a in ats:
        op = a["op"]
        vals = a.get("values", []) if op == "in" else ([a["value"]] if "value" in a else [])
        for v in vals:
            if op == "regex" and isinstance(v, str):
                m, n = regex_samples(v)        # one matching and one non-matching sample (or more)
                out += m + n
                continue
            out.append(v)
            if _is_num(v):
                nums.append(v)
                out += [v - 1, v + 1, v - 0.5, v + 0.5]
            elif isinstance(v, str):
                strs.append(v)
                if op == "prefix":
                    out += [v + "x", "x" + v, v[:-1]]
                else:
                    out += [v + "_other"]
    if strs:
        out.append(_outside(strs))             # outside every eq / in / not-in constant set
    if nums:
        out += [min(nums) - 1, max(nums) + 1]
    return out


def unexercisable_regex(ats: list[dict]) -> list[str]:
    """Regex atoms for which no matching sample could be constructed."""
    return [a["value"] for a in ats if a.get("op") == "regex" and isinstance(a.get("value"), str)
            and not regex_samples(a["value"])[0]]


@dataclass
class VectorSet:
    vectors: list[dict]
    exhaustive: bool
    warnings: list[str]


def arg_vectors(tool: Tool, preds: Iterable[Any], extra_constants: dict[str, list[Any]] | None = None,
                max_vectors: int = 4096, samples: int = 64, seed: int = 0) -> VectorSet:
    """Argument vectors for ``tool`` that exercise every predicate atom.

    Exhaustive iff every parameter that some predicate observes has a finite domain in the schema
    (``enum`` or ``boolean``) and the product fits in ``max_vectors``; otherwise the observed
    infinite parameters are sampled (predicate constants, boundary values, random values) and a
    warning is returned."""
    rng = random.Random(seed)
    extra_constants = extra_constants or {}
    by_param: dict[str, list[dict]] = {}
    for p in preds:
        for a in atoms(p):
            by_param.setdefault(a["arg"].split(".")[0], []).append(a)
    params = dict(tool.params)
    for name in list(by_param) + list(extra_constants):
        params.setdefault(name, {})          # observed but undeclared argument
    exhaustive = True
    warnings: list[str] = []
    domains: dict[str, list[Any]] = {}
    for name, schema in params.items():
        observed = name in by_param or name in extra_constants
        optional = name not in tool.required
        t = schema.get("type")
        if "enum" in schema or t == "boolean":
            dom = list(schema["enum"]) if "enum" in schema else [True, False]
        elif not observed:
            dom = [_ABSENT] if optional else [_default_value(schema)]
            domains[name] = dom
            continue
        else:
            exhaustive = False
            warnings.append(f"{tool.name}.{name}: infinite domain observed by predicates; sampled")
            for rx in unexercisable_regex(by_param.get(name, [])):
                warnings.append(f"{tool.name}.{name}: no matching sample constructed for regex {rx!r}; "
                                f"rules guarded by it may be unexercised (sampled)")
            nested = any("." in a["arg"] for a in by_param.get(name, []))
            dom = [] if nested else _candidates_from_atoms(by_param.get(name, []))
            dom += list(extra_constants.get(name, []))
            if nested:
                dom += _nested_candidates(name, by_param[name])
            dom += [_random_value(schema, rng) for _ in range(4)]
        if optional:
            dom.append(_ABSENT)
        # de-duplicate preserving order (JSON-equality)
        seen, uniq = set(), []
        for v in dom:
            key = "<absent>" if v is _ABSENT else json.dumps(v, sort_keys=True, default=str)
            if key not in seen:
                seen.add(key)
                uniq.append(v)
        domains[name] = uniq
    names = list(domains)
    total = 1
    for n in names:
        total *= max(1, len(domains[n]))
    if total <= max_vectors:
        combos: Iterable[tuple] = itertools.product(*(domains[n] for n in names))
        vecs = [_mk(names, c) for c in combos]
    else:
        exhaustive = False
        warnings.append(f"{tool.name}: {total} combinations > {max_vectors}; random sample")
        vecs = [_mk(names, tuple(rng.choice(domains[n]) for n in names)) for _ in range(max_vectors)]
    if not exhaustive:
        for _ in range(samples):
            vecs.append(_mk(names, tuple(rng.choice(domains[n]) for n in names)))
    return VectorSet(vecs, exhaustive, warnings)


def _nested_candidates(name: str, ats: list[dict]) -> list[Any]:
    out: list[Any] = [{}]
    for a in ats:
        path = a["arg"].split(".")[1:]
        for v in _candidates_from_atoms([a]) or [""]:
            d: Any = v
            for part in reversed(path):
                d = {part: d}
            out.append(d)
    return out


def _mk(names: list[str], combo: tuple) -> dict:
    return {n: v for n, v in zip(names, combo) if v is not _ABSENT}


# --------------------------------------------------------------------- O1
@dataclass
class ToolCoverage:
    tool: str
    principal: str
    covered: bool
    exhaustive: bool
    vectors: int
    events: list[str]
    witness: dict | None = None      # an argument vector with no non-tau event
    witness_result: str = ""

    def to_json(self) -> dict:
        return dict(self.__dict__)


@dataclass
class CoverageReport:
    ok: bool
    exhaustive: bool
    tools: list[ToolCoverage]
    warnings: list[str]
    unknown_events: list[str]

    def to_json(self) -> dict:
        return {"ok": self.ok, "exhaustive": self.exhaustive, "warnings": self.warnings,
                "unknown_events": self.unknown_events,
                "uncovered": [t.to_json() for t in self.tools if not t.covered],
                "tools_checked": len(self.tools)}


def instance_principals(mapping: Mapping, harness: Harness, tool: str) -> list[str]:
    """Runtime principals that can call ``tool``: 'main' and sub-agent instances '<type>#<i>'.

    For each sub-agent type the indices named in rule principal patterns ('reviewer#2') are enumerated,
    plus index 1 and one index beyond the largest named one (a representative of every further instance)."""
    out = [MAIN_PRINCIPAL]
    for p in harness.principals_for(tool)[1:]:
        named = set()
        for r in mapping.rules:
            base, sep, idx = r.principal.partition("#")
            if sep and idx.isdigit() and fnmatch.fnmatchcase(p, base):
                named.add(int(idx))
        top = max(named | {1})
        out += [f"{p}#{i}" for i in sorted(named | {1, top + 1})]
    return out


MAIN_PRINCIPAL = "main"


def coverage(mapping: Mapping, harness: Harness, events: Iterable[str] | None = None,
             max_vectors: int = 4096, samples: int = 64, seed: int = 0) -> CoverageReport:
    """O1: every effectful tool of the harness maps to a non-tau event of the graph for all
    argument values and all principals that can call it."""
    ev_set = set(events) if events is not None else None
    unknown = sorted(e for e in mapping.events() if ev_set is not None and e not in ev_set)
    results: list[ToolCoverage] = []
    warnings: list[str] = []
    exhaustive = True
    for tool in harness.tools.values():
        if not tool.effectful:
            continue
        rules = mapping.rules_for(tool.name)
        vs = arg_vectors(tool, [r.when for _, r in rules if r.when is not None], None,
                         max_vectors, samples, seed)
        exhaustive &= vs.exhaustive
        warnings += vs.warnings
        for p in instance_principals(mapping, harness, tool.name):
            evs: set[str] = set()
            witness, wres = None, ""
            for args in vs.vectors:
                r = mapping.mu(Call(tool.name, args, p), harness)
                if r.kind == "event" and (ev_set is None or r.event in ev_set):
                    evs.add(r.event)  # type: ignore[arg-type]
                elif r.kind == "deny" and r.explicit:
                    pass                    # an explicit forbidden target covers the call (it is decided: denied)
                elif witness is None:
                    witness = args
                    wres = r.reason if r.kind != "event" else f"unknown event {r.event!r}"
            results.append(ToolCoverage(tool.name, p, witness is None, vs.exhaustive, len(vs.vectors),
                                        sorted(evs), witness, wres))
    ok = all(t.covered for t in results) and not unknown
    return CoverageReport(ok, exhaustive, results, sorted(set(warnings)), unknown)



# ------------------------------------------------------------------ realizability lint
def _template_regex(ev: str) -> "re.Pattern[str]":
    parts = re.split(r"(\{i\}|\{agent\})", ev)
    rx = "".join(r"\d+" if x == "{i}" else (r".+" if x == "{agent}" else re.escape(x)) for x in parts)
    return re.compile(rx)


def unrealizable_events(mapping: Mapping, harness: Harness, graph) -> list[str]:
    """Events of the graph that no harness action can produce: not the target of any (pre or post) mapping
    rule whose tool pattern matches a catalog tool (or a spawn:/stop: pseudo-tool of a declared sub-agent),
    and not declared ``external`` in the spec.  Such events cannot be executed by the concrete agent, so a
    graph-level path to acceptance through them (O4) need not be realisable."""
    names = list(harness.tools)
    lifecycle = [f"{k}:{a}" for a in harness.subagents for k in ("spawn", "stop")]
    realised: set[str] = set(getattr(graph, "external", []))
    for r in list(mapping.rules) + list(mapping.post_rules):
        if r.event in (TAU, DENY):
            continue
        if not any(fnmatch.fnmatchcase(t, r.tool) for t in names) and \
                not any(fnmatch.fnmatchcase(t, r.tool) or fnmatch.fnmatchcase(t + "#1", r.tool) for t in lifecycle):
            continue
        if "{" in r.event:
            rx = _template_regex(r.event)
            realised.update(e for e in graph.events if rx.fullmatch(e))
        else:
            realised.add(r.event)
    return [e for e in graph.events if e not in realised]


# ------------------------------------------------------------------ outcome-enabledness lint (R23)
def _has_glob(s: str) -> bool:
    return any(c in s for c in "*?[")


def _principal_candidates(mapping: Mapping, harness: Harness | None, tool: str) -> list[str]:
    cands = (instance_principals(mapping, harness, tool) if harness is not None and tool in harness.tools
             else [MAIN_PRINCIPAL])
    for r in list(mapping.rules) + list(mapping.post_rules):
        if not _has_glob(r.principal) and r.principal not in cands:
            cands.append(r.principal)
    return cands


def _conjuncts(p: Any) -> list[tuple[bool, dict]]:
    """Top-level conjuncts of a predicate as (positive, atom); only plain atoms, ``and`` and ``not exists``."""
    if not isinstance(p, dict):
        return []
    if p["op"] == "and":
        return [c for q in p["preds"] for c in _conjuncts(q)]
    if p["op"] == "not" and isinstance(p.get("pred"), dict) and p["pred"].get("op") == "exists":
        return [(False, p["pred"])]
    if p["op"] in ("or", "not"):
        return []
    return [(True, p)]


def when_contradictory(p: Any, q: Any) -> bool:
    """Syntactic contradiction of two argument predicates (used to pair pre and post rules in the outcome lint):
    some argument path is constrained by both to different ``eq`` constants, by ``eq`` against an ``in`` set that
    does not contain the constant, or by ``exists`` against ``not exists``.  Anything else: not contradictory
    (conservative)."""
    a, b = _conjuncts(p), _conjuncts(q)
    for pos1, x in a:
        for pos2, y in b:
            if x.get("arg") != y.get("arg") or x.get("arg") is None:
                continue
            o1, o2 = x["op"], y["op"]
            if pos1 and pos2:
                if o1 == "eq" and o2 == "eq" and not (_same_kind(x["value"], y["value"])
                                                       and x["value"] == y["value"]):
                    return True
                for e, s in ((x, y), (y, x)):
                    if e["op"] == "eq" and s["op"] == "in" and not any(_same_kind(e["value"], v) and e["value"] == v
                                                                       for v in s["values"]):
                        return True
            elif o1 == "exists" and o2 == "exists" and pos1 != pos2:
                return True
    return False


def outcome_rule_pairs(mapping: Mapping, harness: Harness | None) -> list[dict]:
    """The (pre-call target, outcome target) pairs of the stronger rule-pair condition of R23: for every pre-call
    rule and every post-call rule that can match a call of the same tool and principal, the target of the first
    (None = tau) and of the second.  An internal (tau) pre rule and the default internal reading of an unmatched
    read-only call (or of a non-catalog tool with ``unknown_tools: tau``) count as tau.  Rules after an
    unconditional rule of the same tool are unreachable and skipped.  Tools: the catalog plus the literal tool
    names of post rules."""
    tools = list(harness.tools) if harness is not None else []
    tools += [r.tool for r in mapping.post_rules if not _has_glob(r.tool) and r.tool not in tools]
    acc: dict[tuple, dict] = {}
    for t in tools:
        posts: list[tuple[int, PostRule]] = []
        for k, r in mapping.post_rules_for(t):
            posts.append((k, r))
            if r.unconditional:
                break
        if not posts:
            continue
        pres: list[tuple[int | None, str, str]] = []          # (rule index, principal pattern, event)
        stopped = False
        for k, r in mapping.rules_for(t):
            pres.append((k, r.principal, r.event))
            if r.when is None and r.principal == "*":
                stopped = True
                break
        if not stopped:
            if harness is not None and t in harness.tools:
                default_tau = not harness.tools[t].effectful
            else:
                default_tau = harness is not None and harness.unknown_tools == "tau"
            if default_tau:
                pres.append((None, "*", TAU))
        cands = _principal_candidates(mapping, harness, t)
        whens = {k: r.when for k, r in mapping.rules_for(t)}
        for kp, pp, ep in pres:
            for ko, ro in posts:
                if ro.event == TAU:
                    continue
                if kp is not None and when_contradictory(whens.get(kp), ro.when):
                    continue                  # no call satisfies both argument predicates
                for c in cands:
                    if not (principal_matches(c, pp) and principal_matches(c, ro.principal)):
                        continue
                    pre = _instantiate(ep, kp if kp is not None else -1, c)
                    out = _instantiate(ro.event, ko, c, "post rule")
                    if pre.kind == "deny" or out.kind != "event":
                        continue
                    key = (pre.event, out.event)
                    d = acc.setdefault(key, {"pre_event": pre.event, "outcome_event": out.event, "tools": [],
                                             "principals": [], "pre_rules": [], "post_rules": []})
                    for f, v in (("tools", t), ("principals", c), ("pre_rules", kp), ("post_rules", ko)):
                        if v not in d[f]:
                            d[f].append(v)
    return list(acc.values())


def outcome_lint(mapping: Mapping, harness: Harness | None, graph, limit: int | None = 200000) -> dict:
    """``harnex lint --outcomes``: the outcome-enabledness invariant of R23, checked from M0 over reach(G) with
    the rule-pair condition (no enumeration of arguments or results).  For every pair (e, o) of
    :func:`outcome_rule_pairs`: in every reachable marking N where e is enabled, o is enabled in exec(N, e); for
    e = tau, o is enabled in every reachable N.  (Time steps preserve enabledness, R23 (i), so no time closure is
    needed.)  One violation (shortest witness) is reported per pair."""
    from .dcr import reachable
    pairs = outcome_rule_pairs(mapping, harness)
    out: dict = {"ok": True, "pairs": pairs, "violations": [], "warnings": [], "reach_size": 0, "truncated": False}
    if not mapping.post_rules:
        return out
    shared = sorted(mapping.call_events() & mapping.outcome_events())
    if shared:
        out["warnings"].append(f"events targeted by both pre and post rules: {shared}")
    if not pairs:
        out["warnings"].append("post rules match no catalog tool")
        return out
    r = reachable(graph, limit=limit)
    out["reach_size"], out["truncated"] = len(r), r.truncated
    for p in pairs:
        e, o = p["pre_event"], p["outcome_event"]
        base = {k: p[k] for k in ("pre_event", "outcome_event", "tools", "principals")}
        if o not in graph.index:
            out["violations"].append(dict(base, reason=f"outcome event {o!r} is not an event of the graph"))
            continue
        if e is not None and e not in graph.index:
            out["warnings"].append(f"pre-call event {e!r} of {p['tools']} is not an event of the graph "
                                   f"(such calls are denied fail-closed)")
            continue
        for k, m in enumerate(r.markings):
            if e is not None:
                if not graph.enabled(m, e):
                    continue
                m1, wit = graph.execute(m, e), r.path_to(k) + [e]
            else:
                m1, wit = m, r.path_to(k)
            if not graph.enabled(m1, o):
                out["violations"].append(dict(base, witness=wit, blocking=graph.blocking(m1, o),
                                              reason=f"outcome event {o!r} not enabled after "
                                                     + (f"call event {e!r}" if e else "an internal call")))
                break
    out["ok"] = not out["violations"]
    return out


# ------------------------------------------------------------------ sampled results (O2 fallback)
def _regex_sample(rx: str) -> str:
    """A string that contains a match of ``rx`` when the regex is simple enough (else a best effort)."""
    m = regex_samples(rx)[0]
    if m:
        return m[0]
    s = rx.strip("^$")
    s = re.sub(r"\\(.)", r"\1", s)
    s = re.sub(r"\(\?[a-zA-Z]+\)", "", s)
    for cand in (s, s.split("|")[0], rx):
        try:
            if re.search(rx, cand):
                return cand
        except re.error:
            break
    return s


def result_vectors(preds: Iterable[Any], max_results: int = 256, seed: int = 0) -> list[ToolResult]:
    """Sampled results exercising the atoms of the given result predicates (constants, neighbours, absent
    values, error flags, texts that match the regexes); used when O2 with results cannot be decided
    syntactically (R25)."""
    rng = random.Random(seed)
    ats = [a for p in preds for a in result_atoms(p)]
    values: list[Any] = [None, {}, ""]
    combo: dict = {}
    for a in ats:
        op = a["op"]
        if op == "status":
            vals = list(a["values"])
            values += [{"status": v} for v in vals] + [{"status": "__other__"}]
            if vals:
                combo["status"] = vals[0]
        elif op == "text":
            s = _regex_sample(a["regex"])
            values += [s, {"message": s}, "x" + s + "x"]
        elif op not in ("error",):
            path = _norm_path(a["path"])
            cands = _candidates_from_atoms([dict(a, arg=path)]) or [True, 0, "x"]
            cands += [None, "__other__"]
            for v in cands:
                if path == "":
                    values.append(v)
                    continue
                d: Any = v
                for part in reversed(path.split(".")):
                    d = {part: d}
                values.append(d)
            if path and "." not in path:
                combo.setdefault(path, cands[0])
    if combo:
        values.append(dict(combo))
    errs = [False, True]
    out: list[ToolResult] = []
    seen: set[str] = set()
    for v in values:
        for e in errs:
            key = canonical_json([v, e])
            if key not in seen:
                seen.add(key)
                out.append(ToolResult(v, e))
    if len(out) > max_results:
        out = rng.sample(out, max_results)
    return out
