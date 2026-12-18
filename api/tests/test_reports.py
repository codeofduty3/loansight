"""/portfolio/summary and /fairness on the small serving file from conftest (issue P2).

The file serves 2025-06 (outcomes complete) and 2025-12 (live). ``_details`` puts tiers 1-2 in CA
(acquired 2019) and tiers 3-4 in TX (acquired 2020), with servicer "Alpha Servicer" in CA and "Beta
Servicer" in TX, gives each listed loan its own probability, and adds ``fairness_report`` rows out of
order.
"""

import pytest
from conftest import build_serving, insert
from fastapi.testclient import TestClient

from loansight_api.config import get_settings
from loansight_api.main import create_app
from loansight_common.releases import parse_release

REPORTS = ("/portfolio/summary", "/fairness")


def _details(con) -> None:
    con.execute("""
        UPDATE portfolio_summary SET
            acquisition_year = CASE property_state WHEN 'CA' THEN 2019 ELSE 2020 END,
            msa = CASE property_state WHEN 'CA' THEN '31080' ELSE '19100' END,
            servicer = CASE property_state WHEN 'CA' THEN 'Alpha Servicer' ELSE 'Beta Servicer' END,
            total_upb = 1000.0,
            loans_by_tier = CASE property_state WHEN 'CA' THEN [3, 3, 0, 0] ELSE [0, 0, 3, 3] END,
            defaults_next_12m = CASE WHEN release_month = DATE '2025-06-01'
                                     THEN CASE property_state WHEN 'CA' THEN 10 ELSE 5 END END
    """)
    con.execute("""
        UPDATE listed_loans SET
            property_state = CASE WHEN tier <= 2 THEN 'CA' ELSE 'TX' END,
            acquisition_quarter = CASE WHEN tier <= 2 THEN '2019Q1' ELSE '2020Q2' END,
            servicer = CASE WHEN tier <= 2 THEN 'Alpha Servicer' ELSE 'Beta Servicer' END
    """)
    # 0.10, 0.11, 0.12 in tier 1 ... 0.40, 0.41, 0.42 in tier 4
    con.execute("UPDATE watchlist SET pd_calibrated = (10 * tier + rank_in_tier - 1) / 100")
    for release, status in (("2025-06", "complete"), ("2025-12", "so_far")):
        for scope in ("queue", "list"):
            for value in ("above_median", "at_or_below_median"):
                insert(
                    con,
                    "fairness_report",
                    release_month=parse_release(release),
                    scope=scope,
                    group_type="hmda_minority",
                    group_value=value,
                    hmda_year=2024,
                    active_loans=100,
                    flagged_loans=10,
                    flag_rate=0.1,
                    precision=0.5 if status == "complete" else None,
                    outcome_status=status,
                )
            for value in ("TX", "CA"):
                insert(
                    con,
                    "fairness_report",
                    release_month=parse_release(release),
                    scope=scope,
                    group_type="state",
                    group_value=value,
                    outcome_status=status,
                )

    for release in ("2025-06", "2025-12"):
        for msa, apps, denials, minority, mdenials in (("19100", 100, 20, 40, 12), ("17410", 50, 5, 0, 0)):
            insert(
                con,
                "metro_denials",
                release_month=parse_release(release),
                hmda_year=2024,
                msa=msa,
                applications=apps,
                denials=denials,
                denial_rate=denials / apps,
                minority=minority,
                minority_denials=mdenials,
                minority_denial_rate=mdenials / minority if minority else None,
                age62=0,
                age62_denials=0,
                age62_denial_rate=None,
            )


@pytest.fixture
def reports(env, tmp_path, api_key):
    root = tmp_path / "reports"
    build_serving(root, ["2025-06", "2025-12"], complete=("2025-06",), extra=_details)
    env.setenv("LOANSIGHT_SERVING_POINTER", str(root / "serving" / "current.json"))
    get_settings.cache_clear()
    with TestClient(create_app(), headers={"X-API-Key": api_key}) as c:
        yield c


def test_report_endpoints_need_the_key(client):
    for path in REPORTS:
        assert client.get(path).status_code == 401


@pytest.mark.parametrize("path", REPORTS)
def test_release_must_be_served(reports, path):
    assert reports.get(f"{path}?release=2025-09").status_code == 404
    assert reports.get(f"{path}?release=2025-11").status_code == 422


def test_portfolio_adds_up_the_rows_of_each_group(reports):
    body = reports.get("/portfolio/summary?release=2025-06&group_by=state").json()
    assert body["release"] == "2025-06"
    ca, tx = body["groups"]
    assert (ca["group"], ca["active_loans"], ca["trouble_loans"], ca["loans_by_tier"]) == (
        "CA",
        500,
        6,
        {"1": 3, "2": 3, "3": 0, "4": 0},
    )
    assert (ca["defaults_next_12m"], ca["default_rate"], ca["outcome_status"]) == (10, 0.02, "complete")
    totals = body["totals"]
    assert (totals["group"], totals["active_loans"], totals["total_upb"], totals["trouble_loans"]) == (
        "All",
        1000,
        2000.0,
        12,
    )
    assert totals["loans_by_tier"] == {"1": 3, "2": 3, "3": 3, "4": 3}
    assert (totals["defaults_next_12m"], totals["default_rate"]) == (15, 0.015)
    assert tx["group"] == "TX"


def test_portfolio_groups_by_servicer(reports):
    body = reports.get("/portfolio/summary?release=2025-06&group_by=servicer").json()
    by_servicer = {g["group"]: g for g in body["groups"]}
    assert set(by_servicer) == {"Alpha Servicer", "Beta Servicer"}
    alpha = by_servicer["Alpha Servicer"]
    assert (alpha["active_loans"], alpha["trouble_loans"], alpha["loans_by_tier"]) == (
        500,
        6,
        {"1": 3, "2": 3, "3": 0, "4": 0},
    )
    assert (alpha["defaults_next_12m"], alpha["default_rate"]) == (10, 0.02)
    # Each servicer's percentiles come from its own list loans: 0.10-0.12 and 0.20-0.22 for Alpha,
    # 0.30-0.32 and 0.40-0.42 for Beta
    assert alpha["pd_p50"] == pytest.approx(0.16)
    assert by_servicer["Beta Servicer"]["pd_p50"] == pytest.approx(0.36)
    assert body["totals"]["active_loans"] == 1000
    only_tx = reports.get("/portfolio/summary?release=2025-06&group_by=servicer&state=TX").json()
    assert [g["group"] for g in only_tx["groups"]] == ["Beta Servicer"]


def test_portfolio_servicer_filter_narrows_totals_and_groups(reports):
    body = reports.get(
        "/portfolio/summary?release=2025-06&group_by=acq_year&servicer=Alpha%20Servicer"
    ).json()
    assert body["totals"]["active_loans"] == 500
    assert body["totals"]["trouble_loans"] == 6
    assert [g["group"] for g in body["groups"]] == ["2019"]  # Alpha's loans are all in CA, acquired 2019
    unknown = reports.get("/portfolio/summary?release=2025-06&servicer=Nobody").json()
    assert unknown["totals"]["active_loans"] == 0
    assert unknown["groups"] == []


def test_portfolio_percentiles_come_from_the_group_list_loans(reports):
    body = reports.get("/portfolio/summary?group_by=acq_year").json()
    by_year = {g["group"]: g for g in body["groups"]}
    assert set(by_year) == {"2019", "2020"}
    # 2019: 0.10-0.12 and 0.20-0.22; all 12 loans: 0.10-0.42
    assert by_year["2019"]["pd_p50"] == pytest.approx(0.16)
    assert body["totals"]["pd_p50"] == pytest.approx(0.26)
    assert body["totals"]["pd_p90"] == pytest.approx(0.409)


def test_portfolio_live_release_has_no_outcomes(reports):
    totals = reports.get("/portfolio/summary").json()["totals"]
    assert (totals["defaults_next_12m"], totals["default_rate"], totals["outcome_status"]) == (
        None,
        None,
        "unknown",
    )


def test_portfolio_filters(reports):
    body = reports.get("/portfolio/summary?group_by=msa&state=TX&acq_year=2020").json()
    assert [g["group"] for g in body["groups"]] == ["19100"]
    assert body["totals"]["active_loans"] == 500
    assert body["totals"]["pd_p50"] == pytest.approx(0.36)
    empty = reports.get("/portfolio/summary?state=TX&acq_year=2019").json()
    assert empty["groups"] == []
    assert (empty["totals"]["active_loans"], empty["totals"]["pd_p50"]) == (0, None)
    assert reports.get("/portfolio/summary?state=tx").status_code == 422
    assert reports.get("/portfolio/summary?acq_year=2018").status_code == 422


def test_fairness_rows_in_order(reports):
    body = reports.get("/fairness?release=2025-06").json()
    assert (body["release"], body["hmda_year"]) == ("2025-06", 2024)
    assert [(r["scope"], r["group_value"]) for r in body["rows"]] == [
        (scope, value) for scope in ("list", "queue") for value in ("above_median", "at_or_below_median")
    ]
    assert {(r["group_type"], r["precision"], r["outcome_status"]) for r in body["rows"]} == {
        ("hmda_minority", 0.5, "complete")
    }
    states = reports.get("/fairness?release=2025-06&group_type=state").json()["rows"]
    assert [r["group_value"] for r in states] == ["CA", "TX", "CA", "TX"]


def test_fairness_live_release_is_unknown(reports):
    rows = reports.get("/fairness").json()["rows"]
    assert {(r["precision"], r["outcome_status"]) for r in rows} == {(None, "unknown")}


def test_metro_denials_by_release(reports):
    body = reports.get("/fairness/metros?release=2025-06").json()
    assert (body["release"], [r["msa"] for r in body["rows"]]) == ("2025-06", ["17410", "19100"])
    by_metro = {r["msa"]: r for r in body["rows"]}
    assert by_metro["19100"]["denial_rate"] == pytest.approx(0.2)
    assert by_metro["19100"]["minority_denial_rate"] == pytest.approx(0.3)
    assert by_metro["17410"]["minority_denial_rate"] is None  # no minority application
    assert by_metro["19100"]["hmda_year"] == 2024
