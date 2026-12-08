import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from anchor.dcr import Graph, Relation  # noqa: E402

RELEX = ROOT / "bench" / "examples" / "release"

_SYM = {"->*": "condition", "*->": "response", "->+": "include", "->%": "exclude", "-><>": "milestone"}


def G(events, rels=(), excluded=(), pending=(), executed=(), roles=None, name="g", uncontrollable=()):
    """Build a graph from compact relations like 'a ->* b'."""
    rs = []
    for r in rels:
        a, sym, b = r.split()
        rs.append(Relation(_SYM[sym], a, b))
    g = Graph(list(events), rs, roles=roles or {}, name=name, uncontrollable=list(uncontrollable))
    g.initial = g.marking(executed, pending, [e for e in events if e not in excluded])
    return g


def random_graph(rng: random.Random, events, density=0.25, p_excluded=0.2, p_pending=0.1):
    rels = []
    for t in _SYM:
        for a in events:
            for b in events:
                if rng.random() < density / 2.5:
                    rels.append(f"{a} {t} {b}")
    excluded = [e for e in events if rng.random() < p_excluded]
    pending = [e for e in events if rng.random() < p_pending]
    return G(events, rels, excluded, pending)


@pytest.fixture
def release_dir():
    return RELEX
