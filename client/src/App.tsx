import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { ImpactCards } from "./components/ImpactCards";
import { RoundGrid, type Cell } from "./components/RoundGrid";
import { StepDetail } from "./components/StepDetail";
import { Timings } from "./components/Timings";
import type { Dataset, Health, Run, RunSummary } from "./types";

const SAMPLE_CHOICES = [100_000, 500_000, 1_000_000];
const ACTIVE = new Set(["queued", "running"]);

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [dataset, setDataset] = useState<Dataset | null>(null);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [run, setRun] = useState<Run | null>(null);
  const [cell, setCell] = useState<Cell | null>(null);
  const [sample, setSample] = useState(500_000);
  const [error, setError] = useState<string | null>(null);

  const refreshList = useCallback(async () => {
    const [h, d, list] = await Promise.all([api.health(), api.dataset(), api.runs()]);
    setHealth(h);
    setDataset(d);
    setRuns(list);
    return list;
  }, []);

  useEffect(() => {
    refreshList()
      .then((list) => {
        if (list[0]) return api.run(list[0].id).then(setRun);
      })
      .catch((e: Error) => setError(`Cannot reach the API: ${e.message}`));
  }, [refreshList]);

  // Poll the open run while it is running.
  useEffect(() => {
    if (!run || !ACTIVE.has(run.status)) return;
    const timer = window.setInterval(() => {
      api
        .run(run.id)
        .then((next) => {
          setRun(next);
          if (!ACTIVE.has(next.status)) refreshList();
        })
        .catch(() => undefined);
    }, 1500);
    return () => window.clearInterval(timer);
  }, [run, refreshList]);

  async function start() {
    setError(null);
    try {
      const created = await api.startRun(sample);
      setRun(created);
      setCell(null);
      refreshList();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function open(id: string) {
    setCell(null);
    setRun(await api.run(id));
  }

  const running = run ? ACTIVE.has(run.status) : false;
  const selected = cell ?? defaultCell(run);

  return (
    <div className="page">
      <header className="top">
        <div>
          <h1>Polars Migration Agent</h1>
          <p className="sub">
            pandas report → Polars, shadow-tested on the same data until every output matches.
          </p>
        </div>
        <div className="controls">
          {health && (
            <span className={`badge ${health.provider}`}>
              {health.provider === "fake" ? "demo mode (recorded)" : health.model}
              {" · Polars "}
              {health.polars}
            </span>
          )}
          <label>
            rows per fix round{" "}
            <select value={sample} onChange={(e) => setSample(Number(e.target.value))}>
              {SAMPLE_CHOICES.map((n) => (
                <option key={n} value={n}>
                  {n.toLocaleString("en-IN")}
                </option>
              ))}
            </select>
          </label>
          <button onClick={start} disabled={running || health?.busy}>
            {running ? "Running…" : "Run migration"}
          </button>
        </div>
      </header>

      {error && <div className="error">{error}</div>}

      <section className="meta">
        <span>
          Dataset:{" "}
          {dataset?.exists
            ? `${dataset.orders?.toLocaleString("en-IN")} orders, ${dataset.size_mb} MB`
            : "not generated yet (the first run creates it)"}
        </span>
        {runs.length > 0 && (
          <label>
            Run{" "}
            <select value={run?.id ?? ""} onChange={(e) => open(e.target.value)}>
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.id} · {r.provider} · {r.status}
                </option>
              ))}
            </select>
          </label>
        )}
      </section>

      {!run && !error && <div className="empty">No runs yet. Press “Run migration”.</div>}

      {run && (
        <>
          <StatusLine run={run} />
          {run.impact && <ImpactCards impact={run.impact} />}
          <div className="grid-and-detail">
            <RoundGrid run={run} selected={selected} onSelect={setCell} />
            {selected && <StepDetail run={run} cell={selected} />}
          </div>
          {run.final && <Timings round={run.final} />}
        </>
      )}
    </div>
  );
}

function StatusLine({ run }: { run: Run }) {
  const label: Record<string, string> = {
    queued: "Queued",
    running: run.phase || "Running",
    converged: "All steps match on the sample",
    verified: `Verified on all ${run.full_rows?.toLocaleString("en-IN")} rows, migrated module written`,
    failed: "Did not converge",
    error: "Error",
  };
  return (
    <div className={`status ${run.status}`}>
      {ACTIVE.has(run.status) && <span className="spinner" />}
      <strong>{label[run.status]}</strong>
      {run.error && <span className="status-error"> — {run.error}</span>}
    </div>
  );
}

function defaultCell(run: Run | null): Cell | null {
  const first = run?.rounds[0];
  if (!run || !first) return null;
  const failing = run.steps.find((s) => first.results[s]?.status !== "match");
  return { round: first.number, step: failing ?? run.steps[0] ?? "clean_orders" };
}
