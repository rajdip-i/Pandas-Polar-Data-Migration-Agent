# Putting this on your CV

Interviewers remember a project with a before, an after and a way you proved it. Write the
numbers **you measured** on your machine (`python -m app.cli bench`), not the ones in this
README, and be ready to explain every one.

## Example bullets

> Built an LLM agent that migrated a 7-step pandas reporting pipeline to Polars, with
> **shadow testing**: both versions ran on the same 50 lakh-row dataset and every output was
> compared row by row; the agent fixed each mismatch from the diff report until all outputs
> were identical. Report time **about 4x faster** (22 s → 6 s), peak memory **3.1 GB →
> 1.7 GB (45% less)**, **0 data mismatches**.

> Caught five silent semantic differences between pandas and Polars (quantile interpolation,
> null group keys, ISO weekdays, null comparisons, `n_unique` on nulls) that a line-by-line
> port gets wrong without any error; wrote a comparator that names each pattern from the data.

> Added a safety review for generated code (AST checks: no I/O, no imports beyond Polars, no
> handing work back to pandas) and an evaluation harness that scores the system against
> planted differences in CI.

## Questions to be ready for

- *Why not just trust the LLM's translation?* Because the wrong translations here all run
  and look plausible. Only comparing outputs on real data finds them.
- *Why compare on a sample first?* Fast feedback for the fix loop; then a full-data check,
  because a sample can miss a rare case.
- *Where did the speed come from?* Lazy execution (each step reads only the columns it
  needs), building the cleaned table once, categoricals for low-cardinality text, and a
  filter instead of a full-table `unique()`. A literal line-by-line port is not automatically
  faster or lighter.
- *Why does the speed-up vary between runs and the memory saving not?* Polars spreads work
  over every core, so it feels whatever else the machine is doing; peak memory depends only
  on the data and the plan.
- *What if the pandas behaviour was wrong?* Reproduce it first, ship, then change it on
  purpose with its own review. Mixing a migration with a behaviour change makes both
  impossible to verify.
