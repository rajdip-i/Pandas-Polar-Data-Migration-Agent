# How it works

```
server/
  legacy/quick_commerce_report.py   the pandas report: the spec, never edited
  migrated/quick_commerce_report.py the Polars report, written only after it verified
  app/
    data/generate.py                50 lakh fake quick-commerce orders, chunked NumPy
    agent/module.py                 split the legacy file into functions, assemble the new one
    agent/translator.py             translate() and fix(): Claude, or recorded answers offline
    agent/safety.py                 review generated code before it runs
    llm/prompts.py                  what the agent is told
    llm/recorded/                   the offline demo's translations (first try, then fixed)
    shadow/worker.py                run ONE module on ONE file in its own process
    shadow/runner.py                start the workers, side by side or one after the other
    shadow/compare.py               compare outputs, explain differences (hints)
    services/migration.py           the loop: translate, shadow, fix, repeat, verify
    services/evaluate.py            `cli eval`: score against the planted differences
    config/steps.json               keys and tolerances per report step
    main.py                         FastAPI
    cli.py                          command line
client/                             React dashboard
```

## The contract

The legacy module is a set of plain functions:

- `load(path)` reads the orders Parquet file;
- `clean_orders(raw)` returns the cleaned orders every step starts from;
- each name in `REPORT_STEPS` is `(orders) -> DataFrame`, one row per key, no index.

The migrated module keeps the same names, so the same worker can run either. In the Polars
version `load` returns `pl.scan_parquet(path)` and every function takes and returns a
`LazyFrame`; the worker collects each report step. That is where most of the speed and
memory comes from: each step reads only the columns it needs, and `clean_orders` builds its
table once so the steps do not repeat the cleaning.

## One round

1. **Assemble.** Every translated function is reviewed (`agent/safety.py`): one function
   with the right name; imports only `polars`, `datetime`, `math`; no `open`, `eval`, file
   writes, network or `os`; no `to_pandas()` (that would pass the test and defeat the
   point); only `load` may read, and only Parquet. A rejected function is replaced by a stub
   that raises, so the step shows as crashed with the reason, and the agent fixes it.
2. **Shadow run.** Two worker processes, `python -m app.shadow.worker`, one per engine, on
   the same sample file. Separate processes mean a crash cannot take the API down, a hung
   step can be killed, and each engine's peak memory is its own. The pandas output is
   computed once per run and reused, since the legacy code does not change.
3. **Compare.** Each step's two Parquet outputs are read back with Polars and normalised
   (numbers to Float64, dates to Datetime, categoricals to strings, NaN to null). Then:
   - **full** compare for report outputs: an outer join on the step's key columns
     (`steps.json`; null keys join to null keys), then rows only one side produced, and
     values that differ by more than `atol + rtol * |pandas|`;
   - **fingerprint** compare for the 50 lakh-row cleaned orders: row count, and per column
     nulls, distinct values, sum, min and max.
4. **Hints.** The comparator names patterns it recognises: rows only one engine kept whose
   key is empty (`null_key_rows`), a key that lines up once shifted by a constant
   (`key_offset`), a count exactly one higher everywhere (`off_by_one_count`), a value that is
   always higher on one side (`one_direction`), small differences both ways (`small_drift`).
   The hints describe the data; the agent decides what to change.
5. **Fix.** The agent gets, for each failing step: the pandas function, its current Polars
   function, the report with hints and sample rows, its earlier failed attempts, and (for
   report steps) the `clean_orders` it builds on. If `clean_orders` itself differs, only it
   is fixed that round, because every other step reads from it.

Rounds repeat until every step matches or `MAX_ROUNDS` is reached.

## Verification on every row

Fix rounds run on a sample (`SHADOW_SAMPLE_ROWS`, 5 lakh by default) because feedback in
seconds beats feedback in minutes. A sample can miss a rare case, so a converged run is then
checked on the whole dataset: pandas first, then Polars, one at a time so neither steals CPU
or memory from the other. Only if every step matches on every row is the module copied to
`migrated/` and the impact reported.

## What "impact" measures

- **Time**: load plus every step, inside the worker, excluding writing outputs. Polars'
  report steps are lazy, so their time includes the scan and filters they trigger.
- **Peak memory**: the operating system's high-water mark for the worker process (peak
  working set on Windows, `ru_maxrss` on Linux and macOS), taken *before* the cleaned
  orders are written out for the parity check, which is not part of the report.
- **Mismatches**: steps whose outputs are not identical.

Numbers depend on the machine; run `python -m app.cli bench` on yours.
