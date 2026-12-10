"""Point-in-time feature logic: windows, caps, forbearance, and the t-only rule."""

from __future__ import annotations

from datetime import date

import pytest

from loansight_common.features import BehaviorMonth, behavior_features, snapshot_origination
from loansight_common.labels import add_months

T = date(2024, 3, 1)


def series(dlqs: dict[int, int], forb: set[int] = frozenset(), span: int = 40) -> list[BehaviorMonth]:
    """A loan history ending at t. Keys of `dlqs`/`forb` are months before t
    (0 = t itself); every month in `span` gets a row."""
    rows = []
    for back in range(span):
        month = add_months(T, -back)
        rows.append(
            BehaviorMonth(
                month=month,
                months_delinquent=dlqs.get(back, 0),
                borrower_assistance="F" if back in forb else None,
                modified=None,
                loan_age=120 - back,
                current_interest_rate=4.5,
                current_upb=200_000.0 - back,
            )
        )
    return rows


def test_late_windows_count_whole_months_including_t():
    # Late at t, 5 months back (inside 6m) and 11 months back (inside 12m only).
    f = behavior_features(series({0: 1, 5: 2, 11: 1}), T, orig_interest_rate=4.0)
    assert f["months_delinquent_now"] == 1
    assert f["late_months_6m"] == 2  # t and t-5
    assert f["late_months_12m"] == 3
    assert f["ever_late_3y"] is True
    assert f["months_since_last_late"] == 0
    assert f["rate_change"] == pytest.approx(0.5)


def test_windows_exclude_months_outside_their_span():
    # Late only 6 months back and 12 months back: outside 6m and 12m windows.
    f = behavior_features(series({6: 3, 12: 2}), T, orig_interest_rate=4.5)
    assert f["late_months_6m"] == 0
    assert f["late_months_12m"] == 1  # t-6 is inside 12m; t-12 is not
    assert f["months_since_last_late"] == 6
    assert f["rate_change"] == pytest.approx(0.0)


def test_never_late_caps_at_36():
    f = behavior_features(series({}), T, orig_interest_rate=None)
    assert f["ever_late_3y"] is False
    assert f["months_since_last_late"] == 36
    assert f["months_since_forbearance"] == 36
    assert f["rate_change"] is None


def test_late_37_months_ago_is_outside_the_lookback():
    f = behavior_features(series({37: 4}, span=40), T, orig_interest_rate=4.5)
    assert f["ever_late_3y"] is False
    assert f["months_since_last_late"] == 36


def test_forbearance_windows():
    f = behavior_features(series({3: 2}, forb={3, 4}), T, orig_interest_rate=4.5)
    assert f["in_forbearance_now"] is False
    assert f["forbearance_6m"] is True
    assert f["ever_forbearance_3y"] is True
    assert f["months_since_forbearance"] == 3
    f2 = behavior_features(series({}, forb={0}), T, orig_interest_rate=4.5)
    assert f2["in_forbearance_now"] is True
    assert f2["months_since_forbearance"] == 0


def test_point_in_time_later_months_change_nothing():
    """The point-in-time rule: adding months after t must not change features."""
    history = series({2: 1})
    f_before = behavior_features(history, T, orig_interest_rate=4.0)
    later = history + [BehaviorMonth(add_months(T, k), 4, "F", "Y", 125, 9.9, 1.0) for k in (1, 2, 3)]
    assert behavior_features(later, T, orig_interest_rate=4.0) == f_before


def test_requires_a_row_at_t():
    with pytest.raises(ValueError, match="eligibility"):
        behavior_features(series({})[1:], T, orig_interest_rate=4.0)


def test_snapshot_origination_transforms():
    o = snapshot_origination(
        {
            "credit_score_borrower": 720,
            "credit_score_coborrower": 701,
            "num_borrowers": 2,
            "orig_ltv": 80,
            "mi_pct": None,
            "high_balance": "N",
            "property_state": "RI",
        }
    )
    assert o["credit_score"] == 701  # lower of the two
    assert o["has_co_borrower"] is True
    assert o["mi_pct"] == 0  # blank MI means no coverage
    assert o["high_balance"] is False

    solo = snapshot_origination({"credit_score_borrower": 650, "credit_score_coborrower": None})
    assert solo["credit_score"] == 650
    assert solo["has_co_borrower"] is False
