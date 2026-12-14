"""Reviews: POST /watchlist/{loan_id}/review, /review-queue, and the review fields on /watchlist and
/loans/{loan_id}, on the small serving file from conftest (issue P2).

The file serves 2025-09 and 2025-12 (live), with L10-L12 in tier 1 ... L40-L42 in tier 4 at both. The
queues are cut to 2 loans per tier here (``QUEUE_SIZE``), so a review visibly brings in the next loan.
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
