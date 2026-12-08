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
