# Polars Migration Agent

In this project we are moving data pipelines off pandas for speed and memory, and the hard part is not
the rewrite. It is proving the new version gives **exactly the same numbers** as the old
one. A line-by-line port to Polars usually runs fine and is still quietly wrong: a different
quantile method, a null group that pandas drops, Monday = 0 vs Monday = 1.

This project is an agent that migrates a pandas report to Polars and proves it with
**shadow testing**: both versions run on the same data, every output is compared row by
row, and every mismatch goes back to the agent with a diff report until all outputs are
identical. Then it is verified once more on all **50 lakh** rows and the before/after is
measured.

![Pipeline: translate, safety review, shadow run, compare, fix, verify](docs/pipeline.svg)

![Dashboard: impact, the round-by-round shadow test, a mismatch with its hint, pandas vs Polars code](docs/screenshot.png)

## Results on the sample report

A 7-step daily ops report for a fake 10-minute-delivery app (orders, revenue, p90 delivery
time, store scorecard, weekday x hour heatmap, SLA misses, monthly active customers, 7-day
revenue trend), on 50,00,000 orders:

| | pandas | Polars (migrated) | |
|---|---|---|---|
| Report time | 16 to 26 s | 2.9 to 7.6 s | **3x to 8x faster** (usually about 4x) |
| Peak memory | 3.1 GB | 1.7 GB | **43% to 46% less** |
| Outputs identical | | | **7 / 7, 0 mismatches** in every run |

Six runs of `python -m app.cli bench` on a Windows laptop (8 threads, 16 GB, a browser and
an editor open). Memory is steady from run to run; time is not, because Polars uses every
core and feels whatever else the machine is doing. Run it on yours.

The round-by-round story: the first translation got **5 of 7 steps wrong** without a single
error (see [where pandas and Polars disagree](docs/pandas-vs-polars.md)). The shadow test
flagged each one with a hint (`weekday is shifted by +1`, `rows only in Polars have an
empty store_id`, ...), the agent fixed them, round 2 matched everywhere, and the full-data
check confirmed it.

Worth knowing: a literal port is not automatically faster or lighter. Our first, line-by-line
version built the whole table twice to drop duplicates and formatted a month string for
every order. The gain comes from writing Polars the Polars way (lazy steps that read only
the columns they need, the cleaned table built once, categoricals, a filter instead of a
full-table `unique()`), and the shadow test is what makes it safe to do that.

## Features

- **50 lakh-row dataset generator.** Fake quick-commerce orders across eight cities: city,
  store, items, amount, delivery time, plus order id, timestamp, customer, payment, status.
  Messy where real exports are messy: wrong-case city names, missing store ids, guest
  checkouts, cancelled orders with no delivery time, re-sent duplicate events. Seconds to
  generate, same seed, same file.
- **The legacy report** ([`server/legacy/`](server/legacy/quick_commerce_report.py)): ordinary,
  readable pandas, the spec the migration must match.
- **Migration agent.** Claude translates one function at a time with structured outputs, then
  fixes failing steps from the diff report, seeing its earlier failed attempts so it does not
  repeat them.
- **Safety review of generated code**: one function, the right name, no imports beyond Polars,
  no file or network access, no `eval`, no handing the work back to pandas.
- **Shadow runner**: each engine in its own process (crash- and hang-safe, honest peak memory),
  side by side during fix rounds, one after the other for the final timing.
- **Comparator with hints**: outer join on each step's keys, tolerances for floats, a
  fingerprint mode for the 50 lakh-row cleaned table, and plain-English hints for the patterns
  it recognises.
- **Verification on every row**, then the migrated module is written to
  [`server/migrated/`](server/migrated/quick_commerce_report.py) with time, peak memory and
  mismatch count.
- **Dashboard** (React): impact cards, a round x step grid, each mismatch with its hints and
  sample rows, the pandas and Polars code side by side, seconds per step.
- **Offline demo and evaluation.** `LLM_PROVIDER=fake` replays recorded translations, so the
  whole loop runs with no API key. `cli --fake eval` scores 21 checks: each planted difference
  flagged with the right hint, clean steps left alone, convergence, full-data parity, the
  comparator's tolerance, and the safety review.

## Quickstart

You need **Python 3.11+** with [uv](https://docs.astral.sh/uv/), and **Node.js 20+**.

### 1. Server

macOS / Linux:

```bash
cd server
cp .env.example .env        # then set ANTHROPIC_API_KEY, or LLM_PROVIDER=fake
uv sync
uv run python -m app.cli generate          # 50 lakh orders into data/ (about 80 MB)
uv run uvicorn app.main:app --reload
```

Windows (PowerShell):

```powershell
cd server
Copy-Item .env.example .env   # then set ANTHROPIC_API_KEY, or LLM_PROVIDER=fake
uv sync
uv run python -m app.cli generate
uv run uvicorn app.main:app --reload
```

The API runs on http://localhost:8000 (docs at http://localhost:8000/docs).

### 2. Client

In a second terminal:

```bash
cd client
cp .env.example .env          # PowerShell: Copy-Item .env.example .env
npm install
npm run dev
```

Open http://localhost:5173 and press **Run migration**. A run takes a minute or two: the fix
rounds on 5 lakh rows, then the full 50 lakh-row check with pandas and Polars one at a time.

### Or from the command line

```bash
cd server
uv run python -m app.cli --fake migrate   # the recorded demo: translate, shadow, fix, verify
uv run python -m app.cli migrate          # Claude does the translating and fixing
uv run python -m app.cli bench            # legacy vs migrated/, step by step, on all rows
uv run python -m app.cli --fake eval      # 21 checks against the planted differences
uv run python -m app.cli show             # replay the latest run in the terminal
```

### No API key yet?

Set `LLM_PROVIDER=fake` in `server/.env` (or pass `--fake`). The agent then replays the
translations in [`server/app/llm/recorded/`](server/app/llm/recorded/): a first try with
the five classic mistakes, then the fixes. Everything else (the shadow runs, the comparison,
the hints, the verification, the timings) is real. The fake provider only knows the sample
report; for your own code you need Claude.

## How it works

Short version: translate each function, review it, run both versions on the same sample in
separate processes, compare every output, send the diffs back, repeat; when everything
matches, verify on all rows and measure. Long version, with the comparison rules and what
"peak memory" means: [docs/how-it-works.md](docs/how-it-works.md).

- [Where pandas and Polars disagree](docs/pandas-vs-polars.md): the five planted
  differences and the next ones you will meet.
- [Migrating your own pandas code](docs/your-own-code.md)
- [Putting this on your CV](docs/resume.md)

## Project layout

```
server/
  legacy/        the pandas report (the spec)
  migrated/      the verified Polars report
  app/
    data/        dataset generator
    agent/       module assembly, translator (Claude or recorded), safety review
    llm/         Claude client, prompts, recorded translations
    shadow/      worker process, runner, comparator
    services/    the migration loop, run storage, evaluation
    config/      steps.json: keys and tolerances per step
    main.py      FastAPI
    cli.py       command line
  tests/         offline tests: generator, comparator, safety, the whole loop, API
client/          React + TypeScript dashboard (Vite)
docs/
```
