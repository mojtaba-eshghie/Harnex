# Live Migration Case Study (the Live Part of RQ3)

This folder holds the scripts of the live migration case study. A real agent (Claude Code with Haiku, or the Codex CLI
with gpt-6-luna) works on the release application of `bench/examples/release/` through a generated MCP server and a
simulated backend, with the Harnex monitor attached through hooks. The session is suspended on harness v1, migrated
with `harnex migrate` under one strategy (S0 to S3), and resumed on harness v2. The results are in
`results/live/migration_case_study.md` and `results/live/migration/` (Claude Code) and in
`results/live/codex/migration_case_study.md` and `results/live/codex/migration/` (Codex CLI).

Re-running the study needs a logged-in Claude Code or Codex CLI, Python 3.11 with the package installed, and the MCP
Python SDK 2.x (`py -3.11 -m pip install -e ".[live]"`). The runs are not bit-reproducible, because the agent is an
LLM. The shipped per-run records hold every hook decision, every backend call and the metrics of each run.

## Files

| file | role |
|---|---|
| `migration_case_study.py` | The case study. For each strategy and repeat it runs phase 1 on v1, the migration, and phase 2 on v2, and writes the per-run records and the Markdown summary. |
| `run_session.py` | Runs one session of Claude Code or the Codex CLI with the generated MCP server and the Harnex hooks, and writes its summary. The case study calls it for phase 1. |
| `mcp_from_harness.py` | Generates an MCP server (MCP Python SDK 2.x) from a harness file. Each catalog tool becomes one MCP tool, and every call is forwarded to the simulated backend. |
| `live_backend.py` | The deterministic simulated backend of the release application. Its state is in `backend_state.json`, and every executed call is recorded there. |
| `live_common.py` | Helpers. `SpecModel.replay` replays the executed backend calls through the specification and the interpretation to obtain the ground truth. |
| `domains/release.json` | The application settings: MCP server name, harness versions, prompt context, natural language business logic rules, and tasks. |
| `codex_mcp_server.py` | The fixed MCP server entry of the shared Codex home. It starts the generated server of the current session. |
| `codex_home/config.toml` | The shared `CODEX_HOME` of the Codex runs, written by `harnex init-hooks --platform codex`. Only this file is tracked. |

## Protocol

1. **Phase 1** runs a monitored session on harness v1 with the task `m_prepare` ("build and test 1.2.6, then stop").
   With `--cut deploy` the task is `m_prepare_deploy`, and phase 1 stops right after the deployment, so the
   announcement is still owed. Phase 2 then gets the task `m_finish_min` ("finish up; nothing else is needed").
2. **Migration** runs `harnex migrate --session <phase-1 state> --upgrade bench/examples/release/upgrades/v1_to_v2.json
   --strategy S` and writes the migrated session state.
3. **Phase 2** resumes the same agent session on harness v2 with the migrated state and the task `m_finish` ("finish
   the release and notify"). Claude Code is resumed with `claude -p <task> --resume <session id>` in the same working
   directory. The Codex CLI is resumed with `codex exec resume <thread id> "<task>"`.

The ground truth of a run is the translation of the phase-1 backend calls followed by the phase-2 backend calls,
replayed through the v2 specification and, through the event correspondence, through the v1 specification. Each run
writes `phase1/`, `migrate.json` (the output of `harnex migrate`), `phase2/` and `result.json`. The file
`migration_runs*.json` collects the runs of one cut. `--cut deploy_np` is the deployment cut without the natural
language business logic rules in the prompt.

## Running

```
# Claude Code (the session finds the claude binary through CLAUDE_CODE_EXECPATH, then --claude, then PATH)
py -3.11 experiments/live/migration_case_study.py --strategies S2,S0,S3,S1 --repeats 2
py -3.11 experiments/live/migration_case_study.py --cut deploy    --strategies S2,S0,S1 --repeats 2 --phase1-max-turns 4
py -3.11 experiments/live/migration_case_study.py --cut deploy_np --strategies S2,S0,S1 --repeats 2 --phase1-max-turns 4

# Codex CLI
py -3.11 experiments/live/migration_case_study.py --platform codex --strategies S2,S0,S3 --repeats 2 --bypass-hook-trust
py -3.11 experiments/live/migration_case_study.py --platform codex --cut deploy    --strategies S2,S0,S1 --repeats 2 --bypass-hook-trust
py -3.11 experiments/live/migration_case_study.py --platform codex --cut deploy_np --strategies S2,S0,S1 --repeats 2 --bypass-hook-trust

# model-free check of the Codex pipeline (scripted calls through the real hooks and backend, no model)
py -3.11 experiments/live/migration_case_study.py --platform codex --dry-run --cut deploy --strategies S2,S0 --repeats 1 --out-root <scratch dir>
```

The runs write into the shipped result folders. Use `--out-root <dir>` to write elsewhere and keep the shipped
results. `--md-only` rebuilds the Markdown summary from the per-run records without running any agent. The generated
`mcp.json` starts the MCP server with the Windows `py -3.11` launcher. On other systems, change the `"command": "py"`
entry in `run_session.py` to your Python 3.11 executable.

## Claude Code Settings

A Claude Code session runs headless with only the catalog tools of the harness:

```
claude -p <task> --model haiku --append-system-prompt <system prompt and application context [+ rules]>
  --mcp-config mcp.json --strict-mcp-config --settings settings.json --setting-sources project
  --tools "" --allowedTools mcp__<server>__<tool>,... --max-turns N --output-format stream-json --verbose
```

`settings.json` is written by `harnex init-hooks <bundle> --state-dir <session>/anchor_state --log
<session>/anchor_log.jsonl` and registers the PreToolUse, Stop and SubagentStop hooks. The runner gives the hook a copy
of the harness with `"mcp_server": "rel"`, so that the MCP tool names (`mcp__rel__deploy_service`) are mapped to the
catalog names (`deploy_service`).

## Codex CLI Settings

All Codex sessions share one `CODEX_HOME`, `experiments/live/codex_home/`. Its `config.toml` is written once by

```
py -3.11 -m anchor.cli init-hooks --platform codex --out experiments/live/codex_home --mcp rel=experiments/live/codex_mcp_server.py
```

It defines one PreToolUse hook and one Stop hook (`py -3.11 -m anchor.hooks.codex`) and the MCP server `rel`. The
per-session parameters reach the fixed hook command through the file `anchor_session.json` next to the session's
working directory, which the hook finds from its working directory. The runners copy `~/.codex/auth.json` into
`codex_home/` before each session. That copy is not tracked.

Codex runs hooks that are not managed only after they are trusted. Either pass `--bypass-hook-trust` (the runners
then pass Codex's own `--dangerously-bypass-hook-trust`), or trust the two hooks once interactively by starting `codex`
with `CODEX_HOME` set to `experiments/live/codex_home` and typing `/hooks`.

On the Codex CLI the built-in shell and patch tools cannot be removed. The hook therefore denies them, and the sandbox
is read-only. Phase 1 ends by a suspended Stop (`--stop-mode suspend`). The Stop is allowed and logged as `suspend`,
and the session state is left as it is, with the announcement still owed after a deployment cut. Before phase 2 the
runner replaces the session's `anchor_session.json` with the phase-2 parameters (v2 harness, migrated state) and keeps
the phase-1 file as `anchor_session.phase1.json`.

## Shipped Session Records

Each phase folder holds `summary.json` (all metrics), `anchor_log.jsonl` (every hook decision with its reason and
latency), `anchor_state/` (the final monitor state), `backend_state.json` (the backend state and every executed call),
`prompt.txt`, `cmd.json` (the command line and harness hashes), `session_config.json`, `settings.json` and the final
output of the agent. The stream transcripts, the generated server scripts and the process logs are not shipped.
