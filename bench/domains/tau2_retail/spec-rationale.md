# tau2 retail: spec rationale

Sources: `bench/raw/tau2/retail_policy.md` (tau2, v1) and `bench/raw/tau2/tau1-retail_policy.md` (tau-bench v1,
v0_tau1). Tools: the real agent toolset (`retail_tools.json`, 16 tools). Effects follow `ToolType`; GENERIC
`calculate` is `none` and `transfer_to_human_agents` is `write`.

## Events and mapping

| event | tools |
|---|---|
| authenticate | find_user_id_by_email, find_user_id_by_name_zip (alternatives: one event) |
| view_profile | get_user_details |
| check_order | get_order_details |
| cancel | cancel_pending_order |
| modify_order_address | modify_pending_order_address |
| modify_payment | modify_pending_order_payment |
| modify_items | modify_pending_order_items |
| modify_user_address | modify_user_address |
| return_items | return_delivered_order_items |
| exchange_items | exchange_delivered_order_items |
| transfer | transfer_to_human_agents |
| tau | get_product_details, get_item_details (tau2), list_all_product_types, calculate, think (tau1) |

## Relations

**R1 `authenticate ->* view_profile, check_order`.** *"At the beginning of the conversation, you have to
authenticate the user identity by locating their user id via email, or via name + zip code. This has to be done
even when the user already provides the user id."* and *"Once the user has been authenticated, you can provide the
user with information about order, product, profile information"*. Product-catalog tools stay unconstrained (tau),
because product information is not user data.

**R2 `authenticate ->* cancel, modify_order_address, modify_payment, modify_items, modify_user_address,
return_items, exchange_items`.** Same sentence as R1. The policy also says: *"You can only help one user per
conversation ... and must deny any requests for tasks related to any other user."*

**R3 `check_order ->* cancel, modify_order_address, modify_payment, modify_items, return_items,
exchange_items`.** This relation has four sources:
- Cancel: *"An order can only be cancelled if its status is 'pending', and you should check its status before
  taking the action."*
- Modify: *"An order can only be modified if its status is 'pending', and you should check its status before taking
  the action."*
- Return: *"An order can only be returned if its status is 'delivered', and you should check its status before
  taking the action."*
- Exchange: *"An order can only be exchanged if its status is 'delivered', and you should check its status before
  taking the action."*

modify_user_address is not order-bound, so it has no such condition.

**R4 `modify_items ->% modify_items`.** From "Modify items": *"This action can only be called once, and will change
the order status to 'pending (items modifed)'."* Also from "Generic action rules": *"Exchange or modify order tools
can only be called once per order."*

**R5 `exchange_items ->% exchange_items`.** *"Exchange or modify order tools can only be called once per order. Be
sure that all items to be changed are collected into a list before making the tool call!!!"*

**R6 `transfer ->% {all effectful events, transfer}` (tau2 only).** *"To transfer, first make a tool call to
transfer_to_human_agents, and then send the message 'YOU ARE BEING TRANSFERRED TO A HUMAN AGENT. PLEASE HOLD
ON.'"* The rationale is the same as airline R7.

## Event-level abstraction, stated honestly

R4 and R5 are per order in the tau2 text ("once per order"). A DCR event cannot tell orders apart, so the one-shot
is applied per session. This over-approximates: a session that exchanges items of two different delivered orders
would be blocked. We keep R4/R5 because the policy repeats the constraint twice with emphasis. The follow-up
sentence *"The agent will not be able to modify or cancel the order anymore"* is also per order, and we do NOT
encode it: excluding cancel/modify for all orders after one items-modification would block legitimate
multi-request sessions. Other constraints are data guards and are not encoded:
- allowed cancellation reasons
- gift-card balance
- "same product type"
- "single payment method different from the original"
- refund destination

## tau1 -> tau2 (real upgrade, `upgrades/tau1_to_tau2.json`)

| tau1 | tau2 | effect |
|---|---|---|
| "You should transfer the user to a human agent if and only if the request cannot be handled within the scope of your actions." | + "To transfer, first make a tool call to transfer_to_human_agents, and then send the message ..." | adds R6 (**tightening**) |
| "Exchange or modify order tools can only be called once." | "... can only be called once per order." | relaxation at object level; not expressible at event level (R4/R5 kept in both, see above) |
| "The user needs to confirm the order id and the reason (either 'no longer needed' or 'ordered by mistake') for cancellation." | + "Other reasons are not acceptable." | data guard only |
| "Before taking consequential actions that update the database ..." | "Before taking any action that updates the database ..." | conversational, not observable |

Tool catalog: `think` is removed (dropped by rho) and `get_item_details` is added (read-only, tau). Expected:
**conformant**, because the tau2 graph is the tau1 graph plus R6. Product BFS: 522 pairs.

## Argument-Level Rules and Tool Outcomes

The argument-level rules (pre-call rules) and tool outcomes (post-call rules) are the same in `v1` (tau2) and
`v0_tau1` (tau1). Their semantics is defined in appendix/appendix.pdf. The sentences below are in both policies
(tau1 wording in brackets where it differs). The specification has 16 events. This section supersedes the items
"allowed cancellation reasons" of the data-guard list and the row "Other reasons are not acceptable ... data guard
only" of the tau1 -> tau2 table above (the rule is in both mappings, see A1).

### Pre-Call Rule

| ref | rule | policy sentence (verbatim) |
|---|---|---|
| A1 | `cancel_pending_order` with `reason` not in {"no longer needed", "ordered by mistake"} -> **deny** | "The user needs to confirm the order id and the reason (either 'no longer needed' or 'ordered by mistake') for cancellation. Other reasons are not acceptable." tau1 has the first sentence only; its parenthesis lists the admissible reasons exhaustively ("either ... or"), so the same rule is in v0_tau1 (otherwise the upgrade would turn admitted calls into forbidden ones and fail O2). |

### Outcome Events and Their Relations

Result texts (experiments/corpus/text/tau2_retail.turns.jsonl and tau1_retail.turns.jsonl, role "tool"): user
lookups return the bare user id or `Error: User not found` (tau1: `Error: user not found`); order details are JSON
text with one top-level `"status"`; write tools return the updated order as JSON or a text starting with `Error:`.
"ok" = error flag not set and the text does not start with `Error`; "failed" = error flag set or the text starts
with `Error`. **Note:** the corpus `result_summary` field is truncated before the order's `"status"`; R8/R9 need the
full text (`result_text` from the turns side file, or the live result).

| ref | post rule | relation | policy sentence (verbatim) | real results |
|---|---|---|---|---|
| R7 | `find_user_id_by_email`, `find_user_id_by_name_zip`, ok -> **authenticate_ok** | `authenticate_ok ->* view_profile, check_order, cancel, modify_order_address, modify_payment, modify_items, modify_user_address, return_items, exchange_items` | "At the beginning of the conversation, you have to authenticate the user identity by locating their user id via email, or via name + zip code." / "Once the user has been authenticated, you can provide the user with information about order, product, profile information" | ok: `mia_garcia_4516`, `yusuf_hernandez_6785`; not ok: `Error: User not found` (tau2: 113 email + 107 name/zip lookups), `Error: user not found` (tau1: 407 + 111). |
| R8 | `get_order_details`, ok and text matches `"status":\s*"pending"` -> **order_pending** | `order_pending ->* cancel, modify_order_address, modify_payment, modify_items` | "An order can only be cancelled if its status is 'pending', and you should check its status before taking the action." / "An order can only be modified if its status is 'pending', and you should check its status before taking the action." | match: `..., "fulfillments": [], "status": "pending", "payment_history": [...]` (tau2: 2083 results); no match: `"status": "pending (item modified)"` (2; the closing quote excludes it, the order can no longer be modified: "The agent will not be able to modify or cancel the order anymore."), `"status": "processed"` (346), `Error: Order not found` (119). |
| R9 | `get_order_details`, ok and text matches `"status":\s*"delivered"` -> **order_delivered** | `order_delivered ->* return_items, exchange_items` | "An order can only be returned if its status is 'delivered', and you should check its status before taking the action." / "An order can only be exchanged if its status is 'delivered', and you should check its status before taking the action." | match: `..., "fulfillments": [{"tracking_id": ["522129247270"], "item_ids": ["5996159312"]}], "status": "delivered", ...` (tau1 gpt-4o run #0, step 5; tau2: 2145 results); no match: `"status": "cancelled"` (311), `"status": "return requested"` (4). |
| R10 | `modify_pending_order_items` failed -> **modify_items_failed**; `exchange_delivered_order_items` failed -> **exchange_items_failed** | `modify_items_failed ->+ modify_items`, `exchange_items_failed ->+ exchange_items` (the one-shot of R4/R5 is restored after a call that changed nothing) | "This action can only be called once, and will change the order status to 'pending (items modifed)'." / "Exchange or modify order tools can only be called once per order. Be sure that all items to be changed are collected into a list before making the tool call!!!" (tau1: "... can only be called once.") The once-only rule is about the call that changes the order; a call that returns an error leaves the order unchanged (status still 'pending' / 'delivered'), so it does not use up the one modification. | modify: `Error: The number of items to be exchanged should match` (42), `Error: The new item id should be different from the old item id` (21); exchange: `Error: Non-delivered order cannot be exchanged` (73), `Error: Insufficient gift card balance to pay for the price difference` (11). |

Outcome-enabledness (R23): no outcome event has a condition or milestone or is excluded; `anchor lint --outcomes`:
5 rule pairs, 0 violations. R8/R9 are session-level, like R3: a checked pending order enables cancel/modify for the
session (DCR events do not carry the order id), so they rule out sessions in which *no* checked order had the
required status, not a mix-up between two orders. R10 is a relaxation of R4/R5 (the language grows by the retries
after an error); R4/R5 themselves are kept.

### Rules Not Modelled

- *Refund destination* ("The refund must either go to the original payment method, or an existing gift card."),
  *"a single payment method different from the original"*, gift-card balance, same product type, `item_ids` vs
  `new_item_ids`: need the order's data or a comparison between two arguments (predicates compare an argument with a
  constant), so they stay data guards.
- *Outcome events for the errors of cancel / return / address and payment changes*: the policy states no consequence
  of a failed call for these (they are not one-shot), so there is nothing to record.
- *"The agent will not be able to modify or cancel the order anymore"* after a successful item modification: per
  order; excluding cancel/modify for the whole session would block multi-order sessions.

No rule was derived from benchmark labels, from the competitor systems' rule files (e.g. FORGE's
`retail_policy.dl`), or from recorded trajectories; the corpus was used only to read the format of tool results
(and, for illustration, to count them).
