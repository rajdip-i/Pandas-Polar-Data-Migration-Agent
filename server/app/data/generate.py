"""Generate a fake quick-commerce orders table: 50 lakh rows by default.

One row per order event from a made-up 10-minute-delivery app across eight Indian
cities, September to November 2026. The columns are the ones in the brief (city, store,
items, amount, delivery time) plus the handful any real export has (order id, timestamp,
customer, payment, status).

The data is clean enough to report on and messy in the ways real exports are, because
those are exactly the places where pandas and Polars disagree:

* about 3% of city names arrive in the wrong case, some with a trailing space;
* about 0.8% of orders have no store id (a dark-store mapping gap);
* about 4% are guest checkouts with no customer id;
* about 5% are cancelled, so they have no delivery time;
* about 0.2% of events are sent twice (exact duplicates).

Everything is vectorised NumPy written in chunks, so 50 lakh rows take seconds and a
few hundred MB, not minutes and gigabytes. The same seed always gives the same file.
"""

from __future__ import annotations

import argparse
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

CHUNK_ROWS = 500_000
START = datetime(2026, 9, 1)
DAYS = 91  # 1 Sep to 30 Nov 2026

# City, short code, share of orders, number of dark stores.
CITIES: list[tuple[str, str, float, int]] = [
    ("Bengaluru", "BLR", 0.20, 38),
    ("Mumbai", "BOM", 0.19, 36),
    ("Delhi", "DEL", 0.18, 34),
    ("Hyderabad", "HYD", 0.11, 24),
    ("Pune", "PNQ", 0.10, 22),
    ("Chennai", "MAA", 0.09, 20),
    ("Kolkata", "CCU", 0.07, 16),
    ("Ahmedabad", "AMD", 0.06, 14),
]

# Orders by hour of day: a breakfast bump and a big evening peak.
HOUR_WEIGHTS = np.array(
    [2, 1, 1, 1, 1, 2, 4, 7, 9, 8, 6, 6, 7, 6, 5, 5, 6, 8, 10, 12, 13, 11, 8, 4],
    dtype=float,
)
PAYMENTS = ["UPI", "Card", "COD", "Wallet"]
PAYMENT_WEIGHTS = [0.68, 0.16, 0.11, 0.05]
CUSTOMERS = 600_000


@dataclass(frozen=True)
class Shares:
    """How often each kind of mess shows up."""

    dirty_city: float = 0.03
    missing_store: float = 0.008
    guest: float = 0.04
    cancelled: float = 0.05
    duplicate: float = 0.002


def _store_catalog() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Every dark store: its id, its city index, and how slow it is (minutes added)."""
    rng = np.random.default_rng(1234)
    ids: list[str] = []
    city_idx: list[int] = []
    for i, (_, code, _, n) in enumerate(CITIES):
        ids += [f"{code}-{k:03d}" for k in range(1, n + 1)]
        city_idx += [i] * n
    slowness = rng.gamma(2.0, 1.2, size=len(ids))  # a few stores are much slower
    return np.array(ids), np.array(city_idx), slowness


def _chunk(rng: np.random.Generator, n: int, first_id: int, shares: Shares) -> pa.Table:
    store_ids, store_city, store_slow = _store_catalog()
    city_names = np.array([c[0] for c in CITIES])
    weights = np.array([c[2] for c in CITIES])

    city = rng.choice(len(CITIES), size=n, p=weights / weights.sum())
    # Pick a store inside the order's city; a few stores per city are much busier.
    store = np.empty(n, dtype=np.int64)
    for i in range(len(CITIES)):
        mask = city == i
        candidates = np.flatnonzero(store_city == i)
        pop = np.minimum(np.random.default_rng(i).zipf(1.6, size=len(candidates)), 20)
        pop = pop.astype(float)
        store[mask] = rng.choice(candidates, size=int(mask.sum()), p=pop / pop.sum())

    day = rng.integers(0, DAYS, size=n)
    # Weekends get more orders: move some weekday orders onto the next weekend.
    weekday = (day + START.weekday()) % 7
    move = (weekday < 5) & (rng.random(n) < 0.08)
    day[move] = day[move] + (5 - weekday[move]) + rng.integers(0, 2, size=int(move.sum()))
    day = np.clip(day, 0, DAYS - 1)
    hour = rng.choice(24, size=n, p=HOUR_WEIGHTS / HOUR_WEIGHTS.sum())
    seconds = day * 86_400 + hour * 3_600 + rng.integers(0, 3_600, size=n)
    ts = np.datetime64(START, "s") + seconds.astype("timedelta64[s]")

    items = (rng.poisson(3.2, size=n) + 1).clip(1, 25)
    unit_price = rng.lognormal(mean=4.35, sigma=0.45, size=n)  # about Rs 85 per item
    amount = np.round(items * unit_price + rng.normal(0, 6, size=n).clip(-20, 40), 2)
    amount = np.maximum(amount, 19.0)

    peak = np.isin(hour, [19, 20, 21])
    minutes = (
        rng.lognormal(mean=2.45, sigma=0.32, size=n)
        + store_slow[store]
        + np.where(peak, 3.5, 0.0)
        + 0.25 * items
    )
    minutes = np.round(minutes, 1)

    cancelled = rng.random(n) < shares.cancelled
    guest = rng.random(n) < shares.guest
    customer = (rng.zipf(1.25, size=n) % CUSTOMERS) + 100_000
    payment = rng.choice(len(PAYMENTS), size=n, p=PAYMENT_WEIGHTS)

    raw_city = pa.array(city_names).take(pa.array(city))
    dirty = rng.random(n)
    lower = pa.array(dirty < shares.dirty_city * 0.75)
    upper = pa.array((dirty >= shares.dirty_city * 0.75) & (dirty < shares.dirty_city))
    lowered = pc.binary_join_element_wise(pc.utf8_lower(raw_city), "", " ")
    raw_city = pc.if_else(lower, lowered, raw_city)
    raw_city = pc.if_else(upper, pc.utf8_upper(raw_city), raw_city)

    store_arr = pa.array(store_ids).take(pa.array(store))
    no_store = pa.array(rng.random(n) < shares.missing_store)
    store_arr = pc.if_else(no_store, pa.scalar(None, pa.string()), store_arr)

    table = pa.table(
        {
            "order_id": pa.array(np.arange(first_id, first_id + n, dtype=np.int64)),
            "order_ts": pa.array(ts.astype("datetime64[us]")),
            "city": raw_city,
            "store_id": store_arr,
            "customer_id": pa.array(customer.astype(np.int64), mask=guest),
            "items": pa.array(items.astype(np.int64)),
            "amount": pa.array(amount),
            "payment": pa.array(np.array(PAYMENTS)).take(pa.array(payment)),
            "status": pa.array(np.where(cancelled, "cancelled", "delivered")),
            "delivery_minutes": pa.array(minutes, mask=cancelled),
        }
    )

    # Re-send a few events: exact duplicates, appended so the original comes first.
    dup = np.flatnonzero(rng.random(n) < shares.duplicate)
    if len(dup):
        table = pa.concat_tables([table, table.take(pa.array(dup))])
    return table


def generate(path: Path, rows: int, seed: int = 7, shares: Shares | None = None) -> dict:
    """Write ``rows`` orders (plus about 0.2% duplicate events) to ``path`` as Parquet."""
    shares = shares or Shares()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + ".tmp.parquet")
    started = time.perf_counter()
    written = 0
    writer: pq.ParquetWriter | None = None
    try:
        for i, start in enumerate(range(0, rows, CHUNK_ROWS)):
            n = min(CHUNK_ROWS, rows - start)
            table = _chunk(np.random.default_rng([seed, i]), n, 10_000_001 + start, shares)
            if writer is None:
                writer = pq.ParquetWriter(tmp, table.schema, compression="zstd")
            writer.write_table(table, row_group_size=CHUNK_ROWS)
            written += table.num_rows
    finally:
        if writer is not None:
            writer.close()
    tmp.replace(path)
    return {
        "path": str(path),
        "orders": rows,
        "rows": written,
        "size_mb": round(path.stat().st_size / 1e6, 1),
        "seconds": round(time.perf_counter() - started, 1),
    }


def sample(source: Path, target: Path, rows: int, seed: int = 7) -> dict:
    """Write a random sample of ``rows`` rows from ``source``, keeping the file's order."""
    table = pq.read_table(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    if rows >= table.num_rows:
        pq.write_table(table, target, compression="zstd")
        return {"path": str(target), "rows": table.num_rows}
    rng = np.random.default_rng(seed)
    idx = np.sort(rng.choice(table.num_rows, size=rows, replace=False))
    pq.write_table(table.take(pa.array(idx)), target, compression="zstd")
    return {"path": str(target), "rows": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the fake quick-commerce orders.")
    parser.add_argument("--rows", type=int, default=5_000_000)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out", type=Path, default=Path("data/orders.parquet"))
    args = parser.parse_args()
    print(generate(args.out, args.rows, args.seed))


if __name__ == "__main__":
    main()
