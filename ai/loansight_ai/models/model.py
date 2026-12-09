"""Default model artifact and inference (contract C2).

The model is an L2 logistic regression on standardized features. Everything needed to score
is stored as JSON (no pickle): imputation medians, category lists, per-column mean/std,
coefficients, intercept, Platt calibration (a, b) and risk-decile cut points. Inference is pure
numpy, so serving is independent of the scikit-learn version used for training and loading an
artifact can never execute code.

Driver decomposition (exact, unit-tested):
    z_j            = (x_j - mean_j) / std_j                     (x_j after imputation / one-hot)
    contrib_j      = coef_j * z_j                               (log-odds vs. an average training loan)
    contrib_f      = sum of contrib_j over the columns of feature f (one-hot columns grouped)
    logit_raw      = intercept + sum_f contrib_f
    pd_raw         = sigmoid(logit_raw)
    pd_calibrated  = sigmoid(a * logit_raw + b)                 (Platt scaling on a held-out vintage)
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from loansight_ai.contracts import CATEGORICAL_FEATURES, FEATURE_LABELS, NUMERIC_FEATURES, NUMERIC_RANGES

MISSING = "MISSING"


def sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


@dataclass
class Design:
    """Learned preprocessing: numeric median imputation, one-hot categories, standardization."""

    numeric: list[str]
    categorical: list[str]
    medians: dict[str, float]
    categories: dict[str, list[str]]
    columns: list[str] = field(default_factory=list)  # expanded column names
    column_feature: list[str] = field(default_factory=list)  # source feature of each column
    mean: list[float] = field(default_factory=list)
    std: list[float] = field(default_factory=list)
    modes: dict[str, str] = field(default_factory=dict)  # most frequent training category

    @classmethod
    def fit(
        cls, df: pd.DataFrame, numeric: list[str] | None = None, categorical: list[str] | None = None
    ) -> Design:
        numeric = numeric or NUMERIC_FEATURES
        categorical = categorical or CATEGORICAL_FEATURES
        medians = {c: float(pd.to_numeric(df[c], errors="coerce").median()) for c in numeric}
        categories = {c: sorted(_cat(df[c]).unique().tolist()) for c in categorical}
        modes = {c: str(_cat(df[c]).mode().iloc[0]) for c in categorical}
        d = cls(numeric, categorical, medians, categories, modes=modes)
        d.columns = list(numeric) + [f"{c}={v}" for c in categorical for v in categories[c]]
        d.column_feature = list(numeric) + [c for c in categorical for _ in categories[c]]
        x = d._expand(df)
        mean = x.mean(axis=0)
        std = x.std(axis=0)
        std[std == 0] = 1.0  # constant columns contribute nothing
        d.mean, d.std = mean.tolist(), std.tolist()
        return d

    def _expand(self, df: pd.DataFrame) -> np.ndarray:
        parts = []
        for c in self.numeric:
            parts.append(pd.to_numeric(df[c], errors="coerce").fillna(self.medians[c]).to_numpy(float))
        for c in self.categorical:
            v = _cat(df[c]).to_numpy()
            for cat in self.categories[c]:
                parts.append((v == cat).astype(float))
        return np.column_stack(parts) if parts else np.empty((len(df), 0))

    def transform(self, df: pd.DataFrame) -> np.ndarray:
        return (self._expand(df) - np.asarray(self.mean)) / np.asarray(self.std)

    def unknown_categories(self, df: pd.DataFrame) -> dict[str, int]:
        """Count values never seen in training (they get all-zero one-hot columns)."""
        return {c: int((~_cat(df[c]).isin(self.categories[c])).sum()) for c in self.categorical}


def _cat(s: pd.Series) -> pd.Series:
    return s.astype("string").str.strip().fillna(MISSING).replace("", MISSING).astype(str)


@dataclass
class LoanDefaultModel:
    model_version: str
    label: str  # "conditional" | "unconditional"
    design: Design
    coef: list[float]
    intercept: float
    calib_a: float = 1.0
    calib_b: float = 0.0
    decile_cutpoints: list[float] = field(default_factory=list)  # 9 ascending pd_calibrated cut points
    train_base_rate: float = 0.0
    reference_base_rate: float = 0.0  # observed default rate on the calibration/reference vintage
    metadata: dict[str, Any] = field(default_factory=dict)

    # ---------------------------------------------------------------- inference
    def contributions(self, df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        """Return (logit_raw [n], per-feature contributions [n, n_features])."""
        z = self.design.transform(df)
        col_contrib = z * np.asarray(self.coef)
        feats = self.features
        group = np.zeros((len(self.design.columns), len(feats)))
        idx = {f: i for i, f in enumerate(feats)}
        for j, f in enumerate(self.design.column_feature):
            group[j, idx[f]] = 1.0
        feat_contrib = col_contrib @ group
        logit = self.intercept + feat_contrib.sum(axis=1)
        return logit, feat_contrib

    def predict(self, df: pd.DataFrame) -> pd.DataFrame:
        logit, _ = self.contributions(df)
        pd_cal = sigmoid(self.calib_a * logit + self.calib_b)
        return pd.DataFrame(
            {
                "pd_raw": sigmoid(logit),
                "pd_calibrated": pd_cal,
                "risk_decile": self.decile(pd_cal),
            },
            index=df.index,
        )

    def decile(self, pd_cal: np.ndarray) -> np.ndarray:
        if not self.decile_cutpoints:
            return np.full(len(pd_cal), 0, dtype=int)
        return np.searchsorted(np.asarray(self.decile_cutpoints), pd_cal, side="right") + 1

    def explain(self, df: pd.DataFrame, top_k: int = 3) -> list[list[dict[str, Any]]]:
        """Top-k drivers per row, by absolute contribution to the raw log-odds."""
        _, contrib = self.contributions(df)
        feats = self.features
        out = []
        records = df.to_dict("records")
        for i in range(len(df)):
            order = np.argsort(-np.abs(contrib[i]))[:top_k]
            out.append(
                [self._driver(feats[j], records[i].get(feats[j]), float(contrib[i, j])) for j in order]
            )
        return out

    def _driver(self, feature: str, value: Any, contribution: float) -> dict[str, Any]:
        if isinstance(value, float) and np.isnan(value):
            value = None
        return {
            "feature": feature,
            "label": FEATURE_LABELS.get(feature, feature),
            "value": value if not isinstance(value, np.generic) else value.item(),
            "reference": self.design.medians.get(feature),  # typical (median) training value
            "contribution_logodds": round(contribution, 4),
            "direction": "increases_risk" if contribution > 0 else "decreases_risk",
        }

    # ---------------------------------------------------------------- properties
    @property
    def features(self) -> list[str]:
        return list(self.design.numeric) + list(self.design.categorical)

    def coefficient_table(self) -> list[dict[str, Any]]:
        return [
            {"column": c, "feature": f, "coef_per_sd": round(b, 5)}
            for c, f, b in zip(self.design.columns, self.design.column_feature, self.coef, strict=True)
        ]

    def feature_spec(self) -> dict[str, Any]:
        """Human-readable spec used by the API for request validation (contract C2)."""
        return {
            "model_version": self.model_version,
            "label": self.label,
            "numeric": {
                c: {
                    "min": NUMERIC_RANGES[c].lo,
                    "max": NUMERIC_RANGES[c].hi,
                    "median": self.design.medians[c],
                }
                for c in self.design.numeric
            },
            "categorical": {
                c: {
                    "allowed": [v for v in self.design.categories[c] if v != MISSING],
                    "mode": self.design.modes.get(c),
                }
                for c in self.design.categorical
            },
        }

    # ---------------------------------------------------------------- persistence
    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=1)

    @classmethod
    def from_json(cls, text: str) -> LoanDefaultModel:
        d = json.loads(text)
        d["design"] = Design(**d["design"])
        return cls(**d)

    def save(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "model.json").write_text(self.to_json())
        (directory / "feature_spec.json").write_text(json.dumps(self.feature_spec(), indent=2))

    @classmethod
    def load(cls, directory: Path) -> LoanDefaultModel:
        return cls.from_json((directory / "model.json").read_text())
