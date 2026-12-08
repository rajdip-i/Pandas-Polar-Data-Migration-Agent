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
