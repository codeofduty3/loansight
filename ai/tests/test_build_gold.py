"""Label and gold-schema tests. These pin the default definition stated in the proposal."""

from __future__ import annotations

import json

import duckdb
import pandas as pd
import pytest

from loansight_ai.contracts import GOLD_LOAN_FEATURES
from loansight_ai.data.build_gold import DataQualityError, build_quarter, check_cross_quarter, gold_sql
from tests.conftest import raw_loan


def _gold(df):
    con = duckdb.connect()
    con.register("raw_df", df)
    out = con.execute(gold_sql("raw_df", "2020Q1")).df().set_index("loan_id")
    return out


def _forbearance(ages, start_dq=1):
    return {a: {"dq": str(start_dq + i), "bap": "F"} for i, a in enumerate(ages)}


CASES = {
    # loan_id: (rows, expected default_flag, outcome, in_pop, months_to_default)
    "clean": (raw_loan("clean", 40), False, "performing_36m", True, None),
    "forb": (raw_loan("forb", 40, _forbearance(range(5, 10))), False, "performing_36m", True, None),
    "cure_prepay": (
        raw_loan("cure_prepay", 20, {10: {"dq": "1"}, 11: {"dq": "2"}, 12: {"dq": "3"}, 20: {"zb": "01"}}),
        True,
        "default",
        True,
        12,
    ),
    "prepaid": (raw_loan("prepaid", 20, {20: {"zb": "01"}}), False, "prepaid", False, None),
    "short_sale": (
        raw_loan("short_sale", 30, {29: {"dq": "2"}, 30: {"zb": "03"}}),
        True,
        "default",
        True,
        30,
    ),
    "late_dq": (raw_loan("late_dq", 42, {40: {"dq": "3"}}), False, "performing_36m", True, None),
    "short_obs": (raw_loan("short_obs", 20), False, "performing_short", False, None),
    "repurchase": (raw_loan("repurchase", 10, {10: {"zb": "06"}}), False, "non_default_exit", False, None),
    "censored": (raw_loan("censored", 10, {10: {"zb": "96"}}), False, "censored", False, None),
    "reo_late": (raw_loan("reo_late", 37, {37: {"zb": "09"}}), False, "performing_36m", True, None),
    "dq_at_36": (raw_loan("dq_at_36", 38, {36: {"dq": "3"}}), True, "default", True, 36),
    "forb_then_real": (
        raw_loan("forb_then_real", 40, {**_forbearance([5, 6, 7], start_dq=1), 20: {"dq": "3"}}),
        True,
        "default",
        True,
        20,
    ),
}


@pytest.fixture(scope="module")
def gold(request):
    import pandas as pd

    df = pd.DataFrame([r for rows, *_ in CASES.values() for r in rows]).astype("string")
    return _gold(df)


@pytest.mark.parametrize("loan_id", list(CASES))
def test_label_cases(gold, loan_id):
    _, default, outcome, in_pop, mtd = CASES[loan_id]
    row = gold.loc[loan_id]
    assert bool(row.default_flag) is default
    assert row.outcome == outcome
    assert bool(row.in_conditional_pop) is in_pop
    if mtd is None:
        assert pd.isna(row.months_to_default)
    else:
        assert int(row.months_to_default) == mtd


def test_schema_matches_contract(gold):
    assert ["loan_id", *gold.columns] == list(GOLD_LOAN_FEATURES)


def test_typed_origination_fields(gold):
    row = gold.loc["clean"]
    assert row.credit_score == 740
    assert row.orig_ltv == 80.0
    assert row.mi_pct == 0.0
    assert str(row.origination_date)[:10] == "2019-12-01"
    assert str(row.first_payment_date)[:10] == "2020-02-01"
    assert row.msa == "31080"


def test_build_quarter_writes_partition_and_manifest(tmp_path, raw_frame):
    df = raw_frame(raw_loan("a", 40), raw_loan("b", 20, {12: {"dq": "3"}}))
    raw_file = tmp_path / "2020Q1_sample.parquet"
    df.to_parquet(raw_file, index=False)
    m = build_quarter(raw_file, "2020Q1", tmp_path / "gold")
    part = tmp_path / "gold" / "loan_features" / "acq_year=2020" / "acq_quarter=Q1"
    assert (part / "part-0.parquet").exists()
    manifest = json.loads((part / "manifest.json").read_text())
    assert manifest["loans"] == 2
    assert manifest["defaults"] == 1
    assert m.conditional_pop == 2
    assert check_cross_quarter(tmp_path / "gold") == 0


def test_loan_in_two_quarters_fails(tmp_path, raw_frame):
    for q in ("2020Q1", "2020Q2"):
        f = tmp_path / f"{q}_sample.parquet"
        raw_frame(raw_loan("same", 40)).to_parquet(f, index=False)
        build_quarter(f, q, tmp_path / "gold")
    with pytest.raises(DataQualityError, match="more than one quarter"):
        check_cross_quarter(tmp_path / "gold")


def test_out_of_range_values_fail_gate(tmp_path, raw_frame):
    df = raw_frame(*[raw_loan(f"x{i}", 5, dti="99") for i in range(3)])
    f = tmp_path / "2020Q1_sample.parquet"
    df.to_parquet(f, index=False)
    with pytest.raises(DataQualityError, match="out-of-range"):
        build_quarter(f, "2020Q1", tmp_path / "gold")
