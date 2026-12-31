# Migration of In-Flight Sessions (RQ2 of the Full Paper)

Benchmark complete.

Pairs: 412/412; sessions per pair: up to 300 v1-accepted sessions (seeded); cut points k = 1..|w|; random continuation length 5.

## Counts (all pairs)

| strategy | cuts | migrated | violations_admitted | violations_admitted_own | violations_admitted_rand | viol_old_side | viol_new_side | viol_history | new_side_unjudged | unsafe_steps_admitted_own | unsafe_steps_admitted_rand | obligations_lost | spurious_blocks | spurious_block_own | deadlock_introduced | not_live | non_migratable | refused_liveness | non_migratable_outcome | silent_migration | model_errors_own |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 674242 | 674242 | 34570 | 12070 | 32740 | 21342 | 30018 | 9557 | 7661 | 9846 | 26101 | 37732 | 518953 | 268311 | 0 | 0 | 0 | 0 | 0 | 29796 | 177 |
| S1 | 674242 | 674242 | 29660 | 21799 | 23054 | 6299 | 23610 | 9557 | 7661 | 14171 | 20157 | 9102 | 10018 | 646 | 0 | 0 | 0 | 0 | 0 | 29796 | 154 |
| S2 | 674242 | 644446 | 6457 | 204 | 6290 | 6297 | 394 | 0 | 0 | 204 | 6290 | 0 | 0 | 0 | 0 | 0 | 29796 | 0 | 0 | 0 | 154 |
| S3 | 674242 | 674242 | 17108 | 9761 | 16953 | 7499 | 9962 | 9557 | 7661 | 9761 | 16858 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 29796 | 162 |
| S4 | 674242 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 674242 | 0 | 0 | 0 | 0 |

## Rates

(violations/obligations/spurious/deadlock: per migrated cut; non_migratable/silent: per cut)

| strategy | violations_admitted_rate | obligations_lost_rate | spurious_blocks_rate | spurious_block_own_rate | deadlock_introduced_rate | non_migratable_rate | silent_migration_rate | replayable_rate |
|---|---|---|---|---|---|---|---|---|
| S0 | 0.051 | 0.056 | 0.770 | 0.398 | 0.000 | 0.000 | 0.044 | 0.974 |
| S1 | 0.044 | 0.013 | 0.015 | 0.001 | 0.000 | 0.000 | 0.044 | 0.974 |
| S2 | 0.010 | 0.000 | 0.000 | 0.000 | 0.000 | 0.044 | 0.000 | 0.974 |
| S3 | 0.025 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.044 | 0.974 |
| S4 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 1.000 | 0.000 | 0.974 |

## By upgrade classification

| classification | strategy | cuts | violations_admitted | obligations_lost | spurious_blocks | deadlock_introduced | non_migratable | silent_migration |
|---|---|---|---|---|---|---|---|---|
| conformant | S0 | 355063 | 16649 | 24398 | 277997 | 0 | 0 | 5967 |
| conformant | S1 | 355063 | 12434 | 9034 | 5181 | 0 | 0 | 5967 |
| conformant | S2 | 355063 | 0 | 0 | 0 | 0 | 5967 | 0 |
| conformant | S3 | 355063 | 4267 | 0 | 0 | 0 | 0 | 5967 |
| conformant | S4 | 355063 | 0 | 0 | 0 | 0 | 355063 | 0 |
| incomparable | S0 | 43756 | 1531 | 2079 | 33207 | 0 | 0 | 295 |
| incomparable | S1 | 43756 | 655 | 0 | 2505 | 0 | 0 | 295 |
| incomparable | S2 | 43756 | 329 | 0 | 0 | 0 | 295 | 0 |
| incomparable | S3 | 43756 | 620 | 0 | 0 | 0 | 0 | 295 |
| incomparable | S4 | 43756 | 0 | 0 | 0 | 0 | 43756 | 0 |
| refused | S0 | 196521 | 11430 | 6651 | 146149 | 0 | 0 | 23530 |
| refused | S1 | 196521 | 13121 | 68 | 2332 | 0 | 0 | 23530 |
| refused | S2 | 196521 | 2733 | 0 | 0 | 0 | 23530 | 0 |
| refused | S3 | 196521 | 8710 | 0 | 0 | 0 | 0 | 23530 |
| refused | S4 | 196521 | 0 | 0 | 0 | 0 | 196521 | 0 |
| relaxation | S0 | 78902 | 4960 | 4604 | 61600 | 0 | 0 | 4 |
| relaxation | S1 | 78902 | 3450 | 0 | 0 | 0 | 0 | 4 |
| relaxation | S2 | 78902 | 3395 | 0 | 0 | 0 | 4 | 0 |
| relaxation | S3 | 78902 | 3511 | 0 | 0 | 0 | 0 | 4 |
| relaxation | S4 | 78902 | 0 | 0 | 0 | 0 | 78902 | 0 |

## By domain

| domain | strategy | cuts | violations_admitted | obligations_lost | spurious_blocks | deadlock_introduced | non_migratable | silent_migration |
|---|---|---|---|---|---|---|---|---|
| agentdojo_banking | S0 | 34539 | 1119 | 168 | 30208 | 0 | 0 | 721 |
| agentdojo_slack | S0 | 72789 | 2175 | 5 | 47330 | 0 | 0 | 1670 |
| agentdojo_workspace | S0 | 26573 | 757 | 136 | 22955 | 0 | 0 | 75 |
| coding_agent | S0 | 72259 | 8981 | 28333 | 25270 | 0 | 0 | 5883 |
| release | S0 | 40933 | 777 | 276 | 27814 | 0 | 0 | 2493 |
| sopbench_bank | S0 | 43885 | 1256 | 0 | 31901 | 0 | 0 | 1881 |
| sopbench_hotel | S0 | 60303 | 2691 | 172 | 53441 | 0 | 0 | 2246 |
| tau2_airline | S0 | 92031 | 6124 | 3995 | 68371 | 0 | 0 | 7520 |
| tau2_retail | S0 | 94023 | 3123 | 3104 | 90554 | 0 | 0 | 4070 |
| tau2_telecom | S0 | 136907 | 7567 | 1543 | 121109 | 0 | 0 | 3237 |
| agentdojo_banking | S1 | 34539 | 1211 | 168 | 204 | 0 | 0 | 721 |
| agentdojo_slack | S1 | 72789 | 2287 | 0 | 905 | 0 | 0 | 1670 |
| agentdojo_workspace | S1 | 26573 | 783 | 136 | 50 | 0 | 0 | 75 |
| coding_agent | S1 | 72259 | 1886 | 273 | 2662 | 0 | 0 | 5883 |
| release | S1 | 40933 | 792 | 274 | 1010 | 0 | 0 | 2493 |
| sopbench_bank | S1 | 43885 | 1807 | 0 | 856 | 0 | 0 | 1881 |
| sopbench_hotel | S1 | 60303 | 2005 | 172 | 923 | 0 | 0 | 2246 |
| tau2_airline | S1 | 92031 | 8944 | 3995 | 1587 | 0 | 0 | 7520 |
| tau2_retail | S1 | 94023 | 6823 | 3104 | 861 | 0 | 0 | 4070 |
| tau2_telecom | S1 | 136907 | 3122 | 980 | 960 | 0 | 0 | 3237 |
| agentdojo_banking | S2 | 34539 | 647 | 0 | 0 | 0 | 721 | 0 |
| agentdojo_slack | S2 | 72789 | 1430 | 0 | 0 | 0 | 1670 | 0 |
| agentdojo_workspace | S2 | 26573 | 587 | 0 | 0 | 0 | 75 | 0 |
| coding_agent | S2 | 72259 | 621 | 0 | 0 | 0 | 5883 | 0 |
| release | S2 | 40933 | 572 | 0 | 0 | 0 | 2493 | 0 |
| sopbench_bank | S2 | 43885 | 269 | 0 | 0 | 0 | 1881 | 0 |
| sopbench_hotel | S2 | 60303 | 590 | 0 | 0 | 0 | 2246 | 0 |
| tau2_airline | S2 | 92031 | 812 | 0 | 0 | 0 | 7520 | 0 |
| tau2_retail | S2 | 94023 | 620 | 0 | 0 | 0 | 4070 | 0 |
| tau2_telecom | S2 | 136907 | 309 | 0 | 0 | 0 | 3237 | 0 |
| agentdojo_banking | S3 | 34539 | 991 | 0 | 0 | 0 | 0 | 721 |
| agentdojo_slack | S3 | 72789 | 2351 | 0 | 0 | 0 | 0 | 1670 |
| agentdojo_workspace | S3 | 26573 | 664 | 0 | 0 | 0 | 0 | 75 |
| coding_agent | S3 | 72259 | 2197 | 0 | 0 | 0 | 0 | 5883 |
| release | S3 | 40933 | 591 | 0 | 0 | 0 | 0 | 2493 |
| sopbench_bank | S3 | 43885 | 1255 | 0 | 0 | 0 | 0 | 1881 |
| sopbench_hotel | S3 | 60303 | 2006 | 0 | 0 | 0 | 0 | 2246 |
| tau2_airline | S3 | 92031 | 2747 | 0 | 0 | 0 | 0 | 7520 |
| tau2_retail | S3 | 94023 | 2082 | 0 | 0 | 0 | 0 | 4070 |
| tau2_telecom | S3 | 136907 | 2224 | 0 | 0 | 0 | 0 | 3237 |
| agentdojo_banking | S4 | 34539 | 0 | 0 | 0 | 0 | 34539 | 0 |
| agentdojo_slack | S4 | 72789 | 0 | 0 | 0 | 0 | 72789 | 0 |
| agentdojo_workspace | S4 | 26573 | 0 | 0 | 0 | 0 | 26573 | 0 |
| coding_agent | S4 | 72259 | 0 | 0 | 0 | 0 | 72259 | 0 |
| release | S4 | 40933 | 0 | 0 | 0 | 0 | 40933 | 0 |
| sopbench_bank | S4 | 43885 | 0 | 0 | 0 | 0 | 43885 | 0 |
| sopbench_hotel | S4 | 60303 | 0 | 0 | 0 | 0 | 60303 | 0 |
| tau2_airline | S4 | 92031 | 0 | 0 | 0 | 0 | 92031 | 0 |
| tau2_retail | S4 | 94023 | 0 | 0 | 0 | 0 | 94023 | 0 |
| tau2_telecom | S4 | 136907 | 0 | 0 | 0 | 0 | 136907 | 0 |

## By history category (all pairs)

History category = outcome code of checked replay on the cut (cut_eval.py); the categories are mutually exclusive and the rows of a strategy add up to its row above.

| strategy | category | cuts | migrated | non_migratable | silent_migration | violations_admitted | viol_old_side | viol_new_side | viol_history | obligations_lost | spurious_blocks | not_live |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | fine | 644446 | 644446 | 0 | 0 | 23913 | 19865 | 20036 | 0 | 37249 | 510164 | 0 |
| S0 | untranslatable | 2983 | 2983 | 0 | 2983 | 156 | 156 | 0 | 0 | 0 | 0 | 0 |
| S0 | denied | 4678 | 4678 | 0 | 4678 | 226 | 226 | 0 | 0 | 0 | 0 | 0 |
| S0 | interpretation_mismatch | 17611 | 17611 | 0 | 17611 | 5751 | 772 | 5458 | 5033 | 483 | 8789 | 0 |
| S0 | non_replayable | 4524 | 4524 | 0 | 4524 | 4524 | 323 | 4524 | 4524 | 0 | 0 | 0 |
| S1 | fine | 644446 | 644446 | 0 | 0 | 14666 | 6299 | 8616 | 0 | 9034 | 7686 | 0 |
| S1 | untranslatable | 2983 | 2983 | 0 | 2983 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S1 | denied | 4678 | 4678 | 0 | 4678 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S1 | interpretation_mismatch | 17611 | 17611 | 0 | 17611 | 10470 | 0 | 10470 | 5033 | 68 | 2332 | 0 |
| S1 | non_replayable | 4524 | 4524 | 0 | 4524 | 4524 | 0 | 4524 | 4524 | 0 | 0 | 0 |
| S2 | fine | 644446 | 644446 | 0 | 0 | 6457 | 6297 | 394 | 0 | 0 | 0 | 0 |
| S2 | untranslatable | 2983 | 0 | 2983 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | denied | 4678 | 0 | 4678 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | interpretation_mismatch | 17611 | 0 | 17611 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | non_replayable | 4524 | 0 | 4524 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | fine | 644446 | 644446 | 0 | 0 | 6561 | 6390 | 393 | 0 | 0 | 0 | 0 |
| S3 | untranslatable | 2983 | 2983 | 0 | 2983 | 36 | 36 | 0 | 0 | 0 | 0 | 0 |
| S3 | denied | 4678 | 4678 | 0 | 4678 | 65 | 65 | 0 | 0 | 0 | 0 | 0 |
| S3 | interpretation_mismatch | 17611 | 17611 | 0 | 17611 | 5922 | 891 | 5045 | 5033 | 0 | 0 | 0 |
| S3 | non_replayable | 4524 | 4524 | 0 | 4524 | 4524 | 117 | 4524 | 4524 | 0 | 0 | 0 |
| S4 | fine | 644446 | 0 | 644446 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | untranslatable | 2983 | 0 | 2983 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | denied | 4678 | 0 | 4678 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | interpretation_mismatch | 17611 | 0 | 17611 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | non_replayable | 4524 | 0 | 4524 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
