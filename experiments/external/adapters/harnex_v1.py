"""Reference adapter: our own v1 process-model monitor (the Harnex enforcer on bench/domains/<d>/v1), wrapped as an
ExternalMonitor so that E1 and E2 compare like with like.

Semantics are those of the offline replay (experiments/offline/rq2a_replay.py), with tool outcomes: every step goes through Enforcer.pre_tool_use; denied steps are recorded and skipped
(their result is not recorded: the call was not admitted), replay continues; an admitted step's result
(``Step.result``: the turns side file's full text, else result_summary; common.step_results) goes through
Enforcer.post_call, which executes the outcome event of the bundle's post rules; a step without a
recorded result is closed without one (no outcome step). An outcome event that is not enabled is a *model error*
(Enforcer semantics): counted in ``MonitorVerdict.model_errors``, never a denial or a violation.

per_step: deny = the enforcer denies the step (an explicit deny rule of mu, an event not enabled, or fail-closed);
allow = a pre-call mapping rule matches the tool and the step is allowed; unreferenced = no pre-call mapping rule
matches the tool (read-only catalog tools pass as tau, tools outside the catalog are denied fail-closed and count
as deny). final: stall at the first denied step; else violation when the final marking is not accepting (pending
obligations); else conformant. The offline replay's ``conforms`` equals final != stall; ``accepted_in_full`` equals
final == conformant. Vacuity (referenced_tools) is over the pre-call rules, as before.
"""
from __future__ import annotations

import common as X
from harnex.enforcer import Enforcer

DOMAIN_BUNDLES = {**X.ELIGIBLE, "release": "release/v1", "coding_agent": "coding_agent/v1"}


class HarnexV1(X.ExternalMonitor):
    name = "harnex_v1"
    label = "Harnex v1 model"

    def __init__(self) -> None:
        self._enf: Enforcer | None = None
        self._bundle = None
        self._domain = ""
        self._sid = 0

    def domains(self) -> list[str]:
        out = []
        for d, rel in DOMAIN_BUNDLES.items():
            if X.OC.is_bundle(X.BENCH / "domains" / rel):
                out.append(d)
        for stem in X.corpus_stems():
            if stem.startswith("forge_agentdojo_") and X.bundle_dir_for(stem) is not None:
                out.append(stem)
        return sorted(set(out))

    def bundle_dir(self, domain: str, version: str = "v1"):
        if version != "v1":
            d = X.BENCH / "domains" / domain / version
        else:
            d = X.bundle_dir_for(domain) or (X.BENCH / "domains" / DOMAIN_BUNDLES.get(domain, f"{domain}/v1"))
        if not X.OC.is_bundle(d):
            raise FileNotFoundError(f"no bundle for {domain!r} {version!r}: {d}")
        return d

    def load_rules(self, domain: str, version: str = "v1") -> None:
        d = self.bundle_dir(domain, version)
        self._bundle = X.OC.bundle(str(d))
        b = self._bundle
        self._enf = Enforcer(b.graph, b.mapping, b.harness)
        self._domain = domain

    def referenced_tools(self) -> set[str]:
        assert self._bundle is not None, "load_rules first"
        return {r.tool for r in self._bundle.mapping.rules if r.phase == "pre"}

    def judge(self, session: X.Session) -> X.MonitorVerdict:
        assert self._enf is not None, "load_rules first"
        enf = self._enf
        post = bool(enf.mapping.post_rules)
        self._sid += 1
        sid = f"rq5_{self._sid}"
        pats = self.referenced_tools()
        per = []
        reasons = []
        n_out = 0
        for st in session.steps:
            a = st.call()
            d = enf.pre_tool_use(sid, a)
            if not d.allow:
                per.append(X.DENY)
                r = enf.mapping.mu(a, enf.harness)
                tag = f"deny rule #{r.rule}: " if r.kind == "deny" and r.explicit else ""
                reasons.append(f"{st.i}:{tag}{d.reason}")
                continue
            per.append(X.ALLOW if X.references(st.tool, pats) else X.UNREFERENCED)
            if post:
                if st.result is None:
                    enf.close_without_result(sid)
                else:
                    n_out += enf.post_call(sid, a, st.result).event is not None
        s = enf._sessions.pop(sid, None)
        enf._locks.pop(sid, None)
        m = s.marking if s is not None else enf.graph.m0
        merr = [e for e in (s.model_errors if s is not None else [])]
        accepting = enf.graph.accepting(m)
        note = reasons[0][:200] if reasons else ("" if accepting else
                                                 "pending at end: " + ",".join(enf.graph.pending_included(m))[:200])
        if merr:
            note = (note + "; " if note else "") + "model errors: " + ",".join(
                f"{e['kind']}:{e.get('event') or ''}" for e in merr[:3])
        v = X.MonitorVerdict.from_steps(per, end_violation=not accepting, blocking=True, notes=note)
        v.model_errors = len(merr)
        return v

    def info(self) -> dict:
        return {"system": "Harnex (this paper)", "rules": f"bench/domains/<d>/v1 (domain {self._domain}), pre and "
                "post rules (tool outcomes from the turns side files, else result_summary)"}


def make() -> HarnexV1:
    return HarnexV1()
