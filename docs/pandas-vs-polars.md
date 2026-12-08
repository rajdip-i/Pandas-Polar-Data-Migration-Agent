# Where pandas and Polars disagree

A line-by-line port of pandas code to Polars usually *runs*. It just does not always return
the same numbers, because the two libraries made different choices about defaults. None of
these is a bug in either library, and none of them raises an error. They only show up when
you compare outputs on real data, which is the job of the shadow test.

The five below are planted in the sample report. The recorded first translations in
[`server/app/llm/recorded/`](../server/app/llm/recorded/) make each mistake once, and the
shadow test catches all five.

| Step | pandas | Polars | What the shadow test sees | Fix |
|---|---|---|---|---|
| `city_daily` | `Series.quantile(0.9)` interpolates **linearly** | `Expr.quantile(0.9)` defaults to **nearest** | p90 differs in about half the rows, up and down, by ~0.1% (`small_drift`) | `quantile(0.9, interpolation="linear")` |
| `store_scorecard` | `groupby` **drops rows whose key is missing** (`dropna=True`) | `group_by` keeps a **null group** | rows only in Polars with an empty `store_id`, and every store's share of city revenue slightly off (`null_key_rows`) | `filter(pl.col("store_id").is_not_null())` before grouping |
| `weekday_hour` | `dt.dayofweek`: **Monday = 0** … Sunday = 6 | `dt.weekday()`: ISO, **Monday = 1** … Sunday = 7 | 24 rows only in pandas (weekday 0), 24 only in Polars (weekday 7); shifting by one lines everything up (`key_offset`) | `dt.weekday() - 1` |
| `sla_by_city` | `NaN > 20` is **False**, so cancelled orders count as "not late" and stay in the mean | `null > 20` is **null**, and `mean()` skips it | `late_share` higher in Polars in every city by ~5% (`one_direction`) | `(... > 20).fill_null(False)` |
| `active_customers` | `nunique()` and `groupby` **skip missing** customer ids | `n_unique()` counts **null as one more value** | `customers` exactly 1 higher in every row (`off_by_one_count`) | `drop_nulls().n_unique()`, and filter nulls before the per-customer group |

## Others worth knowing

These are not planted, but they are the next ones you will meet:

- **`std` / `var`**: both default to `ddof=1`, but NumPy's `np.std` defaults to `ddof=0`. If
  the pandas code calls NumPy, check.
- **Rounding**: pandas/NumPy round half to even (`round(2.5) == 2`). Polars 1.x defaults to
  half to even too, but older versions rounded half away from zero.
- **Integer columns with nulls**: pandas (with NumPy dtypes) turns them into `float64`; Polars
  keeps `Int64` with nulls. Values match, dtypes do not: compare numbers as numbers.
- **Sorting nulls**: pandas puts NaN last by default; Polars puts nulls first unless
  `nulls_last=True`.
- **`rank`**: pandas returns floats (`1.0, 2.0`), Polars returns integers for `dense`/`ordinal`.
  Same values, different dtype.
- **String case**: `str.title()` and `str.to_titlecase()` agree on simple words but can differ
  on apostrophes and digits ("o'brien", "3rd").
- **Empty groups**: pandas `groupby` on a categorical column shows unobserved categories
  (`observed=False` was the default before pandas 3); Polars only returns groups that exist.
- **Duplicate handling**: `drop_duplicates(keep="first")` keeps the first row in file order;
  Polars `unique(keep="first")` does too, but `unique()` with the default `keep="any"` does not
  promise which one.

The comparator normalises the harmless differences (dtypes, row order, NaN vs null) so that
only differences in rows and values are reported.
