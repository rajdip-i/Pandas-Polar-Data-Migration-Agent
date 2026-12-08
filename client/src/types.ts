// Mirrors server/app/schemas.py.

export type StepStatus = "match" | "mismatch" | "crash" | "pending";

export interface Hint {
  code: string;
  message: string;
}

export interface ColumnDiff {
  column: string;
  mismatches: number;
  max_abs_diff: number | null;
  median_rel_diff: number | null;
  direction: "polars_higher" | "polars_lower" | "mixed" | null;
}

export interface StepResult {
  step: string;
  status: StepStatus;
  compare: "full" | "fingerprint";
  pandas_rows: number | null;
  polars_rows: number | null;
  only_pandas: number;
  only_polars: number;
  mismatched_rows: number;
  missing_columns: string[];
  extra_columns: string[];
  columns: ColumnDiff[];
  samples: Record<string, unknown>[];
  hints: Hint[];
  error: string | null;
  warnings: string[];
  pandas_seconds: number | null;
  polars_seconds: number | null;
}

export interface EngineMetrics {
  engine: string;
  rows: number;
  load_seconds: number | null;
  compute_seconds: number | null;
  total_seconds: number | null;
  peak_mb: number | null;
  error: string | null;
}

export interface Attempt {
  round: number;
  code: string;
  notes: string;
  kind: "translate" | "fix";
}

export interface Round {
  number: number;
  input_rows: number;
  results: Record<string, StepResult>;
  polars: EngineMetrics | null;
  pandas: EngineMetrics | null;
  fixed: string[];
  seconds: number | null;
}

export interface Impact {
  rows: number;
  pandas_seconds: number;
  polars_seconds: number;
  speedup: number;
  pandas_peak_mb: number;
  polars_peak_mb: number;
  memory_saved_pct: number;
  mismatches: number;
  steps_matched: number;
  steps_total: number;
}

export type RunStatus = "queued" | "running" | "converged" | "failed" | "verified" | "error";

export interface Run {
  id: string;
  created: string;
  provider: string;
  model: string | null;
  status: RunStatus;
  phase: string;
  sample_rows: number;
  full_rows: number | null;
  max_rounds: number;
  steps: string[];
  legacy: Record<string, string>;
  attempts: Record<string, Attempt[]>;
  rounds: Round[];
  final: Round | null;
  impact: Impact | null;
  error: string | null;
  finished: string | null;
}

export interface RunSummary {
  id: string;
  created: string;
  provider: string;
  status: RunStatus;
  phase: string;
  rounds: number;
  sample_rows: number;
  impact: Impact | null;
}

export interface Health {
  ok: boolean;
  provider: string;
  model: string | null;
  polars: string;
  busy: boolean;
}

export interface Dataset {
  exists: boolean;
  rows?: number;
  orders?: number;
  size_mb?: number;
}
