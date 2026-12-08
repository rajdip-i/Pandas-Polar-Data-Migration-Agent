from datetime import date

import polars as pl

from app.shadow.compare import compare


def write(tmp_path, name, frame):
    path = tmp_path / f"{name}.parquet"
    frame.write_parquet(path)
    return path


def base():
    return pl.DataFrame(
        {
            "city": ["Pune", "Pune", "Delhi"],
            "order_date": [date(2026, 9, 1), date(2026, 9, 2), date(2026, 9, 1)],
            "orders": [10, 12, 30],
            "revenue": [100.0, 120.5, 300.25],
            "avg_basket": [1.0, 2.0, 3.0],
            "avg_items": [1.0, 1.0, 1.0],
            "p90_delivery": [20.0, 21.0, 22.0],
        }
    )


def test_order_and_dtypes_do_not_matter(tmp_path):
    a = write(tmp_path, "a", base())
    b = write(
        tmp_path,
        "b",
        base().reverse().with_columns(pl.col("orders").cast(pl.UInt32)),
    )
    assert compare("city_daily", a, b).status == "match"


def test_value_drift_is_reported(tmp_path):
    a = write(tmp_path, "a", base())
    b = write(tmp_path, "b", base().with_columns(pl.Series("p90_delivery", [20.1, 20.9, 22.0])))
    result = compare("city_daily", a, b)
    assert result.status == "mismatch"
    assert result.mismatched_rows == 2
    assert [c.column for c in result.columns] == ["p90_delivery"]
    assert "small_drift" in [h.code for h in result.hints]
    assert result.samples[0]["p90_delivery (pandas)"] == 20.0


def test_null_key_group_is_explained(tmp_path):
    frame = pl.DataFrame(
        {
            "city": ["Pune", "Pune"],
            "store_id": ["PNQ-001", "PNQ-002"],
            "orders": [5, 6],
            "revenue": [1.0, 2.0],
            "avg_delivery": [1.0, 1.0],
            "rank": [1.0, 2.0],
            "revenue_share": [0.5, 0.5],
        }
    )
    extra = pl.concat(
        [
            frame,
            pl.DataFrame(
                {
                    "city": ["Pune"],
                    "store_id": [None],
                    "orders": [1],
                    "revenue": [0.1],
                    "avg_delivery": [1.0],
                    "rank": [3.0],
                    "revenue_share": [0.1],
                },
                schema=frame.schema,
            ),
        ]
    )
    result = compare("store_scorecard", write(tmp_path, "a", frame), write(tmp_path, "b", extra))
    assert result.only_polars == 1
    assert "null_key_rows" in [h.code for h in result.hints]


def test_key_offset_is_found(tmp_path):
    grid = pl.DataFrame(
        {
            "weekday": [0, 1, 2],
            "hour": [9, 9, 9],
            "orders": [5, 6, 7],
            "avg_delivery": [1.0, 2.0, 3.0],
        }
    )
    shifted = grid.with_columns(pl.col("weekday") + 1)
    result = compare("weekday_hour", write(tmp_path, "a", grid), write(tmp_path, "b", shifted))
    hint = next(h for h in result.hints if h.code == "key_offset")
    assert "+1" in hint.message


def test_missing_column(tmp_path):
    a = write(tmp_path, "a", base())
    b = write(tmp_path, "b", base().drop("avg_items"))
    result = compare("city_daily", a, b)
    assert result.status == "mismatch"
    assert result.missing_columns == ["avg_items"]
