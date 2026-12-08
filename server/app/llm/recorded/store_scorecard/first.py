def store_scorecard(orders: pl.LazyFrame) -> pl.LazyFrame:
    """Every dark store: revenue, its rank and its share of revenue in its city."""
    stores = orders.group_by(["city", "store_id"]).agg(
        pl.len().alias("orders"),
        pl.col("net_amount").sum().alias("revenue"),
        pl.col("delivery_minutes").mean().alias("avg_delivery"),
    )
    return stores.with_columns(
        pl.col("revenue").rank(method="dense", descending=True).over("city").alias("rank"),
        (pl.col("revenue") / pl.col("revenue").sum().over("city")).alias("revenue_share"),
    ).sort(["city", "rank"])
