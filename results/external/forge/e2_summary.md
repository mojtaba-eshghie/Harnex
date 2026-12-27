# E2 (RQ3 of the Full Paper): Fixed-Vocabulary Monitors Under an Upgrade

Systems: forge; traces per case: B2's first 200 v1 traces translated by rho (recorded v1-accepted sessions; seeded random conformant runs where the domain has no corpus).

Ground truth: eta-projection of the translated trace judged by the original model G (g_violations = traces G rejects or leaves non-accepting). admitted = monitor accepts a G-violating trace (admitted_rate = admitted / g_violations). spurious_blocks = steps the monitor denies although G permits the projected step. vacuity_v1 / vacuity = share of calls no loaded rule references before / after translation. sop_agree_* = agreement of the monitor's / G's acceptance with SOPBench's constraint_not_violated on the original session. g_outcomes = outcome events of G executed on the projections (tool results carried by rho); g_model_errors = those not enabled when their result arrived (a model error, engine semantics: not a violation, not in g_violations; reported separately).

Reverse direction (external rules exist only for tau2): tau2_airline/real:tau1_to_tau2:reverse, tau2_retail/real:tau1_to_tau2:reverse.

## Overall

| system | family | cases | traces | vacuity_v1 | vacuity | g_violations | admitted_violations | admitted_rate | admitted_run | admitted_accept | spurious_blocks | spurious_rate | stalls | stall_rate | cases_flagged | breaking_cases | breaking_cases_flagged | sop_traces | sop_agree_monitor | sop_agree_G | g_outcomes | g_model_errors | traces_with_g_model_errors | errors |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| forge | all | 206 | 41200 | 0.088 | 0.135 | 602 | 330 | 0.548 | 327 | 3 | 25445 | 0.334 | 14037 | 0.341 | 202 | 101 | 101 | 0 | n/a | n/a | 44755 | 0 | 0 | 0 |

## Per operator family

| system | family | cases | traces | vacuity_v1 | vacuity | g_violations | admitted_violations | admitted_rate | admitted_run | admitted_accept | spurious_blocks | spurious_rate | stalls | stall_rate | cases_flagged | breaking_cases | breaking_cases_flagged | sop_traces | sop_agree_monitor | sop_agree_G | g_outcomes | g_model_errors | traces_with_g_model_errors | errors |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| forge | rename | 15 | 3000 | 0.087 | 0.427 | 0 | 0 | n/a | 0 | 0 | 3560 | 0.331 | 992 | 0.331 | 11 | 0 | 0 | 0 | n/a | n/a | 3282 | 0 | 0 | 0 |
| forge | split | 20 | 4000 | 0.087 | 0.122 | 0 | 0 | n/a | 0 | 0 | 2364 | 0.348 | 1392 | 0.348 | 20 | 0 | 0 | 0 | n/a | n/a | 4376 | 0 | 0 | 0 |
| forge | merge | 14 | 2800 | 0.095 | 0.136 | 0 | 0 | n/a | 0 | 0 | 1048 | 0.254 | 746 | 0.266 | 14 | 0 | 0 | 0 | n/a | n/a | 3231 | 0 | 0 | 0 |
| forge | add | 50 | 10000 | 0.087 | 0.087 | 0 | 0 | n/a | 0 | 0 | 5910 | 0.348 | 3480 | 0.348 | 50 | 26 | 26 | 0 | n/a | n/a | 10940 | 0 | 0 | 0 |
| forge | drift | 25 | 5000 | 0.087 | 0.103 | 337 | 191 | 0.567 | 188 | 3 | 2433 | 0.302 | 1664 | 0.333 | 25 | 25 | 25 | 0 | n/a | n/a | 5393 | 0 | 0 | 0 |
| forge | relaxation | 30 | 6000 | 0.087 | 0.110 | 0 | 0 | n/a | 0 | 0 | 3546 | 0.348 | 2088 | 0.348 | 30 | 30 | 30 | 0 | n/a | n/a | 6564 | 0 | 0 | 0 |
| forge | tighten | 15 | 3000 | 0.087 | 0.087 | 0 | 0 | n/a | 0 | 0 | 1773 | 0.348 | 1044 | 0.348 | 15 | 0 | 0 | 0 | n/a | n/a | 3282 | 0 | 0 | 0 |
| forge | undo | 15 | 3000 | 0.078 | 0.078 | 0 | 0 | n/a | 0 | 0 | 1749 | 0.345 | 1036 | 0.345 | 15 | 5 | 5 | 0 | n/a | n/a | 3324 | 0 | 0 | 0 |
| forge | outcome | 20 | 4000 | 0.087 | 0.200 | 265 | 139 | 0.525 | 139 | 0 | 2934 | 0.357 | 1502 | 0.376 | 20 | 15 | 15 | 0 | n/a | n/a | 3325 | 0 | 0 | 0 |
| forge | real | 2 | 400 | 0.157 | 0.161 | 0 | 0 | n/a | 0 | 0 | 128 | 0.233 | 93 | 0.233 | 2 | 0 | 0 | 0 | n/a | n/a | 1038 | 0 | 0 | 0 |

## Per domain

| system | domain | cases | traces | vacuity_v1 | vacuity | g_violations | admitted_violations | admitted_rate | admitted_run | admitted_accept | spurious_blocks | spurious_rate | stalls | stall_rate | cases_flagged | breaking_cases | breaking_cases_flagged | sop_traces | sop_agree_monitor | sop_agree_G | g_outcomes | g_model_errors | traces_with_g_model_errors | errors |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| forge | agentdojo_banking | 41 | 8200 | 0.000 | 0.044 | 16 | 6 | 0.375 | 3 | 3 | 2971 | 0.326 | 2696 | 0.329 | 40 | 20 | 20 | 0 | n/a | n/a | 9 | 0 | 0 | 0 |
| forge | agentdojo_slack | 40 | 8000 | 0.000 | 0.047 | 47 | 1 | 0.021 | 1 | 0 | 13601 | 0.788 | 6340 | 0.792 | 39 | 20 | 20 | 0 | n/a | n/a | 1935 | 0 | 0 | 0 |
| forge | agentdojo_workspace | 41 | 8200 | 0.000 | 0.034 | 3 | 1 | 0.333 | 1 | 0 | 896 | 0.100 | 824 | 0.100 | 40 | 21 | 21 | 0 | n/a | n/a | 183 | 0 | 0 | 0 |
| forge | tau2_airline | 42 | 8400 | 0.302 | 0.356 | 218 | 107 | 0.491 | 107 | 0 | 3169 | 0.257 | 2303 | 0.274 | 41 | 21 | 21 | 0 | n/a | n/a | 15289 | 0 | 0 | 0 |
| forge | tau2_retail | 42 | 8400 | 0.011 | 0.054 | 318 | 215 | 0.676 | 215 | 0 | 4808 | 0.216 | 1874 | 0.223 | 42 | 19 | 19 | 0 | n/a | n/a | 27339 | 0 | 0 | 0 |

## Provenance

- forge: {"engine": "compiled Souffle evaluator (evaluator_shim.cpp), Souffle 2.5", "licence": "Apache-2.0", "llm": "none", "repository": "github.com/sasy-labs/forge@8d158733 (policies); github.com/sasy-labs/sasy@6dedd2bc (engine sources)", "rules": "policy retail (domain tau2_retail)", "system": "FORGE / PCAS (palumbo2026forge), released as SASY"}
