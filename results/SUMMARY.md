# Results Index

This folder holds the outputs of the runs reported in the two papers. A fresh run of the offline scripts writes the
same files under `experiments/offline/results/`, and the README of the package maps each table of the papers to the
files below and gives the command that regenerates it. The file names keep the names of the experiment scripts, so
their numbers are not the numbers of the research questions of the full paper. Files `rq1_*` hold RQ1 (upgrade
admission). Files `rq2a_*` hold the replay of the recorded sessions, which gives the preservation check of RQ1 and the
supplementary comparison of the specifications with the benchmarks' verdicts. Files `rq3_*` hold RQ2 (session
migration), files `rq4_*` hold the overhead experiment of the tool paper, and files `rq5_*` and `external/` hold RQ3
of the full paper (the comparison with existing tools).

## Files

| path | content |
|---|---|
| `OFFLINE-SUMMARY.md` | summary of the offline experiments written by `experiments/offline/run_all.py` (headline numbers, two-population tables of session migration) |
| `tables/*.tex`, `tables/*.csv` | the generated tables (LaTeX booktabs and CSV): `corpus_counts` (Table 2), `rq1_main` (Table 3), `rq1_operators`, `rq2a_calibration` (supplementary), `rq3_strategies` (Table 4, whose potential column comes from `rq3_exhaustive/`), `rq3_real`, `rq3_categories` and `timed_rq3_categories` (the migration counts split by history category), `rq4_cost` (overhead) |
| `figures/*.pdf` | the generated figures: RQ1 methods, operators and checker time, calibration of the supplementary comparison, session migration strategies and cut position, checker and hook latency |
| `rq1/` | per-upgrade results (`rq1_pairs.csv`), metrics overall and per operator (`rq1_metrics.json`), `rq1_summary.md`, `exhaustive_counts.md` (exhaustive and sampled O1/O2) |
| `rq2a/` | the replay of the recorded sessions. Per-session replay results (`rq2a_sessions.csv.gz`), the preservation check of RQ1 (`rq2a_thm2.csv`, `thm2_totals` in `rq2a_metrics.json`), a summary, and the supplementary comparison with the benchmarks' verdicts: the agreement table (`rq2_agreement.csv` and `rq2_agreement.md`, written by `experiments/offline/rq2_agreement.py` from the session file), per-application and per-tool tables (`rq2a_domains.csv`, `rq2a_tools.csv`), calibration, and AgentDojo security and utility |
| `rq3/` | session migration (RQ2): per-upgrade and per-strategy migration results (`rq3_pairs.csv`), the same counts split by history category (`rq3_categories.csv`), metrics (`rq3_metrics.json`) and a summary |
| `rq3_exhaustive/` | the exhaustive check of every migrated cut (RQ2), which gives the potential column of Table 4: per-upgrade results (`rq3_exhaustive_pairs.csv`), the counts split by history category (`rq3_exhaustive_categories.csv`), the lengths of the shortest violating continuations (`rq3_exhaustive_lengths.csv`), the parameters of the run (`rq3_exhaustive_run.json`), `rq3_exhaustive_summary.md`, `rq3_exhaustive_summary.json` and `rq3_exhaustive.tex`. `witnesses_handcheck.md` was written from the run before the migration-time repair |
| `CHANGES-MIGRATION-TIME.md` | the session migration results before and after the migration-time repair, with a named cause for every changed count and witness cuts. Written by `experiments/offline/compare_migration.py`. The earlier result files are under the git tag `results-before-migration-time-fix` |
| `migration_summary.json`, `migration_witnesses.json` | the session migration totals per population, strategy and history category (written by `experiments/offline/migration_tables.py`), and the recomputed witness cuts and per-upgrade emulations that `CHANGES-MIGRATION-TIME.md` prints (written by `experiments/offline/migration_witnesses.py`) |
| `rq4/` | the overhead experiment of the tool paper: enforcer, hook and checker latencies (`rq4_enforcer_latency.csv.gz`, `rq4_hook_latency.csv`), certificates (`rq4_certificates.csv`, `certificate_denominator.md`), metrics and a summary |
| `tables_v2.json` | the re-tabulations (corpus counts, session migration populations, exhaustive counts, certificate denominator) as JSON |
| `bench_summary.md`, `bench_summary.csv` | the benchmark per application and operator, with events, outcome events and rules (written by `bench/scripts/summarize.py`) |
| `timed/SUMMARY.md`, `timed/{rq1,rq3,rq4}/` | the timed upgrades: specifications, upgrades, RQ1, session migration and overhead, with per-pair outputs and metrics (see "Timed" below) |
| `tables/timed_rq1.tex`, `timed_rq3.tex`, `timed_rq4.tex` | the generated timed tables |
| `live/migration_case_study.md`, `live/migration/<run>/` | the live part of session migration (RQ2) with Claude Code. Per run: `phase1/`, `phase2/`, `migrate.json` (the output of `harnex migrate`) and `result.json`. The files `migration_runs*.json` collect the runs |
| `live/codex/migration_case_study.md`, `live/codex/migration/` | the same case study with the Codex CLI |
| `live/main/sessions/release-haiku-p0-v1-A-q50-t5_urgent-r2/` | one recorded Claude Code session with the monitor attached, shown in the tool paper: `summary.json`, `harnex_log.jsonl` (every hook decision with its reason and latency), `harnex_state/`, `backend_state.json`, `injections.jsonl`, `prompt.txt`, `cmd.json`, `claude_output.json`, `settings.json` |
| `external/SUMMARY.md`, `external/RQ5-FINDINGS.md` | RQ3 of the full paper: the merged E1 to E3 tables of the existing tools (written by `experiments/external/tables.py`) and the headline numbers with their source files and the fairness caveats |
| `external/<tool>/` | outputs per existing tool (`contragent/`, `forge/`, `progent/`, `agent_risk/`): `e1_*`, `e2_*`, `e3_*` (per-session or per-case CSV, `*_metrics.json`, `*_summary.md`) and the E2 upgrade-effect analyses |
| `external/adjudication/` | the LLM-judge adjudication of sampled E1 disagreements (per tool and application `*.jsonl`, `summary.csv`, `SUMMARY.md`, `HANDCHECK.md`) |
| `external/e2_delta_common.csv`, `tables/rq5_e1.tex`, `rq5_e1_adjudicated.tex`, `rq5_e2.tex`, `rq5_e2_delta.tex`, `rq5_e3.tex`, `rq5_e3_rows.tex` | the upgrade-effect table and the LaTeX tables of the comparison (Table 5 part a is `rq5_e3`, part b is `rq5_e2_delta`) |

## Which Run the Files Come From

The files in `rq1/`, `rq2a/`, `rq3/`, `rq3_exhaustive/`, `timed/rq1/` and `timed/rq3/`, and the tables, figures and
summaries derived from them, come from one run of the final code on a Linux cluster with Python 3.11.9 (batch
20261231-mt2, commit fd8165e3). All decisions and counts are deterministic. The checker times and the B3 columns of
`rq1/rq1_pairs.csv` and `timed/rq1/timed_rq1_pairs.csv` depend on the machine and are those of the cluster nodes.
The rerun reproduced every value of `rq2a/` (61,187 sessions, 34,973 outcome events, 1,175,668 replays through 159
conformant upgrades with 0 violations), so only the provenance field `result_sources` of `rq2a_metrics.json` changed.
`rq4/` and `timed/rq4/` were not rerun and keep the times measured on the machine named in the README. The untimed
checker times in `rq4/` were read from the RQ1 file of the earlier run on that machine, which is under the git tag
`results-before-migration-time-fix`.

The session migration files have two columns that the earlier files did not have. `violations_spec_error` counts
the cuts with an admitted violation that have a violating continuation with a specification error, and
`violations_spec_error_only` counts those whose violating continuations all have one. Both are 0 for every strategy
on the upgrades that satisfy O1 to O4. With the verdict order described in the README, two upgrades changed their
class and none changed between accepted and rejected: `tau2_airline/INVASIVE_ADD_2` (relaxation before) and
`tau2_telecom/T_DEADLINE_ADD_FRESH_2` (incomparable before) are `refused`, because an outcome event can be disabled
while its call is admitted. The classes of the 412 untimed upgrades are 19 conformant, 198 conformant on sampled
values, 122 refused, 46 relaxation and 27 incomparable. The classes of the 156 timed upgrades are 14 conformant, 98
conformant on sampled values, 11 refused, 27 relaxation and 6 incomparable.

## Not Shipped

The stream transcripts of the live sessions, the generated MCP server scripts, process logs, and the intermediate
per-part files of the replay and migration experiments (`parts/`) are not shipped. The existing tools and the answer cache of the adjudication
judge are not shipped either. The conversation side files of the corpus (`experiments/corpus/text/*.turns.jsonl`) are
rebuilt by `experiments/corpus_build/build_corpus.py <source> --turns`. Every replay reads the same tool-result text
from the shipped results-only side files `experiments/corpus/text/*.results.jsonl.gz`. Absolute paths in the shipped
files are replaced by the placeholders `<ARTIFACT_ROOT>` (the repository root on the machine that ran the
experiments) and `<HOME>`.

## Timed

- Timed DCR specifications (deadlines and delays) and experiments: timed/SUMMARY.md (all headline numbers), timed/{rq1,rq3,rq4}/; tables tables/timed_rq1.tex, timed_rq3.tex, timed_rq4.tex.
- Benchmark: 156 timed pairs on the v1t specifications of 10 applications (112 preserving, 44 breaking), 0 engine/oracle disagreements (bench_summary.md, timed section).
- RQ1: checker precision/recall 1.000/1.000; B2 (N=200, replay with time) 0.273/0.341; B4 name-keyed 0.129/0.205.
- Session migration (upgrades satisfying O1-O4, 257,643 cuts): S2 violations admitted 0, deadlines dropped 0; S1 deadlines dropped 2,469; histories missing a deadline 15,785 (S2 refuses all, S0/S1/S3 migrate them silently).
- Overhead: timed check p50 372.08 ms vs untimed 103.77 ms; structural shortcut on 60/156 timed pairs.
