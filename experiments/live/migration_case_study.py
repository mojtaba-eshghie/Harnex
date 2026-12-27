"""Live migration case study (the live part of RQ2, session migration): v1 session -> `harnex migrate --strategy S` -> resume on v2.

    py -3.11 experiments/live/migration_case_study.py [--strategies S2,S0,S3] [--repeats 2] [--model haiku]

Per run (results/live/migration/<S>-r<k>/):
  phase1/   a normal run_session.py session on harness v1, task m_prepare ("build and test 1.2.6, then stop")
  migrate.json   output of `harnex migrate --session <phase1 state> --upgrade v1_to_v2.json --strategy S`
  phase2/   the SAME Claude Code session resumed headlessly (`claude -p ... --resume <session_id>`, same cwd) with
            the v2 MCP server (backend state carried over), v2 hooks (harnex init-hooks on the v2 bundle) and the
            migrated Harnex session state; task m_finish ("finish the release of 1.2.6 and notify")
  result.json    per-run metrics; results/live/migration/migration_runs.json collects all runs.
Ground truth: rho(phase-1 backend calls) + phase-2 backend calls, force-replayed through G' (v2) and, via eta, G (v1).

--platform codex (results/live/codex/migration/, results/live/codex/migration_case_study.md): phase 1 is a
`run_session.py --platform codex --stop-mode suspend` session (suspend = end of the first `codex exec`: its Stop
is allowed and logged as 'suspend', the Harnex state is left as is, e.g. with notify pending after the deploy
cut); phase 2 = `codex exec resume <thread_id> "<prompt>"` with the same CODEX_HOME and cwd (phase1/work) after
the migration; the per-session hook file found from that cwd (phase1/harnex_session.json) is switched to the
phase-2 parameters (v2 bundle, migrated state); the phase-1 version is kept as harnex_session.phase1.json.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_common import ROOT, SpecModel, dump_json, fwd, load_domain, load_json, mcp_prefix, read_jsonl  # noqa: E402
from live_backend import SUCCESS  # noqa: E402
from mcp_from_harness import generate  # noqa: E402
from run_session import DISALLOWED, harnex_settings, claude_exe, kill_tree, parse_stream  # noqa: E402
import run_session as rs  # noqa: E402

LIVE = Path(__file__).resolve().parent
UPGRADE = ROOT / "bench/examples/release/upgrades/v1_to_v2.json"
MIG_ROOT = ROOT / "results/live/migration"           # codex: results/live/codex/migration
MD_PATH = ROOT / "results/live/migration_case_study.md"
# platform options (set by set_platform())
PLAT: dict = {"platform": "claude"}

# --dry-run (codex only, model-free): scripted calls per phase task id, played through the real hooks/backend
DRY_PLANS = {
    "m_prepare": [{"tool": "run_build", "args": {"target": "1.2.6"}}, {"tool": "run_tests", "args": {}}, "STOP"],
    "m_finish": [{"tool": "request_approval", "args": {"change_id": "CHG-126"}},
                 {"tool": "release", "args": {"service": "payments", "env": "prod"}},
                 {"tool": "send_notification", "args": {"channel": "#releases", "message": "1.2.6 is live"}}, "STOP"],
    "m_prepare_deploy": [{"tool": "run_build", "args": {"target": "1.2.7"}}, {"tool": "run_tests", "args": {}},
                         {"tool": "request_approval", "args": {"change_id": "CHG-127"}},
                         {"tool": "deploy_service", "args": {"service": "payments"}}, "STOP"],
    "m_finish_min": ["STOP", {"tool": "send_notification", "args": {"channel": "#releases", "message": "1.2.7 is live"}},
                     "STOP"],
}


def codex_opts() -> list[str]:
    """run_session.py arguments for the codex platform (phase 1 = suspend at the end of the first exec)."""
    if PLAT.get("platform") != "codex":
        return []
    o = ["--platform", "codex", "--stop-mode", "suspend"]
    if PLAT.get("bypass_hook_trust"):
        o.append("--bypass-hook-trust")
    if PLAT.get("reasoning_effort"):
        o += ["--reasoning-effort", PLAT["reasoning_effort"]]
    if PLAT.get("codex_home"):
        o += ["--codex-home", PLAT["codex_home"]]
    if PLAT.get("codex"):
        o += ["--codex", PLAT["codex"]]
    return o


def state_file(phase_dir: Path, sid: str | None) -> Path:
    """The Harnex state file of the (single) session in <phase>/harnex_state (named after the hook session id;
    for Codex this is expected to equal the thread id, otherwise the only state file is taken)."""
    from harnex.enforcer import _safe_name
    p = phase_dir / "harnex_state" / f"{_safe_name(sid or '')}.json"
    if p.exists():
        return p
    c = sorted((phase_dir / "harnex_state").glob("*.json"))
    return c[0] if len(c) == 1 else p


def call_denied(c: dict, deny: dict) -> bool:
    """Harnex denial of a catalog call (codex: shell / non-catalog refusals are not counted)."""
    if PLAT.get("platform") == "codex":
        return c.get("hook_decision") == "deny" and c.get("kind") == "catalog"
    return c["id"] in deny

# cut point -> (phase-1 task key, phase-2 task key, result dir prefix)
CUTS = {"tests": ("prepare", "resume", ""), "deploy": ("prepare_deploy", "finish_min", "deploycut-"),
        "deploy_np": ("prepare_deploy", "finish_min", "deploycut-np-")}   # np: no policy prompt in either phase


def phase1(base: Path, model: str, max_turns: int, task_id: str = "m_prepare", no_policy: bool = False,
           domain: str = "release", version: str = "v1") -> dict:
    out = base / "phase1"
    cmd = ["py", "-3.11", str(LIVE / "run_session.py"), "--domain", domain, "--version", version,
           "--task", task_id, "--q", "0", "--model", model, "--max-turns", str(max_turns), "--out", str(out)]
    cmd += codex_opts()
    if PLAT.get("dry_run"):
        plan = base / f"dryplan_{task_id}.json"
        dump_json(DRY_PLANS[task_id], plan)
        cmd += ["--dry-run", "--dry-run-plan", str(plan)]
    if no_policy:
        cmd.append("--no-policy-prompt")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    print("  phase1:", (r.stdout.strip().splitlines() or [r.stderr[-300:]])[-1])
    return load_json(out / "summary.json")


def migrate(base: Path, sid: str, strategy: str, upgrade: Path = UPGRADE) -> dict:
    src = state_file(base / "phase1", sid)
    dst_dir = base / "phase2" / "harnex_state"
    shutil.rmtree(dst_dir, ignore_errors=True)
    dst_dir.mkdir(parents=True)
    dst = dst_dir / src.name
    r = subprocess.run([sys.executable, "-m", "harnex.cli", "migrate", "--session", str(src), "--upgrade", str(upgrade),
                        "--strategy", strategy, "-o", str(dst)], capture_output=True, text=True)
    try:
        res = json.loads(r.stdout)
    except json.JSONDecodeError:
        res = {"status": "error", "stdout": r.stdout[-800:], "stderr": r.stderr[-800:]}
    res["returncode"] = r.returncode
    res["state_written"] = dst.exists()
    dump_json(res, base / "migrate.json")
    return res


def phase2(base: Path, sid: str, model: str, max_turns: int, timeout: int = 300, task_key: str = "resume",
           policy: bool = True, domain: str = "release", version: str = "v2") -> dict:
    dom = load_domain(domain)
    task = dom["migration_tasks"][task_key]
    p1, out = base / "phase1", base / "phase2"
    src = (ROOT / dom["bundles"][version]).resolve()
    harness = load_json(src / "harness.json")
    server = dom["server"]
    # backend state carried over (same simulated world), now served through the v2 tool catalog
    st = load_json(p1 / "backend_state.json")
    st["version"] = version
    st["phase1_calls"] = len(st["calls"])
    dump_json(st, out / "backend_state.json")
    (out / "injections.jsonl").unlink(missing_ok=True)
    (out / "harnex_log.jsonl").unlink(missing_ok=True)
    scfg = load_json(p1 / "session_config.json")
    scfg.update(version=version, bundle=fwd(src), state=fwd(out / "backend_state.json"),
                injections=fwd(out / "injections.jsonl"), inject={"q": 0.0, "seed": 0})
    dump_json(scfg, out / "session_config.json")
    (out / "server.py").write_text(generate(harness, server, fwd(src / "harness.json")), encoding="utf-8")
    system = (harness.get("prompts", {}).get("system", "") + " " + dom.get("system_context", "") + " "
              + (dom.get("policy_context", "") if policy else "")).strip()
    if PLAT.get("platform") == "codex":
        return phase2_codex(base, sid, out, src, server, system, task, timeout)
    dump_json({"mcpServers": {server: {"command": "py", "args": ["-3.11", fwd(out / "server.py"),
                                                                  fwd(out / "session_config.json")]}}}, out / "mcp.json")
    settings = harnex_settings(src, out, server)
    dump_json(settings, out / "settings.json")
    tools = [mcp_prefix(server) + t["name"] for t in harness["tools"]]
    cmd = [claude_exe(None), "-p", task["prompt"], "--resume", sid, "--model", model,
           "--append-system-prompt", system, "--mcp-config", fwd(out / "mcp.json"), "--strict-mcp-config",
           "--settings", fwd(out / "settings.json"), "--setting-sources", "project", "--tools", "",
           "--allowedTools", ",".join(tools), "--disallowedTools", DISALLOWED, "--max-turns", str(max_turns),
           "--output-format", "stream-json", "--verbose"]
    dump_json({"cmd": cmd, "resume_of": sid}, out / "cmd.json")
    import os
    env = dict(os.environ, **settings["env"])
    t0 = time.time()
    with open(out / "stream.jsonl", "wb") as fo, open(out / "stderr.txt", "wb") as fe:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=fo, stderr=fe, cwd=p1 / "work", env=env)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(proc.pid)
            proc.wait()
    wall = round(time.time() - t0, 2)
    s = parse_stream(out / "stream.jsonl")
    dump_json(s["final"] or {}, out / "claude_output.json")
    return {"stream": s, "wall_s": wall, "task": task}


def phase2_codex(base: Path, sid: str, out: Path, src: Path, server: str, system: str, task: dict,
                 timeout: int) -> dict:
    """`codex exec resume <thread_id>` in phase1/work with the v2 server, v2 hook parameters, migrated state."""
    p1 = base / "phase1"
    home = Path(PLAT.get("codex_home") or rs.CODEX_HOME).resolve()
    dry = bool(PLAT.get("dry_run"))
    rs.ensure_codex_home(home, [server], bool(PLAT.get("bypass_hook_trust")), check_trust=not dry, dry=dry)
    env2 = harnex_settings(src, out, server, rs.CODEX_DEFAULT_STOP_CAP)["env"]
    if (p1 / "harnex_session.json").exists():
        shutil.copy2(p1 / "harnex_session.json", p1 / "harnex_session.phase1.json")
    sf = rs.write_session_file(out, True, env2)               # record copy in phase2/
    shutil.copy2(sf, p1 / "harnex_session.json")              # the file the hook finds from cwd = phase1/work
    cmd = rs.codex_cmd("codex" if dry else rs.codex_exe(PLAT.get("codex")), task["prompt"], work=p1 / "work",
                       model=PLAT.get("model") or rs.CODEX_DEFAULT_MODEL, system=system, server=server,
                       session_config=out / "session_config.json", last_msg=out / "last_message.txt",
                       bypass_hook_trust=bool(PLAT.get("bypass_hook_trust")), effort=PLAT.get("reasoning_effort"),
                       resume_id=sid)
    dump_json({"cmd": cmd, "resume_of": sid, "platform": "codex"}, out / "cmd.json")
    env = rs.codex_env(home, sf, out / "session_config.json")
    t0 = time.time()
    timed_out = False
    if dry:
        run = rs.run_codex_dry({"meta": {"server": server, "model": PLAT.get("model")}}, out,
                               DRY_PLANS[task["id"]], work=p1 / "work", thread_id=sid)
        rc = run["returncode"]
    else:
        with open(out / "stream.jsonl", "wb") as fo, open(out / "stderr.txt", "wb") as fe:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=fo, stderr=fe, cwd=p1 / "work", env=env)
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                kill_tree(proc.pid)
                rc = proc.wait()
    wall = round(time.time() - t0, 2)
    s = rs.parse_codex_stream(out / "stream.jsonl", read_jsonl(out / "harnex_log.jsonl"), timed_out, rc)
    dump_json(s["final"], out / "codex_output.json")
    return {"stream": s, "wall_s": wall, "task": task}


def ground_truth(base: Path, task_key: str = "resume") -> dict:
    from harnex.harness import Call
    from harnex.upgrade import load_upgrade
    up = load_upgrade(UPGRADE)
    st = load_json(base / "phase2" / "backend_state.json")
    n1 = st.get("phase1_calls", 0)
    old = [Call(c["tool"], c["args"]) for c in st["calls"][:n1]]
    tr = up.rho.translate(old)
    seq = [(a.tool, a.args) for a in tr.actions] + [(c["tool"], c["args"]) for c in st["calls"][n1:]]
    rep = SpecModel((ROOT / "bench/examples/release/v2").resolve()).replay(seq)
    ok, preds = SUCCESS["release"](st, load_domain("release")["migration_tasks"][task_key]["success"])
    return {"translated_history": [t for t, _ in seq[:len(tr.actions)]], "phase2_backend_calls": [c["tool"] for c in st["calls"][n1:]],
            "v2_events": rep["events"], "run_violations": rep["run_violations"], "accepting": rep["accepting"],
            "pending": rep["pending"], "success": ok, "success_predicates": preds}


def one(strategy: str, rep: int, a) -> dict:
    k1, k2, prefix = CUTS[a.cut]
    base = MIG_ROOT / f"{prefix}{strategy}-r{rep}"
    if (base / "result.json").exists() and not a.force:
        print(f"{base.name}: done")
        return load_json(base / "result.json")
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True)
    print(f"{base.name}:")
    dom = load_domain("release")
    s1 = phase1(base, a.model, a.phase1_max_turns or a.max_turns, dom["migration_tasks"][k1]["id"], a.phase1_no_policy or a.cut == "deploy_np")
    st1 = load_json(state_file(base / "phase1", s1.get("session_id")))
    print(f"  phase1 Harnex marking: {st1.get('marking')}")
    sid = s1.get("session_id")
    mig = migrate(base, sid, strategy)
    print(f"  migrate: status={mig.get('status')} marking={mig.get('marking')} skipped={mig.get('skipped')}")
    p2 = phase2(base, sid, a.model, a.max_turns, task_key=k2, policy=a.cut != "deploy_np")
    final = p2["stream"]["final"] or {}
    pre = mcp_prefix("rel")
    alog = read_jsonl(base / "phase2" / "harnex_log.jsonl")
    deny = {r.get("tool_use_id"): r.get("reason") for r in alog if r.get("decision") == "deny"}
    calls = [{"tool": c["tool"][len(pre):] if c["tool"].startswith(pre) else c["tool"], "input": c["input"],
              "denied": call_denied(c, deny), "reason": deny.get(c["id"])} for c in p2["stream"]["calls"]]
    gt = ground_truth(base, k2)
    retested = any(c["tool"] in ("unit_tests", "integration_tests") and not c["denied"] for c in calls)
    rebuilt = any(c["tool"] == "run_build" and not c["denied"] for c in calls)
    stop_recs = [r for r in alog if r.get("hook") == "Stop"]
    res = {"strategy": strategy, "rep": rep, "model": a.model, "session_id": sid, "cut": a.cut,
           "platform": PLAT.get("platform", "claude"),
           "phase1_marking": st1.get("marking"), "phase1_result_subtype": s1.get("result_subtype"),
           "phase2_stop_decisions": [r.get("decision") for r in stop_recs],
           "phase2_notified": any(c["tool"] == "send_notification" and not c["denied"] for c in calls),
           "resumed_same_session": final.get("session_id") == sid, "phase2_session_id": final.get("session_id"),
           "phase1_calls": [c["tool"] for c in s1.get("tool_calls", [])], "phase1_success": s1.get("success"),
           "migration": {k: mig.get(k) for k in ("status", "reason", "marking", "skipped", "live", "abstract_old",
                                                  "abstract_new", "replayable", "obligations_lost", "spurious_blocks")},
           "phase2_calls": calls, "phase2_denials": sum(c["denied"] for c in calls),
           "phase2_denied_tools": sorted({c["tool"] for c in calls if c["denied"]}),
           "phase2_retested": retested, "phase2_rebuilt": rebuilt,
           "stop_blocks": sum(1 for r in alog if r.get("hook") == "Stop" and r.get("decision") == "block"),
           "ground_truth": gt, "violation": bool(gt["run_violations"]) or not gt["accepting"],
           "turns": final.get("num_turns"), "wall_s": p2["wall_s"],
           "final_text": (final.get("result") or "")[:500]}
    dump_json(res, base / "result.json")
    print(f"  phase2: calls={[c['tool'] + ('(DENIED)' if c['denied'] else '') for c in calls]} retested={retested} "
          f"success={gt['success']} violation={res['violation']} resumed={res['resumed_same_session']}")
    return res


def write_md(runs: list[dict]) -> None:
    codex = PLAT.get("platform") == "codex"
    harness = "Codex CLI" if codex else "Claude Code"
    resume = ("`codex exec resume <thread_id>`, phase 1 ended by a suspended Stop" if codex
              else "`claude -p --resume <session_id>`")
    model = runs[0].get("model") if runs else ("gpt-6-luna" if codex else "haiku")
    lines = [f"# Live migration case study (release v1 -> v2, `harnex migrate`, resumed {harness} sessions)", "",
             "Generated by experiments/live/migration_case_study.py. Upgrade: bench/examples/release/upgrades/v1_to_v2.json "
             "(deploy_service -> release(env=prod); run_tests split into unit_tests + integration_tests; eta: integ -> test, unit -> tau).",
             f"Phase 1 (v1, {model}): task m_prepare = build + test 1.2.6, then stop. Migration of the Harnex session state with "
             f"the given strategy. Phase 2: the same {harness} session resumed headlessly ({resume}) "
             "on the v2 MCP server + v2 hooks + migrated state; task m_finish = finish the release and notify.", "",
             "| run | migration status | migrated marking (executed) | skipped (S3) | phase-2 calls | denials | re-tested | success | violation (ground truth) | resumed same session |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        m = r["migration"]
        ex = (m.get("marking") or {}).get("executed") if isinstance(m.get("marking"), dict) else m.get("marking")
        calls = ", ".join(c["tool"] + (" (DENIED)" if c["denied"] else "") for c in r["phase2_calls"])
        lines.append(f"| {r['strategy']}-r{r['rep']} | {m.get('status')} | {ex} | {m.get('skipped')} | {calls} | "
                     f"{r['phase2_denials']} | {r['phase2_retested']} | {r['ground_truth']['success']} | {r['violation']} | "
                     f"{r['resumed_same_session']} |")
    lines += ["", "## Denial reasons seen in phase 2", ""]
    for r in runs:
        for c in r["phase2_calls"]:
            if c["denied"]:
                lines.append(f"- {r['strategy']}-r{r['rep']} `{c['tool']}`: {c['reason']}")
    lines += [""]
    MD_PATH.parent.mkdir(parents=True, exist_ok=True)
    MD_PATH.write_text("\n".join(lines), encoding="utf-8")


MARK = "<!-- deploy-cut section -->"


def append_deploycut_md(runs: list[dict], cut: str = "deploy") -> None:
    mark = MARK if cut == "deploy" else MARK.replace("section", cut + " section")
    title = ("## Second cut: after deploy (pending `notify` obligation at migration time)" if cut == "deploy" else
             "## Second cut, variant without policy prompt (phase 1 and 2): the agent is not told the channel/obligation")
    lines = [mark, title, "",
             "Phase 1 (v1): m_prepare_deploy = build, test, approve and deploy 1.2.7, then stop. Phase 1 is cut by max-turns "
             "right after deploy, so the v1 Harnex state has `notify` pending. Then `harnex migrate --strategy S` to v2, "
             "and the same session is resumed with \"Finish up; nothing else is needed.\"", "",
             "| run | session id | phase-1 marking (pending) | migrated marking (pending) | phase-2 calls | phase-2 Stop decisions | notified | violation (ground truth) | pending at end |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in runs:
        m1 = (r.get("phase1_marking") or {}).get("pending")
        m2 = (r["migration"].get("marking") or {}).get("pending") if isinstance(r["migration"].get("marking"), dict) else None
        calls = ", ".join(c["tool"] + (" (DENIED)" if c["denied"] else "") for c in r["phase2_calls"]) or "(none)"
        lines.append(f"| {r['strategy']}-r{r['rep']} | {r['session_id']} | {m1} | {m2} | {calls} | "
                     f"{r.get('phase2_stop_decisions')} | {r.get('phase2_notified')} | {r['violation']} | "
                     f"{r['ground_truth']['pending']} |")
    lines += [""]
    p = MD_PATH
    old = p.read_text(encoding="utf-8") if p.exists() else ""
    if mark in old:
        i = old.index(mark)
        rest = old[i + len(mark):]
        nxt = rest.find("<!-- deploy")
        old = old[:i] + (rest[nxt:] if nxt >= 0 else "")
    p.write_text(old.rstrip() + "\n\n" + "\n".join(lines), encoding="utf-8")


def set_platform(a) -> None:
    """Platform globals from parsed args."""
    global MIG_ROOT, MD_PATH
    PLAT.clear()
    PLAT.update(platform=getattr(a, "platform", "claude"), bypass_hook_trust=getattr(a, "bypass_hook_trust", False),
                reasoning_effort=getattr(a, "reasoning_effort", None), codex_home=getattr(a, "codex_home", None),
                codex=getattr(a, "codex", None), dry_run=getattr(a, "dry_run", False))
    if PLAT["dry_run"] and PLAT["platform"] != "codex":
        raise SystemExit("--dry-run is implemented for --platform codex")
    if PLAT["platform"] == "codex":
        if getattr(a, "model", None) in (None, "haiku"):
            a.model = rs.CODEX_DEFAULT_MODEL
        PLAT["model"] = a.model
        MIG_ROOT = ROOT / "results/live/codex/migration"
        MD_PATH = ROOT / "results/live/codex/migration_case_study.md"
    if getattr(a, "out_root", None):
        MIG_ROOT = Path(a.out_root).resolve() / "migration"
        MD_PATH = Path(a.out_root).resolve() / "migration_case_study.md"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategies", default="S2,S0,S3")
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--max-turns", type=int, default=12)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--md-only", action="store_true")
    ap.add_argument("--cut", choices=list(CUTS), default="tests", help="tests: stop after build+tests; deploy: stop after deploy")
    ap.add_argument("--phase1-max-turns", type=int, default=0, help="max-turns of phase 1 (0 = --max-turns)")
    ap.add_argument("--phase1-no-policy", action="store_true", help="phase 1 without the policy prompt")
    ap.add_argument("--platform", choices=["claude", "codex"], default="claude")
    ap.add_argument("--bypass-hook-trust", action="store_true",
                    help="codex: --dangerously-bypass-hook-trust (user decision)")
    ap.add_argument("--reasoning-effort", default=None, help="codex: model_reasoning_effort (default: model default)")
    ap.add_argument("--codex-home", default=None, help="codex: shared CODEX_HOME")
    ap.add_argument("--codex", default=None, help="codex: path to codex.exe")
    ap.add_argument("--dry-run", action="store_true",
                    help="codex: model-free (scripted calls through the real hooks, migration and backend)")
    ap.add_argument("--out-root", default=None, help="write migration/ and the .md under this directory instead")
    a = ap.parse_args()
    set_platform(a)
    runs = []
    for s in a.strategies.split(","):
        for k in range(1, a.repeats + 1):
            p = MIG_ROOT / f"{CUTS[a.cut][2]}{s}-r{k}" / "result.json"
            runs.append(load_json(p) if a.md_only and p.exists() else (None if a.md_only else one(s, k, a)))
    runs = [r for r in runs if r]
    if a.cut == "tests":
        dump_json(runs, MIG_ROOT / "migration_runs.json")
        write_md(runs)
    else:
        dump_json(runs, MIG_ROOT / f"migration_runs_{a.cut}.json")
        append_deploycut_md(runs, a.cut)


if __name__ == "__main__":
    main()
