def sla_by_city(orders: pl.LazyFrame) -> pl.LazyFrame:
    """Share of orders that missed the 20-minute promise, per city."""
    return (
        orders.with_columns((pl.col("delivery_minutes") > SLA_MINUTES).alias("late"))
        .group_by("city")
        .agg(
            pl.len().alias("orders"),
            pl.col("late").sum().alias("late_orders"),
            pl.col("late").mean().alias("late_share"),
            pl.col("delivery_minutes").median().alias("median_delivery"),
        )
    )
