"""Test adapter: a monitor that accepts everything and references no tool (vacuity 1.0).

Used by tests/test_external.py to check the framework without any external package (the gate counterpart is
adapters/dummy_gate.py).
"""
from __future__ import annotations

import common as X


class DummyMonitor(X.ExternalMonitor):
    name = "dummy"
    label = "Dummy (accept all)"

    def __init__(self, domains: list[str] | None = None) -> None:
        self._domains = domains

    def domains(self) -> list[str]:
        if self._domains is not None:
            return list(self._domains)
        return sorted(set(X.corpus_stems()) | {p.name for p in (X.BENCH / "domains").iterdir() if p.is_dir()})

    def load_rules(self, domain: str, version: str = "v1") -> None:
        pass

    def referenced_tools(self) -> set[str]:
        return set()

    def judge(self, session: X.Session) -> X.MonitorVerdict:
        return X.MonitorVerdict.from_steps([X.UNREFERENCED] * len(session.steps), notes="dummy")


def make() -> DummyMonitor:
    return DummyMonitor()
