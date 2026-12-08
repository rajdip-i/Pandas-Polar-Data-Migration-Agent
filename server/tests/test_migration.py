"""The whole loop, offline: recorded translations, real shadow runs, real comparisons."""

from app.agent.translator import Translation
from app.services.migration import MigrationService
from app.services.store import RunStore


def test_recorded_migration_converges_and_verifies(service, settings):
    run = service.execute(service.new_run(), verify=True)
    assert run.status == "verified", run.error
    assert len(run.rounds) == 2
    first = run.rounds[0]
    assert set(first.failing) == {
        "city_daily",
        "store_scorecard",
        "weekday_hour",
        "sla_by_city",
        "active_customers",
    }
    assert first.fixed == first.failing
    assert not run.rounds[1].failing
    assert run.final is not None and not run.final.failing
    assert run.impact is not None and run.impact.mismatches == 0
    assert settings.migrated_module.exists()
    # The run is on disk and readable back.
    again = RunStore(settings.runs_dir).load(run.id)
    assert again is not None and again.status == "verified"


class BrokenThenFixed:
    """A translator whose clean_orders first imports os (rejected), then is fixed."""

    name, model = "test", None

    def __init__(self, inner):
        self.inner = inner

    def translate(self, legacy, step, schema):
        t = self.inner.translate(legacy, step, schema)
        if step == "clean_orders":
            return Translation(
                code="def clean_orders(raw):\n    import os\n    return raw\n", notes="bad"
            )
        return self.inner.fix(legacy, step, t.code, None, upstream=None, history=[], rows=0)

    def fix(self, legacy, step, current, result, **kw):
        return self.inner.fix(legacy, step, current, result, **kw)


def test_unsafe_code_is_rejected_then_fixed_first(settings):
    from app.agent.translator import RecordedTranslator
    from app.schemas import StepResult

    class Inner(RecordedTranslator):
        def fix(self, legacy, step, current, result, **kw):
            result = result or StepResult(step=step, status="crash")
            return super().fix(legacy, step, current, result, **kw)

    svc = MigrationService(settings, BrokenThenFixed(Inner()), RunStore(settings.runs_dir))
    run = svc.execute(svc.new_run(), verify=False)
    first = run.rounds[0]
    assert first.results["clean_orders"].status == "crash"
    assert "Rejected before running" in first.results["clean_orders"].error
    # Only clean_orders is fixed first: every other step reads from it.
    assert first.fixed == ["clean_orders"]
    assert run.status == "converged"


def test_gives_up_after_max_rounds(settings):
    from app.agent.translator import RecordedTranslator

    class NeverLearns(RecordedTranslator):
        def fix(self, legacy, step, current, result, **kw):
            return Translation(code=current, notes="same again")

    svc = MigrationService(settings, NeverLearns(), RunStore(settings.runs_dir))
    run = svc.execute(svc.new_run(max_rounds=2), verify=False)
    assert run.status == "failed"
    assert len(run.rounds) == 2
    assert "city_daily" in run.error
