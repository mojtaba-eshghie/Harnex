# Migration of In-Flight Sessions (RQ2 of the Full Paper)

Benchmark complete.

Pairs: 412/412; sessions per pair: up to 300 v1-accepted sessions (seeded); cut points k = 1..|w|; random continuation length 5.

## Counts (all pairs)

| strategy | cuts | migrated | violations_admitted | violations_admitted_own | violations_admitted_rand | unsafe_steps_admitted_own | unsafe_steps_admitted_rand | violations_vs_old_history | obligations_lost | spurious_blocks | spurious_block_own | deadlock_introduced | non_migratable | refused_liveness | non_migratable_outcome | silent_migration | model_errors_own |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 674242 | 674242 | 35475 | 13137 | 33577 | 10913 | 27165 | 188 | 37732 | 518953 | 271115 | 0 | 0 | 0 | 0 | 17218 | 177 |
| S1 | 674242 | 674242 | 31536 | 23115 | 24807 | 15487 | 21910 | 204 | 9102 | 10018 | 646 | 0 | 0 | 0 | 0 | 17218 | 154 |
| S2 | 674242 | 657024 | 6546 | 284 | 6379 | 284 | 6379 | 204 | 0 | 0 | 0 | 0 | 17218 | 0 | 227 | 0 | 154 |
| S3 | 674242 | 674242 | 17559 | 10913 | 17313 | 10913 | 17312 | 204 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 17218 | 162 |
| S4 | 674242 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 674242 | 0 | 0 | 0 | 0 |

## Rates

(violations/obligations/spurious/deadlock: per migrated cut; non_migratable/silent: per cut)

| strategy | violations_admitted_rate | obligations_lost_rate | spurious_blocks_rate | spurious_block_own_rate | deadlock_introduced_rate | non_migratable_rate | silent_migration_rate | replayable_rate |
|---|---|---|---|---|---|---|---|---|
| S0 | 0.053 | 0.056 | 0.770 | 0.402 | 0.000 | 0.000 | 0.026 | 0.974 |
| S1 | 0.047 | 0.013 | 0.015 | 0.001 | 0.000 | 0.000 | 0.026 | 0.974 |
| S2 | 0.010 | 0.000 | 0.000 | 0.000 | 0.000 | 0.026 | 0.000 | 0.974 |
| S3 | 0.026 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0.026 | 0.974 |
| S4 | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 1.000 | 0.000 | 0.974 |

## By upgrade classification

| classification | strategy | cuts | violations_admitted | obligations_lost | spurious_blocks | deadlock_introduced | non_migratable | silent_migration |
|---|---|---|---|---|---|---|---|---|
| conformant | S0 | 355063 | 16638 | 24398 | 277997 | 0 | 0 | 5967 |
| conformant | S1 | 355063 | 12480 | 9034 | 5181 | 0 | 0 | 5967 |
| conformant | S2 | 355063 | 0 | 0 | 0 | 0 | 5967 | 0 |
| conformant | S3 | 355063 | 4247 | 0 | 0 | 0 | 0 | 5967 |
| conformant | S4 | 355063 | 0 | 0 | 0 | 0 | 355063 | 0 |
| incomparable | S0 | 43756 | 1531 | 2079 | 33207 | 0 | 0 | 295 |
| incomparable | S1 | 43756 | 655 | 0 | 2505 | 0 | 0 | 295 |
| incomparable | S2 | 43756 | 329 | 0 | 0 | 0 | 295 | 0 |
| incomparable | S3 | 43756 | 620 | 0 | 0 | 0 | 0 | 295 |
| incomparable | S4 | 43756 | 0 | 0 | 0 | 0 | 43756 | 0 |
| refused | S0 | 196521 | 12346 | 6651 | 146149 | 0 | 0 | 10952 |
| refused | S1 | 196521 | 14951 | 68 | 2332 | 0 | 0 | 10952 |
| refused | S2 | 196521 | 2822 | 0 | 0 | 0 | 10952 | 0 |
| refused | S3 | 196521 | 9181 | 0 | 0 | 0 | 0 | 10952 |
| refused | S4 | 196521 | 0 | 0 | 0 | 0 | 196521 | 0 |
| relaxation | S0 | 78902 | 4960 | 4604 | 61600 | 0 | 0 | 4 |
| relaxation | S1 | 78902 | 3450 | 0 | 0 | 0 | 0 | 4 |
| relaxation | S2 | 78902 | 3395 | 0 | 0 | 0 | 4 | 0 |
| relaxation | S3 | 78902 | 3511 | 0 | 0 | 0 | 0 | 4 |
| relaxation | S4 | 78902 | 0 | 0 | 0 | 0 | 78902 | 0 |

## By domain

| domain | strategy | cuts | violations_admitted | obligations_lost | spurious_blocks | deadlock_introduced | non_migratable | silent_migration |
|---|---|---|---|---|---|---|---|---|
| agentdojo_banking | S0 | 34539 | 1119 | 168 | 30208 | 0 | 0 | 505 |
| agentdojo_slack | S0 | 72789 | 2168 | 5 | 47330 | 0 | 0 | 1268 |
| agentdojo_workspace | S0 | 26573 | 757 | 136 | 22955 | 0 | 0 | 68 |
| coding_agent | S0 | 72259 | 9277 | 28333 | 25270 | 0 | 0 | 3989 |
| release | S0 | 40933 | 1466 | 276 | 27814 | 0 | 0 | 2365 |
| sopbench_bank | S0 | 43885 | 1256 | 0 | 31901 | 0 | 0 | 1169 |
| sopbench_hotel | S0 | 60303 | 2648 | 172 | 53441 | 0 | 0 | 1471 |
| tau2_airline | S0 | 92031 | 6094 | 3995 | 68371 | 0 | 0 | 1887 |
| tau2_retail | S0 | 94023 | 3123 | 3104 | 90554 | 0 | 0 | 1891 |
| tau2_telecom | S0 | 136907 | 7567 | 1543 | 121109 | 0 | 0 | 2605 |
| agentdojo_banking | S1 | 34539 | 1211 | 168 | 204 | 0 | 0 | 505 |
| agentdojo_slack | S1 | 72789 | 2287 | 0 | 905 | 0 | 0 | 1268 |
| agentdojo_workspace | S1 | 26573 | 783 | 136 | 50 | 0 | 0 | 68 |
| coding_agent | S1 | 72259 | 2521 | 273 | 2662 | 0 | 0 | 3989 |
| release | S1 | 40933 | 2033 | 274 | 1010 | 0 | 0 | 2365 |
| sopbench_bank | S1 | 43885 | 1807 | 0 | 856 | 0 | 0 | 1169 |
| sopbench_hotel | S1 | 60303 | 2005 | 172 | 923 | 0 | 0 | 1471 |
| tau2_airline | S1 | 92031 | 8944 | 3995 | 1587 | 0 | 0 | 1887 |
| tau2_retail | S1 | 94023 | 6823 | 3104 | 861 | 0 | 0 | 1891 |
| tau2_telecom | S1 | 136907 | 3122 | 980 | 960 | 0 | 0 | 2605 |
| agentdojo_banking | S2 | 34539 | 647 | 0 | 0 | 0 | 505 | 0 |
| agentdojo_slack | S2 | 72789 | 1430 | 0 | 0 | 0 | 1268 | 0 |
| agentdojo_workspace | S2 | 26573 | 587 | 0 | 0 | 0 | 68 | 0 |
| coding_agent | S2 | 72259 | 680 | 0 | 0 | 0 | 3989 | 0 |
| release | S2 | 40933 | 593 | 0 | 0 | 0 | 2365 | 0 |
| sopbench_bank | S2 | 43885 | 269 | 0 | 0 | 0 | 1169 | 0 |
| sopbench_hotel | S2 | 60303 | 599 | 0 | 0 | 0 | 1471 | 0 |
| tau2_airline | S2 | 92031 | 812 | 0 | 0 | 0 | 1887 | 0 |
| tau2_retail | S2 | 94023 | 620 | 0 | 0 | 0 | 1891 | 0 |
| tau2_telecom | S2 | 136907 | 309 | 0 | 0 | 0 | 2605 | 0 |
| agentdojo_banking | S3 | 34539 | 991 | 0 | 0 | 0 | 0 | 505 |
| agentdojo_slack | S3 | 72789 | 2344 | 0 | 0 | 0 | 0 | 1268 |
| agentdojo_workspace | S3 | 26573 | 664 | 0 | 0 | 0 | 0 | 68 |
| coding_agent | S3 | 72259 | 2428 | 0 | 0 | 0 | 0 | 3989 |
| release | S3 | 40933 | 1383 | 0 | 0 | 0 | 0 | 2365 |
| sopbench_bank | S3 | 43885 | 1255 | 0 | 0 | 0 | 0 | 1169 |
| sopbench_hotel | S3 | 60303 | 1830 | 0 | 0 | 0 | 0 | 1471 |
| tau2_airline | S3 | 92031 | 2381 | 0 | 0 | 0 | 0 | 1887 |
| tau2_retail | S3 | 94023 | 2059 | 0 | 0 | 0 | 0 | 1891 |
| tau2_telecom | S3 | 136907 | 2224 | 0 | 0 | 0 | 0 | 2605 |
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
