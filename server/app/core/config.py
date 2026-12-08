"""Application settings, loaded from environment variables and ``server/.env``.

Every tunable lives here so the rest of the code never reads ``os.environ`` directly.
See ``server/.env.example`` for the documented list. Which report steps exist and how
each one is compared lives in ``app/config/steps.json``, not here.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

SERVER_DIR = Path(__file__).resolve().parents[2]
"""Absolute path of the ``server/`` folder, so relative paths work from any cwd."""

REPO_DIR = SERVER_DIR.parent

Effort = Literal["low", "medium", "high", "xhigh", "max"]


class Settings(BaseSettings):
    """Typed configuration for the whole backend."""

    model_config = SettingsConfigDict(
        env_file=SERVER_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- App -----------------------------------------------------------------
    app_name: str = "Polars Migration Agent"
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # --- Paths ---------------------------------------------------------------
    data_dir: Path = SERVER_DIR / "data"
    runs_dir: Path = SERVER_DIR / "runs"
    legacy_module: Path = SERVER_DIR / "legacy" / "quick_commerce_report.py"
    migrated_module: Path = SERVER_DIR / "migrated" / "quick_commerce_report.py"

    # --- Dataset -------------------------------------------------------------
    # 50 lakh rows, as in the brief. The generator streams it in chunks.
    dataset_rows: int = 5_000_000
    dataset_seed: int = 7

    # --- Shadow testing ------------------------------------------------------
    # Fix rounds run on a sample (fast feedback); the final check runs on every row.
    shadow_sample_rows: int = 500_000
    max_rounds: int = 5
    # Run the pandas and Polars workers at the same time during fix rounds.
    shadow_parallel: bool = True
    # A worker that runs longer than this is killed and reported as a crash.
    worker_timeout_seconds: int = 1800

    # --- LLM -----------------------------------------------------------------
    llm_provider: Literal["anthropic", "fake"] = "anthropic"
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-opus-5-5"
    anthropic_effort: Effort = "high"
    max_concurrency: int = 4

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def dataset_path(self) -> Path:
        return self.data_dir / "orders.parquet"

    @property
    def sample_path(self) -> Path:
        return self.data_dir / "orders_sample.parquet"


@lru_cache
def get_settings() -> Settings:
    return Settings()
