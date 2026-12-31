"""Command line interface: ``harnex check | replay | lint | migrate | viz``."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .dcr import lint as dcr_lint, load_graph, to_dot
from .enforcer import Enforcer, Session, migrate_bundle
from .harness import Call, action_from_json, load_harness
from .mapping import coverage, load_mapping
from .refine import compose_certificates, verify_certificate
from .upgrade import (CONFORMANT, CONFORMANT_SAMPLED, RELAXATION, check_chain, check_upgrade, gate, load_bundle,
                      load_upgrade)


def cmd_gate(a: argparse.Namespace) -> int:
    cert = json.loads(Path(a.cert).read_text(encoding="utf-8"))
    res = gate(a.v1dir, a.v2dir, a.upgrade, cert, allow_sampled=a.allow_sampled)
    if a.format in ("json", "both"):
        print(json.dumps(res.to_json(), indent=2, default=str))
    if a.format in ("text", "both"):
        print(f"Harnex gate: {'PASS' if res.ok else 'FAIL'}  classification={res.classification.upper()}"
              f"  exhaustive_O1O2={res.exhaustive_O1O2}")
        for r in res.reasons:
            print(f"  - {r}")
    return 0 if res.ok else 2


def _graph_of(path: str):
    p = Path(path)
    return load_graph(p / "spec.dcr.json" if p.is_dir() else p)


def cmd_verify_cert(a: argparse.Namespace) -> int:
    cert = json.loads(Path(a.cert).read_text(encoding="utf-8"))
    res = verify_certificate(_graph_of(a.v2), _graph_of(a.v1), cert)
    out = res.to_json()
    out["bytes"] = Path(a.cert).stat().st_size
    print(json.dumps(out, indent=2))
    return 0 if res.ok else 1


def cmd_compose_certs(a: argparse.Namespace) -> int:
    c1 = json.loads(Path(a.c1).read_text(encoding="utf-8"))
    c2 = json.loads(Path(a.c2).read_text(encoding="utf-8"))
    c3 = compose_certificates(c1, c2)
    Path(a.output).write_text(json.dumps(c3), encoding="utf-8")
    print(json.dumps({"pairs": len(c3["pairs"]), "written": a.output, "eta": c3["eta"]}, indent=2))
    return 0


def cmd_check_chain(a: argparse.Namespace) -> int:
    bundles = [load_bundle(d) for d in a.versions]
    ups = [load_upgrade(u) for u in a.upgrades]
    res = check_chain(bundles, ups, against_reference=a.against_reference, certificate=a.certs, full=a.full)
    if a.format in ("json", "both"):
        print(json.dumps(res, indent=2, default=str))
    if a.format in ("text", "both"):
        for s in res["steps"]:
            line = (f"step {s['step']}: {s['upgrade']}: {s['classification'].upper()}"
                    f" fast_path={s['fast_path']} product={s['product_size']}")
            if "cert_pairs" in s:
                line += (f" cert={s['cert_pairs']} pairs/{s['cert_bytes']} B gen={s['cert_gen_seconds']*1000:.2f} ms"
                         f" verify={s['cert_verify_seconds']*1000:.2f} ms")
            print(line)
            if "against_reference" in s:
                aa = s["against_reference"]
                print(f"    vs reference G0: {aa['classification'].upper()} fast_path={aa['fast_path']}"
                      f" product={aa['product_size']}")
        if "composed_certificate" in res:
            cc = res["composed_certificate"]
            print(f"composed certificate G_n <= G_0: verified={cc['verified']} pairs={cc['pairs']}"
                  f" verify={cc['verify_seconds']*1000:.2f} ms")
    return 0 if res["all_conformant"] else 2


TEMPLATE = Path(__file__).resolve().parent / "hooks" / "settings_template.json"


def _fwd(p: str | Path) -> str:
    return str(Path(p).resolve()).replace("\\", "/")


def bundle_has_post_rules(bundle: str | Path) -> bool:
    p = Path(bundle) / "mapping.json"
    try:
        return bool(json.loads(p.read_text(encoding="utf-8")).get("post_rules"))
    except (OSError, ValueError, AttributeError):
        return False


def render_settings(bundle: str | Path, state_dir: str | Path | None = None, log: str | Path | None = None,
                    python: str | None = None, post_tool_use: bool | None = None) -> dict:
    """Fill the Claude Code settings template with absolute forward-slash paths.

    ``post_tool_use`` (default: iff the bundle's mapping has ``post_rules``) also registers the PostToolUse and
    PostToolUseFailure hooks that feed tool results to the enforcer (they cannot block)."""
    b = Path(bundle)
    py = (python or sys.executable).replace("\\", "/")
    cmd = f'"{py}" -m harnex.hooks.claude_code'
    subst = {"{{BUNDLE}}": _fwd(b), "{{STATE_DIR}}": _fwd(state_dir or b / ".harnex-state"),
             "{{LOG}}": _fwd(log or b / "harnex-log.jsonl"), "{{COMMAND}}": cmd.replace('"', '\\"')}
    text = TEMPLATE.read_text(encoding="utf-8")
    for k, v in subst.items():
        text = text.replace(k, v)
    s = json.loads(text)
    if post_tool_use is None:
        post_tool_use = bundle_has_post_rules(b)
    if post_tool_use:
        for ev in ("PostToolUse", "PostToolUseFailure"):
            s["hooks"][ev] = [{"matcher": "*", "hooks": [{"type": "command", "command": cmd, "timeout": 20}]}]
    return s


CODEX_HOOK_COMMAND = "py -3.11 -m harnex.hooks.codex"
CODEX_BEGIN = "# >>> BEGIN HARNEX (managed by `harnex init-hooks --platform codex`; regenerated, do not edit) >>>"
CODEX_END = "# <<< END HARNEX <<<"


def _toml_str(s: str) -> str:
    """TOML basic string (JSON string escapes are valid TOML)."""
    return json.dumps(str(s))


def render_codex_config(mcp: dict[str, str] | None = None, hook_command: str = CODEX_HOOK_COMMAND,
                        timeout: int = 30, post_tool_use: bool = True) -> str:
    """The managed block of a shared CODEX_HOME/config.toml: ONE PreToolUse, ONE PostToolUse (tool results;
    ``post_tool_use=False`` writes the block without it) and ONE Stop hook definition
    (fixed command, so the user trusts them once via /hooks) and one stdio MCP server per ``mcp`` entry
    (name -> server script run with ``py -3.11``; the session config reaches it via the HARNEX_SESSION_CONFIG
    environment variable or an extra argument the runner adds with ``-c mcp_servers.<name>.args=[...]``).
    Model, sandbox and instructions are passed by the runner on the command line."""
    lines = [CODEX_BEGIN,
             "# Shared CODEX_HOME for the Harnex live experiments. Per-session parameters are NOT here: the hook",
             "# finds them in <session work dir>/../harnex_session.json (or HARNEX_SESSION_FILE); see",
             "# src/harnex/hooks/common.py. Model, sandbox (read-only) and instructions come from the runner.",
             'web_search = "disabled"', ""]
    for name, script in sorted((mcp or {}).items()):
        lines += [f"[mcp_servers.{name}]", 'command = "py"', f"args = [\"-3.11\", {_toml_str(_fwd(script))}]",
                  'env_vars = ["HARNEX_SESSION_CONFIG"]', "startup_timeout_sec = 60", "tool_timeout_sec = 60",
                  # Codex's own MCP approval is an interactive prompt that `codex exec` (approval policy "never")
                  # cannot answer: every call failed with "requires approval". The Harnex hook is the gate.
                  'default_tools_approval_mode = "approve"', ""]
    evs = [("PreToolUse", ".*")] + ([("PostToolUse", ".*")] if post_tool_use else []) + [("Stop", None)]
    for ev, matcher in evs:
        lines.append(f"[[hooks.{ev}]]")
        if matcher is not None:
            lines.append(f"matcher = {_toml_str(matcher)}")
        lines += [f"[[hooks.{ev}.hooks]]", 'type = "command"', f"command = {_toml_str(hook_command)}",
                  f"timeout = {int(timeout)}", ""]
    lines.append(CODEX_END)
    return "\n".join(lines) + "\n"


def write_codex_home(home: str | Path, mcp: dict[str, str] | None = None, hook_command: str = CODEX_HOOK_COMMAND,
                     timeout: int = 30, force: bool = False, post_tool_use: bool = True) -> Path:
    """Write/refresh the managed block of <home>/config.toml.  Content outside the block (e.g. the hook trust
    state Codex records after `/hooks`) is preserved; the block itself is deterministic, so regenerating it
    with the same arguments keeps the trusted hook hash.  An existing config.toml without the block is only
    overwritten with ``force``."""
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    cfg = home / "config.toml"
    block = render_codex_config(mcp, hook_command, timeout, post_tool_use)
    if cfg.exists():
        old = cfg.read_text(encoding="utf-8")
        if CODEX_BEGIN in old and CODEX_END in old:
            i, j = old.index(CODEX_BEGIN), old.index(CODEX_END) + len(CODEX_END)
            text = old[:i] + block.rstrip("\n") + old[j:]
        elif force:
            text = block
        else:
            raise SystemExit(f"{cfg} exists without the Harnex block; use --force to overwrite it")
    else:
        text = block
    if not text.endswith("\n"):
        text += "\n"
    cfg.write_text(text, encoding="utf-8")
    return cfg


def copy_codex_auth(home: str | Path, src: str | Path | None = None) -> bool:
    """Copy ~/.codex/auth.json into ``home`` when the destination is missing or older (a separate CODEX_HOME
    needs its own auth.json; `codex login status` with an empty home reports "Not logged in").  Never writes
    the source.  Returns True if a copy was made."""
    import shutil
    s = Path(src) if src else Path.home() / ".codex" / "auth.json"
    d = Path(home) / "auth.json"
    if not s.exists():
        return False
    if d.exists() and d.stat().st_mtime >= s.stat().st_mtime:
        return False
    Path(home).mkdir(parents=True, exist_ok=True)
    shutil.copy2(s, d)
    return True


def cmd_init_hooks(a: argparse.Namespace) -> int:
    if a.platform == "codex":
        if not a.out:
            raise SystemExit("harnex init-hooks --platform codex: give --out <CODEX_HOME>")
        mcp = dict(x.split("=", 1) for x in (a.mcp or []))
        cfg = write_codex_home(a.out, mcp, a.hook_command or CODEX_HOOK_COMMAND, a.timeout, a.force,
                               a.post_tool_use is not False)
        copied = copy_codex_auth(a.out) if a.copy_auth else False
        print(json.dumps({"config": _fwd(cfg), "mcp_servers": sorted(mcp), "hook_command":
                          a.hook_command or CODEX_HOOK_COMMAND, "auth_copied": copied}, indent=2))
        return 0
    if not a.bundle:
        raise SystemExit("harnex init-hooks: give a bundle directory")
    settings = render_settings(a.bundle, a.state_dir, a.log, a.python, a.post_tool_use)
    text = json.dumps(settings, indent=2)
    if a.output:
        Path(a.output).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


def cmd_check(a: argparse.Namespace) -> int:
    up = load_upgrade(a.upgrade)
    old_dir = a.v1dir or up.old_dir
    new_dir = a.v2dir or up.new_dir
    rep = check_upgrade(load_bundle(old_dir), load_bundle(new_dir), up, full=a.full,
                        certificate=bool(a.emit_cert))
    if a.emit_cert:
        if rep.o3.certificate is not None:
            Path(a.emit_cert).write_text(json.dumps(rep.o3.certificate), encoding="utf-8")
        else:
            print(f"no certificate written: O3 does not hold ({rep.o3.kind})", file=sys.stderr)
    if a.format in ("json", "both"):
        print(json.dumps(rep.to_json(), indent=2, default=str))
    if a.format in ("text", "both"):
        print(rep.to_text())
    return {CONFORMANT: 0, CONFORMANT_SAMPLED: 0, RELAXATION: 1}.get(rep.classification, 2)


def _trace_actions(path: str, with_ts: bool = False) -> list:
    """Actions of a JSONL trace; with ``with_ts`` pairs (action, ts or None) using a record's "ts"/"timestamp"."""
    acts = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            ts = d.get("ts", d.get("timestamp"))
            ts = ts if isinstance(ts, (int, float)) and not isinstance(ts, bool) else None
            if "hook_event_name" in d:
                if d["hook_event_name"] == "PreToolUse":
                    a = Call(d.get("tool_name", ""), dict(d.get("tool_input") or {}), d.get("agent_type") or "main")
                elif d["hook_event_name"] == "Stop":
                    a = action_from_json({"kind": "end"})
                else:
                    continue
            else:
                a = action_from_json(d)
            acts.append((a, ts) if with_ts else a)
    return acts


def _trace_entries(path: str) -> list[dict]:
    """Records of a JSONL trace for replay with results: {"action", "ts", "post": bool, "result",
    "result_ts", "tool_use_id"}.  Raw hook payloads: PreToolUse -> call, PostToolUse / PostToolUseFailure -> its
    result, Stop -> end.  Action records may carry the call's result (``result`` / ``result_text`` /
    ``result_summary``, ``error``, optional ``result_ts``)."""
    from .harness import result_of_record
    from .hooks.common import result_from_payload
    out: list[dict] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            ts = d.get("ts", d.get("timestamp"))
            ts = ts if isinstance(ts, (int, float)) and not isinstance(ts, bool) else None
            if "hook_event_name" in d:
                ev = d["hook_event_name"]
                call = Call(d.get("tool_name", ""), dict(d.get("tool_input") or {}), d.get("agent_type") or "main")
                if ev == "PreToolUse":
                    out.append({"action": call, "ts": ts, "post": False, "tool_use_id": d.get("tool_use_id")})
                elif ev in ("PostToolUse", "PostToolUseFailure"):
                    out.append({"action": call, "ts": ts, "post": True, "result": result_from_payload(d),
                                "tool_use_id": d.get("tool_use_id")})
                elif ev == "Stop":
                    out.append({"action": action_from_json({"kind": "end"}), "ts": ts, "post": False})
                continue
            out.append({"action": action_from_json(d), "ts": ts, "post": False, "result": result_of_record(d),
                        "result_ts": d.get("result_ts")})
    return out


def cmd_replay(a: argparse.Namespace) -> int:
    g = load_graph(a.spec)
    m = load_mapping(a.mapping)
    h = load_harness(a.harness) if a.harness else None
    now = [0.0]
    # timed specs: the enforcer's clock follows the trace's recorded timestamps (records without "ts" keep the
    # previous time); untimed specs use the wall clock as before
    enf = Enforcer(g, m, h, clock=(lambda: now[0]) if g.timed else None)
    steps = []
    violations = 0
    entries = _trace_entries(a.trace) if m.post_rules else \
        [{"action": x, "ts": t, "post": False} for x, t in _trace_actions(a.trace, with_ts=True)]
    for k, ent in enumerate(entries):
        act, ts = ent["action"], ent["ts"]
        if ts is not None:
            now[0] = ts
        if h is not None and isinstance(act, Call):
            act = Call(h.bare_tool_name(act.tool), act.args, act.principal)
        if ent["post"]:
            d = enf.post_call("replay", act, ent["result"], tool_use_id=ent.get("tool_use_id"))
            step = {"step": k, "action": act.tool, "outcome_event": d.event, "allow": True, "reason": d.reason}
            if d.model_error:
                step["model_error"] = True
            steps.append(step)
            continue
        if act.__class__.__name__ == "End":
            d = enf.stop("replay")
        else:
            d = enf.pre_tool_use("replay", act, tool_use_id=ent.get("tool_use_id"))
        violations += not d.allow
        step = {"step": k, "action": getattr(act, "tool", "end"), "event": d.event,
                "allow": d.allow, "reason": d.reason}
        if d.missed:
            step["deadline_missed"] = d.missed
        if d.allow and isinstance(act, Call) and ent.get("result") is not None:
            rt = ent.get("result_ts")
            if isinstance(rt, (int, float)) and not isinstance(rt, bool):
                now[0] = rt
            dp = enf.post_call("replay", act, ent["result"])
            step["outcome_event"] = dp.event
            if dp.model_error:
                step["model_error"] = True
        elif d.allow and isinstance(act, Call) and m.post_rules and "result" in ent:
            enf.close_without_result("replay")     # action record without a result (old format): no outcome
        steps.append(step)
    s = enf.session("replay")
    res = {"steps": steps, "denied": violations, "final_marking": g.describe(s.marking),
           "accepting": g.accepting(s.marking), "conformant": violations == 0}
    if s.model_errors:
        res["model_errors"] = s.model_errors
    if g.timed:
        res["timed"] = True
        res["deadline_violations"] = [v for v in s.violations if v.get("kind") == "deadline_missed"]
    print(json.dumps(res, indent=2))
    return 0 if violations == 0 else 1


def cmd_lint(a: argparse.Namespace) -> int:
    from .mapping import outcome_lint, unrealizable_events
    if a.outcomes:
        b = load_bundle(a.outcomes)
        res = outcome_lint(b.mapping, b.harness, b.graph)
        print(json.dumps(res, indent=2, default=str))
        return 0 if res["ok"] else 1
    if a.realizable:
        b = load_bundle(a.realizable)
        res = dcr_lint(b.graph)
        un = unrealizable_events(b.mapping, b.harness, b.graph)
        res["unrealizable_events"] = un
        res["coverage"] = coverage(b.mapping, b.harness, b.graph.events).to_json()
        res["ok"] = res["ok"] and res["coverage"]["ok"] and not un
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1
    if not a.spec:
        raise SystemExit("harnex lint: give a spec file or --realizable <bundle>")
    g = load_graph(a.spec)
    res = dcr_lint(g)
    if a.mapping and a.harness:
        res["coverage"] = coverage(load_mapping(a.mapping), load_harness(a.harness), g.events).to_json()
        res["ok"] = res["ok"] and res["coverage"]["ok"]
    print(json.dumps(res, indent=2))
    return 0 if res["ok"] else 1


def cmd_migrate(a: argparse.Namespace) -> int:
    up = load_upgrade(a.upgrade)
    old = load_bundle(a.v1 or up.old_dir)
    new = load_bundle(a.v2 or up.new_dir)
    with open(a.session, encoding="utf-8") as f:
        s = Session.from_json(json.load(f), old.graph)
    # observation time of the migration: the wall clock unless --now gives a time or "last" (the session's last hook)
    when = getattr(a, "now", None)
    now = None if when == "last" else (time.time() if when in (None, "", "wall") else float(when))
    r = migrate_bundle(s, old, new, up, a.strategy, now)
    out = r.to_json(new.graph)
    if a.output and r.session is not None:
        Path(a.output).write_text(json.dumps(r.session.to_json(new.graph), indent=1), encoding="utf-8")
        out["written"] = a.output
    print(json.dumps(out, indent=2, default=str))
    return 0 if r.status == "migrated" else 1


def cmd_viz(a: argparse.Namespace) -> int:
    g = load_graph(a.spec)
    dot = to_dot(g)
    if a.output:
        Path(a.output).write_text(dot, encoding="utf-8")
    else:
        sys.stdout.write(dot)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="harnex", description="Harnex: verifiable harness evolution for LLM agents (check upgrades, enforce, migrate sessions)")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="check an upgrade (O1-O4) and classify it")
    c.add_argument("v1dir", nargs="?")
    c.add_argument("v2dir", nargs="?")
    c.add_argument("--upgrade", required=True)
    c.add_argument("--format", choices=["json", "text", "both"], default="both")
    c.add_argument("--full", action="store_true", help="always run the product BFS (even if Thm 5 applies)")
    c.add_argument("--emit-cert", help="write the refinement certificate (explored pair set) to this file")
    gt = sub.add_parser("gate", help="deployment gate: verify certificate + file hashes, re-run O1, O2, O4")
    gt.add_argument("v1dir")
    gt.add_argument("v2dir")
    gt.add_argument("--upgrade", required=True)
    gt.add_argument("--cert", required=True)
    gt.add_argument("--allow-sampled", action="store_true", help="accept non-exhaustive O1/O2")
    gt.add_argument("--format", choices=["json", "text", "both"], default="both")
    gt.set_defaults(fn=cmd_gate)
    vc = sub.add_parser("verify-cert", help="verify a refinement certificate for G' (v2) <= G (v1)")
    vc.add_argument("v2", help="new bundle dir or spec file")
    vc.add_argument("v1", help="old bundle dir or spec file")
    vc.add_argument("cert")
    vc.set_defaults(fn=cmd_verify_cert)
    cc = sub.add_parser("compose-certs", help="compose certificates c1 (G1<=G0) and c2 (G2<=G1)")
    cc.add_argument("c1")
    cc.add_argument("c2")
    cc.add_argument("-o", "--output", required=True)
    cc.set_defaults(fn=cmd_compose_certs)
    ch = sub.add_parser("check-chain", help="check a chain of versions v0 v1 ... vn")
    ch.add_argument("versions", nargs="+")
    ch.add_argument("--upgrades", nargs="+", required=True)
    ch.add_argument("--against-reference", action="store_true", help="also check every vi against v0 (composed eta)")
    ch.add_argument("--certs", action="store_true", help="generate, verify and compose certificates")
    ch.add_argument("--full", action="store_true")
    ch.add_argument("--format", choices=["json", "text", "both"], default="both")
    ch.set_defaults(fn=cmd_check_chain)
    c.set_defaults(fn=cmd_check)
    ih = sub.add_parser("init-hooks", help="write a Claude Code settings.json (or a Codex CODEX_HOME/config.toml) "
                                           "wiring the Harnex hooks")
    ih.add_argument("bundle", nargs="?", help="bundle dir (Claude Code)")
    ih.add_argument("--platform", choices=["claude", "codex"], default="claude")
    ih.add_argument("-o", "--output")
    ih.add_argument("--state-dir")
    ih.add_argument("--log")
    ih.add_argument("--python", help="interpreter for the hook command (default: this one)")
    ih.add_argument("--out", help="codex: the CODEX_HOME directory to write config.toml into")
    ih.add_argument("--mcp", action="append", metavar="NAME=SCRIPT",
                    help="codex: stdio MCP server <NAME> run as `py -3.11 SCRIPT` (repeatable)")
    ih.add_argument("--hook-command", help=f"codex: hook command (default {CODEX_HOOK_COMMAND!r})")
    ih.add_argument("--timeout", type=int, default=30, help="codex: hook timeout in seconds")
    ih.add_argument("--copy-auth", action="store_true",
                    help="codex: copy ~/.codex/auth.json into --out if missing/older (never committed)")
    ih.add_argument("--force", action="store_true", help="codex: overwrite a config.toml without the Harnex block")
    ih.add_argument("--post-tool-use", dest="post_tool_use", action="store_true", default=None,
                    help="register the PostToolUse hook (tool results); default: claude iff the bundle has "
                         "post_rules, codex always")
    ih.add_argument("--no-post-tool-use", dest="post_tool_use", action="store_false",
                    help="do not register the PostToolUse hook")
    ih.set_defaults(fn=cmd_init_hooks)
    r = sub.add_parser("replay", help="replay a JSONL trace under the enforcer")
    r.add_argument("trace")
    r.add_argument("--spec", required=True)
    r.add_argument("--mapping", required=True)
    r.add_argument("--harness")
    r.set_defaults(fn=cmd_replay)
    lt = sub.add_parser("lint", help="static checks on a spec (and optionally mapping coverage)")
    lt.add_argument("spec", nargs="?")
    lt.add_argument("--realizable", metavar="BUNDLE",
                    help="bundle dir: also report events no tool/mapping rule can realise (not declared external)")
    lt.add_argument("--outcomes", metavar="BUNDLE",
                    help="bundle dir: check the outcome-enabledness invariant (every outcome event of a call is "
                         "enabled after the call's event in every reachable marking); report violators")
    lt.add_argument("--mapping")
    lt.add_argument("--harness")
    lt.set_defaults(fn=cmd_lint)
    m = sub.add_parser("migrate", help="migrate an in-flight session")
    m.add_argument("--session", required=True)
    m.add_argument("--upgrade", required=True)
    m.add_argument("--strategy", choices=["S0", "S1", "S2", "S3"], default="S2")
    m.add_argument("--v1")
    m.add_argument("--v2")
    m.add_argument("-o", "--output")
    m.add_argument("--now", default=None,
                   help="observation time of the migration on the session's clock (seconds): a number, 'wall' "
                        "(default: the current time) or 'last' (the time of the session's last hook). Time up to "
                        "this point is replayed, so a deadline that expired while the session was suspended is seen")
    m.set_defaults(fn=cmd_migrate)
    v = sub.add_parser("viz", help="export Graphviz dot")
    v.add_argument("spec")
    v.add_argument("-o", "--output")
    v.set_defaults(fn=cmd_viz)
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    return int(a.fn(a))


if __name__ == "__main__":
    sys.exit(main())
