"""/loans/{loan_id} on the small serving file from conftest (issue P2).

The file serves 2025-09 (outcomes complete) and 2025-12 (live); L10-L42 are on the list at both.
``_details`` adds the loans' ``loan_index`` rows, L10's payment history, drivers and a code label.
U1 is not on the list: its rows are in a local gold folder and its months in a local silver folder.
"""

from datetime import date

import duckdb
import pytest
from conftest import build_serving, insert
from fastapi.testclient import TestClient

from loansight_api.config import get_settings
from loansight_api.main import create_app
from loansight_common.labels import add_months
from loansight_common.schemas import GOLD_TABLES


def _details(con) -> None:
    con.execute("""
        INSERT INTO loan_index VALUES
            ('L10', '2019Q1', DATE '2025-09-01', DATE '2025-12-01', 'active', NULL),
            ('L11', '2019Q1', DATE '2025-06-01', DATE '2025-09-01', 'defaulted', DATE '2025-11-01'),
            ('U1', '2019Q1', DATE '2025-09-01', DATE '2025-12-01', 'active', NULL),
            ('N1', '2026Q1', DATE '2026-03-01', DATE '2026-03-01', 'active', NULL)
    """)
    con.execute("""
        UPDATE listed_loans SET channel = 'R', dti = 49, outcome = 'active',
            top_drivers = [{'feature': 'dti', 'contribution': 0.5}],
            default_next_12m = CASE WHEN release_month = DATE '2025-09-01' THEN false END
    """)
    con.execute("INSERT INTO code_labels VALUES ('channel', 'R', 'Retail')")
    # 40 months up to the live release; the month before it has no delinquency status.
    for i in range(40):
        month = add_months(date(2025, 12, 1), -i)
        con.execute(
            "INSERT INTO loan_history VALUES ('L10', ?, ?, false, false, 1000.0, 4.5)",
            [month, None if i == 1 else 0],
        )


def write_gold(root) -> None:
    """U1's rows in a local gold folder, laid out as in S3: {table}/release=YYYY-MM/*.parquet."""
    con = duckdb.connect()
    for table in ("loan_snapshots", "loan_outcomes"):
        con.execute(GOLD_TABLES[table].duckdb_ddl())
    for month in (date(2025, 9, 1), date(2025, 12, 1)):
        insert(con, "loan_snapshots", loan_id="U1", release_month=month, channel="R", property_state="NY")
        insert(
            con,
            "loan_outcomes",
            loan_id="U1",
            release_month=month,
            default_next_12m=True,
            outcome="defaulted",
            outcome_month=date(2026, 2, 1),
            outcome_status="complete",
        )
    for table in ("loan_snapshots", "loan_outcomes"):
        for release in ("2025-09", "2025-12"):
            folder = root / table / f"release={release}"
            folder.mkdir(parents=True)
            con.execute(
                f"COPY (SELECT * FROM {table} WHERE release_month = DATE '{release}-01') "
                f"TO '{folder / 'part-00000.parquet'}' (FORMAT parquet)"
            )
    con.close()


def write_silver(root) -> None:
    """40 months of U1 (and one month of another loan) in a local silver folder, laid out as in S3:
    fannie_performance/acq_quarter=YYYYQn/*.parquet. The live release's month is in forbearance and
    modified; the month before has no delinquency status."""
    folder = root / "fannie_performance" / "acq_quarter=2019Q1"
    folder.mkdir(parents=True)
    con = duckdb.connect()
    con.execute("""
        CREATE TABLE p (loan_id VARCHAR, period DATE, months_delinquent INTEGER, borrower_assistance VARCHAR,
                        modified VARCHAR, current_upb DECIMAL(12, 2), current_interest_rate DECIMAL(6, 3))
    """)
    for i in range(40):
        month = add_months(date(2025, 12, 1), -i)
        con.execute(
            "INSERT INTO p VALUES ('U1', ?, ?, ?, ?, 2000.5, 6.125)",
            [month, None if i == 1 else 2, "F" if i == 0 else None, "Y" if i == 0 else "N"],
        )
    con.execute("INSERT INTO p VALUES ('U2', DATE '2025-12-01', 0, NULL, 'N', 1.0, 1.0)")
    con.execute(f"COPY p TO '{folder / 'part-00000.parquet'}' (FORMAT parquet)")
    con.close()


@pytest.fixture
def loans(env, tmp_path, api_key):
    root = tmp_path / "loans"
    build_serving(root, ["2025-09", "2025-12"], complete=("2025-09",), extra=_details)
    env.setenv("LOANSIGHT_SERVING_POINTER", str(root / "serving" / "current.json"))
    write_gold(tmp_path / "gold")
    env.setenv("LOANSIGHT_GOLD_ROOT", str(tmp_path / "gold"))
    write_silver(tmp_path / "silver")
    env.setenv("LOANSIGHT_SILVER_ROOT", str(tmp_path / "silver"))
    get_settings.cache_clear()
    with TestClient(create_app(), headers={"X-API-Key": api_key}) as c:
        yield c


def test_loan_needs_the_key(client):
    assert client.get("/loans/L10").status_code == 401


def test_listed_loan_at_the_live_release(loans):
    body = loans.get("/loans/L10").json()
    assert (body["status"], body["release"], body["as_of_release"], body["data_as_of"]) == (
        "active",
        "2025-12",
        "2025-12",
        "2025-12",
    )
    assert (body["on_list"], body["acquisition_quarter"]) == (True, "2019Q1")
    assert set(GOLD_TABLES["loan_snapshots"].names) < set(body["snapshot"])
    assert (body["snapshot"]["channel"], body["snapshot"]["channel_label"]) == ("R", "Retail")
    assert (body["flag"]["payment_trouble"], body["flag"]["tier"]) == (True, 1)
    assert body["score"] == {
        "model_version": "2025-06_r1",
        "pd_calibrated": 0.2,
        "rank_in_tier": 1,
        "tier_loans": 3,
        "top_drivers": [{"feature": "dti", "label": "DTI 49%", "contribution": 0.5}],
    }
    assert "outcome" not in body  # the live release has no outcome yet
    history = body["payment_history"]
    assert (len(history), history[0]["month"], history[-1]["month"]) == (36, "2023-01-01", "2025-12-01")
    assert "months_delinquent" not in history[-2]
    assert body["release_history"] == [
        {"release": "2025-09", "on_list": True, "tier": 1, "pd_calibrated": 0.2},
        {"release": "2025-12", "on_list": True, "tier": 1, "pd_calibrated": 0.2},
    ]


def test_past_release_has_the_outcome(loans):
    body = loans.get("/loans/L10?release=2025-09").json()
    assert body["outcome"] == {"default_next_12m": False, "outcome": "active", "outcome_status": "complete"}


def test_loan_that_left_the_book_shows_its_last_release(loans):
    body = loans.get("/loans/L11").json()
    assert (body["status"], body["release"], body["as_of_release"], body["on_list"]) == (
        "defaulted",
        "2025-12",
        "2025-09",
        True,
    )
    assert body["flag"]["tier"] == 1


def test_loan_not_on_the_list_is_read_from_gold(loans):
    body = loans.get("/loans/U1").json()
    assert (body["status"], body["as_of_release"], body["on_list"]) == ("active", "2025-12", False)
    assert set(GOLD_TABLES["loan_snapshots"].names) < set(body["snapshot"])
    assert (body["snapshot"]["property_state"], body["snapshot"]["channel_label"]) == ("NY", "Retail")
    # Only payment-trouble loans have flags and scores.
    assert not {"flag", "score", "outcome"} & set(body)
    assert [p["on_list"] for p in body["release_history"]] == [False, False]
    past = loans.get("/loans/U1?release=2025-09").json()
    assert past["outcome"] == {
        "default_next_12m": True,
        "outcome": "defaulted",
        "outcome_month": "2026-02-01",
        "outcome_status": "complete",
    }


def test_loan_not_on_the_list_has_its_payment_history_from_silver(loans):
    history = loans.get("/loans/U1").json()["payment_history"]
    assert (len(history), history[0]["month"], history[-1]["month"]) == (36, "2023-01-01", "2025-12-01")
    assert history[-1] == {
        "month": "2025-12-01",
        "months_delinquent": 2,
        "in_forbearance": True,
        "modified": True,
        "current_upb": 2000.5,
        "current_interest_rate": 6.125,
    }
    assert "months_delinquent" not in history[-2]
    assert (history[0]["in_forbearance"], history[0]["modified"]) == (False, False)
    past = loans.get("/loans/U1?release=2025-09").json()["payment_history"]
    assert (len(past), past[-1]["month"]) == (36, "2025-09-01")


def test_loan_not_in_gold_returns_its_status(loans, env):
    """A failed gold or silver read (here: no partition) leaves out the snapshot and the payment history,
    not the loan."""
    env.setenv("LOANSIGHT_GOLD_ROOT", "/nonexistent/gold")
    env.setenv("LOANSIGHT_SILVER_ROOT", "/nonexistent/silver")
    get_settings.cache_clear()
    with TestClient(create_app(), headers=loans.headers) as c:
        body = c.get("/loans/U1").json()
    assert (body["status"], body["on_list"]) == ("active", False)
    assert not {"snapshot", "payment_history"} & set(body)


def test_loan_not_yet_acquired(loans):
    body = loans.get("/loans/N1").json()
    assert (body["status"], body["on_list"]) == ("not_yet_acquired", False)
    assert "as_of_release" not in body


def test_unknown_loan_or_release_is_404(loans):
    assert loans.get("/loans/X1").status_code == 404
    assert loans.get("/loans/L10?release=2025-06").status_code == 404
