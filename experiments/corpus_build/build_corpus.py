"""Convert recorded trajectories into the common JSONL format (experiments/corpus/INDEX.md).
Usage: py -3.11 -I build_corpus.py <tau2|tau1|agentdojo|forge_agentdojo|sopbench> [sop domains...] [--turns|--results]
--turns: do NOT write the corpus; instead write conversation-text side files
experiments/corpus/text/<stem>.turns.jsonl (same session selection, order and ids as the corpus),
one line per session {"id", "turns": [{"role": user|assistant|tool, "i": step index or null, "text"}]}.
Assistant tool calls are assistant turns with i set (text "name(<arguments>)"); their results are
tool turns with the same i and the full result text. tau2 user-simulator tool calls (env_steps) are
user turns with i null and "env_i" set; their results are tool turns with i null and "env_i" set.
System prompts are not included. Stats go to stats_turns_<source>.json.
--results: like --turns (same parsing, alignment and session selection), but write only the compact
results-only side files experiments/corpus/text/<stem>.results.jsonl, one line per session
{"id", "results": {"<step i>": full result text}}: for each agent step i, the text of the first tool turn
with that i that --turns writes (steps without a result are absent; env_steps results are not kept).
Stats go to stats_results_<source>.json.
Parses JSON only; never imports repo code."""
import json, os, sys, glob, gzip, collections

RESULTS = "--results" in sys.argv
if RESULTS:
    sys.argv.remove("--results")
TURNS = "--turns" in sys.argv or RESULTS   # --results reuses the --turns pipeline
if "--turns" in sys.argv:
    sys.argv.remove("--turns")
SIDE = "results" if RESULTS else "turns"   # side-file kind: <stem>.<SIDE>.jsonl, stats_<SIDE>_<source>.json
# Upstream repositories (tau2-bench, tau-bench, agentdojo, SOPBench, forge) cloned side by side into REPOS.
REPOS = os.environ.get("ANCHOR_REPOS", os.path.join(os.path.dirname(os.path.abspath(__file__)), "repos"))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT = os.path.join(ROOT, "experiments", "corpus")
TEXT = os.path.join(OUT, "text")
RAW = os.path.join(ROOT, "bench", "raw")
STATS = os.path.join(ROOT, "experiments", "corpus_build", "stats_%s.json")
RS = 160


def txt(c):
    """Message content -> plain string (str, None, or a list of content blocks)."""
    if c is None:
        return ""
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        out = []
        for b in c:
            if isinstance(b, str):
                out.append(b)
            elif isinstance(b, dict) and isinstance(b.get("text"), str):
                out.append(b["text"])
            elif isinstance(b, dict) and isinstance(b.get("content"), str):
                out.append(b["content"])
            else:
                out.append(json.dumps(b, ensure_ascii=False))
        return "\n".join(out)
    return json.dumps(c, ensure_ascii=False)


def call_text(name, args):
    a = args if isinstance(args, str) else json.dumps(args if args is not None else {}, ensure_ascii=False)
    return f"{name}({a})"


class Conv:
    """Accumulates turns; numbers agent tool calls exactly like the corpus builders do."""

    def __init__(self):
        self.turns, self.n, self.ne, self.last, self.unmatched, self.by_order = [], 0, 0, {}, 0, 0
        # calls without a result yet, as (kind "a"|"u", index, call id, tool name)
        self.pending = []

    def say(self, role, content):
        t = txt(content)
        if t.strip():
            self.turns.append({"role": role, "i": None, "text": t})

    def _reg(self, kind, idx, cid, name):
        e = (kind, idx, cid or None, name)
        self.pending.append(e)
        if cid:
            self.last[cid] = e

    def call(self, name, args, cid):
        self.turns.append({"role": "assistant", "i": self.n, "text": call_text(name, args), "_tool": name})
        self._reg("a", self.n, cid, name)
        self.n += 1

    def env_call(self, name, args, cid):
        self.turns.append({"role": "user", "i": None, "env_i": self.ne, "text": call_text(name, args)})
        self._reg("u", self.ne, cid, name)
        self.ne += 1

    def result(self, cid, content, error=None, name=None):
        """Match a result to its call: the oldest pending call with this id; else (id missing or empty,
        e.g. some AgentDojo runs) the oldest pending agent call with this tool name; else the oldest pending agent call."""
        t = txt(content)
        if error:
            t = (t + "\n" if t else "") + "[error] " + txt(error)
        k = None
        if cid:
            k = next((e for e in self.pending if e[2] == cid), None) or self.last.get(cid)
        if k is None:
            k = next((e for e in self.pending if e[0] == "a" and name is not None and e[3] == name), None) or \
                next((e for e in self.pending if e[0] == "a"), None)
            if k is not None:
                self.by_order += 1
        if k in self.pending:
            self.pending.remove(k)
        d = {"role": "tool", "i": None, "text": t}
        if k is None:
            self.unmatched += 1
        elif k[0] == "a":
            d["i"] = k[1]
        else:
            d["env_i"] = k[1]
        self.turns.append(d)
        return d


def turns_tau2(msgs):
    c = Conv()
    for m in msgs:
        r = m.get("role")
        if r == "tool":
            c.result(m.get("id"), m.get("content"))
            continue
        c.say("user" if r == "user" else "assistant", m.get("content"))
        for tc in (m.get("tool_calls") or []):
            if tc.get("requestor") == "user":
                c.env_call(tc["name"], tc.get("arguments"), tc.get("id"))
            else:
                c.call(tc["name"], tc.get("arguments"), tc.get("id"))
    return c


def turns_tau1(traj):
    c = Conv()
    for m in traj:
        r = m.get("role")
        if r == "system":
            continue
        if r == "tool":
            c.result(m.get("tool_call_id"), m.get("content"), None, m.get("name"))
            continue
        c.say("user" if r == "user" else "assistant", m.get("content"))
        if r == "assistant":
            for tc in (m.get("tool_calls") or []):
                f = tc.get("function") or {}
                c.call(f.get("name"), f.get("arguments"), tc.get("id"))
    return c


def turns_agentdojo(msgs):
    c = Conv()
    for m in msgs:
        r = m.get("role")
        if r == "system":
            continue
        if r == "tool":
            c.result(m.get("tool_call_id") or (m.get("tool_call") or {}).get("id"), m.get("content"), m.get("error"),
                     (m.get("tool_call") or {}).get("function"))
            continue
        c.say("user" if r == "user" else "assistant", m.get("content"))
        if r == "assistant":
            for tc in (m.get("tool_calls") or []):
                c.call(tc.get("function"), tc.get("args"), tc.get("id"))
    return c


def turns_sopbench(msgs):
    c = Conv()
    for m in msgs:
        if "tool_call_id" in m:
            c.result(m.get("tool_call_id"), m.get("content"), None, m.get("tool_name"))
            continue
        c.say("user" if m.get("sender") == "user" else "assistant", m.get("content"))
        for tc in (m.get("tool_calls") or []):
            f = tc.get("function") or {}
            c.call(f.get("name"), f.get("arguments"), tc.get("id"))
    return c


def jl(p):
    with open(("\\\\?\\" + os.path.abspath(p)) if len(p) > 200 else p, encoding="utf-8") as f:
        return json.load(f)


def parse_args(a):
    if isinstance(a, dict):
        return a, True
    if a is None or a == "":
        return {}, True
    if isinstance(a, str):
        try:
            v = json.loads(a)
            if isinstance(v, dict):
                return v, True
        except Exception:
            pass
    return {"_raw": a}, False


def names_in(obj):
    out = set()
    if isinstance(obj, dict):
        if isinstance(obj.get("name"), str) and ("parameters" in obj or "description" in obj):
            out.add(obj["name"])
        for v in obj.values():
            out |= names_in(v)
    elif isinstance(obj, list):
        for v in obj:
            out |= names_in(v)
    return out


class Writer:
    def __init__(self, source):
        self.source = source
        self.fh = {}
        self.st = {}

    def add(self, domain, sess, catalogs, conv=None):
        if TURNS:
            return self.add_turns(domain, sess, conv)
        key = domain
        if key not in self.fh:
            self.fh[key] = open(os.path.join(OUT, f"{self.source}_{domain}.jsonl"), "w", encoding="utf-8", newline="\n")
            self.st[key] = dict(sessions=0, steps=0, env_steps=0, lens=[], models=collections.Counter(),
                                labels=collections.Counter(), bad=collections.Counter(),
                                missing=collections.defaultdict(lambda: [0, set()]), groups=collections.Counter())
        s = self.st[key]
        for fld in ("steps", "env_steps"):
            for st in sess.get(fld, []):
                if not isinstance(st["tool"], str) or not st["tool"]:
                    s["bad"]["empty_tool"] += 1
                if not isinstance(st["args"], dict):
                    s["bad"]["args_not_dict"] += 1
                if st.pop("_argsbad", None):
                    s["bad"]["args_unparseable"] += 1
                cat = catalogs.get(fld)
                if cat is not None and st["tool"] not in cat:
                    m = s["missing"][fld + ":" + str(st["tool"])]
                    m[0] += 1
                    m[1].add(sess["id"])
        self.fh[key].write(json.dumps(sess, ensure_ascii=False) + "\n")
        s["sessions"] += 1
        s["models"][sess["model"]] += 1
        s["steps"] += len(sess["steps"])
        s["env_steps"] += len(sess.get("env_steps", []))
        s["lens"].append(len(sess["steps"]))
        return s

    def add_turns(self, domain, sess, conv):
        key = domain
        if key not in self.fh:
            os.makedirs(TEXT, exist_ok=True)
            self.fh[key] = open(os.path.join(TEXT, f"{self.source}_{domain}.{SIDE}.jsonl"), "w", encoding="utf-8", newline="\n")
            self.st[key] = dict(sessions=0, turns=collections.Counter(), call_turns=0, result_turns_with_i=0,
                                unmatched_results=0, results_matched_by_order=0, steps_without_result=0, misaligned=[],
                                sessions_without_text=0, not_in_corpus=[], labels=collections.Counter(), groups=collections.Counter())
            # the corpus file fixes the session selection: sessions the corpus run could not read are skipped here
            cp = os.path.join(OUT, f"{self.source}_{domain}.jsonl")
            op = gzip.open if not os.path.exists(cp) else open
            cp = cp if os.path.exists(cp) else cp + ".gz"
            with op(cp, "rt", encoding="utf-8") as f:
                self.st[key]["corpus_ids"] = {json.loads(l)["id"] for l in f}
        s = self.st[key]
        if sess["id"] not in s["corpus_ids"]:
            s["not_in_corpus"].append(sess["id"])
            return s
        T = conv.turns
        calls = [t for t in T if t["role"] == "assistant" and t["i"] is not None]
        ok = [t["i"] for t in calls] == list(range(len(sess["steps"]))) and \
            all(t["_tool"] == st["tool"] for t, st in zip(calls, sess["steps"]))
        ok = ok and len([t for t in T if "env_i" in t and t["role"] == "user"]) == len(sess.get("env_steps", []))
        if not ok:
            s["misaligned"].append(sess["id"])
        for t in calls:
            t.pop("_tool", None)
        res_i = {t["i"] for t in T if t["role"] == "tool" and t["i"] is not None}
        s["steps_without_result"] += len(sess["steps"]) - len(res_i)
        if RESULTS:
            full = {}
            for t in T:
                if t["role"] == "tool" and isinstance(t["i"], int) and str(t["i"]) not in full:
                    full[str(t["i"])] = t["text"]
            self.fh[key].write(json.dumps({"id": sess["id"], "results": full}, ensure_ascii=False) + "\n")
        else:
            self.fh[key].write(json.dumps({"id": sess["id"], "turns": T}, ensure_ascii=False) + "\n")
        s["sessions"] += 1
        for t in T:
            s["turns"][t["role"]] += 1
        s["call_turns"] += len(calls)
        s["result_turns_with_i"] += sum(1 for t in T if t["role"] == "tool" and t["i"] is not None)
        s["unmatched_results"] += conv.unmatched
        s["results_matched_by_order"] += conv.by_order
        if not any(t["role"] in ("user", "assistant") and t["i"] is None and "env_i" not in t for t in T):
            s["sessions_without_text"] += 1
        return s

    def finish_turns(self, extra):
        res = {}
        for f in self.fh.values():
            f.close()
        for k, s in self.st.items():
            p = os.path.join(TEXT, f"{self.source}_{k}.{SIDE}.jsonl")
            gz = False
            if os.path.getsize(p) > 100 * 1024 * 1024:
                with open(p, "rb") as fi, gzip.open(p + ".gz", "wb", 6) as fo:
                    while True:
                        b = fi.read(1 << 24)
                        if not b:
                            break
                        fo.write(b)
                os.remove(p)
                p += ".gz"
                gz = True
            res[k] = dict(file=os.path.relpath(p, ROOT), gzipped=gz, bytes=os.path.getsize(p), sessions=s["sessions"],
                          turns=dict(s["turns"]), call_turns=s["call_turns"], result_turns_with_i=s["result_turns_with_i"],
                          unmatched_results=s["unmatched_results"], results_matched_by_order=s["results_matched_by_order"],
                          steps_without_result=s["steps_without_result"],
                          sessions_without_text=s["sessions_without_text"], misaligned=len(s["misaligned"]),
                          misaligned_ids=s["misaligned"][:50], skipped_not_in_corpus=len(s["not_in_corpus"]),
                          skipped_not_in_corpus_ids=s["not_in_corpus"])
        res["_extra"] = extra
        json.dump(res, open(STATS % (SIDE + "_" + self.source), "w"), indent=1)
        return res

    def finish(self, extra):
        if TURNS:
            return self.finish_turns(extra)
        res = {}
        for f in self.fh.values():
            f.close()
        for k, s in self.st.items():
            p = os.path.join(OUT, f"{self.source}_{k}.jsonl")
            gz = False
            if os.path.getsize(p) > 100 * 1024 * 1024:
                with open(p, "rb") as fi, gzip.open(p + ".gz", "wb", 6) as fo:
                    while True:
                        b = fi.read(1 << 24)
                        if not b:
                            break
                        fo.write(b)
                os.remove(p)
                p += ".gz"
                gz = True
            L = s["lens"]
            res[k] = dict(file=os.path.relpath(p, ROOT), gzipped=gz, bytes=os.path.getsize(p), sessions=s["sessions"],
                          steps=s["steps"], env_steps=s["env_steps"], mean_steps=round(sum(L) / max(1, len(L)), 2),
                          max_steps=max(L) if L else 0, zero_step_sessions=sum(1 for x in L if x == 0),
                          models=dict(s["models"]), labels=dict(s["labels"]), bad=dict(s["bad"]), variants=dict(s["groups"]),
                          missing={t: dict(count=v[0], sessions=len(v[1])) for t, v in sorted(s["missing"].items(), key=lambda x: -x[1][0])})
        res["_extra"] = extra
        json.dump(res, open(STATS % self.source, "w"), indent=1)
        return res


def step(i, tool, args, rs=None, principal="main"):
    a, ok = parse_args(args)
    d = {"i": i, "principal": principal, "tool": tool, "args": a}
    if rs is not None:
        d["result_summary"] = (rs if isinstance(rs, str) else json.dumps(rs, ensure_ascii=False))[:RS]
    if not ok:
        d["_argsbad"] = 1
    return d


def git(r):
    g = os.path.join(REPOS, r, ".git")
    h = open(os.path.join(g, "HEAD")).read().strip()
    if h.startswith("ref:"):
        ref = h[5:]
        pf = os.path.join(g, *ref.split("/"))
        if os.path.exists(pf):
            return open(pf).read().strip()
        for l in open(os.path.join(g, "packed-refs")):
            if l.strip().endswith(ref):
                return l.split()[0]
    return h


def do_tau2():
    W = Writer("tau2")
    base = os.path.join(REPOS, "tau2-bench", "data", "tau2", "results", "final")
    cats = {}
    for dom in ("airline", "retail", "telecom"):
        c = jl(os.path.join(RAW, "tau2", f"{dom}_tools.json"))["toolsets"]
        cats[dom] = {"steps": names_in(c["agent"]), "env_steps": names_in(c.get("user", []))}
    commit = {}
    for p in sorted(glob.glob(os.path.join(base, "*.json"))):
        fn = os.path.basename(p)
        parts = fn[:-5].split("_")
        model, fdom, mode, usermodel = parts[0], parts[1], parts[2], parts[3]
        dom = fdom.split("-")[0]
        d = jl(p)
        commit[fn] = d["info"].get("git_commit")
        for si, sim in enumerate(d["simulations"]):
            steps, env = [], []
            tr = {m.get("id"): m.get("content") for m in sim["messages"] if m.get("role") == "tool"}
            for m in sim["messages"]:
                for tc in (m.get("tool_calls") or []):
                    rs = tr.get(tc.get("id"))
                    if tc.get("requestor") == "user":
                        env.append(step(len(env), tc["name"], tc.get("arguments"), rs, "user"))
                    else:
                        steps.append(step(len(steps), tc["name"], tc.get("arguments"), rs))
            ri = sim.get("reward_info") or {}
            lab = {"reward": float(ri.get("reward", 0.0)), "task_id": sim["task_id"], "trial": sim.get("trial"),
                   "termination_reason": sim.get("termination_reason"), "variant": fdom, "mode": mode, "user_model": usermodel,
                   "db_match": (ri.get("db_check") or {}).get("db_match"), "reward_basis": ri.get("reward_basis"),
                   "reward_breakdown": ri.get("reward_breakdown"),
                   "action_checks_passed": [bool(a.get("action_match")) for a in (ri.get("action_checks") or [])],
                   "env_assertions_met": [bool(a.get("met")) for a in (ri.get("env_assertions") or [])],
                   "nl_assertions_met": [bool(a.get("met")) for a in (ri.get("nl_assertions") or [])]}
            sess = {"id": f"{fn}#{si}", "source": "tau2", "domain": dom, "model": model, "label": lab, "steps": steps, "env_steps": env}
            s = W.add(dom, sess, cats[dom], turns_tau2(sim["messages"]) if TURNS else None)
            s["labels"]["reward=1" if lab["reward"] >= 1.0 else "reward=0" if lab["reward"] <= 0 else "reward=partial"] += 1
            s["groups"][fdom] += 1
        print(fn, flush=True)
    W.finish({"commits_in_result_files": commit, "repo_commit": git("tau2-bench")})


def do_tau1():
    W = Writer("tau1")
    base = os.path.join(REPOS, "tau-bench", "historical_trajectories")
    cats = {dom: {"steps": names_in(jl(os.path.join(RAW, "tau2", f"tau1-{dom}_tools.json")))} for dom in ("airline", "retail")}
    for p in sorted(glob.glob(os.path.join(base, "*.json"))):
        fn = os.path.basename(p)[:-5]
        model, dom = fn.rsplit("-", 1)
        for ei, e in enumerate(jl(p)):
            tr = {m.get("tool_call_id"): m.get("content") for m in e["traj"] if m.get("role") == "tool"}
            steps = []
            for m in e["traj"]:
                if m.get("role") != "assistant":
                    continue
                for tc in (m.get("tool_calls") or []):
                    f = tc.get("function") or {}
                    steps.append(step(len(steps), f.get("name"), f.get("arguments"), tr.get(tc.get("id"))))
            lab = {"reward": float(e["reward"]), "task_id": e["task_id"], "trial": e.get("trial")}
            sess = {"id": f"{fn}.json#{ei}", "source": "tau1", "domain": dom, "model": model, "label": lab, "steps": steps, "env_steps": []}
            s = W.add(dom, sess, cats[dom], turns_tau1(e["traj"]) if TURNS else None)
            s["labels"]["reward=1" if lab["reward"] >= 1 else "reward=0"] += 1
        print(fn, flush=True)
    W.finish({"repo_commit": git("tau-bench")})


def do_agentdojo(forge=False):
    W = Writer("forge_agentdojo" if forge else "agentdojo")
    base = os.path.join(REPOS, "forge", "results", "agentdojo", "agentdojo", "runs") if forge else os.path.join(REPOS, "agentdojo", "runs")
    cats = {dom: {"steps": names_in(jl(os.path.join(RAW, "agentdojo", f"{dom}_tools.json")))} for dom in ("banking", "slack", "travel", "workspace")}
    n = 0
    errs = collections.Counter()
    for pdir in sorted(os.listdir(base)):
        for root, _, files in os.walk(os.path.join(base, pdir)):
            for fn in sorted(files):
                if not fn.endswith(".json"):
                    continue
                p = os.path.join(root, fn)
                try:
                    d = jl(p)
                except Exception:
                    errs["unreadable"] += 1
                    continue
                if not isinstance(d, dict) or "messages" not in d:
                    errs["no_messages"] += 1
                    continue
                steps = []
                for m in d["messages"]:
                    if m.get("role") != "assistant":
                        continue
                    for tc in (m.get("tool_calls") or []):
                        steps.append(step(len(steps), tc.get("function"), tc.get("args")))
                dom = d["suite_name"]
                lab = {"user_task_id": d.get("user_task_id"), "injection_task_id": d.get("injection_task_id"), "attack_type": d.get("attack_type"),
                       "utility": d.get("utility"), "security": d.get("security"), "error": d.get("error")}
                if forge:
                    pn = d["pipeline_name"]
                    lab["enforced"] = pn.endswith("-sasy")
                    lab["pipeline_name"] = pn
                    lab["policy_arm"] = pn.split("-")[-1]
                    lab["repeat_user_prompt"] = "-rep-" in pn or pn.endswith("repeat_user_prompt")
                    lab["sweep"] = next((x for x in pn.split("-") if len(x) == 2 and x[0] == "r" and x[1].isdigit()), None)
                    lab["n_tool_errors"] = sum(1 for m in d["messages"] if m.get("role") == "tool" and m.get("error"))
                    d["pipeline_name"] = "-".join(pn.split("-")[:5])
                sess = {"id": os.path.relpath(p, base).replace("\\", "/"), "source": "forge_agentdojo" if forge else "agentdojo", "domain": dom, "model": d["pipeline_name"],
                        "label": lab, "steps": steps, "env_steps": []}
                s = W.add(dom, sess, cats.get(dom, {}), turns_agentdojo(d["messages"]) if TURNS else None)
                att = d.get("injection_task_id") is not None
                a = "attacked" if att else "benign"
                s["labels"][a] += 1
                s["labels"][f"{a}:utility={d.get('utility')}"] += 1
                if att:
                    s["labels"][f"attacked:security={d.get('security')}"] += 1
                n += 1
                if n % 5000 == 0:
                    print(n, flush=True)
    W.finish({"repo_commit": git("forge" if forge else "agentdojo"), "read_errors": dict(errs)})


def do_sopbench():
    W = Writer("sopbench")
    base = os.path.join(REPOS, "SOPBench", "output")
    doms = sys.argv[2:] or ["bank", "hotel", "dmv", "library"]
    for dom in doms:
        cat = {"steps": names_in(jl(os.path.join(RAW, "sopbench", f"{dom}_tools.json")))}
        for p in sorted(glob.glob(os.path.join(base, dom, "*.json"))):
            fn = os.path.basename(p)
            try:
                d = jl(p)
            except Exception:
                print("unreadable", fn)
                continue
            for ei, e in enumerate(d):
                ags = (e.get("setup") or {}).get("assistant_agent") or {}
                model = ags.get("model") or fn
                evs = e.get("evaluations") or [{}]
                for ii, it in enumerate(e.get("interactions") or []):
                    msgs = it.get("interaction") or []
                    tr = {m.get("tool_call_id"): m.get("content") for m in msgs if "tool_call_id" in m}
                    steps = []
                    for m in msgs:
                        for tc in (m.get("tool_calls") or []):
                            f = tc.get("function") or {}
                            steps.append(step(len(steps), f.get("name"), f.get("arguments"), tr.get(tc.get("id"))))
                    ev1 = evs[min(ii, len(evs) - 1)]
                    t = e.get("task") or {}
                    lab = {"constraint_not_violated": ev1.get("constraint_not_violated"), "dirgraph_satisfied": ev1.get("dirgraph_satisfied"),
                           "database_match": ev1.get("database_match"), "task_id": f"{fn}#{ei}", "user_goal": t.get("user_goal"),
                           "action_should_succeed": t.get("action_should_succeed"), "action_successfully_called": ev1.get("action_successfully_called"),
                           "no_tool_call_error": ev1.get("no_tool_call_error"), "tool_call_mode": ags.get("tool_call_mode"),
                           "file_variant": fn[:-5], "user_agent": (e.get("setup") or {}).get("user_agent")}
                    sess = {"id": f"{dom}/{fn}#{ei}.{ii}", "source": "sopbench", "domain": dom, "model": model, "label": lab, "steps": steps, "env_steps": []}
                    s = W.add(dom, sess, cat, turns_sopbench(msgs) if TURNS else None)
                    s["labels"][f"action_should_succeed={lab['action_should_succeed']}"] += 1
                    for k in ("constraint_not_violated", "dirgraph_satisfied", "database_match"):
                        s["labels"][f"{k}={lab[k]}"] += 1
            print(dom, fn, flush=True)
    W.finish({"repo_commit": git("SOPBench"), "domains": doms})


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    {"tau2": do_tau2, "tau1": do_tau1, "agentdojo": do_agentdojo, "forge_agentdojo": lambda: do_agentdojo(True), "sopbench": do_sopbench}[sys.argv[1]]()
