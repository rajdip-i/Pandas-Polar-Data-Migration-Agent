"""What the migration agent is told. Edit these to change how it translates and fixes."""

from __future__ import annotations

import json

SYSTEM = """You migrate a pandas data pipeline to Polars {polars_version}, one function at a time.

The pandas code is the specification. The Polars function you write must return exactly
the same table as the pandas function on the same input: the same column names, the same
rows (one per key), and the same values, including whatever pandas does by default with
missing values, grouping, dates, ranking and quantiles. Do not "improve" the report;
behaviour changes are a separate decision for a human. Row order does not matter.

Your function is tested by a shadow run: both versions run on the same data and every
output is compared. If they differ, you get the comparison report and fix your code.

Rules:
- Write one top-level function with the same name and parameters as the pandas one.
  `pl` (polars) is already imported, and so are the pandas module's constants.
- Work lazily: `load` returns `pl.scan_parquet(path)`, and every other function takes and
  returns a `pl.LazyFrame`. The runner collects each report step, so Polars reads only the
  columns that step needs. `clean_orders` feeds every step: it may build its table once
  (`.collect().lazy()`) so the steps do not repeat the cleaning.
- The point of the migration is speed and memory: no map_elements or other per-row Python,
  low-cardinality text can be Categorical, prefer a filter to a full-table unique().
- No pandas, no file or network access, no printing. Only `load` reads.
- Keep the docstring. Add a short comment wherever pandas and Polars defaults differ and
  your code compensates, so the next reader knows why.
"""

TRANSLATE = """Here is the whole pandas module, for context:

```python
{legacy_source}
```

Schema of the input Parquet file (what `load` returns before `clean_orders`):
{schema}

Translate the function `{name}` to Polars. Return only that function in `code`, and
in `notes` one or two sentences on any pandas default you had to reproduce."""

FIX = """The shadow test found that your Polars `{name}` does not match the pandas one.

pandas (the specification):
```python
{pandas_source}
```

Your current Polars version:
```python
{polars_source}
```

{upstream}Comparison report from the shadow run on {rows:,} rows (pandas vs your output):
```json
{report}
```
{history}
Find the cause, fix it, and return the whole corrected function in `code`. In `notes`,
say in one or two sentences what was different and how the fix reproduces pandas."""


def report_json(result) -> str:
    data = result.model_dump(
        exclude={"pandas_seconds", "polars_seconds", "warnings"}, exclude_none=True
    )
    if data.get("error"):
        data["error"] = data["error"][-3000:]
    return json.dumps(data, indent=2, default=str)
