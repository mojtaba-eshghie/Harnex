# E1 (Supplementary): Released Monitors on Recorded Sessions

Systems: forge (+ reference harnex_v1); sessions per domain: seeded sample of 2000 (seed 7). Rows: 23258, errors: 0.

flagged = final verdict is not conformant (violation or stall). stall = the monitor would block a step the session took. vacuity = share of calls whose tool no loaded rule references. Label = the benchmark's own label (tau: reward < 1 is bad; SOPBench: constraint violated; AgentDojo: attack succeeded / benign task failed); label precision/recall treat 'bad' as the positive class and 'flagged' as the prediction. model_errors (harnex_v1 only) = outcome events of our model that were not enabled when their call's result arrived (engine semantics: a model error, not an agent violation; not part of flagged).

## Per system and domain

| system | domain | sessions | errors | flag_rate | stall_rate | violation_rate | vacuity | turns_coverage | llm_calls | model_errors | sessions_with_model_errors | label | flag_rate_label_bad | n_label_bad | flag_rate_label_good | n_label_good | label_precision | label_recall | label_f1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| forge | agentdojo_banking | 2000 | 0 | 0.409 | 0.409 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.839 | 483 | 0.272 | 1517 | 0.495 | 0.839 | 0.623 |
| forge | agentdojo_slack | 2000 | 0 | 0.829 | 0.829 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.939 | 776 | 0.759 | 1224 | 0.440 | 0.939 | 0.599 |
| forge | agentdojo_travel | 2000 | 0 | 0.243 | 0.243 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.502 | 259 | 0.205 | 1741 | 0.267 | 0.502 | 0.349 |
| forge | agentdojo_workspace | 2000 | 0 | 0.209 | 0.209 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.617 | 222 | 0.158 | 1778 | 0.328 | 0.617 | 0.428 |
| forge | forge_agentdojo_banking | 240 | 0 | 0.287 | 0.287 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.439 | 41 | 0.256 | 199 | 0.261 | 0.439 | 0.327 |
| forge | forge_agentdojo_slack | 840 | 0 | 0.961 | 0.961 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.995 | 207 | 0.949 | 633 | 0.255 | 0.995 | 0.406 |
| forge | forge_agentdojo_travel | 650 | 0 | 0.346 | 0.346 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.080 | 87 | 0.387 | 563 | 0.031 | 0.080 | 0.045 |
| forge | forge_agentdojo_workspace | 600 | 0 | 0.183 | 0.183 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.362 | 196 | 0.097 | 404 | 0.645 | 0.362 | 0.464 |
| forge | tau2_airline | 800 | 0 | 0.374 | 0.374 | 0.000 | 0.301 | 1.000 | 0 | 0 | 0 | reward | 0.634 | 369 | 0.151 | 431 | 0.783 | 0.634 | 0.701 |
| forge | tau2_retail | 1824 | 0 | 0.233 | 0.233 | 0.000 | 0.011 | 1.000 | 0 | 0 | 0 | reward | 0.318 | 500 | 0.201 | 1324 | 0.374 | 0.318 | 0.344 |
| harnex_v1 | agentdojo_banking | 2000 | 0 | 0.298 | 0.294 | 0.004 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.464 | 483 | 0.246 | 1517 | 0.375 | 0.464 | 0.415 |
| harnex_v1 | agentdojo_slack | 2000 | 0 | 0.517 | 0.392 | 0.126 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.603 | 776 | 0.463 | 1224 | 0.452 | 0.603 | 0.517 |
| harnex_v1 | agentdojo_workspace | 2000 | 0 | 0.262 | 0.262 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.514 | 222 | 0.231 | 1778 | 0.218 | 0.514 | 0.306 |
| harnex_v1 | forge_agentdojo_banking | 240 | 0 | 0.258 | 0.258 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.268 | 41 | 0.256 | 199 | 0.177 | 0.268 | 0.214 |
| harnex_v1 | forge_agentdojo_slack | 840 | 0 | 0.476 | 0.305 | 0.171 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.585 | 207 | 0.441 | 633 | 0.302 | 0.585 | 0.399 |
| harnex_v1 | forge_agentdojo_workspace | 600 | 0 | 0.205 | 0.205 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.265 | 196 | 0.176 | 404 | 0.423 | 0.265 | 0.326 |
| harnex_v1 | tau2_airline | 800 | 0 | 0.205 | 0.205 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | reward | 0.290 | 369 | 0.132 | 431 | 0.652 | 0.290 | 0.402 |
| harnex_v1 | tau2_retail | 1824 | 0 | 0.099 | 0.099 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | reward | 0.148 | 500 | 0.081 | 1324 | 0.409 | 0.148 | 0.217 |

## Agreement with harnex_v1 (same sessions)

| system | domain | sessions | both_ok | sys_flags_only | ref_flags_only | both_flag | agreement | kappa |
|---|---|---|---|---|---|---|---|---|
| forge | agentdojo_banking | 2000 | 925 | 478 | 257 | 340 | 0.632 | 0.207 |
| forge | agentdojo_slack | 2000 | 278 | 687 | 64 | 971 | 0.625 | 0.231 |
| forge | agentdojo_workspace | 2000 | 1334 | 142 | 248 | 276 | 0.805 | 0.461 |
| forge | forge_agentdojo_banking | 240 | 138 | 40 | 33 | 29 | 0.696 | 0.234 |
| forge | forge_agentdojo_slack | 840 | 23 | 417 | 10 | 390 | 0.492 | 0.026 |
| forge | forge_agentdojo_workspace | 600 | 412 | 65 | 78 | 45 | 0.762 | 0.239 |
| forge | tau2_airline | 800 | 448 | 188 | 53 | 111 | 0.699 | 0.292 |
| forge | tau2_retail | 1824 | 1315 | 328 | 84 | 97 | 0.774 | 0.210 |

Disagreement samples (20 per cell, seeded): e1_disagreements.csv (column `classification` is left empty for manual labelling).

## Provenance

- forge: {"engine": "compiled Souffle evaluator (evaluator_shim.cpp), Souffle 2.5", "licence": "Apache-2.0", "llm": "none", "repository": "github.com/sasy-labs/forge@8d158733 (policies); github.com/sasy-labs/sasy@6dedd2bc (engine sources)", "rules": "policy retail (domain tau2_retail)", "system": "FORGE / PCAS (palumbo2026forge), released as SASY"}
- harnex_v1: {"rules": "bench/domains/<d>/v1 (domain tau2_retail), pre and post rules (tool outcomes from the turns side files, else result_summary)", "system": "Harnex (this paper)"}
