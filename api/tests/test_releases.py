"""/releases and /model/registry on the small serving file from conftest."""

from conftest import build_serving, registry_row

from loansight_api.releases import REGISTRY, REGISTRY_COLUMNS, model_release

RULE_THEN_MODEL = {"1": "rule", "2": "model", "3": "model", "4": "model"}


def test_both_need_the_key(client):
    for path in ("/releases", "/model/registry"):
        assert client.get(path).status_code == 401


def test_releases_newest_first_with_tier_order_counts_and_outcomes(client, api_key):
    body = client.get("/releases", headers={"X-API-Key": api_key}).json()
    assert body == [
        {
            "release": "2025-12",
            "is_live": True,
            "outcome_status": "unknown",
            "outcome_window_end": "2026-12",
            "model_version": "2025-06_r1",
            "champion_decision": "kept_current",
            "tier_order": RULE_THEN_MODEL,
            "active_loans": 1000,
            "trouble_loans": 12,
        },
        {
            "release": "2025-06",
            "is_live": False,
            "outcome_status": "complete",
            "outcome_window_end": "2026-06",
            "model_version": "2025-06_r1",
            "champion_decision": "promoted",
            "tier_order": RULE_THEN_MODEL,
            "active_loans": 1000,
            "trouble_loans": 12,
        },
    ]


def test_model_in_use_follows_promotions(client, api_key, serving_root):
    registry = [
        registry_row("2025-03_r1", "2025-04-01T06:00:00Z", current_defaults=None),
        registry_row("2025-06_r1", "2025-07-01T06:00:00Z", promoted=False, decision="kept_current"),
        registry_row("2025-09_r1", "2025-10-01T06:00:00Z"),
        registry_row("2026-03_r1", "2026-04-01T06:00:00Z", promoted=False, decision="kept_current"),
    ]
    # A new live release (a different file from the one the client has open).
    build_serving(
        serving_root,
        ["2025-03", "2025-06", "2025-09", "2026-03"],
        registry=registry,
        model_version="2025-09_r1",
        order={1: "rule", 2: "rule", 3: "rule", 4: "rule"},
    )
    assert client.app.state.serving.refresh() is True
    body = client.get("/releases", headers={"X-API-Key": api_key}).json()
    got = [(r["release"], r["model_version"], r["champion_decision"], r["outcome_status"]) for r in body]
    assert got == [
        ("2026-03", "2025-09_r1", "kept_current", "unknown"),
        ("2025-09", "2025-09_r1", "promoted", "so_far"),
        ("2025-06", "2025-03_r1", "kept_current", "so_far"),
        ("2025-03", "2025-03_r1", "promoted", "so_far"),
    ]
    assert {tuple(r["tier_order"].values()) for r in body} == {("rule",) * 4}


def test_a_release_no_model_scored_has_null_model_and_decision(client, api_key, serving_root):
    build_serving(
        serving_root,
        ["2025-06", "2026-03"],
        registry=[],
        model_version="2025-06_r1",
        order={1: "rule", 2: "rule", 3: "rule", 4: "rule"},
        unscored=("2025-06", "2026-03"),
    )
    assert client.app.state.serving.refresh() is True
    body = client.get("/releases", headers={"X-API-Key": api_key}).json()
    for r in body:
        # Null, not left out: the spec says null when no model scored the release.
        assert r["model_version"] is None
        assert r["champion_decision"] is None
        assert r["tier_order"] == {"1": "rule", "2": "rule", "3": "rule", "4": "rule"}


def test_registry_newest_first_in_the_spec_shape(client, api_key):
    body = client.get("/model/registry", headers={"X-API-Key": api_key}).json()
    assert [r["model_version"] for r in body] == ["2025-12_r1", "2025-06_r1"]
    first, second = body
    assert first["trained_at"] == "2026-01-02T06:00:00Z"
    assert first["train_releases"] == ["2022-03", "2022-06", "2022-09", "2022-12"]
    assert first["holdout_release"] == "2024-03"
    assert (first["promoted"], first["decision"]) == (False, "kept_current")
    assert (first["holdout_top_defaults_model"], first["holdout_top_defaults_current"]) == (300, 290)
    assert (first["order_defaults_model"], first["order_defaults_rule"]) == ([18, 9, 6, 5], [19, 7, 4, 3])
    # Null when no model was in use yet: kept in the response, not dropped.
    assert "holdout_top_defaults_current" in second
    assert second["holdout_top_defaults_current"] is None
    assert set(first) == set(REGISTRY_COLUMNS)


def test_registry_columns_come_from_the_schema():
    assert set(REGISTRY_COLUMNS) <= set(REGISTRY.names)


def test_model_release():
    assert model_release("2026-06_r1") == "2026-06"
    assert model_release("2026-06_r12") == "2026-06"
    assert model_release("2026-05_r1") is None
    assert model_release("baseline") is None
