"""Run one report module (pandas or Polars) on one input file, in its own process.

The shadow runner starts one of these per engine, so each engine gets a clean process:
its peak memory is its own, a crash cannot take the API down, and a hung step can be
killed. It imports nothing but the module it is told to run, so the pandas worker never
loads Polars and the other way round.

    python -m app.shadow.worker --module legacy/quick_commerce_report.py \
        --input data/orders_sample.parquet --out runs/x/pandas

Writes ``<out>/<step>.parquet`` for every step that ran and ``<out>/metrics.json`` with
the time per step, errors (tracebacks) and peak memory of the whole process.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import threading
import time
import traceback
from pathlib import Path
from types import ModuleType
from typing import Any

import psutil


class PeakMemory:
    """Peak resident memory of this process, in MB.

    Uses the operating system's own high-water mark where there is one (peak working set
    on Windows, ru_maxrss on Linux and macOS) and a 20 ms sampler as a fallback, so short
    spikes inside native code (Polars, Arrow, NumPy) are still counted.
    """

    def __init__(self) -> None:
        self._proc = psutil.Process()
        self._sampled = self._proc.memory_info().rss
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._sample, daemon=True)
        self.baseline_mb = self._proc.memory_info().rss / 1e6

    def __enter__(self) -> PeakMemory:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join()

    def _sample(self) -> None:
        while not self._stop.wait(0.02):
            self._sampled = max(self._sampled, self._proc.memory_info().rss)

    @property
    def peak_mb(self) -> float:
        peak = self._sampled
        info = self._proc.memory_info()
        peak = max(peak, getattr(info, "peak_wset", 0))  # Windows
        try:
            import resource  # not on Windows

            maxrss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            peak = max(peak, maxrss if sys.platform == "darwin" else maxrss * 1024)
        except ImportError:
            pass
        return peak / 1e6


def load_module(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"report_{path.stem}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot import {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _is_lazy(frame: Any) -> bool:
    return hasattr(frame, "collect") and hasattr(frame, "sink_parquet")


def write_frame(frame: Any, path: Path) -> int:
    """Write a pandas or Polars frame to Parquet without importing either here."""
    if _is_lazy(frame):  # Polars LazyFrame: stream it to disk
        frame.sink_parquet(path)
        return _parquet_rows(path)
    if hasattr(frame, "write_parquet"):  # Polars
        frame.write_parquet(path)
        return frame.height
    if hasattr(frame, "to_parquet"):  # pandas
        if not _is_default_index(frame):
            frame = frame.reset_index()
        frame.to_parquet(path, index=False)
        return len(frame)
    raise TypeError(f"step returned {type(frame).__name__}, not a DataFrame")


def _parquet_rows(path: Path) -> int:
    import polars as pl  # only reached by a Polars module, which has imported it already

    return pl.scan_parquet(path).select(pl.len()).collect().item()


def _is_default_index(frame: Any) -> bool:
    index = frame.index
    return index.name is None and getattr(index, "nlevels", 1) == 1 and index.dtype.kind == "i"


def run(module_path: Path, input_path: Path, out: Path, steps: list[str] | None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    metrics: dict[str, Any] = {"module": str(module_path), "input": str(input_path), "steps": {}}
    started = time.perf_counter()
    with PeakMemory() as memory:
        metrics["baseline_mb"] = round(memory.baseline_mb, 1)
        try:
            module = load_module(module_path)
            metrics["engine"] = _engine_name(module)
            if metrics["engine"] == "pandas":
                # pandas imports pyarrow lazily on its first read_parquet. Import it now so
                # a cold import (seconds on some machines) is not billed as "load" time.
                import pyarrow.parquet  # noqa: F401
            t = time.perf_counter()
            raw = module.load(str(input_path))
            metrics["load_seconds"] = round(time.perf_counter() - t, 3)
        except Exception:
            metrics["error"] = traceback.format_exc(limit=8)
            metrics["peak_mb"] = round(memory.peak_mb, 1)
            metrics["total_seconds"] = round(time.perf_counter() - started, 3)
            return metrics

        wanted = steps or ["clean_orders", *module.REPORT_STEPS]
        orders = None
        for name in ["clean_orders", *[s for s in wanted if s != "clean_orders"]]:
            record: dict[str, Any] = {}
            metrics["steps"][name] = record
            if name != "clean_orders" and orders is None:
                record["error"] = "skipped: clean_orders failed"
                continue
            fn = getattr(module, name, None)
            if fn is None:
                record["error"] = f"the module has no function {name}()"
                continue
            t = time.perf_counter()
            try:
                result = fn(raw) if name == "clean_orders" else fn(orders)
                if _is_lazy(result):
                    record["lazy"] = True
                    if name != "clean_orders":
                        # A lazy step does its work here: scan, clean and aggregate,
                        # reading only the columns this step needs.
                        result = result.collect()
                record["seconds"] = round(time.perf_counter() - t, 3)
            except Exception:
                record["seconds"] = round(time.perf_counter() - t, 3)
                record["error"] = _short_traceback(module_path)
                continue
            if name == "clean_orders":
                orders = result
                del raw
            elif name in wanted:
                try:
                    record["rows"] = write_frame(result, out / f"{name}.parquet")
                except Exception:
                    record["error"] = _short_traceback(module_path)
                del result
        # Peak memory of the report itself, before the parity check below.
        metrics["peak_mb"] = round(memory.peak_mb, 1)

        # The cleaned orders are written last, only so the shadow test can fingerprint
        # them: millions of rows, which would otherwise inflate the peak above.
        if orders is not None and "clean_orders" in wanted:
            record = metrics["steps"]["clean_orders"]
            try:
                record["rows"] = write_frame(orders, out / "clean_orders.parquet")
            except Exception:
                record["error"] = _short_traceback(module_path)
        metrics["peak_mb_with_check"] = round(memory.peak_mb, 1)
    metrics["total_seconds"] = round(time.perf_counter() - started, 3)
    metrics["compute_seconds"] = round(
        metrics.get("load_seconds", 0)
        + sum(s.get("seconds", 0) for s in metrics["steps"].values()),
        3,
    )
    return metrics


def _engine_name(module: ModuleType) -> str:
    if "polars" in sys.modules and getattr(module, "pl", None) is not None:
        return "polars"
    if "pandas" in sys.modules and getattr(module, "pd", None) is not None:
        return "pandas"
    return "unknown"


def _short_traceback(module_path: Path) -> str:
    """The exception plus the frames inside the report module, not the whole stack."""
    exc_type, exc, tb = sys.exc_info()
    frames = [f for f in traceback.extract_tb(tb) if Path(f.filename) == module_path.resolve()]
    lines = traceback.format_list(frames[-3:]) if frames else []
    return "".join(lines) + "".join(traceback.format_exception_only(exc_type, exc))


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one report module on one input.")
    parser.add_argument("--module", type=Path, required=True)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--steps", default="", help="comma-separated; default: all")
    args = parser.parse_args()
    steps = [s for s in args.steps.split(",") if s] or None
    metrics = run(args.module.resolve(), args.input, args.out, steps)
    (args.out / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
