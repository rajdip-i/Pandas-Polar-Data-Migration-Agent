# Migrating your own pandas code

The sample report is a stand-in. To point the agent at your own pipeline:

1. **Shape it as functions.** Put your pipeline in one module with `load(path)`,
   `clean_orders(raw)` (rename freely, see below) and one function per output table, listed in
   `REPORT_STEPS`. Each output function returns a DataFrame with plain columns and no index.
   Most notebooks become this in an hour: one cell per function.

2. **Say how to compare each output.** Add an entry per step to
   [`server/app/config/steps.json`](../server/app/config/steps.json): the key columns that
   identify a row, `"compare": "full"` for aggregated outputs, `"fingerprint"` for anything
   with millions of rows. Loosen `rtol`/`atol` only if you mean it (summing millions of
   floats in a different order can move the last digits; a percentage that moves is a bug).

3. **Point the settings at it.** In `server/.env`:

   ```
   LEGACY_MODULE=/abs/path/to/your_report.py
   MIGRATED_MODULE=/abs/path/to/your_report_polars.py
   LLM_PROVIDER=anthropic
   ANTHROPIC_API_KEY=...
   ```

4. **Bring your data.** Put a Parquet file at `server/data/orders.parquet` with an
   `orders.json` next to it (`{"orders": N}`) and set `DATASET_ROWS=N`, so the app uses it
   instead of generating the fake one. Or adapt `ensure_dataset` in
   [`services/migration.py`](../server/app/services/migration.py) to read yours.

5. **Run it.** `uv run python -m app.cli migrate`, or press *Run migration* in the dashboard.

The fixed names `load` and `clean_orders` live in `agent/module.py` (`translatable`) and
`shadow/worker.py`; rename them there if your pipeline has a different first step.

## Before you trust it

- The shadow test proves the two versions agree **on the data you gave it**. Use real data,
  with its nulls, duplicates and odd spellings, and as much of it as you can. A clean sample
  hides exactly the cases that differ.
- Read the diff. The agent writes comments where it compensated for a pandas default; those
  are the lines to review, and sometimes the pandas behaviour was the bug. Changing it is a
  separate, deliberate decision, made after the migration, not during it.
- Keep running both for a while. In production, "shadow mode" means the new pipeline runs
  beside the old one on live data and only alerts, until enough days have matched.
