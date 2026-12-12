"""Integration tests for the silver Fannie Mae job (D3, issue #15).

Runs the real Spark job (local[2], silver on file://, which goes through the
same Hadoop FileSystem moves as s3a) against tests/fixtures/fannie_sample/:
initial load, append, a small correction, and the failure scenarios, each of
which must stop the run and leave silver exactly as it was. Needs pyspark
(in requirements-dev) and Java, both present in CI.
"""

from __future__ import annotations

import json
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

pyspark = pytest.importorskip("pyspark")
from pyspark.sql import SparkSession  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]  # pipeline/
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "spark_jobs")]

import silver_fannie_mae  # noqa: E402

from loansight import layout_gate  # noqa: E402

FIXTURES = ROOT.parent / "tests" / "fixtures" / "fannie_sample"
LAYOUTS = ROOT / "spark_jobs" / "layouts.yaml"
LAYOUT_VERSION = "114-glossary-2026-11"
Q = "2019Q1"


def spark_up() -> SparkSession:
    """The job's build_spark getOrCreate picks this session (and master) up.
    The job stops the session when it finishes, so create one per call."""
    return (
        SparkSession.builder.master("local[2]")
        .appName("silver-test")
        .config("spark.sql.shuffle.partitions", "4")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )


def run(scenario: str, silver: Path, release: str = "r-test", **extra) -> tuple[int, dict]:
    spark_up()
    metrics = silver.parent / f"metrics_{scenario}_{release}.json"
    argv = [
        "--quarter", Q,
        "--release", release,
        "--layouts", str(LAYOUTS),
        "--layout-version", LAYOUT_VERSION,
        "--silver", silver.as_uri(),
        "--metrics-out", str(metrics),
    ]  # fmt: skip
    if "zip_path" in extra:
        argv += ["--zip", str(extra["zip_path"]), "--work-dir", str(extra["work_dir"])]
    else:
        argv += ["--input-dir", str(extra.get("input_dir", FIXTURES / scenario))]
    code = silver_fannie_mae.main(argv)
    return code, json.loads(metrics.read_text())


def perf(silver: Path):
    return spark_up().read.parquet(f"{silver.as_uri()}/fannie_performance")


def orig(silver: Path):
    return spark_up().read.parquet(f"{silver.as_uri()}/fannie_origination")


def state(silver: Path) -> dict:
    return json.loads((silver / "_state" / "fannie_mae" / f"{Q}.json").read_text())


def fixture_rows(scenario: str) -> int:
    return len((FIXTURES / scenario / f"{Q}.csv").read_text().splitlines())


def test_initial_load_writes_both_tables(tmp_path):
    silver = tmp_path / "silver"
    code, m = run("r1", silver)
    assert code == 0, m
    assert m["mode"] == "initial"
    assert m["status"] == "ok"

    p = perf(silver)
    assert p.count() == fixture_rows("r1") == 238
    assert [r["acq_quarter"] for r in p.select("acq_quarter").distinct().collect()] == [Q]
    exit_row = p.filter("loan_id = '100000000005' and zero_balance_code is not null").collect()
    assert len(exit_row) == 1
    assert exit_row[0]["months_delinquent"] is None  # "XX" typed to null
    assert str(exit_row[0]["zero_balance_date"]) == "2019-04-01"
    servicers = {r["loan_id"]: r["servicer_name"] for r in p.filter("period = date'2019-03-01'").collect()}
    assert servicers["100000000000"] == "Big Bank, N.A."
    assert servicers["100000000009"] is None  # blank field 6

    o = orig(silver)
    assert o.count() == 40
    first = o.filter("loan_id = '100000000000'").collect()[0]
    assert first["credit_score_borrower"] == 640
    assert first["property_state"] == "RI"
    assert float(first["orig_upb"]) == 150_000.0

    st = state(silver)
    assert st["last_month"] == "2019-06"
    assert len(st["months"]) == 6
    assert st["columns"][:3] == ["loan_id", "period", "servicer_name"]
    tmp = silver / "_tmp"
    assert not tmp.exists() or not any(tmp.iterdir())  # scratch space cleaned up


def test_zip_input_cleans_up_after_itself(tmp_path):
    silver, work = tmp_path / "silver", tmp_path / "work"
    zip_path = tmp_path / f"{Q}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(FIXTURES / "r1" / f"{Q}.csv", f"{Q}.csv")
    code, m = run("r1", silver, zip_path=zip_path, work_dir=work)
    assert code == 0, m
    assert perf(silver).count() == 238
    assert not (work / "unzipped").exists()  # extracted files removed


def test_next_release_appends_only_new_months(tmp_path):
    silver = tmp_path / "silver"
    assert run("r1", silver)[0] == 0
    code, m = run("r2", silver, release="r-test2")
    assert code == 0, m
    assert m["mode"] == "append"
    assert m["new_months"] == ["2019-07", "2019-08", "2019-09"]
    assert m["changed_months"] == []
    assert m["dq"]["perf_rows_written"] == 355 - 238  # only the new months
    assert perf(silver).count() == 355
    assert state(silver)["last_month"] == "2019-09"


def test_small_correction_rewrites_the_quarter(tmp_path):
    silver = tmp_path / "silver"
    assert run("r1", silver)[0] == 0
    code, m = run("r2_small_fix", silver, release="r-test2")
    assert code == 0, m
    assert m["mode"] == "rewrite"
    assert m["changed_months"] == ["2019-03"]
    assert 0 < m["changed_row_pct"] <= 1.0
    p = perf(silver)
    assert p.count() == 355
    fixed = p.filter("loan_id = '100000000000' and period = date'2019-03-01'").collect()[0]
    assert float(fixed["current_upb"]) == pytest.approx(150_549.0)  # 149550.00 + 999


def test_new_layout_column_rewrites_the_quarter(tmp_path):
    """Silver written before servicer_name joined the layout: its state has no column
    list and its files lack the column. The next run rewrites the whole quarter."""
    silver = tmp_path / "silver"
    assert run("r1", silver)[0] == 0
    live = silver / "fannie_performance" / f"acq_quarter={Q}"
    old = spark_up().read.parquet(str(live)).drop("servicer_name")
    old.write.mode("overwrite").parquet(str(tmp_path / "old"))
    shutil.rmtree(live)
    shutil.copytree(tmp_path / "old", live)
    st = state(silver)
    del st["columns"]
    state_file = silver / "_state" / "fannie_mae" / f"{Q}.json"
    state_file.write_text(json.dumps(st))
    (state_file.parent / f".{Q}.json.crc").unlink(missing_ok=True)  # local Hadoop checksum

    code, m = run("r2", silver, release="r-test2")
    assert code == 0, m
    assert m["mode"] == "relayout"
    assert m["columns_before"] is None
    assert m["new_months"] == ["2019-07", "2019-08", "2019-09"]
    p = perf(silver)
    assert p.count() == 355  # every month, not only the new ones
    assert p.filter("servicer_name is not null and period = date'2019-01-01'").count() == 39
    assert state(silver)["columns"][2] == "servicer_name"


def test_too_many_changed_rows_stop_the_run(tmp_path):
    silver = tmp_path / "silver"
    assert run("r1", silver)[0] == 0
    code, m = run("r2_too_many", silver, release="r-test2")
    assert code == silver_fannie_mae.EXIT_RECONCILE
    assert m["status"] == "failed_reconcile"
    assert perf(silver).count() == 238  # silver untouched
    assert state(silver)["last_month"] == "2019-06"


def test_vanished_active_loan_stops_the_run(tmp_path):
    silver = tmp_path / "silver"
    assert run("r1", silver)[0] == 0
    code, m = run("r2_vanished", silver, release="r-test2")
    assert code == silver_fannie_mae.EXIT_RECONCILE
    assert "zero-balance" in m["error"]
    assert perf(silver).count() == 238


def test_corrupted_file_stops_without_touching_silver(tmp_path):
    silver = tmp_path / "silver"
    code, m = run("r1_corrupted", silver)
    assert code == silver_fannie_mae.EXIT_LAYOUT
    assert m["status"] == "failed_layout_gate"
    assert "layouts.yaml" in m["error"]
    assert not (silver / "fannie_performance").exists()
    assert not (silver / "fannie_origination").exists()
    assert not (silver / "_state").exists()


def test_out_of_range_value_stops_without_touching_silver(tmp_path):
    silver = tmp_path / "silver"
    code, m = run("r1_bad_range", silver)
    assert code == silver_fannie_mae.EXIT_DQ
    assert "credit_score_borrower" in m["error"]
    assert not (silver / "fannie_performance").exists()
    assert not (silver / "_state").exists()


def test_young_quarter_may_lack_credit_scores(tmp_path):
    """Fannie Mae withholds borrower credit score for the newest acquisition
    quarters (seen in release 2026Q2: 100% null for 2026Q2 loans), so the
    null limit only applies from two quarters after acquisition on."""
    assert silver_fannie_mae.quarter_age("2026Q1", "r-2026Q2") == 1
    assert silver_fannie_mae.quarter_age("2019Q1", "r-test") == 99  # fixtures stay strict

    young = tmp_path / "young"
    young.mkdir()
    rows = []
    for line in (FIXTURES / "r1" / f"{Q}.csv").read_text().splitlines():
        fields = line.split("|")
        fields[23] = ""  # credit_score_borrower, pos 24 in layouts.yaml
        rows.append("|".join(fields))
    (young / f"{Q}.csv").write_text("\n".join(rows) + "\n")

    # 2019Q1 at release 2019Q1: scores not disclosed yet, the load must pass
    silver = tmp_path / "silver"
    code, m = run("young", silver, release="r-2019Q1", input_dir=young)
    assert code == 0, m
    assert m["dq"]["null_pct_credit_score_borrower"] == 100.0
    assert orig(silver).filter("credit_score_borrower is null").count() == 40

    # the same file two quarters later is a broken file, not a young quarter
    code, m = run("young", tmp_path / "silver2", release="r-2019Q3", input_dir=young)
    assert code == silver_fannie_mae.EXIT_DQ
    assert "credit_score_borrower is null" in m["error"]


def test_duplicate_loan_month_stops_without_touching_silver(tmp_path):
    silver = tmp_path / "silver"
    code, m = run("r1_dup", silver)
    assert code == silver_fannie_mae.EXIT_DQ
    assert "duplicate" in m["error"]
    assert not (silver / "fannie_performance").exists()


def test_gate_layout_picks_and_refuses(tmp_path):
    good, bad = tmp_path / "good.zip", tmp_path / "bad.zip"
    with zipfile.ZipFile(good, "w") as zf:
        zf.write(FIXTURES / "r1" / f"{Q}.csv", f"{Q}.csv")
    with zipfile.ZipFile(bad, "w") as zf:
        zf.write(FIXTURES / "r1_corrupted" / f"{Q}.csv", f"{Q}.csv")
    assert layout_gate.gate(good, LAYOUTS) == {"version": LAYOUT_VERSION, "field_count": 114}
    with pytest.raises(RuntimeError, match=r"map it in layouts\.yaml"):
        layout_gate.gate(bad, LAYOUTS)


def test_dag_wires_the_silver_tasks():
    pytest.importorskip("airflow")
    sys.path.insert(0, str(ROOT / "dags"))
    import fannie_release as dag_module

    dag = dag_module.fannie_release()
    silver_task = dag.get_task("spark_to_silver")
    assert silver_task.max_active_tis_per_dag == 2  # one unzipped quarter can be ~26 GB
    assert dag.get_task("cleanup_local").trigger_rule == "all_done"
    assert dag.get_task("gate_layout") is not None
