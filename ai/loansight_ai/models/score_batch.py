"""Batch scoring: gold.loan_features partition -> gold.loan_scores partition (contract C3).

Drivers are stored as flat columns (driver_1_feature, driver_1_logodds, ...) rather than JSON so
the Portfolio Analyst can query them with plain SQL ("most common top driver in decile 10").

Run on every new gold partition (Airflow task ``score_partition``) and for all partitions after a
champion change.

Usage:
    python -m loansight_ai.models.score_batch                 # all partitions, champion model
    python -m loansight_ai.models.score_batch --quarters 2020Q1
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from loansight_ai.config import get_settings
from loansight_ai.models import registry
from loansight_ai.models.model import LoanDefaultModel

log = logging.getLogger(__name__)
TOP_K = 3


def score_frame(model: LoanDefaultModel, df: pd.DataFrame) -> pd.DataFrame:
    pred = model.predict(df)
    _, contrib = model.contributions(df)
    order = np.argsort(-np.abs(contrib), axis=1)[:, :TOP_K]
    feats = np.asarray(model.features)
    out = pd.DataFrame(
        {
            "loan_id": df.loan_id.to_numpy(),
            "acquisition_quarter": df.acquisition_quarter.to_numpy(),
            "model_version": model.model_version,
            "pd_raw": pred.pd_raw.round(6).to_numpy(),
            "pd_calibrated": pred.pd_calibrated.round(6).to_numpy(),
            "risk_decile": pred.risk_decile.astype("int16").to_numpy(),
        }
    )
    rows = np.arange(len(df))[:, None]
    top_contrib = contrib[rows, order]
    for k in range(TOP_K):
        out[f"driver_{k + 1}_feature"] = feats[order[:, k]]
        out[f"driver_{k + 1}_logodds"] = top_contrib[:, k].round(4)
    out["scored_at"] = pd.Timestamp(datetime.now(UTC)).tz_localize(None)
    return out


def score_partitions(
    gold_dir: Path, model: LoanDefaultModel, quarters: list[str] | None = None
) -> list[dict]:
    parts = sorted((gold_dir / "loan_features").glob("acq_year=*/acq_quarter=*"))
    results = []
    for part in parts:
        if part.name.endswith(".tmp"):
            continue
        quarter = part.parent.name.split("=")[1] + part.name.split("=")[1]
        if quarters and quarter not in quarters:
            continue
        df = pd.read_parquet(part / "part-0.parquet")
        scores = score_frame(model, df)
        dest = gold_dir / "loan_scores" / part.parent.name / part.name
        tmp = dest.with_name(dest.name + ".tmp")
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        scores.to_parquet(tmp / "part-0.parquet", index=False)
        summary = {
            "acquisition_quarter": quarter,
            "model_version": model.model_version,
            "loans": len(scores),
            "mean_pd_calibrated": float(scores.pd_calibrated.mean()),
            "decile_counts": scores.risk_decile.value_counts().sort_index().to_dict(),
            "unknown_categories": model.design.unknown_categories(df),
            "scored_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        (tmp / "manifest.json").write_text(json.dumps(summary, indent=2, default=int))
        if dest.exists():
            shutil.rmtree(dest)
        tmp.rename(dest)
        results.append(summary)
        log.info(
            "%s: scored %s loans, mean PD %.2f%%",
            quarter,
            f"{len(scores):,}",
            100 * summary["mean_pd_calibrated"],
        )
    if not results:
        raise FileNotFoundError(f"no gold partitions matched {quarters} in {gold_dir}")
    return results


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    s = get_settings()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--quarters", nargs="*", default=None)
    p.add_argument("--model-version", default=None, help="default: champion")
    a = p.parse_args(argv)
    model = (
        LoanDefaultModel.load(s.models_dir / a.model_version)
        if a.model_version
        else registry.load_champion(s.models_dir)
    )
    score_partitions(s.gold_dir, model, a.quarters)


if __name__ == "__main__":
    main()
