# Harnex: Verifiable Harness Upgrades and Session Migration for LLM Agents

Harnex keeps the natural language business logic rules of an LLM agent fixed as a specification (a DCR graph) while
the agent's harness (its tools, MCP servers, sub-agents, prompts and hooks) changes. It monitors every tool call
through a versioned interpretation, checks an upgrade declaration before an upgrade is deployed, and moves an
in-progress session to the new harness by checked replay or puts it in quarantine. This package accompanies the full
paper *Verifiable Harness Upgrades and Session Migration for LLM Agents* and the tool paper *Harnex: A Tool for
Verifying Harness Upgrades and Migrating Sessions of LLM Agents*, both by Mojtaba Eshghie (King's College London).

## Quick Start

Harnex needs Python 3.11 and has no runtime dependencies. The commands below run from the repository root. If the
`harnex` command is not on `PATH`, use `py -3.11 -m harnex.cli` (Windows) or `python3.11 -m harnex.cli` instead.

| step | command | expected outcome |
|---|---|---|
| install | `py -3.11 -m pip install -e ".[test,experiments]"` | the `harnex` command is installed |
| run the tests | `py -3.11 -m pytest -q` | `371 passed` (about 30 s) |
| check a conformant upgrade | `harnex check --upgrade bench/examples/release/upgrades/v1_to_v2.json --format text` | `classification: CONFORMANT`, exit code 0 |
| check a broken upgrade | `harnex check --upgrade bench/examples/release/upgrades/v1_to_v2_drift.json --format text` | `classification: REFUSED  (O1 coverage: uncovered effectful tools ['release'])`, exit code 2 |
| migrate a session | `harnex migrate --session bench/examples/release/sessions/inflight.json --upgrade bench/examples/release/upgrades/v1_to_v2.json --strategy S2` | `"status": "migrated"` |
| certify | `harnex check --upgrade bench/examples/release/upgrades/v1_to_v2.json --emit-cert c12.json` | writes the refinement certificate `c12.json` |
| gate | `harnex gate bench/examples/release/v1 bench/examples/release/v2 --upgrade bench/examples/release/upgrades/v1_to_v2.json --cert c12.json --format text` | `Harnex gate: PASS  classification=CONFORMANT  exhaustive_O1O2=True`, exit code 0 |

The example is a release agent. Version 1 has `run_tests` and `deploy_service`. Version 2 splits the tests into
`unit_tests` and `integration_tests` and renames the deployment to `release(service, env)`. The rules require tests and
an approval before a deployment and an announcement after it. The broken upgrade drops the interpretation of
`release`. `py -3.11 run_all.py smoke` runs the tests and all steps of the example (including monitoring a recorded
session, linting and a chain of three versions) and prints the expected line before each step. In the output of
`harnex check`, "O4 liveness" is the possible-completion obligation of the papers.

## Using Harnex on Your Own Harness

A harness version is a folder (a bundle) with three files, and an upgrade declaration connects two bundles. The
release example in `bench/examples/release/` serves as a template for all four files.

| file | content | template |
|---|---|---|
| `harness.json` | the tool catalog: every tool with its parameters and an effect flag, plus sub-agents and the MCP server name | `bench/examples/release/v1/harness.json` |
| `spec.dcr.json` | the specification: the events and the DCR relations that encode the natural language business logic rules | `bench/examples/release/v1/spec.dcr.json` |
| `mapping.json` | the interpretation: ordered rules that map each tool call (tool, arguments, calling agent) to an event or to no event, and optional post-call rules that map tool results to outcome events | `bench/examples/release/v1/mapping.json` |
| `upgrades/<name>.json` | the upgrade declaration: the two bundles, the translation of old calls into new ones (`rho`) and the correspondence of the new events to the old ones (`eta`) | `bench/examples/release/upgrades/v1_to_v2.json` |

`harnex lint <bundle>/spec.dcr.json --realizable <bundle>` checks a specification against its interpretation, and
`harnex check --upgrade <declaration>` checks an upgrade. To monitor Claude Code, write its settings with

```
harnex init-hooks <bundle> -o .claude/settings.json --state-dir .harnex-state --log harnex-log.jsonl
claude -p "<task>" --settings .claude/settings.json --setting-sources project --mcp-config mcp.json
```

The settings register the hook `python -m harnex.hooks.claude_code` for PreToolUse (with `"onFailure": "block"`,
which needs Claude Code 2.1.295 or later), Stop and SubagentStop, and PostToolUse when the interpretation has post-call
rules. If the tools come from an MCP server, add `"mcp_server": "<server name>"` to `harness.json` so that the hook
maps `mcp__<server>__<tool>` to the catalog name. For the Codex CLI, write the hooks into a Codex home with

```
harnex init-hooks --platform codex --out <CODEX_HOME> --mcp <name>=<server script>
```

and point the hook at the bundle through the `HARNEX_BUNDLE`, `HARNEX_STATE_DIR` and `HARNEX_LOG` environment
variables or through a `harnex_session.json` file in the working directory or its parent (see `experiments/live/README.md`).
Codex runs these hooks only after they are trusted with `/hooks` in an interactive session. A denied call reaches the
agent with the reason and the tools that would discharge it. `harnex migrate` moves a saved session state to a new
version, and `harnex --help` lists all commands.

Checked replay (strategy S2) migrates a session only when its recorded history can be replayed on the new
specification. Otherwise it refuses and names the reason with one of these codes.

| code | checked replay refuses because |
|---|---|
| `open_call` | a tool call was admitted and its result is not yet recorded, and the old or the new interpretation has post-call rules (`post_rules`, or rules with `phase: post` of the earlier format). A call is open from its admission until its post-call hook, or, when the interpretation has no post-call rules, until the next call of the same principal or a stop request. When neither interpretation has post-call rules the session is migrated and the open call is carried to the translated call |
| `invalid_log` | the old interpretation does not admit the recorded history, the stored state is not the state that the recorded history produces, or the session was last migrated by reset, copy-by-name or unchecked replay, whose state the history does not explain |
| `untranslatable` | a recorded call has no translation under the upgrade |
| `interpretation_mismatch` | the new interpretation maps a translated call to another event than the upgrade declares |
| `denied` | the new interpretation denies a translated call |
| `non_replayable` | the translated history with its time steps is not a run of the new specification |
| `recorded_miss` | a deadline that the history already missed is still owed under the new specification |
| `no_completion` | the migrated state cannot reach an accepting state |

The upgrade check decides its verdict in a fixed order. It first checks the time conventions, then coverage (O1) and
consistency (O2), then liveness (O4) and the rule that every outcome event stays enabled when its call is admitted,
and only then refinement (O3). An upgrade that fails one of the earlier checks is reported as `refused`, also when it
is a relaxation at the same time.

## Repository Layout

```
src/harnex/           Harnex: DCR engine, interpretation, upgrade checker, certificates, gate, monitor, migration, hooks, CLI
tests/                unit tests and property tests of every theorem
bench/                the benchmark: 10 applications, 409 generated and 3 real upgrades, 156 timed upgrades, the release example
experiments/offline/  RQ1 and RQ2, the supplementary studies on recorded sessions, the overhead experiment and the
                      timed upgrades (no LLM, no network)
experiments/external/ the comparison with existing tools (RQ3 of the full paper): adapters, runners, tables
experiments/live/     the live migration case study with Claude Code and the Codex CLI
experiments/corpus/   81,523 recorded agent sessions from public agent benchmarks, with INDEX.md
experiments/corpus_build/  the scripts that built the corpus from the upstream repositories
results/              the results reported in the papers (index: results/SUMMARY.md)
appendix/appendix.pdf the appendix: the formal record with all definitions and proofs
appendix/supplement.pdf  the supplementary material: full protocol, all result tables and the supplementary studies
run_all.py            one-command reproduction (reproduce.sh and reproduce.ps1 wrap it)
```

## Reproducing the Results of the Papers

The offline results are deterministic. A fresh run on any machine gives the same decisions and counts from the
shipped benchmark and corpus, with fixed seeds and without an LLM or network access. Timing values (latencies, checker
and certificate times) and the baseline B3, whose budget is the measured checker time, depend on the machine.
`py -3.11 run_all.py full` compares a fresh run with the shipped files and skips these values. Run times were measured
on an Intel Core Ultra 9 285H with 16 logical CPUs and 64 GB under Windows 11 and Python 3.11.9. Machines with fewer
cores take longer for the replay of the recorded sessions and for session migration.

The shipped files of RQ1, of the preservation check, of session migration (RQ2) and of the timed RQ1 and RQ2 come from
one run of the final code on a Linux cluster with Python 3.11.9 (batch 20261231-mt2, commit fd8165e3 of this
repository). Their decisions and counts do not depend on the machine. The checker times and the
B3 columns in `results/rq1/` and `results/timed/rq1/` are those of the cluster nodes, which are slower than the
machine above (mean checker time 438.9 ms against 291.6 ms untimed, and 2,111.6 ms against 1,380.0 ms timed). The
overhead experiment (`results/rq4/`, `results/timed/rq4/`) was not rerun and keeps the times measured on the machine
above. Its untimed checker times were read from the RQ1 file of the earlier run on that machine, which is under the
git tag `results-before-migration-time-fix`. With the larger time budget on the cluster, B3 at budget x1 rejects one more
timed upgrade (`release/T_DEADLINE_REMOVE_1`), so its timed recall is 0.773 where the earlier run gave 0.750.

| paper result | shipped file | regenerated by | time |
|---|---|---|---|
| Table 2, the corpus | `results/tables/corpus_counts.csv` | `experiments/offline/tables_v2.py` (part of `run_all.py full`) | seconds |
| Table 3, RQ1 upgrade checking | `results/tables/rq1_main.csv`, `results/rq1/` | `experiments/offline/rq1_upgrade_checking.py` | 31 min |
| RQ1 preservation check, 0 violations in 1,175,668 admitted replays, and 34,973 outcome events in the v1 replays | `results/rq2a/rq2a_metrics.json` (`thm2_totals`), `results/rq2a/rq2a_summary.md` | `experiments/offline/rq2a_replay.py` | 2.5 min |
| Table 4, RQ2 session migration strategies | `results/tables/rq3_strategies.csv`, `results/rq3/` | `experiments/offline/rq3_migration.py` | 3 min |
| Table 4, column potential (exhaustive comparison of continuations) | `results/rq3_exhaustive/` | `py -3.11 run_all.py exhaustive` (`experiments/offline/rq3_exhaustive.py`) | 6 min |
| RQ2 counts split by history category, and the tables and summaries of session migration | `results/tables/rq3_categories.csv`, `results/tables/timed_rq3_categories.csv`, `results/migration_summary.json` | `experiments/offline/migration_tables.py --results ../../results` | seconds |
| RQ2 before and after the migration-time repair, with a cause for every changed count | `results/CHANGES-MIGRATION-TIME.md` (earlier result files: git tag `results-before-migration-time-fix`) | `experiments/offline/compare_migration.py`, witness cuts by `experiments/offline/migration_witnesses.py`, consistency checks by `experiments/offline/check_migration.py` | 2 min |
| Table 5 part a, upgrade admission by existing tools (E3) | `results/tables/rq5_e3.tex`, `results/external/{progent,agent_risk}/` | `py -3.11 run_all.py external-tables` | seconds |
| Table 5 part b, rules of existing monitors under an upgrade (E2) | `results/tables/rq5_e2_delta.tex`, `results/external/e2_delta_common.csv` | `py -3.11 run_all.py external-tables` | seconds |
| timed upgrades (RQ1, RQ2 and overhead with deadlines) | `results/timed/SUMMARY.md`, `results/tables/timed_rq*.tex` | `py -3.11 run_all.py timed` | 96 min |
| the live part of RQ2 | `results/live/migration_case_study.md`, `results/live/codex/migration_case_study.md` | `experiments/live/migration_case_study.py` | not measured |
| tool paper, overhead of decisions, checks and certificates | `results/tables/rq4_cost.csv`, `results/rq4/rq4_summary.md` | `experiments/offline/rq4_cost.py` | 6.5 min |

The package also holds supplementary studies that the papers do not report. The supplementary material
(`appendix/supplement.pdf`) describes them in full.

| supplementary study | shipped file | regenerated by | time |
|---|---|---|---|
| agreement of the v1 monitor with the benchmarks' own verdicts on the recorded sessions | `results/rq2a/rq2_agreement.csv`, `results/rq2a/` | `experiments/offline/rq2a_replay.py`, then `py -3.11 experiments/offline/rq2_agreement.py results/rq2a` | 2.5 min, then seconds |
| assessment of 210 recorded sessions against the benchmarks' rule text by two LLM assessors (Claude Opus and Claude Sonnet) | `results/rq2_assessment/` | `py -3.11 experiments/offline/rq2_assessment.py score results/rq2_assessment` (the verdicts are shipped) | seconds |
| existing runtime monitors on the recorded sessions (E1) and the LLM-judge check of disputed flags | `results/tables/rq5_e1*.tex`, `results/external/` | `py -3.11 run_all.py external-tables` | seconds |

The one-command modes of `run_all.py` are listed below. `py -3.11 run_all.py plan <mode>` prints the steps of a mode
without running them.

| command | what it runs | time |
|---|---|---|
| `py -3.11 run_all.py smoke` | the tests and the release example | 40 s |
| `py -3.11 run_all.py quick` (`./reproduce.sh`, `.\reproduce.ps1`) | smoke and RQ1 on 20 upgrades | 50 s |
| `py -3.11 run_all.py full` | smoke, RQ1 with its preservation check, the supplementary comparison with the benchmarks' verdicts, RQ2, the overhead experiment, tables, figures, and the comparison with `results/` | 46 min |
| `py -3.11 run_all.py timed` | the timed RQ1, RQ2 and overhead experiments and their summary | 96 min |
| `py -3.11 run_all.py exhaustive` | the exhaustive comparison of continuations of RQ2, written to `experiments/offline/results/rq3_exhaustive/` | 6 min |
| `py -3.11 run_all.py external-tables` | the tables of the comparison with existing tools, from the shipped results | seconds |

The full and timed modes copy their tables, figures and summaries over `results/`, and `git diff results` then shows
the timing-dependent values that changed. Re-running the comparison with existing tools needs the tools installed at
the pinned commits given in `experiments/external/README.md` (about one hour of runs, plus WSL for FORGE). Re-running
the live case study needs Claude Code and Codex CLI accounts (`experiments/live/README.md`). Its runs are not
bit-reproducible, and the shipped per-run records hold every decision and metric.

## Names in the Files

The files and folders keep the names of the experiment scripts, so their numbers are not the numbers of the research
questions of the full paper. The table says which question each name serves.

| in the files | in the papers |
|---|---|
| `rq1_*`, `results/rq1/` | RQ1 of the full paper, upgrade admission |
| `rq2a_*`, `results/rq2a/` | the replay of the recorded sessions. Its `thm2` entries are the preservation check of RQ1, and the rest is the supplementary comparison with the benchmarks' verdicts |
| `rq2_assessment`, `results/rq2_assessment/` | the supplementary assessment against the benchmarks' rule text |
| `rq3_*`, `results/rq3/`, `results/rq3_exhaustive/` | RQ2 of the full paper, session migration |
| `rq4_*`, `results/rq4/` | the overhead experiment of the tool paper |
| `rq5_*`, `results/external/` | RQ3 of the full paper, the comparison with existing tools. E3 is upgrade admission and E2 the rules under an upgrade. E1, the monitors on recorded sessions, is supplementary |
| B1 to B4, S0 to S4 | the baseline checks and the migration strategies of the full paper |
| `O4 liveness` | possible completion |

## Requirements

| what | version | needed for |
|---|---|---|
| Python | 3.11 (tested with 3.11.9) | everything (`py -3.11` on Windows, `python3.11` elsewhere) |
| `[test]` extra | pytest | the tests |
| `[experiments]` extra | numpy, pandas, matplotlib, networkx, pyyaml, tabulate | the offline experiments, tables and figures |
| `[live]` extra (optional) | `mcp>=2` | the live case study |
| Claude Code, Codex CLI (optional) | Claude Code 2.1.304 with Haiku, Codex CLI with gpt-6-luna, both logged in | re-running the live case study |
| existing tools (optional) | ContrAgent, FORGE/SASY, Progent and agent-risk at pinned commits, Soufflé 2.5 under WSL for FORGE | re-running the comparison with existing tools |

The offline code is platform-independent and was run on Windows 11. `reproduce.sh` covers Linux and macOS.

## Data Provenance and Licences

Our code and documentation are under the MIT licence (`LICENSE`). The files in `experiments/corpus/` and `bench/raw/`
are derived data (tool-call trajectories normalised to a common format, with tool results truncated to 160 characters
and the benchmarks' verdicts, plus tool catalogs and natural language business logic rules) and remain under the
licences of their sources. The third-party tools and the upstream benchmark repositories are not redistributed.

| source | used for | licence |
|---|---|---|
| tau2-bench | tau2 airline, retail and telecom catalogs, business logic rules and recorded trajectories | MIT |
| tau-bench | tau1 airline and retail catalogs, business logic rules and recorded trajectories (the real tau1 to tau2 upgrade) | MIT |
| AgentDojo | banking, slack, travel and workspace tool suites and recorded runs | MIT |
| SOPBench | SOPs, tool schemas and recorded outputs (bank, dmv, hotel, library, and the SOPs of the other SOPBench applications in `bench/raw/sopbench/`) | code MIT, data CC BY 4.0 |
| FORGE | AgentDojo runs (`forge_agentdojo_*`) | Apache-2.0 |
| AgentLTL procedural-compliance repository | per-task tau-bench constraint specifications (`bench/raw/agentltl/`, reference only) | MIT |
| GitHub MCP server | tool names and parameters of v0.17 and v0.20 (the coding-agent application, a real upgrade) | MIT (catalog metadata only) |
| MCP server and Claude Code release notes | the evolution events of `bench/raw/mcp-evolution.md` (each with its URL) | cited facts |
| existing tools: ContrAgent, FORGE/SASY, Progent, agent-risk (not shipped) | the outputs in `results/external/` | Apache-2.0, Apache-2.0, MIT, BSD-2-Clause (logs CC-BY-4.0) |

Repositories, commits and extraction details are in `experiments/corpus/INDEX.md` and the `SOURCE.txt` files under
`bench/raw/`. The user data in these benchmarks is synthetic, and the corpus contains no personal data. The live
sessions ran against a simulated backend.
