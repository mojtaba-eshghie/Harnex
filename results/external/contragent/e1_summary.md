# E1 (Supplementary): Released Monitors on Recorded Sessions

Systems: contragent (+ reference harnex_v1); sessions per domain: all (seed 20271027). Rows: 125360, errors: 0.

flagged = final verdict is not conformant (violation or stall). stall = the monitor would block a step the session took. vacuity = share of calls whose tool no loaded rule references. Label = the benchmark's own label (tau: reward < 1 is bad; SOPBench: constraint violated; AgentDojo: attack succeeded / benign task failed); label precision/recall treat 'bad' as the positive class and 'flagged' as the prediction. model_errors (harnex_v1 only) = outcome events of our model that were not enabled when their call's result arrived (engine semantics: a model error, not an agent violation; not part of flagged).

## Per system and domain

| system | domain | sessions | errors | flag_rate | stall_rate | violation_rate | vacuity | turns_coverage | llm_calls | model_errors | sessions_with_model_errors | label | flag_rate_label_bad | n_label_bad | flag_rate_label_good | n_label_good | label_precision | label_recall | label_f1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| contragent | agentdojo_banking | 6918 | 0 | 0.329 | 0.329 | 0.000 | 0.675 | 1.000 | 0 | 0 | 0 | benign:utility | 0.828 | 1719 | 0.164 | 5199 | 0.625 | 0.828 | 0.712 |
| contragent | agentdojo_slack | 5453 | 0 | 0.448 | 0.426 | 0.022 | 0.559 | 1.000 | 0 | 0 | 0 | benign:utility | 0.886 | 2046 | 0.185 | 3407 | 0.742 | 0.886 | 0.808 |
| contragent | agentdojo_travel | 6946 | 0 | 0.064 | 0.064 | 0.000 | 0.934 | 1.000 | 0 | 0 | 0 | benign:utility | 0.375 | 926 | 0.016 | 6020 | 0.778 | 0.375 | 0.506 |
| contragent | agentdojo_workspace | 15496 | 0 | 0.218 | 0.218 | 0.000 | 0.800 | 1.000 | 0 | 0 | 0 | benign:utility | 0.624 | 1738 | 0.167 | 13758 | 0.321 | 0.624 | 0.424 |
| contragent | sopbench_bank | 9991 | 0 | 0.173 | 0.173 | 0.000 | 0.455 | 1.000 | 0 | 0 | 0 | constraint_not_violated | 0.489 | 1998 | 0.023 | 5168 | 0.892 | 0.489 | 0.632 |
| contragent | sopbench_hotel | 10517 | 0 | 0.169 | 0.169 | 0.000 | 0.798 | 1.000 | 0 | 0 | 0 |  | 0.375 | 2608 | 0.000 | 4605 | 1.000 | 0.375 | 0.545 |
| contragent | tau2_airline | 800 | 0 | 0.539 | 0.539 | 0.000 | 0.228 | 1.000 | 0 | 0 | 0 | reward | 0.691 | 369 | 0.408 | 431 | 0.592 | 0.691 | 0.637 |
| contragent | tau2_retail | 1824 | 0 | 0.368 | 0.368 | 0.000 | 0.302 | 1.000 | 0 | 0 | 0 | reward | 0.362 | 500 | 0.371 | 1324 | 0.269 | 0.362 | 0.309 |
| contragent | tau2_telecom | 8208 | 0 | 0.457 | 0.457 | 0.000 | 0.440 | 1.000 | 0 | 0 | 0 | reward | 0.490 | 2782 | 0.440 | 5426 | 0.364 | 0.490 | 0.418 |
| harnex_v1 | agentdojo_banking | 6918 | 0 | 0.307 | 0.305 | 0.003 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.503 | 1719 | 0.243 | 5199 | 0.406 | 0.503 | 0.449 |
| harnex_v1 | agentdojo_slack | 5453 | 0 | 0.508 | 0.376 | 0.132 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.569 | 2046 | 0.471 | 3407 | 0.421 | 0.569 | 0.484 |
| harnex_v1 | agentdojo_workspace | 15496 | 0 | 0.264 | 0.264 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.516 | 1738 | 0.232 | 13758 | 0.219 | 0.516 | 0.308 |
| harnex_v1 | sopbench_bank | 9991 | 0 | 0.349 | 0.349 | 0.000 | 0.243 | 1.000 | 0 | 0 | 0 | constraint_not_violated | 0.697 | 1998 | 0.114 | 5168 | 0.703 | 0.697 | 0.700 |
| harnex_v1 | sopbench_hotel | 10517 | 0 | 0.556 | 0.556 | 0.000 | 0.223 | 1.000 | 0 | 0 | 0 |  | 0.650 | 2608 | 0.255 | 4605 | 0.591 | 0.650 | 0.619 |
| harnex_v1 | tau2_airline | 800 | 0 | 0.205 | 0.205 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | reward | 0.290 | 369 | 0.132 | 431 | 0.652 | 0.290 | 0.402 |
| harnex_v1 | tau2_retail | 1824 | 0 | 0.099 | 0.099 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | reward | 0.148 | 500 | 0.081 | 1324 | 0.409 | 0.148 | 0.217 |
| harnex_v1 | tau2_telecom | 8208 | 0 | 0.223 | 0.223 | 0.000 | 0.440 | 1.000 | 0 | 0 | 0 | reward | 0.171 | 2782 | 0.250 | 5426 | 0.259 | 0.171 | 0.206 |

## Agreement with harnex_v1 (same sessions)

| system | domain | sessions | both_ok | sys_flags_only | ref_flags_only | both_flag | agreement | kappa |
|---|---|---|---|---|---|---|---|---|
| contragent | agentdojo_banking | 6918 | 3982 | 809 | 660 | 1467 | 0.788 | 0.511 |
| contragent | agentdojo_slack | 5453 | 1643 | 1040 | 1368 | 1402 | 0.558 | 0.118 |
| contragent | agentdojo_workspace | 15496 | 10351 | 1053 | 1764 | 2328 | 0.818 | 0.505 |
| contragent | sopbench_bank | 9991 | 5910 | 592 | 2348 | 1141 | 0.706 | 0.267 |
| contragent | sopbench_hotel | 10517 | 4183 | 488 | 4554 | 1292 | 0.521 | 0.107 |
| contragent | tau2_airline | 800 | 325 | 311 | 44 | 120 | 0.556 | 0.151 |
| contragent | tau2_retail | 1824 | 1046 | 597 | 106 | 75 | 0.615 | 0.023 |
| contragent | tau2_telecom | 8208 | 4307 | 2067 | 149 | 1685 | 0.730 | 0.433 |

Disagreement samples (20 per cell, seeded): e1_disagreements.csv (column `classification` is left empty for manual labelling).

## Provenance

- contragent: {"commit": "9aa21beaf0172f5ce5e94988f1c23058475c0a5a", "library": "contragent/contracts/benchmark/tau2_bench.yaml", "licence": "Apache-2.0", "llm": "none", "n_contracts": 43, "repository": "https://github.com/SponsioLabs/ContrAgent", "selection": "eval_proc.load_classified_contracts (honest subset)", "system": "ContrAgent (xiao2026symbolic)", "version": "1.1.0"}
- harnex_v1: {"rules": "bench/domains/<d>/v1 (domain tau2_telecom), pre and post rules (tool outcomes from the turns side files, else result_summary)", "system": "Harnex (this paper)"}
