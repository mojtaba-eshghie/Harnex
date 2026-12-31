"""Shared helpers for the offline (replay-based) experiments (upgrade admission, replay of recorded sessions,
session migration, overhead).

Everything here only *uses* the `harnex` package (src/harnex is not modified). Helpers that the
engine does not provide (pair discovery, corpus loading, inverse-mapping action catalogs, random
conformant runs, metrics, table writers) live here.
"""
from __future__ import annotations

import csv
import datetime as _dt
import functools
import hashlib
import json
import os
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator

import harnex.enforcer as _enf
from harnex.dcr import Graph, Marking, reachable
from harnex.enforcer import Enforcer, Session
from harnex.harness import Action, Call, ToolResult
from harnex.mapping import arg_vectors, result_vectors
from harnex.upgrade import Bundle, Upgrade, load_bundle, load_upgrade

ROOT = Path(__file__).resolve().parents[2]
OFF = ROOT / "experiments" / "offline"
RESULTS = OFF / "results"
# The cache and the log can be moved with two environment variables (set by use_out for sharded runs, and inherited
# by the worker processes).  The cache only saves time: everything in it is rebuilt when it is missing.
CACHE = Path(os.environ["HARNEX_OFFLINE_CACHE"]) if os.environ.get("HARNEX_OFFLINE_CACHE") else OFF / "cache"
CORPUS = ROOT / "experiments" / "corpus"
TEXT = CORPUS / "text"                 # side files: <stem>.turns.jsonl[.gz] (conversation text), <stem>.results.jsonl[.gz] (results only)
BENCH = ROOT / "bench"
FIXTURES = OFF / "fixtures"
LOGFILE = Path(os.environ["HARNEX_OFFLINE_LOG"]) if os.environ.get("HARNEX_OFFLINE_LOG") else OFF / "LOG.md"
SEED = 20271027

# Okabe-Ito colour-blind-safe palette
PALETTE = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#56B4E9", "#F0E442", "#000000"]


def log(msg: str, tag: str = "offline") -> None:
    ts = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    line = f"[{ts}] [{tag}] {msg}"
    print(line, flush=True)
    new = not LOGFILE.exists()
    LOGFILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOGFILE, "a", encoding="utf-8") as f:
        if new:
            f.write("# experiments/offline LOG (append-only, newest at bottom)\n")
        f.write(line + "\n")


# ------------------------------------------------------------------ sharded runs (one shard = one batch job)
def add_shard_args(ap) -> None:
    """--out / --shard / --of / --merge, the same for every experiment script.

    ``--shard i --of n`` (0 <= i < n) runs the upgrades number i, i+n, i+2n, ... of the script's fixed list and
    writes one part file per upgrade under <out>/parts; nothing else is written.  The result of an upgrade does
    not depend on n (the seeds are functions of the upgrade and the session).  ``--merge`` runs nothing: it
    checks that every part file is present and writes the result files of the experiment under <out>."""
    ap.add_argument("--out", default=None, help="output directory (default: the script's usual place)")
    ap.add_argument("--shard", type=int, default=None, help="index of this shard, from 0")
    ap.add_argument("--of", type=int, default=1, help="number of shards")
    ap.add_argument("--merge", action="store_true", help="combine the part files of all shards; run nothing")


def use_out(a) -> Path | None:
    """Apply --out: with it, the cache and the log of this process and its workers live under <out> as well
    (one cache folder per shard, so concurrent shards never write the same file)."""
    global CACHE, LOGFILE
    if a.shard is not None and not (0 <= a.shard < a.of):
        sys.exit(f"--shard must satisfy 0 <= shard < of (got {a.shard} of {a.of})")
    if not a.out:
        return None
    out = Path(a.out).resolve()
    tag = "merge" if a.shard is None else f"shard{a.shard:03d}of{a.of:03d}"
    CACHE = out / "cache" / tag
    LOGFILE = out / "logs" / f"{tag}.md"
    os.environ["HARNEX_OFFLINE_CACHE"], os.environ["HARNEX_OFFLINE_LOG"] = str(CACHE), str(LOGFILE)
    return out


def take_shard(jobs: list, a) -> list:
    return jobs if a.shard is None else jobs[a.shard::a.of]


def require_parts(parts: Path, names: list[str]) -> None:
    missing = [n for n in names if not (parts / n).exists()]
    if missing:
        sys.exit(f"merge: {len(missing)} of {len(names)} part files are missing under {parts}, e.g. {missing[:5]}")


def stable_seed(*parts: Any) -> int:
    h = hashlib.sha256(("|".join(map(str, parts)) + f"|{SEED}").encode()).hexdigest()
    return int(h[:12], 16)


# ------------------------------------------------------------------ memoised liveness
# enforcer.migrate calls accepting_reachable(g, m) for every migration; the BFS dominates the time of session migration.
# We memoise it per (graph object, marking): semantics unchanged (same BFS, results cached).
_live_cache: dict[tuple[int, Marking], bool] = {}


def _cached_accepting_reachable(g: Graph, start: Marking) -> bool:
    k = (id(g), start)
    v = _live_cache.get(k)
    if v is None:
        r = reachable(g, start)
        good = r.can_reach_accepting()
        for mk, ok in zip(r.markings, good):      # every explored marking gets its answer
            _live_cache[(id(g), mk)] = ok
        v = good[0]
    return v


_enf.accepting_reachable = _cached_accepting_reachable
accepting_reachable = _cached_accepting_reachable


# ------------------------------------------------------------------ CSV (resumable)
def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _fmt(v: Any) -> Any:
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float):
        return f"{v:.6g}"
    if isinstance(v, (list, dict)):
        return json.dumps(v, sort_keys=True)
    return "" if v is None else v


class CsvSink:
    """Append-only CSV writer; rows whose key is already present are skipped (resume)."""

    def __init__(self, path: Path, fields: list[str], key: tuple[str, ...], fresh: bool = False) -> None:
        self.path, self.fields, self.key = path, fields, key
        path.parent.mkdir(parents=True, exist_ok=True)
        if fresh and path.exists():
            path.unlink()
        old = read_csv(path)
        if old and list(old[0].keys()) != fields:      # schema changed: start over
            path.unlink()
            old = []
        self.done = {tuple(r.get(k, "") for k in key) for r in old}
        self._f = open(path, "a", newline="", encoding="utf-8")
        self._w = csv.DictWriter(self._f, fieldnames=fields, extrasaction="ignore")
        if path.stat().st_size == 0:
            self._w.writeheader()

    def has(self, *vals: Any) -> bool:
        return tuple(str(v) for v in vals) in self.done

    def write(self, row: dict) -> None:
        self._w.writerow({k: _fmt(row.get(k)) for k in self.fields})
        self.done.add(tuple(str(_fmt(row.get(k, ""))) for k in self.key))
        self._f.flush()

    def close(self) -> None:
        self._f.close()


# ------------------------------------------------------------------ domains / bundles
@dataclass
class Domain:
    name: str
    v1_dir: Path
    corpus: Path | None


def corpus_for(domain: str, bundle_dir: Path | None = None) -> Path | None:
    name = domain
    if bundle_dir is not None and bundle_dir.name.startswith("v0_tau1"):
        name = domain.replace("tau2_", "tau1_")
    for ext in (".jsonl", ".jsonl.gz"):
        p = CORPUS / (name + ext)
        if p.exists():
            return p
    return None


def is_bundle(d: Path) -> bool:
    return all((d / f).exists() for f in ("harness.json", "spec.dcr.json", "mapping.json"))


def discover_domains() -> list[Domain]:
    out = []
    dd = BENCH / "domains"
    if dd.exists():
        for d in sorted(dd.iterdir()):
            if d.is_dir() and is_bundle(d / "v1"):
                out.append(Domain(d.name, d / "v1", corpus_for(d.name)))
    rel = BENCH / "examples" / "release"
    if is_bundle(rel / "v1") and use_fixtures():
        out.append(Domain("release_example", rel / "v1", None))
    return out


def bench_pair_dirs() -> list[Path]:
    pr = BENCH / "pairs"
    return [d for dom in sorted(pr.iterdir()) if dom.is_dir() for d in sorted(dom.iterdir())
            if d.is_dir() and not d.name.startswith("T_")] if pr.exists() else []


def use_fixtures() -> bool:
    """Development fixtures (release example pairs) are used iff bench/pairs has no pairs, or HARNEX_FIXTURES=1."""
    import os
    v = os.environ.get("HARNEX_FIXTURES")
    if v is not None:
        return v == "1"
    return not bench_pair_dirs()


@functools.lru_cache(maxsize=None)
def bundle(path: str) -> Bundle:
    return load_bundle(path)


# ------------------------------------------------------------------ pairs
@dataclass
class Pair:
    domain: str
    pid: str                    # "<domain>/<dirname>"
    operator: str
    upgrade_path: Path
    old_dir: Path
    new_dir: Path
    truth: str | None           # "breaking" | "preserving" | None (unknown)
    truth_raw: dict = field(default_factory=dict)
    real: bool = False

    @property
    def breaking(self) -> bool | None:
        return None if self.truth is None else self.truth == "breaking"

    def load(self) -> tuple[Bundle, Bundle, Upgrade]:
        return bundle(str(self.old_dir)), bundle(str(self.new_dir)), load_upgrade(self.upgrade_path)


_PRES = {"preserving", "conformant", "safe", "refinement", "preserve", "ok", "accept", "accepted"}
_BREAK = {"breaking", "break", "refused", "relaxation", "incomparable", "unsafe", "reject", "rejected"}


def parse_truth(t: dict) -> str | None:
    for k in ("label", "truth", "ground_truth", "verdict", "class", "expected", "expected_label",
              "classification", "expected_classification", "oracle"):
        v = t.get(k)
        if isinstance(v, dict):
            r = parse_truth(v)
            if r:
                return r
        if isinstance(v, str):
            s = v.strip().lower()
            if s in _PRES:
                return "preserving"
            if s in _BREAK or s.startswith("refused"):
                return "breaking"
    for k in ("breaking", "is_breaking"):
        if isinstance(t.get(k), bool):
            return "breaking" if t[k] else "preserving"
    for k in ("preserving", "is_preserving", "conformant"):
        if isinstance(t.get(k), bool):
            return "preserving" if t[k] else "breaking"
    return None


def _find_upgrade(d: Path) -> Path | None:
    for name in ("upgrade.json", "delta.json"):
        if (d / name).exists():
            return d / name
    for p in sorted(d.glob("*.json")) + sorted(d.glob("upgrades/*.json")):
        if p.name == "truth.json":
            continue
        try:
            j = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(j, dict) and "rho" in j:
            return p
    return None


def _resolve_bundle(ref: str | None, base: Path, fallbacks: list[Path]) -> Path | None:
    if ref:
        p = Path(ref)
        p = p if p.is_absolute() else (base / p).resolve()
        if is_bundle(p):
            return p
    for f in fallbacks:
        if is_bundle(f):
            return f
    return None


def load_pair(domain: str, d: Path, truth_override: str | None = None, real: bool = False,
              operator: str | None = None) -> Pair | None:
    up = _find_upgrade(d) if d.is_dir() else d
    if up is None:
        return None
    j = json.loads(up.read_text(encoding="utf-8"))
    pdir = d if d.is_dir() else d.parent
    tpath = pdir / "truth.json"
    traw = json.loads(tpath.read_text(encoding="utf-8")) if d.is_dir() and tpath.exists() else {}
    v1 = BENCH / "domains" / domain / "v1"
    old = _resolve_bundle(j.get("from"), up.parent, [pdir / "v1", pdir / "old", v1])
    new = _resolve_bundle(j.get("to"), up.parent, [pdir / "v2", pdir / "new", pdir])
    if old is None or new is None:
        return None
    op = operator or traw.get("operator") or traw.get("op") or (d.name.rsplit("_", 1)[0] if d.is_dir() else d.stem)
    truth = truth_override or parse_truth(traw)
    name = d.name if d.is_dir() else d.stem
    if traw.get("variant"):
        traw.setdefault("_variant", str(traw["variant"]))
    return Pair(domain, f"{domain}/{name}", str(op).upper(), up, old, new, truth, traw, real)


TIMED_PREFIX = "T_"        # timed pair family (bench/pairs/<d>/T_*, gen_pairs.py --timed; experiments timed_rq*.py)


def discover_pairs(include_fixtures: bool | None = None, include_real: bool = True, timed: bool = False) -> list[Pair]:
    """Untimed pairs (default; the timed family T_* is skipped, so the untimed pipeline sees exactly the pairs it
    saw before), or with ``timed=True`` only the timed family (no real upgrades, no fixtures)."""
    out: list[Pair] = []
    if timed:
        include_fixtures, include_real = False, False
    if include_fixtures is None:
        include_fixtures = use_fixtures()
    pr = BENCH / "pairs"
    if pr.exists():
        for dom in sorted(x for x in pr.iterdir() if x.is_dir()):
            for d in sorted(x for x in dom.iterdir() if x.is_dir() and x.name.startswith(TIMED_PREFIX) == timed):
                try:
                    p = load_pair(dom.name, d)
                except Exception as e:  # malformed / half-written pair: skip
                    log(f"skip pair {d}: {type(e).__name__}: {e}")
                    continue
                if p is not None:
                    out.append(p)
    if include_real and (BENCH / "domains").exists():
        for up in sorted((BENCH / "domains").glob("*/upgrades/*.json")):
            dom = up.parent.parent.name
            if any(p.upgrade_path.resolve() == up.resolve() for p in out):
                continue
            try:
                j = json.loads(up.read_text(encoding="utf-8"))
                note = j.get("note", "").lower()
                truth = "preserving" if ("conformant" in note and "breaking" not in note) else None
                p = load_pair(dom, up, truth_override=truth, real=True, operator="REAL")
            except Exception as e:
                log(f"skip real pair {up}: {type(e).__name__}: {e}")
                continue
            if p is not None:
                p.pid = f"{dom}/real:{up.stem}"
                out.append(p)
    if include_fixtures:
        fx = FIXTURES / "pairs"
        if fx.exists():
            for dom in sorted(x for x in fx.iterdir() if x.is_dir()):
                for d in sorted(x for x in dom.iterdir() if x.is_dir()):
                    p = load_pair(dom.name, d)
                    if p is not None:
                        out.append(p)
    return out


def bench_complete() -> bool:
    return (BENCH / "pairs" / "_summary.json").exists()


# ------------------------------------------------------------------ corpus
@dataclass
class CSession:
    id: str
    source: str
    domain: str
    model: str
    label: dict
    actions: list[Call]


def iter_corpus(path: Path) -> Iterator[CSession]:
    import gzip
    op = gzip.open if path.suffix == ".gz" else open
    with op(path, "rt", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            d = json.loads(line)
            acts = [Call(str(s["tool"]), s.get("args") if isinstance(s.get("args"), dict) else {},
                         s.get("principal") or "main") for s in d.get("steps", [])]
            yield CSession(d["id"], d.get("source", ""), d.get("domain", ""), d.get("model", ""),
                           d.get("label", {}) or {}, acts)


@functools.lru_cache(maxsize=4)
def load_corpus(path: str) -> list[CSession]:
    return list(iter_corpus(Path(path)))


# ------------------------------------------------------------------ tool results (outcomes) of corpus sessions
# Precedence ("the replayer uses the fullest available"), per step i of a session:
#   1. "turns":   the full tool-result text from a side file in experiments/corpus/text/, in this order of files:
#                 the conversation side file <stem>.turns.jsonl[.gz] (role "tool", field i == step index; built by
#                 build_corpus.py --turns) if present, else the results-only side file <stem>.results.jsonl[.gz]
#                 (or its parts <stem>.results.partNN.jsonl[.gz], read in name order), one line per session
#                 {"id", "results": {"<i>": text}} (built by build_corpus.py --results from the same conversations
#                 with the same alignment, so both give the same text per step; checked by
#                 experiments/corpus_build/check_results_side_files.py).  All 17 corpora have both in the project;
#                 the replication package ships the results-only files (gzipped);
#   2. "summary": the step's `result_summary` in the corpus record (first 160 chars; tau1/tau2/SOPBench only);
#   3. "none":    no result recorded (e.g. SOPBench exit_conversation, ReAct parse failures, AgentDojo calls nobody
#                 executed); the call then has no outcome step (alpha emits only its pre-call event).
# A result is ToolResult(text, error=False): the corpora carry no separate harness error flag (AgentDojo's error is
# part of the text as "[error] ...", which is what the AgentDojo post rules read).  If a side-file record's id does
# not match the corpus record at the same position (never the case in the shipped corpus), the session falls back
# to the summaries.  Cache: in-process (lru) and on disk (CACHE/results_<stem>_<sizes>.pkl, keyed by the byte sizes
# of corpus and side file(s) and the side-file kind).
RESULT_SOURCES = ("turns", "summary", "none")


def side_files(corpus: Path) -> tuple[str | None, list[Path]]:
    """The side file(s) the results of a corpus come from: ("turns", [turns file]) if there is a conversation side
    file, else ("results", [results-only file, or its parts in name order]), else (None, [])."""
    stem = corpus.name.split(".jsonl")[0]
    for ext in (".turns.jsonl", ".turns.jsonl.gz"):
        p = TEXT / (stem + ext)
        if p.exists():
            return "turns", [p]
    for ext in (".results.jsonl", ".results.jsonl.gz"):
        p = TEXT / (stem + ext)
        if p.exists():
            return "results", [p]
    parts = sorted(TEXT.glob(stem + ".results.part*.jsonl*")) if TEXT.exists() else []
    return ("results", parts) if parts else (None, [])


def turns_file(corpus: Path) -> Path | None:
    """The side file the full results come from (the turns file, else the (first part of the) results-only file)."""
    fs = side_files(corpus)[1]
    return fs[0] if fs else None


def _side_lines(paths: list[Path]):
    for p in paths:
        with _open_text(p) as f:
            for line in f:
                if line.strip():
                    yield line


def _open_text(p: Path):
    import gzip
    return gzip.open(p, "rt", encoding="utf-8") if p.suffix == ".gz" else open(p, encoding="utf-8")


def _results_key(corpus: Path) -> str:
    kind, fs = side_files(corpus)
    n = sum(p.stat().st_size for p in fs)
    # turns files keep the key they always had (cache compatibility); results-only files are marked
    return f"{corpus.stat().st_size}_{n}" + ("r" if kind == "results" else "")


@functools.lru_cache(maxsize=4)
def _corpus_results_raw(path: str) -> tuple[list[list[str | None]], dict]:
    import pickle
    corpus = Path(path)
    stem = corpus.name.split(".jsonl")[0]
    cp = CACHE / f"results_{stem}_{_results_key(corpus)}.pkl"
    if cp.exists():
        with open(cp, "rb") as f:
            return pickle.load(f)
    kind, fs = side_files(corpus)
    stats = {s: 0 for s in RESULT_SOURCES}
    # "turns" counts steps with the full text of a side file; side_kind says which kind of side file it was
    stats.update(turns_file=fs[0].relative_to(ROOT).as_posix() if fs else None, side_kind=kind, id_mismatch=0)
    out: list[list[str | None]] = []
    tfh = _side_lines(fs) if fs else None
    try:
        with _open_text(corpus) as cf:
            for line in cf:
                if not line.strip():
                    continue
                d = json.loads(line)
                full: dict[int, str] = {}
                if tfh is not None:
                    tl = next(tfh, None)
                    t = json.loads(tl) if tl else {}
                    if t.get("id") == d["id"]:
                        if kind == "results":
                            for k_, v_ in (t.get("results") or {}).items():
                                full[int(k_)] = v_
                        else:
                            for x in t.get("turns", []):
                                if x.get("role") == "tool" and isinstance(x.get("i"), int) and x["i"] not in full:
                                    full[x["i"]] = x.get("text", "")
                    else:
                        stats["id_mismatch"] += 1
                row: list[str | None] = []
                for k, s in enumerate(d.get("steps", [])):
                    i = s.get("i", k) if isinstance(s.get("i", k), int) else k
                    if i in full:
                        row.append(full[i])
                        stats["turns"] += 1
                    elif "result_summary" in s and s["result_summary"] is not None:
                        row.append(str(s["result_summary"]))
                        stats["summary"] += 1
                    else:
                        row.append(None)
                        stats["none"] += 1
                out.append(row)
    finally:
        if tfh is not None:
            tfh.close()
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = cp.with_suffix(f".{random.randrange(1 << 30)}.tmp")
    with open(tmp, "wb") as f:
        pickle.dump((out, stats), f, protocol=pickle.HIGHEST_PROTOCOL)
    try:
        tmp.replace(cp)
    except OSError:          # a parallel worker wrote it first
        tmp.unlink(missing_ok=True)
    return out, stats


@functools.lru_cache(maxsize=4)
def corpus_results(path: str) -> list[list[ToolResult | None]]:
    """Per corpus session (corpus order), per step: the step's result (precedence above) or None."""
    raw, _ = _corpus_results_raw(path)
    return [[None if v is None else ToolResult(v, False) for v in row] for row in raw]


def corpus_result_stats(path: str) -> dict:
    """Steps per result source ('turns' / 'summary' / 'none') of a corpus file, plus the side file used."""
    return dict(_corpus_results_raw(path)[1])


# ------------------------------------------------------------------ replay
@dataclass
class Replay:
    denied: list[int]             # indices of denied actions
    denied_reasons: list[str]
    allowed_events: list[str]     # abstract events of allowed actions and their outcome events, in order (tau excluded)
    marking: Marking
    accepting: bool
    model_errors: list[dict] = field(default_factory=list)   # outcomes: outcome events that were not enabled, ...
    outcomes: int = 0             # outcome events executed

    @property
    def conforms(self) -> bool:
        return not self.denied

    @property
    def accepted_in_full(self) -> bool:
        return not self.denied and self.accepting


_sid = [0]


def feed(enf: Enforcer, sid: str, a: Action, result: ToolResult | None):
    """One recorded step through the enforcer: the pre-call decision, then (allowed calls only) the post-call hook
    with the step's result, or closing the call without a result when none was recorded or the bundle has no post
    rules.  Every recorded call has returned, so no call is left open.  Returns (pre decision, post decision or
    None)."""
    d = enf.pre_tool_use(sid, a)
    if not d.allow or not isinstance(a, Call):
        return d, None
    if result is None or not enf.mapping.post_rules:
        enf.close_without_result(sid)
        return d, None
    return d, enf.post_call(sid, a, result)


def replay(enf: Enforcer, actions: Iterable[Action], start: Marking | None = None,
           results: list | None = None) -> Replay:
    """Replay through the (in-memory) enforcer; denied steps are skipped and replay continues.  With ``results``
    (aligned with ``actions``; None entries = no result) the result of every allowed call passes the post-call hook
    (Enforcer.post_call): its outcome event is executed (a non-enabled one is applied anyway and recorded as a model
    error, as the engine defines).  Without ``results`` no outcome step happens (the pre-outcome behaviour)."""
    _sid[0] += 1
    sid = f"r{_sid[0]}"
    if start is not None:
        enf.put_session(Session(sid, start, spec=enf.spec_id))
    denied, reasons, evs = [], [], []
    nout = 0
    acts = list(actions)
    for k, a in enumerate(acts):
        r = results[k] if results is not None and k < len(results) else None
        d, dp = feed(enf, sid, a, r)
        if not d.allow:
            denied.append(k)
            reasons.append(d.reason)
            continue
        if d.event is not None:
            evs.append(d.event)
        if dp is not None and dp.event is not None and dp.event in enf.graph.index:
            evs.append(dp.event)
            nout += 1
    s = enf._sessions.pop(sid, None)
    enf._locks.pop(sid, None)
    m = s.marking if s is not None else (start if start is not None else enf.graph.m0)
    return Replay(denied, reasons, evs, m, enf.graph.accepting(m), list(s.model_errors) if s is not None else [], nout)


@functools.lru_cache(maxsize=None)
def enforcer_for(path: str) -> Enforcer:
    b = bundle(path)
    return Enforcer(b.graph, b.mapping, b.harness)


def bundle_hash(d: Path) -> str:
    return hashlib.sha256("".join((d / f).read_text(encoding="utf-8")
                                  for f in ("harness.json", "spec.dcr.json", "mapping.json")).encode()).hexdigest()[:12]


def v1_accepted(domain: str, v1_dir: Path, corpus: Path) -> list[int]:
    """Indices of corpus sessions the v1 specification accepts in full (non-empty, zero denials, accepting at end), replayed
    with their results (corpus_results)."""
    key = bundle_hash(v1_dir) + f"_{corpus.stat().st_size}_res{_results_key(corpus)}"
    cp = CACHE / f"accepted_{domain}_{v1_dir.name}_{key}.json"
    if cp.exists():
        return json.loads(cp.read_text())
    enf = enforcer_for(str(v1_dir))
    res = corpus_results(str(corpus))
    idx = [k for k, s in enumerate(load_corpus(str(corpus)))
           if s.actions and replay(enf, s.actions, results=res[k]).accepted_in_full]
    CACHE.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(idx))
    return idx


# ------------------------------------------------------------------ inverse mapping: action catalog
@dataclass
class Catalog:
    by_event: dict[str, list[Call]]
    tau: list[Call]
    denied: list[Call]

    def all_actions(self) -> list[Call]:
        return [c for v in self.by_event.values() for c in v] + self.tau


def _seed_path(path: str) -> str:
    """Bundle path used in seeds, relative to the repository root, so that a run does not depend on where the
    repository is checked out. (The runs shipped in results/ seeded with the absolute bundle path of the
    machine they ran on; see README.md, "Reproducibility notes".)"""
    p = Path(path).resolve()
    try:
        return p.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


@functools.lru_cache(maxsize=None)
def catalog(path: str, max_per_tool: int = 24) -> Catalog:
    """Concrete actions (tool, args, principal) per abstract event: mu^-1 by enumerating argument vectors."""
    b = bundle(path)
    by_event: dict[str, list[Call]] = {}
    tau: list[Call] = []
    denied: list[Call] = []
    for tname, tool in b.harness.tools.items():
        preds = [r.when for _, r in b.mapping.rules_for(tname) if r.when is not None]
        key = _seed_path(path)
        vs = arg_vectors(tool, preds, max_vectors=256, samples=8, seed=stable_seed(key, tname) % (2**31)).vectors
        rng = random.Random(stable_seed("cat", key, tname))
        if len(vs) > max_per_tool:
            vs = rng.sample(vs, max_per_tool)
        for p in b.harness.principals_for(tname):
            for args in vs:
                c = Call(tname, args, p)
                r = b.mapping.mu(c, b.harness)
                if r.kind == "event" and r.event in b.graph.index:
                    by_event.setdefault(r.event, []).append(c)
                elif r.kind == "tau":
                    tau.append(c)
                else:
                    denied.append(c)
    return Catalog(by_event, tau, denied)


_RES_GROUPS: dict = {}


def result_groups(path: str, call: Call) -> list[tuple[str | None, list[ToolResult]]]:
    """Sampled results of ``call`` under the post rules of bundle ``path`` (harnex.mapping.result_vectors over the
    result predicates of the post rules matching the call), grouped by the outcome event they produce (None = tau),
    in a deterministic order; [] when no post rule matches the call (the call gets no result)."""
    b = bundle(path)
    m = b.mapping
    if not m.post_rules:
        return []
    ks = tuple(k for k, r in m.post_rules_for(call.tool) if r.matches_call(call.tool, call.principal, call.args))
    if not ks:
        return []
    key = (path, call.tool, ks)
    g = _RES_GROUPS.get(key)
    if g is None:
        preds = [m.post_rules[k].result for k in ks if m.post_rules[k].result is not None]
        vs = result_vectors(preds, seed=stable_seed("res", _seed_path(path), call.tool) % (2**31))
        by: dict = {}
        for v in vs:
            r = m.post_mu(call, v, b.harness)
            by.setdefault(r.event if r.kind == "event" else None, []).append(v)
        g = sorted(by.items(), key=lambda kv: "" if kv[0] is None else kv[0])
        _RES_GROUPS[key] = g
    return g


def sample_result(path: str, call: Call, rng: random.Random) -> ToolResult | None:
    """A seeded sampled result for a generated call: an outcome (or tau) chosen uniformly among those the post
    rules can produce for the call, then one of its sampled results; None when no post rule matches."""
    g = result_groups(path, call)
    if not g:
        return None
    _, vs = g[rng.randrange(len(g))]
    return vs[rng.randrange(len(vs))]


def apply_outcome(path: str, m: Marking, call: Call, res: ToolResult | None) -> tuple[Marking, str | None]:
    """The marking after the outcome step of ``call`` with ``res`` in bundle ``path`` (as Enforcer.post_call: an
    outcome event that is not enabled is applied anyway); returns (marking, outcome event or None)."""
    if res is None:
        return m, None
    b = bundle(path)
    r = b.mapping.post_mu(call, res, b.harness)
    if r.kind != "event" or r.event not in b.graph.index:
        return m, None
    g = b.graph
    return (g.execute(m, r.event) if g.enabled(m, r.event) else g.execute_idx(m, g.index[r.event])), r.event


def random_conformant_runs_r(path: str, n: int, seed: int, max_len: int | None = None,
                             p_tau: float = 0.15, p_stop: float = 0.3,
                             max_attempts: int = 50) -> list[tuple[list[Call], list]]:
    """n random runs of G realised as concrete actions via mu^-1 (seeded random policy), each with a sampled
    result per call (sample_result; its outcome event is executed in the walk), each accepted in full by the
    enforcer (validated by replay with the results).  Returns (actions, results) per run."""
    b = bundle(path)
    g = b.graph
    cat = catalog(path)
    enf = enforcer_for(path)
    rng = random.Random(seed)
    max_len = max_len or (2 * g.n + 6)
    runs: list[tuple[list[Call], list]] = []
    for _ in range(n * max_attempts):
        if len(runs) >= n:
            break
        m = g.m0
        w: list[Call] = []
        rs: list = []
        while len(w) < max_len:
            if g.accepting(m) and w and rng.random() < p_stop:
                break
            en = [e for e in g.enabled_events(m) if e in cat.by_event]
            if cat.tau and (rng.random() < p_tau or not en):
                c = rng.choice(cat.tau)
                w.append(c)
                r = sample_result(path, c, rng)
                rs.append(r)
                m, _ = apply_outcome(path, m, c, r)
                if not en:
                    break
                continue
            if not en:
                break
            e = rng.choice(en)
            c = rng.choice(cat.by_event[e])
            w.append(c)
            m = g.execute(m, e)
            r = sample_result(path, c, rng)
            rs.append(r)
            m, _ = apply_outcome(path, m, c, r)
        if w and g.accepting(m) and replay(enf, w, results=rs).accepted_in_full:
            runs.append((w, rs))
    return runs


def random_conformant_runs(path: str, n: int, seed: int, max_len: int | None = None,
                           p_tau: float = 0.15, p_stop: float = 0.3, max_attempts: int = 50) -> list[list[Call]]:
    """The actions of random_conformant_runs_r (kept for callers that do not use results)."""
    return [w for w, _ in random_conformant_runs_r(path, n, seed, max_len, p_tau, p_stop, max_attempts)]


def conformant_traces_r(dom_name: str, v1_dir: Path, n: int) -> tuple[list[tuple[list[Call], list]], str]:
    """Up to n v1-conformant traces with their results (nested in n): recorded corpus sessions accepted in full by
    v1 (replayed with their results) when a corpus exists and has any, otherwise seeded random conformant runs of
    G with sampled results."""
    corpus = corpus_for(dom_name, v1_dir)
    if corpus is not None:
        acc = v1_accepted(dom_name, v1_dir, corpus)
        if acc:
            rng = random.Random(stable_seed("b2", dom_name, v1_dir.name))
            order = list(acc)
            rng.shuffle(order)
            sess = load_corpus(str(corpus))
            res = corpus_results(str(corpus))
            return [(sess[k].actions, res[k]) for k in order[:n]], "corpus"
    return random_conformant_runs_r(str(v1_dir), n, stable_seed("gen", dom_name, v1_dir.name)), "generated"


def conformant_traces(dom_name: str, v1_dir: Path, n: int) -> tuple[list[list[Call]], str]:
    """The actions of conformant_traces_r (kept for callers that do not use results, e.g. experiments/external)."""
    tr, src = conformant_traces_r(dom_name, v1_dir, n)
    return [w for w, _ in tr], src


# ------------------------------------------------------------------ metrics
def prf(rows: list[tuple[bool, bool]]) -> dict:
    """rows: (truth_breaking, predicted_reject). Positive class = breaking."""
    tp = sum(1 for t, p in rows if t and p)
    fp = sum(1 for t, p in rows if not t and p)
    fn = sum(1 for t, p in rows if t and not p)
    tn = sum(1 for t, p in rows if not t and not p)
    prec = tp / (tp + fp) if tp + fp else float("nan")
    rec = tp / (tp + fn) if tp + fn else float("nan")
    if tp:
        f1 = 2 * prec * rec / (prec + rec)
    elif tp + fn:
        f1 = 0.0
    else:
        f1 = float("nan")
    return {"n": len(rows), "tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": prec, "recall": rec, "f1": f1,
            "accepted_but_breaking": fn, "rejected_but_preserving": fp}


def fmt(x: Any, nd: int = 3) -> str:
    if x is None:
        return "-"
    if isinstance(x, bool):
        return str(x)
    if isinstance(x, float):
        if x != x:
            return "n/a"
        if x == int(x) and abs(x) >= 1000:
            return f"{int(x)}"
        return f"{x:.{nd}f}"
    return str(x)


def md_table(rows: list[dict], cols: list[str], nd: int = 3) -> str:
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(fmt(r.get(c), nd) for c in cols) + " |")
    return "\n".join(out)


def tex_escape(s: Any) -> str:
    s = str(s)
    for a, b in (("\\", "\\textbackslash{}"), ("_", "\\_"), ("%", "\\%"), ("&", "\\&"), ("#", "\\#"),
                 ("$", "\\$")):
        s = s.replace(a, b)
    return s


def tex_table(rows: list[dict], cols: list[str], headers: list[str] | None, caption: str, label: str,
              nd: int = 2, align: str | None = None, star: bool = False) -> str:
    headers = headers or cols
    align = align or ("l" + "r" * (len(cols) - 1))
    env = "table*" if star else "table"
    lines = [f"\\begin{{{env}}}[t]", "\\centering", f"\\caption{{{caption}}}", f"\\label{{{label}}}",
             "\\small", "\\setlength{\\tabcolsep}{3pt}", f"\\begin{{tabular}}{{{align}}}", "\\toprule",
             " & ".join(headers) + " \\\\", "\\midrule"]
    for r in rows:
        if r.get("_rule"):
            lines.append("\\midrule")
            continue
        lines.append(" & ".join(tex_escape(fmt(r.get(c), nd)) for c in cols) + " \\\\")
    lines += ["\\bottomrule", "\\end{tabular}", f"\\end{{{env}}}"]
    return "\n".join(lines) + "\n"


def write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, sort_keys=True, default=str), encoding="utf-8")


def mpl_or_skip(what: str):
    """matplotlib.pyplot configured as :func:`mpl`, or None (with a message) when matplotlib is not installed, so
    that a run on a machine without it still writes its result files."""
    try:
        return mpl()
    except ImportError as e:
        msg = f"{what}: skipped, matplotlib is not available ({e}); the result files are complete"
        print(msg, flush=True)
        log(msg, "figures")
        return None


def mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"pdf.fonttype": 42, "ps.fonttype": 42, "font.size": 8,
                         "axes.prop_cycle": matplotlib.cycler(color=PALETTE), "figure.dpi": 150,
                         "axes.spines.top": False, "axes.spines.right": False})
    return plt
