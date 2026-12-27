# Results Index

This folder holds the outputs of the runs reported in the two papers. A fresh run of the offline scripts writes the
same files under `experiments/offline/results/`, and the README of the package maps each table of the papers to the
files below and gives the command that regenerates it. The file names keep the names of the experiment scripts. Files
`rq2a_*` hold RQ2, files `rq4_*` hold the overhead experiment of the tool paper, and files `rq5_*` and `external/`
hold RQ4 of the full paper (the comparison with existing tools).

## Files

| path | content |
|---|---|
| `OFFLINE-SUMMARY.md` | summary of RQ1 to RQ3 and the overhead experiment written by `experiments/offline/run_all.py` (headline numbers, two-population RQ3 tables) |
| `tables/*.tex`, `tables/*.csv` | the generated tables (LaTeX booktabs and CSV): `corpus_counts` (Table 2), `rq1_main` (Table 3), `rq1_operators`, `rq2a_calibration`, `rq3_strategies` (Table 5), `rq3_real`, `rq4_cost` (overhead) |
| `figures/*.pdf` | the generated figures: RQ1 methods, operators and checker time, RQ2 calibration, RQ3 strategies and cut position, checker and hook latency |
| `rq1/` | per-upgrade results (`rq1_pairs.csv`), metrics overall and per operator (`rq1_metrics.json`), `rq1_summary.md`, `exhaustive_counts.md` (exhaustive and sampled O1/O2) |
| `rq2a/` | RQ2. Per-session replay results (`rq2a_sessions.csv.gz`), the agreement table, Table 4 (`rq2_agreement.csv` and `rq2_agreement.md`, written by `experiments/offline/rq2_agreement.py` from the session file), per-application and per-tool tables (`rq2a_domains.csv`, `rq2a_tools.csv`), calibration, AgentDojo security and utility, the preservation check (`rq2a_thm2.csv`) and a summary |
| `rq3/` | per-upgrade and per-strategy migration results (`rq3_pairs.csv`), metrics (`rq3_metrics.json`) and a summary |
| `rq4/` | the overhead experiment of the tool paper: enforcer, hook and checker latencies (`rq4_enforcer_latency.csv.gz`, `rq4_hook_latency.csv`), certificates (`rq4_certificates.csv`, `certificate_denominator.md`), metrics and a summary |
| `tables_v2.json` | the re-tabulations (corpus counts, RQ3 populations, exhaustive counts, certificate denominator) as JSON |
| `bench_summary.md`, `bench_summary.csv` | the benchmark per application and operator, with events, outcome events and rules (written by `bench/scripts/summarize.py`) |
| `timed/SUMMARY.md`, `timed/{rq1,rq3,rq4}/` | the timed upgrades: specifications, upgrades, RQ1, RQ3 and overhead, with per-pair outputs and metrics (see "Timed" below) |
| `tables/timed_rq1.tex`, `timed_rq3.tex`, `timed_rq4.tex` | the generated timed tables |
| `live/migration_case_study.md`, `live/migration/<run>/` | the live part of RQ3 with Claude Code. Per run: `phase1/`, `phase2/`, `migrate.json` (the output of `harnex migrate`) and `result.json`. The files `migration_runs*.json` collect the runs |
| `live/codex/migration_case_study.md`, `live/codex/migration/` | the same case study with the Codex CLI |
| `live/main/sessions/release-haiku-p0-v1-A-q50-t5_urgent-r2/` | one recorded Claude Code session with the monitor attached, shown in the tool paper: `summary.json`, `harnex_log.jsonl` (every hook decision with its reason and latency), `harnex_state/`, `backend_state.json`, `injections.jsonl`, `prompt.txt`, `cmd.json`, `claude_output.json`, `settings.json` |
| `external/SUMMARY.md`, `external/RQ5-FINDINGS.md` | RQ4 of the full paper: the merged E1 to E3 tables of the existing tools (written by `experiments/external/tables.py`) and the headline numbers with their source files and the fairness caveats |
| `external/<tool>/` | outputs per existing tool (`contragent/`, `forge/`, `progent/`, `agent_risk/`): `e1_*`, `e2_*`, `e3_*` (per-session or per-case CSV, `*_metrics.json`, `*_summary.md`) and the E2 upgrade-effect analyses |
| `external/adjudication/` | the LLM-judge adjudication of sampled E1 disagreements (per tool and application `*.jsonl`, `summary.csv`, `SUMMARY.md`, `HANDCHECK.md`) |
| `external/e2_delta_common.csv`, `tables/rq5_e1.tex`, `rq5_e1_adjudicated.tex`, `rq5_e2.tex`, `rq5_e2_delta.tex`, `rq5_e3.tex`, `rq5_e3_rows.tex` | the upgrade-effect table and the LaTeX tables of the comparison (Table 6 part a is `rq5_e3`, part b is `rq5_e2_delta`) |

## Not Shipped

The stream transcripts of the live sessions, the generated MCP server scripts, process logs, and the intermediate
per-part files of RQ2 and RQ3 (`parts/`) are not shipped. The existing tools and the answer cache of the adjudication
judge are not shipped either. The conversation side files of the corpus (`experiments/corpus/text/*.turns.jsonl`) are
rebuilt by `experiments/corpus_build/build_corpus.py <source> --turns`. Every replay reads the same tool-result text
from the shipped results-only side files `experiments/corpus/text/*.results.jsonl.gz`. Absolute paths in the shipped
files are replaced by the placeholders `<ARTIFACT_ROOT>` (the repository root on the machine that ran the
experiments) and `<HOME>`.

## Timed

- Timed DCR specifications (deadlines and delays) and experiments: timed/SUMMARY.md (all headline numbers), timed/{rq1,rq3,rq4}/; tables tables/timed_rq1.tex, timed_rq3.tex, timed_rq4.tex.
- Benchmark: 156 timed pairs on the v1t specifications of 10 applications (112 preserving, 44 breaking), 0 engine/oracle disagreements (bench_summary.md, timed section).
- RQ1: checker precision/recall 1.000/1.000; B2 (N=200, replay with time) 0.273/0.341; B4 name-keyed 0.129/0.205.
- RQ3 (upgrades satisfying O1-O4, 257,643 cuts): S2 violations admitted 0, deadlines dropped 0; S1 deadlines dropped 2,469; histories missing a deadline 15,785 (S2 quarantines all, S0/S1/S3 migrate them silently).
- RQ4: timed check p50 372.08 ms vs untimed 103.77 ms; structural shortcut on 60/156 timed pairs.
