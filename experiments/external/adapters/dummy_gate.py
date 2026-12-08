"""Test adapter: a change gate that admits every upgrade (recall 0 on breaking cases). Used by tests/test_external.py."""
from __future__ import annotations

from pathlib import Path

import common as X


class DummyGate(X.ExternalGate):
    name = "dummy_gate"
    label = "Dummy gate (admit all)"

    def judge_case(self, case_dir: Path) -> X.GateVerdict:
        X.load_case(case_dir)              # exercises case loading
        return X.GateVerdict(X.ADMIT, "dummy")


def make() -> DummyGate:
    return DummyGate()
