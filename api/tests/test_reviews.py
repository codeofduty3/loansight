"""Reviews: POST /watchlist/{loan_id}/review, /review-queue, /reviews, and the review fields on
/watchlist and /loans/{loan_id}, on the small serving file from conftest (issue P2).

The file serves 2025-09 and 2025-12 (live), with L10-L12 in tier 1 ... L40-L42 in tier 4 at both, except
L40, off the list at the live release. L11 has defaulted since; L10 has a driver. The queues are cut to 2
loans per tier here (``QUEUE_SIZE``), so a review visibly brings in the next loan.
"""

import sqlite3

import pytest
from conftest import RULE_THEN_MODEL, build_serving
from fastapi.testclient import TestClient

from loansight_api import reviews
from loansight_api.config import get_settings
from loansight_api.main import create_app

ANALYST = {"X-Analyst": "ana@example.com"}


def _loans(con) -> None:
    con.execute("""
        INSERT INTO loan_index
        SELECT DISTINCT loan_id, '2019Q1', DATE '2025-09-01', DATE '2025-12-01', 'active', NULL FROM watchlist
    """)
    con.execute(
        "UPDATE loan_index SET final_outcome = 'defaulted', outcome_month = DATE '2026-02-01' "
        "WHERE loan_id = 'L11'"
    )
    con.execute("UPDATE listed_loans SET dti = 49, top_drivers = [{'feature': 'dti', 'contribution': 0.5}]")
    for table in ("watchlist", "listed_loans"):
        con.execute(f"DELETE FROM {table} WHERE loan_id = 'L40' AND release_month = DATE '2025-12-01'")


@pytest.fixture
def app(env, tmp_path, api_key, monkeypatch):
    monkeypatch.setattr(reviews, "QUEUE_SIZE", 2)
    root = tmp_path / "reviews"
    build_serving(root, ["2025-09", "2025-12"], complete=("2025-09",), extra=_loans)
    env.setenv("LOANSIGHT_SERVING_POINTER", str(root / "serving" / "current.json"))
    get_settings.cache_clear()
    with TestClient(create_app(), headers={"X-API-Key": api_key}) as c:
        yield c


def review(client, loan_id, decision="confirm", release="2025-12", reason=None, headers=ANALYST):
    return client.post(
        f"/watchlist/{loan_id}/review",
        json={"release": release, "decision": decision, "reason": reason},
        headers=headers,
    )


def queue_ids(client, tier=1, release="2025-12") -> list[str]:
    body = client.get(f"/review-queue?release={release}&tier={tier}").json()
    return [i["loan_id"] for i in body["tiers"][0]["items"]]


def test_review_endpoints_need_the_key(client):
    assert client.get("/review-queue").status_code == 401
    assert review(client, "L10").status_code == 401


def test_queue_is_each_tier_first_unreviewed_loans(app):
    body = app.get("/review-queue").json()
    assert (body["release"], body["size"]) == ("2025-12", 2)
    assert [t["tier"] for t in body["tiers"]] == [1, 2, 3, 4]
    first = body["tiers"][0]
    assert (first["order_source"], first["tier_loans"], first["reviewed"]) == (RULE_THEN_MODEL[1], 3, 0)
    assert [(i["loan_id"], i["queue_rank"], i["in_review_queue"]) for i in first["items"]] == [
        ("L10", 1, True),
        ("L11", 2, True),
    ]
    assert "outcome" not in first["items"][0]  # the live release
    past = app.get("/review-queue?release=2025-09&tier=2").json()
    assert [t["tier"] for t in past["tiers"]] == [2]
    assert "outcome" in past["tiers"][0]["items"][0]


def test_queue_release_must_be_served(app):
    assert app.get("/review-queue?release=2025-06").status_code == 404
    assert app.get("/review-queue?release=2025-11").status_code == 422
    assert app.get("/review-queue?tier=5").status_code == 422


def test_a_review_takes_the_loan_out_and_the_next_one_in(app):
    assert review(app, "L12").status_code == 409  # third in its tier: not queued yet
    saved = review(app, "L10", reason="  Drivers fit the payment record  ")
    assert saved.status_code == 201
    body = saved.json()
    assert {k: body[k] for k in ("loan_id", "release", "decision", "reason", "reviewer")} == {
        "loan_id": "L10",
        "release": "2025-12",
        "decision": "confirm",
        "reason": "Drivers fit the payment record",
        "reviewer": "ana@example.com",
    }
    assert body["decided_at"]
    assert queue_ids(app) == ["L11", "L12"]
    tier = app.get("/review-queue?tier=1").json()["tiers"][0]
    assert (tier["reviewed"], tier["confirmed"], tier["dismissed"]) == (1, 1, 0)
    assert review(app, "L12", "dismiss").status_code == 201
    assert queue_ids(app) == ["L11"]  # the tier ran out of loans


def test_a_review_can_be_changed_and_both_are_kept(app, tmp_path):
    review(app, "L10")
    changed = review(app, "L10", "dismiss", reason="   ")
    assert changed.status_code == 201
    assert (changed.json()["decision"], changed.json()["reason"]) == ("dismiss", None)  # blank: no note
    tier = app.get("/review-queue?tier=1").json()["tiers"][0]
    assert (tier["reviewed"], tier["confirmed"], tier["dismissed"]) == (1, 0, 1)
    con = sqlite3.connect(tmp_path / "db" / "loansight.sqlite")
    assert con.execute("SELECT decision FROM reviews WHERE loan_id = 'L10' ORDER BY id").fetchall() == [
        ("confirm",),
        ("dismiss",),
    ]
    con.close()


def test_reviews_are_per_release(app):
    assert review(app, "L10", release="2025-09").status_code == 201
    assert queue_ids(app, release="2025-09") == ["L11", "L12"]
    assert queue_ids(app) == ["L10", "L11"]


def test_review_request_is_checked(app):
    assert review(app, "X1").status_code == 404
    assert review(app, "L10", release="2025-06").status_code == 404
    assert review(app, "L10", release="2025-11").status_code == 422
    assert review(app, "L10", "approve").status_code == 422
    assert review(app, "L10", reason="x" * 1001).status_code == 422
    assert review(app, "L10", headers={}).status_code == 422
    assert review(app, "L10", headers={"X-Analyst": "not an email"}).status_code == 422


def test_watchlist_and_loan_show_the_queue_and_latest_review(app):
    rows = {r["loan_id"]: r["in_review_queue"] for r in app.get("/watchlist?tier=1").json()["items"]}
    assert rows == {"L10": True, "L11": True, "L12": False}
    loan = app.get("/loans/L10").json()
    assert (loan["in_review_queue"], loan["latest_review"]) == (True, None)
    review(app, "L10", "dismiss", reason="Forbearance, not trouble")
    loan = app.get("/loans/L10").json()
    assert loan["in_review_queue"] is False
    assert (loan["latest_review"]["decision"], loan["latest_review"]["release"]) == ("dismiss", "2025-12")
    rows = {r["loan_id"]: r["in_review_queue"] for r in app.get("/watchlist?tier=1").json()["items"]}
    assert rows == {"L10": False, "L11": True, "L12": True}
    # The latest review is the loan's most recent, whichever release it was for.
    assert app.get("/loans/L10?release=2025-09").json()["latest_review"]["release"] == "2025-12"


def reviewed(client, query="") -> dict:
    return client.get(f"/reviews{query}").json()


def test_reviews_are_each_loan_current_decision_newest_first(app):
    review(app, "L10", "dismiss")
    review(app, "L11", "dismiss", headers={"X-Analyst": "bo@example.com"})
    review(app, "L40", release="2025-09")
    review(app, "L10", reason="Late twice since")  # changed: L10 is now confirmed, and newest
    body = reviewed(app)
    assert [(i["loan_id"], i["review"]["release"]) for i in body["items"]] == [
        ("L10", "2025-12"),
        ("L40", "2025-09"),
    ]
    assert (body["total"], body["defaulted"], body["page"], body["page_size"]) == (2, 0, 1, 100)
    l10, l40 = body["items"]
    assert l10["review"]["reason"] == "Late twice since"
    assert l10["at_review"]["top_drivers"] == [{"feature": "dti", "label": "DTI 49%", "contribution": 0.5}]
    assert {k: l40["at_review"][k] for k in ("tier", "rank_in_tier", "order_source", "pd_calibrated")} == {
        "tier": 4,
        "rank_in_tier": 1,
        "order_source": RULE_THEN_MODEL[4],
        "pd_calibrated": 0.2,
    }
    assert l40["live"] == {"release": "2025-12", "on_list": False, "tier": None, "pd_calibrated": None}
    assert l10["live"] == {"release": "2025-12", "on_list": True, "tier": 1, "pd_calibrated": 0.2}
    assert l40["outcome_so_far"] == {"final_outcome": "active", "outcome_month": None}
    dismissed = reviewed(app, "?decision=dismiss")
    assert [i["loan_id"] for i in dismissed["items"]] == ["L11"]
    assert dismissed["defaulted"] == 1
    assert dismissed["items"][0]["outcome_so_far"] == {
        "final_outcome": "defaulted",
        "outcome_month": "2026-02-01",
    }
    assert [i["loan_id"] for i in reviewed(app, "?decision=all")["items"]] == ["L10", "L40", "L11"]


def test_reviews_filters_and_pages(app):
    review(app, "L10")
    review(app, "L11", headers={"X-Analyst": "bo@example.com"})
    review(app, "L40", release="2025-09")
    assert [i["loan_id"] for i in reviewed(app, "?reviewed_release=2025-09")["items"]] == ["L40"]
    assert [i["loan_id"] for i in reviewed(app, "?reviewer=bo@example.com")["items"]] == ["L11"]
    second = reviewed(app, "?page=2")
    assert (second["total"], second["page"], second["items"]) == (3, 2, [])
    for query in ("?decision=approve", "?reviewed_release=2025-11", "?reviewer=bo", "?page=0"):
        assert app.get(f"/reviews{query}").status_code == 422


def test_reviews_csv_has_every_matching_row(app):
    review(app, "L10")
    review(app, "L11")
    r = app.get("/reviews?format=csv")
    assert r.headers["content-type"].startswith("text/csv")
    header, *rows = r.text.splitlines()
    assert header.split(",")[:7] == [
        "loan_id",
        "release",
        "decision",
        "reason",
        "reviewer",
        "decided_at",
        "at_review_tier",
    ]
    assert len(rows) == 2
    assert rows[1].startswith("L10,2025-12,confirm,,ana@example.com,")
    assert "DTI 49%" in rows[1]


def test_queue_for_a_servicer_with_no_loans_keeps_every_tier(app):
    body = app.get("/review-queue?servicer=No%20such%20servicer").json()
    assert [t["tier"] for t in body["tiers"]] == [1, 2, 3, 4]
    assert [(t["tier_loans"], t["items"]) for t in body["tiers"]] == [(0, [])] * 4
    assert body["tiers"][0]["order_source"] == RULE_THEN_MODEL[1]  # the tier's order is the release's
