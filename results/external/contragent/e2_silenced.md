# ContrAgent E2 upgrade effect: detections silenced by the upgrade

v1 = the case's B2 traces judged untranslated by the released v1 library; v2 = their rho-translations (E2 rows). silenced = flagged on v1, conformant on v2; introduced = the reverse.

| family | cases | traces | v1 flagged | v2 flagged | silenced | introduced | cases with silenced |
|---|---|---|---|---|---|---|---|
| add | 80 | 16000 | 4230 | 4230 | 0 | 0 | 0 |
| drift | 40 | 8000 | 2115 | 1995 | 120 | 0 | 8 |
| merge | 23 | 4600 | 1180 | 1093 | 87 | 0 | 10 |
| outcome | 32 | 6400 | 1692 | 1804 | 26 | 138 | 4 |
| real | 2 | 400 | 165 | 165 | 0 | 0 | 0 |
| relaxation | 48 | 9600 | 2538 | 2538 | 0 | 0 | 0 |
| rename | 24 | 4800 | 1269 | 1181 | 88 | 0 | 5 |
| split | 32 | 6400 | 1692 | 1692 | 0 | 0 | 0 |
| tighten | 24 | 4800 | 1269 | 1269 | 0 | 0 | 0 |
| undo | 24 | 4800 | 1214 | 1214 | 0 | 0 | 0 |
