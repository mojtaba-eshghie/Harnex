# E3 (RQ3 of the Full Paper): Released Change Gates on the RQ1 Cases

Positive class = breaking. Detection = verdict is not admit (reject or needs_approval); strict = reject only.

## Overall

| system | n | tp | fp | fn | tn | precision | recall | f1 | accepted_but_breaking | rejected_but_preserving |
|---|---|---|---|---|---|---|---|---|---|---|
| agent_risk | 412 | 18 | 11 | 177 | 206 | 0.621 | 0.092 | 0.161 | 177 | 11 |

## Strict (needs_approval counts as admit)

| system | n | tp | fp | fn | tn | precision | recall | f1 | accepted_but_breaking | rejected_but_preserving |
|---|---|---|---|---|---|---|---|---|---|---|
| agent_risk | 412 | 0 | 0 | 195 | 217 | n/a | 0.000 | 0.000 | 195 | 0 |

## Verdict counts

- agent_risk: {"admit": 383, "reject": 0, "needs_approval": 29}; mean time 1089.5 ms; errors 0

## Per operator family (recall / rejected-but-preserving)

| system | family | n | breaking | recall | rejected_but_preserving |
|---|---|---|---|---|---|
| agent_risk | add | 100 | 50 | 0.000 | 2 |
| agent_risk | drift | 50 | 50 | 0.220 | 0 |
| agent_risk | merge | 29 | 0 | n/a | 4 |
| agent_risk | outcome | 40 | 30 | 0.167 | 0 |
| agent_risk | real | 3 | 0 | n/a | 0 |
| agent_risk | relaxation | 60 | 55 | 0.000 | 0 |
| agent_risk | rename | 30 | 0 | n/a | 0 |
| agent_risk | split | 40 | 0 | n/a | 0 |
| agent_risk | tighten | 30 | 0 | n/a | 5 |
| agent_risk | undo | 30 | 10 | 0.200 | 0 |

## Provenance

- agent_risk: {"commit": "a1ab24aaf3c1e5bfbe47a24eaf4cf411bf0b3f1b", "decision": "retry gate, harm ceiling 0.25, one-sided 95% Clopper-Pearson, harm = logged (A1)", "licence": "BSD-2-Clause", "llm": null, "package": "ai-agent-risk==0.1.0", "repository": "https://github.com/yzhao062/agent-risk", "venv": ".venv-agent_risk"}
