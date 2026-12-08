import polars as pl

from app.data.generate import generate


def test_columns_and_mess(orders):
    df = pl.read_parquet(orders)
    assert df.columns == [
        "order_id",
        "order_ts",
        "city",
        "store_id",
        "customer_id",
        "items",
        "amount",
        "payment",
        "status",
        "delivery_minutes",
    ]
    assert df.height > 60_000  # plus re-sent duplicate events
    assert df["order_id"].n_unique() == 60_000
    assert df["store_id"].null_count() > 0
    assert df["customer_id"].null_count() > 0
    cancelled = df.filter(pl.col("status") == "cancelled")
    assert cancelled["delivery_minutes"].null_count() == cancelled.height
    assert df["city"].n_unique() > 8  # dirty spellings
    assert df["city"].str.strip_chars().str.to_titlecase().n_unique() == 8


def test_same_seed_same_file(tmp_path):
    a, b = tmp_path / "a.parquet", tmp_path / "b.parquet"
    generate(a, 5_000, seed=11)
    generate(b, 5_000, seed=11)
    assert pl.read_parquet(a).equals(pl.read_parquet(b))
