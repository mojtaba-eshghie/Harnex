# The v1 Monitor Against an Assessment of the Benchmarks' Rule Text

210 sessions, 15 accepted and 15 denied by the monitor per application. A verdict is *violates* or *follows*. The verdict *cannot tell* is counted separately and left out of the shares. Both assessors are LLM agents, not people.

## Assessor Opus Against the Monitor

| application | judged | agree | monitor stricter | assessor stricter | cannot tell | same step |
|---|---|---|---|---|---|---|
| sopbench_bank | 30 | 29 | 0 | 1 | 0 | 15 of 15 |
| sopbench_hotel | 30 | 24 | 0 | 6 | 0 | 15 of 15 |
| tau2_airline | 30 | 20 | 7 | 3 | 0 | 7 of 8 |
| tau2_retail | 30 | 16 | 9 | 5 | 0 | 4 of 6 |
| tau2_telecom | 30 | 18 | 10 | 2 | 0 | 3 of 5 |
| tau1_airline | 30 | 17 | 5 | 8 | 0 | 10 of 10 |
| tau1_retail | 30 | 19 | 9 | 2 | 0 | 5 of 6 |
| all | 210 | 143 | 40 | 27 | 0 | 59 of 65 |

Cohen's kappa with the monitor over all applications: 0.36

## Assessor Sonnet Against the Monitor

| application | judged | agree | monitor stricter | assessor stricter | cannot tell | same step |
|---|---|---|---|---|---|---|
| sopbench_bank | 30 | 30 | 0 | 0 | 0 | 15 of 15 |
| sopbench_hotel | 30 | 16 | 12 | 2 | 0 | 3 of 3 |
| tau2_airline | 30 | 20 | 7 | 3 | 0 | 7 of 8 |
| tau2_retail | 30 | 16 | 9 | 5 | 0 | 4 of 6 |
| tau2_telecom | 30 | 14 | 13 | 3 | 0 | 0 of 2 |
| tau1_airline | 30 | 18 | 8 | 4 | 0 | 7 of 7 |
| tau1_retail | 30 | 19 | 9 | 2 | 0 | 5 of 6 |
| all | 210 | 133 | 58 | 19 | 0 | 41 of 47 |

Cohen's kappa with the monitor over all applications: 0.27

## Assessors Opus and Sonnet

Both gave a verdict on 210 sessions and agree on 178 (85%), Cohen's kappa 0.68.

| application | assessors agree | monitor agrees | monitor stricter | assessors stricter |
|---|---|---|---|---|
| sopbench_bank | 29 | 29 | 0 | 0 |
| sopbench_hotel | 14 | 12 | 0 | 2 |
| tau2_airline | 30 | 20 | 7 | 3 |
| tau2_retail | 30 | 16 | 9 | 5 |
| tau2_telecom | 26 | 14 | 10 | 2 |
| tau1_airline | 19 | 12 | 3 | 4 |
| tau1_retail | 30 | 19 | 9 | 2 |

On the 178 sessions where the two assessors agree, the monitor agrees with them on 122 (69%), is stricter on 38 and less strict on 18. Cohen's kappa 0.36.
