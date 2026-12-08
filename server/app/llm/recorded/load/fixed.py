def load(path: str) -> pl.LazyFrame:
    return pl.scan_parquet(path)
