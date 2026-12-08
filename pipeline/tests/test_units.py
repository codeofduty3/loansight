"""Unit tests: PYTHONPATH=src:spark_jobs pytest -q tests/test_units.py"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "spark_jobs")]

from loansight.config import expand_quarters, expand_years  # noqa: E402
from loansight.fannie_api import _find_records, quarter_of  # noqa: E402


def test_expand_quarters():
    q = expand_quarters("2019Q1-2021Q4")
    assert len(q) == 12
    assert q[0] == "2019Q1"
    assert q[-1] == "2021Q4"
    assert "2020Q3" in q
    assert expand_quarters("2019Q4,2020Q1") == ["2019Q4", "2020Q1"]
    with pytest.raises(ValueError):
        expand_quarters("2019-1")


def test_expand_years():
    assert expand_years("2019-2021") == [2019, 2020, 2021]
    assert expand_years("2021,2019") == [2019, 2021]


def test_quarter_of_and_records():
    assert quarter_of("2019Q1.zip") == "2019Q1"
    assert quarter_of("SF_2020 q3_perf.zip") == "2020Q3"
    assert quarter_of("readme.zip") is None
    assert _find_records({"data": {"files": [{"name": "2019Q1.zip"}]}}) == [{"name": "2019Q1.zip"}]
    assert _find_records(["2019Q1.zip"]) == [{"name": "2019Q1.zip"}]


# The old bronze_fannie_mae layout-gate tests lived here. The raw-Parquet
# bronze job was replaced by the silver job (D3): its layout gate and the rest
# of the checks are covered by tests/test_silver_fannie.py.
