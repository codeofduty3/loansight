"""The API on the real serving fixture (tests/fixtures/), the file the other components build against.

The .duckdb is real Fannie Mae loans, kept in the DVC remote: `make fixture-pull`. Without it these
tests skip, unless LOANSIGHT_REQUIRE_FIXTURE is set (CI sets it when it can pull the file).
"""

import math
import os
import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from loansight_api.config import get_settings
from loansight_api.main import create_app
from loansight_common.schemas import ServingPointer

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
POINTER_FILE = FIXTURES / "serving" / "current.json"
SPEC = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.yaml"
POINTER = ServingPointer.model_validate_json(POINTER_FILE.read_text())

if not (FIXTURES / POINTER.path).exists():
    message = f"{POINTER.path} not pulled: run `make fixture-pull` (needs AWS access to the DVC remote)"
    if os.environ.get("LOANSIGHT_REQUIRE_FIXTURE"):
        raise RuntimeError(message)
    pytest.skip(message, allow_module_level=True)


@pytest.fixture
def fixture_client(env):
    env.setenv("LOANSIGHT_SERVING_POINTER", str(POINTER_FILE))
    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        yield c


def test_fixture_loads_as_the_live_release(fixture_client):
    body = fixture_client.get("/health").json()
    assert (body["status"], body["live_release"]) == ("ok", POINTER.live_release)


def test_fixture_releases(fixture_client, api_key):
    body = fixture_client.get("/releases", headers={"X-API-Key": api_key}).json()
    assert [r["release"] for r in body] == list(reversed(POINTER.served_releases))
    live, *past = body
    assert (live["is_live"], live["outcome_status"], live["model_version"]) == (
        True,
        "unknown",
        POINTER.model_version,
    )
    assert all(not r["is_live"] and r["outcome_status"] in ("so_far", "complete") for r in past)
    assert any(r["outcome_status"] == "complete" for r in past)
    for r in body:
        assert r["active_loans"] > r["trouble_loans"] > 0
        assert r["model_version"]
        assert set(r["tier_order"]) == {"1", "2", "3", "4"}
        assert set(r["tier_order"].values()) <= {"rule", "model"}


def test_fixture_registry(fixture_client, api_key):
    body = fixture_client.get("/model/registry", headers={"X-API-Key": api_key}).json()
    assert body
    assert [r["trained_at"] for r in body] == sorted((r["trained_at"] for r in body), reverse=True)
    assert POINTER.model_version in {r["model_version"] for r in body}
    for r in body:
        assert len(r["order_defaults_model"]) == len(r["order_defaults_rule"]) == 4


def test_fixture_design_check_is_r4s_confirmation(fixture_client, api_key):
    """The fixture carries R4's real rule-0 rows (tests/fixtures/README.md)."""
    body = fixture_client.get("/model/design-check", headers={"X-API-Key": api_key}).json()
    assert len(body["rows"]) == 112
    l43 = next(v for v in body["verdicts"] if (v["population"], v["model_name"]) == ("outside_sample", "L43"))
    assert (l43["confirmed"], l43["difference"]) == (True, 340)
    assert (round(l43["interval_low"]), round(l43["interval_high"])) == (285, 396)


def test_fixture_queue_results(fixture_client, api_key):
    """Every release with complete outcomes (2025-06 only in the fixture), tiers 1-4; in a tier the model
    ordered, the model's first 50 are the tier's first 50."""
    h = {"X-API-Key": api_key}
    complete = [
        r for r in fixture_client.get("/releases", headers=h).json() if r["outcome_status"] == "complete"
    ]
    body = fixture_client.get("/model/queue-results", headers=h).json()
    assert [r["release"] for r in body["releases"]] == [r["release"] for r in complete] == ["2025-06"]
    tiers = body["releases"][0]["tiers"]
    assert [t["tier"] for t in tiers] == [1, 2, 3, 4]
    assert sum(t["trouble_loans"] for t in tiers) == complete[0]["trouble_loans"]
    assert {str(t["tier"]): t["order_source"] for t in tiers} == complete[0]["tier_order"]
    for t in tiers:
        assert max(t["defaults_chosen"], t["defaults_rule"], t["defaults_model"]) <= t["defaults"]
        if t["order_source"] == "model":
            assert t["defaults_model"] == t["defaults_chosen"]
        else:
            assert t["defaults_rule"] == t["defaults_chosen"]


def test_fixture_lists(fixture_client, api_key):
    """The list endpoints on real loans: every loan on one list page set, the summaries add up to it."""
    h = {"X-API-Key": api_key}
    live = fixture_client.get("/releases", headers=h).json()[0]
    page = fixture_client.get("/watchlist", headers=h).json()
    assert page["total"] == live["trouble_loans"]
    assert [r["rank"] for r in page["items"]] == list(range(1, 101))
    for group_by in ("state", "acq_year", "channel", "purpose", "msa"):
        groups = fixture_client.get(f"/watchlist/summary?group_by={group_by}", headers=h).json()["groups"]
        assert sum(g["on_list"] for g in groups) == page["total"]
    cells = fixture_client.get("/watchlist/movement", headers=h).json()["cells"]
    assert sum(c["loans"] for c in cells if c["to_status"].startswith("tier_")) == page["total"]


def test_fixture_loan_detail(fixture_client, api_key):
    """A listed loan on real data: its detail matches its list row, with 36 months of history."""
    h = {"X-API-Key": api_key}
    row = fixture_client.get("/watchlist", headers=h).json()["items"][0]
    body = fixture_client.get(f"/loans/{row['loan_id']}", headers=h).json()
    assert (body["status"], body["on_list"], body["flag"]["tier"]) == ("active", True, row["tier"])
    assert len(body["payment_history"]) == 36
    assert [p["release"] for p in body["release_history"]] == POINTER.served_releases


def test_fixture_reports(fixture_client, api_key):
    """Portfolio and fairness on real loans: every grouping adds up to the release's counts, and the
    two HMDA groupings each cover the list and the queues in three bands."""
    h = {"X-API-Key": api_key}
    for r in fixture_client.get("/releases", headers=h).json():
        for group_by in ("acq_year", "state", "msa", "servicer"):
            body = fixture_client.get(
                f"/portfolio/summary?release={r['release']}&group_by={group_by}", headers=h
            ).json()
            totals = body["totals"]
            counts = (totals["active_loans"], totals["trouble_loans"])
            assert counts == (r["active_loans"], r["trouble_loans"])
            assert totals["outcome_status"] == r["outcome_status"]
            assert sum(g["trouble_loans"] for g in body["groups"]) == r["trouble_loans"]
        for group_type in ("hmda_minority", "hmda_age62"):
            path = f"/fairness?release={r['release']}&group_type={group_type}"
            body = fixture_client.get(path, headers=h).json()
            assert body["hmda_year"]
            assert [(row["scope"], row["group_value"]) for row in body["rows"]] == [
                (scope, side)
                for scope in ("list", "queue")
                for side in ("above_median", "at_or_below_median")
            ]


def test_fixture_review_queue(fixture_client, api_key):
    """The queues on real loans, before any review: each tier's first 50 by rank_in_tier, and the same
    loans marked on the list."""
    h = {"X-API-Key": api_key}
    body = fixture_client.get("/review-queue", headers=h).json()
    live = fixture_client.get("/releases", headers=h).json()[0]
    assert sum(t["tier_loans"] for t in body["tiers"]) == live["trouble_loans"]
    for t in body["tiers"]:
        assert len(t["items"]) == min(50, t["tier_loans"])
        assert [i["rank_in_tier"] for i in t["items"]] == list(range(1, len(t["items"]) + 1))
    page = fixture_client.get("/watchlist?tier=1", headers=h).json()
    assert sum(r["in_review_queue"] for r in page["items"]) == len(body["tiers"][0]["items"])


def test_fixture_reviews(fixture_client, api_key):
    """Two reviews on real loans: /reviews shows each at its review release and at the live release."""
    h = {"X-API-Key": api_key}
    queue = fixture_client.get("/review-queue?tier=1", headers=h).json()
    first, second = queue["tiers"][0]["items"][:2]
    for item in (first, second):
        body = {"release": queue["release"], "decision": "confirm"}
        r = fixture_client.post(
            f"/watchlist/{item['loan_id']}/review", json=body, headers={**h, "X-Analyst": "a@example.com"}
        )
        assert r.status_code == 201
    items = fixture_client.get("/reviews", headers=h).json()["items"]
    assert [i["loan_id"] for i in items] == [second["loan_id"], first["loan_id"]]
    assert items[0]["at_review"]["rank_in_tier"] == second["rank_in_tier"]
    assert items[0]["live"] == {
        "release": queue["release"],
        "on_list": True,
        "tier": 1,
        "pd_calibrated": second["pd_calibrated"],
    }


P95_CALLS = 20
P95_TARGET_S = 1.0  # issue P2's done-when; proposal 9.1


def read_requests(client, headers) -> list[tuple[str, str]]:
    """(spec path, request) for every read endpoint, on a listed loan and after one review."""
    loan = client.get("/watchlist", headers=headers).json()["items"][0]
    release = client.get("/health").json()["live_release"]
    body = {"release": release, "decision": "confirm"}
    review = {**headers, "X-Analyst": "a@example.com"}
    assert client.post(f"/watchlist/{loan['loan_id']}/review", json=body, headers=review).status_code == 201
    return [
        ("/health", "/health"),
        ("/releases", "/releases"),
        ("/model/registry", "/model/registry"),
        ("/model/design-check", "/model/design-check"),
        ("/model/queue-results", "/model/queue-results"),
        ("/loans/{loan_id}", f"/loans/{loan['loan_id']}"),
        ("/watchlist", "/watchlist"),
        ("/watchlist", "/watchlist?format=csv"),
        ("/watchlist/summary", "/watchlist/summary?group_by=state"),
        ("/watchlist/movement", "/watchlist/movement"),
        ("/review-queue", "/review-queue"),
        ("/reviews", "/reviews?decision=all"),
        ("/reviews", "/reviews?decision=all&format=csv"),
        ("/portfolio/summary", "/portfolio/summary?group_by=state"),
        ("/fairness", "/fairness?group_type=state"),
        ("/fairness/metros", "/fairness/metros"),
    ]


def test_fixture_read_endpoints_p95_under_a_second(fixture_client, api_key):
    """Every read endpoint in the spec, 20 calls each on the fixture, one at a time: p95 (nearest rank,
    the 19th slowest of 20) under 1 second. A loan not on the list reads S3, so it is not in this test."""
    h = {"X-API-Key": api_key}
    requests = read_requests(fixture_client, h)
    spec = yaml.safe_load(SPEC.read_text())["paths"]
    assert {p for p, ops in spec.items() if "get" in ops} == {p for p, _ in requests}
    slow = {}
    for _, path in requests:
        times = []
        for _ in range(P95_CALLS):
            start = time.perf_counter()
            assert fixture_client.get(path, headers=h).status_code == 200, path
            times.append(time.perf_counter() - start)
        p95 = sorted(times)[math.ceil(0.95 * P95_CALLS) - 1]
        if p95 >= P95_TARGET_S:
            slow[path] = round(p95, 3)
    assert not slow, f"p95 of {P95_CALLS} calls at or over {P95_TARGET_S} s: {slow}"
