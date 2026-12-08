import type { Impact } from "../types";

const fmtSeconds = (s: number) => (s >= 60 ? `${(s / 60).toFixed(1)} min` : `${s.toFixed(1)} s`);
const fmtMb = (mb: number) => (mb >= 1000 ? `${(mb / 1000).toFixed(2)} GB` : `${Math.round(mb)} MB`);

export function ImpactCards({ impact }: { impact: Impact }) {
  return (
    <section className="impact">
      <div className="card">
        <div className="card-label">Report time</div>
        <div className="card-value">{impact.speedup}× faster</div>
        <div className="card-note">
          {fmtSeconds(impact.pandas_seconds)} pandas → {fmtSeconds(impact.polars_seconds)} Polars
        </div>
      </div>
      <div className="card">
        <div className="card-label">Peak memory</div>
        <div className="card-value">{impact.memory_saved_pct}% less</div>
        <div className="card-note">
          {fmtMb(impact.pandas_peak_mb)} pandas → {fmtMb(impact.polars_peak_mb)} Polars
        </div>
      </div>
      <div className="card">
        <div className="card-label">Data mismatches</div>
        <div className={`card-value ${impact.mismatches === 0 ? "good" : "bad"}`}>
          {impact.mismatches}
        </div>
        <div className="card-note">
          {impact.steps_matched}/{impact.steps_total} outputs identical
        </div>
      </div>
      <div className="card">
        <div className="card-label">Verified on</div>
        <div className="card-value">{(impact.rows / 100_000).toFixed(0)} lakh</div>
        <div className="card-note">{impact.rows.toLocaleString("en-IN")} orders, every row</div>
      </div>
    </section>
  );
}
