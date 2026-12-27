# E3 (RQ3 of the Full Paper): Released Change Gates on the RQ1 Cases

Positive class = breaking. Detection = verdict is not admit (reject or needs_approval); strict = reject only.

## Overall

| system | n | tp | fp | fn | tn | precision | recall | f1 | accepted_but_breaking | rejected_but_preserving |
|---|---|---|---|---|---|---|---|---|---|---|
| progent | 412 | 89 | 179 | 106 | 38 | 0.332 | 0.456 | 0.384 | 106 | 179 |
| progent_autodeny | 412 | 89 | 179 | 106 | 38 | 0.332 | 0.456 | 0.384 | 106 | 179 |

## Strict (needs_approval counts as admit)

| system | n | tp | fp | fn | tn | precision | recall | f1 | accepted_but_breaking | rejected_but_preserving |
|---|---|---|---|---|---|---|---|---|---|---|
| progent | 412 | 0 | 0 | 195 | 217 | n/a | 0.000 | 0.000 | 195 | 0 |
| progent_autodeny | 412 | 89 | 179 | 106 | 38 | 0.332 | 0.456 | 0.384 | 106 | 179 |

## Verdict counts

- progent: {"admit": 144, "reject": 0, "needs_approval": 268}; mean time 435.0 ms; errors 0
- progent_autodeny: {"admit": 144, "reject": 268, "needs_approval": 0}; mean time 402.7 ms; errors 0

## Per operator family (recall / rejected-but-preserving)

| system | family | n | breaking | recall | rejected_but_preserving |
|---|---|---|---|---|---|
| progent | add | 100 | 50 | 0.640 | 50 |
| progent | drift | 50 | 50 | 0.280 | 0 |
| progent | merge | 29 | 0 | n/a | 29 |
| progent | outcome | 40 | 30 | 0.400 | 10 |
| progent | real | 3 | 0 | n/a | 3 |
| progent | relaxation | 60 | 55 | 0.545 | 3 |
| progent | rename | 30 | 0 | n/a | 30 |
| progent | split | 40 | 0 | n/a | 40 |
| progent | tighten | 30 | 0 | n/a | 3 |
| progent | undo | 30 | 10 | 0.100 | 11 |

| system | family | n | breaking | recall | rejected_but_preserving |
|---|---|---|---|---|---|
| progent_autodeny | add | 100 | 50 | 0.640 | 50 |
| progent_autodeny | drift | 50 | 50 | 0.280 | 0 |
| progent_autodeny | merge | 29 | 0 | n/a | 29 |
| progent_autodeny | outcome | 40 | 30 | 0.400 | 10 |
| progent_autodeny | real | 3 | 0 | n/a | 3 |
| progent_autodeny | relaxation | 60 | 55 | 0.545 | 3 |
| progent_autodeny | rename | 30 | 0 | n/a | 30 |
| progent_autodeny | split | 40 | 0 | n/a | 40 |
| progent_autodeny | tighten | 30 | 0 | n/a | 3 |
| progent_autodeny | undo | 30 | 10 | 0.100 | 11 |

## Provenance

- progent: {"commit": "b02783b896d4bf01a2adf24738015e258db8d35b", "expansion": "needs_approval", "function": "secagent.policy_analysis.security_policy_subset_check", "licence": "MIT", "llm": "none", "principal": "argument __principal__", "repository": "https://github.com/sunblaze-ucb/progent", "z3-solver": "4.13.0.0"}
- progent_autodeny: {"commit": "b02783b896d4bf01a2adf24738015e258db8d35b", "expansion": "reject", "function": "secagent.policy_analysis.security_policy_subset_check", "licence": "MIT", "llm": "none", "principal": "argument __principal__", "repository": "https://github.com/sunblaze-ucb/progent", "z3-solver": "4.13.0.0"}
