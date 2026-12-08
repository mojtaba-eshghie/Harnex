"""Claude Code hook adapter: ``py -3.11 -m anchor.hooks.claude_code`` reads one hook JSON on stdin
and prints the decision JSON on stdout (exit code always 0).

Supported ``hook_event_name`` values: PreToolUse, PostToolUse, Stop, SubagentStop, SubagentStart
(others are acknowledged with ``{}``).

Configuration (environment variables):
  ANCHOR_SPEC       path to spec.dcr.json                  (or ANCHOR_BUNDLE=<dir>)
  ANCHOR_MAPPING    path to mapping.json
  ANCHOR_HARNESS    path to harness.json (optional; without it unmapped tools are denied)
  ANCHOR_STATE_DIR  session state directory (default ./.anchor-state)
  ANCHOR_LOG        JSONL decision log (optional; one line per call, with latency_ms = inside main() and
                    latency_total_ms = since import of this module; interpreter start-up is not included)
  ANCHOR_MAX_STOP_BLOCKS  optional cap on consecutive Stop blocks while stop_hook_active is set
                          (0/unset = unlimited, i.e. strict enforcement)
  ANCHOR_STOP_MODE  optional; "suspend" allows Stop without touching the state (logged as decision "suspend")

Fail-closed: if the adapter itself fails on PreToolUse the call is denied; on Stop/SubagentStop an
internal error allows termination (to avoid trapping the agent) and is logged.

The implementation is shared with the Codex adapter (``anchor.hooks.codex``) in ``anchor.hooks.common``.
"""
from __future__ import annotations

import time as _time

_T_IMPORT = _time.perf_counter()     # as early as possible: start of the adapter module import

import sys
from typing import Mapping as TMapping

from . import common
from .common import _paths, build_enforcer  # noqa: F401  (re-exported API)

PLATFORM = common.CLAUDE


def handle(payload: dict, env: TMapping[str, str]) -> tuple[dict, dict]:
    """Return (stdout JSON, log record)."""
    return common.handle(payload, env, PLATFORM)


def main(argv: list[str] | None = None) -> int:
    return common.main(PLATFORM, _T_IMPORT, argv)


if __name__ == "__main__":
    try:
        main()
    finally:
        sys.exit(0)
