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
