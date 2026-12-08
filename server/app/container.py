"""Wire settings to the concrete translator, store and service. One place to swap parts."""

from __future__ import annotations

import polars as pl

from app.agent.translator import ClaudeTranslator, RecordedTranslator, Translator
from app.core.config import Settings, get_settings
from app.services.migration import MigrationService
from app.services.store import RunStore


def build_translator(settings: Settings) -> Translator:
    if settings.llm_provider == "fake":
        return RecordedTranslator()
    from app.llm.anthropic_client import AnthropicLLM

    key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
    llm = AnthropicLLM(
        model=settings.anthropic_model,
        effort=settings.anthropic_effort,
        api_key=key,
        max_concurrency=settings.max_concurrency,
    )
    return ClaudeTranslator(llm, pl.__version__)


def build_service(settings: Settings | None = None) -> MigrationService:
    settings = settings or get_settings()
    return MigrationService(settings, build_translator(settings), RunStore(settings.runs_dir))
