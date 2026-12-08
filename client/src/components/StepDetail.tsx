import type { Attempt, Run } from "../types";
import type { Cell } from "./RoundGrid";

export function StepDetail({ run, cell }: { run: Run; cell: Cell }) {
  const round = cell.round === 0 ? run.final : run.rounds.find((r) => r.number === cell.round);
  const result = round?.results[cell.step];
  const lastRound = run.rounds.length;
  const code = attemptFor(run.attempts[cell.step] ?? [], cell.round === 0 ? lastRound : cell.round);
  const title = cell.round === 0 ? "full-data verification" : `round ${cell.round}`;

  return (
    <section className="panel detail">
      <h2>
        {cell.step} <span className="muted">· {title}</span>
        {result && <span className={`pill ${result.status}`}>{result.status}</span>}
      </h2>

      {result && result.status !== "match" && (
        <div className="report">
          {result.error && <pre className="trace">{result.error}</pre>}
          {result.status === "mismatch" && (
            <p className="counts">
              {result.pandas_rows} rows from pandas, {result.polars_rows} from Polars ·{" "}
              {result.only_pandas} only in pandas · {result.only_polars} only in Polars ·{" "}
              {result.mismatched_rows} with different values
              {result.columns.length > 0 && <> in {result.columns.map((c) => c.column).join(", ")}</>}
            </p>
          )}
          {result.hints.length > 0 && (
            <ul className="hints">
              {result.hints.map((h, i) => (
                <li key={i}>
                  <code>{h.code}</code> {h.message}
                </li>
              ))}
            </ul>
          )}
          {result.samples.length > 0 && <Samples rows={result.samples} />}
        </div>
      )}
      {result?.status === "match" && (
        <p className="ok-line">
          Identical output{result.compare === "fingerprint" ? " (row count, nulls, distinct counts, sums, min and max per column)" : ", row for row"}.
        </p>
      )}
      {result?.warnings?.map((w, i) => (
        <p key={i} className="warning">
          ⚠ {w}
        </p>
      ))}

      <div className="code-pair">
        <div>
          <div className="code-title">pandas (the spec)</div>
          <pre className="code">{run.legacy[cell.step]}</pre>
        </div>
        <div>
          <div className="code-title">
            Polars, {code ? `${code.kind === "fix" ? "fixed" : "translated"} for round ${code.round}` : "—"}
          </div>
          <pre className="code">{code?.code ?? ""}</pre>
          {code?.notes && <p className="notes">{code.notes}</p>}
        </div>
      </div>
    </section>
  );
}

function attemptFor(attempts: Attempt[], round: number): Attempt | undefined {
  return [...attempts].reverse().find((a) => a.round <= round);
}

function Samples({ rows }: { rows: Record<string, unknown>[] }) {
  const columns = Array.from(new Set(rows.flatMap((r) => Object.keys(r))));
  return (
    <div className="samples">
      <table>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c}>{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {columns.map((c) => (
                <td key={c} className={c.endsWith("(polars)") ? "polars" : c.endsWith("(pandas)") ? "pandas" : ""}>
                  {format(row[c])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function format(v: unknown): string {
  if (v === null || v === undefined) return "null";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(4);
  return String(v).replace("T00:00:00", "");
}
