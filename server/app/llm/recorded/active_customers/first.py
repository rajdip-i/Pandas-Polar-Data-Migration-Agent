def active_customers(orders: pl.LazyFrame) -> pl.LazyFrame:
    """Monthly active customers per city and the share who ordered more than once."""
    df = orders.with_columns(pl.col("order_ts").dt.strftime("%Y-%m").alias("month"))
    per_customer = df.group_by(["city", "month", "customer_id"]).agg(pl.len().alias("n"))
    repeat = per_customer.group_by(["city", "month"]).agg(
        (pl.col("n") >= 2).mean().alias("repeat_rate")
    )
    out = df.group_by(["city", "month"]).agg(pl.col("customer_id").n_unique().alias("customers"))
    return out.join(repeat, on=["city", "month"], how="left")
