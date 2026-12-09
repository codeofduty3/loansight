"""Evaluation metrics for the default model (proposal §5.7)."""

from __future__ import annotations

from typing import Any

import numpy as np
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, roc_auc_score


def top_decile(y: np.ndarray, score: np.ndarray) -> dict[str, float]:
    """Recall and precision when flagging the top 10% of loans by score."""
    k = max(1, round(0.10 * len(y)))
    top = np.argsort(-score, kind="stable")[:k]
    hits = y[top].sum()
    return {
        "top_decile_recall": float(hits / max(1, y.sum())),
        "top_decile_precision": float(hits / k),
        "random_baseline_recall": 0.10,
    }


def calibration_table(y: np.ndarray, p: np.ndarray, bins: int = 10) -> list[dict[str, float]]:
    order = np.argsort(p, kind="stable")
    rows = []
    for i, idx in enumerate(np.array_split(order, bins), start=1):
        if len(idx) == 0:
            continue
        rows.append(
            {
                "bin": i,
                "n": len(idx),
                "mean_predicted": float(p[idx].mean()),
                "observed_rate": float(y[idx].mean()),
            }
        )
    return rows


def evaluate(
    y: np.ndarray, p_raw: np.ndarray, p_cal: np.ndarray, groups: np.ndarray | None = None
) -> dict[str, Any]:
    y = np.asarray(y).astype(int)
    if y.min() == y.max():
        raise ValueError("evaluation set has a single class; AUC is undefined")
    out: dict[str, Any] = {
        "n": len(y),
        "defaults": int(y.sum()),
        "base_rate": float(y.mean()),
        "roc_auc": float(roc_auc_score(y, p_cal)),
        "pr_auc": float(average_precision_score(y, p_cal)),
        "brier_raw": float(brier_score_loss(y, p_raw)),
        "brier_calibrated": float(brier_score_loss(y, p_cal)),
        "log_loss_raw": float(log_loss(y, np.clip(p_raw, 1e-7, 1 - 1e-7))),
        "log_loss_calibrated": float(log_loss(y, np.clip(p_cal, 1e-7, 1 - 1e-7))),
        "mean_pd_raw": float(p_raw.mean()),
        "mean_pd_calibrated": float(p_cal.mean()),
        **top_decile(y, p_cal),
        "calibration": calibration_table(y, p_cal),
    }
    if groups is not None:
        by = {}
        for g in sorted(set(groups)):
            m = groups == g
            if y[m].min() != y[m].max():
                by[str(g)] = {
                    "n": int(m.sum()),
                    "base_rate": float(y[m].mean()),
                    "roc_auc": float(roc_auc_score(y[m], p_cal[m])),
                }
        out["by_group"] = by
    return out
