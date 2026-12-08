def weekday_hour(orders: pl.LazyFrame) -> pl.LazyFrame:
    """Order volume and delivery time by weekday (Monday = 0) and hour."""
    return (
        orders.with_columns(pl.col("order_ts").dt.weekday().alias("weekday"))
        .group_by(["weekday", "hour"])
        .agg(
            pl.len().alias("orders"),
            pl.col("delivery_minutes").mean().alias("avg_delivery"),
        )
    )
