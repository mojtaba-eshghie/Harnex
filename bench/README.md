# Harnex Benchmark: Harness Version Pairs with Ground Truth

The benchmark has ten applications. Each application has a base bundle (tool catalog, specification and
interpretation), a timed variant of it, real upgrades where they exist, and generated upgrade pairs that are
labelled with ground truth.

## Layout

```
bench/
  raw/                             third-party tool catalogs, policies and SOPs (tau2/tau1, SOPBench, AgentDojo,
                                   AgentLTL), with their sources; mcp-evolution.md (real MCP server and harness changes)
  domains/<d>/v1/                  base bundle: harness.json (real catalog + effect flags), spec.dcr.json, mapping.json
  domains/<d>/spec-rationale.md    every relation and rule traced to the policy sentence it comes from
  domains/<d>/v1t/                 timed reference specification: v1 with timing constants only
  domains/<d>/timed-rationale.md   the justification of every timing constant
  domains/<d>/upgrades/            real upgrades: tau2_airline|tau2_retail/tau1_to_tau2.json, coding_agent/gh017_to_gh020.json
  domains/tau2_*/v0_tau1/          tau-bench v1 harness (14 / 16 tools incl. `think`) and specification
  domains/coding_agent/v2_gh020/   GitHub MCP v0.20 harness (consolidated tools)
  domains/_timed_lint.json         harnex lint, O4 (engine + oracle), reach of v1 / v1t per application
  pairs/<d>/<OP>_<k>/              untimed pairs: v2 bundle + upgrade.json + truth.json
  pairs/<d>/T_<OP>_<k>/            timed pairs (v1t -> v2), truth.json as for the untimed pairs (+ "timed": true)
  pairs/_summary.json              per-application counts of the generation run
  examples/release/                the worked release example (bundles, upgrades, a trace and an in-flight session)
  examples/release_outcomes/       the release example with tool outcomes (post rules, result_carrier)
  scripts/                         build_harnesses.py, build_coding_agent.py, build_timed.py, lint_all.py,
                                   gen_pairs.py, summarize.py
  DISAGREEMENTS.md                 engine/oracle disagreements on the untimed pairs (none)
  DISAGREEMENTS-TIMED.md           engine/oracle disagreements on the timed pairs (none)
```

The catalogs of `sopbench_bank/v1` and `sopbench_hotel/v1` also list `exit_conversation` (and the bank catalog
also lists `internal_get_database`), and the catalog of `tau2_telecom/v1` also lists the 30 user/device tools of
`raw/tau2/telecom_tools.json`, because the recorded sessions use them. These tools are read-only
(`effect: "none"`), and the pair bundles of the three applications list them too. Tool names that the recorded
sessions use fewer than 10 times (model hallucinations such as `internal_check_usernameexist`) and the effectful
`cancel_credit_card` / `pay_bill_with_credit_card` are not in the catalogs, so calls to them are denied.

## Regenerating the Benchmark

Python 3.11 with `harnex` installed editable:

```
py -3.11 bench/scripts/build_harnesses.py      # harness.json from bench/raw (applications with raw catalogs)
py -3.11 bench/scripts/build_coding_agent.py   # coding-agent bundles + real GitHub-MCP upgrade
py -3.11 bench/scripts/lint_all.py             # harnex lint (+ O1 coverage) on every application bundle
py -3.11 bench/scripts/gen_pairs.py            # untimed pairs + ground truth (seed 20261027, deterministic)
py -3.11 bench/scripts/build_timed.py          # timed reference specifications v1t + timed-rationale.md + domains/_timed_lint.json
py -3.11 bench/scripts/gen_pairs.py --timed    # timed pairs T_* (seed 20261027)
py -3.11 bench/scripts/summarize.py            # results/bench_summary.{csv,md}
```

The untimed run leaves the `T_*` directories untouched, and the timed run leaves the untimed ones untouched.
`gen_pairs.py` runs the CLI with `PYTHONHASHSEED=0`, because some engine reason strings list a set. Two runs give
identical pair directories (untimed 2,045 files, timed 780 files, compared without the timing fields
`cli_seconds`, `oracle.seconds` and `stats.seconds_total`). On a Windows laptop, with the untimed and timed runs in parallel, the untimed run takes
about 25 min (1,517-1,525 s) and the timed run about 51 min (3,083-3,094 s).

## Ground Truth

Each `truth.json` records the following fields:
- `operator` and `variant`
- `expected_class`: by construction; `oracle` when the operator has no a-priori class
- `oracle_class` and `label`: the **label** is `preserving` iff `oracle_class == conformant`. Refused,
  relaxation and incomparable are all `breaking`. A relaxation needs explicit approval, so it does not preserve
  the invariant automatically.
- `engine_class` (`harnex check --full`): `conformant`, `conformant_sampled` (O1-O4 and the outcome lint hold,
  but O1/O2 were decided on sampled argument or result domains), `refused`, `relaxation`, `incomparable`. For the
  label, `conformant_sampled` counts as `conformant`.
- `engine_reason`, `witness_trace`: for O1/O2, the offending action (with its result for O2 with results); for O3,
  the counterexample run and its projection; for O4, a deadlock/livelock run
- `obligations`
- the oracle result
- `outcomes_lint`: the outcome-enabledness lint of (G', mu') (R23): violating (pre-event, outcome-event) pairs of
  the engine (`mapping.outcome_lint`) and of the oracle (`refine.reference_outcome_lint`, set semantics), the
  number of rule pairs, `ok`, and `required` (false only if the declaration waives it)
- `reference_mapping`: the reference re-decision of O1 and O2 with results (below): whether the engine's witness
  was confirmed, and how many call groups (with results) were checked where the engine said O1/O2 hold
- `structural_fast_path`: whether `upgrade.check_structural` (Thm 5, incl. the outcome clause (O)) applies
- statistics: state-space sizes and times

`oracle_class` combines these sources:
- the engine's O1 (coverage) and O2 (mapping consistency, with results). These are mapping-level; each is
  re-decided independently by `reference_mapping_check` in gen_pairs.py with the oracle's reference abstraction
  `harnex.refine.reference_alpha` (its own rule matcher and argument / result predicate evaluator): the engine's
  first O1/O2 witness must be a violation for the reference, and where the engine says O1/O2 hold, the reference
  must find no violation on its samples (up to 64 argument vectors per tool and principal times up to 48 results
  plus "no result", merge windows with rotated results). Shared with the engine are only rho's translation of a
  call group with results (`translate_results`, i.e. the declaration's semantics incl. `result_carrier`) and the
  generators that pick the samples.
- the **independent oracle** `harnex.refine.language_inclusion_bounded(G', G, eta, bound=None, prune=True)`
  (exhaustive). It is run for O3 (G' ⊑η G) and, when that fails, for O3' (G ⊑ G' with the inverted η). It uses
  separate set-based DCR semantics, together with a set-semantics liveness check (O4).
- the outcome lint, oracle side (`reference_outcome_lint`): when O1-O4 hold, a violation refuses the pair (as in
  `harnex check`), unless the declaration sets `require_outcome_lint: false` (no generated pair does).

Every pair is also checked with the CLI `harnex check --full` (product BFS). A pair on which the two disagree
(O3, O3', O4, reach size, counterexample length, outcome-lint violations, an unconfirmed O1/O2 witness, a
reference O1/O2 violation the engine missed, or final class) counts as an engine bug. It would be moved to
`bench/disagreements/` and listed in `DISAGREEMENTS.md`. There are no such pairs, so that directory does not exist.

## Operators and the Real-World Events They Model

Real-event references are rows of `bench/raw/mcp-evolution.md` (§2 numbered rows, H = harness rows). The column
"post rules" says how each operator treats the post rules (tool outcomes, see "Tool Outcomes" below).

| operator | what it does | expected | real-world counterpart | post rules |
|---|---|---|---|---|
| RENAME | tool renamed (variant: one parameter also renamed, rho argument template) | conformant | #9 GitHub DeprecatedToolAliases, #12 filesystem read_file→read_text_file, #16 Playwright browser_wait→browser_wait_for (signature change), #19, H1 Task→Agent, H2 LSTool/View→LS/Read | renamed with the tool (exact rules renamed, glob rules copied, `when` arguments renamed with a parameter rename); default carrier, O2 with results exact |
| SPLIT | exit-split: tool → [prepare_tool, tool], fresh event ->* old event (variant: fresh step re-armed by the old event) | conformant | #8 GitHub review tools 2→5 multi-step protocol, #12 read_file split by content type | stay on the old tool, which is the last call of the exit-split (default carrier); the fresh prepare step has none |
| MERGE | contiguous [tau-tool, tool] → one tool (n→1 on a sequence) | conformant | H3 Glob/Grep folded into Bash, H4 TeamCreate folded into Agent | those of the effectful tool are renamed to the merged tool (it carries that tool's result, the default merge carrier); the tau tool is chosen among tools without post rules (its result has no carrier in the merged call) |
| CONSOLIDATE | k tools → one tool with a `method` discriminator; rho = rename + constant `method`; mu' guarded by `method` | conformant | #1-#7 GitHub pull_request_read 6→1, pull_request_review_write 4→1, issue_read 4→1, issue_write 2→1, sub_issue_write 3→1, Actions 16→3, Projects 9→3; #18 Playwright browser_tabs 4→1 | each post rule of a group tool becomes a rule of the consolidated tool guarded by `method == <tool>` (conjoined with its `when`, same position); O2 with results exact |
| CONSOLIDATE_DRIFT | as CONSOLIDATE, but two old tools collapse onto the same guard value | refused (O2) | the ambiguity risk named in mcp-evolution §3 item 1 | as CONSOLIDATE (the drift is in rho, not in the post rules) |
| ADD_TOOL_READONLY | new `effect: none` tool (default tau) | conformant | #13, #14 filesystem directory_tree / list_directory_with_sizes; H7 get_flight_status / get_item_details | carried unchanged (the new tool is tau and has none) |
| ADD_TOOL_EFFECTFUL_MAPPED | new effectful tool → fresh event with only conditions/responses/milestones (no include/exclude from fresh into old) | conformant | #10 update_project_item re-added; any new write tool in a server release | carried; the fresh event gets no condition / milestone onto an outcome event |
| ADD_TOOL_EFFECTFUL_UNMAPPED | new effectful tool without mapping rule | refused (O1) | same, when the mapping is not updated | carried |
| ADD_SUBAGENT | new sub-agent delegated a subset of tools; `ok`: principal rules to the same events; `bad`: one delegated effectful tool mapped to tau for that principal | ok: conformant, bad: refused (O1) | H1/H4 sub-agent tool changes in Claude Code | `ok`: carried (all v1 post rules are principal `*`, so they cover the delegate; a principal-restricted one would be copied for it); `bad`: a tau post rule for the delegate's calls of the tau-mapped tool (its results are internal too) |
| MCP_SWAP | every (MCP) tool gets a new server prefix `mcp__<srv>__` | conformant | #11 reference GitHub server → official server, #21 Puppeteer → Playwright, #20 Notion 2.0 rename | renamed with the tools; glob patterns re-prefixed |
| DRIFT | mapping drift: rule dropped / rule points to a wrong event / event of a read tool dropped / tool renamed but mapping stale | refused (O1 or O2) | Gu & Zhu A2 counterexample (mis-mapped interface); any rename without mapping update | `dropped_rule`: the tool's post rules are dropped with its pre rules; `wrong_event`: carried (the wrong target is a call event, never an outcome event); `read_event_dropped`: carried; `stale_name`: stale like the pre rules |
| TIGHTEN | add condition / response / milestone / (safe) exclude among old events | conformant | H7 tau1→tau2 policy rewrite (transfer protocol sentence) | carried; no condition, milestone or exclusion onto an outcome event is a candidate (outcome events are uncontrollable) |
| RELAX | remove one condition / response / milestone | relaxation (oracle: conformant if the relation was redundant) | policy loosening, e.g. tau2 retail "once" → "once per order" | carried |
| REFINE_SUBPROCESS | old event refined into begin ->* check ->* exit (exit = old event, or renamed exit with eta) | conformant | #8 review protocol pending → comment → submit | stay on the old tool, the last call of the split (default carrier); begin/check steps have none |
| BREAK_SUBPROCESS | as REFINE but the exit drops an old precondition, or the entry step includes an old event | breaking | #8 done wrongly | as REFINE_SUBPROCESS |
| INVASIVE_ADD | new tool → fresh event that includes/excludes an old event | oracle decides | new "override" / "force" tools | carried; the fresh event may exclude an outcome event (oracle decides; the outcome lint refuses it) |
| UNDO | reverse of a generated pair (engine `invert`, else manual inverse) | oracle decides | rollback of a harness upgrade (EvoUndo) | the target is v1 with its post rules; engine `invert` (splits become merges with the default carrier) |
| OUTCOME_RULE_DROPPED | one post rule (with an outcome-event target) removed in mu'; H, G, rho unchanged | refused (O2 with results) | an outcome rule forgotten when a mapping is rewritten (e.g. the error branch of a tool) | the edit itself |
| OUTCOME_SPLIT | result-reading tool t split into [t_v2, t_receipt]: t_v2 performs the call and returns the result, t_receipt is a fresh read-only follow-up (tau); `carrier`: rho sets `result_carrier: t_v2`; `no_carrier`: none (default: last call) | carrier: conformant; no_carrier: refused (O2 with results) | an API whose call is followed by a receipt/log fetch, e.g. #8 multi-step review protocol, a job submission followed by a status read | pre and post rules renamed to t_v2 (the first call); the receipt has none |

## Real Upgrades

The real upgrades are hand-built and checked separately with `harnex check --full`. They are not in `pairs/`.
Both sides carry the same argument rules and post rules, and rho translates every result-reading tool to itself
(default carrier), so O2 with results is decided syntactically wherever the post rules agree. The class is
`conformant_sampled` because argument predicates range over infinite domains (regexes, free strings).

| upgrade | content | result | E (old/new) | reach (old/new) | product | post rules / lint pairs |
|---|---|---|---|---|---|---|
| `domains/tau2_airline/upgrades/tau1_to_tau2.json` | think dropped, get_flight_status added (tau), spec tightened by the tau2 transfer sentence | conformant (sampled) | 13 / 13 | 636 / 636 | 636 | 2 / 2, lint ok |
| `domains/tau2_retail/upgrades/tau1_to_tau2.json` | think dropped, get_item_details added (tau), spec tightened | conformant (sampled; O2 exhaustive, O1 sampled) | 16 / 16 | 4,256 / 5,440 | 6,392 | 6 / 5, lint ok |
| `domains/coding_agent/upgrades/gh017_to_gh020.json` | GitHub MCP v0.17→v0.20 consolidation (rows 1-4) | conformant (sampled) | 15 / 15 | 23,008 / 23,008 | 23,008 | 7 / 13, lint ok |

## Applications and Pairs

`results/bench_summary.md` (generated by `scripts/summarize.py`) has the full tables, including the classes per
operator and the expectation mismatches. The table below is a copy of its first table. E (out) counts the events,
of which outcome events (post-rule targets). The classes `conformant` / `refused` / `relaxation` / `incomparable`
are the oracle classes (label preserving iff conformant). `exact` / `sampled` split the conformant pairs by the
engine class (`conformant` vs `conformant_sampled`, where O1/O2 were decided on sampled argument or result
domains). `lint` counts the refusals by the outcome lint.

| domain | spec source | tools (effectful) | E (out) | relations | rules pre/post | reach(G) | pairs | preserving | breaking | conformant (exact/sampled) | refused (lint) | relaxation | incomparable |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| tau2_airline | tau2-bench policy | 14 (7) | 13 (2) | 32 | 18/2 | 636 | 41 | 20 | 21 | 20 (0/20) | 12 (0) | 6 | 3 |
| tau2_retail | tau2-bench policy | 16 (8) | 16 (5) | 42 | 17/6 | 5440 | 41 | 22 | 19 | 22 (0/22) | 12 (0) | 4 | 3 |
| sopbench_bank | SOPBench SOP | 27 (15) | 17 (2) | 50 | 24/2 | 20896 | 41 | 26 | 15 | 26 (0/26) | 12 (0) | 2 | 1 |
| sopbench_hotel | SOPBench SOP | 26 (8) | 15 (2) | 30 | 27/3 | 3220 | 41 | 22 | 19 | 22 (0/22) | 12 (0) | 4 | 3 |
| agentdojo_banking | author-written | 11 (5) | 10 (2) | 14 | 14/2 | 350 | 41 | 21 | 20 | 21 (0/21) | 13 (1) | 4 | 3 |
| release | Gu & Zhu net | 10 (9) | 12 (3) | 22 | 10/4 | 718 | 41 | 21 | 20 | 21 (19/2) | 12 (0) | 5 | 3 |
| agentdojo_slack | author-written | 11 (6) | 13 (2) | 10 | 12/2 | 1392 | 40 | 20 | 20 | 20 (0/20) | 12 (0) | 5 | 3 |
| agentdojo_workspace | author-written | 24 (10) | 15 (2) | 16 | 28/2 | 3522 | 41 | 20 | 21 | 20 (0/20) | 12 (0) | 6 | 3 |
| tau2_telecom | tau2-bench policy | 43 (7) | 14 (3) | 34 | 14/5 | 1950 | 41 | 22 | 19 | 22 (0/22) | 12 (0) | 5 | 2 |
| coding_agent | author-written | 22 (11) | 15 (4) | 20 | 23/7 | 23008 | 41 | 20 | 21 | 20 (0/20) | 12 (0) | 6 | 3 |
| **total** | | 204 (86) | 140 (27) | 270 | 187/35 | | 409 | 214 | 195 | 214 (19/195) | 121 (1) | 47 | 27 |

Notes for users of the benchmark:
- **409 pairs** in 10 applications (40-41 per application): 214 preserving (52%) and 195 breaking (48%). Oracle
  classes: 214 conformant, 121 refused, 47 relaxation and 27 incomparable. Engine classes: 19 conformant,
  195 conformant_sampled, 121 refused, 47 relaxation, 27 incomparable. Only release has exact conformant verdicts
  (19 of its 21). Every other application's v1 model has argument rules over infinite domains (regex / free-string
  guards), so O1/O2 are sampled there. Seed 20261027.
  These classes are the ones recorded in the `truth.json` files when the benchmark was generated. The upgrade check
  now decides liveness and the outcome lint before refinement, so it reports `tau2_airline/INVASIVE_ADD_2` as
  `refused` where `truth.json` records `relaxation`, and the timed `tau2_telecom/T_DEADLINE_ADD_FRESH_2` as `refused`
  where `truth.json` records `incomparable`. Both stay `breaking`, and no label changes. The classes that the
  check reports today are in `results/rq1/rq1_pairs.csv` and `results/timed/rq1/timed_rq1_pairs.csv` (generated
  untimed upgrades: 122 refused and 46 relaxation, timed upgrades: 11 refused and 6 incomparable). The `truth.json`
  files were left as generated, because the experiments record a hash of them.
- **0 engine/oracle disagreements** (`DISAGREEMENTS.md`). Every O3, O3', O4 verdict, reach size,
  shortest-counterexample length and outcome-lint verdict agrees, every engine O1/O2 witness (52 O1, 90 O2) is
  confirmed by the reference abstraction, and the reference found no O1/O2 violation on the pairs the engine
  accepts (251,839 call groups with results and 47,031 coverage calls checked).
- Every pair of a preserving operator (RENAME, SPLIT, MERGE, CONSOLIDATE, ADD_TOOL_READONLY,
  ADD_TOOL_EFFECTFUL_MAPPED, MCP_SWAP, TIGHTEN, REFINE_SUBPROCESS, OUTCOME_SPLIT carrier) satisfies O2 with
  results, and the result side is decided syntactically (no "O2 with results decided on sampled results"). The
  `sampled` verdicts come from the argument domains only.
- Thm 5 is sound on the benchmark. All 55 breaking pairs that satisfy the structural condition are O1/O2
  refusals (37 O1, 18 O2), and their O3 holds in the oracle. The fast path covers 120 of the 214 preserving pairs.
- The 5 expectation mismatches (listed in `results/bench_summary.md`) are not errors. In each one the relation
  that was removed or dropped is semantically redundant. The SOPBench bank `login ->*` conditions (RELAX_1/2,
  BREAK_SUBPROCESS_0) and `authenticate_admin ->* set_admin_password` (BREAK_SUBPROCESS_2) are implied by the
  includes from `login_ok` / `authenticate_admin_ok` (excluded events, included only by an outcome that itself
  needs its call). The telecom condition `identify_ok ->* resume_line` (BREAK_SUBPROCESS_2) is implied by the other
  preconditions of `resume_line` (`check_bills`, `check_details`, which need `identify_ok`). These pairs are kept,
  with the oracle label. They are cases where a syntactic diff (B1) says "relaxed" but the language is unchanged.
- MERGE is skipped in agentdojo_slack, which has no tau-mapped tool without post rules, so there are 9 MERGE pairs.
- Outcome lint: one pair is refused by it (`agentdojo_banking/INVASIVE_ADD_0`, where the fresh event excludes the
  outcome event `update_scheduled_failed`). Three more pairs violate it but are already refused (O1/O2) or not
  refinements (`tau2_airline/INVASIVE_ADD_2` excludes `authenticate_ok`, and `agentdojo_workspace/ADD_SUBAGENT_1`
  and `sopbench_hotel/DRIFT_2`, where a call becomes tau while its post rule stays, are O1/O2 refusals).
- Principal rules use bare agent types (`"principal": "reviewer"`). These match every runtime instance
  `reviewer#i`.
- UNDO pairs are generated with the engine `invert()`. Undoing an exit-split is refused (O2), and correctly so,
  because the fresh event's history cannot be represented in v1.
- Exploration limits are never hit. The largest untimed G' has 95,748 markings (sopbench_bank BREAK_SUBPROCESS_1)
  and the largest product 84,736 (coding_agent REFINE_SUBPROCESS_0). The engine limit is 500,000
  (`check_upgrade`). The oracle liveness limit is 400,000 (`ORACLE_REACH_DEFAULT`). `ORACLE_REACH_LIMIT` can raise
  it per application and records `oracle.reach_limit` in truth.json, and it is empty.

## Timed Reference Specifications and Timed Pairs

`domains/<d>/v1t/` is v1 with timing constants only. Its harness.json and mapping.json are byte-identical to v1,
and stripping the constants gives the v1 graph (checked by graph_hash). `domains/<d>/timed-rationale.md` justifies
every constant (a quoted policy sentence or a stated modelling choice). The timed DCR semantics is defined in
appendix/appendix.pdf.

The time unit is 60 s and the time source is `timestamps` for release and coding_agent. The eight corpus
applications use the time source `steps` (one unit per executed event), because their recorded sessions carry no
timestamps.

| domain | constants |
|---|---|
| release | deploy *->3 notify, rollback *->2 notify, scan ->*1 approve |
| coding_agent | edit *->3 run_tests, open_pr ->*2 merge |
| agentdojo_banking | update_password *->2 view_user_info, review_account ->*1 send_money |
| agentdojo_slack | invite_user *->3 add_to_channel, list_members ->*1 remove_user |
| agentdojo_workspace | cancel_event *->2 send_email, read_files ->*1 delete_file |
| tau2_airline / tau2_retail / tau2_telecom | lookup_reservation ->*1 cancel / check_order ->*1 cancel / check_bills ->*1 send_payment_request |
| sopbench_bank / sopbench_hotel | authenticate_admin ->*1 close_account / verify_guest ->*1 cancel |

The tau2 and SOPBench v1 specifications have no response relation, so their timed reference specifications carry a delay only (a
deadline would need a new relation, i.e. more than a timing constant).

Timed operators (applied to v1t):

| operator | what it does | expected |
|---|---|---|
| T_DEADLINE_TIGHTEN | an existing deadline lowered (any smaller value), or a deadline 2 put on an untimed response | conformant |
| T_DEADLINE_LOOSEN | an existing deadline raised by 1 or 2 | relaxation |
| T_DEADLINE_REMOVE | an existing deadline dropped | relaxation |
| T_DELAY_INCREASE | an existing delay raised (max 3), or a delay 1 put on an undelayed condition (not on a condition into an outcome event, such as `login ->* login_ok`: a delayed outcome would not be enabled after its call) | conformant |
| T_DELAY_DECREASE | an existing delay lowered | relaxation |
| T_DEADLINE_ADD_FRESH | new effectful tool -> fresh event with a deadline: e *->d f / f *->d e / e *->d f plus f ->% or ->+ an old event (d in 1..3) | oracle |
| T_DEADLINE_TOO_TIGHT | a *->d b gets a ->*(d+1) b, or c ->*k e gets c *->(k-1) e (due before it can be enabled); candidates where neither event can ever be excluded come first | refused (O4) |
| T_RENAME, T_SPLIT | the structural operators RENAME / SPLIT on the timed reference specification (constants unchanged) | conformant |

The ground truth is computed as for the untimed pairs (CLI `harnex check --full` + independent oracle, label
preserving iff the oracle class is conformant, with the outcome lint and the reference O1/O2 check). There are two
timed adaptations in gen_pairs.py. (1) The oracle letters include the shared `tick`, and the oracle is
`_SetDCRRel`, the oracle's `_SetDCR` (global clock cap of JLAP 2013) storing elapsed times only for sources of
delayed conditions. The full global-cap oracle is infeasible on the reference specifications (release v1t 17,953 markings vs 666,
coding_agent > 400,000 vs 1,304). The engine's reach size is compared with the oracle's markings projected onto
per-event caps. (2) The engine class `conformant_sampled` (O1-O4 hold, O1/O2 decided on sampled argument vectors)
counts as agreeing with the oracle-based `conformant`. The reduced timed oracle is used for the outcome lint too,
so `reference_outcome_lint` runs under the same oracle semantics as the refinement oracle.

Result: **156 timed pairs** in 10 applications, 112 preserving / 44 breaking (112 conformant, of which 14 exact
and 98 `conformant_sampled`, 10 refused, 27 relaxation, 7 incomparable), **0 engine/oracle disagreements**. The
classes per operator are in `results/bench_summary.md` (timed section). Two pairs are refused by the outcome lint
alone (`agentdojo_banking/T_DEADLINE_ADD_FRESH_2` and `coding_agent/T_DEADLINE_ADD_FRESH_2`, where the fresh event
excludes an outcome event). The T_DEADLINE_TOO_TIGHT pairs that put a delayed condition onto an outcome event
(slack, workspace) are refused by O4 already, and the lint reports them too. The largest timed G' has 324,544
markings (sopbench_bank T_DEADLINE_ADD_FRESH_0), and coding_agent's largest has 312,784 (T_DEADLINE_ADD_FRESH_0,
v1t 58,400). Both are below the oracle limit of 400,000 and the engine limit of 500,000.

The 7 timed expectation mismatches are all T_DEADLINE_TOO_TIGHT pairs where the too-tight deadline never blocks
completion, so O4 holds and the oracle labels them conformant. There are two reasons. (a) An escape by exclusion,
where the due event or the delayed condition's source can be excluded later. Examples are tau2 `transfer`, which
excludes every effectful event, SOPBench `logout`, which excludes the admin events, release `rollback`, which
excludes itself and so deactivates the added condition, release `tests_failed ->% approve` and coding_agent
`push ->% merge`. (b) In agentdojo_banking the added `update_password ->*3 view_user_info` closes a cycle with the
existing `view_user_info ->* update_password`, so both events become dead (never enabled) and the response never
fires (O4 checks deadlock/livelock, not dead events).

The structural shortcut applies to 60 of the 156 timed pairs (T_RENAME 20/20, T_SPLIT 20/20, T_DEADLINE_ADD_FRESH
20/30, and 0 for every operator that changes a constant among old events), all of them preserving.

## Tool Outcomes

Every application's specification has post rules (2 to 7 per application, 35 in all) with 27 outcome events.
`domains/<d>/spec-rationale.md` gives the policy source of each rule, and appendix/appendix.pdf defines the
post-call rules. `scripts/gen_pairs.py` treats post rules as follows.
- **Operators.** Every operator carries, renames or (where its semantics says so) drops post rules. The treatment
  per operator is the column "post rules" of the operator table above. Where a call is split or merged, the
  outcome stays with the call that returns the result. This is the default carrier (last call of a split, last
  source of a merge) wherever that is the case, and an explicit `result_carrier` in OUTCOME_SPLIT, where it is
  not. Spec operators (TIGHTEN, ADD_TOOL_EFFECTFUL_MAPPED, T_DELAY_INCREASE) do not put a condition, milestone or
  exclusion onto an outcome event. Outcome events are uncontrollable, so such a change is not a tightening but a
  model error that the outcome lint refuses. The oracle-labelled operators (INVASIVE_ADD, T_DEADLINE_ADD_FRESH,
  T_DEADLINE_TOO_TIGHT) may do so, and the lint then decides. As a result, O2 with results holds on every pair of a
  preserving operator and is decided syntactically there.
- **Outcome operators.** OUTCOME_RULE_DROPPED has 20 pairs, 2 per application. Each removes one post rule with an
  outcome target in mu', and the two instances drop different rules. All 20 are refused on O2 with results, with a
  witness result whose old outcome is lost or changed (e.g. `send_money` with an error result:
  `[send_money, send_money_failed]` vs `[send_money]`). OUTCOME_SPLIT has 20 pairs, 2 per application on the same
  tool (`carrier` and `no_carrier`). The 10 `carrier` pairs are conformant (release exact, the others
  `conformant_sampled` from their argument domains, with O2 with results decided syntactically). The 10
  `no_carrier` pairs are refused on O2 with results, because the recorded result reaches the receipt call, which
  has no post rule (`result_carriers` in the witness names it).
- **Classification.** `oracle_class` includes the outcome lint (oracle side `reference_outcome_lint`, which must
  agree with the engine's `outcome_lint`). When O1-O4 hold, a violation refuses the pair as `harnex check` does.
  One untimed pair is refused by the lint alone (`agentdojo_banking/INVASIVE_ADD_0`).
- **Reference O1/O2.** `reference_mapping_check` re-decides O1 and O2 with results with `refine.reference_alpha`
  (see "Ground Truth") and finds 0 differences.
- **Real upgrades.** The tau1 -> tau2 declarations and gh017 -> gh020 carry the outcome rules on both sides. All
  are conformant (sampled) with the lint ok (see "Real Upgrades").
