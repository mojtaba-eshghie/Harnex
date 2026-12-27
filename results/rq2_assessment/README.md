# RQ2.2: The Monitor Against an Independent Assessment of the Rule Text

Written by `experiments/offline/rq2_assessment.py`. The tables are in `rq2_assessment.md` and `rq2_assessment.csv`.

- `in/` holds the 210 sessions the assessors judged, 30 per application, with neutral ids and without any verdict.
- `key/key.csv` maps each id to the recorded session and to the verdict of the v1 monitor. The assessors did not see it.
- `ASSESSOR.md` holds the instructions every assessor got.
- `verdicts/` holds the verdicts, one file per application and assessor.
- `rules/` holds the rule text of the two SOPBench applications as the assessors got it: the benchmark's instructions
  to its agent followed by the table of tools and conditions. For the other applications the rule text is the policy
  file in `bench/raw/tau2/`.

The two assessors are LLM agents (Claude Opus and Claude Sonnet), one run per application. They are not people.

`round1/` keeps a first round that is not reported. In it the SOPBench assessors got only the table of tools and
conditions, without the benchmark's instructions to its agent, and every tool result was cut after 800 characters
(`in_round1_cut/`). Both were corrected and the assessment was repeated on the same sessions.

To recompute the tables: `py -3.11 experiments/offline/rq2_assessment.py score results/rq2_assessment`
