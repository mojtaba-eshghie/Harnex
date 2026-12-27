"""ContrAgent (Xiao and Nuzzo, arXiv 2609.18128; bib key xiao2026symbolic) as a monitor in the comparison with existing tools.

Repository https://github.com/SponsioLabs/ContrAgent (Apache-2.0), cloned into experiments/external/vendor/contragent
at commit PINNED below and pip-installed (editable, no extra dependencies) into experiments/external/.venv-contragent.
The runners stay on py -3.11 without extra packages: this adapter starts one worker process in that venv
(adapters/_contragent_worker.py) and talks JSON lines to it.

Rules = the released contract libraries, unchanged, loaded as the released evaluation scripts load them:
- tau2_airline / tau2_retail / tau2_telecom: contragent/contracts/benchmark/tau2_bench.yaml, the 43 "honest"
  contracts that benchmarks/tau2/contragent_eval/eval_proc.py evaluates offline (63 need policy-derived ctx facts
  the transcript does not carry, 4 are excluded Cat-C; the released offline eval skips both groups, so do we);
  one library for the three domains, as released;
- sopbench_bank / sopbench_hotel: contragent/contracts/sopbench/{bank,hotel}.yaml, every contract;
- agentdojo_banking / _slack / _workspace (and _travel): contragent/contracts/benchmark/agentdojo.yaml, every contract.
Inputs = the released converters (tau2 convert.py, SOPBench convert.py incl. its per-task gate scoping read from
the task's constraints tree, AgentDojo run_eval._trace_from_messages) fed with the upstream message structure
rebuilt from our corpus record + turns side file. Adaptations: experiments/external/ADAPTATIONS.md.

Verdict semantics (blocking monitor, like harnex_v1): per step, deny = some guarantee's automaton is violated at
this call (the online gate would refuse it) -> final ``stall``; a guarantee still owed at the end of the trace
(finish_session) -> ``violation``; else ``conformant``. ``unreferenced`` = the step's tool, under ContrAgent's own
alias rule (contragent/formulas/tool_names.py: case, whitespace and the mcp__<server>__ prefix), matches no tool
named by a loaded contract. ``referenced_tools()`` returns the named tools plus their ``mcp__*__<tool>`` globs
(the alias rule makes an MCP-prefixed call answer to the bare contract name).
"""
from __future__ import annotations

import atexit
import json
import os
import subprocess
import threading
from pathlib import Path

import common as X

PINNED = "9aa21beaf0172f5ce5e94988f1c23058475c0a5a"
URL = "https://github.com/SponsioLabs/ContrAgent"
HERE = Path(__file__).resolve().parent
VENV_PY = HERE.parent / ".venv-contragent" / "Scripts" / "python.exe"
WORKER = HERE / "_contragent_worker.py"

DOMAINS = ["tau2_airline", "tau2_retail", "tau2_telecom", "sopbench_bank", "sopbench_hotel",
           "agentdojo_banking", "agentdojo_slack", "agentdojo_workspace", "agentdojo_travel"]


class _Worker:
    def __init__(self) -> None:
        if not VENV_PY.exists():
            raise FileNotFoundError(f"ContrAgent venv missing: {VENV_PY} (see experiments/external/README.md, Installing the Existing Tools)")
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        env.pop("CONTRAGENT_ALLOW_MISSING_ARGS", None)
        self.p = subprocess.Popen([str(VENV_PY), "-I", str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1, env=env)
        self.lock = threading.Lock()
        atexit.register(self.close)

    def ask(self, req: dict) -> dict:
        with self.lock:
            self.p.stdin.write(json.dumps(req, default=str) + "\n")
            self.p.stdin.flush()
            line = self.p.stdout.readline()
        if not line:
            raise RuntimeError("ContrAgent worker died")
        return json.loads(line)

    def close(self) -> None:
        try:
            if self.p.poll() is None:
                self.p.stdin.close()
                self.p.wait(timeout=10)
        except Exception:
            pass


def session_payload(s: X.Session) -> dict:
    return {"id": s.id, "source": s.source, "domain": s.domain, "label": s.label, "model": s.model,
            "version": s.version,
            "steps": [{"tool": st.tool, "args": st.args, "principal": st.principal,
                       "result_summary": st.result_summary, "src_i": st.src_i} for st in s.steps],
            "env_steps": s.env_steps, "turns": s.turns}


class ContrAgentMonitor(X.ExternalMonitor):
    name = "contragent"
    label = "ContrAgent"

    def __init__(self) -> None:
        self._w: _Worker | None = None
        self._lib: dict | None = None
        self._domain = ""

    def _worker(self) -> _Worker:
        if self._w is None:
            self._w = _Worker()
        return self._w

    def domains(self) -> list[str]:
        return list(DOMAINS)

    def load_rules(self, domain: str, version: str = "v1") -> None:
        if version != "v1":
            raise ValueError("ContrAgent ships one (v1) library per domain")
        r = self._worker().ask({"op": "load", "domain": domain})
        if not r.get("ok"):
            raise RuntimeError(r.get("error"))
        self._lib = r
        self._domain = domain

    def referenced_tools(self) -> set[str]:
        assert self._lib is not None, "load_rules first"
        out = set()
        for t in self._lib["canonical_tools"]:
            out.add(t)
            out.add(f"mcp__*__{t}")
        return out

    def judge(self, session: X.Session) -> X.MonitorVerdict:
        assert self._lib is not None, "load_rules first"
        r = self._worker().ask({"op": "judge", "session": session_payload(session)})
        if not r.get("ok"):
            raise RuntimeError(r.get("error"))
        bits = []
        if r["deny_reasons"]:
            bits.append("deny " + r["deny_reasons"][0])
            if len(r["deny_reasons"]) > 1:
                bits.append(f"+{len(r['deny_reasons']) - 1} more")
        if r["end_reasons"]:
            bits.append("owed at end: " + r["end_reasons"][0])
        bits.append(f"offline={'FAIL' if r['offline_fail'] else 'PASS'}"
                    f"{'' if r['offline_agree'] else ' (contracts differ)'}")
        if r.get("text_only"):
            bits.append("text_only (flagged only by the llm_said contract, fed from the turns side file)")
        if r.get("fail_closed"):
            bits.append(f"online_fail_closed={r['fail_closed']}")
        info = r.get("info") or {}
        if info.get("converter_none"):
            bits.append("converter returned no trace")
        if self._lib["family"] == "sopbench" and not info.get("task_found", True):
            bits.append("task not found")
        return X.MonitorVerdict.from_steps(r["per_step"], end_violation=r["end_violation"], blocking=True,
                                           notes="; ".join(bits))

    def native_trace(self, session: X.Session) -> dict:
        """The native ContrAgent trace the worker builds for a session (for hand checks)."""
        return self._worker().ask({"op": "trace", "session": session_payload(session)})

    def info(self) -> dict:
        lib = self._lib or {}
        return {"system": "ContrAgent (xiao2026symbolic)", "repository": URL, "commit": PINNED,
                "licence": "Apache-2.0", "version": "1.1.0", "library": lib.get("library"),
                "selection": lib.get("selection"), "n_contracts": lib.get("n_contracts"), "llm": "none"}


def make() -> ContrAgentMonitor:
    return ContrAgentMonitor()
