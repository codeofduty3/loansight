"""The fairness report: the list and the review queues across states and HMDA metro bands."""

from datetime import date

import pandas as pd
import pytest
from gold_rows import NOW, frame, outcome, schema_problems, snap

from loansight_common.schemas import FAIRNESS_REPORT
from loansight_risk import fairness as fr
from loansight_risk import watchlist as wl

D = date(2025, 9, 1)  # a default within the 12 months after June 2025


def gold():
    snaps = frame(
        [
            # CA, metro 11111 (minority high, age62 low)
            snap("CA_T1_a", dq=3, state="CA", msa="11111"),  # tier 1, rule rank 1: in the queue
            snap("CA_T1_b", dq=2, state="CA", msa="11111"),  # tier 1, rule rank 2: list only
            snap("CA_T4", late12=1, since=5, state="CA", msa="11111"),  # tier 4, rank 1: queue
            snap("CA_CLEAN", state="CA", msa="11111"),
            # TX, metro 22222 (minority low, age62 high)
            snap("TX_T2", dq=1, state="TX", msa="22222"),  # tier 2, rank 1: queue
            snap("TX_CLEAN_1", state="TX", msa="22222"),
            snap("TX_CLEAN_2", state="TX", msa="22222"),
            # TX, no metro: in the state rows, not the band rows
            snap("TX_RURAL", forb=True, state="TX", msa="00000"),  # tier 3, rank 1: queue
        ]
    )
    outs = pd.DataFrame(
        [
            outcome("CA_T1_a", default_month=D),
            outcome("CA_T1_b"),
            outcome("CA_T4", default_month=D),
            outcome("CA_CLEAN", default_month=D),  # a default the list missed
            outcome("TX_T2"),
            outcome("TX_CLEAN_1"),
            outcome("TX_CLEAN_2"),
            outcome("TX_RURAL", default_month=D),
        ]
    )
    scores = pd.DataFrame(
        {
            "loan_id": ["CA_T1_a", "CA_T1_b", "CA_T4", "TX_T2", "TX_RURAL"],
            "release_month": date(2025, 6, 1),
            "rank_in_tier": [1, 2, 1, 1, 1],
            "pd_calibrated": [0.6, 0.4, 0.1, 0.3, 0.2],
        }
    )
    w = wl.build_watchlist(NOW, snaps, wl.RULE_ORDER, scores=scores)
    # Shares per metro and HMDA year. 2024's medians: minority 0.4, age62 0.4 (metros 11111 and 22222).
    bands = pd.DataFrame(
        {
            "msa": ["11111", "22222", "11111"],
            "hmda_year": [2024, 2024, 2023],
            "minority_share": [0.6, 0.2, 0.1],
            "age62_share": [0.2, 0.6, 0.9],
        }
    )
    return snaps, outs, w, bands


def rows(report: pd.DataFrame) -> dict:
    return {(r.scope, r.group_type, r.group_value): r for r in report.itertuples()}


def test_hmda_year_is_the_year_before():
    assert fr.hmda_year_for("2025-06") == 2024
    assert fr.hmda_year_for("2026-03") == 2025


def test_counts_and_rates_by_scope_and_group():
    snaps, outs, w, bands = gold()
    r = rows(fr.build_fairness_report(NOW, snaps, outs, w, bands, queue_size=1))

    ca = r[("list", "state", "CA")]
    assert (ca.active_loans, ca.flagged_loans) == (4, 3)
    assert ca.flag_rate == pytest.approx(3 / 4)
    assert ca.precision == pytest.approx(2 / 3)  # CA_T1_a and CA_T4 defaulted, CA_T1_b didn't
    assert ca.recall == pytest.approx(2 / 3)  # CA_CLEAN's default was missed
    assert ca.actual_rate == pytest.approx(ca.precision)
    assert ca.mean_pd == pytest.approx((0.6 + 0.4 + 0.1) / 3)
    assert pd.isna(ca.hmda_year)
    assert ca.outcome_status == "complete"

    caq = r[("queue", "state", "CA")]  # each tier's first 1: CA_T1_a and CA_T4
    assert (caq.flagged_loans, caq.precision, caq.recall) == (2, 1.0, pytest.approx(2 / 3))
    assert caq.mean_pd == pytest.approx(0.35)

    tx = r[("list", "state", "TX")]
    assert (tx.active_loans, tx.flagged_loans) == (4, 2)
    assert tx.precision == pytest.approx(0.5)
    assert tx.recall == pytest.approx(1.0)

    # Median sides: HMDA 2024 for the June 2025 release; TX_RURAL (00000) has no share.
    hi = r[("list", "hmda_minority", "above_median")]  # metro 11111, share 0.6 > 0.4
    assert (hi.active_loans, hi.flagged_loans, hi.hmda_year) == (4, 3, 2024)
    lo = r[("list", "hmda_minority", "at_or_below_median")]  # metro 22222, share 0.2
    assert (lo.active_loans, lo.flagged_loans) == (3, 1)
    assert lo.precision == 0.0
    assert pd.isna(lo.recall)
    assert r[("list", "hmda_age62", "above_median")].active_loans == 3  # metro 22222, share 0.6
    assert r[("list", "hmda_age62", "at_or_below_median")].active_loans == 4


def test_report_matches_the_schema():
    snaps, outs, w, bands = gold()
    report = fr.build_fairness_report(NOW, snaps, outs, w, bands)
    assert set(report.scope) == {"list", "queue"}
    assert set(report.group_type) == {"state", "hmda_minority", "hmda_age62"}
    assert set(report.group_value[report.group_type != "state"]) == {"above_median", "at_or_below_median"}
    assert schema_problems(FAIRNESS_REPORT, report) == []


def test_outcome_measures_wait_for_complete_outcomes():
    snaps, outs, w, bands = gold()
    outs.loc[outs.loan_id == "TX_CLEAN_2", "outcome_status"] = "so_far"
    r = rows(fr.build_fairness_report(NOW, snaps, outs, w, bands))
    tx = r[("list", "state", "TX")]
    assert tx.outcome_status == "so_far"
    assert pd.isna(tx.precision)
    assert pd.isna(tx.recall)
    assert pd.isna(tx.actual_rate)
    assert tx.mean_pd == pytest.approx(0.25)  # the probability doesn't wait
    assert r[("list", "state", "CA")].outcome_status == "complete"


def test_a_loan_with_no_outcome_row_is_not_complete():
    snaps, outs, w, bands = gold()
    r = rows(fr.build_fairness_report(NOW, snaps, outs[outs.loan_id != "CA_CLEAN"], w, bands))
    assert r[("list", "state", "CA")].outcome_status == "so_far"


def test_no_model_means_no_mean_pd():
    snaps, outs, _, bands = gold()
    w = wl.build_watchlist(NOW, snaps, wl.RULE_ORDER)
    report = fr.build_fairness_report(NOW, snaps, outs, w, bands)
    assert report.mean_pd.isna().all()
    assert schema_problems(FAIRNESS_REPORT, report) == []


def test_empty_release_is_refused():
    snaps, outs, w, bands = gold()
    with pytest.raises(ValueError, match="no active loans in 2025-09"):
        fr.build_fairness_report("2025-09", snaps, outs, w, bands)


def test_hmda_year_falls_back_when_the_year_before_is_missing():
    snaps, outs, w, bands = gold()
    # HMDA 2024 not loaded yet: the June 2025 release uses 2023, where metro 11111 is the only metro,
    # so its share is the median and it is at or below it.
    older = bands[bands.hmda_year == 2023]
    r = rows(fr.build_fairness_report(NOW, snaps, outs, w, older))
    low = r[("list", "hmda_minority", "at_or_below_median")]
    assert low.hmda_year == 2023
    assert low.active_loans == 4
    assert ("list", "hmda_minority", "above_median") not in r


def test_a_year_after_the_release_year_minus_one_is_never_used():
    snaps, outs, w, bands = gold()
    later = pd.DataFrame(
        {"msa": ["11111"], "hmda_year": [2025], "minority_share": [0.5], "age62_share": [0.5]}
    )
    r = rows(fr.build_fairness_report(NOW, snaps, outs, w, pd.concat([bands, later])))
    assert r[("list", "hmda_minority", "above_median")].hmda_year == 2024  # 2025's row is never used


def test_no_hmda_year_at_all_is_refused():
    snaps, outs, w, bands = gold()
    with pytest.raises(ValueError, match="no HMDA bands for 2024 or earlier"):
        fr.build_fairness_report(NOW, snaps, outs, w, bands[bands.hmda_year > 2024])
