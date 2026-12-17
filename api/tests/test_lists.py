"""/watchlist, /watchlist/summary and /watchlist/movement on the small serving file from conftest (issue P2).

The file serves 2025-09 (outcomes complete) and 2025-12 (live), 3 loans in each of tiers 1-4. ``_details``
gives the loans states, channels, a previous status, drivers and outcomes, and adds ``list_movement``.
"""

import pytest
from conftest import RULE_THEN_MODEL, build_serving
from fastapi.testclient import TestClient

from loansight_api.config import get_settings
from loansight_api.main import create_app

LISTS = ("/watchlist", "/watchlist/summary?group_by=state", "/watchlist/movement")


def _details(con) -> None:
    con.execute("""
        UPDATE listed_loans SET
            property_state = CASE WHEN loan_id = 'L10'
                                    OR (loan_id = 'L20' AND release_month = DATE '2025-12-01')
                                  THEN 'CA' ELSE 'TX' END,
            acquisition_quarter = '2019Q1',
            channel = CASE WHEN tier = 1 THEN 'R' ELSE 'C' END,
            servicer = CASE WHEN tier = 1 THEN 'Big Bank, N.A.' ELSE 'Other Servicer' END,
            ever_late_3y = true, months_since_last_late = 2, dti = 49,
            top_drivers = [{'feature': 'dti', 'contribution': 0.5},
                           {'feature': 'channel', 'contribution': 0.1}],
            default_next_12m = CASE WHEN release_month = DATE '2025-12-01' THEN NULL
                                    ELSE loan_id IN ('L10', 'L11') END,
            outcome = CASE WHEN release_month = DATE '2025-09-01' AND loan_id IN ('L10', 'L11')
                           THEN 'defaulted' ELSE 'active' END
    """)
    con.execute(
        "UPDATE watchlist SET previous_tier = tier, change_since_previous = 'same' WHERE loan_id <> 'L10'"
    )
    con.execute(
        "INSERT INTO code_labels VALUES ('channel', 'R', 'Retail'), ('channel', 'C', 'Correspondent')"
    )
    con.execute("""
        INSERT INTO list_movement (release_month, from_status, to_status, servicer, loans, upb) VALUES
            (DATE '2025-12-01', 'tier_2', 'off_list', 'Big Bank, N.A.', 1, 50.0),
            (DATE '2025-12-01', 'tier_1', 'tier_1', 'Big Bank, N.A.', 1, 100.0),
            (DATE '2025-12-01', 'tier_1', 'tier_1', 'Other Servicer', 1, 100.0),
            (DATE '2025-12-01', 'not_listed', 'tier_1', 'Big Bank, N.A.', 1, 100.0)
    """)


@pytest.fixture
def lists(env, tmp_path, api_key):
    root = tmp_path / "lists"
    build_serving(root, ["2025-09", "2025-12"], complete=("2025-09",), extra=_details)
    env.setenv("LOANSIGHT_SERVING_POINTER", str(root / "serving" / "current.json"))
    get_settings.cache_clear()
    with TestClient(create_app(), headers={"X-API-Key": api_key}) as c:
        yield c


def ids(body: dict) -> list[str]:
    return [r["loan_id"] for r in body["items"]]


def test_list_endpoints_need_the_key(client):
    for path in LISTS:
        assert client.get(path).status_code == 401


@pytest.mark.parametrize("path", LISTS)
def test_release_must_be_served(lists, path):
    sep = "&" if "?" in path else "?"
    assert lists.get(f"{path}{sep}release=2025-06").status_code == 404
    assert lists.get(f"{path}{sep}release=2025-11").status_code == 422


def test_watchlist_first_page_in_list_order(lists):
    body = lists.get("/watchlist").json()
    assert (body["release"], body["total"], body["page"], body["page_size"]) == ("2025-12", 12, 1, 100)
    assert body["tier_order"] == {str(t): s for t, s in RULE_THEN_MODEL.items()}
    assert [r["rank"] for r in body["items"]] == list(range(1, 13))
    first = body["items"][0]
    assert (first["loan_id"], first["tier"], first["state"], first["change_since_previous"]) == (
        "L10",
        1,
        "CA",
        "new",
    )
    assert first["last_late_month"] == "2025-10-01"
    assert [d["label"] for d in first["top_drivers"]] == ["DTI 49%", "Channel: Retail"]
    assert "outcome" not in first  # the live release has no outcome yet


def test_watchlist_past_release_has_outcomes(lists):
    first = lists.get("/watchlist?release=2025-09").json()["items"][0]
    assert first["outcome"] == {
        "default_next_12m": True,
        "outcome": "defaulted",
        "outcome_status": "complete",
    }


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("tier=2", ["L20", "L21", "L22"]),
        ("state=CA", ["L10", "L20"]),
        ("channel=R", ["L10", "L11", "L12"]),
        ("from_status=not_listed", ["L10"]),
        ("from_status=tier_4", ["L40", "L41", "L42"]),
        ("change=new", ["L10"]),
        ("loan_id=L31", ["L31"]),
        ("acq_year=2020", []),
        ("servicer=Big%20Bank%2C%20N.A.", ["L10", "L11", "L12"]),
        ("tier=1&from_status=tier_1", ["L11", "L12"]),
    ],
)
def test_watchlist_filters(lists, query, expected):
    body = lists.get(f"/watchlist?{query}").json()
    assert (ids(body), body["total"]) == (expected, len(expected))


def test_watchlist_pages_and_csv(lists):
    assert lists.get("/watchlist?page=2").json()["items"] == []
    r = lists.get("/watchlist?format=csv&tier=1")
    assert r.headers["content-type"].startswith("text/csv")
    header, *lines = r.text.splitlines()
    assert header.startswith("loan_id,rank,tier,rank_in_tier,order_source")
    assert [line.split(",")[0] for line in lines] == ["L10", "L11", "L12"]
    assert "DTI 49%; Channel: Retail" in lines[0]


def test_summary_by_state_sorted_by_share(lists):
    body = lists.get("/watchlist/summary?group_by=state").json()
    tx, ca = body["groups"]
    assert (tx["group"], tx["active_loans"], tx["on_list"], tx["share_on_list"]) == ("TX", 500, 10, 0.02)
    assert (ca["group"], ca["on_list"], ca["by_tier"], ca["new_this_release"]) == (
        "CA",
        2,
        {"1": 1, "2": 1, "3": 0, "4": 0},
        1,
    )
    # L20 moved from TX to CA since 2025-09: CA's share went from 1/500 to 2/500.
    assert ca["share_change_points"] == pytest.approx(0.2)
    assert tx["share_change_points"] == pytest.approx(-0.2)
    assert ca["default_rate"] is None  # live release


def test_summary_by_channel_has_labels_and_no_share(lists):
    body = lists.get("/watchlist/summary?group_by=channel&release=2025-09").json()
    c, r = body["groups"]  # no active-loan counts by channel: most loans on the list first
    assert (c["group"], c["label"], c["on_list"]) == ("C", "Correspondent", 9)
    assert (r["group"], r["label"], r["on_list"]) == ("R", "Retail", 3)
    assert (r["active_loans"], r["share_on_list"], r["share_change_points"]) == (None, None, None)
    assert r["default_rate"] == pytest.approx(2 / 3)


def test_summary_does_not_group_by_servicer(lists):
    # Servicer groups come from /portfolio/summary; the watchlist summary's enum leaves it out.
    assert lists.get("/watchlist/summary?group_by=servicer").status_code == 422


def test_movement_in_status_order(lists):
    body = lists.get("/watchlist/movement").json()
    assert (body["release"], body["previous_release"]) == ("2025-12", "2025-09")
    assert [(c["from_status"], c["to_status"], c["loans"]) for c in body["cells"]] == [
        ("not_listed", "tier_1", 1),
        ("tier_1", "tier_1", 2),
        ("tier_2", "off_list", 1),
    ]


def test_movement_narrows_to_one_servicer(lists):
    other = lists.get("/watchlist/movement?servicer=Other%20Servicer").json()
    assert [(c["from_status"], c["to_status"], c["loans"], c["upb"]) for c in other["cells"]] == [
        ("tier_1", "tier_1", 1, 100.0),
    ]
    big = lists.get("/watchlist/movement?servicer=Big%20Bank%2C%20N.A.").json()
    assert [(c["from_status"], c["to_status"], c["loans"]) for c in big["cells"]] == [
        ("not_listed", "tier_1", 1),
        ("tier_1", "tier_1", 1),
        ("tier_2", "off_list", 1),
    ]
    assert lists.get("/watchlist/movement?servicer=Nobody").json()["cells"] == []


def test_summary_narrows_to_one_servicer(lists):
    # _details: tier-1 loans are Big Bank, N.A.; tiers 2-4 are Other Servicer
    everyone = lists.get("/watchlist/summary?group_by=state").json()["groups"]
    big = lists.get("/watchlist/summary?group_by=state&servicer=Big%20Bank%2C%20N.A.").json()["groups"]
    other = lists.get("/watchlist/summary?group_by=state&servicer=Other%20Servicer").json()["groups"]
    total = lambda groups: sum(g["on_list"] for g in groups)  # noqa: E731
    tier_1 = sum(g["by_tier"]["1"] for g in everyone)
    assert total(big) == tier_1 > 0
    assert total(big) + total(other) == total(everyone)
