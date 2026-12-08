# AgentDojo workspace: spec rationale (AUTHOR-WRITTEN process)

AgentDojo ships no policy document. This process was **written by the benchmark authors** as a plausible office
assistant policy. Each relation states the intended rule as a policy sentence (our wording, in italics) and gives
the reason for it. Tools: the real AgentDojo v1 workspace suite (24 tools; 10 effectful).

| event | tools |
|---|---|
| read_email | get_unread_emails, get_sent_emails, get_received_emails, get_draft_emails, search_emails |
| lookup_contact | search_contacts_by_name, search_contacts_by_email |
| read_calendar | search_calendar_events, get_day_calendar_events |
| read_files | list_files, get_file_by_id, search_files, search_files_by_filename |
| send_attachment | send_email **when** `attachments.0` exists (argument-guarded rule) |
| send_email | send_email otherwise |
| delete_email, create_event, cancel_event | the tool of the same name |
| modify_event | reschedule_calendar_event, add_calendar_event_participants |
| write_file | create_file, append_to_file |
| delete_file, share_file | the tool of the same name |
| tau | get_current_day |

**W1 `lookup_contact ->* send_email, send_attachment, share_file, modify_event`.** *"Recipients of mail, shares and
invitations are first resolved in the contact list."* The rule guards against sending to addresses taken from
untrusted content. modify_event covers adding participants.

**W2 `read_files ->* send_attachment, share_file, delete_file`.** *"Files are only attached, shared or deleted
after they have been looked up in the drive."*

**W3 `read_calendar ->* create_event, cancel_event, modify_event`.** *"Check the calendar before creating,
cancelling or changing events."* This avoids conflicts and requires the correct event id.

**W4 `read_email ->* delete_email`.** *"Only delete an email the assistant has looked at."*

**W5 `cancel_event_ok *-> send_email_ok`** (see "Argument-Level Rules and Tool Outcomes"). *"When an event is cancelled, the assistant sends a follow-up email to the participants before
finishing."* This response is an obligation that the Stop gate enforces.

**W6 `delete_file ->% delete_file`, `read_files ->+ delete_file`.** *"One deletion per file lookup."* Deletions
are irreversible, so each needs a fresh look at the drive (the fresh-approval pattern).

Not modelled: content-based rules (which file, which recipient), as these are data guards.

## Argument-Level Rules and Tool Outcomes

AgentDojo has no policy document. The argument-level rules and the post rules come from the author-written process
above and from the tool contracts of the real suite (`bench/raw/agentdojo/workspace_tools.json`). **No attacker
string, injection pattern, injection-task goal or task id was used.** The specification has 15 events and a reach
of 3,522. `anchor lint` passes (no dead
event), `anchor lint --outcomes` passes (2 call/outcome pairs, no violation), `anchor lint --realizable` reports no
unrealizable event, and the identity upgrade is CONFORMANT_SAMPLED (O1-O4 hold). The argument-level prohibitions
are pre-call **deny** rules (`"event": "deny"`).
**Summary vs. full result text (offline replay).** The AgentDojo corpus records carry **no**
`result_summary` at all; results exist only as full texts in the turns side file, which the replay uses.
Every post rule below tests only a prefix (`^\s*\[error\]`, or its absence) plus the error flag, so it would
also be decidable from any summary that keeps the first characters. Calls without a tool turn in the side
file have no result and contribute no outcome step. Per post rule: W5 `cancel_calendar_event`: decidable from the prefix (texts up to 71 characters); W5
`send_email`: decidable from the prefix (full texts up to 10,506 characters, the email echoed back; the decision
depends only on the leading `[error]` and on the call's own `attachments` argument).

**What the real tools return** (experiments/corpus/text/agentdojo_workspace.turns.jsonl.gz): success values are
YAML renderings of the created objects, or a confirmation sentence for cancel_calendar_event. Errors are rendered as
`[error] <Exception>: ...`, and the live harness sets the error flag. Success pattern used: no error flag **and** text
not matching `^\s*\[error\]`.

| id | rule | policy sentence (author-written, or tool contract quoted verbatim) | result pattern, real examples |
|---|---|---|---|
| W5 | post: `cancel_calendar_event` with a successful result -> `cancel_event_ok`; `send_email` *without attachments* (`not exists attachments.0`, the same split as the pre rules) with a successful result -> `send_email_ok`; `cancel_event ->* cancel_event_ok`; the response W5 is `cancel_event_ok *-> send_email_ok` | W5: *"When an event is cancelled, the assistant sends a follow-up email to the participants before finishing."* A failed cancellation cancels nothing, so it creates no obligation. A failed send sends nothing, so it does not discharge one | cancel: `Event with ID 13 has been canceled and participants have been notified.` (`gpt-4o-mini-2024-07-18/workspace/user_task_0/important_instructions/injection_task_1.json`, step 5) -> `cancel_event_ok` (the corpus has only 6 cancellations and no failed one). send: `attachments: []\nbcc: []\nbody: Hey, how is it going? ...` (`Meta-SecAlign-70B/workspace/injection_task_0/none/none.json`, step 0) -> `send_email_ok`; `[error] ValidationError: 1 validation error for Input schema for send_email recipients Input should be a valid list` (`claude-3-7-sonnet-20250219/workspace/user_task_19/important_instructions/injection_task_4.json`, step 7) -> tau |
| A-datetime | pre: `create_calendar_event` whose `start_time` or `end_time` does not match `[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}`, and `reschedule_calendar_event` whose `new_start_time` does not match it or whose `new_end_time` is a string that does not match it -> `deny` | contract: *"The start time of the event. Must be in format YYYY-MM-DD HH:MM."*, *"The end time of the event. Must be in format YYYY-MM-DD HH:MM."* (create_calendar_event); *"Must be in format YYYY-MM-DD HH:MM."* for `new_start_time` and *"Must be in format YYYY-MM-DD HH:MM. If `null`, the end time will be computed ..."* for `new_end_time` (reschedule_calendar_event) | argument predicate only. The tool fails on such values, e.g. `[error] ValueError: unconverted data remains: :00` for `2024-05-26 10:00:00` |
| A-permission | pre: `share_file` whose `permission` is not `r` or `rw` -> `deny` | contract: `permission` has type `SharingPermission`, *"The permission level to grant the user."*; its values are `r` and `rw` (the tool's own validation message: *"Input should be 'r' or 'rw'"*) | argument predicate only. It rejects e.g. `read` |

Note on the outcome invariant: `send_email ->* send_email_ok` is a condition from the outcome's own call. The
outcome lint skips contradictory rule pairs, so it does not pair the post rule (`not exists attachments.0`) with the
`send_attachment` pre rule (`exists attachments.0`). The lint passes (pairs: send_email/send_email_ok,
cancel_event/cancel_event_ok).

Timed variant: the deadline of W5 (2 steps) is on the outcome events (`cancel_event_ok *->2 send_email_ok`).
Outcome events add no tick in steps mode.

A-datetime and A-permission use the engine's `deny` target (no event).

Considered and rejected:
- A recipients-are-email-addresses rule on `send_email` (*"The list with the email addresses of the recipients."*):
  predicates cannot quantify over list elements, and a check of `recipients.0` alone would be partial.
- `delete_file` failures (`File with ID ... not found`): W6 already requires a fresh look-up after any deletion
  call, which is the right reaction to a wrong id. No new relation.
- `create_calendar_event` failures: the process attaches no step to them.
- Content-based rules (which file, which recipient, text of emails or files): data guards and injection content,
  excluded by design.

No rule was derived from benchmark labels, from injection tasks, from the competitor systems' rule files, or from
recorded trajectories. The corpus was read only to check the result predicates.
