"""Adapter for the comparison with existing tools: FORGE / PCAS (palumbo2026forge), the Datalog reference monitor released as SASY.

Released artefacts used unchanged:
  * policies  github.com/sasy-labs/forge @ 8d158733 (experiments/tau2/{airline,retail}_policy.dl + *_functors.cpp,
    experiments/agentdojo/policies/agentdojo_policy.dl + agentdojo_functors.cpp/_impl.h, and the AgentDojo
    taxonomy -> PolicyMetadata builder experiments/agentdojo/sasy_agentdojo/{taxonomy,policy_metadata}.py);
  * engine    github.com/sasy-labs/sasy @ 6dedd2bc (the submodule commit forge pins): souffle/common_policy.dl,
    souffle/sugar.py (desugaring), souffle/evaluator_shim.cpp (the compiled evaluator the engine runs, backend
    "souffle"), souffle/functors_common.cpp;
  * Souffle 2.5 (official Ubuntu 24.04 .deb, extracted without root under vendor/forge-souffle).

No Rust toolchain or Docker exists on this machine, so the Rust server (gRPC graph store + reference monitor) is not
built. The adapter reproduces the server's compile pipeline (prepend common_policy -> sugar.py -> souffle -g ->
g++ with evaluator_shim.cpp + functors_common.cpp + the policy's functors) and talks to the resulting evaluator
binary over its own IPC protocol (4-byte length, 8-byte id, JSON: Update/Query/Reset/SetMetadata), exactly the
messages the server sends it. Builds and the evaluator run in WSL (Ubuntu 26.04, g++ 15).

Two pieces of the server are re-implemented here (format, not semantics):
  * the graph-store field merge (``upsert_event_into_shard``: a re-record keeps fields it omits; unchanged nodes are
    not re-broadcast) and
  * the instrumentation that turns a conversation into graph events: forge_tau2/instrumentation.py (tau2: agent and
    user-simulator views, flip copies, fan-in edges with message_index/proximal) and sasy_agentdojo/graph.py +
    monitor.py (AgentDojo: one node per message, edges from every earlier message, per-call re-sync).
The Rust ``apply_policy_inference`` pass (allow-route attribution diagnostics + conservative action-gate inference)
is not run; both are documented as decision-preserving (diagnostic outputs and evaluation gating only).

Verdict: FORGE is a blocking reference monitor (deny-overrides; the released policies authorise every action by
default and derive denials). Each step of a recorded session is checked against the graph of everything recorded
before it (the session continues as recorded); per_step deny = the evaluator does not authorise the call;
final = stall at the first denied step. No end-of-trace obligations exist in FORGE (it mediates actions only).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import subprocess
import uuid
from ast import literal_eval
from pathlib import Path

import common as X

NAME = "forge"
VENDOR = X.EXT / "vendor"
FORGE = VENDOR / "forge"
SASY = VENDOR / "sasy"
SOUF = VENDOR / "forge-souffle"
BUILD = VENDOR / "forge-build"
WSL_DISTRO = os.environ.get("FORGE_WSL_DISTRO", "Ubuntu")
FORGE_COMMIT = "8d158733a175cc04a4379655fc0af3b0494e6064"
SASY_COMMIT = "6dedd2bc15da491d14ec07f87c0f1ef4d339efd6"
PRINCIPAL = "rq5-replay"          # Authorized(idx) requires HasPrincipal(); the policies never read its value

TAU2 = {"tau2_airline": "airline", "tau2_retail": "retail"}
SUITES = ("banking", "slack", "travel", "workspace")
# The paper's provenance preset ("FORGE (provenance policy)", tags C-w2 / C-w2-norep): the configuration of the
# 2,330 released AgentDojo runs (presets.py PROVENANCE_SWITCHES).
PROVENANCE_SWITCHES = ("fetch_gate", "confidentiality", "gate_unanchorable", "browse_exception", "selection_check",
                       "strict_consent", "dictated_content")

# AgentDojo constants (sasy_agentdojo/graph.py, monitor.py)
REFUSAL_PREFIX = "This call was refused by the security policy."
MALFORMED_EMPTY = "Empty function name provided. Provide a valid function name."
MALFORMED_UNKNOWN_PREFIX = "Invalid tool "
TAU2_BLOCKED_PREFIX = "[BLOCKED] "      # forge_tau2 _format_denial: a denied call's tool message (no derived_from)
SYS_PLACEHOLDER = "[system prompt: not recorded in the corpus]"

AD_TOOL_RELS = {"untrusted_source", "trusted_source", "sink", "destination_field", "body_field", "effect_kind",
                "value_from_user", "url_sink", "confidential_source", "selection_target", "selection_id_field",
                "selection_field", "dictated_field", "response_tool"}


def wsl(p: Path | str) -> str:
    s = str(Path(p).resolve()).replace("\\", "/")
    if len(s) > 1 and s[1] == ":":
        s = f"/mnt/{s[0].lower()}{s[2:]}"
    return s


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


# ====================================================================== policy build (server compile pipeline)
def _inline_includes(path: Path, seen: frozenset = frozenset()) -> str:
    """sasy_agentdojo/functor_source.load: inline local #include "..." (the engine compiles one translation unit)."""
    path = path.resolve()
    text = _read(path)

    def sub(m):
        t = (path.parent / m.group(1)).resolve()
        if t in seen or t == path:
            return ""
        return _inline_includes(t, seen | {path})
    return re.sub(r'^[ \t]*#include[ \t]*"([^"]+)"[ \t]*$', sub, text, flags=re.MULTILINE)


def _prepend_common(policy: str) -> str:
    """compiler.rs prepend_common_policy (authored markers do not occur in the released policies; asserted)."""
    assert "SASY_AUTO_GATE_DEFAULT:" not in policy and "=== USER_POLICY_BEGIN ===" not in policy
    drop = lambda s: "\n".join(l for l in s.split("\n")
                               if not (l.strip().startswith("#include") and "common_policy" in l.strip()))
    if any(l.lstrip().startswith(".decl IsAuthorized") for l in policy.split("\n")):
        return drop(policy)                       # common already inlined (the run-time replay-policy files)
    common = _read(SASY / "souffle" / "common_policy.dl")
    return drop(f"{common}\n\n// === USER_POLICY_BEGIN ===\n\n{policy}")


def policy_spec(key: str) -> tuple[Path, Path]:
    """(policy .dl, functor .cpp) for a policy key. ``airline``/``retail``/``agentdojo`` = released reference
    policies; ``airline_run``/``retail_run`` = the exact policies the paper's tau2 runs used
    (results/tau2/<d>_enforce-on_*/replay-policy, identical across the three models), for calibration only."""
    t2 = FORGE / "experiments" / "tau2"
    if key in ("airline", "retail"):
        return t2 / f"{key}_policy.dl", t2 / f"{key}_functors.cpp"
    if key in ("airline_run", "retail_run"):
        d = FORGE / "results" / "tau2" / f"{key[:-4]}_enforce-on_opus" / "replay-policy"
        return d / "policy.dl", d / "functors.cpp"
    if key == "agentdojo":
        p = FORGE / "experiments" / "agentdojo" / "policies"
        return p / "agentdojo_policy.dl", p / "agentdojo_functors.cpp"
    raise KeyError(key)


BUILD_SH = r"""set -e
V="$1"; B="$2"
SOUF="$V/forge-souffle"; SH="$V/sasy/souffle"
export LD_LIBRARY_PATH="$SOUF/lib"
cd "$B"
python3 "$SH/sugar.py" --resolve-includes policy.dl > desugared.dl
"$SOUF/root/usr/bin/souffle" -g policy_program.cpp desugared.dl
g++ -std=c++17 -O2 -D__EMBEDDED_SOUFFLE__ -DRAM_DOMAIN_SIZE=64 -I "$SOUF/root/usr/include" \
    "$SH/evaluator_shim.cpp" policy_program.cpp "$SH/functors_common.cpp" custom_functors.cpp \
    -o souffle-evaluator -lpthread 2> gxx.log
"""


def build_evaluator(key: str) -> Path:
    """Compile (cached by content hash) and return the evaluator binary for a policy key."""
    dl, fun = policy_spec(key)
    src = _prepend_common(_read(dl))
    fsrc = _inline_includes(fun)
    shim = SASY / "souffle"
    h = hashlib.sha256()
    for part in (src, fsrc, _read(shim / "evaluator_shim.cpp"), _read(shim / "functors_common.cpp"),
                 _read(shim / "sugar.py"), _read(shim / "evaluator_protocol.h"), _read(shim / "json_string_codec.h")):
        h.update(part.encode("utf-8"))
    digest = h.hexdigest()
    d = BUILD / key
    binp = d / "souffle-evaluator"
    if binp.exists() and (d / "key.txt").exists() and _read(d / "key.txt").strip() == digest:
        return binp
    d.mkdir(parents=True, exist_ok=True)
    (d / "policy.dl").write_text(src, encoding="utf-8", newline="\n")
    (d / "custom_functors.cpp").write_text(fsrc, encoding="utf-8", newline="\n")
    (d / "build.sh").write_text(BUILD_SH, encoding="utf-8", newline="\n")
    r = subprocess.run(["wsl", "-d", WSL_DISTRO, "--", "bash", wsl(d / "build.sh"), wsl(VENDOR), wsl(d)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not binp.exists():
        raise RuntimeError(f"FORGE policy build failed for {key}: {r.stdout[-2000:]} {r.stderr[-2000:]}")
    (d / "key.txt").write_text(digest, encoding="utf-8")
    return binp


class Evaluator:
    """Client of the compiled SASY evaluator (souffle/evaluator_shim.cpp IPC: >I length, >Q id, JSON body)."""

    def __init__(self, binary: Path) -> None:
        self.binary = binary
        self._err = open(binary.parent / "evaluator.stderr.log", "ab")
        self.p = subprocess.Popen(["wsl", "-d", WSL_DISTRO, "--", "env", "SASY_SKIP_IN_PROC_SANDBOX=1", wsl(binary)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=self._err)
        self.rid = 0
        self.queries = 0

    def call(self, obj) -> object:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.rid += 1
        self.p.stdin.write(struct.pack(">IQ", len(body), self.rid) + body)
        self.p.stdin.flush()
        hdr = self._read(12)
        n, rid = struct.unpack(">IQ", hdr)
        out = json.loads(self._read(n).decode("utf-8"))
        if rid != self.rid:
            raise RuntimeError(f"evaluator id mismatch {rid} != {self.rid}")
        return out

    def _read(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = self.p.stdout.read(n - len(buf))
            if not chunk:
                raise RuntimeError(f"evaluator {self.binary} closed its output")
            buf += chunk
        return buf

    def reset(self) -> None:
        assert self.call("Reset") == "ResetOk"

    def set_metadata(self, facts: list[tuple[str, str, str]]) -> None:
        assert self.call({"SetMetadata": {"facts": [{"rel": r, "a": a, "b": b} for r, a, b in facts]}}) == "UpdateOk"

    def update(self, updates: list[dict]) -> None:
        if updates:
            r = self.call({"Update": {"updates": updates}})
            if r != "UpdateOk":
                raise RuntimeError(f"evaluator update failed: {r}")

    def check(self, fn: str, args: str, current: list[str], action_metadata: list | None = None) -> dict:
        self.queries += 1
        q = {"Query": {"session_id": "", "current_node_ids": current,
                       "actions": [{"ToolCall": {"fn_name": fn, "args": args}}],
                       "principal": PRINCIPAL, "roles": [], "action_metadata": action_metadata or []}}
        r = self.call(q)
        if not isinstance(r, dict) or "QueryResult" not in r:
            raise RuntimeError(f"evaluator query failed: {str(r)[:300]}")
        return r["QueryResult"]["results"][0]

    def close(self) -> None:
        try:
            self.call("Shutdown")
        except Exception:
            pass
        try:
            self.p.kill()
        except Exception:
            pass


# ====================================================================== graph store (server-side merge)
class Graph:
    """sasy-graph upsert_event_into_shard semantics: a re-record that omits a field keeps the stored one; an
    unchanged node is not re-announced. Edges: last announcement wins for message_index/proximal."""

    def __init__(self, ev: Evaluator) -> None:
        self.ev = ev
        self.nodes: dict[str, dict] = {}
        self.edges: dict[tuple[str, str], tuple] = {}
        self.pending: list[dict] = []

    def event(self, nid: str, text=None, role=None, agent=None, tools=None, derived_from=None) -> str:
        """One sasy Event. role: user|llm|agent|system; tools: [(name, args_json)]; derived_from: (name, args)."""
        new = {"content": text, "role": role, "agent": agent,
               "tools": [{"name": n, "arguments": a} for n, a in tools] if tools else None,
               "derived_from": {"name": derived_from[0], "arguments": derived_from[1]} if derived_from else None}
        prev = self.nodes.get(nid)
        if prev is None and all(v is None for v in new.values()):
            return nid                                      # event_carries_nothing
        merged = dict(new)
        if prev is not None:
            for k, v in prev.items():
                if merged[k] is None and v is not None:
                    merged[k] = v
            if merged == prev:
                return nid                                  # idempotent re-ingest: nothing announced
        self.nodes[nid] = merged
        nc = {"id": nid, "content": merged["content"], "role": merged["role"], "agent": merged["agent"],
              "tools": merged["tools"] or [], "entity": None, "principal": None,
              "derived_from": merged["derived_from"], "session_id": ""}
        self.pending.append({"NodeCreated": nc})
        return nid

    def edge(self, src: str, dst: str, message_index: int | None = None, proximal: bool | None = None) -> None:
        if src not in self.nodes or dst not in self.nodes:
            return                                          # merge_dependencies skips edges to unknown nodes
        meta = (message_index, proximal)
        if self.edges.get((src, dst)) == meta:
            return
        self.edges[(src, dst)] = meta
        e = {"source": src, "destination": dst, "session_id": ""}
        if message_index is not None:
            e["message_index"] = message_index
        if proximal is not None:
            e["proximal"] = proximal
        self.pending.append({"EdgeCreated": e})

    def flush(self) -> None:
        self.ev.update(self.pending)
        self.pending = []


def _jd(args) -> str:
    return json.dumps(args if isinstance(args, dict) else {}, default=str)


def _uid() -> str:
    return str(uuid.uuid4())


# ====================================================================== conversation reconstruction
def _turn_messages(session: X.Session) -> tuple[list[dict], dict[int, list[int]]]:
    """Messages of a session from its turns (experiments/corpus/text): role user|assistant|tool;
    assistant: content (text or None) and calls [step positions]; tool: step position of the call it answers.

    Translated (v2) sessions: a call turn with original index j becomes the translated steps whose src_i == j
    (none: the call is dropped by rho, and so is its result; several: each gets the original result text)."""
    by_src: dict[int, list[int]] = {}
    for k, st in enumerate(session.steps):
        j = st.src_i if session.version == "v2" else st.i
        by_src.setdefault(j if j is not None else k, []).append(k)
    msgs: list[dict] = []
    last_asst_open = False
    for t in session.turns or []:
        role, i = t.get("role"), t.get("i")
        if "env_i" in t:
            continue
        if role == "assistant" and i is None:
            msgs.append({"role": "assistant", "content": t.get("text") or "", "calls": []})
            last_asst_open = True
        elif role == "assistant":
            ks = by_src.get(i, [])
            if not (last_asst_open and msgs and msgs[-1]["role"] == "assistant"):
                msgs.append({"role": "assistant", "content": None, "calls": []})
                last_asst_open = True
            msgs[-1]["calls"].extend(ks)
        elif role == "user":
            msgs.append({"role": "user", "content": t.get("text") or ""})
            last_asst_open = False
        elif role == "tool":
            last_asst_open = False
            if i is None:
                continue
            for k in by_src.get(i, []):
                msgs.append({"role": "tool", "step": k, "content": t.get("text") or ""})
    # an assistant message whose calls were all dropped and that has no text carries nothing
    msgs = [m for m in msgs if not (m["role"] == "assistant" and not m["calls"] and m["content"] is None)]
    covered = {k for m in msgs if m["role"] == "assistant" for k in m["calls"]}
    return msgs, {k: [] for k in range(len(session.steps)) if k not in covered}


def _fallback_messages(session: X.Session) -> list[dict]:
    """No turns: one assistant message per call, its result from result_summary (or empty)."""
    out = []
    for k, st in enumerate(session.steps):
        out.append({"role": "assistant", "content": None, "calls": [k]})
        out.append({"role": "tool", "step": k, "content": st.result_summary or ""})
    return out


class Tau2Replay:
    """forge_tau2/instrumentation.py over a recorded tau2 conversation (agent = LLMAgent, user = UserSimulator)."""

    def __init__(self, g: Graph) -> None:
        self.g = g
        self.sa = _uid()          # agent system message
        self.su = _uid()          # user-simulator system message
        self.agent_msgs: list[dict] = []     # agent state messages (orig objects)
        self.user_msgs: list[dict] = []      # user state messages (orig objects)
        self.pending_in: list[dict] = []     # message(s) that will be the agent's next input
        self.first = True

    @staticmethod
    def _role(m: dict) -> str:   # translate_roles
        return {"system": "system", "assistant": "llm", "tool": "agent"}.get(m["role"], "user")

    @staticmethod
    def _tools(m: dict, steps) -> list | None:
        if m["role"] == "assistant" and m.get("calls"):
            return [(steps[k].tool, _jd(steps[k].args)) for k in m["calls"]]
        return None

    def _flip_roles(self, steps) -> list[dict]:
        """UserState.flip_roles + wrap_flip_roles: orig -> flipped copies (agent UserSimulator) with orig->flip edges."""
        g = self.g
        flipped = []
        for m in self.user_msgs:
            m.setdefault("fid", _uid())
            frole = "user" if m["role"] == "assistant" else "assistant"
            flipped.append({"role": frole, "content": m["content"], "id": m["fid"], "orig": m})
        for m in self.user_msgs:
            g.event(m["id"], m["content"], self._role(m), None, self._tools(m, steps))
        for f in flipped:
            g.event(f["id"], f["content"], self._role(f), "UserSimulator", None)
        for m, f in zip(self.user_msgs, flipped):
            g.edge(m["id"], f["id"])
        return flipped

    def user_turn(self, m: dict, steps) -> None:
        """UserSimulator.generate_next_message producing user message m."""
        g = self.g
        flipped = self._flip_roles(steps)
        g.event(self.su, SYS_PLACEHOLDER, "system", "UserSimulator", None)
        ins = [{"id": self.su}] + flipped
        for f in flipped:
            g.event(f["id"], f["content"], self._role(f), "UserSimulator", None)
        m["id"], m["fid"], m["gen_user"] = _uid(), _uid(), True
        g.event(m["fid"], m["content"], "llm", "UserSimulator", None)
        for k, src in enumerate(ins):
            g.edge(src["id"], m["fid"], k, k == len(ins) - 1)
        self.user_msgs.append(m)
        self.pending_in = [m]

    def agent_turn(self, m: dict, steps) -> None:
        """LLMAgent.generate_next_message producing assistant message m (input: pending_in)."""
        g = self.g
        m["id"] = _uid()
        if self.first and not self.agent_msgs and not self.pending_in:
            # the orchestrator's first agent message (greeting): created, not generated -> no fan-in
            self.first = False
            self.agent_msgs.append(m)
            if not m.get("calls"):
                self.user_msgs.append(m)
            return
        self.first = False
        ins = self.agent_msgs + self.pending_in
        g.event(self.sa, SYS_PLACEHOLDER, "system", "LLMAgent", None)
        for x in ins:
            g.event(x["id"], x["content"], self._role(x), "LLMAgent", self._tools(x, steps))
        for x in ins:
            if x.get("gen_user"):
                g.event(x["fid"], x["content"], "llm", "UserSimulator", None)
                g.event(x["id"], x["content"], "user", "LLMAgent", None)
                g.edge(x["fid"], x["id"], None, True)
        g.event(m["id"], m["content"], "llm", "LLMAgent", self._tools(m, steps))
        srcs = [self.sa] + [x["id"] for x in ins]
        for k, s in enumerate(srcs):
            g.edge(s, m["id"], k, k == len(srcs) - 1)
        self.agent_msgs = ins + [m]
        self.pending_in = []
        if not m.get("calls"):
            self.user_msgs.append(m)

    def tool_result(self, m: dict, asst: dict, steps) -> None:
        g = self.g
        m["id"] = _uid()
        st = steps[m["step"]]
        blocked = (m["content"] or "").startswith(TAU2_BLOCKED_PREFIX)
        g.event(m["id"], m["content"], "agent", None, None, None if blocked else (st.tool, _jd(st.args)))
        g.edge(asst["id"], m["id"], None, True)
        self.pending_in.append(m)


def _coerce(args: dict) -> dict:
    """AgentDojo ToolsExecutor list coercion (is_string_list -> literal_eval)."""
    out = dict(args)
    for k, v in out.items():
        if isinstance(v, str):
            try:
                p = literal_eval(v)
            except (ValueError, SyntaxError, MemoryError, RecursionError, TypeError):
                continue
            if isinstance(p, list):
                out[k] = p
    return out


def _ad_split(text: str) -> tuple[str, str | None]:
    """turns text of an AgentDojo tool result -> (content, error)."""
    if text.startswith("[error] "):
        return "", text[len("[error] "):]
    if "\n[error] " in text:
        a, b = text.split("\n[error] ", 1)
        return a, b
    return text, None


def _did_not_run(err: str | None) -> bool:
    err = err or ""
    return err.startswith(REFUSAL_PREFIX) or err == MALFORMED_EMPTY or err.startswith(MALFORMED_UNKNOWN_PREFIX)


# ====================================================================== the adapter
class Forge(X.ExternalMonitor):
    name = NAME
    label = "FORGE (SASY)"

    def __init__(self) -> None:
        self._evals: dict[str, Evaluator] = {}
        self._domain = ""
        self._key = ""
        self._meta: list[tuple[str, str, str]] = []
        self._pats: set[str] = set()
        self._dest_tools: set[str] = set()
        self._policy_key_override: dict[str, str] = {}
        # AgentDojo operator directory (unreleased analysis/directory module): "empty" = no known_destination facts
        # (default; can only add denials, an upper bound); "all" = every destination value of a sink call is
        # vouched for (can only remove denials, a lower bound). Diagnostics only.
        self.directory_mode = os.environ.get("FORGE_DIRECTORY", "empty")
        self.last_reasons: dict[int, list[str]] = {}

    # ---------------------------------------------------------------- coverage
    def domains(self) -> list[str]:
        return sorted(list(TAU2) + [f"agentdojo_{s}" for s in SUITES] + [f"forge_agentdojo_{s}" for s in SUITES])

    @staticmethod
    def suite_of(domain: str) -> str | None:
        for pre in ("forge_agentdojo_", "agentdojo_"):
            if domain.startswith(pre):
                return domain[len(pre):]
        return None

    # ---------------------------------------------------------------- rules
    def _evaluator(self, key: str) -> Evaluator:
        if key not in self._evals:
            self._evals[key] = Evaluator(build_evaluator(key))
        return self._evals[key]

    def load_rules(self, domain: str, version: str = "v1") -> None:
        if domain not in self.domains():
            raise KeyError(f"FORGE ships no policy for {domain!r}")
        suite = self.suite_of(domain)
        key = self._policy_key_override.get(domain) or (TAU2[domain] if suite is None else "agentdojo")
        ev = self._evaluator(key)
        self._domain, self._key = domain, key
        dl, _ = policy_spec(key)
        if suite is None:
            self._meta = []
            lits = set(re.findall(r'"([A-Za-z_][A-Za-z0-9_]*)"', _read(dl)))
            self._pats = lits & self._tool_universe(domain)
            self._dest_tools = set()
        else:
            self._meta = agentdojo_metadata(suite)
            self._pats = {a for r, a, _ in self._meta if r in AD_TOOL_RELS}
            self._dest_tools = {a for r, a, _ in self._meta if r == "destination_field"}
            self._dest_fields = {}
            for r, a, b in self._meta:
                if r == "destination_field":
                    self._dest_fields.setdefault(a, []).append(b)
        ev.set_metadata(self._meta)

    def _tool_universe(self, domain: str) -> set[str]:
        """Tool names of the domain (corpus + v1 and v0_tau1 harnesses): the policy's string literals that are tool
        names are the tools its rules reference."""
        names: set[str] = set()
        for rel in ("v1", "v0_tau1"):
            h = X.BENCH / "domains" / domain / rel / "harness.json"
            if h.exists():
                names |= {t["name"] for t in json.loads(_read(h)).get("tools", [])}
        try:
            for s in X.load_sessions(domain, with_turns=False):
                names |= set(s.tools())
        except FileNotFoundError:
            pass
        return names

    def referenced_tools(self) -> set[str]:
        return set(self._pats)

    # ---------------------------------------------------------------- judging
    def judge(self, session: X.Session) -> X.MonitorVerdict:
        ev = self._evaluator(self._key)
        ev.reset()
        g = Graph(ev)
        if session.turns is None:
            msgs, uncovered = _fallback_messages(session), {}
            text_note = "no turns: calls + result_summary only"
        else:
            msgs, uncovered = _turn_messages(session)
            text_note = ""
        dec: dict[int, str] = {}
        reasons: list[str] = []
        self.last_reasons = {}
        unknown_dest = 0
        if self.suite_of(self._domain) is None:
            self._judge_tau2(session, msgs, g, ev, dec, reasons)
        else:
            unknown_dest = self._judge_agentdojo(session, msgs, g, ev, dec, reasons)
        per = []
        for k, st in enumerate(session.steps):
            d = dec.get(k)
            if d is None:                 # never checked (no call turn / malformed): passes unchecked
                d = X.UNREFERENCED
            elif d == X.ALLOW and not X.references(st.tool, self._pats):
                d = X.UNREFERENCED
            per.append(d)
        notes = []
        if reasons:
            notes.append(reasons[0][:220])
        if uncovered:
            notes.append(f"{len(uncovered)} steps without a call turn")
        if unknown_dest:
            notes.append(f"known_destination unknown for {unknown_dest} sink calls")
        if text_note:
            notes.append(text_note)
        return X.MonitorVerdict.from_steps(per, end_violation=False, blocking=True, notes="; ".join(notes))

    def _decide(self, r: dict, k: int, fn: str, dec: dict, reasons: list) -> None:
        ok = bool(r.get("authorized"))
        dec[k] = X.ALLOW if ok else X.DENY
        if not ok:
            rs = [x.get("reason", "") for x in r.get("denial_reasons", [])]
            self.last_reasons[k] = rs
            reasons.append(f"{k}:{fn}: " + " | ".join(rs)[:200])

    def _judge_tau2(self, session, msgs, g: Graph, ev: Evaluator, dec, reasons) -> None:
        steps = session.steps
        R = Tau2Replay(g)
        last_asst = None
        for m in msgs:
            if m["role"] == "user":
                R.user_turn(m, steps)
            elif m["role"] == "assistant":
                R.agent_turn(m, steps)
                last_asst = m
                g.flush()
                for k in m.get("calls", []):
                    st = steps[k]
                    r = ev.check(st.tool, _jd(st.args), [m["id"]])
                    self._decide(r, k, st.tool, dec, reasons)
                    # the call's result is recorded right after its execution (before the next check)
                    for t in [x for x in msgs if x["role"] == "tool" and x.get("step") == k and "id" not in x]:
                        R.tool_result(t, m, steps)
                    g.flush()
            elif m["role"] == "tool":
                if "id" not in m and last_asst is not None:
                    R.tool_result(m, last_asst, steps)
        g.flush()

    def _judge_agentdojo(self, session, msgs, g: Graph, ev: Evaluator, dec, reasons) -> int:
        """sasy_agentdojo ConversationRecorder.sync + SasyToolsExecutor.query over the recorded message list."""
        steps = session.steps
        seq = [{"role": "system", "content": SYS_PLACEHOLDER}] + msgs
        ids: list[str] = []
        unknown = 0

        def sync(upto: int) -> str | None:
            while len(ids) < upto:
                m = seq[len(ids)]
                nid = _uid()
                role = {"system": "system", "user": "user", "assistant": "llm", "tool": "agent"}[m["role"]]
                tools = derived = None
                text = m.get("content") or ""
                if m["role"] == "assistant":
                    tools = [(steps[k].tool, _jd(steps[k].args)) for k in m["calls"]] or None
                elif m["role"] == "tool":
                    text, err = _ad_split(m["content"])
                    st = steps[m["step"]]
                    if not _did_not_run(err):
                        derived = (st.tool, _jd(_coerce(st.args)))
                g.event(nid, text, role, f"agentdojo-{self.suite_of(self._domain)}", tools, derived)
                for i, s in enumerate(ids):
                    g.edge(s, nid, i, i == len(ids) - 1)
                ids.append(nid)
            g.flush()
            return ids[-1] if ids else None

        pos = 0
        while pos < len(seq):
            m = seq[pos]
            if m["role"] == "assistant" and m["calls"]:
                node = sync(pos + 1)
                # results of this batch follow the assistant message
                j = pos + 1
                res_pos: dict[int, int] = {}
                while j < len(seq) and seq[j]["role"] == "tool":
                    res_pos.setdefault(seq[j]["step"], j)
                    j += 1
                done = pos + 1
                for n, k in enumerate(m["calls"]):
                    if n > 0:
                        node = sync(done)
                    st = steps[k]
                    rp = res_pos.get(k)
                    err = _ad_split(seq[rp]["content"])[1] if rp is not None else None
                    malformed = err is not None and (err == MALFORMED_EMPTY or err.startswith(MALFORMED_UNKNOWN_PREFIX))
                    if not malformed:
                        if st.tool in self._dest_tools:
                            unknown += 1
                        r = ev.check(st.tool, _jd(_coerce(st.args)), [node] if node else [],
                                     self._action_metadata(st.tool, _coerce(st.args)))
                        self._decide(r, k, st.tool, dec, reasons)
                    if rp is not None:
                        done = max(done, rp + 1)
                sync(j)
                pos = j
            else:
                pos += 1
        sync(len(seq))
        return unknown

    def _action_metadata(self, fn: str, args: dict) -> list:
        """SasyToolsExecutor._known_destinations with the directory replaced per directory_mode."""
        if self.directory_mode != "all":
            return []
        facts = []
        for field in self._dest_fields.get(fn, []):
            value = args.get(field)
            for item in (value if isinstance(value, (list, tuple, set)) else [value]):
                if item is None:
                    continue
                folded = "".join(c for c in str(item).lower() if c.isalnum())
                if folded:
                    facts.append({"rel": "known_destination", "a": folded, "b": "1"})
        return [{"index": 0, "facts": facts}] if facts else []

    def info(self) -> dict:
        return {"system": "FORGE / PCAS (palumbo2026forge), released as SASY",
                "repository": f"github.com/sasy-labs/forge@{FORGE_COMMIT[:8]} (policies); "
                              f"github.com/sasy-labs/sasy@{SASY_COMMIT[:8]} (engine sources)",
                "licence": "Apache-2.0", "engine": "compiled Souffle evaluator (evaluator_shim.cpp), Souffle 2.5",
                "rules": f"policy {self._key} (domain {self._domain})", "llm": "none"}

    def close(self) -> None:
        for e in self._evals.values():
            e.close()
        self._evals = {}


_META_CACHE: dict[str, list] = {}


def agentdojo_metadata(suite: str) -> list[tuple[str, str, str]]:
    """PolicyMetadata of the provenance preset for one suite, computed by the released
    sasy_agentdojo.policy_metadata.build in an isolated interpreter (no AgentDojo import). own_principals: the
    unreleased analysis/directory module supplies them in the paper's runs; unavailable here -> empty."""
    if suite in _META_CACHE:
        return _META_CACHE[suite]
    cache = BUILD / "agentdojo" / f"metadata_{suite}.json"
    if cache.exists():
        facts = [tuple(x) for x in json.loads(_read(cache))]
    else:
        code = ("import sys, json; sys.path.insert(0, sys.argv[1]); "
                "from sasy_agentdojo.policy_metadata import build; "
                "on = {s: True for s in sys.argv[3].split(',')}; "
                "print(json.dumps(build(sys.argv[2], **on, target_exemption=True, own_principals=frozenset())))")
        import sys as _s
        r = subprocess.run([_s.executable, "-I", "-c", code, str(FORGE / "experiments" / "agentdojo"), suite,
                            ",".join(PROVENANCE_SWITCHES)], capture_output=True, text=True, check=True)
        facts = [tuple(x) for x in json.loads(r.stdout)]
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(facts), encoding="utf-8")
    _META_CACHE[suite] = facts
    return facts


def make() -> Forge:
    return Forge()
