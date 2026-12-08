from __future__ import annotations

from pathlib import Path

import pytest

from app.agent.translator import RecordedTranslator
from app.core.config import Settings
from app.data.generate import generate
from app.services.migration import MigrationService
from app.services.store import RunStore

ROWS = 60_000


@pytest.fixture(scope="session")
def orders(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("data") / "orders.parquet"
    generate(path, ROWS, seed=3)
    return path


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        llm_provider="fake",
        data_dir=tmp_path / "data",
        runs_dir=tmp_path / "runs",
        migrated_module=tmp_path / "migrated" / "quick_commerce_report.py",
        dataset_rows=ROWS,
        shadow_sample_rows=20_000,
        max_concurrency=2,
    )


@pytest.fixture
def service(settings) -> MigrationService:
    return MigrationService(settings, RecordedTranslator(), RunStore(settings.runs_dir))
