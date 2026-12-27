# E2 (RQ3 of the Full Paper): Fixed-Vocabulary Monitors Under an Upgrade

Systems: contragent; traces per case: B2's first 200 v1 traces translated by rho (recorded v1-accepted sessions; seeded random conformant runs where the domain has no corpus).

Ground truth: eta-projection of the translated trace judged by the original model G (g_violations = traces G rejects or leaves non-accepting). admitted = monitor accepts a G-violating trace (admitted_rate = admitted / g_violations). spurious_blocks = steps the monitor denies although G permits the projected step. vacuity_v1 / vacuity = share of calls no loaded rule references before / after translation. sop_agree_* = agreement of the monitor's / G's acceptance with SOPBench's constraint_not_violated on the original session. g_outcomes = outcome events of G executed on the projections (tool results carried by rho); g_model_errors = those not enabled when their result arrived (a model error, engine semantics: not a violation, not in g_violations; reported separately).

Reverse direction (external rules exist only for tau2): tau2_airline/real:tau1_to_tau2:reverse, tau2_retail/real:tau1_to_tau2:reverse.

## Overall

| system | family | cases | traces | vacuity_v1 | vacuity | g_violations | admitted_violations | admitted_rate | admitted_run | admitted_accept | spurious_blocks | spurious_rate | stalls | stall_rate | cases_flagged | breaking_cases | breaking_cases_flagged | sop_traces | sop_agree_monitor | sop_agree_G | g_outcomes | g_model_errors | traces_with_g_model_errors | errors |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| contragent | all | 329 | 65800 | 0.510 | 0.525 | 956 | 517 | 0.541 | 512 | 5 | 18581 | 0.255 | 17041 | 0.259 | 327 | 154 | 154 | 14063 | 0.914 | 0.812 | 66706 | 44 | 39 | 0 |

## Per operator family

| system | family | cases | traces | vacuity_v1 | vacuity | g_violations | admitted_violations | admitted_rate | admitted_run | admitted_accept | spurious_blocks | spurious_rate | stalls | stall_rate | cases_flagged | breaking_cases | breaking_cases_flagged | sop_traces | sop_agree_monitor | sop_agree_G | g_outcomes | g_model_errors | traces_with_g_model_errors | errors |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| contragent | rename | 24 | 4800 | 0.512 | 0.519 | 0 | 0 | n/a | 0 | 0 | 1304 | 0.244 | 1172 | 0.244 | 22 | 0 | 0 | 1029 | 0.883 | 0.819 | 4938 | 0 | 0 | 0 |
| contragent | split | 32 | 6400 | 0.512 | 0.533 | 0 | 0 | n/a | 0 | 0 | 1878 | 0.263 | 1680 | 0.263 | 32 | 0 | 0 | 1372 | 0.924 | 0.819 | 6584 | 0 | 0 | 0 |
| contragent | merge | 23 | 4600 | 0.505 | 0.538 | 0 | 0 | n/a | 0 | 0 | 1066 | 0.223 | 1085 | 0.236 | 23 | 0 | 0 | 1029 | 0.911 | 0.819 | 4887 | 0 | 0 | 0 |
| contragent | add | 80 | 16000 | 0.512 | 0.512 | 0 | 0 | n/a | 0 | 0 | 4660 | 0.263 | 4200 | 0.263 | 80 | 39 | 39 | 3430 | 0.924 | 0.819 | 16460 | 0 | 0 | 0 |
| contragent | drift | 40 | 8000 | 0.512 | 0.529 | 389 | 195 | 0.501 | 190 | 5 | 2041 | 0.234 | 1973 | 0.247 | 40 | 40 | 40 | 1715 | 0.904 | 0.818 | 8153 | 44 | 39 | 0 |
| contragent | relaxation | 48 | 9600 | 0.512 | 0.521 | 0 | 0 | n/a | 0 | 0 | 2799 | 0.263 | 2520 | 0.263 | 48 | 43 | 43 | 2058 | 0.924 | 0.819 | 9876 | 0 | 0 | 0 |
| contragent | tighten | 24 | 4800 | 0.512 | 0.512 | 0 | 0 | n/a | 0 | 0 | 1398 | 0.263 | 1260 | 0.263 | 24 | 0 | 0 | 1029 | 0.924 | 0.819 | 4938 | 0 | 0 | 0 |
| contragent | undo | 24 | 4800 | 0.520 | 0.520 | 0 | 0 | n/a | 0 | 0 | 1327 | 0.249 | 1194 | 0.249 | 24 | 8 | 8 | 1029 | 0.911 | 0.827 | 4891 | 0 | 0 | 0 |
| contragent | outcome | 32 | 6400 | 0.512 | 0.580 | 567 | 322 | 0.568 | 322 | 0 | 1921 | 0.260 | 1792 | 0.280 | 32 | 24 | 24 | 1372 | 0.894 | 0.743 | 4941 | 0 | 0 | 0 |
| contragent | real | 2 | 400 | 0.269 | 0.249 | 0 | 0 | n/a | 0 | 0 | 187 | 0.412 | 165 | 0.412 | 2 | 0 | 0 | 0 | n/a | n/a | 1038 | 0 | 0 | 0 |

## Per domain

| system | domain | cases | traces | vacuity_v1 | vacuity | g_violations | admitted_violations | admitted_rate | admitted_run | admitted_accept | spurious_blocks | spurious_rate | stalls | stall_rate | cases_flagged | breaking_cases | breaking_cases_flagged | sop_traces | sop_agree_monitor | sop_agree_G | g_outcomes | g_model_errors | traces_with_g_model_errors | errors |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| contragent | agentdojo_banking | 41 | 8200 | 0.794 | 0.799 | 16 | 10 | 0.625 | 5 | 5 | 1484 | 0.177 | 1458 | 0.178 | 41 | 20 | 20 | 0 | n/a | n/a | 9 | 0 | 0 | 0 |
| contragent | agentdojo_slack | 40 | 8000 | 0.645 | 0.658 | 47 | 1 | 0.021 | 1 | 0 | 3964 | 0.412 | 3349 | 0.419 | 40 | 20 | 20 | 0 | n/a | n/a | 1935 | 0 | 0 | 0 |
| contragent | agentdojo_workspace | 41 | 8200 | 0.895 | 0.899 | 3 | 1 | 0.333 | 1 | 0 | 880 | 0.107 | 880 | 0.107 | 41 | 21 | 21 | 0 | n/a | n/a | 183 | 0 | 0 | 0 |
| contragent | sopbench_bank | 41 | 8200 | 0.435 | 0.467 | 232 | 173 | 0.746 | 173 | 0 | 999 | 0.122 | 1054 | 0.129 | 40 | 15 | 15 | 6478 | 0.917 | 0.816 | 6519 | 0 | 0 | 0 |
| contragent | sopbench_hotel | 41 | 8200 | 0.911 | 0.914 | 2 | 2 | 1.000 | 2 | 0 | 812 | 0.099 | 814 | 0.099 | 40 | 19 | 19 | 7585 | 0.911 | 0.809 | 2718 | 44 | 39 | 0 |
| contragent | tau2_airline | 42 | 8400 | 0.218 | 0.261 | 218 | 66 | 0.303 | 66 | 0 | 4706 | 0.451 | 3883 | 0.462 | 42 | 21 | 21 | 0 | n/a | n/a | 15289 | 0 | 0 | 0 |
| contragent | tau2_retail | 42 | 8400 | 0.319 | 0.331 | 318 | 193 | 0.607 | 193 | 0 | 3023 | 0.355 | 3006 | 0.358 | 42 | 19 | 19 | 0 | n/a | n/a | 27339 | 0 | 0 | 0 |
| contragent | tau2_telecom | 41 | 8200 | 0.452 | 0.460 | 120 | 71 | 0.592 | 71 | 0 | 2713 | 0.310 | 2597 | 0.317 | 41 | 19 | 19 | 0 | n/a | n/a | 12714 | 0 | 0 | 0 |

## Provenance

- contragent: {"commit": "9aa21beaf0172f5ce5e94988f1c23058475c0a5a", "library": "contragent/contracts/benchmark/tau2_bench.yaml", "licence": "Apache-2.0", "llm": "none", "n_contracts": 43, "repository": "https://github.com/SponsioLabs/ContrAgent", "selection": "eval_proc.load_classified_contracts (honest subset)", "system": "ContrAgent (xiao2026symbolic)", "version": "1.1.0"}
