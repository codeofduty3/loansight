"""The six MCP tools over a serving file that passes the S2 contract (issue A2)."""

from __future__ import annotations

import json
import os
import shutil
import time

import duckdb
import pytest

from loansight_ai.config import Settings
from loansight_ai.mcp_server.comparison import MIN_LOANS, display, position, typical_from_rows
from loansight_ai.mcp_server.engine import ServingFileError
from loansight_ai.mcp_server.service import HISTORY_MONTHS, DataService, stored_drivers
from loansight_common.releases import parse_release
from loansight_common.schemas import SERVING_TABLES, ServingPointer
from tests.fakes import HashEmbedder, build_environment
from tests.serving_fake import (
    EXITED,
    LIVE,
    MODEL_1,
    MODEL_VERSION,
    RELEASES,
    TROUBLE_1,
    TROUBLE_2,
    UNLISTED,
    build_serving,
)


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    settings = build_environment(tmp_path_factory.mktemp("mcp"))
    return settings, DataService(settings, embedder=HashEmbedder())


@pytest.fixture(scope="module")
def gold_env(tmp_path_factory):
    settings = build_environment(tmp_path_factory.mktemp("mcp_gold"), gold=True)
    return settings, DataService(settings, embedder=HashEmbedder())


def _pointer(settings: Settings) -> ServingPointer:
    return ServingPointer.model_validate_json(settings.serving_pointer.read_text())


# ------------------------------------------------------------------------------ catalog tools
def test_list_tables_is_every_serving_table(env):
    settings, svc = env
    r = svc.list_tables()
    assert r["ok"]
    assert [t["table"] for t in r["tables"]] == list(SERVING_TABLES)
    assert all(t["source"] == "serving" and t["row_count"] is not None for t in r["tables"])
    assert r["data_version"] == _pointer(settings).sha256  # the file's SHA-256 scopes caches
    assert (r["live_release"], r["served_releases"], r["model_version"]) == (
        LIVE,
        list(RELEASES),
        MODEL_VERSION,
    )


def test_hmda_context_and_review_queue_are_not_visible(env):
    _, svc = env
    names = {t["table"] for t in svc.list_tables()["tables"]}
    assert "hmda_context" not in names
    w = svc.describe_table("watchlist")
    cols = {c["column"] for c in w["columns"]}
    assert not cols & {"in_review_queue", "queue_rank"}
    assert "review queue" in w["note"]
    assert svc.run_sql("SELECT * FROM hmda_context")["error_code"] == "unknown_table"


def test_describe_table_lists_codes_and_allowed_values(env):
    _, svc = env
    cols = {c["column"]: c for c in svc.describe_table("LISTED_LOANS")["columns"]}
    assert "C = Cash-out refinance" in cols["loan_purpose"]["values"]
    assert "scorer" not in cols
    assert {c["column"]: c for c in svc.describe_table("watchlist")["columns"]}["order_source"]["values"] == [
        "rule",
        "model",
    ]
    assert cols["top_drivers"]["type"] == "STRUCT(feature VARCHAR, contribution DOUBLE)[]"
    assert cols["pd_calibrated"]["nullable"] is True
    bad = svc.describe_table("loan_features")
    assert bad["error_code"] == "unknown_table"


def test_schema_overview_matches_common(env):
    _, svc = env
    ov = svc.schema_overview()
    assert ov["live_release"] == LIVE
    by_name = {t["table"]: [c["column"] for c in t["columns"]] for t in ov["tables"]}
    assert by_name == {name: list(t.names) for name, t in SERVING_TABLES.items()}


# ------------------------------------------------------------------------------ get_loan
def test_get_loan_in_a_model_ordered_tier(env):
    _, svc = env
    r = svc.get_loan(MODEL_1)
    assert r["ok"]
    assert r["release"] == LIVE
    lst = r["listing"]
    assert (lst["tier"], lst["rank_in_tier"], lst["order_source"], lst["rank"]) == (4, 1, "model", 3)
    assert "list" not in lst
    assert r["loan"]["pd_calibrated"] == 0.0312
    assert "top_drivers" not in r["loan"]
    d = r["drivers"][0]
    assert d == {
        "feature": "dti",
        "label": "DTI 49%",
        "value": 49,
        "contribution": 0.81,
        "direction": "increases_risk",
        # typical DTI of the four loans on the list at the live release: median 36, middle half 36 to 39.25
        "typical": {"median": 36.0, "p25": 36.0, "p75": 39.25, "n": 4},
        "position": "above_typical",
        "odds_multiplier": 2.25,
        "odds_change_pct": 125,
    }
    assert [x["feature"] for x in r["drivers"]] == ["dti", "credit_score", "orig_ltv"]
    assert r["code_text"]["loan_purpose"] == "Cash-out refinance"
    assert len(r["history"]) == HISTORY_MONTHS
    assert r["history"][-1]["month"] == f"{LIVE}-01"


def test_typical_values_are_the_list_at_that_release(env):
    """Each typical value is a percentile over listed_loans at the loan's release, not a constant."""
    _, svc = env
    for release in RELEASES:
        typical = svc.typical_values(parse_release(release))
        check = svc.engine.query_internal(
            "SELECT count(dti) AS n, quantile_cont(dti, 0.5) AS median, quantile_cont(dti, 0.25) AS p25, "
            "quantile_cont(dti, 0.75) AS p75 FROM listed_loans WHERE release_month = ?",
            [parse_release(release)],
        )[0]
        assert typical["dti"] == {
            "median": round(check["median"], 2),
            "p25": round(check["p25"], 2),
            "p75": round(check["p75"], 2),
            "n": check["n"],
        }


def test_typical_values_leave_out_tier_probability_and_codes(env):
    _, svc = env
    typical = svc.typical_values(parse_release(LIVE))
    assert {"tier", "pd_calibrated", "loan_purpose", "property_state"}.isdisjoint(typical)
    assert {"credit_score", "orig_ltv"} <= typical.keys()


def test_driver_on_a_loan_with_no_typical_value_has_none(env):
    _, svc = env
    typical = svc.typical_values(parse_release(LIVE))
    # a feature the list has no values for: no comparison, the odds multiplier stays
    (d,) = stored_drivers({"x": 3.0}, [{"feature": "x", "contribution": -0.5}], {}, typical)
    assert (d["typical"], d["position"]) == (None, None)
    assert (d["odds_multiplier"], d["odds_change_pct"]) == (0.61, -39)


def test_get_loan_in_a_rule_ordered_tier(env):
    _, svc = env
    r = svc.get_loan(TROUBLE_1)
    assert (r["listing"]["order_source"], r["listing"]["rank_in_tier"]) == ("rule", 1)
    assert (r["loan"]["tier"], r["loan"]["tier_reason"]) == (1, "60+ days late now")
    assert r["drivers"] == []
    assert r["history"][-1]["months_delinquent"] == 3


def test_get_loan_without_a_probability(env):
    _, svc = env
    r = svc.get_loan(TROUBLE_2)
    assert r["loan"]["pd_calibrated"] is None
    assert r["drivers"] == []


def test_get_loan_by_release(env):
    _, svc = env
    assert svc.get_loan(MODEL_1, release=RELEASES[0])["loan"]["outcome_status"] == "complete"
    r = svc.get_loan(MODEL_1, release="2024-12")
    assert r["error_code"] == "release_not_served"


def test_get_loan_not_listed_and_not_found(env):
    _, svc = env
    r = svc.get_loan(UNLISTED)
    assert r["error_code"] == "not_listed"
    assert r["loan_index"]["final_outcome"] == "active"
    assert svc.get_loan(EXITED)["loan_index"]["final_outcome"] == "prepaid"
    assert svc.get_loan("999999999999")["error_code"] == "not_found"


def test_tool_calls_are_audited(env):
    settings, svc = env
    svc.get_loan(MODEL_1, trace_id="trace-audit")
    log = (settings.logs_dir / "tool_calls.jsonl").read_text()
    assert '"trace_id": "trace-audit"' in log


# ------------------------------------------------------------------------------ run_sql
def test_run_sql_on_serving_tables(env):
    _, svc = env
    r = svc.run_sql(
        f"SELECT tier, any_value(order_source), count(*) AS loans FROM watchlist "
        f"WHERE release_month = DATE '{LIVE}-01' GROUP BY 1 ORDER BY 1"
    )
    assert r["ok"], r
    assert r["rows"] == [[1, "rule", 1], [2, "rule", 1], [4, "model", 2]]
    r = svc.run_sql("SELECT top_drivers[1].feature FROM listed_loans WHERE top_drivers IS NOT NULL LIMIT 1")
    assert r["rows"] == [["dti"]]


def test_engine_blocks_files_even_for_trusted_queries(env):
    _, svc = env
    with pytest.raises(duckdb.Error):
        svc.engine.query_internal("SELECT * FROM read_csv('/etc/passwd')")
    with pytest.raises(duckdb.Error):
        svc.engine.query_internal("SET enable_external_access = true")


# ------------------------------------------------------------------------------ gold tables
def test_gold_tables_when_a_gold_root_is_set(gold_env):
    _, svc = gold_env
    tables = {t["table"]: t for t in svc.list_tables()["tables"]}
    assert tables["loan_snapshots"]["source"] == "gold"
    assert tables["loan_snapshots"]["row_count"] is None
    assert "loan_scores" not in tables  # no Parquet for it under the gold root
    sql = f"SELECT count(*) FROM loan_snapshots WHERE release_month = DATE '{LIVE}-01'"
    r = svc.run_sql(sql)  # the gold tables are the full tables in S3: they run once confirmed
    assert (r["ok"], r["error_code"], r["rows"]) == (False, "needs_confirmation", [])
    assert r["estimated_rows"] > 0
    assert r["sql_executed"].startswith("SELECT")
    assert svc.run_sql(sql, confirmed=True)["rows"] == [[5]]
    assert svc.run_sql("SELECT count(*) FROM listed_loans")["ok"] is True  # serving tables need none
    assert svc.run_sql(f"SELECT * FROM read_parquet('{svc.s.gold_root}/**/*.parquet')")["ok"] is False


def test_no_gold_tables_without_a_gold_root(env):
    _, svc = env
    assert svc.run_sql("SELECT count(*) FROM loan_snapshots")["error_code"] == "unknown_table"


# ------------------------------------------------------------------------------ pointer
@pytest.mark.parametrize("same_path", [False, True], ids=["new_release_path", "release_exported_again"])
def test_hot_reload_on_a_new_serving_file(tmp_path, same_path):
    settings = build_environment(tmp_path / "live")
    svc = DataService(settings, embedder=HashEmbedder())
    before = svc.list_tables()["data_version"]
    # The next file is written by another process (export_serving, then the API's download).
    new_pointer = build_serving(tmp_path / "next", mutate="Broker")
    pointer = ServingPointer.model_validate_json(new_pointer.read_text())
    live_root = settings.serving_pointer.parent.parent
    target = live_root / (pointer.path if same_path else "serving/next/loansight.duckdb")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(new_pointer.parent.parent / pointer.path, target)
    pointer = pointer.model_copy(update={"path": str(target.relative_to(live_root))})
    time.sleep(0.01)
    settings.serving_pointer.write_text(pointer.model_dump_json())
    os.utime(settings.serving_pointer)  # make sure the mtime moves even on coarse file systems
    after = svc.list_tables()["data_version"]
    assert after != before
    assert after == pointer.sha256
    assert svc.code_labels()["channel"]["B"] == "Broker"


def test_a_new_guidance_index_is_used_on_the_next_search(tmp_path):
    """The API downloads a new index version and rewrites rag/current.json (issue P3): the next search
    uses it, without a restart."""
    settings = build_environment(tmp_path)
    svc = DataService(settings, embedder=HashEmbedder())
    assert svc.search_guidance("forbearance")["corpus_version"] == "test"
    rag = settings.rag_dir
    shutil.copytree(rag / "test", rag / "test2")
    pointer = json.loads((rag / "current.json").read_text())
    (rag / "current.json").write_text(json.dumps({**pointer, "corpus_version": "test2", "dir": "test2"}))
    assert svc.search_guidance("forbearance")["corpus_version"] == "test2"


def test_file_that_does_not_match_the_pointer_is_refused(tmp_path):
    settings = build_environment(tmp_path)
    db = tmp_path / "serving" / LIVE / "loansight.duckdb"
    data = bytearray(db.read_bytes())
    data[len(data) // 2] ^= 0xFF  # same size, different bytes
    db.write_bytes(bytes(data))
    with pytest.raises(ServingFileError, match="SHA-256"):
        DataService(settings, embedder=HashEmbedder())


def test_missing_pointer_says_how_to_get_one(tmp_path):
    settings = Settings(var_dir=tmp_path, serving_pointer=tmp_path / "nope" / "current.json")
    with pytest.raises(ServingFileError, match="fixture-pull"):
        DataService(settings, embedder=HashEmbedder())


# ------------------------------------------------------------------------------ comparison (typical values)
def test_typical_from_rows_needs_two_loans_and_names_the_percentiles():
    # The typical_values table has a row only for a feature with at least two loans (the SQL's HAVING);
    # an orphan row with fewer is still left out here.
    rows = [
        {"feature": "dti", "n": 4, "p25": 36.0, "median": 36.0, "p75": 39.25},
        {"feature": "orig_ltv", "n": 1, "p25": 95, "median": 95, "p75": 95},
        {"feature": "not_a_feature", "n": 9, "p25": 1, "median": 1, "p75": 1},
    ]
    typical = typical_from_rows(rows)
    assert MIN_LOANS == 2
    assert typical == {"dti": {"median": 36.0, "p25": 36.0, "p75": 39.25, "n": 4}}


def test_position_is_against_the_middle_half():
    t = {"median": 36.0, "p25": 32.0, "p75": 44.0, "n": 100}
    assert position(30, t) == "below_typical"
    assert position(32, t) == "within_typical"  # the 25th percentile itself is within
    assert position(44, t) == "within_typical"
    assert position(49, t) == "above_typical"
    assert position(None, t) is None
    assert position(49, None) is None


def test_display_shows_percent_features_with_a_sign_and_no_exponent():
    assert display("dti", 36.0) == "36%"
    assert display("dti", 38.5) == "38.5%"
    assert display("credit_score", 720.0) == "720"
    assert display("orig_upb", 1234567.0) == "1234567"  # no exponent notation for dollar amounts


def test_a_failed_typical_values_read_gives_none_and_is_not_cached(env, monkeypatch):
    """A serving file without the typical_values table (or a failed read) leaves the typical range out:
    the explanation still works, and the next call tries again instead of remembering the failure."""
    settings, _ = env
    svc = DataService(settings, embedder=HashEmbedder())
    calls = {"n": 0}
    real = svc.engine.query_internal

    def flaky(sql, params=None):
        if "typical_values" in sql:
            calls["n"] += 1
            raise RuntimeError("out of memory")
        return real(sql, params)

    monkeypatch.setattr(svc.engine, "query_internal", flaky)
    assert svc.typical_values(parse_release(LIVE)) == {}
    assert svc.typical_values(parse_release(LIVE)) == {}
    assert calls["n"] == 2
