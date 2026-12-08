# tau2 telecom: spec rationale

Source: `bench/raw/tau2/telecom_policy.md` (main policy + tech-support manual). Tools: the 13 real **agent** tools.
The 30 user/device tools (toggle_airplane_mode, make_payment, reboot_device, ...) are executed by the user
simulator. They are environment steps and are not agent tools of the policy. The catalog of v1 also lists them as
read-only tools (`effect: none`), because the recorded solo-mode sessions call them as agent steps. Effects follow
`ToolType`; GENERIC `transfer_to_human_agents` is `write`.

| event | tools |
|---|---|
| identify | get_customer_by_phone, get_customer_by_id, get_customer_by_name |
| check_details | get_details_by_id |
| check_bills | get_bills_for_customer |
| check_usage | get_data_usage |
| send_payment_request, suspend_line, resume_line, enable_roaming, disable_roaming, refuel_data, transfer | the tool of the same name |

**T1 `identify ->* {all other events except transfer}`.** From "Technical Support": *"You must first identify the
customer."* and from "Customer Lookup": *"You can look up customer information using: Phone number, Customer ID,
Full name with date of birth"*. These are three alternative tools mapped to one event.

**T2 `check_bills ->* send_payment_request`.** *"Check the bill status to make sure it is overdue."* and *"The send
payement request tool will not check if the bill is overdue. You should always check that the bill is overdue
before sending a payment request."*

**T3 `send_payment_request ->% send_payment_request`, `check_bills ->+ send_payment_request`.** *"A user can only
have one bill in the AWAITING PAYMENT status at a time."* A second payment request requires re-checking the bills,
which shows that the first one has been paid.

**T4 `check_bills ->* resume_line`.** *"You are allowed to lift the suspension after the user has paid all their
overdue bills."*

**T5 `check_details ->* resume_line, enable_roaming`.** The sources are:
- resume: *"You are not allowed to lift the suspension if the line's contract end date is in the past, even if the
  user has paid all their overdue bills."* The contract end date is a line detail.
- roaming: *"If a user is traveling outside their home network, you should check if the line is roaming enabled.
  If it is not, you should enable it at no cost for the user."*

**T6 `check_usage ->* refuel_data`.** *"If the user's data usage for a line exceeds the plan's data limit, data
connectivity will be lost. You can add more data to the line by "refueling" data ..."* Usage must be known
before refueling.

**T7 `transfer ->% {all effectful events, transfer}`.** *"To transfer, first make a tool call to
transfer_to_human_agents, and then send the message 'YOU ARE BEING TRANSFERRED TO A HUMAN AGENT. PLEASE HOLD
ON.'"* This is the same reading as airline R7.

Not encoded:
- The suspension reasons (overdue bill OR contract end in the past). This is an OR over two different lookups,
  which would need an auxiliary event. It is left to data guards.
- "After you resume the line, the user will have to reboot their device". This is a user-side action.

## Argument-Level Rules and Tool Outcomes

The specification has argument-level rules (pre-call rules) and tool outcomes (post-call rules). Their semantics is
defined in appendix/appendix.pdf. The specification has 14 events. The policy's 2 GB refuel limit is an argument
guard (`gb_amount <= 2`). A1 encodes it with the engine's explicit forbidden target (`"event": "deny"`, mu =
bottom), which O1 counts as covered.

### Pre-Call Rule

| ref | rule | policy sentence (verbatim) |
|---|---|---|
| A1 | `refuel_data` with `gb_amount > 2` -> **deny** | "The maximum amount of data that can be refueled is 2GB." (No call in the corpus asks for more than 2 GB; observed amounts 2, 1.5, 1, 0.5, 0.01, 0.) |

### Outcome Events and Their Relations

Result texts (experiments/corpus/text/tau2_telecom.turns.jsonl, role "tool"): customer lookups and bills are JSON
text, failures are texts starting with `Error:`; the device tools return plain sentences. "ok" = error flag not
set and the text does not start with `Error`.

| ref | post rule | relation | policy sentence (verbatim) | real results |
|---|---|---|---|---|
| T8 | `get_customer_by_phone`, `get_customer_by_id`, `get_customer_by_name`, ok -> **identify_ok** | `identify_ok ->*` every target of T1 | "You must first identify the customer." / "You can look up customer information using: Phone number, Customer ID, Full name with date of birth" A lookup that finds no customer has not identified one. | ok: `{"customer_id": "C1001", "full_name": "John Smith", "date_of_birth": "1985-06-15", ...`; not ok: `Error: Customer with phone number  not found` (137 results), `Error: Customer with phone number unknown not found` (3). |
| T9 | `get_bills_for_customer`, ok and text matches `"status":\s*"Overdue"` -> **bill_overdue** | `bill_overdue ->* send_payment_request` | "Check the bill status to make sure it is overdue." / "The send payement request tool will not check if the bill is overdue. You should always check that the bill is overdue before sending a payment request." | match: `[{"bill_id": "B1003", ..., "status": "Draft"}, {"bill_id": "B1002", ..., "total_due": 150.0, ...` with an `"status": "Overdue"` entry (973 bill lists contain one); no match: lists with statuses Draft / Issued / Paid only (445), Draft only (7). |
| T10 | `check_sim_status`, ok and text matches `(?i)\blocked\b` -> **sim_locked** | `sim_locked *-> transfer` | "Use `check_sim_status()` to check the status of the SIM card. ... If it shows "Locked" (due to incorrect PIN or PUK entries), **escalate to technical support for assistance with SIM security**." The agent's only escalation tool is `transfer_to_human_agents` ("You should transfer the user to a human agent if and only if the request cannot be handled within the scope of your actions."). | match: `The SIM card is locked with a PIN code.` (304 results); no match: `Your SIM card is active and working.` (397), `No SIM card detected in the phone.` (614). `check_sim_status` is a user/device tool (effect none, tau); it is seen as an agent call in the solo-mode runs, and in default mode it is an environment step that the agent harness does not observe. |

Outcome-enabledness (R23): no outcome event has a condition or milestone or is excluded (3 rule pairs, 0
violations). T10 adds an obligation: a session that saw a locked SIM cannot end before a transfer; if the agent
has already transferred, transfer is excluded (T7) and the obligation no longer blocks acceptance. T9 is
session-level: one overdue bill seen enables the payment request for the session (as T2).

### Rules Not Modelled

- *Suspension reasons, contract end date before resume, "only one bill in AWAITING PAYMENT"*: need line/bill data
  beyond a status flag, or two lookups combined; the existing T3/T4/T5 remain. `send_payment_request` already
  returns `Error: A bill is already awaiting payment for this customer` (134 results); the policy gives no further
  consequence, and T3 already re-requires a bill check.
- *"Latest bills check shows no overdue bill" before `resume_line`* ("You are allowed to lift the suspension after
  the user has paid all their overdue bills."): needs an include/exclude toggle on resume_line driven by the bills
  outcome, and the include would re-enable resume_line after a transfer (T7); rejected to keep T7 intact.
- *`check_network_status` showing `SIM Card Status: locked_pin`*: the escalation sentence names `check_sim_status`
  only.
- *Minimum refuel amount* (`Error: Refuel amount must be positive`, 14): enforced by the API, not stated by the policy.

No rule was derived from benchmark labels, from the competitor systems' rule files, or from recorded trajectories;
the corpus was used only to read the format of tool results (and, for illustration, to count them).
