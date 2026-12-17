import pytest

from loansight_app import reports


def test_outcome_window():
    live = "2026-06"
    assert reports.outcome_window({"release": "2026-06", "outcome_status": "unknown"}, live) == "Not started"
    assert (
        reports.outcome_window({"release": "2025-12", "outcome_status": "so_far"}, live) == "6 of 12 months"
    )
    assert (
        reports.outcome_window({"release": "2025-06", "outcome_status": "complete"}, live)
        == "12 of 12 months"
    )


def test_latest_complete():
    releases = [
        {"release": "2026-06", "outcome_status": "unknown"},
        {"release": "2025-06", "outcome_status": "complete"},
        {"release": "2025-03", "outcome_status": "complete"},
    ]
    assert reports.latest_complete(releases) == "2025-06"
    assert reports.latest_complete(releases[:1]) is None


def test_fairness_totals_rebuild_precision_and_recall_from_counts():
    rows = [
        # 20 of 100 flagged defaulted; the group had 40 defaults
        {"active_loans": 1000, "flagged_loans": 100, "precision": 0.2, "actual_rate": 0.04},
        # 30 of 100 flagged defaulted; the group had 60 defaults
        {"active_loans": 1000, "flagged_loans": 100, "precision": 0.3, "actual_rate": 0.06},
    ]
    total = reports.fairness_totals(rows)
    assert total["flag_rate"] == 0.1
    assert total["precision"] == 0.25
    assert total["recall"] == 0.5
    rows[0]["precision"] = None
    assert reports.fairness_totals(rows)["recall"] is None


def test_fairness_frame_and_help_cover_every_column():
    rows = [
        {
            "scope": "list",
            "group_type": "state",
            "group_value": "TX",
            "active_loans": 10,
            "flagged_loans": 2,
            "flag_rate": 0.2,
        },
        {
            "scope": "queue",
            "group_type": "state",
            "group_value": "TX",
            "active_loans": 10,
            "flagged_loans": 1,
            "flag_rate": 0.1,
        },
    ]
    frame = reports.fairness_frame(rows, "state", "list")
    assert list(frame["State"]) == ["TX", "All loans"]
    assert set(frame.columns) == set(reports.fairness_help("list"))


def test_help_covers_the_other_tables():
    releases = [{"release": "2026-06", "is_live": True, "outcome_status": "unknown"}]
    assert set(reports.releases_frame(releases, "2026-06").columns) == set(reports.RELEASES_HELP)
    assert set(reports.registry_frame([{"model_version": "m", "decision": "promoted"}]).columns) == set(
        reports.REGISTRY_HELP
    )
    assert set(reports.portfolio_frame([{"group": "2022"}], "Acquisition year").columns) == set(
        reports.portfolio_help("Acquisition year")
    )


def test_answer_badges():
    reply = {
        "route": "analyst",
        "status": "answered",
        "grounded": True,
        "columns": ["a"],
        "row_count": 200,
        "truncated": True,
        "needs_review": True,
    }
    assert reports.answer_badges(reply) == [
        "Portfolio Analyst",
        "Grounding check passed",
        "Low confidence: check before using",
        "200 rows (first 200)",
    ]
    assert reports.answer_badges({"route": "guardrail", "status": "refused"}) == [
        "Refused by input guardrail",
        "Refused",
    ]


def test_release_span():
    assert (
        reports.release_span(["2024-06", "2024-03", "2024-09"]) == "March 2024 – September 2024 (3 releases)"
    )
    assert reports.release_span(["2024-03"]) == "March 2024"
    assert reports.release_span([]) == "—"


def test_add_months():
    assert reports.add_months("2025-06", 12) == "2026-06"
    assert reports.add_months("2025-12", 1) == "2026-01"


def test_weighted_rate():
    groups = [
        {"default_rate": 0.10, "active_loans": 100},
        {"default_rate": 0.0, "active_loans": 300},
        {"default_rate": None, "active_loans": 50},
    ]
    assert reports.weighted_rate(groups) == pytest.approx(0.025)
    assert reports.weighted_rate([]) is None


def test_axis_top():
    assert reports.axis_top([0.02, 0.03, None]) == pytest.approx(0.06)
    assert reports.axis_top([0.7]) == 1.0
    assert reports.axis_top([None]) == 1.0


def test_defaulted_title():
    title = reports.defaulted_title("2025-06")
    assert title == "Share of loans active in June 2025 that defaulted by June 2026"
    assert reports.defaulted_title(None) == "12-month default rate"


def _verdict(model, population="outside_sample", *, confirmed=True, defaults_model=100, low=5.0):
    return {
        "population": population,
        "model_name": model,
        "confirmed": confirmed,
        "releases": 2,
        "first_release": "2022-03",
        "last_release": "2022-06",
        "queue_size": 50,
        "defaults_chosen": 60,
        "defaults_rule": 50,
        "defaults_model": defaults_model,
        "difference": 10,
        "interval_low": low,
        "interval_high": 15.0,
    }


def test_rule0_verdict_is_the_confirmation_of_the_kept_spec():
    assert reports.rule0_verdict(None) is None
    assert reports.rule0_verdict({"verdicts": []}) is None
    assert reports.rule0_verdict({"verdicts": [_verdict("A", "sample")]}) is None  # the dry run only
    body = {
        "verdicts": [
            _verdict("A", defaults_model=90),
            _verdict("B", defaults_model=95),
            _verdict("C", "sample"),
        ]
    }
    assert reports.rule0_verdict(body)["model_name"] == "B"


def test_rule0_text_says_when_the_design_is_not_confirmed():
    v = _verdict("A", confirmed=False, low=-3.0)
    text = reports.rule0_text(v, {"verdicts": [v]})
    assert "(95% interval -3 to +15)" in text
    assert text.endswith("so every tier uses the rule order.")


def test_answer_footer_names_the_release_and_serving_file():
    reply = {"release": "2026-06", "data_version": "a1b2c3d4e5f6789012ab"}
    assert reports.answer_footer(reply) == "Data: June 2026 release · serving file a1b2c3d4e5f6"
    assert reports.answer_footer({"release": "2026-05"}) == "Data: May 2026 release"
