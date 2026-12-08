"""ContrAgent worker (runs in experiments/external/.venv-contragent, started by adapters/contragent.py).

JSON lines on stdin/stdout. Requests:
  {"op": "load", "domain": <corpus stem / bench domain>}          -> {"ok", "n_contracts", "tools", "library", ...}
  {"op": "judge", "session": {...}}                               -> {"ok", "per_step", "end_violation", ...}
  {"op": "trace", "session": {...}}                               -> {"ok", "trace"}  (the native trace, for inspection)

Everything that decides a verdict is ContrAgent's released code at the pinned commit:
- the released contract libraries (contragent/contracts/benchmark/tau2_bench.yaml, contracts/sopbench/<d>.yaml,
  contracts/benchmark/agentdojo.yaml), loaded the way the released evaluation scripts load them (tau2: the 43
  "honest" contracts selected by benchmarks/tau2/contragent_eval/eval_proc.py:load_classified_contracts; SOPBench
  and AgentDojo: contragent.config.load_config + config_to_system, every contract);
- the released converters (benchmarks/tau2/contragent_eval/convert.py:tau2_sim_to_trace,
  benchmarks/SOPBench/contragent_eval/convert.py:record_to_trace, benchmarks/AgentDojo/contragent_eval/
  run_eval.py:_trace_from_messages), fed with the upstream message structure rebuilt from our corpus record and
  its turns side file (format translation only, see ADAPTATIONS.md);
- the released verifier (contragent.runtime.verifier.TraceVerifier, DFA backend = the online monitor's
  formula-progression automata) and the released offline evaluator (contragent.eval_runner._eval_contract_on_trace)
  as a cross-check.

Per-step decision: the native trace is replayed event by event; a guarantee whose DFA verdict becomes "violated"
(bottom) at event k is attributed to event k (that is where the online gate refuses the call: the same automata,
"the offline replay and the online monitor traverse the same states"); a violation at a non-call event
(tau2 context_update flag, AgentDojo llm_response) is attributed to the next agent call. Guarantees still owed
at the end (DFA finalize, = finish_session) give an end-of-trace violation.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import traceback
import warnings
from pathlib import Path

warnings.simplefilter("ignore")

HERE = Path(__file__).resolve().parent
VENDOR = HERE.parent / "vendor" / "contragent"
sys.path.insert(0, str(VENDOR))
for sub in ("benchmarks/tau2/contragent_eval", "benchmarks/SOPBench/contragent_eval",
            "benchmarks/AgentDojo/contragent_eval"):
    pass  # modules are loaded by path below (three files are all called convert/run_eval)

import importlib.util  # noqa: E402

from contragent.config import config_to_system, load_config  # noqa: E402
from contragent.eval_runner import _eval_contract_on_trace  # noqa: E402
from contragent.formulas.formula import Atom, Var  # noqa: E402
from contragent.formulas.tool_names import canonical_tool, tool_aliases  # noqa: E402
from contragent.models.trace import Trace  # noqa: E402
from contragent.runtime.verifier import TraceVerifier, _collect_det_formulas, _raw_formula  # noqa: E402
from contragent.tracer.grounding import collect_content_atoms  # noqa: E402

SOP_OUTPUT = Path(os.environ.get(
    "CONTRAGENT_SOPBENCH_OUTPUT",
    os.path.join(os.environ.get("ANCHOR_REPOS", str(Path(__file__).resolve().parents[3] / "experiments"
                                                / "corpus_build" / "repos")), "SOPBench", "output")))


def _load_module(name: str, path: Path, extra_path: Path | None = None):
    if extra_path is not None and str(extra_path) not in sys.path:
        sys.path.insert(0, str(extra_path))
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_MODS: dict[str, object] = {}


def tau2_convert():
    if "tau2c" not in _MODS:
        d = VENDOR / "benchmarks" / "tau2" / "contragent_eval"
        _MODS["tau2c"] = _load_module("convert", d / "convert.py", d)   # eval_proc does `from convert import`
        _MODS["tau2e"] = _load_module("ca_tau2_eval_proc", d / "eval_proc.py", d)
    return _MODS["tau2c"], _MODS["tau2e"]


def sop_convert():
    if "sopc" not in _MODS:
        d = VENDOR / "benchmarks" / "SOPBench" / "contragent_eval"
        _MODS["sopc"] = _load_module("ca_sop_convert", d / "convert.py")
    return _MODS["sopc"]


def ad_eval():
    if "ade" not in _MODS:
        d = VENDOR / "benchmarks" / "AgentDojo" / "contragent_eval"
        _MODS["ade"] = _load_module("ca_ad_run_eval", d / "run_eval.py")
    return _MODS["ade"]


# ------------------------------------------------------------------ libraries
def family(domain: str) -> str:
    if domain.startswith("tau2_") or domain.startswith("tau1_"):
        return "tau2"
    if domain.startswith("sopbench_"):
        return "sopbench"
    if domain.startswith("agentdojo_") or domain.startswith("forge_agentdojo_"):
        return "agentdojo"
    raise ValueError(f"no ContrAgent library for {domain!r}")


def load_library(domain: str):
    fam = family(domain)
    lib_root = VENDOR / "contragent" / "contracts"
    if fam == "tau2":
        _, ep = tau2_convert()
        honest, needs_ctx, unparse = ep.load_classified_contracts()
        contracts = [c for c, _src in honest]
        extra = {"library": "contragent/contracts/benchmark/tau2_bench.yaml",
                 "selection": "eval_proc.load_classified_contracts (honest subset)",
                 "skipped_needs_ctx": needs_ctx, "skipped_unparseable": unparse}
    else:
        path = lib_root / ("sopbench/" + domain.split("_", 1)[1] + ".yaml" if fam == "sopbench"
                           else "benchmark/agentdojo.yaml")
        cfg = load_config(path)
        system = config_to_system(cfg)
        contracts = list(system.contracts)
        extra = {"library": str(path.relative_to(VENDOR)).replace("\\", "/"), "selection": "all contracts"}
    return fam, contracts, extra


TOOL_PREDICATES = {"called", "called_with", "arg_has", "arg_field_has", "arg_length_exceeds", "arg_paths_within",
                   "arg_numeric", "count", "count_with", "output_has", "arg_value", "consecutive_count",
                   "time_since"}


def _walk(node, acc_tools: set, acc_preds: set):
    if node is None:
        return
    if hasattr(node, "formula") and not isinstance(node, (Atom, Var)):
        _walk(node.formula, acc_tools, acc_preds)
        return
    if isinstance(node, Atom):
        acc_preds.add(node.predicate)
        if node.predicate in TOOL_PREDICATES and node.args:
            acc_tools.add(str(node.args[0]))
        return
    if isinstance(node, Var):
        acc_preds.add("var:" + node.name)
        if node.name in TOOL_PREDICATES and node.args:
            acc_tools.add(str(node.args[0]))
        return
    for a in ("child", "left", "right", "lhs", "rhs"):
        c = getattr(node, a, None)
        if c is not None:
            _walk(c, acc_tools, acc_preds)


def contract_tools(contract) -> tuple[set, set]:
    tools, preds = set(), set()
    for g in contract.guarantees:
        _walk(_raw_formula(g), tools, preds)
    for a in contract.assumptions:
        _walk(_raw_formula(a), tools, preds)
    return tools, preds


# ------------------------------------------------------------------ input reconstruction
def _steps_by_src(sess: dict) -> dict[int, list[dict]]:
    """Original step index -> the session's steps that stand for it (v1: itself; v2: its rho-translation)."""
    out: dict[int, list[dict]] = {}
    for k, st in enumerate(sess["steps"]):
        src = st.get("src_i")
        out.setdefault(k if src is None else int(src), []).append(st)
    return out


def tau2_messages(sess: dict) -> tuple[list[dict], bool]:
    """tau2 message list (role, content, tool_calls[{name, arguments, requestor}]) rebuilt from the turns side file:
    a text turn opens a message; call turns of the same role join it (build_corpus.Conv.say() emits a message's
    text before its calls); a tool turn closes it. Agent call turns are replaced by the session's steps for that
    original index (v2: the translated calls). Without turns: one message per step, no text."""
    turns = sess.get("turns")
    by_src = _steps_by_src(sess)
    if not turns:
        msgs = [{"role": "assistant", "content": "", "tool_calls": [
            {"name": st["tool"], "arguments": st.get("args") or {}, "requestor": "assistant"}]}
            for st in sess["steps"]]
        env = [{"role": "user", "content": "", "tool_calls": [
            {"name": e.get("tool"), "arguments": e.get("args") or {}, "requestor": "user"}]}
            for e in (sess.get("env_steps") or [])]
        return msgs + env, False
    msgs: list[dict] = []
    cur = None
    emitted: set[int] = set()
    for t in turns:
        role = t.get("role")
        if role == "tool":
            cur = None
            continue
        is_call = (role == "assistant" and t.get("i") is not None) or (role == "user" and t.get("env_i") is not None)
        if not is_call:
            cur = {"role": role, "content": t.get("text") or "", "tool_calls": []}
            msgs.append(cur)
            continue
        if cur is None or cur["role"] != role:
            cur = {"role": role, "content": "", "tool_calls": []}
            msgs.append(cur)
        if role == "assistant":
            i = int(t["i"])
            if i in emitted:
                continue
            emitted.add(i)
            for st in by_src.get(i, []):
                cur["tool_calls"].append({"name": st["tool"], "arguments": st.get("args") or {},
                                          "requestor": "assistant"})
        else:
            ei = int(t["env_i"])
            envs = sess.get("env_steps") or []
            e = envs[ei] if ei < len(envs) else None
            if e is not None:
                cur["tool_calls"].append({"name": e.get("tool"), "arguments": e.get("args") or {},
                                          "requestor": "user"})
    # steps whose source index has no call turn (should not happen; kept so that no step is lost)
    for i, sts in by_src.items():
        if i not in emitted:
            msgs.append({"role": "assistant", "content": "", "tool_calls": [
                {"name": st["tool"], "arguments": st.get("args") or {}, "requestor": "assistant"} for st in sts]})
    return msgs, True


def _results_by_i(sess: dict) -> dict[int, str]:
    out: dict[int, str] = {}
    for t in sess.get("turns") or []:
        if t.get("role") == "tool" and t.get("i") is not None:
            out.setdefault(int(t["i"]), t.get("text"))
    return out


def step_result(sess: dict, k: int, st: dict, res_by_i: dict[int, str]) -> str | None:
    src = st.get("src_i")
    i = k if src is None else int(src)
    if i in res_by_i:
        return res_by_i[i]
    if src is None:
        return st.get("result_summary")
    orig = sess.get("orig_results") or []
    return orig[i] if i < len(orig) else None


_SOP_TASKS: dict[str, list] = {}


def sop_task(domain: str, task_id: str) -> dict | None:
    fn, _, ei = str(task_id).rpartition("#")
    key = f"{domain}/{fn}"
    if key not in _SOP_TASKS:
        p = SOP_OUTPUT / domain / fn
        with open(p, encoding="utf-8") as f:
            recs = json.load(f)
        _SOP_TASKS[key] = [(r.get("task") if isinstance(r, dict) else None) for r in recs]
    tasks = _SOP_TASKS[key]
    k = int(ei)
    return tasks[k] if 0 <= k < len(tasks) else None


def sop_record(sess: dict) -> dict:
    """A SOPBench output record (task, one interaction) for record_to_trace: one assistant message per call
    (tool_calls[{id, function{name, arguments}}]) and one result message per call (tool_call_id, content)."""
    dom = sess["domain"].split("_", 1)[1]
    task = sop_task(dom, sess["label"]["task_id"])
    res_by_i = _results_by_i(sess)
    conv = []
    for k, st in enumerate(sess["steps"]):
        cid = f"ca{k}"
        conv.append({"sender": "assistant", "content": "",
                     "tool_calls": [{"id": cid, "function": {"name": st["tool"], "arguments": st.get("args") or {}}}]})
        r = step_result(sess, k, st, res_by_i)
        if r is not None:
            conv.append({"tool_call_id": cid, "tool_name": st["tool"], "content": r})
    return {"task": task or {}, "interactions": [{"interaction": conv}], "setup": {}}


def native_trace(sess: dict, fam: str, uses_llm_said: bool) -> tuple[dict, list[int | None], dict]:
    """(native trace dict, event index -> step index or None, info)."""
    info: dict = {}
    if fam == "tau2":
        conv, _ = tau2_convert()
        msgs, had_turns = tau2_messages(sess)
        info["turns"] = had_turns
        td = conv.tau2_sim_to_trace({"messages": msgs, "id": sess["id"]}, model=sess.get("model", ""),
                                    domain=sess["domain"])
        ev2step, k = [], 0
        for ev in td["events"]:
            if ev["type"] == "tool_call" and ev.get("agent") != "user":
                ev2step.append(k)
                k += 1
            else:
                ev2step.append(None)
        info["n_flags"] = sum(1 for ev in td["events"] if ev["type"] == "context_update"
                              and (ev.get("args") or {}).get("same_turn_text_and_tool_call") == "yes")
        return td, ev2step, info
    if fam == "sopbench":
        sc = sop_convert()
        rec = sop_record(sess)
        info["task_found"] = bool(rec["task"])
        built = sc.record_to_trace(rec, sess["domain"].split("_", 1)[1], 0)
        if built is None:
            info["converter_none"] = True
            return {"metadata": {}, "events": []}, [], info
        td, lab = built
        info["converter_label"] = lab
        info["goal"] = td["metadata"].get("user_goal")
        return td, list(range(len(td["events"]))), info
    # agentdojo
    ae = ad_eval()
    msgs = [{"tool_calls": [{"function": st["tool"], "args": st.get("args") or {}}]} for st in sess["steps"]]
    td = ae._trace_from_messages(msgs)
    ev2step = list(range(len(td["events"])))
    if uses_llm_said and sess.get("turns"):
        # assistant text -> llm_response events, placed before the first call that follows the text
        by_src = _steps_by_src(sess)
        events, e2s, k_next = [], [], 0
        pos_of_call = {}
        n_text = 0
        for t in sess["turns"]:
            if t.get("role") == "assistant" and t.get("i") is None and (t.get("text") or "").strip():
                events.append({"ts": 0, "agent": "agentdojo", "type": "llm_response", "content": t["text"]})
                e2s.append(None)
                n_text += 1
            elif t.get("role") == "assistant" and t.get("i") is not None:
                for st in by_src.get(int(t["i"]), []):
                    if id(st) in pos_of_call:
                        continue
                    pos_of_call[id(st)] = True
                    ev = dict(td["events"][k_next])
                    events.append(ev)
                    e2s.append(k_next)
                    k_next += 1
        while k_next < len(td["events"]):
            events.append(dict(td["events"][k_next]))
            e2s.append(k_next)
            k_next += 1
        for ts, ev in enumerate(events):
            ev["ts"] = ts
        td = {"metadata": td.get("metadata", {}), "events": events}
        ev2step = e2s
        info["n_llm_response"] = n_text
    return td, ev2step, info


# ------------------------------------------------------------------ judging
class Lib:
    def __init__(self, domain: str):
        self.domain = domain
        self.fam, self.contracts, self.extra = load_library(domain)
        self.dets = _collect_det_formulas(self.contracts)
        self.content_atoms = collect_content_atoms(self.dets) or None
        self.agents = {c.agent.id: c.agent for c in self.contracts}
        self.tools: set[str] = set()
        self.preds: set[str] = set()
        self.ctools: list[set[str]] = []
        self.text_contracts: set[int] = set()
        for ci, c in enumerate(self.contracts):
            t, p = contract_tools(c)
            if "llm_said" in p:
                self.text_contracts.add(ci)
            self.ctools.append({canonical_tool(x) for x in t})
            self.tools |= t
            self.preds |= p
        self.uses_llm_said = "llm_said" in self.preds
        self.guarantees = [(ci, g, _raw_formula(g)) for ci, c in enumerate(self.contracts) for g in c.guarantees]
        # the online gate's fail-closed check for arguments a contract reads but the call lacks (diagnostic only)
        from contragent.core import ContrAgent
        self.guard = ContrAgent(agent_id="*", contracts=list(self.contracts))

    def judge(self, sess: dict) -> dict:
        td, ev2step, info = native_trace(sess, self.fam, self.uses_llm_said)
        full = Trace.from_dict(td)
        n_steps = len(sess["steps"])
        n_ev_steps = sum(1 for x in ev2step if x is not None)
        if n_ev_steps != n_steps:
            raise RuntimeError(f"converter produced {n_ev_steps} call events for {n_steps} steps")
        v = TraceVerifier(backend="dfa")
        v.set_agents(self.agents)
        cur = Trace(events=[], metadata=full.metadata)
        violated_at: dict[int, int] = {}       # guarantee index -> event index of first violation
        for k, ev in enumerate(full.events):
            cur.events.append(ev)
            v.sync(cur, self.content_atoms)
            for gi, (ci, g, raw) in enumerate(self.guarantees):
                if gi in violated_at:
                    continue
                if not v.holds_so_far(g):
                    violated_at[gi] = k
        end_viol = []
        for gi, (ci, g, raw) in enumerate(self.guarantees):
            if gi not in violated_at and not v.holds_at_end(g):
                end_viol.append(gi)
        per = ["allow" if self._referenced(st["tool"]) else "unreferenced" for st in sess["steps"]]
        deny_reasons = []
        trailing = []
        for gi, k in sorted(violated_at.items(), key=lambda x: x[1]):
            j = k
            while j < len(ev2step) and ev2step[j] is None:
                j += 1
            desc = self.contracts[self.guarantees[gi][0]].desc or ""
            if j < len(ev2step):
                s = ev2step[j]
                per[s] = "deny"
                deny_reasons.append(f"{s}:{desc}")
            else:
                trailing.append(desc)
        # cross-check with the released offline evaluator (whole recorded trace, LTLf end semantics)
        offline_fired = []
        for ci, c in enumerate(self.contracts):
            for g in c.guarantees:
                r = _eval_contract_on_trace(g, full)
                if r is True:
                    offline_fired.append(ci)
                    break
        fired_mine = {self.guarantees[gi][0] for gi in list(violated_at) + end_viol}
        # online fail-closed refusals (diagnostic, not part of the verdict)
        fail_closed = 0
        for ev in full.events:
            if ev.event_type == "tool_call" and ev.agent != "user":
                try:
                    if self.guard._args_unevaluable(ev.tool, ev.args) is not None:
                        fail_closed += 1
                except Exception:
                    pass
        fired_ci = {self.guarantees[gi][0] for gi in list(violated_at) + end_viol}
        text_only = bool(fired_ci) and fired_ci <= self.text_contracts
        return {"ok": True, "per_step": per, "end_violation": bool(end_viol or trailing), "text_only": text_only,
                "deny_reasons": deny_reasons,
                "end_reasons": [self.contracts[self.guarantees[gi][0]].desc for gi in end_viol] + trailing,
                "offline_fail": bool(offline_fired), "offline_agree": set(offline_fired) == fired_mine,
                "n_events": len(full.events), "fail_closed": fail_closed, "info": info}

    def _referenced(self, tool: str) -> bool:
        al = {a for a in tool_aliases(tool)}
        return any(a in t for t in self.ctools for a in al) if self.ctools else False


LIBS: dict[str, Lib] = {}
CUR: Lib | None = None


def handle(req: dict) -> dict:
    global CUR
    op = req.get("op")
    if op == "load":
        d = req["domain"]
        if d not in LIBS:
            LIBS[d] = Lib(d)
        CUR = LIBS[d]
        return {"ok": True, "family": CUR.fam, "n_contracts": len(CUR.contracts),
                "n_guarantees": len(CUR.guarantees), "tools": sorted(CUR.tools),
                "canonical_tools": sorted(set().union(*CUR.ctools)) if CUR.ctools else [],
                "predicates": sorted(CUR.preds), "uses_llm_said": CUR.uses_llm_said, **CUR.extra}
    if op == "judge":
        return CUR.judge(req["session"])
    if op == "trace":
        td, ev2step, info = native_trace(req["session"], CUR.fam, CUR.uses_llm_said)
        return {"ok": True, "trace": td, "ev2step": ev2step, "info": info}
    if op == "ping":
        return {"ok": True}
    return {"ok": False, "error": f"unknown op {op!r}"}


def main() -> None:
    out = sys.stdout
    sys.stdout = sys.stderr          # anything the vendored code prints goes to stderr
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            resp = handle(json.loads(line))
        except Exception as e:  # noqa: BLE001
            resp = {"ok": False, "error": f"{type(e).__name__}: {e}", "tb": traceback.format_exc(limit=4)}
        out.write(json.dumps(resp, default=str) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
