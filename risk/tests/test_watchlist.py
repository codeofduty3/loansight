"""The payment-trouble list with each tier in its order, and list movement (docs/model.md 6)."""

from datetime import date

import pandas as pd
import pytest
from gold_rows import NOW, PREV, frame, outcome, schema_problems, score, snap

from loansight_common.schemas import LIST_MOVEMENT, WATCHLIST
from loansight_risk import watchlist as wl

MODEL_2 = {1: "rule", 2: "model", 3: "rule", 4: "rule"}


def now_rows() -> list[dict]:
    return [
        # Tier 1: the rule puts most months behind first.
        snap("T1_two", dq=2),
        snap("T1_four", dq=4),
        # Tier 2: the rule puts forbearance first, then late months in the last 12.
        snap("T2_a", dq=1, late12=1),
        snap("T2_b", dq=1, late12=5),
        snap("T2_forb", dq=1, late12=1, forb=True),
        # Tier 3: forbearance now or in the last 6 months, current now.
        snap("T3_now", forb=True),
        snap("T3_past", forb6=True),
        # Tier 4: current, late in the last 12 months.
        snap("T4", late12=2, since=3),
        # Clean: not on the list.
        snap("CLEAN"),
    ]


@pytest.fixture
def now() -> pd.DataFrame:
    return frame(now_rows())


def by_id(df: pd.DataFrame) -> pd.DataFrame:
    return df.set_index("loan_id")


def test_rule_order_by_tier(now):
    w = wl.build_watchlist(NOW, now, wl.RULE_ORDER)
    assert w.loan_id.tolist() == ["T1_four", "T1_two", "T2_forb", "T2_b", "T2_a", "T3_now", "T3_past", "T4"]
    assert w["rank"].tolist() == list(range(1, 9))
    assert (w.rank_in_tier == w.rule_rank_in_tier).all()
    assert set(w.order_source) == {"rule"}
    assert w.pd_calibrated.isna().all()  # no model scored the release
    r = by_id(w)
    assert r.loc["T3_now", "reason"] == "In forbearance now"
    assert r.loc["T3_past", "reason"] == "In forbearance in the last 6 months"
    assert r.loc["T1_four", "reason"] == "120 days late now"
    assert "CLEAN" not in r.index
    assert schema_problems(WATCHLIST, w) == []


def test_model_orders_its_tier_and_rule_rank_is_kept(now):
    # The model ranks tier 2 the other way round from the rule.
    scores = pd.DataFrame(
        [
            score("T2_a", NOW, 1, 0.40),
            score("T2_b", NOW, 2, 0.30),
            score("T2_forb", NOW, 3, 0.20),
            score("T1_two", NOW, 1, 0.70),
            score("T1_four", NOW, 2, 0.60),
            score("T3_now", NOW, 1, 0.10),
            score("T3_past", NOW, 2, 0.09),
            score("T4", NOW, 1, 0.05),
        ]
    )
    w = wl.build_watchlist(NOW, now, MODEL_2, scores=scores)
    t2 = w[w.tier == 2]
    assert t2.loan_id.tolist() == ["T2_a", "T2_b", "T2_forb"]
    assert t2.rank_in_tier.tolist() == [1, 2, 3]
    assert t2.rule_rank_in_tier.tolist() == [3, 2, 1]
    assert set(t2.order_source) == {"model"}
    # Tier 1 keeps the rule even though the model would swap it; the probability is still shown.
    t1 = by_id(w[w.tier == 1])
    assert t1.loc["T1_four", "rank_in_tier"] == 1
    assert t1.loc["T1_four", "pd_calibrated"] == pytest.approx(0.60)
    assert w["rank"].tolist() == list(range(1, 9))
    assert schema_problems(WATCHLIST, w) == []


def test_model_order_needs_scores(now):
    with pytest.raises(ValueError, match="no loan_scores"):
        wl.build_watchlist(NOW, now, MODEL_2)
    partial = pd.DataFrame([score("T2_a", NOW, 1, 0.4)])
    with pytest.raises(ValueError, match=r"2 loans in model-ordered tiers \[2\]"):
        wl.build_watchlist(NOW, now, MODEL_2, scores=partial)


@pytest.mark.parametrize(
    "bad",
    [{1: "rule", 2: "rule", 3: "rule"}, {1: "rule", 2: "rule", 3: "rule", 4: "best"}],
    ids=["missing-tier", "unknown-source"],
)
def test_order_sources_are_checked(now, bad):
    with pytest.raises(ValueError, match="order_sources"):
        wl.build_watchlist(NOW, now, bad)


def test_change_since_previous_compares_with_the_release_before(now):
    before = frame(
        [
            snap("T3_now", PREV, dq=5, late12=6),  # rank 1 then (most months behind), 6 now
            snap("T4", PREV, dq=3),  # tier 1 then, rank 2; tier 4 now, rank 8
            snap("T1_four", PREV, dq=2),  # rank 3 then, 1 now
            snap("T2_a", PREV, late12=1, since=6),  # tier 4 then, rank 4; 5 now
        ]
    )
    prev = wl.build_watchlist(PREV, before, wl.RULE_ORDER)
    # A list from two releases back, and other loans, must be ignored.
    older = prev.assign(release_month=date(2024, 12, 1), loan_id="T1_two")
    w = by_id(wl.build_watchlist(NOW, now, wl.RULE_ORDER, previous=pd.concat([prev, older])))
    p = by_id(prev)
    for loan in ["T1_four", "T4", "T2_a", "T3_now"]:
        assert w.loc[loan, "previous_rank"] == p.loc[loan, "rank"]
        assert w.loc[loan, "previous_tier"] == p.loc[loan, "tier"]
    assert p.loc["T3_now", "rank"] == 1
    assert w.loc["T3_now", "change_since_previous"] == "moved_down"
    assert p.loc["T1_four", "rank"] == 3
    assert w.loc["T1_four", "change_since_previous"] == "moved_up"
    assert w.loc["T4", "previous_tier"] == 1
    assert w.loc["T4", "change_since_previous"] == "moved_down"
    assert w.loc["T2_a", "previous_tier"] == 4
    assert w.loc["T2_a", "change_since_previous"] == "moved_down"
    assert w.loc["T1_two", "change_since_previous"] == "new"
    assert pd.isna(w.loc["T1_two", "previous_rank"])
    assert pd.isna(w.loc["T1_two", "previous_tier"])
    assert schema_problems(WATCHLIST, w.reset_index()[list(WATCHLIST.names)]) == []


def test_same_rank_is_same():
    rows = [snap("A", dq=2), snap("B", late12=1, since=2)]
    prev = wl.build_watchlist(
        PREV, frame([{**r, "release_month": date(2025, 3, 1)} for r in rows]), wl.RULE_ORDER
    )
    w = wl.build_watchlist(NOW, frame(rows), wl.RULE_ORDER, previous=prev)
    assert w.change_since_previous.tolist() == ["same", "same"]


def test_a_previous_list_without_the_release_before_is_refused(now):
    wrong = wl.build_watchlist(NOW, now, wl.RULE_ORDER)  # June 2025, not March
    with pytest.raises(ValueError, match="previous has no watchlist rows for 2025-03"):
        wl.build_watchlist(NOW, now, wl.RULE_ORDER, previous=wrong)


def test_without_previous_every_loan_is_new(now):
    assert set(wl.build_watchlist(NOW, now, wl.RULE_ORDER).change_since_previous) == {"new"}


def test_only_the_release_asked_for(now):
    other = frame([snap("OTHER", PREV, dq=3)])
    w = wl.build_watchlist(NOW, pd.concat([now, other]), wl.RULE_ORDER)
    assert "OTHER" not in set(w.loan_id)
    with pytest.raises(ValueError, match="no payment-trouble loans in 2025-09"):
        wl.build_watchlist("2025-09", now, wl.RULE_ORDER)


# ------------------------------------------------------------------------------------ movement


def movement_gold():
    prev = [
        snap("STAY_1_TO_2", PREV, dq=2, upb=10.0),
        snap("CURED", PREV, late12=1, since=4, upb=20.0),  # tier 4, current and clean now
        snap("DEFAULTED", PREV, dq=1, upb=30.0),  # gone from the book by default
        snap("PREPAID", PREV, forb=True, upb=40.0),  # tier 3 (forbearance), prepaid
        snap("NEW", PREV, upb=50.0),  # clean then, late now
        snap("CLEAN", PREV, upb=60.0),
    ]
    now = [
        snap("STAY_1_TO_2", NOW, dq=1, upb=9.0),
        snap("CURED", NOW, late12=0, upb=19.0),
        snap("NEW", NOW, late12=1, since=1, upb=49.0),
        snap("BRAND_NEW", NOW, dq=1, upb=70.0),  # acquired after the previous release
        snap("CLEAN", NOW, upb=59.0),
    ]
    outs = [
        outcome("STAY_1_TO_2", PREV, status="so_far"),
        outcome("CURED", PREV, status="so_far"),
        outcome("DEFAULTED", PREV, default_month=date(2025, 5, 1), status="so_far"),
        outcome("PREPAID", PREV, outcome="prepaid", status="so_far"),
        outcome("NEW", PREV, status="so_far"),
        outcome("CLEAN", PREV, status="so_far"),
    ]
    return frame(prev + now), pd.DataFrame(outs)


def test_list_movement_statuses():
    snaps, outs = movement_gold()
    m = wl.build_list_movement(NOW, snaps, outs)
    cells = {(r.from_status, r.to_status): (r.loans, r.upb) for r in m.itertuples()}
    assert cells == {
        ("tier_1", "tier_2"): (1, 10.0),
        ("tier_4", "off_list"): (1, 20.0),
        ("tier_2", "defaulted"): (1, 30.0),
        ("tier_3", "exited"): (1, 40.0),
        ("not_listed", "tier_4"): (1, 50.0),
        ("not_listed", "tier_2"): (1, 0.0),  # no snapshot at the previous release
    }
    assert (m.release_month == pd.Timestamp("2025-06-01")).all()
    assert schema_problems(LIST_MOVEMENT, m) == []


def test_list_movement_splits_by_servicer():
    snaps, outs = movement_gold()
    snaps.loc[snaps.loan_id == "STAY_1_TO_2", "servicer"] = "Other"  # the same at both releases
    snaps.loc[snaps.loan_id == "DEFAULTED", "servicer"] = "Other"  # gone by now: its previous servicer
    m = wl.build_list_movement(NOW, snaps, outs)
    by = {(r.from_status, r.to_status, r.servicer): r.loans for r in m.itertuples()}
    assert by[("tier_1", "tier_2", "Other")] == 1
    assert by[("tier_2", "defaulted", "Other")] == 1
    assert by[("tier_4", "off_list", "Big Bank, N.A.")] == 1
    assert schema_problems(LIST_MOVEMENT, m) == []


def test_balances_fill_a_loan_with_no_previous_snapshot():
    snaps, outs = movement_gold()
    balances = pd.DataFrame(
        {
            "loan_id": ["BRAND_NEW", "BRAND_NEW", "STAY_1_TO_2"],
            "month": [date(2025, 3, 1), date(2025, 2, 1), date(2025, 3, 1)],
            "current_upb": [65.0, 66.0, 999.0],
        }
    )
    m = wl.build_list_movement(NOW, snaps, outs, balances=balances)
    cells = {(r.from_status, r.to_status): r.upb for r in m.itertuples()}
    assert cells[("not_listed", "tier_2")] == 65.0  # the month of the previous release
    assert cells[("tier_1", "tier_2")] == 10.0  # the snapshot comes first


def test_a_default_after_the_release_is_not_counted_yet():
    snaps, outs = movement_gold()
    outs.loc[outs.loan_id == "DEFAULTED", "default_month"] = date(2025, 8, 1)
    m = wl.build_list_movement(NOW, snaps, outs)
    assert ("tier_2", "exited") in set(zip(m.from_status, m.to_status, strict=True))


def test_list_movement_needs_both_releases():
    snaps, outs = movement_gold()
    with pytest.raises(ValueError, match=r"needs snapshots of \['2025-03'\]"):
        wl.build_list_movement(NOW, snaps[snaps.release_month == date(2025, 6, 1)], outs)


def test_inputs_may_be_views_with_the_internal_names(now):
    # The pipeline passed DuckDB views named _wl_snapshots and _wl_scores; build_watchlist
    # wraps each input in a view of that same name, which then selected from itself
    # ("infinite recursion detected", risk_backfill on Dec 15 2026).
    import duckdb

    con = duckdb.connect()
    prev = wl.build_watchlist(PREV, frame([snap("T1_four", PREV, dq=2)]), wl.RULE_ORDER)
    con.register("_now_df", now)
    con.register("_prev_df", prev)
    con.execute("CREATE TEMP VIEW _wl_snapshots AS SELECT * FROM _now_df")
    con.execute("CREATE TEMP VIEW _wl_previous AS SELECT * FROM _prev_df")
    w = wl.build_watchlist(NOW, "_wl_snapshots", wl.RULE_ORDER, previous="_wl_previous", con=con)
    expected = wl.build_watchlist(NOW, now, wl.RULE_ORDER, previous=prev)
    pd.testing.assert_frame_equal(w, expected)


def test_list_movement_inputs_may_be_views_with_the_internal_names():
    import duckdb

    snaps, outs = movement_gold()
    con = duckdb.connect()
    con.register("_s_df", snaps)
    con.register("_o_df", outs)
    con.execute("CREATE TEMP VIEW _lm_snapshots AS SELECT * FROM _s_df")
    con.execute("CREATE TEMP VIEW _lm_outcomes AS SELECT * FROM _o_df")
    m = wl.build_list_movement(NOW, "_lm_snapshots", "_lm_outcomes", con=con)
    pd.testing.assert_frame_equal(m, wl.build_list_movement(NOW, snaps, outs))
