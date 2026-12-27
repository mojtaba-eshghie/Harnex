# Session Migration (RQ2), Exhaustive Check: Potential Violations and Potential Spurious Restrictions

Pairs analysed: 412 untimed (timed skipped: 0). Cut x strategy evaluations (migrated): 2679750; distinct (M_S, M_ref, M_G) start triples summed over upgrades: 51934. Sum of per-upgrade CPU seconds: 4425; wall clock 349 s.

Columns. cuts: cut points x this strategy. migrated / quarantined: strategy status. obs: cuts the shipped random-continuation metric counts as a violation (own suffix or random 5-step continuation), recomputed here per cut. pv(ALL): potential violation, graph-level adversary (any event of G'). pv(ALL) repl: the same restricted to cuts whose history replays (migrate()'s replayable flag). pv(H): potential violation when continuations use only events the new harness can produce. silent: migrated cuts whose history does not replay; silent trivial: u itself is not a run of G' (or eta(u) not a run of G), so every continuation including the empty one is a violation by the shipped definition. sr(ALL)/sr(H): potential spurious restriction (replayable histories only). Lengths: number of cuts whose shortest witness has at most N events beyond the cut.

## A (preserving): 217 upgrades

| strategy | cuts | migrated | quarantined | obs | pv(ALL) | pv(ALL) repl | pv(H) | pv(H) repl | silent | silent trivial | sr(ALL) | sr(H) | obs not pv(ALL) | inconclusive |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 reset | 355063 | 355063 | 0 | 16638 | 65648 | 61008 | 65648 | 61008 | 5967 | 4247 | 310789 | 310789 | 0 | 0 |
| S1 copy-by-name | 355063 | 355063 | 0 | 12480 | 14045 | 9604 | 14045 | 9604 | 5967 | 4247 | 6635 | 6635 | 0 | 0 |
| S2 checked replay | 355063 | 349096 | 5967 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 unchecked replay | 355063 | 355063 | 0 | 4247 | 4247 | 0 | 4247 | 0 | 5967 | 4247 | 0 | 0 | 0 | 0 |
| S4 refuse unless identical | 355063 | 0 | 355063 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Breakdown and validation columns: obs repl = observed violations at replayable cuts; silent analysed = silent cuts whose u (as the metric computes it, without actions denied under mu') is a run of G' (and eta(u) of G), so the exploration is non-trivial; pv silent = potential violations among silent cuts; eta(u) not run = replayable cuts whose eta(u) is not a run of G (length-0 potential violations); obs not pv: forced = the observed continuation contains a step that is not enabled in the strategy marking (outside the admitted-continuation definition), of which outcome = that step is an outcome event of mu' (applied by the enforcer without a check), bug = strictly admissible but not found (must be 0); sb0 = cuts with migrate()'s depth-0 spurious_blocks, sb0 not sr = of those, cuts without a potential spurious restriction of length <= 1 (must be 0).

| strategy | obs repl | silent analysed | pv silent | eta(u) not run | obs not pv(ALL) | forced | outcome | bug | obs not pv(H) bug | sb0 | sb0 not sr |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 12332 | 1720 | 4640 | 0 | 0 | 0 | 0 | 0 | 0 | 277997 | 0 |
| S1 | 8203 | 1720 | 4441 | 0 | 0 | 0 | 0 | 0 | 0 | 5181 | 0 |
| S2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | 0 | 1720 | 4247 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Shortest-witness lengths (cumulative counts of cuts with a witness of at most N events beyond the cut; n = cuts with a witness):

| strategy | kind | n | <=0 | <=1 | <=2 | <=3 | <=5 | <=10 | max |
|---|---|---|---|---|---|---|---|---|---|
| S0 | pv_all | 65648 | 28837 | 34964 | 40994 | 41563 | 64418 | 65648 | 7 |
| S0 | pv_all_repl | 61008 | 24398 | 30500 | 36530 | 37099 | 59778 | 61008 | 7 |
| S0 | pv_h_repl | 61008 | 24398 | 30500 | 36530 | 37099 | 59778 | 61008 | 7 |
| S0 | sr_all | 310789 | 0 | 278453 | 303442 | 307160 | 310527 | 310789 | 7 |
| S0 | sr_h | 310789 | 0 | 278453 | 303442 | 307160 | 310527 | 310789 | 7 |
| S1 | pv_all | 14045 | 13206 | 13438 | 13492 | 13878 | 14020 | 14045 | 7 |
| S1 | pv_all_repl | 9604 | 8959 | 9169 | 9172 | 9437 | 9579 | 9604 | 7 |
| S1 | pv_h_repl | 9604 | 8959 | 9169 | 9172 | 9437 | 9579 | 9604 | 7 |
| S1 | sr_all | 6635 | 0 | 5181 | 5643 | 6566 | 6635 | 6635 | 5 |
| S1 | sr_h | 6635 | 0 | 5181 | 5643 | 6566 | 6635 | 6635 | 5 |
| S3 | pv_all | 4247 | 4247 | 4247 | 4247 | 4247 | 4247 | 4247 | 0 |

## B (breaking): 195 upgrades

| strategy | cuts | migrated | quarantined | obs | pv(ALL) | pv(ALL) repl | pv(H) | pv(H) repl | silent | silent trivial | sr(ALL) | sr(H) | obs not pv(ALL) | inconclusive |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 reset | 319179 | 319179 | 0 | 18837 | 129620 | 121544 | 127776 | 119700 | 11251 | 6172 | 274664 | 272387 | 380 | 0 |
| S1 copy-by-name | 319179 | 319179 | 0 | 19056 | 99301 | 91613 | 98989 | 91613 | 11251 | 6172 | 6669 | 6533 | 382 | 0 |
| S2 checked replay | 319179 | 307928 | 11251 | 6546 | 84706 | 84706 | 84706 | 84706 | 0 | 0 | 0 | 0 | 386 | 0 |
| S3 unchecked replay | 319179 | 319179 | 0 | 13312 | 91635 | 84706 | 91635 | 84706 | 11251 | 6172 | 0 | 0 | 389 | 0 |
| S4 refuse unless identical | 319179 | 0 | 319179 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Breakdown and validation columns: obs repl = observed violations at replayable cuts; silent analysed = silent cuts whose u (as the metric computes it, without actions denied under mu') is a run of G' (and eta(u) of G), so the exploration is non-trivial; pv silent = potential violations among silent cuts; eta(u) not run = replayable cuts whose eta(u) is not a run of G (length-0 potential violations); obs not pv: forced = the observed continuation contains a step that is not enabled in the strategy marking (outside the admitted-continuation definition), of which outcome = that step is an outcome event of mu' (applied by the enforcer without a check), bug = strictly admissible but not found (must be 0); sb0 = cuts with migrate()'s depth-0 spurious_blocks, sb0 not sr = of those, cuts without a potential spurious restriction of length <= 1 (must be 0).

| strategy | obs repl | silent analysed | pv silent | eta(u) not run | obs not pv(ALL) | forced | outcome | bug | obs not pv(H) bug | sb0 | sb0 not sr |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 12075 | 5079 | 8076 | 80 | 380 | 380 | 380 | 0 | 0 | 240956 | 0 |
| S1 | 11980 | 5079 | 7688 | 80 | 382 | 382 | 382 | 0 | 0 | 4837 | 0 |
| S2 | 6546 | 0 | 0 | 80 | 386 | 386 | 386 | 0 | 0 | 0 | 0 |
| S3 | 6653 | 5079 | 6929 | 80 | 389 | 389 | 389 | 0 | 0 | 0 | 0 |
| S4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Shortest-witness lengths (cumulative counts of cuts with a witness of at most N events beyond the cut; n = cuts with a witness):

| strategy | kind | n | <=0 | <=1 | <=2 | <=3 | <=5 | <=10 | max |
|---|---|---|---|---|---|---|---|---|---|
| S0 | pv_all | 129620 | 20481 | 31775 | 50043 | 56206 | 109242 | 129620 | 7 |
| S0 | pv_all_repl | 121544 | 13377 | 24365 | 42092 | 48249 | 101166 | 121544 | 7 |
| S0 | pv_h_repl | 119700 | 13377 | 24351 | 42078 | 48235 | 99322 | 119700 | 7 |
| S0 | sr_all | 274664 | 0 | 241279 | 267861 | 271277 | 274502 | 274664 | 6 |
| S0 | sr_h | 272387 | 0 | 240535 | 266121 | 269162 | 272225 | 272387 | 6 |
| S1 | pv_all | 99301 | 6320 | 24984 | 45397 | 65066 | 93888 | 99301 | 7 |
| S1 | pv_all_repl | 91613 | 148 | 17678 | 37799 | 57378 | 86200 | 91613 | 7 |
| S1 | pv_h_repl | 91613 | 148 | 17678 | 37799 | 57378 | 86200 | 91613 | 7 |
| S1 | sr_all | 6669 | 960 | 4983 | 6413 | 6474 | 6669 | 6669 | 4 |
| S1 | sr_h | 6533 | 960 | 4847 | 6277 | 6338 | 6533 | 6533 | 4 |
| S2 | pv_all | 84706 | 80 | 12140 | 31958 | 51002 | 79506 | 84706 | 7 |
| S2 | pv_all_repl | 84706 | 80 | 12140 | 31958 | 51002 | 79506 | 84706 | 7 |
| S2 | pv_h_repl | 84706 | 80 | 12140 | 31958 | 51002 | 79506 | 84706 | 7 |
| S3 | pv_all | 91635 | 6252 | 18866 | 38883 | 57931 | 86435 | 91635 | 7 |
| S3 | pv_all_repl | 84706 | 80 | 12140 | 31958 | 51002 | 79506 | 84706 | 7 |
| S3 | pv_h_repl | 84706 | 80 | 12140 | 31958 | 51002 | 79506 | 84706 | 7 |

## real coding_agent/real:gh017_to_gh020 (A): 1 upgrades

| strategy | cuts | migrated | quarantined | obs | pv(ALL) | pv(ALL) repl | pv(H) | pv(H) repl | silent | silent trivial | sr(ALL) | sr(H) | obs not pv(ALL) | inconclusive |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 reset | 1727 | 1727 | 0 | 181 | 754 | 754 | 754 | 754 | 0 | 0 | 1211 | 1211 | 0 | 0 |
| S1 copy-by-name | 1727 | 1727 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 checked replay | 1727 | 1727 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 unchecked replay | 1727 | 1727 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 refuse unless identical | 1727 | 0 | 1727 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Breakdown and validation columns: obs repl = observed violations at replayable cuts; silent analysed = silent cuts whose u (as the metric computes it, without actions denied under mu') is a run of G' (and eta(u) of G), so the exploration is non-trivial; pv silent = potential violations among silent cuts; eta(u) not run = replayable cuts whose eta(u) is not a run of G (length-0 potential violations); obs not pv: forced = the observed continuation contains a step that is not enabled in the strategy marking (outside the admitted-continuation definition), of which outcome = that step is an outcome event of mu' (applied by the enforcer without a check), bug = strictly admissible but not found (must be 0); sb0 = cuts with migrate()'s depth-0 spurious_blocks, sb0 not sr = of those, cuts without a potential spurious restriction of length <= 1 (must be 0).

| strategy | obs repl | silent analysed | pv silent | eta(u) not run | obs not pv(ALL) | forced | outcome | bug | obs not pv(H) bug | sb0 | sb0 not sr |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 181 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 595 | 0 |
| S1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Shortest-witness lengths (cumulative counts of cuts with a witness of at most N events beyond the cut; n = cuts with a witness):

| strategy | kind | n | <=0 | <=1 | <=2 | <=3 | <=5 | <=10 | max |
|---|---|---|---|---|---|---|---|---|---|
| S0 | pv_all | 754 | 754 | 754 | 754 | 754 | 754 | 754 | 0 |
| S0 | pv_all_repl | 754 | 754 | 754 | 754 | 754 | 754 | 754 | 0 |
| S0 | pv_h_repl | 754 | 754 | 754 | 754 | 754 | 754 | 754 | 0 |
| S0 | sr_all | 1211 | 0 | 595 | 1036 | 1036 | 1211 | 1211 | 5 |
| S0 | sr_h | 1211 | 0 | 595 | 1036 | 1036 | 1211 | 1211 | 5 |

## real tau2_airline/real:tau1_to_tau2 (A): 1 upgrades

| strategy | cuts | migrated | quarantined | obs | pv(ALL) | pv(ALL) repl | pv(H) | pv(H) repl | silent | silent trivial | sr(ALL) | sr(H) | obs not pv(ALL) | inconclusive |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 reset | 1857 | 1857 | 0 | 101 | 1036 | 1036 | 1036 | 1036 | 0 | 0 | 1733 | 1733 | 0 | 0 |
| S1 copy-by-name | 1857 | 1857 | 0 | 116 | 122 | 122 | 122 | 122 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 checked replay | 1857 | 1857 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 unchecked replay | 1857 | 1857 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 refuse unless identical | 1857 | 0 | 1857 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Breakdown and validation columns: obs repl = observed violations at replayable cuts; silent analysed = silent cuts whose u (as the metric computes it, without actions denied under mu') is a run of G' (and eta(u) of G), so the exploration is non-trivial; pv silent = potential violations among silent cuts; eta(u) not run = replayable cuts whose eta(u) is not a run of G (length-0 potential violations); obs not pv: forced = the observed continuation contains a step that is not enabled in the strategy marking (outside the admitted-continuation definition), of which outcome = that step is an outcome event of mu' (applied by the enforcer without a check), bug = strictly admissible but not found (must be 0); sb0 = cuts with migrate()'s depth-0 spurious_blocks, sb0 not sr = of those, cuts without a potential spurious restriction of length <= 1 (must be 0).

| strategy | obs repl | silent analysed | pv silent | eta(u) not run | obs not pv(ALL) | forced | outcome | bug | obs not pv(H) bug | sb0 | sb0 not sr |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 101 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1335 | 0 |
| S1 | 116 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Shortest-witness lengths (cumulative counts of cuts with a witness of at most N events beyond the cut; n = cuts with a witness):

| strategy | kind | n | <=0 | <=1 | <=2 | <=3 | <=5 | <=10 | max |
|---|---|---|---|---|---|---|---|---|---|
| S0 | pv_all | 1036 | 0 | 122 | 122 | 122 | 1036 | 1036 | 5 |
| S0 | pv_all_repl | 1036 | 0 | 122 | 122 | 122 | 1036 | 1036 | 5 |
| S0 | pv_h_repl | 1036 | 0 | 122 | 122 | 122 | 1036 | 1036 | 5 |
| S0 | sr_all | 1733 | 0 | 1335 | 1508 | 1733 | 1733 | 1733 | 3 |
| S0 | sr_h | 1733 | 0 | 1335 | 1508 | 1733 | 1733 | 1733 | 3 |
| S1 | pv_all | 122 | 0 | 122 | 122 | 122 | 122 | 122 | 1 |
| S1 | pv_all_repl | 122 | 0 | 122 | 122 | 122 | 122 | 122 | 1 |
| S1 | pv_h_repl | 122 | 0 | 122 | 122 | 122 | 122 | 122 | 1 |

## real tau2_retail/real:tau1_to_tau2 (A): 1 upgrades

| strategy | cuts | migrated | quarantined | obs | pv(ALL) | pv(ALL) repl | pv(H) | pv(H) repl | silent | silent trivial | sr(ALL) | sr(H) | obs not pv(ALL) | inconclusive |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 reset | 2184 | 2184 | 0 | 21 | 197 | 197 | 197 | 197 | 0 | 0 | 2177 | 2177 | 0 | 0 |
| S1 copy-by-name | 2184 | 2184 | 0 | 22 | 23 | 23 | 23 | 23 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 checked replay | 2184 | 2184 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 unchecked replay | 2184 | 2184 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 refuse unless identical | 2184 | 0 | 2184 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Breakdown and validation columns: obs repl = observed violations at replayable cuts; silent analysed = silent cuts whose u (as the metric computes it, without actions denied under mu') is a run of G' (and eta(u) of G), so the exploration is non-trivial; pv silent = potential violations among silent cuts; eta(u) not run = replayable cuts whose eta(u) is not a run of G (length-0 potential violations); obs not pv: forced = the observed continuation contains a step that is not enabled in the strategy marking (outside the admitted-continuation definition), of which outcome = that step is an outcome event of mu' (applied by the enforcer without a check), bug = strictly admissible but not found (must be 0); sb0 = cuts with migrate()'s depth-0 spurious_blocks, sb0 not sr = of those, cuts without a potential spurious restriction of length <= 1 (must be 0).

| strategy | obs repl | silent analysed | pv silent | eta(u) not run | obs not pv(ALL) | forced | outcome | bug | obs not pv(H) bug | sb0 | sb0 not sr |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 21 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 2068 | 0 |
| S1 | 22 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Shortest-witness lengths (cumulative counts of cuts with a witness of at most N events beyond the cut; n = cuts with a witness):

| strategy | kind | n | <=0 | <=1 | <=2 | <=3 | <=5 | <=10 | max |
|---|---|---|---|---|---|---|---|---|---|
| S0 | pv_all | 197 | 0 | 23 | 23 | 23 | 197 | 197 | 5 |
| S0 | pv_all_repl | 197 | 0 | 23 | 23 | 23 | 197 | 197 | 5 |
| S0 | pv_h_repl | 197 | 0 | 23 | 23 | 23 | 197 | 197 | 5 |
| S0 | sr_all | 2177 | 0 | 2068 | 2177 | 2177 | 2177 | 2177 | 2 |
| S0 | sr_h | 2177 | 0 | 2068 | 2177 | 2177 | 2177 | 2177 | 2 |
| S1 | pv_all | 23 | 0 | 23 | 23 | 23 | 23 | 23 | 1 |
| S1 | pv_all_repl | 23 | 0 | 23 | 23 | 23 | 23 | 23 | 1 |
| S1 | pv_h_repl | 23 | 0 | 23 | 23 | 23 | 23 | 23 | 1 |

