"""The migration agent's two moves: translate a pandas function, and fix a translation.

:class:`ClaudeTranslator` asks Claude. :class:`RecordedTranslator` replays recorded
answers from ``app/llm/recorded/`` so the full loop (translate, shadow test, fix,
re-test) runs offline, in CI and in the tests, with the same code path around it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

from app.agent.module import LegacyModule
from app.llm import prompts
from app.schemas import Attempt, StepResult

RECORDED = Path(__file__).resolve().parents[1] / "llm" / "recorded"


class Translation(BaseModel):
    code: str = Field(description="The complete Polars function, and nothing else.")
    notes: str = Field(description="One or two sentences on what had to be reproduced.")


class Translator(Protocol):
    name: str
    model: str | None

    def translate(self, legacy: LegacyModule, step: str, schema: str) -> Translation: ...

    def fix(
        self,
        legacy: LegacyModule,
        step: str,
        current: str,
        result: StepResult,
        *,
        upstream: str | None,
        history: list[Attempt],
        rows: int,
    ) -> Translation: ...


class ClaudeTranslator:
    name = "anthropic"

    def __init__(self, llm, polars_version: str) -> None:
        self._llm = llm
        self.model = llm.model
        self._system = prompts.SYSTEM.format(polars_version=polars_version)

    def translate(self, legacy: LegacyModule, step: str, schema: str) -> Translation:
        prompt = prompts.TRANSLATE.format(legacy_source=legacy.source, schema=schema, name=step)
        return self._llm.structured(system=self._system, prompt=prompt, schema=Translation)

    def fix(self, legacy, step, current, result, *, upstream, history, rows) -> Translation:
        upstream_text = (
            "Its input comes from your Polars `clean_orders`, which already matches pandas:\n"
            f"```python\n{upstream}\n```\n\n"
            if upstream
            else ""
        )
        earlier = [a for a in history if a.code.strip() != current.strip()]
        history_text = ""
        if earlier:
            history_text = (
                "\nEarlier attempts that also failed (do not repeat them):\n"
                + "\n".join(
                    f"Round {a.round}:\n```python\n{a.code}\n```\nNotes: {a.notes}" for a in earlier
                )
            )
        prompt = prompts.FIX.format(
            name=step,
            pandas_source=legacy.functions[step],
            polars_source=current,
            upstream=upstream_text,
            rows=rows,
            report=prompts.report_json(result),
            history=history_text,
        )
        return self._llm.structured(system=self._system, prompt=prompt, schema=Translation)


class RecordedTranslator:
    """Offline demo: the first translation from ``first.py``, the fix from ``fixed.py``."""

    name = "fake"
    model = None

    def __init__(self, folder: Path = RECORDED) -> None:
        self._folder = folder

    def translate(self, legacy: LegacyModule, step: str, schema: str) -> Translation:
        first = self._folder / step / "first.py"
        path = first if first.exists() else self._folder / step / "fixed.py"
        return Translation(code=self._read(path, step), notes="Recorded first translation.")

    def fix(self, legacy, step, current, result, *, upstream, history, rows) -> Translation:
        hints = "; ".join(h.code for h in result.hints) or result.status
        code = self._read(self._folder / step / "fixed.py", step)
        return Translation(code=code, notes=f"Recorded fix after the shadow report ({hints}).")

    @staticmethod
    def _read(path: Path, step: str) -> str:
        if not path.exists():
            raise FileNotFoundError(
                f"No recorded translation for {step} ({path}). The fake provider only knows "
                f"the sample report; set LLM_PROVIDER=anthropic for your own code."
            )
        return path.read_text(encoding="utf-8")
