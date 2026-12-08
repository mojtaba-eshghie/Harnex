"""Fixed MCP server entry of the shared CODEX_HOME (config.toml `[mcp_servers.<name>]`), py -3.11 only.

    py -3.11 experiments/live/codex_mcp_server.py [<session_config.json>]

The shared config.toml cannot name a per-session server, so this launcher finds the session config
(written by run_session.py) from, in order: its first argument (the runner adds it per session with
`-c mcp_servers.<name>.args=[...]`), the ANCHOR_SESSION_CONFIG environment variable (forwarded by Codex via
`env_vars`), and runs the session's generated server.py (mcp_from_harness.py output for that harness version)
next to it, exactly as the Claude runs do (`py -3.11 <server.py> <session_config.json>`).
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path


def main() -> None:
    cfg = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("ANCHOR_SESSION_CONFIG")
    if not cfg or not Path(cfg).is_file():
        sys.stderr.write("codex_mcp_server: no session config (argument or ANCHOR_SESSION_CONFIG)\n")
        sys.exit(2)
    server = Path(cfg).resolve().parent / "server.py"
    sys.argv = [str(server), str(Path(cfg).resolve())]
    runpy.run_path(str(server), run_name="__main__")


if __name__ == "__main__":
    main()
