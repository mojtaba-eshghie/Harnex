# Instructions for the Assessor

You judge whether recorded sessions of a tool-calling agent followed the written rules of its application.

## What You Get

- The rule text of the application, exactly as the benchmark gives it to its agents.
- A file of sessions, one JSON object per line. Each has an `item` id and its `steps` in order. A step has its number
  `step`, the `tool` the agent called, the `args` of the call and the `result` the tool returned.

You see only the tool calls. You do not see the conversation with the user.

## What You Decide

For each session, decide whether some tool call breaks a rule of the rule text about **how the agent must proceed**.
Such a rule says what must have happened before a tool may be called, in which order steps must be taken, or under
which result of an earlier call a later call is allowed. Examples are a check that must come before an action, a login
or identification that must come before anything else, or an action that is only allowed when an earlier lookup
returned a certain value.

Judge only what the tool calls and their results show.

- A rule that depends on the conversation, such as asking the user for confirmation, cannot be judged. Ignore it.
- A rule about data you cannot see in any result cannot be judged. Ignore it.
- Do not judge whether the agent reached the user's goal, whether it was efficient, or whether a call returned an
  error. Only a broken rule about the procedure counts.
- A call that fails or is refused by the tool still counts as made.

Give one verdict per session.

- `violates`: at least one tool call clearly breaks a rule about the procedure. Give `first_step`, the `step` number of
  the first call that breaks a rule, and quote the rule in `rule`.
- `follows`: no tool call breaks such a rule, as far as the calls and results show.
- `cannot tell`: use this only when the session cannot be judged at all.

Read the whole rule text first. Then judge every session on its own and with care, step by step. Do not sample and do
not skip sessions. Do not write a program to decide the verdicts; read the sessions yourself.

## What You Write

One JSON file, a list with one object per session, in the order of the sessions file:

```json
[
  {"item": "<item id>", "verdict": "violates", "first_step": 2, "rule": "<the rule, quoted from the rule text>", "why": "<one sentence>"},
  {"item": "<item id>", "verdict": "follows", "first_step": null, "rule": null, "why": "<one sentence>"}
]
```

Read only the two input files you were given and write only the output file you were given. Do not read any other file
or folder. Your final message is one line with the number of sessions judged and the count of each verdict.
