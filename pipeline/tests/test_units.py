"""Unit tests: PYTHONPATH=src:spark_jobs pytest -q tests/test_units.py"""

from __future__ import annotations

import json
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


@pytest.fixture(scope="module")
def spark_ok():
    pytest.importorskip("pyspark")


def _write(dirpath: Path, rows: list[int]) -> None:
    dirpath.mkdir(parents=True)
    (dirpath / "2019Q1.csv").write_text("\n".join("|".join([""] * n) for n in rows) + "\n")


def test_layout_gate_blocks_bad_file(tmp_path, spark_ok):
    import bronze_fannie_mae

    _write(tmp_path / "in", [114, 114, 113])
    rc = bronze_fannie_mae.main(
        [
            "--input-dir",
            str(tmp_path / "in"),
            "--quarter",
            "2019Q1",
            "--release",
            "r1",
            "--output",
            str(tmp_path / "out"),
            "--metrics-out",
            str(tmp_path / "m.json"),
        ]
    )
    m = json.loads((tmp_path / "m.json").read_text())
    assert rc == 2
    assert m["status"] == "failed_layout_gate"
    assert m["bad_rows"] == 1
    assert not (tmp_path / "out").exists()  # nothing written to bronze parquet


def test_layout_gate_passes_good_file(tmp_path, spark_ok):
    import bronze_fannie_mae

    _write(tmp_path / "in", [114] * 5)
    rc = bronze_fannie_mae.main(
        [
            "--input-dir",
            str(tmp_path / "in"),
            "--quarter",
            "2019Q1",
            "--release",
            "r1",
            "--output",
            str(tmp_path / "out"),
            "--metrics-out",
            str(tmp_path / "m.json"),
        ]
    )
    m = json.loads((tmp_path / "m.json").read_text())
    assert rc == 0
    assert m["status"] == "ok"
    assert m["row_count"] == 5 == m["parquet_row_count"]
