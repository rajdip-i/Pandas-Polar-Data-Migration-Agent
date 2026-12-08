import type { Round, Run, StepResult } from "../types";

export interface Cell {
  round: number; // 0 = full-data verification
  step: string;
}

const MARK: Record<string, string> = { match: "✓", mismatch: "≠", crash: "✕", pending: "…" };

export function RoundGrid({
  run,
  selected,
  onSelect,
}: {
  run: Run;
  selected: Cell | null;
  onSelect: (c: Cell) => void;
}) {
  const columns: Round[] = [...run.rounds, ...(run.final ? [run.final] : [])];
  return (
    <section className="panel grid-panel">
      <h2>Shadow test, round by round</h2>
      <table className="rounds">
        <thead>
          <tr>
            <th>step</th>
            {columns.map((r) => (
              <th key={r.number}>
                {r.number === 0 ? "full data" : `round ${r.number}`}
                <div className="th-note">{(r.input_rows / 100_000).toFixed(1)} lakh rows</div>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {run.steps.map((step) => (
            <tr key={step}>
              <td className="step-name">{step}</td>
              {columns.map((r) => {
                const result: StepResult | undefined = r.results[step];
                const status = result?.status ?? "pending";
                const active = selected?.round === r.number && selected?.step === step;
                const fixedAfter = r.fixed.includes(step);
                return (
                  <td key={r.number}>
                    <button
                      className={`cell ${status} ${active ? "active" : ""}`}
                      onClick={() => onSelect({ round: r.number, step })}
                      title={result ? summary(result) : "not run"}
                    >
                      {MARK[status]}
                      {fixedAfter && <span className="fix-dot" title="the agent fixed this step" />}
                    </button>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="legend">
        <span className="nowrap">
          <span className="cell match small">✓</span> identical
        </span>
        <span className="nowrap">
          <span className="cell mismatch small">≠</span> differs
        </span>
        <span className="nowrap">
          <span className="cell crash small">✕</span> crashed or rejected
        </span>
        <span className="nowrap">
          <span className="fix-dot inline" /> agent rewrote it after this round
        </span>
      </p>
    </section>
  );
}

function summary(r: StepResult): string {
  if (r.status === "match") return "identical";
  if (r.status === "crash") return r.error ?? "crashed";
  const parts: string[] = [];
  if (r.only_pandas || r.only_polars) parts.push(`${r.only_pandas} rows only in pandas, ${r.only_polars} only in Polars`);
  if (r.mismatched_rows) parts.push(`${r.mismatched_rows} rows differ`);
  return parts.join("; ") || "differs";
}
