"""Shadow testing: run the pandas report and the Polars report on the same data.

Each engine runs in its own worker process (:mod:`app.shadow.worker`). In a fix round
the two run at the same time, the way a shadow deployment runs the new pipeline beside
the old one; for the final verification they run one after the other, so neither steals
CPU or memory from the other and the timings are fair.

Then every step is compared (:mod:`app.shadow.compare`) and the round's verdict is the
list of steps whose outputs differ.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path

from app.core.config import SERVER_DIR
from app.schemas import EngineMetrics, StepResult
from app.shadow.compare import compare

logger = logging.getLogger(__name__)


def start_worker(module: Path, data: Path, out: Path, steps: list[str] | None = None):
    out.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "app.shadow.worker",
        "--module",
        str(module.resolve()),
        "--input",
        str(data.resolve()),
        "--out",
        str(out.resolve()),
    ]
    if steps:
        cmd += ["--steps", ",".join(steps)]
    log = (out / "worker.log").open("w", encoding="utf-8")
    return subprocess.Popen(cmd, cwd=SERVER_DIR, stdout=log, stderr=subprocess.STDOUT)


def wait_worker(proc: subprocess.Popen, out: Path, timeout: int) -> EngineMetrics:
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        return EngineMetrics(engine="?", rows=0, error=f"worker killed after {timeout}s")
    metrics_path = out / "metrics.json"
    if not metrics_path.exists():
        log = (out / "worker.log").read_text(encoding="utf-8", errors="replace")
        return EngineMetrics(engine="?", rows=0, error=log[-2000:] or f"exit {proc.returncode}")
    data = json.loads(metrics_path.read_text(encoding="utf-8"))
    rows = data.get("steps", {}).get("clean_orders", {}).get("rows") or 0
    return EngineMetrics(
        engine=data.get("engine", "?"),
        rows=rows,
        load_seconds=data.get("load_seconds"),
        compute_seconds=data.get("compute_seconds"),
        total_seconds=data.get("total_seconds"),
        peak_mb=data.get("peak_mb"),
        baseline_mb=data.get("baseline_mb"),
        steps=data.get("steps", {}),
        error=data.get("error"),
    )


def run_engines(
    jobs: list[tuple[Path, Path]],
    data: Path,
    *,
    parallel: bool,
    timeout: int,
) -> list[EngineMetrics]:
    """Run each (module, out_dir) job on ``data``; at the same time if ``parallel``."""
    if parallel:
        procs = [(start_worker(m, data, o), o) for m, o in jobs]
        return [wait_worker(p, o, timeout) for p, o in procs]
    return [wait_worker(start_worker(m, data, o), o, timeout) for m, o in jobs]


def compare_outputs(
    steps: list[str],
    pandas_out: Path,
    polars_out: Path,
    pandas: EngineMetrics,
    polars: EngineMetrics,
) -> dict[str, StepResult]:
    results: dict[str, StepResult] = {}
    for step in steps:
        p_step, q_step = pandas.steps.get(step, {}), polars.steps.get(step, {})
        pandas_file, polars_file = pandas_out / f"{step}.parquet", polars_out / f"{step}.parquet"
        if not pandas_file.exists():
            raise RuntimeError(
                f"the legacy pandas report failed at {step}: "
                f"{p_step.get('error') or pandas.error or 'no output'}"
            )
        error = q_step.get("error") or (polars.error if not q_step else None)
        if error or not polars_file.exists():
            result = StepResult(step=step, status="crash", error=error or "no output written")
        else:
            try:
                result = compare(step, pandas_file, polars_file)
            except Exception as exc:  # a frame the comparator cannot read is a failed step
                result = StepResult(step=step, status="crash", error=f"compare failed: {exc}")
        result.pandas_seconds = p_step.get("seconds")
        result.polars_seconds = q_step.get("seconds")
        results[step] = result
    return results
