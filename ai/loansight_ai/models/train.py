"""Train, calibrate, evaluate and (optionally) promote the default model.

Design (answers "what are the dependent and independent variables?"):
    y  = default_flag (36-month default; see contracts.GOLD_LOAN_FEATURES)
    X  = 8 numeric + 8 categorical origination features (contracts.NUMERIC/CATEGORICAL_FEATURES)
    population = in_conditional_pop (primary) or all loans (--label unconditional)
    split = out of time: fit on --train-quarters; --test-quarters are split (stratified, seeded)
            into a calibration half (Platt scaling + decile cut points) and an evaluation half,
            unless --calib-quarters names separate quarters.
    No class weights: they barely move AUC and distort probabilities; calibration handles the
    base-rate shift between training (2019) and later vintages.

Promotion rule (fixed before any comparison): a challenger replaces the champion only if, on the
challenger's evaluation set, AUC >= champion AUC - 0.001 AND calibrated Brier <= champion Brier.
If no champion exists the first model is promoted.

Usage:
    python -m loansight_ai.models.train --train-quarters 2019Q1 --test-quarters 2020Q1
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split

from loansight_ai.config import get_settings
from loansight_ai.contracts import POPULATION_FLAG, TARGET
from loansight_ai.data.build_gold import sql_literal
from loansight_ai.models import registry
from loansight_ai.models.evaluate import evaluate
from loansight_ai.models.model import Design, LoanDefaultModel, sigmoid

log = logging.getLogger(__name__)
AUC_TOLERANCE = 0.001


def load_gold(gold_dir: Path, quarters: list[str]) -> pd.DataFrame:
    glob = sql_literal(gold_dir / "loan_features" / "*" / "*" / "*.parquet")
    with duckdb.connect() as con:
        df = con.execute(
            f"SELECT * FROM read_parquet({glob}) WHERE acquisition_quarter IN (SELECT unnest(?::VARCHAR[]))",  # noqa: S608 - trusted identifiers, escaped values
            [quarters],
        ).df()
    missing = set(quarters) - set(df.acquisition_quarter.unique())
    if missing:
        raise FileNotFoundError(f"gold partitions missing for {sorted(missing)}")
    return df


def manifests_digest(gold_dir: Path, quarters: list[str]) -> str:
    h = hashlib.sha256()
    for q in sorted(quarters):
        m = gold_dir / "loan_features" / f"acq_year={q[:4]}" / f"acq_quarter={q[4:]}" / "manifest.json"
        h.update(m.read_bytes() if m.exists() else q.encode())
    return h.hexdigest()[:8]


def fit_platt(logit: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    lr = LogisticRegression(C=1e6, max_iter=1000)
    lr.fit(logit.reshape(-1, 1), y)
    return float(lr.coef_[0, 0]), float(lr.intercept_[0])


def train(
    df: pd.DataFrame,
    train_q: list[str],
    test_q: list[str],
    calib_q: list[str] | None,
    label: str,
    calib_fraction: float,
    seed: int,
    version_suffix: str,
) -> tuple[LoanDefaultModel, dict, pd.DataFrame]:
    if label == "conditional":
        df = df[df[POPULATION_FLAG]].copy()
    df = df.reset_index(drop=True)
    y_all = df[TARGET].astype(int).to_numpy()

    tr = df.acquisition_quarter.isin(train_q).to_numpy()
    if calib_q:
        ca = df.acquisition_quarter.isin(calib_q).to_numpy()
        te = df.acquisition_quarter.isin(test_q).to_numpy() & ~ca
    else:
        pool = np.flatnonzero(df.acquisition_quarter.isin(test_q).to_numpy())
        ca_idx, te_idx = train_test_split(
            pool, train_size=calib_fraction, random_state=seed, stratify=y_all[pool]
        )
        ca = np.zeros(len(df), bool)
        ca[ca_idx] = True
        te = np.zeros(len(df), bool)
        te[te_idx] = True
    if (tr & (ca | te)).any():
        raise ValueError("train and test/calibration quarters overlap")

    design = Design.fit(df[tr])
    z_tr = design.transform(df[tr])
    clf = LogisticRegression(C=1.0, max_iter=2000)
    clf.fit(z_tr, y_all[tr])

    created = datetime.now(UTC)
    model = LoanDefaultModel(
        model_version=f"lr-{label[:4]}-{created:%Y%m%d%H%M%S}-{version_suffix}",
        label=label,
        design=design,
        coef=clf.coef_[0].tolist(),
        intercept=float(clf.intercept_[0]),
        train_base_rate=float(y_all[tr].mean()),
        metadata={
            "created_at": created.isoformat(timespec="seconds"),
            "train_quarters": train_q,
            "test_quarters": test_q,
            "calib_quarters": calib_q or f"{calib_fraction:.0%} of test",
            "n_train": int(tr.sum()),
            "seed": seed,
            "sklearn_C": 1.0,
        },
    )

    logit_ca, _ = model.contributions(df[ca])
    model.calib_a, model.calib_b = fit_platt(logit_ca, y_all[ca])
    pd_ca = sigmoid(model.calib_a * logit_ca + model.calib_b)
    model.decile_cutpoints = np.quantile(pd_ca, np.linspace(0.1, 0.9, 9)).tolist()
    model.reference_base_rate = float(y_all[ca].mean())

    pred_te = model.predict(df[te])
    metrics = {
        "model_version": model.model_version,
        "label": label,
        "train": {"n": int(tr.sum()), "base_rate": model.train_base_rate, "quarters": train_q},
        "calibration_set": {
            "n": int(ca.sum()),
            "base_rate": model.reference_base_rate,
            "platt_a": model.calib_a,
            "platt_b": model.calib_b,
        },
        "test": evaluate(
            y_all[te],
            pred_te.pd_raw.to_numpy(),
            pred_te.pd_calibrated.to_numpy(),
            groups=df.loc[te, "acquisition_quarter"].to_numpy(),
        ),
        "coefficients": model.coefficient_table(),
        "unknown_categories_in_test": model.design.unknown_categories(df[te]),
    }
    return model, metrics, df[te]


def compare_with_champion(models_dir: Path, test_df: pd.DataFrame, metrics: dict) -> dict[str, Any]:
    cv = registry.champion_version(models_dir)
    if cv is None:
        return {"champion": None, "promote": True, "reason": "no existing champion"}
    champ = registry.load_champion(models_dir)
    if champ.label != metrics["label"]:
        return {"champion": cv, "promote": False, "reason": f"champion label {champ.label} differs"}
    y = test_df[TARGET].astype(int).to_numpy()
    p = champ.predict(test_df)
    champ_eval = evaluate(y, p.pd_raw.to_numpy(), p.pd_calibrated.to_numpy())
    chal = metrics["test"]
    ok = (
        chal["roc_auc"] >= champ_eval["roc_auc"] - AUC_TOLERANCE
        and chal["brier_calibrated"] <= champ_eval["brier_calibrated"]
    )
    return {
        "champion": cv,
        "champion_roc_auc": champ_eval["roc_auc"],
        "champion_brier_calibrated": champ_eval["brier_calibrated"],
        "promote": ok,
        "reason": "rule passed" if ok else "rule failed (AUC or calibrated Brier worse)",
    }


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = get_settings()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--train-quarters", nargs="+", required=True)
    p.add_argument("--test-quarters", nargs="+", required=True)
    p.add_argument("--calib-quarters", nargs="*", default=None)
    p.add_argument("--label", choices=["conditional", "unconditional"], default="conditional")
    p.add_argument("--calib-fraction", type=float, default=0.5)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--no-promote", action="store_true", help="never move the champion pointer")
    a = p.parse_args(argv)

    quarters = sorted(set(a.train_quarters + a.test_quarters + (a.calib_quarters or [])))
    df = load_gold(s.gold_dir, quarters)
    model, metrics, test_df = train(
        df,
        a.train_quarters,
        a.test_quarters,
        a.calib_quarters,
        a.label,
        a.calib_fraction,
        a.seed,
        manifests_digest(s.gold_dir, quarters),
    )
    decision = compare_with_champion(s.models_dir, test_df, metrics)
    metrics["promotion"] = decision
    out = registry.save_model(s.models_dir, model, metrics)
    if decision["promote"] and not a.no_promote:
        registry.promote(s.models_dir, model.model_version, decision["reason"])

    t = metrics["test"]
    log.info("model %s saved to %s", model.model_version, out)
    log.info(
        "train n=%s base=%.2f%% | test n=%s base=%.2f%% AUC=%.4f PR-AUC=%.4f "
        "Brier raw=%.4f cal=%.4f top-decile recall=%.1f%%",
        f"{metrics['train']['n']:,}",
        100 * metrics["train"]["base_rate"],
        f"{t['n']:,}",
        100 * t["base_rate"],
        t["roc_auc"],
        t["pr_auc"],
        t["brier_raw"],
        t["brier_calibrated"],
        100 * t["top_decile_recall"],
    )
    log.info("promotion: %s", json.dumps(decision))


if __name__ == "__main__":
    main()
