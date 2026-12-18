import hashlib
import json
import re
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pytest
from pydantic import ValidationError

from loansight_common import schemas
from loansight_common.schemas import (
    GOLD_TABLES,
    SCHEMA_VERSION,
    SERVING_TABLES,
    ColType,
    Column,
    ServingPointer,
    Table,
    check_duckdb,
)

DATA_MD = Path(__file__).resolve().parents[2] / "docs" / "data.md"
FINGERPRINT = Path(__file__).resolve().parent / "serving_schema_fingerprint.json"


def _serving_fingerprint() -> str:
    """A hash of every serving table's columns, their types and nullability, in order."""
    spec = {
        name: [(c.name, c.type.duckdb, c.nullable) for c in table.columns]
        for name, table in SERVING_TABLES.items()
    }
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()


def test_serving_schema_change_bumps_schema_version():
    """A change to the serving tables must come with a SCHEMA_VERSION bump. The recorded fingerprint
    is for that version: change the tables without bumping and the hash no longer matches; bump the
    version and this file must be re-recorded with the new hash (the value printed by the failure)."""
    recorded = json.loads(FINGERPRINT.read_text())
    assert recorded["schema_version"] == SCHEMA_VERSION, (
        f"SCHEMA_VERSION is {SCHEMA_VERSION} but {FINGERPRINT.name} records {recorded['schema_version']}: "
        "record the new fingerprint for the new version"
    )
    got = _serving_fingerprint()
    assert got == recorded["sha256"], (
        f"the serving tables changed without a SCHEMA_VERSION bump: bump SCHEMA_VERSION, then set "
        f"sha256 in {FINGERPRINT.name} to {got}"
    )


ALL_TABLES = [*GOLD_TABLES.values(), *SERVING_TABLES.values()]


# ------------------------------------------------------------------------------- definitions


@pytest.mark.parametrize("table", ALL_TABLES, ids=lambda t: f"{t.layer}.{t.name}")
def test_every_column_is_named_typed_and_described(table):
    assert table.columns
    for col in table.columns:
        assert re.fullmatch(r"[a-z][a-z0-9_]*", col.name), col.name
        assert isinstance(col.type, ColType)
        assert col.description.strip(), f"{table.name}.{col.name} has no description"


@pytest.mark.parametrize("table", ALL_TABLES, ids=lambda t: f"{t.layer}.{t.name}")
def test_keys_are_not_nullable(table):
    for k in table.key:
        assert not table.column(k).nullable, f"{table.name}.{k}"


def test_duplicate_columns_are_rejected():
    col = Column("loan_id", ColType.STRING, "id")
    with pytest.raises(ValueError, match="duplicate"):
        Table("t", "gold", "row", (col, col))


def test_serving_tables_are_the_ones_in_the_docs():
    assert set(SERVING_TABLES) == {
        "watchlist",
        "list_movement",
        "loan_flags",
        "fairness_report",
        "metro_denials",
        "model_registry",
        "design_check",
        "queue_results",
        "listed_loans",
        "typical_values",
        "loan_history",
        "portfolio_summary",
        "code_labels",
        "loan_index",
    }
    assert "hmda_context" not in SERVING_TABLES  # never next to a loan row
    assert all(t.layer == "serving" for t in SERVING_TABLES.values())


def test_tables_copied_from_gold_keep_the_gold_columns():
    for name in (
        "watchlist",
        "list_movement",
        "loan_flags",
        "fairness_report",
        "model_registry",
        "design_check",
    ):
        assert SERVING_TABLES[name].columns == GOLD_TABLES[name].columns


def test_watchlist_has_no_stored_review_queue():
    names = GOLD_TABLES["watchlist"].names
    assert "in_review_queue" not in names
    assert "queue_rank" not in names
    assert {"previous_tier", "previous_rank"} <= set(names)


def test_one_list_ordered_by_rule_or_model_per_tier():
    watchlist = GOLD_TABLES["watchlist"]
    assert "list" not in watchlist.names
    assert watchlist.key == ("loan_id", "release_month")
    assert watchlist.column("order_source").values == ("rule", "model")
    assert not watchlist.column("tier").nullable
    assert "switched_list" not in watchlist.column("change_since_previous").values
    scores = GOLD_TABLES["loan_scores"]
    assert {"rank_in_tier", "pd_calibrated"} <= set(scores.names)
    assert not {"scorer", "risk_points", "rank_in_clean"} & set(scores.names)
    assert "hidden_loans" not in SERVING_TABLES["portfolio_summary"].names
    assert GOLD_TABLES["fairness_report"].column("scope").values == ("list", "queue")
    assert GOLD_TABLES["model_registry"].column("decision").values == ("promoted", "kept_current")


@pytest.mark.parametrize(
    ("table", "columns"),
    [
        (
            "model_registry",
            ["train_rows", "train_loans", "calib_a", "calib_b", "calib_mean_pred", "calib_actual"],
        ),
        ("model_registry", ["calib_mean_pred_raw", "decision", "decision_reason"]),
        ("hmda_context", ["msa", "hmda_year", "applications", "originations", "denials"]),
        (
            "fairness_report",
            ["release_month", "scope", "active_loans", "flagged_loans", "mean_pd", "actual_rate"],
        ),
        ("fairness_report", ["recall"]),
    ],
)
def test_paired_proposal_columns_are_split(table, columns):
    names = GOLD_TABLES[table].names
    for c in columns:
        assert c in names


def test_fairness_group_types():
    col = GOLD_TABLES["fairness_report"].column("group_type")
    assert col.values == ("state", "hmda_minority", "hmda_age62")
    assert GOLD_TABLES["fairness_report"].column("recall").nullable


def test_listed_loans_holds_every_snapshot_column():
    listed = SERVING_TABLES["listed_loans"].names
    for name in GOLD_TABLES["loan_snapshots"].names:
        assert name in listed


# ------------------------------------------------------------- docs/data.md stays in step

_DOC_TYPES = {
    "string": ColType.STRING,
    "code": ColType.CODE,
    "int": ColType.INT,
    "decimal": ColType.DECIMAL,
    "bool": ColType.BOOL,
    "date": ColType.DATE,
    "list of 4 ints": ColType.INTS,
    "list of (feature, contribution)": ColType.DRIVERS,
}


def _doc_columns(heading: str) -> list[tuple[str, str]]:
    """(column, type) rows of the first table under a ``### `name` `` heading in docs/data.md."""
    text = DATA_MD.read_text()
    start = text.index(f"### `{heading}`")
    end = text.find("\n## ", start)
    end = text.find("\n### ", start + 1) if text.find("\n### ", start + 1) != -1 else end
    rows = []
    for line in text[start:end].splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 3 and cells[0].startswith("`"):
            rows.append((cells[0].strip("`"), cells[1]))
    return rows


@pytest.mark.parametrize("name", ["loan_history", "portfolio_summary", "code_labels", "loan_index"])
def test_built_tables_match_docs(name):
    doc = _doc_columns(name)
    table = SERVING_TABLES[name]
    assert [c for c, _ in doc] == list(table.names)
    for col_name, doc_type in doc:
        assert _DOC_TYPES[doc_type] == table.column(col_name).type, col_name


def test_listed_loans_named_rows_match_docs():
    table = SERVING_TABLES["listed_loans"]
    for col_name, doc_type in _doc_columns("listed_loans"):
        assert _DOC_TYPES[doc_type] == table.column(col_name).type, col_name


def test_serving_table_list_matches_docs():
    text = DATA_MD.read_text()
    section = text[text.index("### Tables\n") : text.index("### Tables copied from gold")]
    names = re.findall(r"^\| `([a-z_]+)` \|", section, flags=re.M)
    assert set(names) == set(SERVING_TABLES)


# ---------------------------------------------------------------------------- contract check


def _empty_serving_file() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for table in SERVING_TABLES.values():
        con.execute(table.duckdb_ddl())
    return con


def test_empty_file_built_from_the_schemas_passes():
    assert check_duckdb(_empty_serving_file()) == []


def test_valid_rows_pass():
    con = _empty_serving_file()
    con.execute("INSERT INTO code_labels VALUES ('loan_purpose', 'C', 'Cash-out refinance')")
    con.execute(
        "INSERT INTO loan_index VALUES "
        "('100001', '2019Q1', DATE '2022-03-01', DATE '2026-06-01', 'active', NULL)"
    )
    assert check_duckdb(con) == []


def test_missing_table():
    con = _empty_serving_file()
    con.execute("DROP TABLE loan_index")
    assert check_duckdb(con) == ["loan_index: table missing"]


def test_extra_and_missing_columns():
    con = _empty_serving_file()
    con.execute("ALTER TABLE watchlist ADD COLUMN in_review_queue BOOLEAN")
    con.execute("ALTER TABLE watchlist DROP COLUMN reason")
    problems = check_duckdb(con)
    assert "watchlist.in_review_queue: column not in the schema" in problems
    assert "watchlist.reason: column missing" in problems


def test_wrong_type():
    con = _empty_serving_file()
    con.execute("ALTER TABLE loan_index ALTER COLUMN first_release TYPE VARCHAR")
    assert check_duckdb(con) == ["loan_index.first_release: type VARCHAR, expected DATE"]


def test_nulls_in_a_non_nullable_column():
    con = duckdb.connect()
    con.execute("CREATE TABLE code_labels (field VARCHAR, code VARCHAR, label VARCHAR)")
    con.execute("INSERT INTO code_labels VALUES ('channel', 'R', NULL)")
    tables = {"code_labels": SERVING_TABLES["code_labels"]}
    assert check_duckdb(con, tables) == ["code_labels.label: 1 nulls in a non-nullable column"]


def test_values_outside_an_enumeration():
    con = _empty_serving_file()
    con.execute(
        "INSERT INTO loan_index VALUES "
        "('100001', '2019Q1', DATE '2022-03-01', DATE '2026-06-01', 'foreclosed', NULL)"
    )
    assert check_duckdb(con) == ["loan_index.final_outcome: values not allowed: ['foreclosed']"]


def test_integer_enumeration():
    con = _empty_serving_file()
    con.execute(
        "INSERT INTO watchlist VALUES "
        "('1', DATE '2026-06-01', 1, 5, 1, 'rule', 1, NULL, 'late', NULL, NULL, 'new')"
    )
    assert check_duckdb(con) == ["watchlist.tier: values not allowed: [5]"]


def test_order_source_enumeration():
    con = _empty_serving_file()
    con.execute(
        "INSERT INTO watchlist VALUES "
        "('1', DATE '2026-06-01', 1, 1, 1, 'risk_points', 1, NULL, 'late', NULL, NULL, 'new')"
    )
    assert check_duckdb(con) == ["watchlist.order_source: values not allowed: ['risk_points']"]


def test_duplicate_keys():
    con = _empty_serving_file()
    con.execute("INSERT INTO code_labels VALUES ('channel', 'R', 'Retail'), ('channel', 'R', 'Retail again')")
    assert check_duckdb(con) == ["code_labels: 1 duplicate keys on (field, code)"]


# ------------------------------------------------------------------------- serving/current.json


def _pointer(**overrides):
    data = {
        "live_release": "2026-06",
        "served_releases": ["2025-12", "2026-03", "2026-06"],
        "path": "serving/2026-06/loansight.duckdb",
        "sha256": "a" * 64,
        "size_bytes": 1024,
        "model_version": "2026-06_r1",
        "built_at": "2026-12-09T03:00:00+00:00",
    }
    data.update(overrides)
    return data


def test_pointer_allows_gaps():
    # The fixture serves 2025-06, 2025-12 and 2026-06 so one release has complete outcomes.
    assert ServingPointer.model_validate(_pointer(served_releases=["2025-06", "2025-12", "2026-06"]))


def test_pointer_round_trip():
    pointer = ServingPointer.model_validate(_pointer())
    assert pointer.schema_version == schemas.SCHEMA_VERSION
    assert pointer.built_at == datetime(2026, 12, 9, 3, tzinfo=UTC)
    assert ServingPointer.model_validate_json(pointer.model_dump_json()) == pointer


@pytest.mark.parametrize(
    "overrides",
    [
        {"live_release": "2026-05"},
        {"served_releases": []},
        {"served_releases": ["2025-12", "2025-12", "2026-06"]},  # a repeat
        {"served_releases": ["2026-06", "2026-03"]},  # newest first
        {"served_releases": ["2025-12", "2026-03"]},  # does not end with the live release
        {"path": "/abs/loansight.duckdb"},
        {"path": "s3://bucket/serving/2026-06/loansight.duckdb"},
        {"path": "../loansight.duckdb"},
        {"path": "serving/2026-06/loansight.parquet"},
        {"sha256": "A" * 64},
        {"size_bytes": 0},
        {"built_at": "2026-12-09T03:00:00"},  # no time zone
        {"schema_version": schemas.SCHEMA_VERSION + 1},
        {"unknown_field": 1},
    ],
)
def test_pointer_rejects(overrides):
    with pytest.raises(ValidationError):
        ServingPointer.model_validate(_pointer(**overrides))


def test_first_served_release_is_a_release():
    from loansight_common.releases import parse_release

    assert parse_release(schemas.FIRST_SERVED_RELEASE) == date(2022, 3, 1)
