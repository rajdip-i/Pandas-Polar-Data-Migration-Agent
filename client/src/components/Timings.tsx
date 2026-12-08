import type { Round } from "../types";

export function Timings({ round }: { round: Round }) {
  const rows = Object.values(round.results).map((r) => ({
    step: r.step,
    pandas: r.pandas_seconds ?? 0,
    polars: r.polars_seconds ?? 0,
  }));
  const max = Math.max(...rows.map((r) => Math.max(r.pandas, r.polars)), 0.001);
  return (
    <section className="panel">
      <h2>
        Seconds per step on {round.input_rows.toLocaleString("en-IN")} rows{" "}
        <span className="muted">(pandas, then Polars, one at a time)</span>
      </h2>
      <div className="bars">
        {rows.map((r) => (
          <div className="bar-row" key={r.step}>
            <div className="bar-label">{r.step}</div>
            <div className="bar-track">
              <div className="bar pandas" style={{ width: `${(100 * r.pandas) / max}%` }}>
                <span>{r.pandas.toFixed(2)}</span>
              </div>
              <div className="bar polars" style={{ width: `${(100 * r.polars) / max}%` }}>
                <span>{r.polars.toFixed(2)}</span>
              </div>
            </div>
          </div>
        ))}
      </div>
      <p className="legend">
        <span className="swatch pandas" /> pandas <span className="swatch polars" /> Polars. Polars
        steps run lazily: each one reads only the columns it needs from the cleaned table.
      </p>
    </section>
  );
}
