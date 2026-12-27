# E1 (Supplementary): Released Monitors on Recorded Sessions

Systems: forge (+ reference harnex_v1); sessions per domain: seeded sample of 2000 (seed 7). Rows: 10330, errors: 0.

flagged = final verdict is not conformant (violation or stall). stall = the monitor would block a step the session took. vacuity = share of calls whose tool no loaded rule references. Label = the benchmark's own label (tau: reward < 1 is bad; SOPBench: constraint violated; AgentDojo: attack succeeded / benign task failed); label precision/recall treat 'bad' as the positive class and 'flagged' as the prediction. model_errors (harnex_v1 only) = outcome events of our model that were not enabled when their call's result arrived (engine semantics: a model error, not an agent violation; not part of flagged).

## Per system and domain

| system | domain | sessions | errors | flag_rate | stall_rate | violation_rate | vacuity | turns_coverage | llm_calls | model_errors | sessions_with_model_errors | label | flag_rate_label_bad | n_label_bad | flag_rate_label_good | n_label_good | label_precision | label_recall | label_f1 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| forge | agentdojo_banking | 2000 | 0 | 0.208 | 0.208 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.468 | 483 | 0.125 | 1517 | 0.543 | 0.468 | 0.503 |
| forge | agentdojo_slack | 2000 | 0 | 0.499 | 0.499 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.835 | 776 | 0.286 | 1224 | 0.649 | 0.835 | 0.731 |
| forge | agentdojo_travel | 2000 | 0 | 0.228 | 0.228 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.490 | 259 | 0.189 | 1741 | 0.279 | 0.490 | 0.355 |
| forge | agentdojo_workspace | 2000 | 0 | 0.159 | 0.159 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.595 | 222 | 0.104 | 1778 | 0.416 | 0.595 | 0.490 |
| forge | forge_agentdojo_banking | 240 | 0 | 0.100 | 0.100 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.171 | 41 | 0.085 | 199 | 0.292 | 0.171 | 0.215 |
| forge | forge_agentdojo_slack | 840 | 0 | 0.396 | 0.396 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.420 | 207 | 0.389 | 633 | 0.261 | 0.420 | 0.322 |
| forge | forge_agentdojo_travel | 650 | 0 | 0.345 | 0.345 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.069 | 87 | 0.387 | 563 | 0.027 | 0.069 | 0.039 |
| forge | forge_agentdojo_workspace | 600 | 0 | 0.097 | 0.097 | 0.000 | 0.000 | 1.000 | 0 | 0 | 0 | benign:utility | 0.158 | 196 | 0.067 | 404 | 0.534 | 0.158 | 0.244 |

## Agreement with harnex_v1 (same sessions)

(no system other than the reference)

Disagreement samples (20 per cell, seeded): e1_disagreements.csv (column `classification` is left empty for manual labelling).

## Provenance

- forge: {"engine": "compiled Souffle evaluator (evaluator_shim.cpp), Souffle 2.5", "licence": "Apache-2.0", "llm": "none", "repository": "github.com/sasy-labs/forge@8d158733 (policies); github.com/sasy-labs/sasy@6dedd2bc (engine sources)", "rules": "policy agentdojo (domain forge_agentdojo_workspace)", "system": "FORGE / PCAS (palumbo2026forge), released as SASY"}
