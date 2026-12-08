# RQ1 -- upgrade checking

**Benchmark complete** (bench/pairs/_summary.json present).

Pairs: 412 (labelled: 412); positive class = breaking (reject = detection).

## Overall

| method | n | tp | fp | fn | tn | precision | recall | f1 | accepted_but_breaking | rejected_but_preserving |
|---|---|---|---|---|---|---|---|---|---|---|
| ANCHOR | 412 | 195 | 0 | 0 | 217 | 1.000 | 1.000 | 1.000 | 0 | 0 |
| ANCHOR (G3 strict: sampled = reject) | 412 | 195 | 198 | 0 | 19 | 0.496 | 1.000 | 0.663 | 0 | 198 |
| B1 syntactic | 412 | 195 | 217 | 0 | 0 | 0.473 | 1.000 | 0.643 | 0 | 217 |
| B2 regr. N=10 | 412 | 33 | 31 | 162 | 186 | 0.516 | 0.169 | 0.255 | 162 | 31 |
| B2 regr. N=50 | 412 | 42 | 40 | 153 | 177 | 0.512 | 0.215 | 0.303 | 153 | 40 |
| B2 regr. N=200 | 412 | 57 | 64 | 138 | 153 | 0.471 | 0.292 | 0.361 | 138 | 64 |
| B3 fuzz x1 | 412 | 72 | 0 | 123 | 217 | 1.000 | 0.369 | 0.539 | 123 | 0 |
| B3 fuzz x10 | 412 | 72 | 0 | 123 | 217 | 1.000 | 0.369 | 0.539 | 123 | 0 |
| B4 Progent | 412 | 137 | 165 | 58 | 52 | 0.454 | 0.703 | 0.551 | 58 | 165 |

## Per operator (recall on breaking / rejected_but_preserving)

| operator | n | breaking | ANCHOR | ANCHOR_strict | B1 | B2_10 | B2_50 | B2_200 | B3_x1 | B3_x10 | B4 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ADD_SUBAGENT | 20 | 10 | 1.00 / 0 | 1.00 / 9 | 1.00 / 10 | 0.00 / 0 | 0.00 / 0 | 0.10 / 1 | 0.00 / 0 | 0.00 / 0 | 1.00 / 0 |
| ADD_TOOL_EFFECTFUL_MAPPED | 20 | 0 | n/a / 0 | n/a / 18 | n/a / 20 | n/a / 5 | n/a / 8 | n/a / 11 | n/a / 0 | n/a / 0 | n/a / 20 |
| ADD_TOOL_EFFECTFUL_UNMAPPED | 20 | 20 | 1.00 / 0 | 1.00 / 0 | 1.00 / 0 | 0.00 / 0 | 0.00 / 0 | 0.10 / 0 | 0.00 / 0 | 0.00 / 0 | 1.00 / 0 |
| ADD_TOOL_READONLY | 10 | 0 | n/a / 0 | n/a / 9 | n/a / 10 | n/a / 0 | n/a / 0 | n/a / 1 | n/a / 0 | n/a / 0 | n/a / 10 |
| BREAK_SUBPROCESS | 30 | 27 | 1.00 / 0 | 1.00 / 3 | 1.00 / 3 | 0.00 / 0 | 0.04 / 0 | 0.07 / 2 | 0.93 / 0 | 0.93 / 0 | 1.00 / 3 |
| CONSOLIDATE | 20 | 0 | n/a / 0 | n/a / 19 | n/a / 20 | n/a / 0 | n/a / 0 | n/a / 2 | n/a / 0 | n/a / 0 | n/a / 20 |
| CONSOLIDATE_DRIFT | 10 | 10 | 1.00 / 0 | 1.00 / 0 | 1.00 / 0 | 0.10 / 0 | 0.30 / 0 | 0.60 / 0 | 0.00 / 0 | 0.00 / 0 | 1.00 / 0 |
| DRIFT | 40 | 40 | 1.00 / 0 | 1.00 / 0 | 1.00 / 0 | 0.50 / 0 | 0.60 / 0 | 0.72 / 0 | 0.03 / 0 | 0.03 / 0 | 1.00 / 0 |
| INVASIVE_ADD | 30 | 20 | 1.00 / 0 | 1.00 / 9 | 1.00 / 10 | 0.00 / 0 | 0.00 / 0 | 0.05 / 2 | 0.90 / 0 | 0.90 / 0 | 1.00 / 10 |
| MCP_SWAP | 10 | 0 | n/a / 0 | n/a / 9 | n/a / 10 | n/a / 0 | n/a / 0 | n/a / 1 | n/a / 0 | n/a / 0 | n/a / 10 |
| MERGE | 9 | 0 | n/a / 0 | n/a / 9 | n/a / 9 | n/a / 6 | n/a / 6 | n/a / 8 | n/a / 0 | n/a / 0 | n/a / 9 |
| OUTCOME_RULE_DROPPED | 20 | 20 | 1.00 / 0 | 1.00 / 0 | 1.00 / 0 | 0.30 / 0 | 0.40 / 0 | 0.40 / 0 | 0.00 / 0 | 0.00 / 0 | 0.00 / 0 |
| OUTCOME_SPLIT | 20 | 10 | 1.00 / 0 | 1.00 / 9 | 1.00 / 10 | 0.40 / 0 | 0.40 / 0 | 0.40 / 1 | 0.00 / 0 | 0.00 / 0 | 1.00 / 10 |
| REAL | 3 | 0 | n/a / 0 | n/a / 3 | n/a / 3 | n/a / 0 | n/a / 0 | n/a / 0 | n/a / 0 | n/a / 0 | n/a / 3 |
| REFINE_SUBPROCESS | 20 | 0 | n/a / 0 | n/a / 18 | n/a / 20 | n/a / 1 | n/a / 2 | n/a / 3 | n/a / 0 | n/a / 0 | n/a / 20 |
| RELAX | 30 | 28 | 1.00 / 0 | 1.00 / 2 | 1.00 / 2 | 0.00 / 0 | 0.00 / 0 | 0.04 / 2 | 0.64 / 0 | 0.64 / 0 | 0.00 / 0 |
| RENAME | 20 | 0 | n/a / 0 | n/a / 18 | n/a / 20 | n/a / 0 | n/a / 0 | n/a / 2 | n/a / 0 | n/a / 0 | n/a / 20 |
| SPLIT | 20 | 0 | n/a / 0 | n/a / 18 | n/a / 20 | n/a / 1 | n/a / 3 | n/a / 4 | n/a / 0 | n/a / 0 | n/a / 20 |
| TIGHTEN | 30 | 0 | n/a / 0 | n/a / 27 | n/a / 30 | n/a / 18 | n/a / 21 | n/a / 23 | n/a / 0 | n/a / 0 | n/a / 0 |
| UNDO | 30 | 10 | 1.00 / 0 | 1.00 / 18 | 1.00 / 20 | 0.20 / 0 | 0.20 / 0 | 0.30 / 1 | 1.00 / 0 | 1.00 / 0 | 0.00 / 10 |

## ANCHOR cost

- mean time (default, fast path on): 291.62 ms; full product check: 338.45 ms; max 3259.90 ms
- product size: mean 6674.6, max 84736
- fast-path fraction (Thm 5 structural): 0.425
- fast vs full classification disagreements: none
- B2 trace sources (domain:source:N available): agentdojo_banking:corpus:200, agentdojo_slack:corpus:200, agentdojo_workspace:corpus:200, coding_agent:generated:200, release:generated:200, sopbench_bank:corpus:200, sopbench_hotel:corpus:200, tau2_airline:corpus:200, tau2_retail:corpus:200, tau2_telecom:corpus:200
- errors: none

## ANCHOR misclassifications vs truth.json

- none

## Unlabelled pairs (not in metrics)

- none
