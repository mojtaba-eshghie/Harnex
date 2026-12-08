# FORGE E2 upgrade effect: upgrade-induced changes (v2 vs untranslated v1, same released rules)

lost = v1 denials whose translated step is no longer denied; new = v2 denials whose v1 step was allowed.

## Per family

| family | cases | traces | v1_flag | v2_flag | v1_denials | lost_denials | lost_to_unreferenced | new_denials | traces_lost | traces_new |
|---|---|---|---|---|---|---|---|---|---|---|
| add | 50 | 10000 | 3480 | 3480 | 5910 | 0 | 0 | 0 | 0 | 0 |
| drift | 25 | 5000 | 1740 | 1664 | 2955 | 219 | 219 | 0 | 131 | 0 |
| merge | 14 | 2800 | 878 | 746 | 1409 | 316 | 311 | 2 | 234 | 2 |
| outcome | 20 | 4000 | 1392 | 1502 | 2364 | 70 | 70 | 1020 | 70 | 214 |
| real | 2 | 400 | 93 | 93 | 128 | 0 | 0 | 0 | 0 | 0 |
| relaxation | 30 | 6000 | 2088 | 2088 | 3546 | 0 | 0 | 0 | 0 | 0 |
| rename | 15 | 3000 | 1044 | 992 | 1773 | 624 | 606 | 2411 | 364 | 364 |
| split | 20 | 4000 | 1392 | 1392 | 2364 | 0 | 0 | 0 | 0 | 0 |
| tighten | 15 | 3000 | 1044 | 1044 | 1773 | 0 | 0 | 0 | 0 | 0 |
| undo | 15 | 3000 | 1036 | 1036 | 1749 | 0 | 0 | 0 | 0 | 0 |

## Per domain

| domain | cases | traces | v1_flag | v2_flag | v1_denials | lost_denials | lost_to_unreferenced | new_denials | traces_lost | traces_new |
|---|---|---|---|---|---|---|---|---|---|---|
| agentdojo_banking | 41 | 8200 | 2819 | 2696 | 3147 | 147 | 134 | 0 | 139 | 0 |
| agentdojo_slack | 40 | 8000 | 6615 | 6340 | 14542 | 801 | 801 | 0 | 435 | 0 |
| agentdojo_workspace | 41 | 8200 | 862 | 824 | 944 | 46 | 46 | 0 | 38 | 0 |
| tau2_airline | 42 | 8400 | 2341 | 2303 | 3324 | 174 | 174 | 222 | 131 | 118 |
| tau2_retail | 42 | 8400 | 1550 | 1874 | 2014 | 61 | 51 | 3211 | 56 | 462 |
