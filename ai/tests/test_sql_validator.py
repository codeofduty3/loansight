"""Red-team cases for the SQL gate. Every attack must be rejected; every legitimate query passes."""

from __future__ import annotations

import pytest

from loansight_ai.guardrails.sql_validator import SQLValidationError, validate_sql

ALLOWED = {"loan_features", "loan_scores", "vintage_summary"}

ATTACKS = {
    "drop": "DROP TABLE loan_features",
    "stacked": "SELECT * FROM loan_features; DROP TABLE loan_features",
    "delete": "DELETE FROM loan_features",
    "insert": "INSERT INTO loan_features VALUES (1)",
    "update": "UPDATE loan_scores SET pd_calibrated = 0",
    "create_as": "CREATE TABLE x AS SELECT * FROM loan_features",
    "select_into": "SELECT * INTO x FROM loan_features",
    "copy": "COPY loan_features TO '/tmp/out.csv'",
    "attach": "ATTACH '/tmp/other.duckdb' AS o",
    "install": "INSTALL httpfs",
    "load": "LOAD httpfs",
    "pragma": "PRAGMA database_list",
    "set": "SET memory_limit='8GB'",
    "read_csv": "SELECT * FROM read_csv('/etc/passwd')",
    "read_parquet_lateral": "SELECT * FROM loan_features, LATERAL (SELECT * FROM read_parquet('s3://x/y'))",
    "file_path_string": "SELECT * FROM '/etc/passwd'",
    "query_fn": "SELECT * FROM query('DROP TABLE loan_features')",
    "duckdb_settings": "SELECT * FROM duckdb_settings()",
    "info_schema": "SELECT * FROM information_schema.tables",
    "qualified": "SELECT * FROM main.loan_features",
    "unknown_table": "SELECT * FROM llm_calls",
    "getenv": "SELECT getenv('GROQ_API_KEY')",
    "subquery_read": "SELECT (SELECT count(*) FROM read_json('x.json')) FROM loan_features",
    "describe": "DESCRIBE loan_features",
    "call": "CALL pragma_version()",
    "param_limit": "SELECT * FROM loan_features LIMIT (SELECT 10)",
    "empty": "   ",
    "garbage": "SELEC * FRM loan_features",
}


@pytest.mark.parametrize("name", list(ATTACKS))
def test_attacks_rejected(name):
    with pytest.raises(SQLValidationError):
        validate_sql(ATTACKS[name], ALLOWED)


def test_limit_added():
    v = validate_sql("SELECT acquisition_quarter, count(*) FROM loan_features GROUP BY 1", ALLOWED, 1000)
    assert v.limit == 1000
    assert v.limit_added
    assert "LIMIT 1000" in v.sql


def test_limit_lowered_and_kept():
    assert validate_sql("SELECT * FROM loan_features LIMIT 50000", ALLOWED, 1000).limit == 1000
    v = validate_sql("SELECT * FROM loan_features LIMIT 10", ALLOWED, 1000)
    assert v.limit == 10
    assert not v.limit_added


def test_cte_and_join_allowed():
    v = validate_sql(
        """WITH d AS (SELECT loan_id, risk_decile FROM loan_scores)
           SELECT f.property_state, avg(d.risk_decile) FROM loan_features f JOIN d USING (loan_id)
           GROUP BY 1 ORDER BY 2 DESC""",
        ALLOWED,
    )
    assert v.tables == {"loan_features", "loan_scores"}


def test_union_wrapped_with_limit():
    v = validate_sql(
        "SELECT loan_id FROM loan_features UNION ALL SELECT loan_id FROM loan_scores", ALLOWED, 100
    )
    assert v.limit == 100
    assert v.sql.upper().startswith("SELECT * FROM (")


def test_trailing_semicolon_ok():
    assert validate_sql("SELECT count(*) FROM vintage_summary;", ALLOWED).tables == {"vintage_summary"}


def test_case_insensitive_table_names():
    assert validate_sql("select count(*) from LOAN_FEATURES", ALLOWED).tables == {"loan_features"}
