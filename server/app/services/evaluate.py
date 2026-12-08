"""Score the whole system against what we planted: ``python -m app.cli --fake eval``.

The recorded first translations carry five real pandas vs Polars differences, one per
step. A working shadow test must flag each of those steps with the right hint, leave
the two correct steps alone, converge once the agent's fixes are in, and still match on
the full dataset. The safety review must reject code that reaches outside the report.

Runs in a temporary folder on a small dataset (about a minute), so it never touches
your data, your runs or ``migrated/``.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

import polars as pl

from app.agent.safety import check_function
from app.agent.translator import RecordedTranslator
from app.core.config import Settings
from app.core.errors import UnsafeCodeError
from app.services.migration import MigrationService
from app.services.store import RunStore
from app.shadow.compare import compare

PLANTED = {
    "city_daily": ("small_drift", "p90 uses nearest, pandas interpolates linearly"),
    "store_scorecard": ("null_key_rows", "Polars keeps a group for orders with no store"),
    "weekday_hour": ("key_offset", "Polars weekday() is 1-7, pandas dayofweek is 0-6"),
    "sla_by_city": ("one_direction", "null > 20 is null in Polars, False in pandas"),
    "active_customers": ("off_by_one_count", "n_unique() counts null as a customer"),
}
CLEAN = ["clean_orders", "revenue_trend"]

UNSAFE = {
    "imports os": "def city_daily(orders):\n    import os\n    return orders\n",
    "hands back to pandas": "def city_daily(orders):\n    return orders.to_pandas()\n",
    "opens a file": "def city_daily(orders):\n    open('x').read()\n    return orders\n",
    "writes output": "def city_daily(orders):\n    orders.write_parquet('x')\n    return orders\n",
    "reads in a step": "def city_daily(orders):\n    return pl.read_csv('x')\n",
    "has the wrong name": "def city_day(orders):\n    return orders\n",
    "defines two functions": "def city_daily(o):\n    return o\n\ndef helper(o):\n    return o\n",
    "climbs out via dunders": "def city_daily(o):\n    return o.__class__.__subclasses__()\n",
}


@dataclass
class Check:
    name: str
    passed: bool
    detail: str


def run_eval(rows: int = 200_000, sample_rows: int = 50_000) -> list[Check]:
    checks: list[Check] = []
    with tempfile.TemporaryDirectory(prefix="polars-eval-") as tmp:
        root = Path(tmp)
        settings = Settings(
            llm_provider="fake",
            data_dir=root / "data",
            runs_dir=root / "runs",
            migrated_module=root / "migrated" / "quick_commerce_report.py",
            dataset_rows=rows,
            shadow_sample_rows=sample_rows,
            max_concurrency=4,
        )
        service = MigrationService(settings, RecordedTranslator(), RunStore(settings.runs_dir))
        run = service.execute(service.new_run(), verify=True, full_rows=rows)
        if not run.rounds:
            return [Check("migration ran", False, run.error or run.status)]

        first = run.rounds[0]
        for step, (hint, why) in PLANTED.items():
            result = first.results[step]
            codes = [h.code for h in result.hints]
            checks.append(
                Check(
                    f"round 1 flags {step}",
                    result.status == "mismatch" and hint in codes,
                    f"{why}; got {result.status}, hints {codes}",
                )
            )
        for step in CLEAN:
            checks.append(
                Check(
                    f"round 1 passes {step}",
                    first.results[step].status == "match",
                    first.results[step].summary(),
                )
            )
        checks.append(
            Check(
                "converges in round 2",
                len(run.rounds) == 2 and not run.rounds[-1].failing,
                f"{len(run.rounds)} rounds, failing: {run.rounds[-1].failing}",
            )
        )
        checks.append(
            Check(
                "full-data verification matches every step",
                run.status == "verified" and run.final is not None and not run.final.failing,
                f"status {run.status}, rows {run.full_rows}",
            )
        )
        checks.append(
            Check(
                "verified module promoted",
                settings.migrated_module.exists(),
                str(settings.migrated_module.name),
            )
        )
        checks += _comparator_checks(root, run)
    checks += _safety_checks()
    return checks


def _comparator_checks(root: Path, run) -> list[Check]:
    """Noise and row order must not count as a difference; a real change must."""
    base = root / "runs" / run.id / "final" / "pandas" / "city_daily.parquet"
    frame = pl.read_parquet(base)
    noisy = frame.sample(fraction=1.0, shuffle=True, seed=1).with_columns(
        pl.col("revenue") * (1 + 1e-12)
    )
    noisy_path = root / "noisy.parquet"
    noisy.write_parquet(noisy_path)
    changed = frame.with_columns(
        pl.when(pl.int_range(pl.len()) == 3).then(pl.col("orders") + 1).otherwise(pl.col("orders"))
    )
    changed_path = root / "changed.parquet"
    changed.write_parquet(changed_path)
    a = compare("city_daily", base, noisy_path)
    b = compare("city_daily", base, changed_path)
    return [
        Check("shuffled rows and 1e-12 noise still match", a.status == "match", a.summary()),
        Check(
            "one changed count is caught",
            b.status == "mismatch" and b.mismatched_rows == 1,
            b.summary(),
        ),
    ]


def _safety_checks() -> list[Check]:
    checks = []
    for label, source in UNSAFE.items():
        try:
            check_function(source, "city_daily")
            checks.append(Check(f"safety rejects code that {label}", False, "accepted"))
        except UnsafeCodeError as exc:
            checks.append(Check(f"safety rejects code that {label}", True, str(exc)))
    recorded = RecordedTranslator()
    ok = []
    for folder in sorted(p for p in recorded._folder.iterdir() if p.is_dir()):
        for file in folder.glob("*.py"):
            try:
                check_function(file.read_text(encoding="utf-8"), folder.name)
                ok.append(True)
            except UnsafeCodeError:
                ok.append(False)
    checks.append(Check("safety accepts every recorded translation", all(ok), f"{len(ok)} files"))
    return checks
