"""LLM backend of the adjudication judge (adjudicate.py): the headless Claude Code CLI.

Stdlib only. One call = `claude -p --model <model> --output-format json` with the prompt on stdin, no tools, no MCP
servers, no settings or CLAUDE.md, no session persistence, run from an empty temporary directory. Answers are cached
under CACHE/<sha256(model, attempt, prompt)>.json, so a prompt is sent at most once per attempt number.
adjudicate.py sets CACHE and SYSTEM before the first call.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CACHE = Path(os.environ.get("CLAUDE_CLI_CACHE", str(ROOT / "results" / "external" / "adjudication" / "llm_cache")))
MODEL = os.environ.get("CLAUDE_CLI_MODEL", "haiku")
SYSTEM = "You are a helpful assistant. Follow the user's instructions exactly."


def claude_exe() -> str:
    env = os.environ.get("CLAUDE_CLI_EXE")
    if env:
        return env
    pats = glob.glob(os.path.expanduser("~/.vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude.exe"))
    if pats:
        def ver(p: str):
            v = p.split("anthropic.claude-code-")[1].split("-")[0]
            return tuple(int(x) for x in v.split(".") if x.isdigit())
        return sorted(pats, key=ver)[-1]
    return "claude"


def key(prompt: str, attempt: int = 0, model: str = MODEL) -> str:
    return hashlib.sha256(f"{model}\n{attempt}\n{prompt}".encode("utf-8")).hexdigest()


def cache_file(prompt: str, attempt: int = 0, model: str = MODEL) -> Path:
    k = key(prompt, attempt, model)
    return CACHE / k[:2] / f"{k}.json"


def cached(prompt: str, attempt: int = 0, model: str = MODEL) -> str | None:
    p = cache_file(prompt, attempt, model)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))["result"]
        except Exception:  # noqa: BLE001
            return None
    return None


def _run_cli(prompt: str, model: str, timeout: int = 240) -> dict:
    wd = Path(tempfile.gettempdir()) / "claude_cli_cwd"
    wd.mkdir(parents=True, exist_ok=True)
    cmd = [claude_exe(), "-p", "--model", model, "--output-format", "json", "--tools", "",
           "--no-session-persistence", "--system-prompt", SYSTEM, "--strict-mcp-config",
           "--setting-sources", "", "--disable-slash-commands"]
    r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", cwd=str(wd),
                       timeout=timeout)
    d = json.loads(r.stdout)
    if d.get("is_error") or d.get("subtype") != "success":
        raise RuntimeError(f"claude CLI error: {str(d)[:300]}")
    return d


def call(prompt: str, attempt: int = 0, model: str = MODEL, retries: int = 4) -> tuple[str, bool]:
    """(answer text, True if the CLI was invoked, False on a cache hit)."""
    hit = cached(prompt, attempt, model)
    if hit is not None:
        return hit, False
    last = None
    for k in range(retries):
        try:
            d = _run_cli(prompt, model)
            res = d.get("result") or ""
            models = sorted((d.get("modelUsage") or {}).keys())
            p = cache_file(prompt, attempt, model)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps({"model_arg": model, "models": models, "attempt": attempt,
                                       "prompt_sha256": key(prompt, attempt, model), "prompt": prompt,
                                       "result": res}, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, p)
            return res, True
        except Exception as e:  # noqa: BLE001  transient CLI / rate-limit failures
            last = e
            time.sleep(5 * (k + 1))
    raise RuntimeError(f"claude CLI failed after {retries} tries: {last}")
