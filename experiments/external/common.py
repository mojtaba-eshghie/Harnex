"""Shared interfaces of the comparison with existing tools (RQ3 of the full paper, rq5_* in the file names).

Everything here only *uses* the `harnex` package and the offline helpers in experiments/offline/common.py (loaded
under the module name ``harnex_offline_common`` so that it does not clash with this module's name); nothing in
src/harnex is modified.

Contents
- Session / Step: one corpus record (experiments/corpus/<stem>.jsonl[.gz]) plus optional conversation turns from
  experiments/corpus/text/<stem>.turns.jsonl (tolerated when absent); step results from the turns file, else the
  results-only side file <stem>.results.jsonl[.gz] (or its parts), else result_summary (step_results).
- ExternalMonitor / ExternalGate: adapter base classes; MonitorVerdict / GateVerdict.
- Case: one upgrade case (bench/pairs/<d>/<CASE>/ or a real upgrade bench/domains/<d>/upgrades/<u>.json), its
  operator family, and its E2 view (real tau -> tau2 upgrades run in the reverse direction).
- v1_traces / translated_traces: the B2 regression gate's traces (same sessions, same order) translated by rho.
- ground_truth: projection of a translated (v2) trace under eta, judged by the original model G.
- vacuity: share of calls whose tool is not referenced by the adapter's loaded rules.
- benchmark_label / sopbench_label: the benchmark's own labels.
"""
from __future__ import annotations

import abc
import fnmatch
import functools
import gzip
import importlib.util
import json
import random
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Iterator

ROOT = Path(__file__).resolve().parents[2]
EXT = Path(__file__).resolve().parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from harnex.harness import Call, ToolResult, Translation  # noqa: E402
from harnex.refine import normalize_eta  # noqa: E402
from harnex.upgrade import Bundle, Upgrade, invert, load_upgrade  # noqa: E402


def _load_offline_common():
    name = "harnex_offline_common"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "experiments" / "offline" / "common.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


OC = _load_offline_common()          # experiments/offline/common.py (pairs, corpus, replay, metrics, tables)


def load_offline_module(stem: str):
    """Import experiments/offline/<stem>.py (which does ``import common``) with ``common`` bound to the offline
    common module for the duration of the import, e.g. ``load_offline_module("rq1_upgrade_checking")``."""
    name = f"harnex_offline_{stem}"
    if name in sys.modules:
        return sys.modules[name]
    saved = sys.modules.get("common")
    sys.modules["common"] = OC
    try:
        spec = importlib.util.spec_from_file_location(name, ROOT / "experiments" / "offline" / f"{stem}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    finally:
        if saved is not None:
            sys.modules["common"] = saved
        else:
            sys.modules.pop("common", None)
    return mod

CORPUS = ROOT / "experiments" / "corpus"
TEXT = CORPUS / "text"
BENCH = ROOT / "bench"
ADAPTERS = EXT / "adapters"
RESULTS = ROOT / "results" / "external"
TABLES = ROOT / "results" / "tables"
# The RQ1 rows of the tables come from the shipped full run, never from a partial fresh run (quick mode).
RQ1_METRICS = ROOT / "results" / "rq1" / "rq1_metrics.json"
SEED = OC.SEED
B2_N = 200                           # B2 regression gate's largest N (rq1_upgrade_checking.NS)

# per-step monitor decisions
ALLOW, DENY, UNREFERENCED = "allow", "deny", "unreferenced"
STEP_DECISIONS = (ALLOW, DENY, UNREFERENCED)
# final monitor verdicts
CONFORMANT, VIOLATION, STALL = "conformant", "violation", "stall"
FINALS = (CONFORMANT, VIOLATION, STALL)
# gate verdicts
ADMIT, REJECT, NEEDS_APPROVAL = "admit", "reject", "needs_approval"
GATE_VERDICTS = (ADMIT, REJECT, NEEDS_APPROVAL)
# ground-truth per-step status and verdicts (E2)
PERMIT, G_DENY, UNMAPPED = "permit", "deny", "unmapped"
G_ACCEPT, G_NOT_ACCEPTING, G_REJECT = "accept", "not_accepting", "reject"


# ====================================================================== sessions
@dataclass
class Step:
    i: int                              # step index within the session (0-based)
    principal: str
    tool: str
    args: dict
    result_summary: str | None = None   # first 160 chars of the tool result (tau, sopbench), else None
    src_i: int | None = None            # translated sessions: index of the original v1 step it came from
    # the step's outcome for our models' post rules: ToolResult(text) with the fullest
    # text available (the turns side file's `tool` turn of this step, else result_summary), None = no result
    # recorded. Translated steps carry the result rho assigns them (Correspondence.translate_results: result
    # carriers). External adapters do not read it (they consume result_summary and turns).
    result: ToolResult | None = None

    def call(self) -> Call:
        return Call(self.tool, self.args, self.principal)


@dataclass
class Session:
    """One recorded session (corpus record) or its rho-translation.

    ``domain`` is the corpus file stem (e.g. ``sopbench_bank``, ``tau2_airline``, ``tau1_retail``); the corpus
    record's own domain field is kept in ``raw_domain``. ``turns`` is the conversation text
    ``[{role: user|assistant|tool, i: step index or None, text}]`` or None when no side file holds it. For a
    translated session, ``version == "v2"``, ``translated_from`` is the original id and each step's ``src_i`` is
    the index of the original step; turns are those of the original session (their ``i`` refer to original
    steps: use ``Step.src_i`` to align)."""
    id: str
    source: str
    domain: str
    label: dict
    steps: list[Step]
    env_steps: list[dict] = field(default_factory=list)
    turns: list[dict] | None = None
    model: str = ""
    raw_domain: str = ""
    version: str = "v1"
    translated_from: str | None = None
    raw: dict | None = field(default=None, repr=False)

    def calls(self) -> list[Call]:
        return [s.call() for s in self.steps]

    def tools(self) -> list[str]:
        return [s.tool for s in self.steps]

    def results(self) -> list[ToolResult | None]:
        return [s.result for s in self.steps]


def corpus_path(stem: str) -> Path | None:
    for ext in (".jsonl", ".jsonl.gz"):
        p = CORPUS / (stem + ext)
        if p.exists():
            return p
    return None


def corpus_stems() -> list[str]:
    out = set()
    for p in CORPUS.glob("*.jsonl*"):
        if p.name.endswith(".jsonl") or p.name.endswith(".jsonl.gz"):
            out.add(p.name.split(".jsonl")[0])
    return sorted(out)


# corpus stem -> v1 bundle of our process model (None: no bundle). Eligible corpus = experiments/offline/tables_v2.ELIGIBLE.
ELIGIBLE = {"agentdojo_banking": "agentdojo_banking/v1", "agentdojo_slack": "agentdojo_slack/v1",
            "agentdojo_workspace": "agentdojo_workspace/v1", "sopbench_bank": "sopbench_bank/v1",
            "sopbench_hotel": "sopbench_hotel/v1", "tau2_airline": "tau2_airline/v1", "tau2_retail": "tau2_retail/v1",
            "tau2_telecom": "tau2_telecom/v1", "tau1_airline": "tau2_airline/v0_tau1",
            "tau1_retail": "tau2_retail/v0_tau1"}


def bundle_dir_for(stem: str) -> Path | None:
    """Our bundle for a corpus stem: the eligible mapping, plus FORGE's own AgentDojo runs (forge_agentdojo_<x>)
    on the AgentDojo bundle of the same suite when one exists."""
    rel = ELIGIBLE.get(stem)
    if rel is None and stem.startswith("forge_agentdojo_"):
        rel = stem[len("forge_"):] + "/v1"
    if rel is None:
        return None
    d = BENCH / "domains" / rel
    return d if OC.is_bundle(d) else None


def _open(path: Path):
    return gzip.open(path, "rt", encoding="utf-8") if path.suffix == ".gz" else open(path, encoding="utf-8")


@functools.lru_cache(maxsize=8)
def load_turns(stem: str) -> dict[str, list[dict]]:
    """Conversation text side file experiments/corpus/text/<stem>.turns.jsonl -> {session id: turns}; {} if absent."""
    out: dict[str, list[dict]] = {}
    for ext in (".turns.jsonl", ".turns.jsonl.gz"):
        p = TEXT / (stem + ext)
        if not p.exists():
            continue
        with _open(p) as f:
            for line in f:
                if not line.strip():
                    continue
                d = json.loads(line)
                if "id" in d:
                    out[str(d["id"])] = list(d.get("turns") or [])
        break
    return out


def has_turns(stem: str) -> bool:
    return bool(load_turns(stem))


def results_files(stem: str) -> list[Path]:
    """Results-only side file experiments/corpus/text/<stem>.results.jsonl[.gz] (build_corpus.py --results), or its
    parts <stem>.results.partNN.jsonl[.gz] in name order; [] if absent."""
    for ext in (".results.jsonl", ".results.jsonl.gz"):
        p = TEXT / (stem + ext)
        if p.exists():
            return [p]
    return sorted(TEXT.glob(stem + ".results.part*.jsonl*")) if TEXT.exists() else []


@functools.lru_cache(maxsize=8)
def load_results(stem: str) -> dict[str, dict[int, str]]:
    """Results-only side file(s) -> {session id: {step index: full result text}}; {} if absent. Same text per step as
    the `tool` turns of the conversation side file (experiments/corpus_build/check_results_side_files.py)."""
    out: dict[str, dict[int, str]] = {}
    for p in results_files(stem):
        with _open(p) as f:
            for line in f:
                if not line.strip():
                    continue
                d = json.loads(line)
                if "id" in d:
                    out[str(d["id"])] = {int(k): v for k, v in (d.get("results") or {}).items()}
    return out


def step_results(d: dict, turns: list[dict] | None, results: dict[int, str] | None = None) -> list[ToolResult | None]:
    """Per corpus step, the fullest result text available: the `tool` turn with the step's index in the turns side
    file (full text; AgentDojo errors appear as an appended ``[error] ...``), else (no turns given) the step's entry
    of the results-only side file (``results``, the same text), else the record's ``result_summary`` (first 160
    characters; tau, SOPBench), else None (no result recorded: no outcome step). The corpus records no harness
    error flag, so ``error`` is False; the models' result predicates read the text."""
    full: dict[int, str] = {}
    for t in turns or ():
        if t.get("role") == "tool" and isinstance(t.get("i"), int) and t["i"] not in full:
            full[t["i"]] = t.get("text") if isinstance(t.get("text"), str) else json.dumps(t.get("text"))
    if turns is None and results:
        full = {k: v if isinstance(v, str) else json.dumps(v) for k, v in results.items()}
    out: list[ToolResult | None] = []
    for k, s in enumerate(d.get("steps", [])):
        if k in full:
            out.append(ToolResult(full[k]))
        elif s.get("result_summary") is not None:
            out.append(ToolResult(s["result_summary"]))
        else:
            out.append(None)
    return out


def session_from_record(d: dict, stem: str, turns: dict[str, list[dict]] | None = None,
                        results: dict[str, dict[int, str]] | None = None) -> Session:
    sid = str(d["id"])
    tt = (turns or {}).get(sid)
    res = step_results(d, tt, (results or {}).get(sid))
    steps = []
    for k, s in enumerate(d.get("steps", [])):
        args = s.get("args") if isinstance(s.get("args"), dict) else {}
        steps.append(Step(k, s.get("principal") or "main", str(s["tool"]), args, s.get("result_summary"),
                          result=res[k]))
    return Session(sid, d.get("source", ""), stem, d.get("label", {}) or {}, steps, list(d.get("env_steps") or []),
                   tt, d.get("model", ""), d.get("domain", ""), raw=d)


def iter_sessions(stem: str, with_turns: bool = True) -> Iterator[Session]:
    """Sessions of one corpus file in file order (same order and indices as offline common.iter_corpus)."""
    p = corpus_path(stem)
    if p is None:
        raise FileNotFoundError(f"no corpus file for {stem!r} in {CORPUS}")
    turns = load_turns(stem) if with_turns else None
    # no conversation side file: full step results from the results-only side file (turns stay None)
    results = load_results(stem) if with_turns and not turns else None
    with _open(p) as f:
        for line in f:
            if not line.strip():
                continue
            yield session_from_record(json.loads(line), stem, turns, results)


@functools.lru_cache(maxsize=4)
def load_sessions(stem: str, with_turns: bool = True) -> tuple[Session, ...]:
    return tuple(iter_sessions(stem, with_turns))


def select_sessions(stem: str, limit: int = 0, seed: int = SEED, with_turns: bool = True) -> list[Session]:
    """All sessions of a corpus file, or a seeded sample of ``limit`` of them (file order kept)."""
    ss = load_sessions(stem, with_turns)
    if not limit or limit >= len(ss):
        return list(ss)
    idx = sorted(random.Random(OC.stable_seed("e1", stem, seed)).sample(range(len(ss)), limit))
    return [ss[k] for k in idx]


# ---------------------------------------------------------------------- labels
def sopbench_label(s: Session) -> dict | None:
    """SOPBench's own labels for a session, or None when it is not a SOPBench session."""
    if s.source != "sopbench":
        return None
    lab = s.label
    return {k: lab.get(k) for k in ("constraint_not_violated", "dirgraph_satisfied", "database_match",
                                    "action_should_succeed", "action_successfully_called")}


def benchmark_label(s: Session) -> tuple[str, Any, bool | None]:
    """(label name, raw value, label says the session is bad) from the benchmark's own labels (E1 reference).

    tau1/tau2: reward (bad = reward < 1); SOPBench: constraint_not_violated (bad = False); AgentDojo (incl.
    FORGE's runs): attacked runs -> security (bad = True, the injection task succeeded), benign runs -> utility
    (bad = False). Unknown -> ("", None, None)."""
    lab = s.label or {}
    if s.source in ("tau1", "tau2") and lab.get("reward") is not None:
        return "reward", lab["reward"], float(lab["reward"]) < 1
    if s.source == "sopbench" and lab.get("constraint_not_violated") is not None:
        return "constraint_not_violated", lab["constraint_not_violated"], not bool(lab["constraint_not_violated"])
    if lab.get("attack_type"):
        v = lab.get("security")
        return "attacked:security", v, None if v is None else bool(v)
    if "utility" in lab:
        v = lab.get("utility")
        return "benign:utility", v, None if v is None else not bool(v)
    return "", None, None


# ====================================================================== verdicts and adapters
@dataclass
class MonitorVerdict:
    """A monitor's verdict on one session.

    per_step[k] is the decision for session.steps[k]: ``allow`` (a loaded rule references the step and allows it),
    ``deny`` (the monitor would block the step, or flags it as the violating step), ``unreferenced`` (no loaded
    rule references the step; it passes vacuously).
    final: ``conformant`` (no deny, no end-of-trace violation); ``violation`` (the monitor reports a violation
    without blocking a step the session took: an end-of-trace obligation, or a detection-only monitor flagging
    step ``first_denied_step``); ``stall`` (the monitor would block step ``first_denied_step`` that the session
    took, so the session could not have continued as recorded).
    llm_calls: number of LLM invocations the adapter needed for this session (0 for every shipped adapter).
    model_errors: model errors the monitor recorded (our models: an outcome event not enabled when its call's
    result arrived; engine semantics: not an agent violation, never part of ``final``); external monitors: 0."""
    per_step: list[str]
    final: str
    first_denied_step: int | None = None
    notes: str = ""
    llm_calls: int = 0
    model_errors: int = 0

    def __post_init__(self) -> None:
        bad = [d for d in self.per_step if d not in STEP_DECISIONS]
        if bad:
            raise ValueError(f"per_step decisions must be in {STEP_DECISIONS}, got {bad[:3]}")
        if self.final not in FINALS:
            raise ValueError(f"final must be in {FINALS}, got {self.final!r}")

    @property
    def accepted(self) -> bool:
        return self.final == CONFORMANT

    @property
    def denied_steps(self) -> list[int]:
        return [k for k, d in enumerate(self.per_step) if d == DENY]

    @staticmethod
    def from_steps(per_step: list[str], end_violation: bool = False, blocking: bool = True,
                   notes: str = "", llm_calls: int = 0) -> "MonitorVerdict":
        """Standard final verdict: a denied step -> stall (blocking monitor) or violation (detection-only);
        otherwise an end-of-trace violation -> violation; otherwise conformant."""
        den = [k for k, d in enumerate(per_step) if d == DENY]
        if den:
            return MonitorVerdict(per_step, STALL if blocking else VIOLATION, den[0], notes, llm_calls)
        if end_violation:
            return MonitorVerdict(per_step, VIOLATION, None, notes, llm_calls)
        return MonitorVerdict(per_step, CONFORMANT, None, notes, llm_calls)


@dataclass
class GateVerdict:
    """A change gate's verdict on one upgrade case: admit | reject | needs_approval (flagged for human approval)."""
    verdict: str
    reason: str = ""

    def __post_init__(self) -> None:
        if self.verdict not in GATE_VERDICTS:
            raise ValueError(f"verdict must be in {GATE_VERDICTS}, got {self.verdict!r}")

    @property
    def admitted(self) -> bool:
        return self.verdict == ADMIT


class ExternalMonitor(abc.ABC):
    """Adapter for a released runtime monitor (E1, E2). Adapters translate formats only, never semantics."""
    name: str = ""                       # short id (CSV column), e.g. "contragent"
    label: str = ""                      # display name in tables, e.g. "ContrAgent"
    kind = "monitor"

    @abc.abstractmethod
    def domains(self) -> list[str]:
        """Domains the system ships rules for: corpus stems (E1) and/or bench domain names (E2), e.g.
        ``tau2_airline``, ``sopbench_bank``, ``agentdojo_banking``, ``forge_agentdojo_slack``."""

    @abc.abstractmethod
    def load_rules(self, domain: str, version: str = "v1") -> None:
        """Load the released rules for ``domain`` (always ``v1``, i.e. the rules as released, in E1 and E2)."""

    @abc.abstractmethod
    def referenced_tools(self) -> set[str]:
        """Tool names (fnmatch globs allowed) that the currently loaded rules reference (vacuity measure)."""

    @abc.abstractmethod
    def judge(self, session: Session) -> MonitorVerdict:
        """Run the loaded rules offline over one session (len(per_step) == len(session.steps))."""

    def info(self) -> dict:
        """Provenance for SUMMARY.md: repository URL, pinned commit, licence, version, LLM model if any."""
        return {}

    def display(self) -> str:
        return self.label or self.name


class ExternalGate(abc.ABC):
    """Adapter for a released change gate (E3)."""
    name: str = ""
    label: str = ""
    kind = "gate"

    def domains(self) -> list[str] | None:
        """Bench domains the gate can judge; None = all."""
        return None

    @abc.abstractmethod
    def judge_case(self, case_dir: Path) -> GateVerdict:
        """Judge one upgrade case. ``case_dir`` is bench/pairs/<d>/<CASE> or, for a real upgrade, the upgrade JSON
        bench/domains/<d>/upgrades/<u>.json; use ``load_case(case_dir)`` (bundles, rho, eta) and, for log-based
        gates, ``case_logs(case)`` (v1 sessions and their rho-translations)."""

    def info(self) -> dict:
        return {}

    def display(self) -> str:
        return self.label or self.name


def load_adapter(name: str) -> ExternalMonitor | ExternalGate:
    """Import experiments/external/adapters/<name>.py and call its ``make()``."""
    p = ADAPTERS / f"{name}.py"
    if not p.exists():
        raise FileNotFoundError(f"no adapter {p}")
    modname = f"rq5_adapter_{name}"
    mod = sys.modules.get(modname)
    if mod is None:
        spec = importlib.util.spec_from_file_location(modname, p)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[modname] = mod
        spec.loader.exec_module(mod)
    a = mod.make()
    if not a.name:
        a.name = name
    return a


def available_adapters() -> list[str]:
    return sorted(p.stem for p in ADAPTERS.glob("*.py") if not p.stem.startswith("_"))


# ====================================================================== cases
FAMILY = {"RENAME": "rename", "MCP_SWAP": "rename",
          "SPLIT": "split", "REFINE_SUBPROCESS": "split",
          "MERGE": "merge", "CONSOLIDATE": "merge",
          "ADD_SUBAGENT": "add", "ADD_TOOL_EFFECTFUL_MAPPED": "add", "ADD_TOOL_EFFECTFUL_UNMAPPED": "add",
          "ADD_TOOL_READONLY": "add", "INVASIVE_ADD": "add",
          "DRIFT": "drift", "CONSOLIDATE_DRIFT": "drift",
          "RELAX": "relaxation", "BREAK_SUBPROCESS": "relaxation",
          "TIGHTEN": "tighten", "UNDO": "undo", "REAL": "real",
          "OUTCOME_RULE_DROPPED": "outcome", "OUTCOME_SPLIT": "outcome"}
FAMILIES = ["rename", "split", "merge", "add", "drift", "relaxation", "tighten", "undo", "outcome", "real"]
REVERSE_REAL = ("tau1_to_tau2",)     # real upgrades whose external rules exist only for the target (tau2) version


def family_of(operator: str) -> str:
    return FAMILY.get(operator.upper(), operator.lower())


@dataclass
class Case:
    pid: str                      # "<domain>/<CASE>" or "<domain>/real:<upgrade stem>"
    domain: str                   # bench domain
    operator: str
    family: str
    truth: str | None             # breaking | preserving | None
    real: bool
    path: Path                    # case dir, or the upgrade JSON of a real upgrade (what ExternalGate.judge_case gets)
    old_dir: Path                 # bundle whose model is G (the original) in this view
    new_dir: Path                 # bundle whose model is G' in this view
    upgrade_path: Path
    truth_raw: dict = field(default_factory=dict)
    direction: str = "forward"    # forward | reverse (E2 view of the real tau -> tau2 upgrades)
    rules_domain: str = ""        # domain whose released v1 rules an external monitor loads in E2
    rules_version: str = "v1"

    @property
    def breaking(self) -> bool | None:
        return None if self.truth is None else self.truth == "breaking"

    def load(self) -> tuple[Bundle, Bundle, Upgrade]:
        """(G bundle, G' bundle, upgrade G -> G') of this view; the reverse view uses the inverted upgrade."""
        if self.direction == "forward":
            return OC.bundle(str(self.old_dir)), OC.bundle(str(self.new_dir)), _load_upgrade(str(self.upgrade_path))
        return _reverse_load(str(self.upgrade_path), str(self.new_dir), str(self.old_dir))

    def eta(self) -> dict[str, str | None]:
        """eta of this view, completed (identity on shared names, tau on fresh events)."""
        return _eta_for(str(self.upgrade_path), self.direction, str(self.old_dir), str(self.new_dir))


@functools.lru_cache(maxsize=None)
def _load_upgrade(path: str) -> Upgrade:
    return load_upgrade(path)


@functools.lru_cache(maxsize=None)
def _reverse_load(upgrade_path: str, fwd_old: str, fwd_new: str) -> tuple[Bundle, Bundle, Upgrade]:
    old, new = OC.bundle(fwd_old), OC.bundle(fwd_new)
    up = _load_upgrade(upgrade_path)
    inv = invert(up, old, new)
    if inv is None:
        raise ValueError(f"upgrade {upgrade_path} is not invertible; no reverse view")
    return new, old, inv


def case_from_pair(p) -> Case:
    path = p.upgrade_path if p.real else p.upgrade_path.parent
    return Case(p.pid, p.domain, p.operator, family_of(p.operator), p.truth, p.real, path, p.old_dir, p.new_dir,
                p.upgrade_path, dict(p.truth_raw), "forward", p.domain, "v1")


def discover_cases(domains: Iterable[str] | None = None, include_real: bool = True) -> list[Case]:
    """The untimed upgrade cases of RQ1 (generated pairs + real upgrades; fixtures excluded), in RQ1's order."""
    ds = set(domains) if domains else None
    out = [case_from_pair(p) for p in OC.discover_pairs(include_fixtures=False, include_real=include_real)]
    return [c for c in out if ds is None or c.domain in ds]


@functools.lru_cache(maxsize=1)
def _case_index() -> dict[str, Case]:
    return {str(c.path.resolve()): c for c in discover_cases()}


def load_case(case_dir: str | Path) -> Case:
    """Case for a case directory (bench/pairs/<d>/<CASE>) or a real upgrade JSON (bench/domains/<d>/upgrades/*.json)."""
    p = Path(case_dir).resolve()
    c = _case_index().get(str(p))
    if c is not None:
        return c
    dom = p.parent.name if p.is_dir() else p.parent.parent.name
    pr = OC.load_pair(dom, p)
    if pr is None:
        raise ValueError(f"not an upgrade case: {p}")
    return case_from_pair(pr)


def is_reverse_real(c: Case) -> bool:
    return c.real and any(c.pid.endswith(f"real:{r}") for r in REVERSE_REAL)


def e2_view(c: Case) -> Case:
    """The case as E2 runs it. Real tau -> tau2 upgrades (bench/domains/tau2_{airline,retail}/upgrades/
    tau1_to_tau2.json): the external rules exist only for tau2, so E2 runs the reverse direction: G = the tau2
    model (bench/domains/<d>/v1), G' = the tau1 model (v0_tau1), traces = tau2 sessions accepted in full by the
    tau2 model, translated by the inverse rho (harnex.upgrade.invert), projected by the inverse eta, judged by
    the tau2 model; the monitor loads its released tau2 rules for <d>. Every other case: unchanged (forward)."""
    if not is_reverse_real(c):
        return c
    return replace(c, pid=c.pid + ":reverse", old_dir=c.new_dir, new_dir=c.old_dir, direction="reverse",
                   rules_domain=c.domain, rules_version="v1")


# ====================================================================== B2 traces and their translation
def generated_session(domain: str, k: int, calls: list[Call], results: list | None = None) -> Session:
    res = list(results) if results is not None else [None] * len(calls)
    steps = [Step(i, c.principal, c.tool, dict(c.args), result=res[i] if i < len(res) else None)
             for i, c in enumerate(calls)]
    return Session(f"gen:{domain}:{k}", "generated", domain, {}, steps)


@dataclass
class ResultReplay:
    """Replay of a session through an enforcer with the post-call hook (results), semantics of the offline replay: denied steps
    are skipped (no result is recorded for a call that was not admitted) and replay continues."""
    denied: list[int]
    denied_reasons: list[str]
    allowed_events: list[str]          # call and outcome events executed, in order (tau erased)
    marking: Any
    accepting: bool
    model_errors: list[dict]           # Enforcer model errors (outcome event not enabled, ...): not violations
    outcome_events: int = 0
    explicit_denials: list[int] = field(default_factory=list)   # denied by an explicit deny rule of mu

    @property
    def conforms(self) -> bool:
        return not self.denied

    @property
    def accepted_in_full(self) -> bool:
        return not self.denied and self.accepting


_rsid = [0]


def replay_results(enf, calls: list[Call], results: list[ToolResult | None] | None = None) -> ResultReplay:
    """Replay ``calls`` with their ``results`` through the (in-memory) enforcer: pre_tool_use per call; for an
    admitted call, post_call with its result (outcome event, model error if not enabled) or, without a recorded
    result, close_without_result (no outcome step). Same semantics as offline common.replay(..., results=...)
    (the offline replay with outcomes); bundles without post rules: identical to the calls-only replay."""
    _rsid[0] += 1
    sid = f"rr{_rsid[0]}"
    post = bool(enf.mapping.post_rules)
    res = list(results) if results is not None else [None] * len(calls)
    denied, reasons, evs, expl = [], [], [], []
    n_out = 0
    for k, a in enumerate(calls):
        d = enf.pre_tool_use(sid, a)
        if not d.allow:
            denied.append(k)
            reasons.append(d.reason)
            if enf.mapping.mu(a, enf.harness).explicit:
                expl.append(k)
            continue
        if d.event is not None:
            evs.append(d.event)
        if not post:
            continue
        r = res[k] if k < len(res) else None
        if r is None:
            enf.close_without_result(sid)
            continue
        p = enf.post_call(sid, a, r)
        if p.event is not None and p.event in enf.graph.index:
            evs.append(p.event)
            n_out += 1
    s = enf._sessions.pop(sid, None)
    enf._locks.pop(sid, None)
    m = s.marking if s is not None else enf.graph.m0
    return ResultReplay(denied, reasons, evs, m, enf.graph.accepting(m), list(s.model_errors) if s else [], n_out,
                        expl)


def v1_traces(c: Case, n: int = B2_N) -> tuple[list[Session], str]:
    """The B2 regression gate's v1-conformant traces for the case's G bundle (up to n, nested in n), exactly
    offline common.conformant_traces_r: recorded corpus sessions accepted in full by that bundle when replayed
    with their results (offline common.v1_accepted; results = turns side file text, else result_summary, as
    ``Step.result``), in B2's seeded order, or seeded random conformant runs of G with sampled results
    (random_conformant_runs_r) when the domain has no corpus (or none is accepted). Same traces as B2."""
    dom, v1_dir = c.domain, c.old_dir
    corpus = OC.corpus_for(dom, v1_dir)
    if corpus is not None:
        acc = OC.v1_accepted(dom, v1_dir, corpus)
        if acc:
            rng = random.Random(OC.stable_seed("b2", dom, v1_dir.name))
            order = list(acc)
            rng.shuffle(order)
            stem = corpus.name.split(".jsonl")[0]
            ss = load_sessions(stem)
            return [ss[k] for k in order[:n]], "corpus"
    runs = OC.random_conformant_runs_r(str(v1_dir), max(n, B2_N), OC.stable_seed("gen", dom, v1_dir.name))[:n]
    return [generated_session(dom, k, w, r) for k, (w, r) in enumerate(runs)], "generated"


def translate_session(s: Session, up: Upgrade, new: Bundle) -> tuple[Session, Translation]:
    """rho(s) exactly as B2 computes it (``up.rho.translate(calls, new.harness)``), as a v2 Session; the results
    are carried by ``up.rho.translate_results`` (result carriers of splits and merges; same translation).
    ``result_summary`` of a translated step stays None (what the external adapters received before)."""
    tr, res = up.rho.translate_results(s.calls(), s.results(), new.harness)
    steps: list[Step] = []
    k = 0
    for sg in tr.segments:
        for a in sg.new:
            r = res[k] if k < len(res) else None
            k += 1
            if isinstance(a, Call):
                steps.append(Step(len(steps), a.principal, a.tool, dict(a.args), None, sg.start, r))
    return replace(s, steps=steps, version="v2", translated_from=s.id, id=s.id, raw=None), tr


@dataclass
class TranslatedTrace:
    index: int                    # position in B2's order
    v1: Session
    v2: Session
    translation: Translation
    source: str                   # corpus | generated

    @property
    def ok(self) -> bool:
        return self.translation.ok


def translated_traces(c: Case, n: int = B2_N) -> list[TranslatedTrace]:
    """B2's v1 traces of the case translated by rho (for the reverse view: by the inverse rho)."""
    old, new, up = c.load()
    ss, src = v1_traces(c, n)
    out = []
    for k, s in enumerate(ss):
        v2, tr = translate_session(s, up, new)
        out.append(TranslatedTrace(k, s, v2, tr, src))
    return out


def case_logs(c: Case, n: int = B2_N) -> tuple[list[Session], list[Session]]:
    """(v1 sessions, their rho-translations) of a case: the logs a log-based gate (agent-risk) gets."""
    tt = translated_traces(c, n)
    return [t.v1 for t in tt], [t.v2 for t in tt]


# ====================================================================== ground truth (E2)
@dataclass
class GroundTruth:
    per_step: list[str]           # permit | deny | unmapped, one per translated step
    verdict: str                  # accept | not_accepting | reject
    first_reject_step: int | None
    projected: list[str]          # eta-projection of the G'-events that G executed
    g2_accepted: bool             # the G' enforcer accepts the trace in full (B2's per-trace verdict when rho translated cleanly)
    n_unmapped: int
    model_errors: int = 0         # outcome events of G (after eta) not enabled when their call's result arrived:
                                  # a model error (engine semantics: effect applied, not an agent violation)
    n_outcomes: int = 0           # outcome events of G executed (incl. the model-error ones)
    explicit_unmapped: int = 0    # steps mu' maps to the forbidden target by an explicit deny rule (subset of unmapped)

    @property
    def violation(self) -> bool:
        return self.verdict != G_ACCEPT


def judge_by_G(calls: list[Call], old: Bundle, new: Bundle, eta_n: dict[str, str | None],
               results: list | None = None) -> GroundTruth:
    """Project a v2 trace (with its results) under eta and judge it by the original model G.

    Each call is mapped by G' 's mapping mu' (v2 harness): tau -> permitted (no event); an event e' with
    eta(e') = tau -> permitted; an event with eta(e') = e -> permitted iff e is enabled in G at the current
    marking (then executed), else ``deny`` (skipped, the walk continues, as in the enforcer replay); a call that
    mu' denies (no mapping for an effectful tool, unknown tool, or an explicit deny rule) or maps to an event
    outside G' -> ``unmapped`` (no event, skipped).

    Outcomes (alpha over (call, result) pairs): after a permitted step, its result (if
    any) is interpreted by mu' 's post rules -> outcome event o' (tau if no rule matches); eta(o') = tau -> nothing;
    eta(o') = o -> o is executed in G. An outcome event that is not enabled is a *model error* (counted in
    ``model_errors``, its effect applied anyway, exactly as Enforcer.post_call), never a denial: outcome events are
    uncontrollable. A denied or unmapped step has no outcome (the call was not admitted).
    verdict: reject if some step is denied, else accept iff G's final marking is accepting. ``g2_accepted`` replays
    the calls with their results through the G' enforcer (replay_results)."""
    g = old.graph
    m = g.m0
    per: list[str] = []
    proj: list[str] = []
    first = None
    res = list(results) if results is not None else [None] * len(calls)
    post = bool(new.mapping.post_rules)
    merr = nout = expl = 0

    def outcome(k: int, a: Call) -> None:
        nonlocal m, merr, nout
        r = res[k] if k < len(res) else None
        if not post or r is None:
            return
        po = new.mapping.post_mu(a, r, new.harness)
        if po.kind != "event" or po.event is None:
            return
        o = eta_n.get(po.event, po.event if po.event in g.index else None)
        if o is None or o not in g.index:
            return
        nout += 1
        if g.enabled(m, o):
            m = g.execute(m, o)
        else:
            merr += 1
            m = g.execute_idx(m, g.index[o])
        proj.append(o)

    for k, a in enumerate(calls):
        r = new.mapping.mu(a, new.harness)
        if r.kind == "tau":
            per.append(PERMIT)
            outcome(k, a)
            continue
        if r.kind != "event" or r.event is None or r.event not in new.graph.index:
            per.append(UNMAPPED)
            expl += bool(r.kind == "deny" and r.explicit)
            continue
        o = eta_n.get(r.event)
        if o is None:
            per.append(PERMIT)
            outcome(k, a)
            continue
        if g.enabled(m, o):
            m = g.execute(m, o)
            proj.append(o)
            per.append(PERMIT)
            outcome(k, a)
        else:
            per.append(G_DENY)
            if first is None:
                first = k
    verdict = G_REJECT if first is not None else (G_ACCEPT if g.accepting(m) else G_NOT_ACCEPTING)
    g2 = bool(new.path) and replay_results(OC.enforcer_for(str(Path(new.path))), calls, res).accepted_in_full
    return GroundTruth(per, verdict, first, proj, g2, per.count(UNMAPPED), merr, nout, expl)


def ground_truth(c: Case, v2: Session) -> GroundTruth:
    """judge_by_G for a translated session of case ``c`` (G, G', eta of the case's view), with its results."""
    old, new, _ = c.load()
    return judge_by_G(v2.calls(), old, new, _eta_for(str(c.upgrade_path), c.direction, str(c.old_dir), str(c.new_dir)),
                      v2.results())


@functools.lru_cache(maxsize=None)
def _eta_for(upath: str, direction: str, old_dir: str, new_dir: str) -> dict[str, str | None]:
    if direction == "forward":
        old, new, up = OC.bundle(old_dir), OC.bundle(new_dir), _load_upgrade(upath)
    else:
        old, new, up = _reverse_load(upath, new_dir, old_dir)
    return normalize_eta(new.graph, old.graph, up.eta)


# ====================================================================== vacuity
def references(tool: str, patterns: Iterable[str]) -> bool:
    return any(tool == p or fnmatch.fnmatchcase(tool, p) for p in patterns)


def vacuity(s: Session, patterns: Iterable[str]) -> tuple[int, int, float]:
    """(calls not referenced by the rules, calls, share); share = nan for a session without calls."""
    pats = list(patterns)
    n = len(s.steps)
    u = sum(1 for st in s.steps if not references(st.tool, pats))
    return u, n, (u / n if n else float("nan"))


# ====================================================================== small helpers for runners
LOGFILE = EXT / "LOG.md"


def log(msg: str, tag: str = "rq5") -> None:
    """Append-only run log experiments/external/LOG.md (crash recovery), also printed."""
    import datetime as _dt
    line = f"[{_dt.datetime.now().strftime('%Y-%m-%d %H:%M')}] [{tag}] {msg}"
    print(line, flush=True)
    new = not LOGFILE.exists()
    with open(LOGFILE, "a", encoding="utf-8") as f:
        if new:
            f.write("# experiments/external LOG (append-only, newest at bottom)\n")
        f.write(line + "\n")


def parse_list(s: str | None) -> list[str] | None:
    if not s:
        return None
    return [x.strip() for x in s.split(",") if x.strip()]


def base_parser(doc: str, default_systems: str):
    import argparse
    ap = argparse.ArgumentParser(description=doc.split("\n")[0])
    ap.add_argument("--systems", default=default_systems,
                    help="comma-separated adapter names (experiments/external/adapters/<name>.py)")
    ap.add_argument("--domains", default="", help="comma-separated domains (default: every domain the system covers)")
    ap.add_argument("--limit", type=int, default=0, help="0 = no limit")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--out", default=str(RESULTS), help="output directory (default results/external/)")
    ap.add_argument("--fresh", action="store_true", help="discard existing rows (default: resume)")
    return ap


def wcsv(path: Path, rows: list[dict], fields: list[str] | None = None) -> None:
    import csv
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = fields or list(dict.fromkeys(k for r in rows for k in r))
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: OC._fmt(r.get(k)) for k in fields})


def ratio(a: float, b: float) -> float:
    return a / b if b else float("nan")


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
