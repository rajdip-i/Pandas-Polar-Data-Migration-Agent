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
