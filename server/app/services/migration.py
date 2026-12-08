"""The migration loop: translate, shadow-test, fix what differs, repeat, then verify.

1. **Translate** every function of the legacy module (``load``, ``clean_orders`` and each
   report step) to Polars, in parallel.
2. **Shadow round** on a sample: run the pandas report and the Polars candidate on the
   same rows (at the same time, in separate processes) and compare every step's output.
3. **Fix** the steps that differ or crash: the agent gets the pandas function, its own
   Polars function, the comparison report with hints and its earlier failed attempts. If
   the cleaned orders differ, only ``clean_orders`` is fixed that round, because every
   other step reads from it.
4. Repeat until every step matches or ``MAX_ROUNDS`` is reached.
5. **Verify** on the full dataset (50 lakh rows by default): pandas, then Polars, one at a
   time so the timings are fair, every step compared again. Only a run that matches on
   every row is promoted to ``migrated/``.
"""

from __future__ import annotations

import json
import logging
import secrets
import shutil
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import polars as pl

from app.agent.module import LegacyModule, build_module, read_legacy, stub
from app.agent.safety import check_function
from app.agent.translator import Translation, Translator
from app.core.config import Settings
from app.core.errors import AppError, UnsafeCodeError
from app.data.generate import generate, sample
from app.schemas import Attempt, EngineMetrics, Impact, Round, Run, StepResult
from app.services.store import RunStore
from app.shadow.runner import compare_outputs, run_engines

logger = logging.getLogger(__name__)

MODULE_NAME = "quick_commerce_report.py"


def new_run_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)


class MigrationService:
    def __init__(self, settings: Settings, translator: Translator, store: RunStore) -> None:
        self.settings = settings
        self.translator = translator
        self.store = store

    # ------------------------------------------------------------------ data

    def ensure_dataset(self, rows: int | None = None) -> Path:
        path = self.settings.dataset_path
        meta = path.with_suffix(".json")
        wanted = rows or self.settings.dataset_rows
        if path.exists() and meta.exists():
            info = json.loads(meta.read_text(encoding="utf-8"))
            if info.get("orders") == wanted:
                return path
        logger.info("Generating %s orders into %s", f"{wanted:,}", path)
        info = generate(path, wanted, self.settings.dataset_seed)
        meta.write_text(json.dumps(info, indent=2), encoding="utf-8")
        return path

    def ensure_sample(self, rows: int) -> Path:
        path = self.settings.sample_path
        meta = path.with_suffix(".json")
        source = self.settings.dataset_path
        stamp = {"rows": rows, "source_mtime": source.stat().st_mtime}
        if path.exists() and meta.exists() and json.loads(meta.read_text()) == stamp:
            return path
        sample(source, path, rows, self.settings.dataset_seed)
        meta.write_text(json.dumps(stamp), encoding="utf-8")
        return path

    def dataset_info(self) -> dict:
        path = self.settings.dataset_path
        meta = path.with_suffix(".json")
        if not path.exists():
            return {"exists": False, "rows": 0, "path": str(path)}
        info = json.loads(meta.read_text(encoding="utf-8")) if meta.exists() else {}
        return {
            "exists": True,
            "path": str(path),
            "orders": info.get("orders"),
            "rows": info.get("rows"),
            "size_mb": round(path.stat().st_size / 1e6, 1),
            "schema": {k: str(v) for k, v in pl.read_parquet_schema(path).items()},
        }

    # ------------------------------------------------------------------- run

    def new_run(self, *, sample_rows: int | None = None, max_rounds: int | None = None) -> Run:
        legacy = read_legacy(self.settings.legacy_module)
        run = Run(
            id=new_run_id(),
            created=datetime.now().isoformat(timespec="seconds"),
            provider=self.translator.name,
            model=self.translator.model,
            sample_rows=sample_rows or self.settings.shadow_sample_rows,
            max_rounds=max_rounds or self.settings.max_rounds,
            steps=["clean_orders", *legacy.report_steps],
            legacy={name: legacy.functions[name] for name in legacy.translatable},
        )
        self.store.save(run)
        return run

    def execute(
        self,
        run: Run,
        *,
        verify: bool = True,
        full_rows: int | None = None,
        on_update: Callable[[Run], None] | None = None,
    ) -> Run:
        def update(phase: str | None = None, **fields) -> None:
            if phase is not None:
                run.phase = phase
            for k, v in fields.items():
                setattr(run, k, v)
            self.store.save(run)
            if on_update:
                on_update(run)

        started = time.perf_counter()
        try:
            update("Preparing data", status="running")
            full = self.ensure_dataset(full_rows)
            data = self.ensure_sample(run.sample_rows)
            legacy = read_legacy(self.settings.legacy_module)
            schema = "\n".join(f"- {k}: {v}" for k, v in pl.read_parquet_schema(full).items())

            update(f"Translating {len(legacy.translatable)} functions")
            code = self._translate_all(run, legacy, schema)

            for number in range(1, run.max_rounds + 1):
                update(f"Shadow round {number} on {run.sample_rows:,} rows")
                rnd = self._shadow_round(run, legacy, code, number, data)
                run.rounds.append(rnd)
                self.store.save(run)
                if not rnd.failing:
                    break
                if number == run.max_rounds:
                    break
                to_fix = self._steps_to_fix(rnd)
                update(f"Fixing {', '.join(to_fix)}")
                rnd.fixed = to_fix
                self._fix(run, legacy, code, rnd, to_fix, number + 1)

            last = run.rounds[-1]
            if last.failing:
                update(
                    "",
                    status="failed",
                    error=f"Still differs after {run.max_rounds} rounds: "
                    f"{', '.join(last.failing)}.",
                )
                return run
            if not verify:
                update("", status="converged")
                return run

            update(f"Verifying on all {self._rows(full):,} rows (pandas, then Polars)")
            final = self._verify(run, legacy, full)
            run.final = final
            run.full_rows = final.input_rows
            run.impact = self._impact(final)
            if final.failing:
                update(
                    "",
                    status="failed",
                    error=f"Matched on the sample but not on the full data: "
                    f"{', '.join(final.failing)}. Run again with a larger SHADOW_SAMPLE_ROWS.",
                )
                return run
            self._promote(run)
            update("", status="verified")
            return run
        except AppError as exc:
            update("", status="error", error=str(exc))
            return run
        except Exception as exc:  # keep the run record useful even on a bug
            logger.exception("run %s failed", run.id)
            update("", status="error", error=f"{type(exc).__name__}: {exc}")
            return run
        finally:
            run.finished = datetime.now().isoformat(timespec="seconds")
            logger.info("run %s %s in %.0fs", run.id, run.status, time.perf_counter() - started)
            self.store.save(run)

    # --------------------------------------------------------------- phases

    def _translate_all(self, run: Run, legacy: LegacyModule, schema: str) -> dict[str, str]:
        names = legacy.translatable
        with ThreadPoolExecutor(self.settings.max_concurrency) as pool:
            done = list(pool.map(lambda n: self.translator.translate(legacy, n, schema), names))
        code: dict[str, str] = {}
        for name, t in zip(names, done, strict=True):
            code[name] = t.code
            run.attempts[name] = [Attempt(round=1, code=t.code, notes=t.notes, kind="translate")]
        self.store.save(run)
        return code

    def _shadow_round(
        self, run: Run, legacy: LegacyModule, code: dict[str, str], number: int, data: Path
    ) -> Round:
        started = time.perf_counter()
        folder = self.store.folder(run.id) / f"round_{number}"
        module, rejected, warnings = self._write_module(run, legacy, code, folder / MODULE_NAME)
        pandas_out = self.store.folder(run.id) / "pandas_sample"
        polars_out = folder / "polars"
        jobs = [(module, polars_out)]
        cached = (pandas_out / "metrics.json").exists()
        if not cached:
            jobs.insert(0, (legacy.path, pandas_out))
        metrics = run_engines(
            jobs,
            data,
            parallel=self.settings.shadow_parallel,
            timeout=self.settings.worker_timeout_seconds,
        )
        if cached:
            pandas = EngineMetrics.model_validate(
                json.loads((self.store.folder(run.id) / "pandas_metrics.json").read_text())
            )
            polars = metrics[0]
        else:
            pandas, polars = metrics
            if pandas.error:
                raise AppError(f"The legacy pandas report itself failed: {pandas.error}")
            (self.store.folder(run.id) / "pandas_metrics.json").write_text(
                pandas.model_dump_json(), encoding="utf-8"
            )

        results = compare_outputs(run.steps, pandas_out, polars_out, pandas, polars)
        if polars.error:  # the module did not import, or load() failed
            for result in results.values():
                result.status, result.error = "crash", polars.error
        for name, reason in rejected.items():
            if name in results:
                results[name].status = "crash"
                results[name].error = f"Rejected before running: {reason}"
        for name, notes in warnings.items():
            if name in results:
                results[name].warnings = notes
        return Round(
            number=number,
            input_rows=pandas.rows,
            results=results,
            pandas=pandas,
            polars=polars,
            seconds=round(time.perf_counter() - started, 2),
        )

    def _write_module(self, run: Run, legacy: LegacyModule, code: dict[str, str], path: Path):
        """Check every function, stub out the unsafe ones, write the module."""
        safe: dict[str, str] = {}
        rejected: dict[str, str] = {}
        warnings: dict[str, list[str]] = {}
        for name, source in code.items():
            try:
                review = check_function(source, name)
                safe[name] = source
                if review.warnings:
                    warnings[name] = review.warnings
            except UnsafeCodeError as exc:
                rejected[name] = str(exc)
                safe[name] = stub(name, str(exc))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(build_module(legacy, safe, run.id), encoding="utf-8")
        return path, rejected, warnings

    @staticmethod
    def _steps_to_fix(rnd: Round) -> list[str]:
        polars = rnd.polars
        if polars is not None and polars.error:
            return ["load"]
        if "clean_orders" in rnd.failing:
            return ["clean_orders"]
        return rnd.failing

    def _fix(
        self,
        run: Run,
        legacy: LegacyModule,
        code: dict[str, str],
        rnd: Round,
        steps: list[str],
        next_round: int,
    ) -> None:
        upstream = None if "clean_orders" in steps else code["clean_orders"]

        def one(step: str) -> Translation:
            result = rnd.results.get(step) or StepResult(
                step=step, status="crash", error=rnd.polars.error if rnd.polars else None
            )
            return self.translator.fix(
                legacy,
                step,
                code[step],
                result,
                upstream=None if step in ("load", "clean_orders") else upstream,
                history=run.attempts.get(step, []),
                rows=rnd.input_rows,
            )

        with ThreadPoolExecutor(self.settings.max_concurrency) as pool:
            fixes = list(pool.map(one, steps))
        for step, t in zip(steps, fixes, strict=True):
            code[step] = t.code
            run.attempts.setdefault(step, []).append(
                Attempt(round=next_round, code=t.code, notes=t.notes, kind="fix")
            )
        self.store.save(run)

    def _verify(self, run: Run, legacy: LegacyModule, full: Path) -> Round:
        started = time.perf_counter()
        folder = self.store.folder(run.id) / "final"
        module = self.store.folder(run.id) / f"round_{len(run.rounds)}" / MODULE_NAME
        pandas_out, polars_out = folder / "pandas", folder / "polars"
        pandas, polars = run_engines(
            [(legacy.path, pandas_out), (module, polars_out)],
            full,
            parallel=False,
            timeout=self.settings.worker_timeout_seconds,
        )
        if pandas.error:
            raise AppError(f"The legacy pandas report failed on the full data: {pandas.error}")
        results = compare_outputs(run.steps, pandas_out, polars_out, pandas, polars)
        if polars.error:
            for result in results.values():
                result.status, result.error = "crash", polars.error
        return Round(
            number=0,
            input_rows=pandas.rows,
            results=results,
            pandas=pandas,
            polars=polars,
            seconds=round(time.perf_counter() - started, 2),
        )

    @staticmethod
    def _impact(final: Round) -> Impact:
        p, q = final.pandas, final.polars
        assert p is not None and q is not None
        p_s, q_s = p.compute_seconds or 0.0, q.compute_seconds or 0.0
        p_mb, q_mb = p.peak_mb or 0.0, q.peak_mb or 0.0
        return Impact(
            rows=final.input_rows,
            pandas_seconds=p_s,
            polars_seconds=q_s,
            speedup=round(p_s / q_s, 1) if q_s else 0.0,
            pandas_peak_mb=p_mb,
            polars_peak_mb=q_mb,
            memory_saved_pct=round(100 * (1 - q_mb / p_mb), 1) if p_mb else 0.0,
            mismatches=len(final.failing),
            steps_matched=len(final.results) - len(final.failing),
            steps_total=len(final.results),
        )

    def _promote(self, run: Run) -> None:
        source = self.store.folder(run.id) / f"round_{len(run.rounds)}" / MODULE_NAME
        target = self.settings.migrated_module
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)

    @staticmethod
    def _rows(path: Path) -> int:
        return pl.scan_parquet(path).select(pl.len()).collect().item()
