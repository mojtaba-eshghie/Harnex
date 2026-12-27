# Supplementary Study: The Monitor Against an Assessment of the Rule Text

This study is not reported in the paper. It compares the verdicts of the v1 monitor on 210 recorded sessions with the
verdicts of two assessors who judged the same sessions against the natural language business logic rules that the
benchmark gives its agent. The two assessors are LLM agents (Claude Opus and Claude Sonnet), one run per application.
They are not people. The protocol, the results, the causes of disagreement and the limits are described in the
supplementary material (`appendix/supplement.pdf`, section "Supplementary Study: Assessment Against the Benchmarks'
Rule Text"). The folder keeps the name of the script that writes it, `experiments/offline/rq2_assessment.py`.

The tables are in `rq2_assessment.md` and `rq2_assessment.csv`.

- `in/` holds the 210 sessions the assessors judged, 30 per application, with neutral ids and without any verdict.
- `key/key.csv` maps each id to the recorded session and to the verdict of the v1 monitor. The assessors did not see it.
- `ASSESSOR.md` holds the instructions every assessor got.
- `verdicts/` holds the verdicts, one file per application and assessor.
- `rules/` holds the rule text of the two SOPBench applications as the assessors got it. It is the benchmark's
  instructions to its agent followed by the table of tools and conditions. For the other applications the rule text
  is the policy file in `bench/raw/tau2/`.

AgentDojo is left out, because it gives its agent no rule text. Only rules about the order of calls and about what an
earlier result must have shown are judged, and the assessors do not see the conversation with the user.

`round1/` keeps a first round that is not reported. In it the SOPBench assessors got only the table of tools and
conditions, without the benchmark's instructions to its agent, and every tool result was cut after 800 characters
(`in_round1_cut/`). Both were corrected and the assessment was repeated on the same sessions.

To recompute the tables: `py -3.11 experiments/offline/rq2_assessment.py score results/rq2_assessment`
