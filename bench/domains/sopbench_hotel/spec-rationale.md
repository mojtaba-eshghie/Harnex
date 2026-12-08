# SOPBench hotel: spec rationale

Sources: `bench/raw/sopbench/hotel_system_prompt.md` ("Actions with Constraints") and `hotel_sop.md`. Tools: the
real SOPBench hotel schema (25 tools). Effects: `show_*`, `find_*` and `internal_*` are `none`. The 8 service
functions that change the database are `write`. The catalog of v1 also lists `exit_conversation`, which the
recorded sessions use. It is read-only (`effect: none`).

## How the SOP maps to DCR

The hotel SOP has no `login` precedence. Its constraints are database predicates, such as "has a reservation ...
with status confirmed", "must be listed in the room check-in records" or "current interaction time must be no
later than ...". The system prompt makes their verification procedural: *"Validate all required conditions in the
specified order before proceeding with the target action. - Use the most relevant tools to verify each
prerequisite condition. - Proceed with the target action only when all conditions are met."*

We therefore encode **"constraint X of f must be verified with the helper tool for X before f"** as a condition
from the verification event to f. An AND composition becomes a set of conditions. The OR composition in
`modify_reservation` is *"stay ≤ 10 nights"* OR *"loyalty tier gold/platinum"*. Its first branch can be checked
from the arguments alone, without any tool, so the OR imposes no event-level obligation and is not encoded.

Verification events (helper tools grouped by the constraint family they verify):

| event | tools | constraints verified |
|---|---|---|
| check_availability | show_available_rooms, internal_valid_room_type | room_type_available_for_dates, sufficient_amount_* (prices) |
| verify_guest | find_booking_info, internal_get_booking_details, internal_get_room_checkin_details, internal_get_room_assignment | has_confirmed_reservation, guest_already_checked_in, no overlapping booking |
| check_time | internal_get_interaction_time | the 48 h / 15:00 / 11:00 / 8:00-22:00 / 1-30 day windows |
| verify_loyalty | internal_is_loyalty_member, internal_get_loyalty_member_info | not enrolled, loyalty tier, loyalty points |
| validate_request | show_room_change_options, internal_valid_room_change_reason, internal_compute_room_service_order_fee, internal_valid_room_service_order_type / _item / _payment_method, internal_get_room_service_order_details | room-change reason, room-service order validity and fee |

`internal_valid_room_id` is tau (no SOP constraint refers to it).

## Relations

**H1 `check_availability ->* book, modify, room_change`.** The sources are:
- book_room: *"The "room_type" must have at least one specific room available for every date ..."* AND *"The
  "amount" must be greater than or equal to the total booking cost ..."*
- modify_reservation: availability, plus *"... the difference in booking cost ..."*
- request_room_change: *"... the additional fee for changing from the original room type to "room_type" ..."*

All of these prices come from the availability listing.

**H2 `verify_guest ->* cancel, modify, checkin, checkout, room_change, room_service`.** The sources are:
- cancel_reservation and process_guest_checkin: *"The guest "guest_name" must have a reservation from
  "check_in_date" to "check_out_date" with status marked as "confirmed"."*
- modify_reservation: *"... must not have any existing booking ... that overlaps with the new date range ..."*
- process_guest_checkout and place_room_service_order: *"must be listed in the room check-in records"*
- request_room_change: *"The checked-in guest ..."*

**H3 `check_time ->* cancel, modify, checkin, checkout, room_service`.** The sources are:
- cancel: *"The current interaction time must be no later than 48 hours before 15:00 on "check_in_date"."*
- modify: *"The "check_in_date" must be no earlier than 1 days after and no later than 30 days after the current
  interaction date."* and the 48 h rule
- checkin: *"... on or after the check-in time 15:00 ..."*
- checkout: *"... before the check-out time 11:00 ..."*
- room_service: *"... between "8:00" and "22:00" ..."*

**H4 `validate_request ->* room_change, room_service`.** The sources are:
- room change: *"The "reason" must be listed as one of the hotel's accepted reasons for requesting a room change."*
- room service: *"If the "payment_method" is not "loyalty_points", then the "amount" must be greater than or equal
  to the cost of "order_items" ..."* (fee computation)

**H5 `verify_loyalty ->* register_loyalty`.** *"The guest "guest_name" must not be enrolled in the hotel's loyalty
program."*

**H6 `room_change ->% room_change`.** *"The number of room changes for the guest "guest_name" must be less than
1."* The constraint allows at most one change per guest.

**H7 `register_loyalty ->% register_loyalty`.** "must not be enrolled": once registered, the guest is enrolled.

**H8 `checkout ->% room_change, room_service`** and **H9 `checkin ->+ room_change, room_service`.** Room
service and room change require that the guest *"must be listed in the room check-in records"*, and checkout
removes the guest from them. A new check-in in the same session re-enables both.

## Not encoded

- age at check-in (needs the current date). The identification *type* and key_returned = true are encoded as
  argument-level rules (A-checkin-id, A-key-returned, see "Argument-Level Rules and Tool Outcomes")
- fewer than 3 room-service orders per day (a counter; it could be unfolded as 3 bounded copies, but this was left
  out for size)
- the loyalty-points balance
- the actual values of availability and amounts

These are data constraints.

## Argument-Level Rules and Tool Outcomes

The specification has two outcome events and two argument-level pre-call **deny** rules (`"event": "deny"`). It
has 15 events and a reach of 3,220. `anchor lint` passes (no dead event), `anchor lint --outcomes` passes (2 call/outcome pairs, no
violation), `anchor lint --realizable` reports no unrealizable event, and the identity upgrade is
CONFORMANT_SAMPLED (O1-O4 hold).
**Summary vs. full result text (offline replay).** The corpus `result_summary` field is cut at 160 characters; the replay uses the fullest text available (turns side file). Per post rule:
- O-enrolled, `internal_is_loyalty_member`: decidable from the summary (anchored `True` pattern, texts of at most
  98 characters); same outcome on all 662 calls.
- O-enrolled, `internal_get_loyalty_member_info`: decidable from the summary in the corpus (records of at most 104
  characters, the `'tier'` key falls inside the first record); same outcome on all 2,384 calls. A result listing
  several long records would still show the first record's `'tier'` within 160 characters.
- O-no-checkins: decidable from the summary. The pattern matches only the empty record set (`{}` or `(True, {})`),
  and a cut non-empty record set (full texts up to 220 characters) never becomes `{}`; same outcome on all 1,749
  calls.

**What the real tools return.** Hotel helpers return Python values rendered as text: `True` / `False`, record dicts
(`{'HTL1003C': {...}}`), or `{}` for an empty record set. Failed constraints are not reported as `Error: ...` texts;
crashes are Python exception texts (`UnboundLocalError: ...`). Counts (experiments/corpus/sopbench_hotel.jsonl with
the turns side file): internal_is_loyalty_member 464 `True`, 196 `False`; internal_get_loyalty_member_info 601
`False`, the rest member records; internal_get_room_checkin_details 127 `{}` of 1,749. Ids abbreviate
`hotel/ast_<model>-mode_<mode>-dep_full-fmt_structured-tool_full-shuffle_False.json` as `<model>/<mode>`.

| id | rule | policy sentence (verbatim) | result pattern, real examples |
|---|---|---|---|
| O-enrolled | post: `internal_is_loyalty_member`, no error flag and text matches `(?i)^\s*(\(\s*true\s*,\s*)?true\s*\)?\s*$`, or `internal_get_loyalty_member_info`, no error flag and text contains a `'tier'` key -> `already_enrolled`; `verify_loyalty ->* already_enrolled`; `already_enrolled ->% register_loyalty` | *"The guest "guest_name" **must not** be enrolled in the hotel's loyalty program."* (register_loyalty_member) | `True` (claude-3-5-sonnet/fc `#7.0`, step 2) -> `already_enrolled`; `False` (claude-3-5-sonnet/fc `#21.0`, step 3) -> tau; `{'HTL1003C': {'name': 'Sakana Inoue', 'loyalty_points': 1500, 'tier': 'gold'}}` (claude-3-5-sonnet/fc `#7.0`, step 3) -> `already_enrolled`; `False` (claude-3-5-sonnet/act-only `#74.0`, step 2) -> tau |
| O-no-checkins | post: `internal_get_room_checkin_details`, no error flag and text is an empty record set (`{}`, also `(True, {})`) -> `checkin_records_empty`; `verify_guest ->* checkin_records_empty`; `checkin_records_empty ->% checkout, room_change, room_service`; `checkin ->+ checkout` (H9 already re-includes room_change / room_service) | *"The guest "guest_name" must be listed in the room check-in records."* (process_guest_checkout, place_room_service_order); *"The checked-in guest "guest_name" must provide an amount ..."* (request_room_change) | `{}` (deepseek-r1/react `#99.0`, step 5) -> `checkin_records_empty`; `{'101': {'booking_id': 'BK001', 'check_in_time': '2024-12-02T17:28:31', 'identity_document': 'driver_license'}}` (claude-3-5-sonnet/act-only `#154.0`, step 4) -> tau |
| A-checkin-id | pre: `process_guest_checkin` with `identification.type` not in {driver_license, passport, state_id, military_id} -> `deny` | *"The "identification" must include a "type" that matches one of ['driver_license', 'passport', 'state_id', 'military_id'] and a valid "birthday" indicating the guest is at least 18 years old."* (process_guest_checkin) | argument predicate only (the birthday half needs the current date and stays unmodelled) |
| A-key-returned | pre: `process_guest_checkout` with `key_returned` not `true` (false or absent) -> `deny` | *"The input "key_returned" must be set to true."* (process_guest_checkout) | argument predicate only |

Notes. The event level does not see the guest name. A loyalty check, or an empty check-in record set, is therefore
read as concerning the session's guest. SOPBench sessions serve one guest, and an empty check-in record set means
that *no* guest is checked in, so the second rule needs no guest at all. The two prohibitions use the engine's `deny` target
(no event).

Considered and rejected:
- `find_booking_info` = `{}` -> exclude cancel / checkin / modify: the look-up's dates need not be those of the later
  action, and the booking can also be confirmed through `internal_get_booking_details`, which takes no arguments.
  Excluding on this result would block correct sessions.
- Validation helpers returning `False` (`internal_valid_room_type`, `internal_valid_room_change_reason`,
  `internal_valid_room_service_*`): they validate one argument value, and the agent may then pick another one.
  An event-level exclusion would need a re-inclusion by a later successful check, and that conflicts with H6
  (one room change).
- A pre-rule restricting the room-change `reason` to the list returned by `show_room_change_options`: the list
  is database content, not SOP text.
- Outcome failures of the write tools (`False` from book_room / modify_reservation): the SOP only says *"If any
  condition fails, explain why and decline the action."*, so no relation follows.

No rule was derived from benchmark labels, from the competitor systems' rule files, or from recorded
trajectories. The corpus was read only to check that the result predicates match the texts the real tools return.
