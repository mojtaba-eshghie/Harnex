# Session Migration (RQ2), Exhaustive Check: Potential Violations and Potential Spurious Restrictions

Pairs analysed: 412 untimed (timed skipped: 0). Cut x strategy evaluations (migrated): 2667172; distinct (M_S, M_ref, M_G) start triples summed over upgrades: 53960. Sum of per-upgrade CPU seconds: 6869.

Columns. cuts: cut points x this strategy. migrated / quarantined: strategy status. obs: cuts at which the own suffix or the random 5-step continuation is a violation (the metric of rq3_migration.py, recomputed here per cut). pv(ALL): potential violation, graph-level adversary (any event of G'). pv(ALL) repl: the same restricted to cuts whose history replays (it translates and u is a run of G'). pv(H): potential violation when continuations use only events the new harness can produce. silent: migrated cuts that checked replay refuses (history category other than fine). hist not run: migrated cuts whose translated history u is not a run of G', so every continuation including the empty one is a violation on the new side. unjudged: migrated cuts whose history does not translate (no u; only the old side is explored). sr(ALL)/sr(H): potential spurious restriction (replayable histories only). Lengths: number of cuts whose shortest witness has at most N events beyond the cut. Violations are judged as cut_eval.py defines: old side against the session's real old history, new side against u.

## A (preserving): 217 upgrades

| strategy | cuts | migrated | quarantined | obs | pv(ALL) | pv(ALL) repl | pv(H) | pv(H) repl | silent | hist not run | unjudged | sr(ALL) | sr(H) | obs not pv(ALL) | inconclusive |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 reset | 355063 | 355063 | 0 | 16649 | 65749 | 61008 | 65749 | 61008 | 5967 | 4231 | 1736 | 310789 | 310789 | 0 | 0 |
| S1 copy-by-name | 355063 | 355063 | 0 | 12434 | 13835 | 9604 | 13835 | 9604 | 5967 | 4231 | 1736 | 6635 | 6635 | 0 | 0 |
| S2 checked replay | 355063 | 349096 | 5967 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 unchecked replay | 355063 | 355063 | 0 | 4267 | 4348 | 0 | 4348 | 0 | 5967 | 4231 | 1736 | 0 | 0 | 0 | 0 |
| S4 refuse unless identical | 355063 | 0 | 355063 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Breakdown and validation columns: obs repl = observed violations at replayable cuts; obs silent / pv silent = observed / potential violations among silent cuts; pv old side = potential violations whose shortest witness fails on the old side; legacy silent = migrated cuts the earlier version of this script called silent (history does not replay), split into trivial and analysed by its rule (cut_eval.legacy_flags); old hist not run = cuts whose real old history is not a run of G (must be 0); obs not pv: forced = the observed continuation contains a step that is not enabled in the strategy marking (outside the admitted-continuation definition), of which outcome = that step is an outcome event of mu' (applied by the enforcer without a check), bug = strictly admissible but not found (must be 0); sb0 = cuts with migrate()'s depth-0 spurious_blocks, sb0 not sr = of those, cuts without a potential spurious restriction of length <= 1 (must be 0).

| strategy | obs repl | obs silent | pv silent | pv old side | legacy silent | legacy trivial | legacy analysed | old hist not run | obs not pv(ALL) | forced | outcome | bug | obs not pv(H) bug | sb0 | sb0 not sr |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 12332 | 4317 | 4741 | 510 | 5967 | 4247 | 1720 | 0 | 0 | 0 | 0 | 0 | 0 | 277997 | 0 |
| S1 | 8203 | 4231 | 4231 | 0 | 5967 | 4247 | 1720 | 0 | 0 | 0 | 0 | 0 | 0 | 5181 | 0 |
| S2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | 0 | 4267 | 4348 | 117 | 5967 | 4247 | 1720 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

By history category (outcome code of checked replay on the cut; mutually exclusive):

| strategy | category | cuts | migrated | quarantined | silent | obs | pv(ALL) | pv(H) | pv old side | sr(ALL) | legacy silent | legacy trivial | legacy analysed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | fine | 349096 | 349096 | 0 | 0 | 12332 | 61008 | 61008 | 0 | 310789 | 0 | 0 | 0 |
| S0 | untranslatable | 1736 | 1736 | 0 | 1736 | 86 | 510 | 510 | 510 | 0 | 1736 | 16 | 1720 |
| S0 | non_replayable | 4231 | 4231 | 0 | 4231 | 4231 | 4231 | 4231 | 0 | 0 | 4231 | 4231 | 0 |
| S1 | fine | 349096 | 349096 | 0 | 0 | 8203 | 9604 | 9604 | 0 | 6635 | 0 | 0 | 0 |
| S1 | untranslatable | 1736 | 1736 | 0 | 1736 | 0 | 0 | 0 | 0 | 0 | 1736 | 16 | 1720 |
| S1 | non_replayable | 4231 | 4231 | 0 | 4231 | 4231 | 4231 | 4231 | 0 | 0 | 4231 | 4231 | 0 |
| S2 | fine | 349096 | 349096 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | untranslatable | 1736 | 0 | 1736 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | non_replayable | 4231 | 0 | 4231 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | fine | 349096 | 349096 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | untranslatable | 1736 | 1736 | 0 | 1736 | 36 | 117 | 117 | 117 | 0 | 1736 | 16 | 1720 |
| S3 | non_replayable | 4231 | 4231 | 0 | 4231 | 4231 | 4231 | 4231 | 0 | 0 | 4231 | 4231 | 0 |
| S4 | fine | 349096 | 0 | 349096 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | untranslatable | 1736 | 0 | 1736 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | non_replayable | 4231 | 0 | 4231 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Shortest-witness lengths (cumulative counts of cuts with a witness of at most N events beyond the cut; n = cuts with a witness):

| strategy | kind | n | <=0 | <=1 | <=2 | <=3 | <=5 | <=10 | max |
|---|---|---|---|---|---|---|---|---|---|
| S0 | pv_all | 65749 | 28930 | 35057 | 41087 | 41656 | 64519 | 65749 | 7 |
| S0 | pv_all_repl | 61008 | 24398 | 30500 | 36530 | 37099 | 59778 | 61008 | 7 |
| S0 | pv_h_repl | 61008 | 24398 | 30500 | 36530 | 37099 | 59778 | 61008 | 7 |
| S0 | sr_all | 310789 | 0 | 278453 | 303442 | 307160 | 310527 | 310789 | 7 |
| S0 | sr_h | 310789 | 0 | 278453 | 303442 | 307160 | 310527 | 310789 | 7 |
| S1 | pv_all | 13835 | 13190 | 13400 | 13403 | 13668 | 13810 | 13835 | 7 |
| S1 | pv_all_repl | 9604 | 8959 | 9169 | 9172 | 9437 | 9579 | 9604 | 7 |
| S1 | pv_h_repl | 9604 | 8959 | 9169 | 9172 | 9437 | 9579 | 9604 | 7 |
| S1 | sr_all | 6635 | 0 | 5181 | 5643 | 6566 | 6635 | 6635 | 5 |
| S1 | sr_h | 6635 | 0 | 5181 | 5643 | 6566 | 6635 | 6635 | 5 |
| S3 | pv_all | 4348 | 4340 | 4348 | 4348 | 4348 | 4348 | 4348 | 1 |

## B (breaking): 195 upgrades

| strategy | cuts | migrated | quarantined | obs | pv(ALL) | pv(ALL) repl | pv(H) | pv(H) repl | silent | hist not run | unjudged | sr(ALL) | sr(H) | obs not pv(ALL) | inconclusive |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 reset | 319179 | 319179 | 0 | 17921 | 132217 | 125416 | 130242 | 123441 | 23829 | 5326 | 5925 | 274664 | 272387 | 380 | 0 |
| S1 copy-by-name | 319179 | 319179 | 0 | 17226 | 96865 | 91533 | 96865 | 91533 | 23829 | 5326 | 5925 | 6669 | 6533 | 382 | 0 |
| S2 checked replay | 319179 | 295350 | 23829 | 6457 | 84626 | 84626 | 84626 | 84626 | 0 | 0 | 0 | 0 | 0 | 377 | 0 |
| S3 unchecked replay | 319179 | 319179 | 0 | 12841 | 94131 | 88684 | 93974 | 88548 | 23829 | 5326 | 5925 | 0 | 0 | 389 | 0 |
| S4 refuse unless identical | 319179 | 0 | 319179 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Breakdown and validation columns: obs repl = observed violations at replayable cuts; obs silent / pv silent = observed / potential violations among silent cuts; pv old side = potential violations whose shortest witness fails on the old side; legacy silent = migrated cuts the earlier version of this script called silent (history does not replay), split into trivial and analysed by its rule (cut_eval.legacy_flags); old hist not run = cuts whose real old history is not a run of G (must be 0); obs not pv: forced = the observed continuation contains a step that is not enabled in the strategy marking (outside the admitted-continuation definition), of which outcome = that step is an outcome event of mu' (applied by the enforcer without a check), bug = strictly admissible but not found (must be 0); sb0 = cuts with migrate()'s depth-0 spurious_blocks, sb0 not sr = of those, cuts without a potential spurious restriction of length <= 1 (must be 0).

| strategy | obs repl | obs silent | pv silent | pv old side | legacy silent | legacy trivial | legacy analysed | old hist not run | obs not pv(ALL) | forced | outcome | bug | obs not pv(H) bug | sb0 | sb0 not sr |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 12299 | 6340 | 13514 | 80541 | 11251 | 6172 | 5079 | 0 | 380 | 380 | 380 | 0 | 0 | 240956 | 0 |
| S1 | 11900 | 10763 | 11357 | 84620 | 11251 | 6172 | 5079 | 0 | 382 | 382 | 382 | 0 | 0 | 4837 | 0 |
| S2 | 6457 | 0 | 0 | 84626 | 0 | 0 | 0 | 0 | 377 | 377 | 377 | 0 | 0 | 0 | 0 |
| S3 | 7450 | 6280 | 9505 | 88805 | 11251 | 6172 | 5079 | 0 | 389 | 389 | 389 | 0 | 0 | 0 | 0 |
| S4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

By history category (outcome code of checked replay on the cut; mutually exclusive):

| strategy | category | cuts | migrated | quarantined | silent | obs | pv(ALL) | pv(H) | pv old side | sr(ALL) | legacy silent | legacy trivial | legacy analysed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | fine | 295350 | 295350 | 0 | 0 | 11581 | 118703 | 118614 | 75140 | 262654 | 0 | 0 | 0 |
| S0 | untranslatable | 1247 | 1247 | 0 | 1247 | 70 | 292 | 292 | 292 | 0 | 1247 | 468 | 779 |
| S0 | denied | 4678 | 4678 | 0 | 4678 | 226 | 1183 | 1183 | 1183 | 0 | 4678 | 378 | 4300 |
| S0 | interpretation_mismatch | 17611 | 17611 | 0 | 17611 | 5751 | 11746 | 9860 | 3926 | 12010 | 5033 | 5033 | 0 |
| S0 | non_replayable | 293 | 293 | 0 | 293 | 293 | 293 | 293 | 0 | 0 | 293 | 293 | 0 |
| S1 | fine | 295350 | 295350 | 0 | 0 | 6463 | 85508 | 85508 | 84614 | 2611 | 0 | 0 | 0 |
| S1 | untranslatable | 1247 | 1247 | 0 | 1247 | 0 | 6 | 6 | 6 | 0 | 1247 | 468 | 779 |
| S1 | denied | 4678 | 4678 | 0 | 4678 | 0 | 0 | 0 | 0 | 0 | 4678 | 378 | 4300 |
| S1 | interpretation_mismatch | 17611 | 17611 | 0 | 17611 | 10470 | 11058 | 11058 | 0 | 4058 | 5033 | 5033 | 0 |
| S1 | non_replayable | 293 | 293 | 0 | 293 | 293 | 293 | 293 | 0 | 0 | 293 | 293 | 0 |
| S2 | fine | 295350 | 295350 | 0 | 0 | 6457 | 84626 | 84626 | 84626 | 0 | 0 | 0 | 0 |
| S2 | untranslatable | 1247 | 0 | 1247 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | denied | 4678 | 0 | 4678 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | interpretation_mismatch | 17611 | 0 | 17611 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | non_replayable | 293 | 0 | 293 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | fine | 295350 | 295350 | 0 | 0 | 6561 | 84626 | 84626 | 84626 | 0 | 0 | 0 | 0 |
| S3 | untranslatable | 1247 | 1247 | 0 | 1247 | 0 | 6 | 6 | 6 | 0 | 1247 | 468 | 779 |
| S3 | denied | 4678 | 4678 | 0 | 4678 | 65 | 115 | 94 | 115 | 0 | 4678 | 378 | 4300 |
| S3 | interpretation_mismatch | 17611 | 17611 | 0 | 17611 | 5922 | 9091 | 8955 | 4058 | 0 | 5033 | 5033 | 0 |
| S3 | non_replayable | 293 | 293 | 0 | 293 | 293 | 293 | 293 | 0 | 0 | 293 | 293 | 0 |
| S4 | fine | 295350 | 0 | 295350 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | untranslatable | 1247 | 0 | 1247 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | denied | 4678 | 0 | 4678 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | interpretation_mismatch | 17611 | 0 | 17611 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | non_replayable | 293 | 0 | 293 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Shortest-witness lengths (cumulative counts of cuts with a witness of at most N events beyond the cut; n = cuts with a witness):

| strategy | kind | n | <=0 | <=1 | <=2 | <=3 | <=5 | <=10 | max |
|---|---|---|---|---|---|---|---|---|---|
| S0 | pv_all | 132217 | 20845 | 31975 | 50250 | 56409 | 111839 | 132217 | 7 |
| S0 | pv_all_repl | 125416 | 14294 | 25297 | 43509 | 49662 | 105038 | 125416 | 7 |
| S0 | pv_h_repl | 123441 | 14294 | 25283 | 43495 | 49648 | 103063 | 123441 | 7 |
| S0 | sr_all | 274664 | 0 | 241279 | 267861 | 271277 | 274502 | 274664 | 6 |
| S0 | sr_h | 272387 | 0 | 240535 | 266121 | 269162 | 272225 | 272387 | 6 |
| S1 | pv_all | 96865 | 5394 | 22926 | 43047 | 62630 | 91452 | 96865 | 7 |
| S1 | pv_all_repl | 91533 | 68 | 17598 | 37719 | 57298 | 86120 | 91533 | 7 |
| S1 | pv_h_repl | 91533 | 68 | 17598 | 37719 | 57298 | 86120 | 91533 | 7 |
| S1 | sr_all | 6669 | 960 | 4983 | 6413 | 6474 | 6669 | 6669 | 4 |
| S1 | sr_h | 6533 | 960 | 4847 | 6277 | 6338 | 6533 | 6533 | 4 |
| S2 | pv_all | 84626 | 0 | 12060 | 31878 | 50922 | 79426 | 84626 | 7 |
| S2 | pv_all_repl | 84626 | 0 | 12060 | 31878 | 50922 | 79426 | 84626 | 7 |
| S2 | pv_h_repl | 84626 | 0 | 12060 | 31878 | 50922 | 79426 | 84626 | 7 |
| S3 | pv_all | 94131 | 6286 | 19981 | 41229 | 60291 | 88931 | 94131 | 7 |
| S3 | pv_all_repl | 88684 | 960 | 14538 | 35786 | 54844 | 83484 | 88684 | 7 |
| S3 | pv_h_repl | 88548 | 960 | 14402 | 35650 | 54708 | 83348 | 88548 | 7 |

## real coding_agent/real:gh017_to_gh020 (A): 1 upgrades

| strategy | cuts | migrated | quarantined | obs | pv(ALL) | pv(ALL) repl | pv(H) | pv(H) repl | silent | hist not run | unjudged | sr(ALL) | sr(H) | obs not pv(ALL) | inconclusive |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 reset | 1727 | 1727 | 0 | 181 | 754 | 754 | 754 | 754 | 0 | 0 | 0 | 1211 | 1211 | 0 | 0 |
| S1 copy-by-name | 1727 | 1727 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 checked replay | 1727 | 1727 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 unchecked replay | 1727 | 1727 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 refuse unless identical | 1727 | 0 | 1727 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Breakdown and validation columns: obs repl = observed violations at replayable cuts; obs silent / pv silent = observed / potential violations among silent cuts; pv old side = potential violations whose shortest witness fails on the old side; legacy silent = migrated cuts the earlier version of this script called silent (history does not replay), split into trivial and analysed by its rule (cut_eval.legacy_flags); old hist not run = cuts whose real old history is not a run of G (must be 0); obs not pv: forced = the observed continuation contains a step that is not enabled in the strategy marking (outside the admitted-continuation definition), of which outcome = that step is an outcome event of mu' (applied by the enforcer without a check), bug = strictly admissible but not found (must be 0); sb0 = cuts with migrate()'s depth-0 spurious_blocks, sb0 not sr = of those, cuts without a potential spurious restriction of length <= 1 (must be 0).

| strategy | obs repl | obs silent | pv silent | pv old side | legacy silent | legacy trivial | legacy analysed | old hist not run | obs not pv(ALL) | forced | outcome | bug | obs not pv(H) bug | sb0 | sb0 not sr |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 181 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 595 | 0 |
| S1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

By history category (outcome code of checked replay on the cut; mutually exclusive):

| strategy | category | cuts | migrated | quarantined | silent | obs | pv(ALL) | pv(H) | pv old side | sr(ALL) | legacy silent | legacy trivial | legacy analysed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | fine | 1727 | 1727 | 0 | 0 | 181 | 754 | 754 | 0 | 1211 | 0 | 0 | 0 |
| S1 | fine | 1727 | 1727 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | fine | 1727 | 1727 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | fine | 1727 | 1727 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | fine | 1727 | 0 | 1727 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Shortest-witness lengths (cumulative counts of cuts with a witness of at most N events beyond the cut; n = cuts with a witness):

| strategy | kind | n | <=0 | <=1 | <=2 | <=3 | <=5 | <=10 | max |
|---|---|---|---|---|---|---|---|---|---|
| S0 | pv_all | 754 | 754 | 754 | 754 | 754 | 754 | 754 | 0 |
| S0 | pv_all_repl | 754 | 754 | 754 | 754 | 754 | 754 | 754 | 0 |
| S0 | pv_h_repl | 754 | 754 | 754 | 754 | 754 | 754 | 754 | 0 |
| S0 | sr_all | 1211 | 0 | 595 | 1036 | 1036 | 1211 | 1211 | 5 |
| S0 | sr_h | 1211 | 0 | 595 | 1036 | 1036 | 1211 | 1211 | 5 |

## real tau2_airline/real:tau1_to_tau2 (A): 1 upgrades

| strategy | cuts | migrated | quarantined | obs | pv(ALL) | pv(ALL) repl | pv(H) | pv(H) repl | silent | hist not run | unjudged | sr(ALL) | sr(H) | obs not pv(ALL) | inconclusive |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 reset | 1857 | 1857 | 0 | 101 | 1036 | 1036 | 1036 | 1036 | 0 | 0 | 0 | 1733 | 1733 | 0 | 0 |
| S1 copy-by-name | 1857 | 1857 | 0 | 116 | 122 | 122 | 122 | 122 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 checked replay | 1857 | 1857 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 unchecked replay | 1857 | 1857 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 refuse unless identical | 1857 | 0 | 1857 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Breakdown and validation columns: obs repl = observed violations at replayable cuts; obs silent / pv silent = observed / potential violations among silent cuts; pv old side = potential violations whose shortest witness fails on the old side; legacy silent = migrated cuts the earlier version of this script called silent (history does not replay), split into trivial and analysed by its rule (cut_eval.legacy_flags); old hist not run = cuts whose real old history is not a run of G (must be 0); obs not pv: forced = the observed continuation contains a step that is not enabled in the strategy marking (outside the admitted-continuation definition), of which outcome = that step is an outcome event of mu' (applied by the enforcer without a check), bug = strictly admissible but not found (must be 0); sb0 = cuts with migrate()'s depth-0 spurious_blocks, sb0 not sr = of those, cuts without a potential spurious restriction of length <= 1 (must be 0).

| strategy | obs repl | obs silent | pv silent | pv old side | legacy silent | legacy trivial | legacy analysed | old hist not run | obs not pv(ALL) | forced | outcome | bug | obs not pv(H) bug | sb0 | sb0 not sr |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 101 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1335 | 0 |
| S1 | 116 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

By history category (outcome code of checked replay on the cut; mutually exclusive):

| strategy | category | cuts | migrated | quarantined | silent | obs | pv(ALL) | pv(H) | pv old side | sr(ALL) | legacy silent | legacy trivial | legacy analysed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | fine | 1857 | 1857 | 0 | 0 | 101 | 1036 | 1036 | 0 | 1733 | 0 | 0 | 0 |
| S1 | fine | 1857 | 1857 | 0 | 0 | 116 | 122 | 122 | 0 | 0 | 0 | 0 | 0 |
| S2 | fine | 1857 | 1857 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | fine | 1857 | 1857 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | fine | 1857 | 0 | 1857 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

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

| strategy | cuts | migrated | quarantined | obs | pv(ALL) | pv(ALL) repl | pv(H) | pv(H) repl | silent | hist not run | unjudged | sr(ALL) | sr(H) | obs not pv(ALL) | inconclusive |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 reset | 2184 | 2184 | 0 | 21 | 197 | 197 | 197 | 197 | 0 | 0 | 0 | 2177 | 2177 | 0 | 0 |
| S1 copy-by-name | 2184 | 2184 | 0 | 22 | 23 | 23 | 23 | 23 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 checked replay | 2184 | 2184 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 unchecked replay | 2184 | 2184 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 refuse unless identical | 2184 | 0 | 2184 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

Breakdown and validation columns: obs repl = observed violations at replayable cuts; obs silent / pv silent = observed / potential violations among silent cuts; pv old side = potential violations whose shortest witness fails on the old side; legacy silent = migrated cuts the earlier version of this script called silent (history does not replay), split into trivial and analysed by its rule (cut_eval.legacy_flags); old hist not run = cuts whose real old history is not a run of G (must be 0); obs not pv: forced = the observed continuation contains a step that is not enabled in the strategy marking (outside the admitted-continuation definition), of which outcome = that step is an outcome event of mu' (applied by the enforcer without a check), bug = strictly admissible but not found (must be 0); sb0 = cuts with migrate()'s depth-0 spurious_blocks, sb0 not sr = of those, cuts without a potential spurious restriction of length <= 1 (must be 0).

| strategy | obs repl | obs silent | pv silent | pv old side | legacy silent | legacy trivial | legacy analysed | old hist not run | obs not pv(ALL) | forced | outcome | bug | obs not pv(H) bug | sb0 | sb0 not sr |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | 21 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 2068 | 0 |
| S1 | 22 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

By history category (outcome code of checked replay on the cut; mutually exclusive):

| strategy | category | cuts | migrated | quarantined | silent | obs | pv(ALL) | pv(H) | pv old side | sr(ALL) | legacy silent | legacy trivial | legacy analysed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S0 | fine | 2184 | 2184 | 0 | 0 | 21 | 197 | 197 | 0 | 2177 | 0 | 0 | 0 |
| S1 | fine | 2184 | 2184 | 0 | 0 | 22 | 23 | 23 | 0 | 0 | 0 | 0 | 0 |
| S2 | fine | 2184 | 2184 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S3 | fine | 2184 | 2184 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| S4 | fine | 2184 | 0 | 2184 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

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

