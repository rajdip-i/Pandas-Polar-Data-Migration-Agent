"""Daily quick-commerce ops report, the Polars version.

Migrated from quick_commerce_report.py by the Polars Migration Agent and shadow-tested against it:
every step returned the same rows and values as the pandas version on the same data.
Run 20261202-092603-058c.
"""

from __future__ import annotations

import polars as pl

SLA_MINUTES = 20

REPORT_STEPS = [
    "city_daily",
    "store_scorecard",
    "weekday_hour",
    "sla_by_city",
    "active_customers",
    "revenue_trend",
]


def load(path: str) -> pl.LazyFrame:
    return pl.scan_parquet(path)


def clean_orders(raw: pl.LazyFrame) -> pl.LazyFrame:
    """Fix city names, drop re-sent events, add the date columns every step uses."""
    return (
        raw.with_columns(pl.col("city").str.strip_chars().str.to_titlecase())
        # Same rule as drop_duplicates(keep="first"): keep each order's first event.
        # A filter is much lighter than unique(), which builds the whole table twice.
        .filter(pl.col("order_id").is_first_distinct())
        .with_columns(
            pl.col("order_ts").dt.truncate("1d").alias("order_date"),
            pl.col("order_ts").dt.hour().cast(pl.Int32).alias("hour"),
            pl.when(pl.col("status") == "delivered")
            .then(pl.col("amount"))
            .otherwise(0.0)
            .alias("net_amount"),
        )
        # Low-cardinality text as categoricals: 4 bytes a row instead of a string each.
        .with_columns(pl.col("city", "store_id", "payment", "status").cast(pl.Categorical))
        # Every report step reads this table: build it once, then let each step stay lazy.
        .collect()
        .lazy()
    )


def city_daily(orders: pl.LazyFrame) -> pl.LazyFrame:
    """Orders, revenue, basket size and p90 delivery time per city per day."""
    return orders.group_by(["city", "order_date"]).agg(
        pl.len().alias("orders"),
        pl.col("net_amount").sum().alias("revenue"),
        pl.col("amount").mean().alias("avg_basket"),
        pl.col("items").mean().alias("avg_items"),
        # pandas Series.quantile interpolates linearly; Polars defaults to "nearest".
        pl.col("delivery_minutes").quantile(0.9, interpolation="linear").alias("p90_delivery"),
    )


def store_scorecard(orders: pl.LazyFrame) -> pl.LazyFrame:
    """Every dark store: revenue, its rank and its share of revenue in its city."""
    # pandas groupby drops rows whose key is missing (dropna=True), so orders with no
    # store_id are not a "store" and do not count towards the city total either.
    stores = (
        orders.filter(pl.col("store_id").is_not_null())
        .group_by(["city", "store_id"])
        .agg(
            pl.len().alias("orders"),
            pl.col("net_amount").sum().alias("revenue"),
            pl.col("delivery_minutes").mean().alias("avg_delivery"),
        )
    )
    return stores.with_columns(
        pl.col("revenue").rank(method="dense", descending=True).over("city").alias("rank"),
        (pl.col("revenue") / pl.col("revenue").sum().over("city")).alias("revenue_share"),
    ).sort(["city", "rank"])


def weekday_hour(orders: pl.LazyFrame) -> pl.LazyFrame:
    """Order volume and delivery time by weekday (Monday = 0) and hour."""
    # Polars dt.weekday() is ISO: Monday = 1 ... Sunday = 7. pandas dayofweek is Monday = 0.
    weekday = (pl.col("order_ts").dt.weekday() - 1).cast(pl.Int32).alias("weekday")
    return (
        orders.with_columns(weekday)
        .group_by(["weekday", "hour"])
        .agg(
            pl.len().alias("orders"),
            pl.col("delivery_minutes").mean().alias("avg_delivery"),
        )
    )


def sla_by_city(orders: pl.LazyFrame) -> pl.LazyFrame:
    """Share of orders that missed the 20-minute promise, per city."""
    # In pandas, NaN > 20 is False, so cancelled orders (no delivery time) count as
    # "not late" and stay in the denominator. In Polars, null > 20 is null and mean()
    # skips it. fill_null(False) reproduces the pandas report.
    late = (pl.col("delivery_minutes") > SLA_MINUTES).fill_null(False).alias("late")
    return (
        orders.with_columns(late)
        .group_by("city")
        .agg(
            pl.len().alias("orders"),
            pl.col("late").sum().alias("late_orders"),
            pl.col("late").mean().alias("late_share"),
            pl.col("delivery_minutes").median().alias("median_delivery"),
        )
    )


def active_customers(orders: pl.LazyFrame) -> pl.LazyFrame:
    """Monthly active customers per city and the share who ordered more than once."""
    df = orders.with_columns(pl.col("order_ts").dt.strftime("%Y-%m").alias("month"))
    # Guest checkouts have no customer_id. pandas nunique() and groupby() both skip
    # missing values; Polars n_unique() and group_by() treat null as one more value.
    known = df.filter(pl.col("customer_id").is_not_null())
    per_customer = known.group_by(["city", "month", "customer_id"]).agg(pl.len().alias("n"))
    repeat = per_customer.group_by(["city", "month"]).agg(
        (pl.col("n") >= 2).mean().alias("repeat_rate")
    )
    out = df.group_by(["city", "month"]).agg(
        pl.col("customer_id").drop_nulls().n_unique().alias("customers")
    )
    return out.join(repeat, on=["city", "month"], how="left")


def revenue_trend(orders: pl.LazyFrame) -> pl.LazyFrame:
    """Daily revenue per city with a 7-day rolling average."""
    daily = (
        orders.group_by(["city", "order_date"])
        .agg(pl.col("net_amount").sum().alias("revenue"))
        .sort(["city", "order_date"])
    )
    return daily.with_columns(
        pl.col("revenue").rolling_mean(7, min_samples=1).over("city").alias("revenue_7d")
    )
