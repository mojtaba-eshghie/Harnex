"""OpenAI Codex CLI hook adapter: ``py -3.11 -m anchor.hooks.codex`` reads one Codex hook JSON on stdin and
prints the decision JSON on stdout (exit code always 0).

Same decisions (same Enforcer), same JSONL record (plus ``platform="codex"``, ``session_file``, ``anchor``,
``turn_id`` and, on PreToolUse, ``kind`` in {catalog, shell_denied, non_catalog}) as the Claude Code adapter;
the implementation is ``anchor.hooks.common`` with ``platform="codex"``.

Codex events handled: PreToolUse (deny = ``hookSpecificOutput.permissionDecision: "deny"``; allow = ``{}``),
PostToolUse (recorded), Stop (``{"decision": "block", "reason": ...}`` continues the session with ``reason``
as the next prompt), SubagentStart/SubagentStop; others are acknowledged with ``{}``.

Per-session parameters: the hook command is fixed in the shared CODEX_HOME/config.toml (``anchor init-hooks
--platform codex``), so parameters are looked up per call: ``ANCHOR_SESSION_FILE`` (env), else
``anchor_session.json`` in the hook cwd (= session work dir) or its parent, else ANCHOR_* env variables.
See ``anchor.hooks.common`` for the file format and the catalog-only (anchor off) mode.
"""
from __future__ import annotations

import time as _time

_T_IMPORT = _time.perf_counter()

import sys
from typing import Mapping as TMapping

from . import common

PLATFORM = common.CODEX
SHELL_TOOLS = common.SHELL_TOOLS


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
