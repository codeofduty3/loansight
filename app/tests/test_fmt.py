import re

from loansight_app import fmt


def test_labels():
    assert fmt.release_label("2026-06") == "June 2026"
    assert fmt.month_label("2026-05-01") == "May 2026"
    assert fmt.month_label(None) == "—"
    assert fmt.pct(0.0412) == "4.1%"
    assert fmt.pct(None) == "—"


def test_order_text():
    assert (
        fmt.order_text(2, "rule")
        == "Ordered by the rule: in forbearance first, then most late months in the last 12"
    )
    assert fmt.order_text(2, "model") == "Ordered by the model: highest probability of default first"
    assert fmt.order_short("model") == "Model order"


def test_driver_text():
    drivers = [
        {"feature": "dti", "label": "DTI 49%", "contribution": 0.4},
        {"feature": "ltv", "contribution": -0.1},
    ]
    assert fmt.driver_text(drivers) == "DTI 49% ↑ · Ltv ↓"
    named = [{"feature": "late_months_12m", "contribution": 0.2}]
    assert fmt.driver_text(named) == "Late months, last 12 ↑"
    assert fmt.driver_text(None) == ""


def test_outcome_text():
    assert fmt.outcome_text({}) == "—"
    assert fmt.outcome_text({"outcome": "prepaid", "outcome_month": "2026-02-01"}) == "Paid off (Feb 2026)"
    assert fmt.outcome_text({"outcome": "active", "outcome_status": "so_far"}) == "Still paying (so far)"


MOVEMENT = {
    "release": "2026-06",
    "previous_release": "2026-03",
    "cells": [
        {"from_status": "tier_2", "to_status": "off_list", "loans": 7},
        {"from_status": "tier_2", "to_status": "tier_1", "loans": 3},
        {"from_status": "tier_2", "to_status": "tier_2", "loans": 10},
        {"from_status": "not_listed", "to_status": "tier_4", "loans": 5},
    ],
}


def test_movement_tooltips_say_what_each_cell_means():
    tip = fmt.movement_tooltip
    assert tip("tier_2", "tier_1", 3, 20, "March 2026", "June 2026") == (
        "3 of the 20 loans in tier 2 at March 2026 moved to tier 1, a worse tier, by June 2026."
    )
    assert tip("tier_2", "tier_4", 0, 20, "March 2026", "June 2026") == (
        "None of the 20 loans in tier 2 at March 2026 moved to tier 4, a better tier, by June 2026."
    )
    assert tip("tier_2", "tier_2", 10, 20, "March 2026", "June 2026").endswith(
        "are still in tier 2 at June 2026."
    )
    assert "recovered" in tip("tier_2", "off_list", 7, 20, "March 2026", "June 2026")
    assert tip("not_listed", "defaulted", 0, 5, "March 2026", "June 2026") == (
        "Not counted: this table follows loans that were on the list at March 2026."
    )
    assert tip("not_listed", "tier_4", 5, 5, "March 2026", "June 2026") == (
        "5 loans that were not on the list at March 2026 joined the list in tier 4 at June 2026."
    )


def test_movement_html():
    html = fmt.movement_html(MOVEMENT)
    assert "Was at March 2026 ↓ · Now at June 2026 →" in html
    assert 'data-tip="7 of the 20 loans in tier 2 at March 2026 are off the list' in html
    assert 'data-tip="20 loans were in tier 2 at March 2026."' in html  # row total
    assert html.count("<tr>") == 6  # header and five rows
    assert ">None<" not in html
    assert " title=" not in html  # no slow browser tooltips
    assert "<style>" in html
    assert 'aria-label="20 loans were in tier 2 at March 2026."' in html


def test_movement_summary():
    cells = [
        ("not_listed", "tier_2", 5),
        ("not_listed", "off_list", 99),  # not on the list at either release: not counted
        ("tier_2", "tier_1", 3),
        ("tier_1", "tier_4", 2),
        ("tier_4", "tier_4", 10),
        ("tier_3", "off_list", 4),
        ("tier_1", "defaulted", 6),
        ("tier_4", "exited", 1),
    ]
    movement = {"cells": [{"from_status": f, "to_status": t, "loans": n} for f, t, n in cells]}
    assert fmt.movement_summary(movement) == {
        "new": 5,
        "worse": 3,
        "better": 2,
        "stayed": 10,
        "off_list": 4,
        "defaulted": 6,
        "exited": 1,
    }


def test_tier_counts_sum_groups():
    summary = {"groups": [{"by_tier": {"1": 2, "3": 1}}, {"by_tier": {"1": 1, "2": 4}}]}
    assert fmt.tier_counts(summary) == {1: 3, 2: 4, 3: 1, 4: 0}


def test_history_frame_statuses():
    frame = fmt.history_frame(
        [
            {"month": "2026-01-01", "months_delinquent": 0},
            {"month": "2026-02-01", "months_delinquent": 1, "in_forbearance": True},
            {"month": "2026-03-01", "months_delinquent": 3},
            {"month": "2026-04-01", "months_delinquent": None},
        ]
    )
    assert list(frame["Status"]) == ["Paid on time", "30 days late", "60+ days late", "Left the book"]
    assert list(frame["Forbearance"]) == ["", "F", "", ""]


def test_loan_url():
    assert fmt.loan_url("000102750560", "2026-06") == "loan?loan_id=000102750560&release=2026-06"
    assert fmt.loan_url("1000-0000-1001", None) == "loan?loan_id=1000-0000-1001"


def test_group_frame_shows_a_dash_for_empty_values():
    groups = [
        {
            "group": "TX",
            "active_loans": 200,
            "on_list": 10,
            "share_on_list": 0.05,
            "by_tier": {"1": 4},
            "new_this_release": 2,
            "share_change_points": 1.25,
            "default_rate": None,
        },
        {
            "group": "FL",
            "active_loans": 100,
            "on_list": 3,
            "share_on_list": 0.03,
            "by_tier": {},
            "new_this_release": 0,
            "share_change_points": None,
            "default_rate": 0.012,
        },
    ]
    live = fmt.group_frame(groups, past=False)
    assert list(live["Change in share (points)"]) == ["+1.2", "—"]
    assert "Default rate" not in live.columns
    past = fmt.group_frame(groups, past=True)
    assert list(past["Default rate"]) == ["—", "1.2%"]
    assert past.loc[0, "Share on the list"] == 0.05  # stays a number, so it sorts


def test_group_columns_help_covers_every_column():
    groups = [{"group": "TX", "share_change_points": None}]
    for past in (False, True):
        help_text = fmt.group_columns_help("State", "March 2026", past)
        assert set(help_text) == set(fmt.group_frame(groups, past).columns)
    assert "since March 2026" in help_text["Change in share (points)"]
    assert help_text["Tier 1"] == "Loans in tier 1: 60+ days late now."


def _loan_item(**extra):
    return {
        "loan_id": "L1",
        "rank": 1,
        "tier": 1,
        "rank_in_tier": 1,
        "reason": "60+ days late",
        "pd_calibrated": None,
        "top_drivers": [],
        "change_since_previous": "moved_up",
        **extra,
    }


def test_loan_columns_help_covers_every_column():
    for past in (False, True):
        columns = fmt.watchlist_frame([_loan_item(outcome=None)], past_release=past).columns
        assert set(columns) <= set(fmt.loan_columns_help("March 2026"))
    assert "since March 2026" in fmt.loan_columns_help("March 2026")["Change since previous"]
    assert "review queue" in fmt.loan_columns_help(None, queue=True)["#"]
    assert "whole list" in fmt.loan_columns_help(None)["#"]


def test_change_labels_follow_the_list_order_not_the_tier():
    frame = fmt.watchlist_frame([_loan_item()], past_release=False)
    assert frame.loc[0, "Change since previous"] == "Moved up the list"


def test_review_columns_help_covers_every_column():
    item = {
        "loan_id": "L1",
        "review": {
            "release": "2026-06",
            "decision": "confirm",
            "decided_at": "2026-12-13T15:00:00+00:00",
            "reviewer": "a@example.com",
        },
        "at_review": {},
    }
    assert set(fmt.reviews_frame([item]).columns) == set(fmt.REVIEW_COLUMNS_HELP)


def test_movement_headers_have_tooltips():
    html = fmt.movement_html({"release": "2026-06", "previous_release": "2026-03", "cells": []})
    headers = re.findall(r"<th[ >][^>]*>|<th>", html)
    assert len(headers) == len(fmt.TO_LABELS) + 2 + len(fmt.FROM_LABELS)
    assert all("data-tip=" in h for h in headers)
    assert "Defaulted between March 2026 and June 2026." in html


def test_review_result():
    review = {"decision": "dismiss", "decided_at": "2026-12-13T15:04:00+00:00", "reason": "Paid off early"}
    assert fmt.review_result(review) == "Dismissed by you at 15:04 UTC. Note: Paid off early"
    assert fmt.review_result({"decision": "confirm"}) == "Confirmed by you."


def test_queue_frame_marks_the_loans_reviewed_on_the_page():
    rows = [_loan_item(loan_id="A", queue_rank=1), _loan_item(loan_id="B", queue_rank=2)]
    frame = fmt.queue_frame(rows, {"A": "confirm"}, "2026-06")
    assert list(frame["Status"]) == ["✓ Confirmed", "Waiting"]
    assert list(frame["#"]) == ["", "2"]
    assert set(frame.columns) <= set(fmt.loan_columns_help(None, queue=True))
    styles = fmt.style_reviewed(frame)._compute().ctx
    assert styles[(0, 0)] == [("color", "#9aa0a6")]
    assert (1, 0) not in styles


def test_odds_change_pct_is_exp_minus_one():
    # The three drivers on the loan-detail page: +335%, +38%, +26% in odds, from log-odds weights
    assert fmt.odds_change_pct(1.4693748544669143) == 335
    assert fmt.odds_change_pct(0.3234223390526044) == 38
    assert fmt.odds_change_pct(0.22811396057422484) == 26
    assert fmt.odds_change_pct(0.0) == 0
    assert fmt.odds_change_pct(-0.5) == -39


def test_driver_chart_rows_show_percent_and_direction():
    drivers = [
        {"feature": "late_months_12m", "label": "6+ payments behind", "contribution": 1.4693748544669143},
        {"feature": "ltv", "contribution": -0.5},
    ]
    rows = fmt.driver_chart_rows(drivers)
    assert list(rows.columns) == ["Driver", "Change in odds", "Bar", "Direction"]
    assert rows.to_dict("records") == [
        {"Driver": "6+ payments behind", "Change in odds": 335, "Bar": 300, "Direction": "raises risk"},
        {"Driver": "Ltv", "Change in odds": -39, "Bar": -39, "Direction": "lowers risk"},
    ]
    assert fmt.driver_chart_rows(None).empty


def test_driver_chart_bar_is_capped_but_label_keeps_the_true_change():
    # contribution 3.34 is about +2,700% in odds: the bar stops at +300, the label keeps the full change
    row = fmt.driver_chart_rows([{"feature": "cures_36m", "contribution": 3.344299}]).iloc[0]
    assert row["Change in odds"] > 2700
    assert row["Bar"] == 300
    assert row["Direction"] == "raises risk"
