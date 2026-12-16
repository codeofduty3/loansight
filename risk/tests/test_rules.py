"""R1–R4, R9, tiers, tier_reason and the order within a tier (docs/model.md 6.1)."""

from datetime import date
from pathlib import Path

import duckdb
import pandas as pd
import pytest

from loansight_common.schemas import LOAN_FLAGS
from loansight_risk import rules

RELEASE = date(2024, 3, 1)


def snap(
    loan_id="L", *, dq=0, late12=0, since_late=36, forb_now=False, forb6=False, score=700, release=RELEASE
):
    """One loan_snapshots row with only the columns the rules read."""
    return {
        "loan_id": loan_id,
        "release_month": release,
        "months_delinquent_now": dq,
        "late_months_12m": late12,
        "months_since_last_late": since_late,
        "in_forbearance_now": forb_now,
        "forbearance_6m": forb6,
        "credit_score": score,
    }


def flags(*rows):
    return rules.loan_flags(pd.DataFrame(rows)).set_index("loan_id")


def one(**kw):
    return flags(snap(**kw)).iloc[0]


# A loan late now is late in the last 12 months too; gold counts the release month in late_months_12m.
@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        ({}, (False, False, False, False, False, None)),
        ({"dq": 1, "late12": 1, "since_late": 0}, (True, False, True, False, True, 2)),
        ({"dq": 2, "late12": 2, "since_late": 0}, (True, True, True, False, True, 1)),
        (
            {"dq": 5, "late12": 5, "since_late": 0, "forb_now": True, "forb6": True},
            (True, True, True, True, True, 1),
        ),
        ({"late12": 1, "since_late": 11}, (False, False, True, False, True, 4)),
        ({"forb_now": True, "forb6": True}, (False, False, False, True, True, 3)),
        ({"forb6": True}, (False, False, False, True, True, 3)),
        ({"late12": 3, "since_late": 2, "forb6": True}, (False, False, True, True, True, 3)),
        (
            {"dq": 1, "late12": 1, "since_late": 0, "forb_now": True, "forb6": True},
            (True, False, True, True, True, 2),
        ),
        ({"since_late": 12}, (False, False, False, False, False, None)),
    ],
    ids=[
        "clean",
        "30 days late: tier 2",
        "60 days late: tier 1",
        "90+ days late in forbearance: tier 1",
        "current, late 11 months ago: tier 4",
        "in forbearance now: tier 3",
        "forbearance in last 6 months: tier 3",
        "forbearance beats late in last 12: tier 3",
        "30 days late in forbearance: tier 2",
        "late 12 months ago: outside R3, clean",
    ],
)
def test_rules_and_tier(kw, expected):
    row = one(**kw)
    got = (row.r1_30dpd, row.r2_60dpd, row.r3_late_12m, row.r4_forbearance_6m, row.payment_trouble)
    assert got == expected[:5]
    assert (None if pd.isna(row.tier) else int(row.tier)) == expected[5]


@pytest.mark.parametrize(
    ("kw", "reason"),
    [
        ({"dq": 2, "late12": 2, "since_late": 0}, "60 days late now"),
        ({"dq": 4, "late12": 4, "since_late": 0, "forb_now": True}, "120 days late now, in forbearance"),
        ({"dq": 1, "late12": 3, "since_late": 0}, "30 days late now; late 3 of the last 12 months"),
        (
            {"dq": 1, "late12": 1, "since_late": 0, "forb_now": True, "forb6": True},
            "30 days late now, in forbearance; late 1 of the last 12 months",
        ),
        ({"forb_now": True, "forb6": True}, "In forbearance now"),
        ({"forb6": True}, "In forbearance in the last 6 months"),
        ({"late12": 2, "since_late": 4}, "Current now; late 2 of the last 12 months"),
    ],
)
def test_tier_reason(kw, reason):
    assert one(**kw).tier_reason == reason


def test_clean_loan_has_no_tier_or_reason():
    row = one()
    assert pd.isna(row.tier)
    assert row.tier_reason is None or pd.isna(row.tier_reason)


def test_flags_match_the_gold_contract():
    out = rules.loan_flags(pd.DataFrame([snap("A"), snap("B", dq=2, late12=2, since_late=0)]))
    assert list(out.columns) == list(LOAN_FLAGS.names)
    assert set(out.rules_version) == {rules.RULES_VERSION}


def test_missing_input_column_is_an_error():
    with pytest.raises(ValueError, match="credit_score"):
        rules.loan_flags(pd.DataFrame([snap()]).drop(columns="credit_score"))


def test_runs_on_a_table_name():
    con = duckdb.connect()
    con.register("loan_snapshots", pd.DataFrame([snap("A", forb6=True)]))
    assert rules.loan_flags("loan_snapshots", con).tier.tolist() == [3]


def ranks(*rows):
    out = rules.trouble_ranks(pd.DataFrame(rows))
    return out.loan_id.tolist()


def test_order_across_tiers_and_clean_loans_left_out():
    order = ranks(
        snap("clean"),
        snap("t4", late12=1, since_late=3),
        snap("t3", forb6=True),
        snap("t2", dq=1, late12=1, since_late=0),
        snap("t1", dq=2, late12=2, since_late=0),
    )
    assert order == ["t1", "t2", "t3", "t4"]


def test_tier_1_ignores_forbearance():
    order = ranks(
        snap("forb", dq=2, late12=2, since_late=0, forb_now=True, score=700),
        snap("low score", dq=2, late12=2, since_late=0, score=600),
    )
    assert order == ["low score", "forb"]


def test_tier_2_puts_forbearance_first():
    order = ranks(
        snap("low score", dq=1, late12=1, since_late=0, score=550),
        snap("forb", dq=1, late12=1, since_late=0, forb_now=True, forb6=True, score=800),
    )
    assert order == ["forb", "low score"]


def test_tier_1_puts_most_months_behind_first():
    order = ranks(
        snap("60 days, low score", dq=2, late12=2, since_late=0, score=550),
        snap("180 days", dq=6, late12=6, since_late=0, forb_now=True, forb6=True, score=800),
        snap("90 days", dq=3, late12=3, since_late=0, forb_now=True, forb6=True, score=800),
    )
    assert order == ["180 days", "90 days", "60 days, low score"]


def test_tier_2_then_puts_most_late_months_first():
    order = ranks(
        snap("1 late, low score", dq=1, late12=1, since_late=0, score=550),
        snap("6 late", dq=1, late12=6, since_late=0, score=800),
        snap("1 late, forb", dq=1, late12=1, since_late=0, forb_now=True, forb6=True, score=800),
    )
    assert order == ["1 late, forb", "6 late", "1 late, low score"]


def test_tier_4_puts_most_late_months_first_then_recency():
    order = ranks(
        snap("1 late, recent", late12=1, since_late=1),
        snap("3 late, older", late12=3, since_late=9),
        snap("3 late, recent", late12=3, since_late=2),
    )
    assert order == ["3 late, recent", "3 late, older", "1 late, recent"]


def test_ties_break_by_credit_score_then_loan_id():
    order = ranks(
        snap("b", late12=1, since_late=1, score=None),
        snap("c", late12=1, since_late=1, score=650),
        snap("a", late12=1, since_late=1, score=None),
    )
    assert order == ["c", "a", "b"]


def test_each_release_ranked_on_its_own():
    out = rules.trouble_ranks(
        pd.DataFrame(
            [
                snap("a", dq=2, late12=2, since_late=0),
                snap("b", late12=1, since_late=1, release=date(2024, 6, 1)),
            ]
        )
    )
    assert out["rank"].tolist() == [1, 1]


# The fixture is built from rules.py; this guards against the fixture and the rules drifting apart.
FIXTURE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "loansight_fixture.duckdb"


@pytest.mark.skipif(not FIXTURE.exists(), reason="fixture not pulled: run `make fixture-pull`")
def test_fixture_flags_and_ranks_match_the_rules():
    con = duckdb.connect(str(FIXTURE), read_only=True)
    listed = con.execute("SELECT * FROM listed_loans").df()
    want = rules.loan_flags(listed).drop(columns="rules_version").sort_values(["release_month", "loan_id"])
    have = (
        listed[[c for c in LOAN_FLAGS.names if c != "rules_version"]]
        .sort_values(["release_month", "loan_id"])
        .astype(want.dtypes.to_dict())
    )
    pd.testing.assert_frame_equal(want.reset_index(drop=True), have.reset_index(drop=True))

    # Tiers in the rule order hold the rules' order; the list is in tier order either way.
    trouble = listed[listed.payment_trouble]
    want_rank = rules.trouble_ranks(trouble)
    want_rank["rank_in_tier"] = want_rank.groupby(["release_month", "tier"])["rank"].rank(method="first")
    watchlist = con.execute(
        "SELECT loan_id, release_month, tier, rank_in_tier, order_source FROM watchlist"
    ).df()
    rule_tiers = watchlist[watchlist.order_source == "rule"]
    assert len(rule_tiers) > 0
    merged = rule_tiers.merge(want_rank, on=["loan_id", "release_month"], suffixes=("", "_rule"))
    assert len(merged) == len(rule_tiers)
    assert (merged.tier == merged.tier_rule).all()
    assert (merged.rank_in_tier == merged.rank_in_tier_rule).all()
