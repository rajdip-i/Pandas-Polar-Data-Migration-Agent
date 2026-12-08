"""Data shapes shared by the shadow test, the agent, the API and the dashboard."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

StepStatus = Literal["match", "mismatch", "crash", "pending"]


class Hint(BaseModel):
    """A pattern the comparator recognised in a mismatch, in plain words."""

    code: str
    message: str


class ColumnDiff(BaseModel):
    column: str
    mismatches: int
    max_abs_diff: float | None = None
    median_rel_diff: float | None = None
    direction: Literal["polars_higher", "polars_lower", "mixed"] | None = None


class StepResult(BaseModel):
    """One step of one round: how the Polars output compares with pandas."""

    step: str
    status: StepStatus
    compare: Literal["full", "fingerprint"] = "full"
    pandas_rows: int | None = None
    polars_rows: int | None = None
    only_pandas: int = 0
    only_polars: int = 0
    mismatched_rows: int = 0
    missing_columns: list[str] = Field(default_factory=list)
    extra_columns: list[str] = Field(default_factory=list)
    columns: list[ColumnDiff] = Field(default_factory=list)
    samples: list[dict[str, Any]] = Field(default_factory=list)
    hints: list[Hint] = Field(default_factory=list)
    error: str | None = None
    warnings: list[str] = Field(default_factory=list)
    pandas_seconds: float | None = None
    polars_seconds: float | None = None

    def summary(self) -> str:
        if self.status == "match":
            return "match"
        if self.status == "crash":
            return "crash: " + (self.error or "").strip().splitlines()[-1][:160]
        parts = []
        if self.missing_columns or self.extra_columns:
            parts.append(f"columns -{self.missing_columns} +{self.extra_columns}")
        if self.only_pandas or self.only_polars:
            parts.append(
                f"{self.only_pandas} rows only in pandas, {self.only_polars} only in Polars"
            )
        if self.mismatched_rows:
            cols = ", ".join(c.column for c in self.columns)
            parts.append(f"{self.mismatched_rows} rows differ in {cols}")
        return "; ".join(parts) or "mismatch"


class EngineMetrics(BaseModel):
    engine: str
    rows: int
    load_seconds: float | None = None
    compute_seconds: float | None = None
    total_seconds: float | None = None
    peak_mb: float | None = None
    baseline_mb: float | None = None
    steps: dict[str, dict[str, Any]] = Field(default_factory=dict)
    error: str | None = None


class Attempt(BaseModel):
    """One version of one translated function, and why it was written."""

    round: int
    code: str
    notes: str = ""
    kind: Literal["translate", "fix"] = "translate"


class Round(BaseModel):
    number: int
    input_rows: int
    results: dict[str, StepResult]
    polars: EngineMetrics | None = None
    pandas: EngineMetrics | None = None
    fixed: list[str] = Field(default_factory=list)
    seconds: float | None = None

    @property
    def failing(self) -> list[str]:
        return [s for s, r in self.results.items() if r.status != "match"]


class Impact(BaseModel):
    rows: int
    pandas_seconds: float
    polars_seconds: float
    speedup: float
    pandas_peak_mb: float
    polars_peak_mb: float
    memory_saved_pct: float
    mismatches: int
    steps_matched: int
    steps_total: int


class Run(BaseModel):
    id: str
    created: str
    provider: str
    model: str | None = None
    status: Literal["queued", "running", "converged", "failed", "verified", "error"] = "queued"
    phase: str = ""
    sample_rows: int
    full_rows: int | None = None
    max_rounds: int
    steps: list[str] = Field(default_factory=list)
    legacy: dict[str, str] = Field(default_factory=dict)
    attempts: dict[str, list[Attempt]] = Field(default_factory=dict)
    rounds: list[Round] = Field(default_factory=list)
    final: Round | None = None
    impact: Impact | None = None
    error: str | None = None
    finished: str | None = None
