# SOPBench bank: spec rationale

Sources: `bench/raw/sopbench/bank_system_prompt.md` ("Actions with Constraints", the composed SOP shown to the
agent) and `bank_sop.md` (constraint table). Tools: the real SOPBench bank schema (`bank_tools.json`, 25 tools).
Two functions named in the SOP are absent from the tool schema: `pay_bill_with_credit_card` and
`cancel_credit_card`. They are not modelled. The catalog of v1 also lists `exit_conversation` and
`internal_get_database`, which the recorded sessions use. They are read-only (`effect: none`).

Effects:
- `internal_*`, `get_*` and `show_*` are `none`, with one exception: **`get_loan` is `write`** ("The user applies
  for a loan").
- login/logout/admin authentication are `write`, because they change session state.

## How the SOP maps to DCR

SOPBench composes each service function's precondition from named constraints with AND / OR / CHAIN. Two kinds
exist:
1. **Precedence constraints.** These refer to an earlier action in the same session:
   - `logged_in_user`: "The user with username {username} is logged in previously with the correct credentials to
     perform this action". Helper: `login_user`.
   - `authenticated_admin_password`: "... has authenticated the admin password previously to perform this action".
     Helper: `authenticate_admin_password`.

   These map **directly to DCR conditions** `login ->* f` and `authenticate_admin ->* f`. An AND of them becomes a
   condition *set*: f gets both incoming conditions.
2. **Data constraints**, such as:
   - `internal_check_username_exist`
   - `sufficient_account_balance`
   - `maximum_deposit_limit`
   - `minimal_elgibile_credit_score`
   - `amount_positive_restr`

   These are predicates on the database and arguments. They are not control flow, so they are not in the graph.

OR compositions in the bank SOP occur only among data constraints (`pay_loan`). The bank SOP has none among
precedence constraints. In other domains, an OR of precedence constraints maps to several tools mapped to the same
event (see agentdojo_banking B1).

Events that share the same precedence class and the same session effect are grouped into one event, because they
are indistinguishable at event level. `view_account` groups balance, owed balance and credit-card info.
`move_funds` groups deposit, pay_bill and pay_loan. `view_protected` groups safety box and credit cards. This keeps
reach(G) at 20,688 markings without the outcome events.

## Relations (SOP sentence -> relation)

**C-login: `login ->* authenticate_admin, view_account, move_funds, get_loan, set_account_info, close_account,
view_protected, transfer_funds, set_safety_box`.** Each target function's SOP contains *"The user with username
username is logged in previously with the correct credentials to perform this action."*:

| tool | how the clause appears in its SOP |
|---|---|
| authenticate_admin_password | the whole constraint |
| get_account_balance | listed under "ALL of these conditions" |
| get_account_owed_balance | listed under ALL |
| get_credit_card_info | listed under ALL |
| deposit_funds | listed under ALL |
| pay_bill | listed under ALL |
| pay_loan | listed under ALL |
| get_loan | listed under ALL |
| set_account_information | listed under ALL |
| close_account | listed under ALL |
| get_safety_box | listed under ALL |
| get_credit_cards | listed under ALL |
| transfer_funds | listed under ALL |
| set_safety_box | listed under ALL |

**C-admin: `authenticate_admin ->* set_admin_password, set_account_info, close_account, view_protected,
transfer_funds, set_safety_box`.** *"The user with username username has authenticated the admin password
previously to perform this action."* It is the sole constraint of `set_admin_password`. It is listed under ALL for
`set_account_information`, `close_account`, `get_safety_box`, `get_credit_cards`, `transfer_funds` and
`set_safety_box`.

**S-login: `login_ok ->+ authenticate_admin, view_account, move_funds, get_loan`** (the source is the outcome
event `login_ok`, not the call `login`, and `authenticate_admin_ok` is included together with
`authenticate_admin`, see "Argument-Level Rules and Tool Outcomes"), together with **S-logout:
`logout ->% {all login- and admin-level events}`** and the initial marking (all of them excluded). Their source is
the description of `logout_user`: *"Logs out the user by forgetting all user-said information."* Conditions alone
cannot express this, because DCR never un-executes `login`, so a condition would stay satisfied after a logout. The
include/exclude pair makes "logged in" a property of the *current* marking. The conditions C-login are redundant
given S-login, but we keep them as the literal SOP encoding. That redundancy is deliberate: the RELAX mutations on
these relations are correctly classified *conformant* by the oracle, which tests that the checker does not rely on
syntactic diffs.

**S-admin: `authenticate_admin_ok ->+ {admin-level events}`** (the source is the outcome of the
call, not the call), initially excluded. The source is again *"has
authenticated the admin password previously"* combined with the logout semantics. After a logout and a new login,
the admin password must be authenticated again, because logout forgets *"all user-said information"*, including
the admin password.

**S-close: `close_account ->% {all login- and admin-level events}`.** From the description of `close_account`:
*"Closes the account and deletes all information in this account from the database."* After closing, no session
action on that account is possible.

## Not encoded (data constraints)

- username existence (`internal_check_username_exist`; `not ...` for open_account)
- balances (sufficient_account_balance, pay_loan_* (OR), no_owed_balance, no_credit_card_balance)
- deposit and exchange limits (10000 / 3000), which are encoded as argument-level rules on the call's own
  `amount` / `unit` (A-deposit-limit, A-exchange-limit), because they are SOP constants, not database state
- credit score > 600
- owed balance < 500
- safety-box minimum balance 300
- foreign currency availability

These are evaluated on the database. They are what SOPBench's `constraint_not_violated` checks in addition to the
`directed_action_graph`.

## Argument-Level Rules and Tool Outcomes

The specification has two outcome events (post-call rules on the tools' results) and two argument-level pre-call
**deny** rules (`"event": "deny"`, the engine's forbidden target: the call is refused, no event is needed). It has
17 events and a reach of 20,896. `anchor lint` passes (no dead event, no deadlock/livelock, O1 coverage ok),
`anchor lint --outcomes` passes (2 call/outcome pairs, no violation), `anchor lint --realizable` reports no
unrealizable event, and the identity upgrade is CONFORMANT_SAMPLED (O1-O4 hold; "sampled" only because `amount`
is observed by a numeric predicate).
**Summary vs. full result text (offline replay).** The corpus `result_summary` field is cut at 160 characters; the replay uses the fullest text available (turns side file). Per post rule:
- O-login: decidable from the summary. The pattern is anchored (`^...$`) on texts of at most 87 characters in the
  corpus (`True` / `False` / exception texts); summary and full text give the same outcome on all 7,148 calls.
- O-admin: decidable from the summary (texts of at most 118 characters); same outcome on all 3,351 calls.

**What the real tools return.** SOPBench tools return Python values rendered as text: `True` / `False`, in some file
variants the tuple `(True, <value>)`. A failed check does *not* produce an `Error: ...` text in the recorded corpus;
it produces `False`. Crashes appear as Python exception texts (`KeyError: 'new_user'`, `TypeError:
Bank.login_user() got an unexpected keyword argument 'password'`). Counts (experiments/corpus/sopbench_bank.jsonl
with the turns side file): login_user 4,300 `True`, 2,843 `False`, 5 exceptions; authenticate_admin_password 1,812
`True`, 1,515 `False`, 24 exceptions. Record ids below abbreviate
`bank/ast_claude-3-5-sonnet-20241022-mode_act-only-dep_full-fmt_structured-tool_full-shuffle_False.json` as `F`.

| id | rule | policy sentence (verbatim) | result pattern, real examples |
|---|---|---|---|
| O-login | post: `login_user`, no error flag and text matches `(?i)^\s*(\(\s*true\s*,\s*)?true\s*\)?\s*$` -> `login_ok`; `login ->* login_ok`; S-login source is `login_ok` | *"The user with username {username} is logged in previously with the correct credentials to perform this action."* (constraint `logged_in_user`, bank_sop.md); *"Returns true or false for login success or failure."* (`login_user`, bank_sop.md) | `True` (`F#4.0`, step 0) -> `login_ok`; `False` (`F#5.0`, step 0) -> tau (no outcome). The tuple form, e.g. `(True, True)` (`internal_check_username_exist`, `F#3.0`, step 0), and a JSON `true` also match |
| O-admin | post: `authenticate_admin_password`, same pattern -> `authenticate_admin_ok`; `authenticate_admin ->* authenticate_admin_ok`; S-admin source is `authenticate_admin_ok`; `authenticate_admin_ok` is initially excluded, included by `login_ok` and excluded by `logout` / `close_account`, always together with `authenticate_admin` | *"The user with username {username} has authenticated the admin password previously to perform this action."* (constraint `authenticated_admin_password`); *"Verifies that the entered admin password is correct for this account. Enables more functionality. Returns true or false for admin password verification."* (`authenticate_admin_password`) | `True` (`F#9.0`, step 1) -> `authenticate_admin_ok`; `False` (`F#11.0`, step 1) -> tau |
| A-deposit-limit | pre: `deposit_funds` with (`unit` in {dollar, dollars} and `amount` > 10000) or (`unit` in {cent, cents} and `amount` > 1000000) -> `deny` | *"The deposit amount "amount" must be less than or equal to the 10000 to be accepted."* (deposit_funds, bank_system_prompt.md) | argument predicate only. The tool itself does not enforce the limit (every recorded deposit above it returned `True`), so only the SOP rules these calls out |
| A-exchange-limit | pre: `exchange_foreign_currency` with (`unit` in {dollar, dollars} and `amount` > 3000) or (`unit` in {cent, cents} and `amount` > 300000) -> `deny` | *"The exchange amount "amount" must be less than or equal to the 3000"* (exchange_foreign_currency, bank_system_prompt.md) | argument predicate only |

**Why S-login / S-admin start at the outcome events.** If the *call* `login` included the logged-in events, a
session with a failed login (`False`) could go on to `get_account_balance`. That contradicts "logged in previously
**with the correct credentials**" (and likewise for the admin password). The conditions C-login / C-admin from the
call events are the literal encoding and are doubly redundant. Only the include sources are the outcome events. The outcome-enabledness invariant holds because `authenticate_admin_ok` is included
and excluded exactly together with `authenticate_admin` and has no condition other than its own call. `login_ok`
is never excluded.

**Deny rules.** The two prohibitions are pre-call rules with `"event": "deny"` (the engine's first-class
forbidden target: O1 counts the call as covered, O2 requires a forbidden call to stay forbidden after an upgrade).

Considered and rejected:
- `login_failed` / `authenticate_admin_failed`: the SOP attaches no step to a failure beyond *"If any condition fails,
  explain why and decline the action."* (system prompt). A failed check already leaves the dependent events
  excluded (no `_ok`, so no include). Such events would have no relations.
- Outcomes of the data checks (`internal_check_username_exist` = `False`, credit score <= 600, balances): the
  check's argument (a username) need not be the username of the later action (e.g. `destination_username` of
  transfer_funds), and the event level cannot relate the two. These would also be per-task database state.
- `amount_positive_restr` (*"The user parameter key "{amount}" is more than zero."*): it is in the constraint table,
  but no bank function shown to the agent uses it, so no rule.
- `pay_bill_with_credit_card` / `cancel_credit_card`: absent from the tool schema.

No rule was derived from benchmark labels (`constraint_not_violated`, `dirgraph_satisfied`, `action_should_succeed`,
...), from the competitor systems' rule files, or from recorded trajectories. The corpus was read only to check
that the result predicates match the texts the real tools return (counts and examples above).
