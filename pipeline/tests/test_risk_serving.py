"""Unit tests for the D7 risk wiring: the model-in-use walk and the DAG shapes.

No network, no AWS. The DAG-shape tests skip themselves when Airflow is absent
(CI does not install it)."""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

from loansight.risk_tasks import model_in_use  # noqa: E402

pd = pytest.importorskip("pandas")


def _registry(rows):
    return pd.DataFrame(rows, columns=["trained_at", "model_version", "promoted", "artifact_path"])


def test_model_in_use_none_without_a_registry():
    assert model_in_use(None) is None
    assert model_in_use(_registry([])) is None


def test_model_in_use_keeps_the_champion_through_failed_refits():
    registry = _registry(
        [
            ("2026-01-01", "2025-06_r1", True, "s3://b/models/2025-06_r1/"),
            ("2026-02-01", "2025-09_r1", False, "s3://b/models/2025-09_r1/"),
            ("2026-03-01", "2025-12_r1", False, "s3://b/models/2025-12_r1/"),
        ]
    )
    assert model_in_use(registry) == ("2025-06_r1", "s3://b/models/2025-06_r1/")


def test_model_in_use_takes_the_latest_promotion_by_trained_at():
    registry = _registry(
        [
            # Out of order on purpose: the walk sorts by trained_at.
            ("2026-03-01", "2025-12_r1", True, "s3://b/models/2025-12_r1/"),
            ("2026-01-01", "2025-06_r1", True, "s3://b/models/2025-06_r1/"),
        ]
    )
    assert model_in_use(registry) == ("2025-12_r1", "s3://b/models/2025-12_r1/")


def test_model_in_use_first_row_counts_even_unpromoted():
    # The very first retrain's refit is the model in use even if its row says
    # kept_current (there was nothing to keep).
    registry = _registry([("2026-01-01", "2025-06_r1", False, "s3://b/models/2025-06_r1/")])
    assert model_in_use(registry) == ("2025-06_r1", "s3://b/models/2025-06_r1/")


# ------------------------------------------------------------------- DAG shapes --


def test_fannie_release_runs_risk_steps_after_gold():
    pytest.importorskip("airflow")
    sys.path.insert(0, str(ROOT / "dags"))
    import fannie_release as dag_module

    dag = dag_module.fannie_release()
    order = [
        "record_gold_auto",
        "rules_and_tiers",
        "retrain_model",
        "score_trouble_loans",
        "build_watchlist",
        "fairness_report",
        "export_serving",
    ]
    for upstream, downstream in itertools.pairwise(order):
        assert upstream in dag.get_task(downstream).upstream_task_ids, (upstream, downstream)
    # The param path still ends at gold.
    assert dag.get_task("record_gold").downstream_task_ids == set()


def test_risk_backfill_shape():
    pytest.importorskip("airflow")
    sys.path.insert(0, str(ROOT / "dags"))
    import risk_backfill as dag_module

    dag = dag_module.risk_backfill()
    assert dag.timetable.summary in ("None", "Never, external triggers only")
    assert dag.dagrun_timeout is not None
    assert dag.dagrun_timeout.total_seconds() == 8 * 3600
    assert set(dag.params) >= {"start_release", "end_release"}
    assert set(dag.params) >= {"stop_instance"}
    export = dag.get_task("export_serving")
    assert "run_risk_steps" in export.upstream_task_ids
    stop = dag.get_task("stop_instance")
    assert stop.upstream_task_ids == {"export_serving"}
    assert stop.trigger_rule == "all_done"
    fail_run = dag.get_task("fail_run")
    assert fail_run.trigger_rule == "one_failed"
    assert fail_run.upstream_task_ids == {"list_releases", "run_risk_steps", "export_serving"}


# --------------------------------------------------------------- fairness refresh --


def test_fairness_refresh_releases_are_the_four_before_oldest_first():
    from loansight.risk_tasks import fairness_refresh_releases

    assert fairness_refresh_releases("2026-06") == ["2025-06", "2025-09", "2025-12", "2026-03"]


def test_fairness_refresh_releases_stop_at_the_first_served_release():
    from loansight.risk_tasks import fairness_refresh_releases

    assert fairness_refresh_releases("2022-09") == ["2022-03", "2022-06"]
    assert fairness_refresh_releases("2022-03") == []


def test_refresh_previous_fairness_skips_releases_without_a_watchlist(monkeypatch):
    from loansight import risk_tasks
    from loansight.config import Settings

    cfg = Settings(s3_bucket="b")
    listed = {"2025-09", "2026-03"}  # 2025-06 and 2025-12 have no watchlist partition
    keys = lambda _cfg, prefix: iter(  # noqa: E731
        [prefix + "part-00000.parquet"] if any(f"release={r}/" in prefix for r in listed) else []
    )
    calls = []
    monkeypatch.setattr(risk_tasks.storage, "list_keys", keys)
    monkeypatch.setattr(risk_tasks, "run_fairness", lambda r, _cfg: calls.append(r) or {"rows": 1})

    out = risk_tasks.refresh_previous_fairness("2026-06", cfg)

    assert calls == ["2025-09", "2026-03"]
    assert set(out) == listed


# ------------------------------------------------------------- lake layouts --
# The views must read the tables as their jobs lay them out in S3; risk-backfill-2
# (Dec 15 2026) failed looking for hmda_context/release=*/, which doesn't exist.


@pytest.fixture
def local_lake(tmp_path, monkeypatch):
    duckdb = pytest.importorskip("duckdb")
    from loansight import risk_tasks

    monkeypatch.setattr(risk_tasks, "_gold_uri", lambda _cfg, *parts: str(tmp_path.joinpath(*parts)))
    con = duckdb.connect()

    def write(rel: str, sql: str) -> None:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        con.execute(f"COPY ({sql}) TO '{path}' (FORMAT PARQUET)")

    return con, write


def test_hmda_view_takes_the_year_from_the_folder(local_lake):
    from loansight import risk_tasks

    con, write = local_lake
    # gold_hmda.py writes hmda_context/hmda_year=<y>/ with no hmda_year column in the file.
    for year in (2023, 2024):
        write(
            f"hmda_context/hmda_year={year}/part-00000.parquet",
            "SELECT '10180' AS msa, 0.2 AS minority_share, 'low' AS minority_band",
        )
    view = risk_tasks.hmda_view(con, None, "_t_hmda")
    rows = con.execute(f"SELECT msa, hmda_year, typeof(hmda_year) FROM {view} ORDER BY 2").fetchall()
    assert rows == [("10180", 2023, "INTEGER"), ("10180", 2024, "INTEGER")]


def test_registry_view_reads_one_file_per_version(local_lake):
    from loansight import risk_tasks

    con, write = local_lake
    # run_retrain writes model_registry/<version>.parquet, not release partitions.
    write("model_registry/2022-03_r1.parquet", "SELECT '2022-03_r1' AS model_version, true AS promoted")
    write("model_registry/2022-06_r1.parquet", "SELECT '2022-06_r1' AS model_version, false AS promoted")
    view = risk_tasks.registry_view(con, None, "_t_registry")
    assert con.execute(f"SELECT model_version FROM {view} ORDER BY 1").fetchall() == [
        ("2022-03_r1",),
        ("2022-06_r1",),
    ]


def test_bands_view_maps_an_old_metro_code(local_lake):
    from loansight import risk_tasks

    con, write = local_lake
    for year in (2024,):
        write(
            f"hmda_context/hmda_year={year}/part-00000.parquet",
            """SELECT * FROM (VALUES
                ('17410', 10, 100, 5, 100, 0.1, 0.05, 'low', 'low'),
                ('20000', 50, 100, 20, 100, 0.5, 0.2, 'middle', 'middle'),
                ('30000', 90, 100, 40, 100, 0.9, 0.4, 'high', 'high'))
               t(msa, minority, race_known, age62, age_known, minority_share, age62_share,
                 minority_band, age62_band)""",
        )
    old, new = risk_tasks.MSA_SWITCH_RELEASES
    n = risk_tasks.MSA_CROSSWALK_MIN_LOANS
    for release, msa in ((old, "17460"), (new, "17410")):
        write(
            f"loan_snapshots/release={release}/part-00000.parquet",
            f"SELECT 'L' || i AS loan_id, '{msa}' AS msa, DATE '{release}-01' AS release_month "
            f"FROM range({n}) r(i)",
        )
    view = risk_tasks.bands_view(con, None, "_t_bands")
    rows = dict(con.execute(f"SELECT msa, minority_share FROM {view} WHERE hmda_year = 2024").fetchall())
    assert rows["17460"] == pytest.approx(0.1)  # the old Cleveland code, with its new code's share
    assert rows["17410"] == pytest.approx(0.1)


def test_typed_select_gives_an_all_null_column_its_type(local_lake):
    from loansight import risk_tasks
    from loansight_common.schemas import MODEL_REGISTRY

    con, write = local_lake
    # The first retrain has no champion to compare with: its champion columns are null.
    first = dict.fromkeys(MODEL_REGISTRY.names)
    first["model_version"] = "2022-03_r1"
    con.register("_first", pd.DataFrame([first]))
    later = con.execute(risk_tasks.typed_select("model_registry", "SELECT * FROM _first")).df()
    later["model_version"] = "2022-06_r1"
    later["holdout_top_defaults_current"] = 7
    con.register("_later", later)
    for name, view in (("2022-03_r1", "_first"), ("2022-06_r1", "_later")):
        write(
            f"model_registry/{name}.parquet",
            risk_tasks.typed_select("model_registry", f"SELECT * FROM {view}"),
        )
    first_file = f"{risk_tasks._gold_uri(None, 'model_registry')}/2022-03_r1.parquet"
    types = {
        r[0]: r[1] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{first_file}')").fetchall()
    }
    assert types["holdout_top_defaults_current"] == "BIGINT"  # not NULL
    view = risk_tasks.registry_view(con, None, "_t_reg")
    assert con.execute(f"SELECT max(holdout_top_defaults_current) FROM {view}").fetchone()[0] == 7


def test_registry_reads_an_old_untyped_file_first(local_lake):
    # 2022-03_r1 was written untyped on Dec 15 2026, before typed_select: its null column
    # is NULL-typed in S3. Reading it with a typed file after it must still work.
    from loansight import risk_tasks

    con, write = local_lake
    write(
        "model_registry/2022-03_r1.parquet",
        "SELECT '2022-03_r1' AS model_version, NULL AS holdout_top_defaults_current",
    )
    write(
        "model_registry/2022-06_r1.parquet",
        "SELECT '2022-06_r1' AS model_version, 7::BIGINT AS holdout_top_defaults_current",
    )
    view = risk_tasks.registry_view(con, None, "_t_reg2")
    assert con.execute(f"SELECT max(holdout_top_defaults_current) FROM {view}").fetchone()[0] == 7


def test_performance_view_reads_an_empty_code_as_false(local_lake, tmp_path, monkeypatch):
    """Field 102 is empty before 2020 and field 42 on some rows; loan_history.in_forbearance is
    NOT NULL. The rehearsal (scripts/rehearse_risk.py, Dec 15 2026) failed the export on it."""
    from loansight import risk_tasks

    con, write = local_lake
    monkeypatch.setattr(
        risk_tasks, "_silver_glob", lambda _cfg, table: str(tmp_path / "silver" / table / "*" / "*.parquet")
    )
    # acq_quarter is only in the folder name, as Spark writes silver.
    write(
        "silver/fannie_performance/acq_quarter=2019Q1/part-00000.parquet",
        """SELECT loan_id, period, 0 AS months_delinquent, borrower_assistance, modified,
                  100.0 AS current_upb, 4.5 AS current_interest_rate,
                  NULL::VARCHAR AS zero_balance_code, NULL::DATE AS zero_balance_date
           FROM (VALUES ('a', DATE '2019-06-01', NULL, NULL),
                        ('a', DATE '2020-06-01', 'F', 'N'),
                        ('a', DATE '2020-07-01', '7', 'Y'))
                AS t(loan_id, period, borrower_assistance, modified)""",
    )
    view = risk_tasks.performance_view(con, None, "_t_perf")
    rows = con.execute(
        f"SELECT month, in_forbearance, modified, acquisition_quarter FROM {view} ORDER BY 1"
    ).fetchall()
    assert [r[1:] for r in rows] == [
        (False, False, "2019Q1"),
        (True, False, "2019Q1"),
        (False, True, "2019Q1"),
    ]


# ------------------------------------------------------------- scoring model per release --


def _promoted_registry():
    return _registry(
        [
            ("2022-06-01", "2022-03_r1", True, "s3://b/models/2022-03_r1/"),
            ("2022-09-01", "2022-06_r1", True, "s3://b/models/2022-06_r1/"),
            ("2025-09-01", "2025-09_r1", True, "s3://b/models/2025-09_r1/"),
            ("2025-12-01", "2025-12_r1", True, "s3://b/models/2025-12_r1/"),
        ]
    )


def test_scoring_model_is_the_releases_own_model():
    from loansight.risk_tasks import scoring_model

    # 2025-09 is scored with 2025-09_r1 even though 2025-12_r1 is the newest model in use.
    assert scoring_model("2025-09", _promoted_registry()) == ("2025-09_r1", "s3://b/models/2025-09_r1/")


def test_scoring_model_2022_03_is_scored_with_its_own_model():
    from loansight.risk_tasks import scoring_model

    assert scoring_model("2022-03", _promoted_registry()) == ("2022-03_r1", "s3://b/models/2022-03_r1/")


def test_scoring_model_falls_back_to_an_earlier_model_never_a_later_one():
    from loansight.risk_tasks import scoring_model

    registry = _registry(
        [
            ("2025-09-01", "2025-09_r1", True, "s3://b/models/2025-09_r1/"),
            ("2025-12-01", "2025-12_r1", False, "s3://b/models/2025-12_r1/"),
            ("2026-03-01", "2026-03_r1", True, "s3://b/models/2026-03_r1/"),
        ]
    )
    # 2025-12 refit lost its champion check: the champion as of 2025-12 scores it, not 2026-03.
    assert scoring_model("2025-12", registry) == ("2025-09_r1", "s3://b/models/2025-09_r1/")


def test_scoring_model_none_when_no_earlier_model_was_promoted():
    from loansight.risk_tasks import scoring_model

    registry = _registry([("2025-12-01", "2025-12_r1", False, "s3://b/models/2025-12_r1/")])
    assert scoring_model("2025-12", registry) is None


def test_scoring_model_none_without_a_registry():
    from loansight.risk_tasks import scoring_model

    assert scoring_model("2025-09", None) is None
    assert scoring_model("2025-09", _registry([])) is None
