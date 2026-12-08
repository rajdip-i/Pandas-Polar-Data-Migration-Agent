import pytest

from app.agent.module import build_module, read_legacy, stub
from app.agent.safety import check_function
from app.core.config import get_settings
from app.core.errors import UnsafeCodeError


@pytest.mark.parametrize(
    "source",
    [
        "def city_daily(o):\n    import subprocess\n    return o\n",
        "def city_daily(o):\n    return o.to_pandas()\n",
        "def city_daily(o):\n    return eval('o')\n",
        "def city_daily(o):\n    return pl.scan_csv('x')\n",
        "def city_daily(o)\n    return o\n",
        "x = 1\ndef city_daily(o):\n    return o\n",
    ],
)
def test_rejects(source):
    with pytest.raises(UnsafeCodeError):
        check_function(source, "city_daily")


def test_load_may_read_parquet_only():
    check_function("def load(path):\n    return pl.read_parquet(path)\n", "load")
    with pytest.raises(UnsafeCodeError):
        check_function("def load(path):\n    return pl.read_csv(path)\n", "load")


def test_slow_code_is_a_warning():
    review = check_function(
        "def city_daily(o):\n    return o.with_columns(pl.col('x').map_elements(str))\n",
        "city_daily",
    )
    assert review.warnings


def test_legacy_parts_and_module_assembly():
    legacy = read_legacy(get_settings().legacy_module)
    assert legacy.report_steps[0] == "city_daily"
    assert "SLA_MINUTES = 20" in legacy.constants
    funcs = {n: stub(n, 'not "done"') for n in legacy.translatable}
    source = build_module(legacy, funcs, "test")
    compile(source, "module", "exec")
    assert "import polars as pl" in source
    assert "REPORT_STEPS" in source
