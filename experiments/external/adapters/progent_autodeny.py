"""E3 gate variant of the comparison with existing tools: Progent's update check with the Auto-Deny approver (a deployment gate): an expansion is
rejected instead of sent for approval. Same export and same call as adapters/progent.py (see its docstring)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as X  # noqa: E402
from progent import Progent  # noqa: E402


class ProgentAutoDeny(Progent):
    name = "progent_autodeny"
    label = "Progent (expansion -> reject)"
    expansion_verdict = X.REJECT


def make() -> ProgentAutoDeny:
    return ProgentAutoDeny()
