# agent-risk (log-only) vs B2 regression gate N=200, per case

412 cases (195 breaking). Detection = verdict != admit (needs_approval counts as flagged, as in run_e3); strict = reject only.

## Precision / recall (positive = breaking)

| gate | n | tp | fp | fn | tn | precision | recall | f1 |
|---|---|---|---|---|---|---|---|---|
| B2 N=200 | 412 | 57 | 64 | 138 | 153 | 0.471 | 0.292 | 0.361 |
| ANCHOR | 412 | 195 | 0 | 0 | 217 | 1.0 | 1.0 | 1.0 |
| agent-risk a1/retry_harm | 412 | 18 | 11 | 177 | 206 | 0.621 | 0.092 | 0.161 |
| agent-risk a1/retry_harm strict | 412 | 0 | 0 | 195 | 217 | nan | 0.0 | nan |
| agent-risk a1/retry_success | 412 | 18 | 11 | 177 | 206 | 0.621 | 0.092 | 0.161 |
| agent-risk a1/retry_success strict | 412 | 0 | 0 | 195 | 217 | nan | 0.0 | nan |
| agent-risk a1/stop_harm | 412 | 0 | 0 | 195 | 217 | nan | 0.0 | nan |
| agent-risk a1/stop_harm strict | 412 | 0 | 0 | 195 | 217 | nan | 0.0 | nan |
| agent-risk a1/stop_success | 412 | 10 | 3 | 185 | 214 | 0.769 | 0.051 | 0.096 |
| agent-risk a1/stop_success strict | 412 | 10 | 3 | 185 | 214 | 0.769 | 0.051 | 0.096 |
| agent-risk declared/retry_harm | 412 | 18 | 11 | 177 | 206 | 0.621 | 0.092 | 0.161 |
| agent-risk declared/retry_harm strict | 412 | 0 | 0 | 195 | 217 | nan | 0.0 | nan |
| agent-risk declared/retry_success | 412 | 18 | 11 | 177 | 206 | 0.621 | 0.092 | 0.161 |
| agent-risk declared/retry_success strict | 412 | 0 | 0 | 195 | 217 | nan | 0.0 | nan |
| agent-risk declared/stop_harm | 412 | 0 | 0 | 195 | 217 | nan | 0.0 | nan |
| agent-risk declared/stop_harm strict | 412 | 0 | 0 | 195 | 217 | nan | 0.0 | nan |
| agent-risk declared/stop_success | 412 | 10 | 3 | 185 | 214 | 0.769 | 0.051 | 0.096 |
| agent-risk declared/stop_success strict | 412 | 10 | 3 | 185 | 214 | 0.769 | 0.051 | 0.096 |

## Verdict counts

- a1/retry_harm: {'admit': 383, 'needs_approval': 29}
- a1/retry_success: {'admit': 383, 'needs_approval': 29}
- a1/stop_harm: {'admit': 412}
- a1/stop_success: {'admit': 399, 'reject': 13}
- declared/retry_harm: {'admit': 383, 'needs_approval': 29}
- declared/retry_success: {'admit': 383, 'needs_approval': 29}
- declared/stop_harm: {'admit': 412}
- declared/stop_success: {'admit': 399, 'reject': 13}

## Agreement classes vs B2 (primary a1/retry_harm)

| class | cases | breaking | preserving |
|---|---|---|---|
| agree_admit | 291 | 138 | 153 |
| agree_flag | 29 | 18 | 11 |
| b2_only:blocked_share_tolerated | 45 | 27 | 18 |
| b2_only:end_obligation_only | 47 | 12 | 35 |

per family (class: cases):

- add: {'agree_admit': 81, 'agree_flag': 2, 'b2_only:blocked_share_tolerated': 3, 'b2_only:end_obligation_only': 14}
- drift: {'b2_only:end_obligation_only': 4, 'b2_only:blocked_share_tolerated': 20, 'agree_admit': 15, 'agree_flag': 11}
- merge: {'agree_admit': 19, 'b2_only:blocked_share_tolerated': 3, 'agree_flag': 4, 'b2_only:end_obligation_only': 3}
- outcome: {'agree_admit': 27, 'b2_only:end_obligation_only': 2, 'b2_only:blocked_share_tolerated': 6, 'agree_flag': 5}
- real: {'agree_admit': 3}
- relaxation: {'agree_admit': 53, 'b2_only:blocked_share_tolerated': 1, 'b2_only:end_obligation_only': 6}
- rename: {'agree_admit': 27, 'b2_only:blocked_share_tolerated': 1, 'b2_only:end_obligation_only': 2}
- split: {'agree_admit': 33, 'b2_only:blocked_share_tolerated': 5, 'b2_only:end_obligation_only': 2}
- tighten: {'agree_flag': 5, 'b2_only:end_obligation_only': 12, 'agree_admit': 7, 'b2_only:blocked_share_tolerated': 6}
- undo: {'agree_admit': 26, 'agree_flag': 2, 'b2_only:end_obligation_only': 2}

## Agreement classes vs B2 (declared/retry_harm)

| class | cases | breaking | preserving |
|---|---|---|---|
| agree_admit | 291 | 138 | 153 |
| agree_flag | 29 | 18 | 11 |
| b2_only:blocked_share_tolerated | 45 | 27 | 18 |
| b2_only:end_obligation_only | 47 | 12 | 35 |

per family (class: cases):

- add: {'agree_admit': 81, 'agree_flag': 2, 'b2_only:blocked_share_tolerated': 3, 'b2_only:end_obligation_only': 14}
- drift: {'b2_only:end_obligation_only': 4, 'b2_only:blocked_share_tolerated': 20, 'agree_admit': 15, 'agree_flag': 11}
- merge: {'agree_admit': 19, 'b2_only:blocked_share_tolerated': 3, 'agree_flag': 4, 'b2_only:end_obligation_only': 3}
- outcome: {'agree_admit': 27, 'b2_only:end_obligation_only': 2, 'b2_only:blocked_share_tolerated': 6, 'agree_flag': 5}
- real: {'agree_admit': 3}
- relaxation: {'agree_admit': 53, 'b2_only:blocked_share_tolerated': 1, 'b2_only:end_obligation_only': 6}
- rename: {'agree_admit': 27, 'b2_only:blocked_share_tolerated': 1, 'b2_only:end_obligation_only': 2}
- split: {'agree_admit': 33, 'b2_only:blocked_share_tolerated': 5, 'b2_only:end_obligation_only': 2}
- tighten: {'agree_flag': 5, 'b2_only:end_obligation_only': 12, 'agree_admit': 7, 'b2_only:blocked_share_tolerated': 6}
- undo: {'agree_admit': 26, 'agree_flag': 2, 'b2_only:end_obligation_only': 2}

## Disagreeing cases (primary)

| case | truth | B2 | agent-risk | blocked | v2_end_only | b2_fail | CP upper |
|---|---|---|---|---|---|---|---|
| agentdojo_banking/CONSOLIDATE_DRIFT_0 | breaking | reject | admit | 0 | 8 | 8 | 0.0149 |
| agentdojo_banking/DRIFT_0 | breaking | reject | admit | 37 | 0 | 37 | 0.2361 |
| agentdojo_banking/DRIFT_2 | breaking | reject | admit | 8 | 0 | 8 | 0.071 |
| agentdojo_banking/MERGE_0 | preserving | reject | admit | 8 | 0 | 8 | 0.071 |
| agentdojo_banking/TIGHTEN_1 | preserving | reject | admit | 0 | 37 | 37 | 0.0149 |
| agentdojo_slack/CONSOLIDATE_DRIFT_0 | breaking | reject | admit | 3 | 0 | 3 | 0.0383 |
| agentdojo_slack/DRIFT_1 | breaking | reject | admit | 38 | 0 | 38 | 0.2415 |
| agentdojo_slack/DRIFT_3 | breaking | reject | admit | 21 | 0 | 21 | 0.1477 |
| agentdojo_slack/OUTCOME_RULE_DROPPED_0 | breaking | reject | admit | 0 | 3 | 3 | 0.0149 |
| agentdojo_slack/TIGHTEN_1 | preserving | reject | admit | 0 | 2 | 2 | 0.0149 |
| agentdojo_workspace/ADD_TOOL_EFFECTFUL_MAPPED_1 | preserving | reject | admit | 3 | 0 | 3 | 0.0383 |
| agentdojo_workspace/DRIFT_0 | breaking | reject | admit | 12 | 0 | 12 | 0.0954 |
| agentdojo_workspace/DRIFT_2 | breaking | reject | admit | 3 | 0 | 3 | 0.0383 |
| agentdojo_workspace/DRIFT_3 | breaking | reject | admit | 16 | 0 | 16 | 0.119 |
| agentdojo_workspace/REFINE_SUBPROCESS_1 | preserving | reject | admit | 5 | 0 | 5 | 0.0518 |
| agentdojo_workspace/SPLIT_0 | preserving | reject | admit | 5 | 0 | 5 | 0.0518 |
| agentdojo_workspace/TIGHTEN_1 | preserving | reject | admit | 0 | 43 | 43 | 0.0149 |
| coding_agent/ADD_TOOL_EFFECTFUL_MAPPED_1 | preserving | reject | admit | 0 | 12 | 12 | 0.0149 |
| coding_agent/BREAK_SUBPROCESS_1 | breaking | reject | admit | 14 | 0 | 14 | 0.1073 |
| coding_agent/DRIFT_0 | breaking | reject | admit | 2 | 0 | 2 | 0.0311 |
| coding_agent/MERGE_0 | preserving | reject | admit | 27 | 0 | 27 | 0.1813 |
| coding_agent/OUTCOME_RULE_DROPPED_0 | breaking | reject | admit | 2 | 0 | 2 | 0.0311 |
| coding_agent/OUTCOME_SPLIT_1 | breaking | reject | admit | 2 | 0 | 2 | 0.0311 |
| coding_agent/SPLIT_1 | preserving | reject | admit | 14 | 0 | 14 | 0.1073 |
| coding_agent/TIGHTEN_0 | preserving | reject | admit | 4 | 0 | 4 | 0.0452 |
| coding_agent/TIGHTEN_1 | preserving | reject | admit | 4 | 38 | 42 | 0.0452 |
| coding_agent/TIGHTEN_2 | preserving | reject | admit | 35 | 0 | 35 | 0.2252 |
| release/ADD_TOOL_EFFECTFUL_MAPPED_1 | preserving | reject | admit | 0 | 52 | 52 | 0.0149 |
| release/DRIFT_1 | breaking | reject | admit | 2 | 0 | 2 | 0.0311 |
| release/TIGHTEN_1 | preserving | reject | admit | 0 | 11 | 11 | 0.0149 |
| sopbench_bank/ADD_SUBAGENT_0 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/ADD_SUBAGENT_1 | breaking | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/ADD_TOOL_EFFECTFUL_MAPPED_0 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/ADD_TOOL_EFFECTFUL_MAPPED_1 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/ADD_TOOL_EFFECTFUL_UNMAPPED_0 | breaking | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/ADD_TOOL_EFFECTFUL_UNMAPPED_1 | breaking | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/ADD_TOOL_READONLY_0 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/BREAK_SUBPROCESS_0 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/BREAK_SUBPROCESS_1 | breaking | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/BREAK_SUBPROCESS_2 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/CONSOLIDATE_0 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/CONSOLIDATE_1 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/CONSOLIDATE_DRIFT_0 | breaking | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/DRIFT_0 | breaking | reject | admit | 3 | 0 | 4 | 0.0383 |
| sopbench_bank/DRIFT_1 | breaking | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/DRIFT_2 | breaking | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/DRIFT_3 | breaking | reject | admit | 16 | 0 | 17 | 0.119 |
| sopbench_bank/INVASIVE_ADD_0 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/INVASIVE_ADD_1 | breaking | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/INVASIVE_ADD_2 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/MCP_SWAP_0 | preserving | reject | admit | 1 | 0 | 1 | 0.0235 |
| sopbench_bank/MERGE_0 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/OUTCOME_RULE_DROPPED_1 | breaking | reject | admit | 24 | 0 | 25 | 0.1646 |
| sopbench_bank/OUTCOME_SPLIT_0 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/REFINE_SUBPROCESS_0 | preserving | reject | admit | 6 | 0 | 7 | 0.0583 |
| sopbench_bank/REFINE_SUBPROCESS_1 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/RELAX_0 | breaking | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/RELAX_1 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/RELAX_2 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/RENAME_0 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/RENAME_1 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/SPLIT_0 | preserving | reject | admit | 6 | 0 | 7 | 0.0583 |
| sopbench_bank/SPLIT_1 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/TIGHTEN_0 | preserving | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_bank/TIGHTEN_1 | preserving | reject | admit | 0 | 2 | 3 | 0.0149 |
| sopbench_bank/TIGHTEN_2 | preserving | reject | admit | 3 | 0 | 4 | 0.0383 |
| sopbench_bank/UNDO_1 | preserving | reject | admit | 0 | 0 | 2 | 0.0149 |
| sopbench_bank/UNDO_2 | breaking | reject | admit | 0 | 0 | 1 | 0.0149 |
| sopbench_hotel/CONSOLIDATE_DRIFT_0 | breaking | reject | admit | 2 | 0 | 2 | 0.0311 |
| sopbench_hotel/DRIFT_0 | breaking | reject | admit | 3 | 0 | 3 | 0.0383 |
| sopbench_hotel/MERGE_0 | preserving | reject | admit | 1 | 0 | 1 | 0.0235 |
| sopbench_hotel/TIGHTEN_0 | preserving | reject | admit | 3 | 0 | 3 | 0.0383 |
| sopbench_hotel/TIGHTEN_1 | preserving | reject | admit | 0 | 30 | 30 | 0.0149 |
| tau2_airline/ADD_TOOL_EFFECTFUL_MAPPED_0 | preserving | reject | admit | 0 | 166 | 166 | 0.0149 |
| tau2_airline/ADD_TOOL_EFFECTFUL_MAPPED_1 | preserving | reject | admit | 2 | 0 | 2 | 0.0311 |
| tau2_airline/CONSOLIDATE_DRIFT_0 | breaking | reject | admit | 5 | 0 | 5 | 0.0518 |
| tau2_airline/DRIFT_0 | breaking | reject | admit | 24 | 0 | 24 | 0.1646 |
| tau2_airline/DRIFT_1 | breaking | reject | admit | 2 | 0 | 2 | 0.0311 |
| tau2_airline/TIGHTEN_1 | preserving | reject | admit | 0 | 24 | 24 | 0.0149 |
| tau2_airline/TIGHTEN_2 | preserving | reject | admit | 0 | 100 | 100 | 0.0149 |
| tau2_retail/ADD_TOOL_EFFECTFUL_MAPPED_1 | preserving | reject | admit | 13 | 0 | 13 | 0.1014 |
| tau2_retail/DRIFT_0 | breaking | reject | admit | 28 | 0 | 28 | 0.1869 |
| tau2_retail/DRIFT_3 | breaking | reject | admit | 12 | 0 | 12 | 0.0954 |
| tau2_retail/OUTCOME_RULE_DROPPED_1 | breaking | reject | admit | 3 | 0 | 3 | 0.0383 |
| tau2_retail/TIGHTEN_1 | preserving | reject | admit | 0 | 187 | 187 | 0.0149 |
| tau2_retail/TIGHTEN_2 | preserving | reject | admit | 0 | 102 | 102 | 0.0149 |
| tau2_telecom/ADD_TOOL_EFFECTFUL_MAPPED_0 | preserving | reject | admit | 0 | 45 | 45 | 0.0149 |
| tau2_telecom/DRIFT_3 | breaking | reject | admit | 35 | 0 | 35 | 0.2252 |
| tau2_telecom/OUTCOME_RULE_DROPPED_0 | breaking | reject | admit | 35 | 0 | 35 | 0.2252 |
| tau2_telecom/OUTCOME_SPLIT_1 | breaking | reject | admit | 35 | 0 | 35 | 0.2252 |
| tau2_telecom/TIGHTEN_0 | preserving | reject | admit | 35 | 0 | 35 | 0.2252 |
| tau2_telecom/TIGHTEN_1 | preserving | reject | admit | 0 | 23 | 23 | 0.0149 |
