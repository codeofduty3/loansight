from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from loansight_ai.data.build_gold import build_quarter
from loansight_ai.data.synthetic import simulate_raw
from loansight_ai.models import registry
from loansight_ai.models.model import LoanDefaultModel, sigmoid
from loansight_ai.models.score_batch import score_frame, score_partitions
from loansight_ai.models.train import compare_with_champion, load_gold, train


@pytest.fixture(scope="module")
def gold_dir(tmp_path_factory):
    root = tmp_path_factory.mktemp("synth")
    for k, q in enumerate(["2019Q1", "2020Q1"]):
        f = root / f"{q}_sample.parquet"
        simulate_raw(q, 5000, seed=10 + k, id_offset=k * 10_000_000).to_parquet(f, index=False)
        build_quarter(f, q, root / "gold")
    return root / "gold"


@pytest.fixture(scope="module")
def trained(gold_dir):
    df = load_gold(gold_dir, ["2019Q1", "2020Q1"])
    model, metrics, test_df = train(df, ["2019Q1"], ["2020Q1"], None, "conditional", 0.5, 42, "test")
    return model, metrics, test_df


def test_recovers_ground_truth_signs(trained):
    model, _, _ = trained
    coef = {c["column"]: c["coef_per_sd"] for c in model.coefficient_table()}
    assert coef["credit_score"] < 0
    assert coef["dti"] > 0
    assert coef["orig_ltv"] > 0
    assert coef["orig_interest_rate"] > 0


def test_out_of_time_auc_beats_chance(trained):
    _, metrics, _ = trained
    assert metrics["test"]["roc_auc"] > 0.65
    assert metrics["test"]["top_decile_recall"] > 0.10


def test_contributions_sum_to_logit_exactly(trained):
    model, _, test_df = trained
    logit, contrib = model.contributions(test_df)
    assert np.allclose(model.intercept + contrib.sum(axis=1), logit, atol=1e-10)
    assert np.allclose(sigmoid(logit), model.predict(test_df).pd_raw)


def test_json_roundtrip_is_bit_identical(trained, tmp_path):
    model, _, test_df = trained
    model.save(tmp_path / "m")
    loaded = LoanDefaultModel.load(tmp_path / "m")
    pd.testing.assert_frame_equal(model.predict(test_df), loaded.predict(test_df))


def test_deciles_are_monotone_in_pd(trained):
    model, _, test_df = trained
    pred = model.predict(test_df).sort_values("pd_calibrated")
    assert pred.risk_decile.is_monotonic_increasing
    assert pred.risk_decile.min() >= 1
    assert pred.risk_decile.max() <= 10


def test_unknown_category_and_missing_numeric_are_scored(trained):
    model, _, test_df = trained
    row = test_df.iloc[[0]].copy()
    row["loan_purpose"] = "ZZ"
    row["credit_score"] = np.nan
    out = model.predict(row)
    assert np.isfinite(out.pd_calibrated).all()
    assert model.design.unknown_categories(row)["loan_purpose"] == 1


def test_explain_orders_by_absolute_contribution(trained):
    model, _, test_df = trained
    drivers = model.explain(test_df.iloc[:5], top_k=3)
    for d in drivers:
        mags = [abs(x["contribution_logodds"]) for x in d]
        assert mags == sorted(mags, reverse=True)
        assert all(x["direction"] in ("increases_risk", "decreases_risk") for x in d)


def test_score_frame_driver_columns_match_explain(trained):
    model, _, test_df = trained
    s = score_frame(model, test_df.iloc[:20])
    ex = model.explain(test_df.iloc[:20], top_k=3)
    assert list(s.driver_1_feature) == [d[0]["feature"] for d in ex]


def test_promotion_rule(trained, tmp_path, gold_dir):
    model, metrics, test_df = trained
    models_dir = tmp_path / "models"
    assert compare_with_champion(models_dir, test_df, metrics)["promote"] is True
    registry.save_model(models_dir, model, metrics)
    registry.promote(models_dir, model.model_version, "first")
    # Same model as challenger: equal AUC and Brier -> passes (ties promote).
    assert compare_with_champion(models_dir, test_df, metrics)["promote"] is True
    # A worse challenger fails.
    worse = dict(metrics, test=dict(metrics["test"], roc_auc=metrics["test"]["roc_auc"] - 0.05))
    assert compare_with_champion(models_dir, test_df, worse)["promote"] is False
    score_partitions(gold_dir, registry.load_champion(models_dir), ["2020Q1"])
    assert (gold_dir / "loan_scores" / "acq_year=2020" / "acq_quarter=Q1" / "part-0.parquet").exists()
