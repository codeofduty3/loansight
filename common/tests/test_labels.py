"""Edge cases for the default label (issue #16): forbearance, prepayment, cured loans."""

from __future__ import annotations

from datetime import date

from loansight_common.labels import (
    MonthRow,
    add_months,
    is_default_month,
    is_eligible,
    months_between,
    outcome_for_loan,
)


def row(month: date, dlq: int | None = 0, assist: str | None = None, zb: str | None = None) -> MonthRow:
    return MonthRow(month=month, months_delinquent=dlq, borrower_assistance=assist, zero_balance_code=zb)


T = date(2024, 3, 1)


def months_from(start: date, dlqs: list[int | None], assist: str | None = None) -> list[MonthRow]:
    return [row(add_months(start, i), d, assist) for i, d in enumerate(dlqs)]


def test_month_arithmetic():
    assert add_months(date(2024, 12, 1), 1) == date(2025, 1, 1)
    assert add_months(T, 12) == date(2025, 3, 1)
    assert months_between(date(2024, 1, 1), date(2024, 4, 1)) == 3
    assert months_between(date(2023, 12, 1), date(2024, 1, 1)) == 1


def test_default_is_90_days_outside_forbearance():
    assert not is_default_month(row(T, dlq=2))
    assert is_default_month(row(T, dlq=3))
    # Forbearance: 90+ days delinquent is NOT a default while field 102 = F.
    assert not is_default_month(row(T, dlq=5, assist="F"))
    # Another assistance code is not forbearance.
    assert is_default_month(row(T, dlq=3, assist="R"))
    # A default zero-balance code is a default even with delinquency missing.
    assert is_default_month(row(T, dlq=None, zb="03"))
    assert not is_default_month(row(T, dlq=None, zb="01"))


def test_eligibility():
    assert is_eligible(row(T, dlq=0))
    assert is_eligible(row(T, dlq=2))  # late but not in default
    assert is_eligible(row(T, dlq=4, assist="F"))  # delinquent in forbearance: not in default
    assert not is_eligible(row(T, dlq=3))  # in default at t
    assert not is_eligible(row(T, dlq=None, zb="01"))  # exited at t
    assert not is_eligible(None)  # no record at t


def test_cured_loan_is_eligible_again():
    # Defaulted at t-2, cured by t: eligible, with the default only in history.
    history = [row(add_months(T, -2), dlq=4), row(add_months(T, -1), dlq=1), row(T, dlq=0)]
    assert is_eligible(history[-1])
    out = outcome_for_loan(history, T, data_through=T)
    assert out["default_next_12m"] is False  # the earlier default is before the window


def test_outcome_default_in_window():
    months = months_from(add_months(T, 1), [0, 1, 2, 3, 0])
    out = outcome_for_loan(months, T, data_through=add_months(T, 5))
    assert out["default_next_12m"] is True
    assert out["default_month"] == add_months(T, 4)
    assert out["outcome"] == "defaulted"
    assert out["outcome_month"] == add_months(T, 4)
    assert out["outcome_status"] == "so_far"
    assert out["months_observed"] == 5


def test_outcome_prepaid_in_window_is_a_clean_zero():
    months = [row(add_months(T, 1), 0), row(add_months(T, 2), None, zb="01")]
    out = outcome_for_loan(months, T, data_through=add_months(T, 14))
    assert out["default_next_12m"] is False
    assert out["outcome"] == "prepaid"
    assert out["outcome_month"] == add_months(T, 2)
    # Window closed by the data even though the loan stopped reporting.
    assert out["outcome_status"] == "complete"
    assert out["months_observed"] == 12


def test_outcome_forbearance_delinquency_not_default():
    months = months_from(add_months(T, 1), [1, 2, 3, 4], assist="F")
    out = outcome_for_loan(months, T, data_through=add_months(T, 4))
    assert out["default_next_12m"] is False
    assert out["outcome"] == "active"


def test_outcome_default_after_window_does_not_count():
    months = [*months_from(add_months(T, 1), [0] * 12), row(add_months(T, 13), 4)]
    out = outcome_for_loan(months, T, data_through=add_months(T, 13))
    assert out["default_next_12m"] is False
    assert out["outcome"] == "active"
    assert out["outcome_status"] == "complete"


def test_outcome_other_exit():
    months = [row(add_months(T, 1), 0), row(add_months(T, 2), None, zb="16")]
    out = outcome_for_loan(months, T, data_through=add_months(T, 2))
    assert out["outcome"] == "other_exit"
    assert out["default_next_12m"] is False
    assert out["outcome_status"] == "so_far"
