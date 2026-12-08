"""FastAPI app: start migrations, watch them run, read every round.

    uv run uvicorn app.main:app --reload --port 8000

Runs execute in a background thread, one at a time (two engines on 50 lakh rows at
once is already a lot of memory for a laptop). The dashboard polls ``GET /api/runs/{id}``.
"""

from __future__ import annotations

import logging
import threading

import polars as pl
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.container import build_service
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.schemas import Run

settings = get_settings()
setup_logging(settings.log_level)
logger = logging.getLogger(__name__)

app = FastAPI(title=settings.app_name, version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["*"],
    allow_headers=["*"],
)

_busy = threading.Lock()
_jobs: dict[str, str] = {}  # "dataset" -> status while generating


def service():
    return build_service(settings)


class StartRun(BaseModel):
    sample_rows: int | None = Field(default=None, ge=1_000)
    max_rounds: int | None = Field(default=None, ge=1, le=20)
    verify: bool = True


class GenerateData(BaseModel):
    rows: int = Field(default=5_000_000, ge=10_000, le=50_000_000)


@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "provider": settings.llm_provider,
        "model": settings.anthropic_model if settings.llm_provider == "anthropic" else None,
        "polars": pl.__version__,
        "busy": _busy.locked(),
        "jobs": _jobs,
    }


@app.get("/api/dataset")
def dataset() -> dict:
    return service().dataset_info()


@app.post("/api/dataset", status_code=202)
def generate_dataset(body: GenerateData) -> dict:
    if not _busy.acquire(blocking=False):
        raise HTTPException(409, "A run or a generation is already in progress.")

    def work() -> None:
        try:
            _jobs["dataset"] = f"generating {body.rows:,} rows"
            meta = settings.dataset_path.with_suffix(".json")
            if meta.exists():
                meta.unlink()
            service().ensure_dataset(body.rows)
        finally:
            _jobs.pop("dataset", None)
            _busy.release()

    threading.Thread(target=work, daemon=True).start()
    return {"started": True, "rows": body.rows}


@app.get("/api/legacy")
def legacy() -> dict:
    from app.agent.module import read_legacy

    module = read_legacy(settings.legacy_module)
    return {
        "path": str(module.path.name),
        "steps": module.translatable,
        "functions": module.functions,
        "source": module.source,
    }


@app.get("/api/migrated")
def migrated() -> dict:
    path = settings.migrated_module
    if not path.exists():
        raise HTTPException(404, "Nothing migrated yet.")
    return {"path": path.name, "source": path.read_text(encoding="utf-8")}


@app.get("/api/runs")
def list_runs() -> list[dict]:
    return [r for r in service().store.list() if not r["id"].startswith("bench-")]


@app.get("/api/runs/{run_id}", response_model=Run)
def get_run(run_id: str) -> Run:
    run = service().store.load(run_id)
    if run is None:
        raise HTTPException(404, f"No run {run_id}.")
    return run


@app.post("/api/runs", status_code=202, response_model=Run)
def start_run(body: StartRun) -> Run:
    if not _busy.acquire(blocking=False):
        raise HTTPException(409, "A run is already in progress; wait for it to finish.")
    try:
        svc = service()
        run = svc.new_run(sample_rows=body.sample_rows, max_rounds=body.max_rounds)
    except Exception:
        _busy.release()
        raise

    def work() -> None:
        try:
            svc.execute(run, verify=body.verify)
        finally:
            _busy.release()

    threading.Thread(target=work, daemon=True, name=f"run-{run.id}").start()
    return run
