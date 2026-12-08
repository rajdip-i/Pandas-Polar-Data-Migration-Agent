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
