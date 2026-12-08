"""Command line: generate the data, run a migration, benchmark, evaluate.

uv run python -m app.cli generate              # 50 lakh orders into data/
uv run python -m app.cli --fake migrate        # the recorded demo, no API key needed
uv run python -m app.cli migrate               # Claude migrates the legacy report
uv run python -m app.cli bench                 # legacy vs migrated/ on all rows
uv run python -m app.cli --fake eval           # score against the planted differences
uv run python -m app.cli show <run-id>         # print a run, round by round
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.core.config import Settings, get_settings
from app.core.logging import setup_logging
from app.schemas import Round, Run


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.split("\n")[0])
    parser.add_argument("--fake", action="store_true", help="replay recorded translations")
    sub = parser.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="generate the orders dataset")
    g.add_argument("--rows", type=int, default=None, help="default: DATASET_ROWS (50 lakh)")

    m = sub.add_parser("migrate", help="translate, shadow-test, fix, verify")
    m.add_argument("--rows", type=int, default=None, help="full dataset size")
    m.add_argument("--sample", type=int, default=None, help="rows per fix round")
    m.add_argument("--rounds", type=int, default=None, help="max fix rounds")
    m.add_argument("--no-verify", action="store_true", help="skip the full-data check")

    b = sub.add_parser("bench", help="time the legacy report vs migrated/ on all rows")
    b.add_argument("--module", type=Path, default=None)

    e = sub.add_parser("eval", help="score against the planted differences")
    e.add_argument("--rows", type=int, default=200_000)

    s = sub.add_parser("show", help="print a run")
    s.add_argument("run_id", nargs="?", default=None, help="default: the latest run")

    args = parser.parse_args(argv)
    settings = get_settings()
    if args.fake:
        settings = Settings(**{**settings.model_dump(), "llm_provider": "fake"})
    setup_logging("WARNING")

    if args.cmd == "generate":
        return _generate(settings, args.rows)
    if args.cmd == "migrate":
        return _migrate(settings, args)
    if args.cmd == "bench":
        return _bench(settings, args.module)
    if args.cmd == "eval":
        return _eval(args.rows)
    return _show(settings, args.run_id)


def _generate(settings: Settings, rows: int | None) -> int:
    from app.container import build_service

    service = build_service(settings)
    meta = settings.dataset_path.with_suffix(".json")
    if meta.exists():
        meta.unlink()
    service.ensure_dataset(rows)
    info = service.dataset_info()
    print(
        f"{info['rows']:,} rows ({info['orders']:,} orders + re-sent events), "
        f"{info['size_mb']} MB -> {info['path']}"
    )
    return 0


def _migrate(settings: Settings, args) -> int:
    from app.container import build_service

    service = build_service(settings)
    run = service.new_run(sample_rows=args.sample, max_rounds=args.rounds)
    print(f"Run {run.id} ({run.provider}{' ' + run.model if run.model else ''})")
    seen = {"phase": None, "rounds": 0}

    def progress(r: Run) -> None:
        while seen["rounds"] < len(r.rounds):
            _print_round(r.rounds[seen["rounds"]])
            seen["rounds"] += 1
        if r.phase and r.phase != seen["phase"]:
            print(f"  .. {r.phase}", flush=True)
            seen["phase"] = r.phase

    run = service.execute(run, verify=not args.no_verify, full_rows=args.rows, on_update=progress)
    progress(run)
    _print_outcome(run)
    return 0 if run.status in ("verified", "converged") else 1


def _print_round(rnd: Round) -> None:
    title = "Full-data verification" if rnd.number == 0 else f"Round {rnd.number}"
    print(
        f"\n{title}: {rnd.input_rows:,} rows, {len(rnd.results) - len(rnd.failing)}"
        f"/{len(rnd.results)} steps match"
    )
    for step, result in rnd.results.items():
        mark = {"match": "ok  ", "mismatch": "DIFF", "crash": "FAIL"}.get(result.status, "?   ")
        print(f"  {mark} {step:<18} {result.summary() if result.status != 'match' else ''}")
        for hint in result.hints[:2]:
            print(f"         hint: {hint.message}")
    if rnd.fixed:
        print(f"  agent fixes: {', '.join(rnd.fixed)}")


def _print_outcome(run: Run) -> None:
    if run.final:
        _print_round(run.final)
    print()
    if run.impact:
        i = run.impact
        print(f"Impact on {i.rows:,} rows:")
        print(
            f"  time    pandas {i.pandas_seconds:8.1f} s   Polars {i.polars_seconds:6.1f} s"
            f"   {i.speedup}x faster"
        )
        print(
            f"  memory  pandas {i.pandas_peak_mb:8.0f} MB  Polars {i.polars_peak_mb:6.0f} MB"
            f"   {i.memory_saved_pct}% less at peak"
        )
        print(
            f"  parity  {i.steps_matched}/{i.steps_total} steps identical, "
            f"{i.mismatches} mismatches"
        )
    print(f"Status: {run.status}" + (f" ({run.error})" if run.error else ""))
    if run.status == "verified":
        print(f"Migrated module: {get_settings().migrated_module}")


def _bench(settings: Settings, module: Path | None) -> int:
    from app.agent.module import read_legacy
    from app.container import build_service
    from app.services.migration import MigrationService, new_run_id
    from app.shadow.runner import compare_outputs, run_engines

    module = module or settings.migrated_module
    if not module.exists():
        print(f"No migrated module at {module}; run `migrate` first.", file=sys.stderr)
        return 1
    service = build_service(settings)
    full = service.ensure_dataset()
    legacy = read_legacy(settings.legacy_module)
    out = settings.runs_dir / f"bench-{new_run_id()}"
    print(f"Benchmarking on {full} (pandas, then Polars)...", flush=True)
    pandas, polars = run_engines(
        [(legacy.path, out / "pandas"), (module, out / "polars")],
        full,
        parallel=False,
        timeout=settings.worker_timeout_seconds,
    )
    steps = ["clean_orders", *legacy.report_steps]
    results = compare_outputs(steps, out / "pandas", out / "polars", pandas, polars)
    rnd = Round(number=0, input_rows=pandas.rows, results=results, pandas=pandas, polars=polars)
    _print_round(rnd)
    print(f"\n  {'step':<18}{'pandas s':>10}{'Polars s':>10}{'x':>7}")
    for step in ["load", *steps]:
        p = pandas.load_seconds if step == "load" else pandas.steps[step].get("seconds")
        q = polars.load_seconds if step == "load" else polars.steps[step].get("seconds")
        ratio = f"{p / q:.1f}" if p and q else "-"
        print(f"  {step:<18}{p or 0:>10.2f}{q or 0:>10.2f}{ratio:>7}")
    impact = MigrationService._impact(rnd)
    print(
        f"\n  total {impact.pandas_seconds:.1f} s -> {impact.polars_seconds:.1f} s "
        f"({impact.speedup}x), peak {impact.pandas_peak_mb:.0f} MB -> "
        f"{impact.polars_peak_mb:.0f} MB ({impact.memory_saved_pct}% less), "
        f"{impact.mismatches} mismatches"
    )
    return 0 if not rnd.failing else 1


def _eval(rows: int) -> int:
    from app.services.evaluate import run_eval

    print(f"Evaluating on a {rows:,}-row dataset in a temporary folder...", flush=True)
    checks = run_eval(rows=rows, sample_rows=max(rows // 4, 10_000))
    for c in checks:
        print(f"  {'PASS' if c.passed else 'FAIL'}  {c.name}  ({c.detail})")
    passed = sum(c.passed for c in checks)
    print(f"\n{passed}/{len(checks)} checks passed")
    return 0 if passed == len(checks) else 1


def _show(settings: Settings, run_id: str | None) -> int:
    from app.services.store import RunStore

    store = RunStore(settings.runs_dir)
    runs = [r for r in store.list() if not r["id"].startswith("bench-")]
    if not runs:
        print("No runs yet.")
        return 1
    run = store.load(run_id or runs[0]["id"])
    if run is None:
        print(f"No run {run_id}.")
        return 1
    print(f"Run {run.id} ({run.provider}), {run.status}")
    for rnd in run.rounds:
        _print_round(rnd)
    _print_outcome(run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
