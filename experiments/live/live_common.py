"""Shared helpers for the live experiments (py -3.11 only).

- paths / JSON helpers
- spec_replay: replay a sequence of *executed* backend calls through (G, mu) with forced execution, so we
  can report every spec violation that actually happened in the backend (ground truth, independent of the
  enforcer's own state).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # project root
LIVE = Path(__file__).resolve().parent              # experiments/live


def fwd(p: str | Path) -> str:
    """Absolute forward-slash path (what Claude Code settings / mcp.json want on Windows)."""
    return str(Path(p).resolve()).replace("\\", "/")


def load_json(p: str | Path):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def dump_json(obj, p: str | Path) -> None:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, default=str)
    os.replace(tmp, p)


def read_jsonl(p: str | Path) -> list[dict]:
    p = Path(p)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def append_jsonl(p: str | Path, rec: dict) -> None:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, default=str) + "\n")


def load_domain(name_or_path: str) -> dict:
    p = Path(name_or_path)
    if not p.suffix:
        p = LIVE / "domains" / f"{name_or_path}.json"
    d = load_json(p)
    d["_path"] = str(p)
    return d


def bundle_dir(domain: dict, version: str) -> Path:
    return (ROOT / domain["bundles"][version]).resolve()


def mcp_prefix(server: str) -> str:
    return f"mcp__{server}__"


class SpecModel:
    """(G, mu, H) of an (unprefixed) bundle, for ground-truth analysis of executed backend calls."""

    def __init__(self, bdir: Path):
        from anchor.dcr import load_graph
        from anchor.harness import load_harness
        from anchor.mapping import load_mapping
        self.g = load_graph(bdir / "spec.dcr.json")
        self.mu = load_mapping(bdir / "mapping.json")
        self.h = load_harness(bdir / "harness.json")

    def event_of(self, tool: str, args: dict) -> str | None:
        from anchor.harness import Call
        r = self.mu.mu(Call(tool, dict(args)), self.h)
        return r.event if r.kind == "event" else None

    def tool_for_event(self, event: str) -> str | None:
        for r in self.mu.rules:
            if r.event == event and r.tool in self.h.tools:
                return r.tool
        return None

    def replay(self, calls: list[tuple[str, dict]]) -> dict:
        """Forced replay: every executed call's event is executed even if not enabled (it happened);
        each non-enabled step is a run violation."""
        g = self.g
        m = g.m0
        events, viol = [], []
        for k, (tool, args) in enumerate(calls):
            e = self.event_of(tool, args)
            if e is None or e not in g.index:
                continue
            events.append(e)
            if not g.enabled(m, e):
                viol.append({"step": k, "tool": tool, "event": e, "blocking": g.blocking(m, e)})
            m = g.execute_idx(m, g.index[e])
        return {"events": events, "run_violations": viol, "pending": g.pending_included(m),
                "accepting": g.accepting(m), "enabled": g.enabled_events(m), "marking": g.describe(m),
                "_marking": m}

    def enabled_now(self, calls: list[tuple[str, dict]]) -> list[str]:
        return self.replay(calls)["enabled"]
