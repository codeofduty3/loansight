"""The model: inputs, fit, calibration, the JSON file and drivers (docs/model.md 4, 7.1).

Most tests fit `L_trouble_v2`, the full design; the L43 tests at the end cover the default spec."""

import json
from datetime import date

import numpy as np
import pandas as pd
import pytest
from synth import trouble_frame

from loansight_risk import model as m


@pytest.fixture(scope="module")
def fitted():
    train = trouble_frame(4000, seed=1)
    held = trouble_frame(1500, seed=2)
    model, metrics = m.fit(
        train,
        held,
        model_version="2024-03_r1",
        release="2024-03",
        holdout_release="2023-03",
        train_releases=["2021-03"],
        name="L_trouble_v2",
    )
    return model, metrics, train, held


def test_bands_tier_and_categories():
    df = trouble_frame(6, seed=0)
    df["late_months_12m"] = [0, 1, 2, 3, 4, 9]
    df["late_months_6m"] = [0, 1, 2, 3, 6, 0]
    df["months_since_last_late"] = [0, 2, 5, 12, 35, 36]
    df["tier"] = [1, 2, 3, 4, 4, 4]
    df["property_state"] = ["MA", "MA", "NY", "NY", "ZZ", None]
    levels = {c: [] for c in m.CATEGORICAL} | {"property_state": ["MA", "NY"]}
    cols = [c for c, _ in m.columns_for(levels)]
    x = pd.DataFrame(m.design_matrix(df, levels), columns=cols)

    late12 = x[[c for c in cols if c.startswith("late12=")]].idxmax(axis=1).tolist()
    assert late12 == ["late12=0", "late12=1", "late12=2", "late12=3", "late12=4+", "late12=4+"]
    late6 = x[[c for c in cols if c.startswith("late6=")]].idxmax(axis=1).tolist()
    assert late6 == ["late6=0", "late6=1", "late6=2", "late6=3+", "late6=3+", "late6=0"]
    since = x[[c for c in cols if c.startswith("since_late=")]].idxmax(axis=1).tolist()
    assert since == [f"since_late={b}" for b in ("0", "1-3", "4-6", "7-12", "13-35", "none")]
    assert x[[f"tier={t}" for t in (1, 2, 3, 4)]].to_numpy().argmax(axis=1).tolist() == [0, 1, 2, 3, 3, 3]
    # Each band and the tier is exactly one column; an unseen or missing state is all zeros.
    assert (x[[c for c in cols if c.startswith("late12=")]].sum(axis=1) == 1).all()
    assert x[["property_state=MA", "property_state=NY"]].sum(axis=1).tolist() == [1, 1, 1, 1, 0, 0]


def test_tier1_terms_and_ltv_now():
    df = trouble_frame(3, seed=0)
    df["tier"] = [1, 1, 2]
    df["in_forbearance_now"] = [True, False, True]
    df["credit_score"] = [650, None, 650]
    df["orig_ltv"], df["orig_interest_rate"], df["orig_loan_term"] = 80, 6.0, 360
    df["loan_age"] = [0, 360, 120]
    levels = {c: [] for c in m.CATEGORICAL}
    x = pd.DataFrame(m.design_matrix(df, levels), columns=[c for c, _ in m.columns_for(levels)])
    assert x.t1_forb.tolist() == [1, 0, 0]
    assert x.t1_score.tolist() == [-0.5, 0, 0]  # a missing score counts as 700 in the tier-1 term
    assert np.isnan(x.min_score[1])  # and is left to the imputer in min_score
    r, n = 0.005, 360
    share_120 = ((1 + r) ** n - (1 + r) ** 120) / ((1 + r) ** n - 1)
    assert x.ltv_now.tolist() == pytest.approx([80, 0, 80 * share_120])


def test_missing_input_column_is_named():
    with pytest.raises(ValueError, match="servicer"):
        m.design_matrix(trouble_frame(3).drop(columns="servicer"), {c: [] for c in m.CATEGORICAL})


def test_numpy_scoring_matches_sklearn(fitted):
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    model, _, train, held = fitted
    pipe = make_pipeline(
        SimpleImputer(strategy="median", keep_empty_features=True),
        StandardScaler(),
        LogisticRegression(C=model.c_value, max_iter=m.MAX_ITER),
    ).fit(m.design_matrix(train, model.levels), train.y)
    want = pipe.predict_proba(m.design_matrix(held, model.levels))[:, 1]
    assert model.pd_raw(held) == pytest.approx(want, rel=1e-9, abs=1e-12)


def test_c_is_chosen_by_pr_auc_on_tiers_1_2_4(fitted):
    from sklearn.metrics import average_precision_score

    model, metrics, _, held = fitted
    assert model.c_value in m.C_VALUES
    judged = held.tier.isin([1, 2, 4])
    want = average_precision_score(held.y[judged], model.pd_raw(held[judged]))
    assert metrics["holdout_pr_auc"] == pytest.approx(want)


def test_json_round_trip_scores_the_same(fitted, tmp_path):
    model, _, _, held = fitted
    path = model.save(tmp_path / model.model_version)
    assert path.name == "model.json"
    data = json.loads(path.read_text())
    assert data["format"] == m.FORMAT
    assert data["name"] == "L_trouble_v2"
    assert len(data["columns"]) == len(data["coef"]) == len(data["drivers"])
    again = m.Model.load(path.parent)
    assert np.array_equal(again.logit(held), model.logit(held))
    with pytest.raises(ValueError, match="format"):
        m.Model.from_json(json.dumps(data | {"format": "pickle"}))


def test_contributions_add_up_to_the_logit(fitted):
    model, _, _, held = fitted
    groups, c = model.contributions(held)
    assert c.sum(axis=1) + model.intercept == pytest.approx(model.logit(held), abs=1e-9)
    # Drivers are gold columns: one per column, the one-hot levels and bands summed into it.
    assert "property_state" in groups
    assert "late_months_12m" in groups
    assert "tier" in groups
    assert not any("=" in g for g in groups)
    top = model.top_drivers(held.head(5))
    for row, contrib in zip(top, c[:5], strict=True):
        assert len(row) == 3
        assert [d["contribution"] for d in row] == pytest.approx(sorted(contrib, reverse=True)[:3])


def test_calibration_keeps_the_order_and_matches_the_mean(fitted):
    model, metrics, _, held = fitted
    raw, cal = model.pd_raw(held), model.calibrate(model.logit(held))
    assert model.calib_a > 0
    assert (np.argsort(-raw, kind="stable") == np.argsort(-cal, kind="stable")).all()
    # Platt scaling is fit on the held-out rows, so its mean matches their default rate.
    assert metrics["calib_mean_pred"] == pytest.approx(metrics["calib_actual"], abs=1e-6)
    assert metrics["brier_calibrated"] <= metrics["brier_raw"] + 1e-12


def test_platt_recovers_known_parameters():
    rng = np.random.default_rng(0)
    logit = rng.normal(-2, 1.5, 200_000)
    y = (rng.random(logit.size) < 1 / (1 + np.exp(-(0.7 * logit - 0.4)))).astype(float)
    a, b = m.platt(logit, y)
    assert a == pytest.approx(0.7, abs=0.02)
    assert b == pytest.approx(-0.4, abs=0.03)


def test_top_defaults_breaks_ties_by_loan_id():
    p = np.array([0.5, 0.5, 0.5, 0.9])
    y = np.array([0, 1, 0, 1])
    ids = np.array(["c", "a", "b", "z"])
    assert m.top_defaults(p, y, ids, 2) == 2  # z, then a
    assert m.top_defaults(p, y, ids, 0) == 0


def test_fit_needs_both_outcomes():
    train = trouble_frame(50).assign(y=0)
    with pytest.raises(ValueError, match="both"):
        m.fit(
            train,
            trouble_frame(50),
            model_version="x",
            release="2024-03",
            holdout_release="2023-03",
            train_releases=[],
        )


def test_release_month_is_not_an_input():
    df = trouble_frame(4)
    df2 = df.assign(release_month=date(1999, 3, 1))
    levels = m.training_levels(df)
    assert np.array_equal(m.design_matrix(df, levels), m.design_matrix(df2, levels), equal_nan=True)


# ------------------------------------------------------------------------------------ L43


@pytest.fixture(scope="module")
def fitted_l43(fitted):
    _, _, train, held = fitted
    train = train.copy()
    train.loc[train.index[:50], "servicer"] = "Rocket Mortgage, LLC"  # one kept servicer seen in training
    model, _ = m.fit(
        train,
        held,
        model_version="2024-03_r1",
        release="2024-03",
        holdout_release="2023-03",
        train_releases=["2021-03"],
    )
    return model, train, held


def test_l43_is_the_default():
    assert m.DEFAULT_MODEL == "L43"
    assert m.SPECS[m.DEFAULT_MODEL] == m.L43_COLUMNS


def test_l43_has_43_package_columns():
    assert len(m.L43_COLUMNS) == len(set(m.L43_COLUMNS)) == 43
    # Every name is a design column once its category levels exist.
    levels = m.with_kept_levels({c: [] for c in m.CATEGORICAL}, m.L43_COLUMNS)
    idx = m.column_index(levels, m.L43_COLUMNS)
    assert idx is not None
    assert len(idx) == 43


def test_l43_fits_on_its_columns_only(fitted_l43):
    model, _, held = fitted_l43
    assert model.name == "L43"
    assert model.columns == list(m.L43_COLUMNS)
    assert len(model.coef) == len(model.drivers) == 43
    assert set(model.drivers) <= set(m.INPUT_COLUMNS) | {"tier"}
    # A kept servicer never seen in training is a column of zeros: no weight.
    j = model.columns.index("servicer=Wells Fargo Bank, N.A.")
    assert "Wells Fargo Bank, N.A." in model.levels["servicer"]
    assert model.coef[j] == 0.0
    assert model.coef[model.columns.index("servicer=Rocket Mortgage, LLC")] != 0.0
    # Contributions still add up to the logit.
    _, c = model.contributions(held)
    assert np.allclose(c.sum(axis=1) + model.intercept, model.logit(held))


def test_l43_json_round_trip_scores_the_same(fitted_l43, tmp_path):
    model, _, held = fitted_l43
    back = m.Model.load(model.save(tmp_path / "l43"))
    assert back.name == "L43"
    assert np.allclose(back.logit(held), model.logit(held))


def test_l43_matches_a_fit_on_the_cut_design(fitted_l43):
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    model, train, held = fitted_l43
    idx = m.column_index(model.levels, model.columns)
    x = m.design_matrix(train, model.levels)[:, idx]
    pipe = make_pipeline(
        SimpleImputer(strategy="median", keep_empty_features=True),
        StandardScaler(),
        LogisticRegression(C=model.c_value, max_iter=m.MAX_ITER),
    ).fit(x, train["y"])
    want = pipe.decision_function(m.design_matrix(held, model.levels)[:, idx])
    assert np.allclose(model.logit(held), want)


def test_unknown_spec_is_refused(fitted):
    _, _, train, held = fitted
    with pytest.raises(ValueError, match="unknown model spec"):
        m.fit(
            train,
            held,
            model_version="x",
            release="2024-03",
            holdout_release="2023-03",
            train_releases=[],
            name="L42",
        )
    with pytest.raises(ValueError, match="not design columns"):
        m.column_index({c: [] for c in m.CATEGORICAL}, ["min_score", "no_such_column"])


def test_varying_drivers_leave_out_terms_constant_in_the_tier(fitted):
    """A term that is the same for every loan in a tier is never one of that tier's drivers (#172)."""
    model, _, _, held = fitted
    df = held.copy()
    df["tier"] = 1  # one tier: every term that is constant across these loans must be left out
    cols = m.CONSTANT_TOL
    z = model._z(df)
    const = z.std(axis=0) <= cols
    # a driver is left out only when every one of its columns is constant in the tier
    constant_groups = {
        g
        for g in set(model.drivers)
        if all(const[k] for k in range(len(model.drivers)) if model.drivers[k] == g and model.coef[k] != 0)
    }
    drivers = model.top_drivers(df, varying_in_tier=True)
    for row in drivers:
        assert not {d["feature"] for d in row} & constant_groups
        assert all(d["contribution"] != 0.0 for d in row)  # never padded with a left-out term


def test_varying_drivers_match_the_varying_contributions(fitted):
    model, _, _, held = fitted
    df = held.head(200).copy()
    groups, c = model.varying_contributions(df)
    got = model.top_drivers(df, varying_in_tier=True)
    for i, row in enumerate(got):
        order = np.argsort(-c[i], kind="stable")[:3]
        want = [(groups[j], float(c[i, j])) for j in order if c[i, j] != 0.0]
        assert [(d["feature"], d["contribution"]) for d in row] == want


def test_varying_drivers_do_not_change_the_score(fitted):
    model, _, _, held = fitted
    df = held.head(200)
    before = model.logit(df).copy()
    model.top_drivers(df, varying_in_tier=True)
    assert np.array_equal(before, model.logit(df))


def test_a_single_loan_tier_has_no_varying_drivers(fitted):
    model, _, _, held = fitted
    one = held.head(1).copy()
    assert model.top_drivers(one, varying_in_tier=True) == [[]]
