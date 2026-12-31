"""One entry point for the replication package (no Makefile needed).

Usage (from the repository root, Python 3.11; `py -3.11` on Windows, `python3.11` elsewhere):
  run_all.py smoke           tests + the worked release example                              (~40 s)
  run_all.py quick           smoke + RQ1 on 20 upgrade pairs (the default)                   (~50 s)
  run_all.py full            tests + example + all offline experiments + comparison          (~46 min)
  run_all.py timed           the timed experiments (timed RQ1, RQ2, overhead and summary)    (~96 min)
  run_all.py exhaustive      the exhaustive comparison of continuations of RQ2 (the potential column of Table 4
                             of the full paper)                                              (~6 min)
  run_all.py external-tables regenerate the tables of the comparison with existing tools from the shipped
                             results/external/                                                (seconds)
  run_all.py live            print the commands that re-run the live migration case study (needs Claude Code
                             and Codex CLI accounts)
  run_all.py external        print the commands of the optional full run of the existing tools (needs network
                             access to clone them and WSL for FORGE; see experiments/external/README.md)
  run_all.py plan [mode]     print what a mode would run, and exit
`--smoke`, `--quick`, `--full` and `--timed` are accepted as aliases. Extra arguments after `full` or `timed` are
passed to experiments/offline/run_all.py (for example `full --fresh`).

The package is used from ./src (PYTHONPATH is set), so `pip install -e .` is optional for these commands; the test
and experiment dependencies are needed: pip install -e ".[test,experiments]".
Times are wall-clock on the machine of the paper (16 logical CPUs); see README.md, "Run times".
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent

LIVE_COMMANDS = """Re-running the live migration case study (details: experiments/live/README.md).
Requires Claude Code (logged in) or the Codex CLI (logged in), Python 3.11 with the package installed and the MCP
Python SDK 2.x (pip install "mcp>=2"). The generated mcp.json launches the server with the Windows `py -3.11`
launcher; on other systems edit run_session.py ("command": "py") to your Python 3.11 executable. The runs write
into results/live/migration/ (Claude Code) and results/live/codex/migration/ (Codex CLI).

# Claude Code
py -3.11 experiments/live/migration_case_study.py --strategies S2,S0,S3,S1 --repeats 2
py -3.11 experiments/live/migration_case_study.py --cut deploy    --strategies S2,S0,S1 --repeats 2 --phase1-max-turns 4
py -3.11 experiments/live/migration_case_study.py --cut deploy_np --strategies S2,S0,S1 --repeats 2 --phase1-max-turns 4
# Codex CLI
py -3.11 experiments/live/migration_case_study.py --platform codex --strategies S2,S0,S3 --repeats 2 --bypass-hook-trust
py -3.11 experiments/live/migration_case_study.py --platform codex --cut deploy    --strategies S2,S0,S1 --repeats 2 --bypass-hook-trust
py -3.11 experiments/live/migration_case_study.py --platform codex --cut deploy_np --strategies S2,S0,S1 --repeats 2 --bypass-hook-trust
"""
PY = sys.executable
ENV = dict(os.environ, PYTHONPATH=str(ROOT / "src") + os.pathsep + os.environ.get("PYTHONPATH", ""))
REL = "bench/examples/release"

# step -> (what it does, approximate wall-clock time on the paper's machine)
STEPS = {
    "tests": ("the 371 unit and property tests (pytest)", "40 s"),
    "example": ("worked release example: enforce, check, refuse, migrate, certify + gate, lint, chain", "2 s"),
    "rq1-subset": ("RQ1 on the first 20 upgrade pairs (fresh output in experiments/offline/results/rq1/)", "10 s"),
    "offline": ("all offline experiments (RQ1 with its preservation check, the supplementary comparison with the "
                "benchmarks' verdicts, RQ2 session migration, the overhead experiment), tables, figures, summary",
                "45 min"),
    "compare": ("compare the fresh offline results with the shipped results/ (timings excluded)", "seconds"),
    "timed": ("timed RQ1, RQ2 and overhead, and results/timed/SUMMARY.md (rewrites results/timed/)", "96 min"),
    "rq3-exhaustive": ("RQ2 of the full paper, exhaustive comparison of continuations (fresh output in "
                       "experiments/offline/results/rq3_exhaustive/)", "6 min"),
    "external-tables": ("RQ3 of the full paper: rebuild results/tables/rq5_*.tex, results/external/SUMMARY.md and "
                        "e2_delta_common.csv from the shipped results/external/ (the existing tools are not run)",
                        "seconds"),
}
MODES = {
    "smoke": ["tests", "example"],
    "quick": ["tests", "example", "rq1-subset"],
    "full": ["tests", "example", "offline", "compare"],
    "timed": ["timed"],
    "external-tables": ["external-tables"],
    "exhaustive": ["rq3-exhaustive"],
}
EXP = {"numpy": "experiments", "pandas": "experiments", "matplotlib": "experiments"}
NEEDS = {"tests": {"pytest": "test"}, "rq1-subset": EXP, "offline": EXP, "timed": EXP, "rq3-exhaustive": EXP}


def fail(msg: str) -> None:
    sys.exit(f"\nERROR: {msg}")


def check_prerequisites(steps: list[str]) -> None:
    if sys.version_info[:2] < (3, 11):
        fail(f"Python 3.11 or newer is required; this is {sys.version.split()[0]} ({PY}).\n"
             "       On Windows run `py -3.11 run_all.py ...`, elsewhere `python3.11 run_all.py ...`.")
    if not (ROOT / "src" / "harnex" / "cli.py").exists():
        fail(f"src/harnex/ not found under {ROOT}; run this script from an unpacked copy of the package.")
    missing: dict[str, str] = {}
    for s in steps:
        for mod, extra in NEEDS.get(s, {}).items():
            if importlib.util.find_spec(mod) is None:
                missing[mod] = extra
    if missing:
        extras = ",".join(sorted(set(missing.values())))
        fail(f"missing Python packages: {', '.join(sorted(missing))}.\n"
             f"       Install them from {ROOT} with:\n"
             f"       \"{PY}\" -m pip install -e \".[{extras}]\"")


def print_plan(mode: str, steps: list[str]) -> None:
    print(f"run_all.py {mode}: {len(steps)} step(s), Python {sys.version.split()[0]} ({PY})")
    for i, s in enumerate(steps, 1):
        what, eta = STEPS[s]
        print(f"  {i}. {s:15s} {eta:>8s}  {what}")
    print(flush=True)


def run(*args: str, ok=(0,)) -> int:
    print("$ python " + " ".join(args), flush=True)
    rc = subprocess.run([PY, *args], cwd=ROOT, env=ENV).returncode
    if rc not in ok:
        fail(f"command failed with exit code {rc}: python {' '.join(args)}")
    return rc


def step_tests(extra: list[str]) -> None:
    run("-m", "pytest", "-q", "-p", "no:cacheprovider", "tests")


def step_example(extra: list[str]) -> None:
    a = ["-m", "harnex.cli"]
    print("# 0. enforce: replay a v1 session through the enforcer; the premature deploy and the stop before the\n"
          "#    announcement are denied: expect '\"denied\": 2' and '\"accepting\": true', exit code 1 (denials)")
    run(*a, "replay", "--spec", f"{REL}/v1/spec.dcr.json", "--mapping", f"{REL}/v1/mapping.json", "--harness",
        f"{REL}/v1/harness.json", f"{REL}/traces/v1_demo.jsonl", ok=(1,))
    print("\n# 1. check the declared upgrade v1 -> v2: expect 'classification: CONFORMANT', exit code 0")
    run(*a, "check", "--upgrade", f"{REL}/upgrades/v1_to_v2.json", "--format", "text")
    print("\n# 2. the same upgrade with the mapping rule for `release` dropped: expect 'classification: REFUSED', exit code 2")
    run(*a, "check", "--upgrade", f"{REL}/upgrades/v1_to_v2_drift.json", "--format", "text", ok=(2,))
    print("\n# 3. migrate an in-flight session with checked replay (S2): expect '\"status\": \"migrated\"'")
    run(*a, "migrate", "--session", f"{REL}/sessions/inflight.json", "--upgrade", f"{REL}/upgrades/v1_to_v2.json",
        "--strategy", "S2")
    with tempfile.TemporaryDirectory() as td:
        cert = str(Path(td) / "c12.json")
        print("\n# 4. emit a refinement certificate, then pass the deployment gate: expect 'Harnex gate: PASS'")
        run(*a, "check", "--upgrade", f"{REL}/upgrades/v1_to_v2.json", "--emit-cert", cert, "--format", "text")
        run(*a, "gate", f"{REL}/v1", f"{REL}/v2", "--upgrade", f"{REL}/upgrades/v1_to_v2.json", "--cert", cert,
            "--format", "text")
    print("\n# 5. realisability lint of v2: expect '\"unrealizable_events\": []', exit code 0")
    run(*a, "lint", f"{REL}/v2/spec.dcr.json", "--realizable", f"{REL}/v2")
    print("\n# 6. a chain v1 -> v2 -> v3 with composed certificates: expect 'composed certificate G_n <= G_0: verified=True'")
    run(*a, "check-chain", f"{REL}/v1", f"{REL}/v2", f"{REL}/v3", "--upgrades", f"{REL}/upgrades/v1_to_v2.json",
        f"{REL}/upgrades/v2_to_v3.json", "--against-reference", "--certs")


def step_rq1_subset(extra: list[str]) -> None:
    run("experiments/offline/rq1_upgrade_checking.py", "--limit", "20")


def step_offline(extra: list[str]) -> None:
    run("experiments/offline/run_all.py", *extra)


def step_compare(extra: list[str]) -> None:
    run("experiments/offline/compare_with_shipped.py")


def step_timed(extra: list[str]) -> None:
    run("experiments/offline/run_all.py", "--timed", *(extra or ["--fresh"]))


def step_external_tables(extra: list[str]) -> None:
    run("experiments/external/tables.py", *extra)


def step_rq3_exhaustive(extra: list[str]) -> None:
    run("experiments/offline/rq3_exhaustive.py", "--out", "experiments/offline/results/rq3_exhaustive", *extra)


RUN = {"tests": step_tests, "example": step_example, "rq1-subset": step_rq1_subset, "offline": step_offline,
       "compare": step_compare, "timed": step_timed, "external-tables": step_external_tables,
       "rq3-exhaustive": step_rq3_exhaustive}
DONE = {
    "smoke": "smoke: done. The engine, its tests and the worked example work.",
    "quick": "quick: done. RQ1 subset in experiments/offline/results/rq1/; the full results are shipped in results/.",
    "full": "full: done. Fresh results in experiments/offline/results/ (SUMMARY.md). The run also copied its tables, "
            "figures and summary over results/: `git diff --stat results` lists them (timing-dependent values only), "
            "`git checkout -- results` restores the shipped files.",
    "timed": "timed: done. Fresh timed results in results/timed/; `git diff results/timed` shows what changed "
             "(timings only), `git checkout -- results/timed results/tables` restores the shipped files.",
    "external-tables": "external-tables: done. `git status results/tables results/external` shows any difference "
                       "from the shipped tables and summary (expected: none). The full run, which clones "
                       "and runs the existing tools, is optional: experiments/external/README.md gives its commands.",
    "exhaustive": "exhaustive: done. Fresh results in experiments/offline/results/rq3_exhaustive/. Compare "
                  "rq3_exhaustive_summary.md with the shipped results/rq3_exhaustive/ (the counts are deterministic, "
                  "the CPU and wall-clock times are not).",
}


def main() -> None:
    argv = [a[2:] if a in ("--quick", "--full", "--timed", "--smoke") else a for a in sys.argv[1:]]
    if argv and argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return
    mode = argv[0] if argv else "quick"
    extra = argv[1:]
    if mode == "plan":
        m = extra[0] if extra else "quick"
        if m not in MODES:
            fail(f"unknown mode {m!r}; choose one of: {', '.join(MODES)}")
        print_plan(m, MODES[m])
        return
    if mode == "live":
        print(__doc__)
        print(LIVE_COMMANDS)
        for exe in ("claude", "codex"):
            where = shutil.which(exe)
            print(f"{exe}: {'found at ' + where if where else 'not found on PATH (needed only to re-run live sessions)'}")
        return
    if mode == "external":
        print(__doc__)
        print("Install commands, prerequisites, run commands and times: experiments/external/README.md.")
        ext = ROOT / "experiments" / "external" / "vendor"
        for name in ("contragent", "forge", "sasy", "progent", "agent_risk"):
            print(f"vendor/{name}: {'present' if (ext / name).exists() else 'not cloned (see experiments/external/README.md)'}")
        wsl = shutil.which("wsl")
        print(f"wsl: {'found at ' + wsl if wsl else 'not found (needed only for FORGE)'}")
        return
    if mode not in MODES:
        fail(f"unknown mode {mode!r}.\n{__doc__}")
    steps = MODES[mode]
    check_prerequisites(steps)
    print_plan(mode, steps)
    t_all = time.time()
    for i, s in enumerate(steps, 1):
        print(f"=== step {i}/{len(steps)}: {s} (about {STEPS[s][1]}) ===", flush=True)
        t = time.time()
        RUN[s](extra)
        print(f"=== step {s} finished in {time.time() - t:.0f} s\n", flush=True)
    print(f"{DONE[mode]}\nTotal wall-clock time: {time.time() - t_all:.0f} s")


if __name__ == "__main__":
    main()
