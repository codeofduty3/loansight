"""/model/queue-results on the small serving file from conftest, with 60-loan tiers where the three
orders pick different first 50s. Each test serves a new live release (2026-06), so the API opens a new
file rather than one it already has open."""

from datetime import date

import pytest
from conftest import build_serving, insert

from loansight_api.queue_results import QUEUE_SIZE

COMPLETE = "2025-06"
N = 60  # loans in each rebuilt tier: more than QUEUE_SIZE, so each order leaves 10 out


def rebuild_tiers(month: date, *, scored: bool = True):
    """Replace tiers 1 and 2 at ``month`` with 60 loans each, every one with a complete outcome.

    Tier 1 is ordered by the rule (rank_in_tier = rule_rank_in_tier = i); the model ranks it the other
    way (pd rises with i). Its defaults are loans 51-60: outside the rule's first 50, all in the model's.
    Tier 2 is ordered by the model (pd falls with i, so rank_in_tier = model rank = i); the rule ranks
    it the other way. Its defaults are loans 1-8: in the model's first 50, outside the rule's.
    """

    def extra(con):
        con.execute("DELETE FROM watchlist WHERE release_month = ? AND tier IN (1, 2)", [month])
        con.execute("DELETE FROM listed_loans WHERE release_month = ? AND tier IN (1, 2)", [month])
        con.execute("UPDATE listed_loans SET default_next_12m = false WHERE release_month = ?", [month])
        for tier, source, pd, rule_rank, defaulted in (
            (1, "rule", lambda i: i / 100, lambda i: i, lambda i: i > QUEUE_SIZE),
            (2, "model", lambda i: 1 - i / 100, lambda i: N + 1 - i, lambda i: i <= 8),
        ):
            for i in range(1, N + 1):
                loan = {
                    "loan_id": f"Q{tier}{i:03d}",
                    "release_month": month,
                    "tier": tier,
                    "pd_calibrated": pd(i) if scored else None,
                }
                insert(
                    con,
                    "watchlist",
                    **loan,
                    rank=i,
                    rank_in_tier=i,
                    order_source=source,
                    rule_rank_in_tier=rule_rank(i),
                )
                insert(
                    con,
                    "listed_loans",
                    **loan,
                    payment_trouble=True,
                    default_next_12m=defaulted(i),
                    outcome_status="complete",
                )

    return extra


@pytest.fixture
def results(client, api_key, serving_root):
    def get(served=("2025-06", "2026-06"), complete=(COMPLETE,), scored=True, rebuild=True):
        extra = rebuild_tiers(date(2025, 6, 1), scored=scored) if rebuild else None
        unscored = () if scored else (COMPLETE,)
        build_serving(serving_root, list(served), complete=complete, unscored=unscored, extra=extra)
        assert client.app.state.serving.refresh() is True
        return client.get("/model/queue-results", headers={"X-API-Key": api_key}).json()

    return get


def test_needs_the_key(client):
    assert client.get("/model/queue-results").status_code == 401


def test_each_order_counted_in_every_tier(results):
    body = results(served=("2025-06", "2025-12", "2026-06"))
    assert body["queue_size"] == QUEUE_SIZE == 50
    # 2025-12 is still in its outcome window and 2026-06 is live: only 2025-06 is complete.
    assert [r["release"] for r in body["releases"]] == [COMPLETE]
    release = body["releases"][0]
    assert release["model_version"] == "2025-06_r1"
    assert release["tiers"] == [
        {
            "tier": 1,
            "order_source": "rule",
            "trouble_loans": 60,
            "defaults": 10,
            "defaults_chosen": 0,
            "defaults_rule": 0,
            "defaults_model": 10,
        },
        {
            "tier": 2,
            "order_source": "model",
            "trouble_loans": 60,
            "defaults": 8,
            "defaults_chosen": 8,
            "defaults_rule": 0,
            "defaults_model": 8,
        },
        *(
            {
                "tier": t,
                "order_source": "model",
                "trouble_loans": 3,
                "defaults": 0,
                "defaults_chosen": 0,
                "defaults_rule": 0,
                "defaults_model": 0,
            }
            for t in (3, 4)
        ),
    ]


def test_model_order_breaks_ties_by_loan_id(client, api_key, serving_root):
    """Every pd equal: the model's first 50 are the 50 lowest loan_ids, loans 1-50."""

    def extra(con):
        rebuild_tiers(date(2025, 6, 1))(con)
        con.execute("UPDATE watchlist SET pd_calibrated = 0.3 WHERE tier = 1")

    build_serving(serving_root, ["2025-06", "2026-06"], complete=(COMPLETE,), extra=extra)
    assert client.app.state.serving.refresh() is True
    body = client.get("/model/queue-results", headers={"X-API-Key": api_key}).json()
    assert body["releases"][0]["tiers"][0]["defaults_model"] == 0


def test_no_model_count_when_no_model_scored_the_release(results):
    tiers = results(scored=False)["releases"][0]["tiers"]
    assert [t["defaults_model"] for t in tiers] == [None, None, None, None]
    assert [t["defaults_chosen"] for t in tiers] == [0, 8, 0, 0]


def test_a_release_with_any_open_outcome_is_left_out(client, api_key, serving_root):
    def extra(con):
        rebuild_tiers(date(2025, 6, 1))(con)
        con.execute("UPDATE listed_loans SET outcome_status = 'so_far' WHERE loan_id = 'Q2001'")

    build_serving(serving_root, ["2025-06", "2026-06"], complete=(COMPLETE,), extra=extra)
    assert client.app.state.serving.refresh() is True
    assert client.get("/model/queue-results", headers={"X-API-Key": api_key}).json()["releases"] == []


def test_empty_when_no_release_is_complete(results):
    assert results(complete=(), rebuild=False)["releases"] == []
