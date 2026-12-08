"""Compare one step's pandas output with its Polars output and explain the difference.

Both outputs are read back from Parquet with Polars and normalised (every number to
Float64, every date or timestamp to microsecond Datetime, categoricals to strings), so a
pandas ``int64`` and a Polars ``u32`` count of the same rows are equal, while a real
difference in rows or values is not.

Two modes, set per step in ``app/config/steps.json``:

* ``full``: outer-join the two outputs on the step's key columns (missing keys join to
  missing keys) and compare every value: rows only one engine produced, and rows where a
  value differs beyond ``atol + rtol * |pandas|``.
* ``fingerprint``: for outputs with millions of rows (the cleaned orders), compare the row
  count and, per column, null count, distinct count, sum, min and max.

A mismatch comes back with sample rows and *hints*: patterns the comparator recognises,
such as a key column that is off by exactly one, or rows only one engine kept whose key
is empty. The hints go to the agent and to the dashboard; they describe the data, the
agent decides what to change.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import polars as pl

from app.schemas import ColumnDiff, Hint, StepResult

CONFIG = Path(__file__).resolve().parents[1] / "config" / "steps.json"
IN_PANDAS = "__in_pandas"
IN_POLARS = "__in_polars"
SUFFIX = "__polars"


@lru_cache
def step_specs() -> dict[str, Any]:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def spec_for(step: str) -> dict[str, Any]:
    specs = step_specs()
    spec = {**specs["defaults"], **specs["steps"].get(step, {})}
    spec.setdefault("keys", [])
    spec.setdefault("compare", "full")
    return spec


def normalise(frame: pl.DataFrame) -> pl.DataFrame:
    exprs = []
    for name, dtype in frame.schema.items():
        col = pl.col(name)
        if dtype.is_numeric() or dtype == pl.Boolean:
            expr = col.cast(pl.Float64)
            exprs.append(pl.when(expr.is_nan()).then(None).otherwise(expr).alias(name))
        elif dtype == pl.Date or isinstance(dtype, pl.Datetime):
            exprs.append(col.cast(pl.Datetime("us")).dt.replace_time_zone(None).alias(name))
        elif isinstance(dtype, pl.Categorical | pl.Enum):
            exprs.append(col.cast(pl.String))
        else:
            exprs.append(col)
    return frame.select(exprs)


def compare(step: str, pandas_path: Path, polars_path: Path) -> StepResult:
    spec = spec_for(step)
    left = normalise(pl.read_parquet(pandas_path))
    right = normalise(pl.read_parquet(polars_path))
    result = StepResult(
        step=step,
        status="match",
        compare=spec["compare"],
        pandas_rows=left.height,
        polars_rows=right.height,
        missing_columns=[c for c in left.columns if c not in right.columns],
        extra_columns=[c for c in right.columns if c not in left.columns],
    )
    if result.missing_columns or result.extra_columns:
        result.hints.append(
            Hint(
                code="columns",
                message=(
                    f"Column names differ: pandas has {result.missing_columns or 'nothing'} "
                    f"that Polars lacks, Polars has {result.extra_columns or 'nothing'} extra."
                ),
            )
        )
    if spec["compare"] == "fingerprint":
        _compare_fingerprint(result, left, right, spec)
    else:
        _compare_full(result, left, right, spec)
    if (
        result.missing_columns
        or result.extra_columns
        or result.only_pandas
        or result.only_polars
        or result.mismatched_rows
        or (spec["compare"] == "fingerprint" and result.columns)
    ):
        result.status = "mismatch"
    return result


# --------------------------------------------------------------------------- full


def _compare_full(result: StepResult, left: pl.DataFrame, right: pl.DataFrame, spec) -> None:
    keys = [k for k in spec["keys"] if k in left.columns and k in right.columns]
    if len(keys) != len(spec["keys"]):
        result.hints.append(
            Hint(code="keys", message=f"Key columns {spec['keys']} are not in both outputs.")
        )
        result.only_pandas, result.only_polars = left.height, right.height
        return
    for side, frame in (("pandas", left), ("Polars", right)):
        dupes = frame.height - frame.select(keys).unique().height
        if dupes:
            result.hints.append(
                Hint(
                    code="duplicate_keys",
                    message=f"{side} output has {dupes} duplicate rows on keys {keys}.",
                )
            )

    values = [c for c in left.columns if c in right.columns and c not in keys]
    joined = _join(left, right, keys)
    only_pandas = joined.filter(pl.col(IN_POLARS).is_null())
    only_polars = joined.filter(pl.col(IN_PANDAS).is_null())
    both = joined.filter(pl.col(IN_PANDAS) & pl.col(IN_POLARS))
    result.only_pandas, result.only_polars = only_pandas.height, only_polars.height

    masks = {c: _diff_mask(both, c, left.schema[c], spec) for c in values}
    any_diff = pl.any_horizontal(list(masks.values())) if masks else pl.lit(False)
    differing = both.with_columns(**{f"__d_{c}": m for c, m in masks.items()}).filter(any_diff)
    result.mismatched_rows = differing.height

    for column in values:
        rows = differing.filter(pl.col(f"__d_{column}"))
        if rows.height:
            result.columns.append(_column_diff(rows, column, left.schema[column]))

    result.samples = _samples(keys, differing, result.columns, only_pandas, only_polars, spec)
    result.hints += _hints(result, keys, left, right, only_pandas, only_polars, spec)


def _join(left: pl.DataFrame, right: pl.DataFrame, keys: list[str]) -> pl.DataFrame:
    return left.with_columns(pl.lit(True).alias(IN_PANDAS)).join(
        right.with_columns(pl.lit(True).alias(IN_POLARS)),
        on=keys,
        how="full",
        nulls_equal=True,
        coalesce=True,
        suffix=SUFFIX,
    )


def _diff_mask(frame: pl.DataFrame, column: str, dtype: pl.DataType, spec) -> pl.Expr:
    a, b = pl.col(column), pl.col(column + SUFFIX)
    null_differs = a.is_null() != b.is_null()
    if dtype == pl.Float64:
        tol = spec["atol"] + spec["rtol"] * a.abs()
        return (null_differs | ((a - b).abs() > tol)).fill_null(False)
    return (null_differs | (a != b)).fill_null(False)


def _column_diff(rows: pl.DataFrame, column: str, dtype: pl.DataType) -> ColumnDiff:
    diff = ColumnDiff(column=column, mismatches=rows.height)
    if dtype != pl.Float64:
        return diff
    stats = rows.select(
        d=(pl.col(column + SUFFIX) - pl.col(column)),
        rel=((pl.col(column + SUFFIX) - pl.col(column)).abs() / pl.col(column).abs()),
    ).drop_nulls()
    if stats.height:
        diff.max_abs_diff = _num(stats["d"].abs().max())
        rel = stats.filter(pl.col("rel").is_finite())["rel"]
        diff.median_rel_diff = _num(rel.median()) if rel.len() else None
        higher, lower = (stats["d"] > 0).sum(), (stats["d"] < 0).sum()
        diff.direction = (
            "polars_higher" if lower == 0 else "polars_lower" if higher == 0 else "mixed"
        )
    return diff


def _samples(keys, differing, columns, only_pandas, only_polars, spec) -> list[dict[str, Any]]:
    n = spec["sample_rows"]
    out: list[dict[str, Any]] = []
    cols = [c.column for c in columns]
    for row in differing.head(n).iter_rows(named=True):
        sample = {"side": "both", **{k: _json(row[k]) for k in keys}}
        for c in cols:
            if row[f"__d_{c}"]:
                sample[f"{c} (pandas)"] = _json(row[c])
                sample[f"{c} (polars)"] = _json(row[c + SUFFIX])
        out.append(sample)
    # A row only one engine produced: show its values under that engine's columns, so
    # the sample table has one set of columns. Shown columns: the differing ones if any.
    value_cols = cols or [
        c for c in only_pandas.columns if not c.startswith("__") and not c.endswith(SUFFIX)
    ]
    value_cols = [c for c in value_cols if c not in keys]
    for engine, frame in (("pandas", only_pandas), ("polars", only_polars)):
        for row in frame.head(max(1, n // 2)).iter_rows(named=True):
            sample = {"side": f"only {engine}", **{k: _json(row[k]) for k in keys}}
            for c in value_cols:
                value = row[c] if engine == "pandas" else row[c + SUFFIX]
                sample[f"{c} ({engine})"] = _json(value)
            out.append(sample)
    return out


def _hints(result, keys, left, right, only_pandas, only_polars, spec) -> list[Hint]:
    hints: list[Hint] = []
    for side, frame, other in (
        ("Polars", only_polars, "pandas"),
        ("pandas", only_pandas, "Polars"),
    ):
        for key in keys:
            empty = frame.filter(pl.col(key).is_null()).height
            if empty:
                hints.append(
                    Hint(
                        code="null_key_rows",
                        message=(
                            f"{empty} row(s) only in {side} have an empty `{key}`: {side} "
                            f"kept a group for missing {key} values, {other} did not."
                        ),
                    )
                )

    if result.only_pandas and result.only_polars:
        offset = _key_offset(left, right, keys, spec)
        if offset:
            key, k = offset
            hints.append(
                Hint(
                    code="key_offset",
                    message=(
                        f"`{key}` is shifted: Polars `{key}` = pandas `{key}` {k:+d}. "
                        f"Shifting it by {-k:+d} makes every row line up."
                    ),
                )
            )

    if result.only_pandas == 0 and result.only_polars == 0 and result.pandas_rows:
        for col in result.columns:
            hints += _value_hints(col, result.pandas_rows)
    if result.pandas_rows != result.polars_rows:
        hints.append(
            Hint(
                code="row_count",
                message=f"pandas returned {result.pandas_rows} rows, Polars {result.polars_rows}.",
            )
        )
    return hints


def _value_hints(col: ColumnDiff, rows: int) -> list[Hint]:
    hints: list[Hint] = []
    share = f"{col.mismatches} of {rows} rows"
    if col.max_abs_diff is not None and col.direction != "mixed":
        way = "higher" if col.direction == "polars_higher" else "lower"
        if col.max_abs_diff == 1 and col.column.endswith(("s", "count", "customers")):
            hints.append(
                Hint(
                    code="off_by_one_count",
                    message=(
                        f"`{col.column}` is exactly 1 {way} in Polars in {share}: one extra "
                        f"value is being counted per group (a missing value counted as a value?)."
                    ),
                )
            )
            return hints
        hints.append(
            Hint(
                code="one_direction",
                message=(
                    f"`{col.column}` is {way} in Polars in all {share} that differ "
                    f"(median relative difference {100 * (col.median_rel_diff or 0):.2f}%): "
                    f"a systematic difference, not noise. Check which rows each engine counts "
                    f"in the denominator."
                ),
            )
        )
    elif col.median_rel_diff is not None and col.median_rel_diff < 0.05:
        hints.append(
            Hint(
                code="small_drift",
                message=(
                    f"`{col.column}` differs in {share}, both up and down, by a small amount "
                    f"(median {100 * col.median_rel_diff:.2f}%): looks like a different default "
                    f"method (quantile interpolation, ddof, rounding), not different rows."
                ),
            )
        )
    return hints


def _key_offset(left, right, keys, spec) -> tuple[str, int] | None:
    """Find an integer key that, shifted by a constant, makes every row line up."""
    for key in keys:
        if left.schema[key] != pl.Float64:
            continue
        for k in (1, -1, 2, -2):
            shifted = right.with_columns(pl.col(key) - k)
            joined = _join(left, shifted, keys)
            unmatched = joined.filter(pl.col(IN_PANDAS).is_null() | pl.col(IN_POLARS).is_null())
            if unmatched.height == 0:
                return key, k
    return None


# -------------------------------------------------------------------- fingerprint


def fingerprint(frame: pl.DataFrame) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {"__table__": {"rows": frame.height}}
    for name, dtype in frame.schema.items():
        col = pl.col(name)
        exprs = [col.null_count().alias("nulls"), col.n_unique().alias("distinct")]
        if dtype == pl.Float64:
            exprs += [col.sum().alias("sum"), col.min().alias("min"), col.max().alias("max")]
        elif dtype == pl.String or isinstance(dtype, pl.Datetime):
            exprs += [col.min().alias("min"), col.max().alias("max")]
        row = frame.select(exprs).row(0, named=True)
        stats[name] = {k: _json(v) for k, v in row.items()}
    return stats


def _compare_fingerprint(result: StepResult, left, right, spec) -> None:
    a, b = fingerprint(left), fingerprint(right)
    for column in [c for c in a if c in b]:
        bad = []
        for stat, va in a[column].items():
            vb = b[column].get(stat)
            if isinstance(va, float) and isinstance(vb, float):
                same = abs(va - vb) <= spec["atol"] + 1e-9 * abs(va)  # sums of millions
            else:
                same = va == vb
            if not same:
                bad.append(stat)
                result.samples.append(
                    {"side": "both", "column": column, "stat": stat, "pandas": va, "polars": vb}
                )
        if bad and column != "__table__":
            result.columns.append(ColumnDiff(column=column, mismatches=len(bad)))
    if a["__table__"]["rows"] != b["__table__"]["rows"]:
        result.mismatched_rows = abs(a["__table__"]["rows"] - b["__table__"]["rows"])
        result.hints.append(
            Hint(
                code="row_count",
                message=(
                    f"pandas kept {a['__table__']['rows']} rows, Polars "
                    f"{b['__table__']['rows']}: check de-duplication and filters."
                ),
            )
        )
    for col in result.columns:
        stats = [s["stat"] for s in result.samples if s.get("column") == col.column]
        result.hints.append(
            Hint(
                code="fingerprint",
                message=f"`{col.column}` differs in {', '.join(stats)}.",
            )
        )


# ------------------------------------------------------------------------- utils


def _num(value: Any) -> float | None:
    return None if value is None else float(value)


def _json(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, float):
        return round(value, 6)
    return value
