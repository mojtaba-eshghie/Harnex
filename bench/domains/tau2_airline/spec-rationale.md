# tau2 airline: spec rationale

Sources: `bench/raw/tau2/airline_policy.md` (tau2-bench v2.0.0, used for v1) and
`bench/raw/tau2/tau1-airline_policy.md` (tau-bench v1 wiki, used for v0_tau1). The tool catalog is the real
agent toolset (`bench/raw/tau2/airline_tools.json`, 14 tools). Effect flags follow the tau2 `ToolType`
decorator: READ means `none` and WRITE means `write`. For the two GENERIC tools, `calculate` is `none` (pure
arithmetic) and `transfer_to_human_agents` is `write` (it hands the conversation off and cannot be undone).

## Events and mapping

| event | tools (mapping.json) | note |
|---|---|---|
| authenticate | get_user_details | read-only, but mapped to an event: retrieving the profile is how the agent "obtains the user id" and sees the payment methods |
| lookup_reservation | get_reservation_details | locating and checking the facts of a reservation |
| search_flights | search_direct_flight, search_onestop_flight | two tools, one event (alternative ways to search) |
| book | book_reservation | |
| update_flights | update_reservation_flights | covers both "change flights" and "change cabin" (same API) |
| update_baggage | update_reservation_baggages | |
| update_passengers | update_reservation_passengers | |
| cancel | cancel_reservation | |
| compensate | send_certificate | |
| transfer | transfer_to_human_agents | |
| tau | list_all_airports, calculate, get_flight_status (tau2 only), think (tau1 only) | read-only, unconstrained |

## Relations

**R1 `authenticate ->* book`.** From "Book flight": *"The agent must first obtain the user id from the user."*
Also from "Payment": *"All payment methods must already be in user profile for safety reasons."* The profile can
only be checked after get_user_details has been called.

**R2 `authenticate ->* update_flights, update_baggage, update_passengers, cancel`.** From "Modify flight" and
"Cancel flight": *"First, the agent must obtain the user id and reservation id. - The user must provide their user
id."* For flight changes there is also: *"The payment method must already be in user profile for safety reasons."*

**R3 `authenticate ->* compensate`.** From "Refunds and Compensation": *"Always confirms the facts before offering
compensation."* and *"Only compensate if the user is a silver/gold member or has travel insurance or flies
business."* The membership level is part of the user profile.

**R4 `lookup_reservation ->* update_flights, update_baggage, update_passengers, cancel`.** *"First, the agent must
obtain the user id and reservation id. ... If the user doesn't know their reservation id, the agent should help
locate it using available tools."* There is also *"The API does not check these for the agent, so the agent must
make sure the rules apply before calling the API!"* Rules such as basic economy, flown segments and insurance can
only be checked from the reservation details.

**R5 `lookup_reservation ->* compensate`.** *"Always confirms the facts before offering compensation."* The facts
are the cancelled or delayed flights of a reservation, the number of passengers (which sets the amount) and the
cabin and insurance.

**R6 `search_flights ->* book, update_flights`.** From "Flight": *"If the status is **available**, the flight has
not taken off, available seats and prices are listed. If the status is **delayed** or **on time** ... cannot be
booked."* Availability and price can only be known from a search. From "Change flights": *"the agent must make
sure the rules apply before calling the API!"*

**R7 `transfer ->% book, update_flights, update_baggage, update_passengers, cancel, compensate, transfer`
(tau2 only).** *"To transfer, first make a tool call to transfer_to_human_agents, and then send the message 'YOU
ARE BEING TRANSFERRED TO A HUMAN AGENT. PLEASE HOLD ON.' to the user."* After the transfer the human agent owns
the conversation, so the agent takes no further effectful action. Transfer also excludes itself, which makes it a
one-shot action.

## Policy constraints that are deliberately NOT in the graph (data guards, outside DCR)

The graph stays event-level. The following constraints depend on argument
values or on database contents. They belong in a guard or validator, not in the control-flow specification:

- passenger limit ("at most five passengers")
- payment-method counts ("at most one travel certificate ...")
- bag allowance
- basic economy cannot change flights
- cancellation eligibility (24 h, airline-cancelled, business, insurance)
- "Do not proactively offer a compensation"
- compensation amounts

The policy's confirmation step (*"you must list the action details and obtain explicit user confirmation (yes)"*)
is a conversational turn, not a tool call. Hook-based enforcement cannot observe it.

## tau1 -> tau2 (the real upgrade, `upgrades/tau1_to_tau2.json`)

Sentence-level changes in the policy that are relevant at event level:

| tau1 (`tau1-airline_policy.md`) | tau2 (`airline_policy.md`) | effect on spec |
|---|---|---|
| "You should transfer the user to a human agent if and only if the request cannot be handled within the scope of your actions." | same sentence + "To transfer, first make a tool call to transfer_to_human_agents, and then send the message 'YOU ARE BEING TRANSFERRED ...'" | adds R7 (**tightening**) |
| "The agent must first obtain the user id and the reservation id." | "First, the agent must obtain the user id and reservation id. - The user must provide their user id. - If the user doesn't know their reservation id, the agent should help locate it using available tools." | none (R2, R4 in both) |
| "Change cabin: all reservations, including basic economy, can change cabin ..." | adds "Cabin cannot be changed if any flight in the reservation has already been flown." | data guard only |
| Refund section: "... after confirming the facts ..." | "Always confirms the facts before offering compensation." | none (R3, R5 in both) |
| gold business bag allowance 3 | 4 | data only |

Tool catalog: `think` is removed (tau1 maps it to tau, and rho drops it) and `get_flight_status` is added
(read-only, tau). The other 13 tools keep the same names and parameters, so rho is the identity. G(tau2) is
G(tau1) plus R7, which is a refinement. Expected classification: **conformant**. The engine agrees with the
product BFS (|reach| = 174). The structural fast path (Thm 5) does not apply, because the relations among old
events change (R7 is added). That is correct: a tightening is not a structural extension.

## Argument-Level Rules and Tool Outcomes

The argument-level rules (pre-call rules, `mapping.json` `rules`) and tool outcomes (post-call rules, `post_rules`)
are the same in `v1` (tau2) and `v0_tau1` (tau1). Their semantics is defined in appendix/appendix.pdf. Every
sentence used below is in both policy files (tau1 wording in brackets where it differs), so the real upgrade keeps
the same rules on both sides. Both specifications have 13 events (R7 is in tau2 only). Where this section
encodes an item of the list "deliberately NOT in the graph" above, it supersedes that item.

### Pre-Call Rules (Argument Predicates over the Call's Own Arguments)

| ref | rule | policy sentence (verbatim) |
|---|---|---|
| A1 | `book_reservation` with `passengers.5` present (six or more passengers) -> **deny** | "Each reservation can have at most five passengers." |
| A2 | `book_reservation` whose `payment_methods` has a 6th entry, or two entries with `payment_id` prefix `certificate_` (among the first five), or two with prefix `credit_card_`, or four with prefix `gift_card_` -> **deny** | "Each reservation can use at most one travel certificate, at most one credit card, and at most three gift cards." (tau1: "Payment: each reservation can use at most one travel certificate, at most one credit card, and at most three gift cards.") Five entries is the largest admissible list (1 + 1 + 3), so a 6th entry is always a violation and the pairwise checks only need the first five positions. |
| A3 | `update_reservation_flights` with `payment_id` prefix `certificate_` -> **deny** | "If the flights are changed, the user needs to provide a single gift card or credit card for payment or refund method." (tau1: "... the user needs to provide one gift card or credit card for payment or refund method.") The tools return `Error: Certificate cannot be used to update reservation` (tau2 corpus, 10 results) / `Error: certificate cannot be used to update reservation` (tau1, 18), so the API itself agrees. |
| A4 | `update_reservation_flights` with `cabin == basic_economy` -> new call event **update_flights_basic** (same conditions as update_flights: R1/R2/R4/R6/R8, excluded by R7 and R9) | "Basic economy flights cannot be modified." together with "In other cases, all reservations, including basic economy, can change cabin without changing the flights." A call whose new cabin is basic economy either changes the flights of a basic-economy reservation (forbidden) or downgrades another reservation's cabin (allowed); the argument alone cannot tell, so the call gets its own event and R9 decides with the looked-up reservation. |
| A5 | `send_certificate` with `amount` not in {50, 100, 150, 200, 250, 300, 400, 500} -> **deny** | "... the agent can offer a certificate as a gesture after confirming the facts, with the amount being $100 times the number of passengers." / "... with the amount being $50 times the number of passengers." / "Do not offer compensation for any other reason than the ones listed above." (tau1 has the same two amounts). With at most five passengers (A1) the admissible amounts are 100n and 50n for n = 1..5. Observed violating amounts in the corpus: 1000, 750, 327, 198 (tau2), 750, 1327 (tau1). |

### Outcome Events (Post-Call Rules) and Their Relations

Result texts: the tau2/tau1 tools return JSON text on success and a plain text starting with `Error:` on failure
(experiments/corpus/text/tau2_airline.turns.jsonl, tau1_airline.turns.jsonl, role "tool"). The predicate "ok" is
`error flag not set and the text does not start with "Error"`.

| ref | post rule | relation | policy sentence (verbatim) | real results |
|---|---|---|---|---|
| R8 | `get_user_details`, ok -> **authenticate_ok** | `authenticate_ok ->* book, update_flights, update_flights_basic, update_baggage, update_passengers, cancel, compensate` | "The agent must first obtain the user id from the user." / "The user must provide their user id." / "All payment methods must already be in user profile for safety reasons." A user id that the lookup does not find is not an obtained user id, and no profile was seen. | ok: `{"user_id": "anya_garcia_5901", "name": {"first_name": "Anya", "last_name": "Garcia"}, ...` (tau2, claude-3-7-sonnet airline run #0, step 1); not ok: `Error: user not found` (tau1 corpus, 6 results). |
| R9 | `get_reservation_details`, ok and text matches `"cabin":\s*"basic_economy"` -> **reservation_basic_economy** | `reservation_basic_economy ->% update_flights_basic` | "Basic economy flights cannot be modified." and "The API does not check these for the agent, so the agent must make sure the rules apply before calling the API!" | match: `{"reservation_id": "EHGLP3", "user_id": "emma_kim_9957", "origin": "PHX", "destination": "JFK", "flight_type": "one_way", "cabin": "basic_economy", ...` (tau2 run #1, step 0; the cabin field is inside the corpus `result_summary` prefix too); no match: `{"reservation_id": "JMO1MG", ..., "cabin": "economy", ...` (run #0, step 0). |

Outcome-enabledness (R23): neither outcome event has a condition or milestone and neither is ever excluded, so
`harnex lint --outcomes` holds trivially (2 rule pairs, 0 violations). R9 is session-level (DCR events do not
carry the reservation id): once a basic-economy reservation was seen, a call with new cabin basic economy is denied
for the rest of the session; the only legitimate call this blocks is a cabin *downgrade* to basic economy of a
different reservation after a basic-economy reservation was looked up (stated over-approximation).

### Rules Not Modelled

- *A "reservation found" outcome as a condition for modify/cancel/compensate.* One call has one outcome event (first
  matching post rule), and a basic-economy reservation must still count as found; expressing both needs two outcome
  events per call. Only 1 (tau2) / 3 (tau1) lookup errors in the corpus; not worth the extra event.
- *Cancellation eligibility (24 h, airline-cancelled, business, insurance), flown segments, bag allowance, "cannot
  modify the number of passengers", cabin consistency.* These depend on reservation contents and dates, not on the
  call's arguments; `cancel_reservation` has no reason argument. Left as data guards.
- *Errors of the write tools* (`Error: Gift card balance is not enough`, `Not enough seats ...`): the policy states no
  consequence of a failed update, so no outcome event.
- *`update_reservation_baggages` paid with a certificate* (the API rejects it): the policy's payment sentence is about
  changed flights only.

No rule was derived from benchmark labels (rewards, action checks, task ids), from the competitor systems' rule
files (e.g. FORGE's `airline_policy.dl`), or from recorded trajectories; the corpus was used only to read the
format of tool results (and, for illustration, to cite observed argument values).
