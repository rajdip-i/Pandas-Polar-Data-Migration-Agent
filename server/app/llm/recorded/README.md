# Recorded translations (offline demo)

`LLM_PROVIDER=fake` replays these instead of calling Claude, so the whole loop runs
without an API key and the tests are deterministic.

* `<step>/first.py` is the first translation: a careful, line-by-line port of the pandas
  function, the kind a person or a model writes first. Five of them carry a real pandas
  vs Polars semantic difference that only shows up on data.
* `<step>/fixed.py` is what the agent writes after reading the shadow-test report for
  that step. A step with no `first.py` was right the first time.

Each file holds exactly one function. `pl` and the legacy module's constants (such as
`SLA_MINUTES`) are in scope when it runs.
