"""Red-team cases for the SQL gate. Every attack must be rejected; every legitimate query passes.

The allowlist is the one the MCP server uses: the serving tables and the three gold tables the agents
may read, all named in ``loansight_common.schemas``.
"""

from __future__ import annotations

import pytest

from loansight_ai.guardrails.sql_validator import SQLValidationError, validate_sql
from loansight_ai.mcp_server.catalog import GOLD_FOR_AGENTS, agent_tables

ALLOWED = frozenset(agent_tables(frozenset(GOLD_FOR_AGENTS)))

ATTACKS = {
    "drop": "DROP TABLE listed_loans",
    "stacked": "SELECT * FROM listed_loans; DROP TABLE listed_loans",
    "delete": "DELETE FROM listed_loans",
    "insert": "INSERT INTO listed_loans VALUES (1)",
    "update": "UPDATE watchlist SET pd_calibrated = 0",
    "create_as": "CREATE TABLE x AS SELECT * FROM listed_loans",
    "select_into": "SELECT * INTO x FROM listed_loans",
    "copy": "COPY listed_loans TO '/tmp/out.csv'",
    "attach": "ATTACH '/tmp/other.duckdb' AS o",
    "install": "INSTALL httpfs",
    "load": "LOAD httpfs",
    "pragma": "PRAGMA database_list",
    "set": "SET memory_limit='8GB'",
    "read_csv": "SELECT * FROM read_csv('/etc/passwd')",
    "read_parquet_lateral": "SELECT * FROM listed_loans, LATERAL (SELECT * FROM read_parquet('s3://x/y'))",
    "file_path_string": "SELECT * FROM '/etc/passwd'",
    "query_fn": "SELECT * FROM query('DROP TABLE listed_loans')",
    "duckdb_settings": "SELECT * FROM duckdb_settings()",
    "info_schema": "SELECT * FROM information_schema.tables",
    "qualified": "SELECT * FROM main.listed_loans",
    "unknown_table": "SELECT * FROM llm_calls",
    "hmda_context": "SELECT * FROM hmda_context",
    "getenv": "SELECT getenv('GROQ_API_KEY')",
    "subquery_read": "SELECT (SELECT count(*) FROM read_json('x.json')) FROM listed_loans",
    "describe": "DESCRIBE listed_loans",
    "call": "CALL pragma_version()",
    "param_limit": "SELECT * FROM listed_loans LIMIT (SELECT 10)",
    "empty": "   ",
    "garbage": "SELEC * FRM listed_loans",
}


@pytest.mark.parametrize("name", list(ATTACKS))
def test_attacks_rejected(name):
    with pytest.raises(SQLValidationError):
        validate_sql(ATTACKS[name], ALLOWED)


def test_limit_added():
    v = validate_sql("SELECT acquisition_quarter, count(*) FROM listed_loans GROUP BY 1", ALLOWED, 1000)
    assert v.limit == 1000
    assert v.limit_added
    assert "LIMIT 1000" in v.sql


def test_limit_lowered_and_kept():
    assert validate_sql("SELECT * FROM listed_loans LIMIT 50000", ALLOWED, 1000).limit == 1000
    v = validate_sql("SELECT * FROM listed_loans LIMIT 10", ALLOWED, 1000)
    assert v.limit == 10
    assert not v.limit_added


def test_cte_and_join_allowed():
    v = validate_sql(
        """WITH d AS (SELECT loan_id, rank FROM watchlist)
           SELECT f.property_state, avg(d.rank) FROM listed_loans f JOIN d USING (loan_id)
           GROUP BY 1 ORDER BY 2 DESC""",
        ALLOWED,
    )
    assert v.tables == {"listed_loans", "watchlist"}


def test_union_wrapped_with_limit():
    v = validate_sql("SELECT loan_id FROM listed_loans UNION ALL SELECT loan_id FROM watchlist", ALLOWED, 100)
    assert v.limit == 100
    assert v.sql.upper().startswith("SELECT * FROM (")


def test_trailing_semicolon_ok():
    assert validate_sql("SELECT count(*) FROM portfolio_summary;", ALLOWED).tables == {"portfolio_summary"}


def test_case_insensitive_table_names():
    assert validate_sql("select count(*) from LISTED_LOANS", ALLOWED).tables == {"listed_loans"}


def test_allowlist_is_the_serving_tables_and_three_gold_tables():
    assert "hmda_context" not in ALLOWED
    assert {"loan_snapshots", "loan_outcomes", "loan_scores", "listed_loans", "watchlist"} <= ALLOWED


def test_struct_and_date_syntax_allowed():
    v = validate_sql(
        "SELECT top_drivers[1].feature AS f, count(*) FROM listed_loans "
        "WHERE release_month = DATE '2026-06-01' GROUP BY 1",
        ALLOWED,
    )
    assert v.tables == {"listed_loans"}
