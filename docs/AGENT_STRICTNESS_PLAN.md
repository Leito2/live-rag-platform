# Plan: make the agent less strict without making it less safe

> **Outcome (2026-11-18): done in two iterations, no change to the prompt, grader or check.** Step 0 showed that all
> 15 non-answers were `uncited`, none `ungrounded`: the model cited with `【1】` (later also `[1, 2]`), and wrote
> `5 000`, which our parser did not read. Fixing the parser took false abstention from 0.38 to 0.00 and plain
> questions from 0.50 to 1.00 on three samples of 30 (README, "Final test, local rehearsal"). The hypotheses and
> steps below were written before measuring and are kept as the record of what was assumed.

## Problem (measured, n=30, `docs/results/m8/`)
The agent never answered an unanswerable question and always cited, but it refuses too much:

| Metric | Now | Target |
|---|---|---|
| False abstention (answerable question ended in an abstention) | 0.33 | <= 0.15 |
| Answers retracted after they started streaming | 0.43 to 0.47 | <= 0.20 |
| Correct on plain ("simple") questions | 0.50 | >= 0.80 |
| Abstention recall (unanswerable questions) | 1.00 | stays 1.00 |
| Figure hallucination on answers left on screen | not separated yet | does not rise |

The simple questions being the worst is the useful clue: the failure is not hard reasoning, it is a check or a
grader rejecting a correct answer.

## What is not known
Every abstention and retraction carries a reason (`no_relevant_sources` from the grader, `uncited`,
`ungrounded` from the figure check) but the summaries only count them together. The cause named in the README is
a hypothesis. Do not change anything before this is measured.

## Step 0: measure why (no model cost for the code, one free run)
1. Add to `rag_eval.generation.summarize` the counts per reason (abstentions and retractions), and per kind.
2. For every `ungrounded` retraction record which figures were missing from the sources (the figures only, never
   the answer text), so patterns show up: list markers (`1.`), figures taken from the question, dates, derived
   sums, figures that live in a chunk the grader dropped.
3. Run `make final-test-local` once (n=30, about 16 minutes, $0). Output: a table reason by kind.

## Step 1: fix the cause that Step 0 shows, cheapest first
- **Figure check false positives** (`ragcore.domain.grounding`): ignore list markers and figures that the
  question itself contains; check against every retrieved chunk, not only the ones the grader kept; keep the
  separator normalisation. Pure functions: unit tests with the real false positives as fixtures.
- **Prompt:** ask for a short answer, only figures that appear in the sources, one citation per claim. The model
  writes 185 tokens on average; shorter answers carry fewer figures that can fail.
- **Grader too harsh** (`no_relevant_sources` on answerable questions): compare `grade=False` against the
  default on the same questions (the ablation switch already exists) and soften the grading prompt.
- **Retract UX:** only if the above is not enough. Verify each sentence as it completes and stop the stream at
  the first unsupported one, so the user never sees a long answer taken back. More code, so last.

## Step 2: accept or roll back
- Compare on the same 30 questions (seed 11) and on a second sample (seed 12, n=30), because n=30 moves a rate by
  3 points per question and one sample can be overfitted. The free-tier quota allows both in a day.
- Accept a change only if false abstention and retraction fall **and** abstention recall stays 1.00 **and**
  figure hallucination on shown answers does not rise. Otherwise revert it.
- `make eval` (the CI retrieval gate) must stay green; update `eval/baseline.json` only for an intentional change.
- Record the before and after numbers in the README; no answer text.

## Order of work and cost
Step 0 (half a day), Step 1 (one change per commit, each measured), Step 2 after each change. Total model cost
$0 (Groq free tier); the risk is the daily quota, so one n=30 run per evaluation, preflight first.
