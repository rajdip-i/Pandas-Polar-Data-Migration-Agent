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
