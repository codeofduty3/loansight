"""The payment-trouble model: inputs, one fit, calibration, the JSON file and scoring.

The design is `L_trouble_v2`'s inputs (docs/model.md 4). A model is fit on all of them or on a subset
(:data:`SPECS`). The default, :data:`DEFAULT_MODEL`, is ``L43``: `L_trouble_v2` cut to the 43 columns the
lasso stability check kept on the 20% sample (``risk/analysis/lasso_stability/``), chosen by R4 on the
loans outside the sample (docs/evaluation.md, "Design check").

docs/model.md Sections 4 and 7.1. The inputs are built from ``gold.loan_snapshots`` columns plus the
loan's ``tier`` (``rules.py``), so the same code runs on the gold Parquet files in the pipeline and on
DataFrames in tests and analyses.

A fit is ``SimpleImputer(median) -> StandardScaler -> LogisticRegression(max_iter=3000)`` for each
``C`` in :data:`C_VALUES`; the one with the best PR-AUC on the held-out release's tiers 1, 2 and 4
is kept. Platt scaling on the model's log-odds, fit on the held-out release's payment-trouble loans,
gives the calibrated probability; it does not change the order.

The fitted model is saved as JSON (no pickle): the column names, the category levels seen in
training, the medians, means and scales, the coefficients and the two Platt parameters.
:class:`Model` scores with numpy only, so loading a model cannot run code and does not depend on
the scikit-learn version. Each loan's ``top_drivers`` are the three largest coefficient ×
standardized value terms, summed per ``gold.loan_snapshots`` column (all of ``property_state``'s
one-hot columns count as one driver); the terms plus the intercept equal the log-odds exactly.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from collections.abc import Iterable

MODEL_NAME = "L_trouble_v2"
FORMAT = "loansight-logreg-1"
C_VALUES = (0.01, 0.1, 1.0)
MAX_ITER = 3000
JUDGED_TIERS = (1, 2, 4)  # C choice and champion check (docs/model.md 7.1, 7.2)
MODEL_FILE = "model.json"
# A standardized design column whose spread within a tier is at most this is constant there (the
# tier's loans share one value, up to floating-point error): it is left out of that tier's drivers.
CONSTANT_TOL = 1e-9

# Numeric inputs: model input name -> the gold.loan_snapshots column it comes from (docs/model.md
# 4.1, 4.2 and 4.2.1). The driver of an input is its gold column, so the agents can label it with the
# loan's own value.
_NUMERIC: dict[str, str] = {
    # 4.1 Origination
    "min_score": "credit_score",
    "has_cob": "has_co_borrower",
    "n_borrowers": "num_borrowers",
    "dti": "dti",
    "ltv": "orig_ltv",
    "cltv": "orig_cltv",
    "orig_rate": "orig_interest_rate",
    "log_upb": "orig_upb",
    "term": "orig_loan_term",
    "mi_pct": "mi_pct",
    "high_balance": "high_balance",
    # 4.2 Behavior, without the three counts that 4.2.1 turns into bands
    "dq1": "months_delinquent_now",
    "dq2": "months_delinquent_now",
    "forb_now": "in_forbearance_now",
    "forb_6m": "forbearance_6m",
    "ever_forb": "ever_forbearance_3y",
    "months_since_forb": "months_since_forbearance",
    "modified": "modified",
    "age": "loan_age",
    "rate_change": "rate_change",
    "ever_late": "ever_late_3y",
    # 4.2.1 The six changes: new columns, LTV today and the tier-1 terms
    "consec_late": "consec_late",
    "worst_dq_12m": "worst_dq_12m",
    "cures_36m": "cures_36m",
    "forb_months_12m": "forb_months_12m",
    "ltv_now": "orig_ltv",
    "t1_forb": "in_forbearance_now",
    "t1_score": "credit_score",
}

# 4.2.1 change 1: bands in place of straight-line counts. (gold column, band edges, band labels);
# a value v falls in the band whose (low, high] holds it.
_BANDS: dict[str, tuple[str, tuple[int, ...], tuple[str, ...]]] = {
    "late12": ("late_months_12m", (-1, 0, 1, 2, 3, 10**6), ("0", "1", "2", "3", "4+")),
    "late6": ("late_months_6m", (-1, 0, 1, 2, 10**6), ("0", "1", "2", "3+")),
    "since_late": (
        "months_since_last_late",
        (-1, 0, 3, 6, 12, 35, 36),
        ("0", "1-3", "4-6", "7-12", "13-35", "none"),
    ),
}

# Categorical inputs (one-hot on the levels seen in training; an unseen code is all zeros), by gold
# column: 4.1's seven and 4.2.1's servicer.
CATEGORICAL = (
    "loan_purpose",
    "occupancy_status",
    "property_type",
    "channel",
    "first_time_homebuyer",
    "special_eligibility",
    "property_state",
    "servicer",
)

# L43: the 43 design columns kept in >= 80% of the lasso half-samples (risk/analysis/lasso_stability/
# lasso_columns.csv, freq_half >= 0.8), in this package's column names. The script numbered servicers
# in name order over the sample files; svc_17 ... svc_99 are the nine servicers named here.
L43_COLUMNS: tuple[str, ...] = (
    *("min_score", "has_cob", "n_borrowers", "dti", "cltv", "orig_rate", "log_upb", "term", "mi_pct"),
    *("dq2", "forb_now", "age", "rate_change", "worst_dq_12m", "cures_36m", "forb_months_12m"),
    *("t1_forb", "t1_score"),
    *("late12=0", "late12=1", "late12=4+", "late6=0", "late6=2", "late6=3+"),
    *("since_late=0", "since_late=4-6", "since_late=7-12", "tier=1"),
    *("loan_purpose=C", "loan_purpose=R", "occupancy_status=P"),
    *("first_time_homebuyer=N", "first_time_homebuyer=Y", "property_state=VA"),
    "servicer=CrossCountry Mortgage, LLC",
    "servicer=JPMorgan Chase Bank, NA",
    "servicer=Matrix Financial Services Corporation",
    "servicer=Nationstar Mortgage LLC",
    "servicer=PennyMac Corp.",
    "servicer=Pingora Loan Servicing, LLC",
    "servicer=Rocket Mortgage, LLC",
    "servicer=United Wholesale Mortgage, LLC",
    "servicer=Wells Fargo Bank, N.A.",
)

# Model specifications: name -> the design columns it keeps (None: all of them).
SPECS: dict[str, tuple[str, ...] | None] = {MODEL_NAME: None, "L43": L43_COLUMNS}

# The spec the pipeline fits: R4 (2026-12-14) kept L43, whose first 50s held 1,481 defaults against
# 1,468 for L_trouble_v2 on the loans outside the sample.
DEFAULT_MODEL = "L43"

# Columns the model reads: gold.loan_snapshots columns plus tier from loan_flags.
INPUT_COLUMNS = tuple(dict.fromkeys([*_NUMERIC.values(), *(b[0] for b in _BANDS.values()), *CATEGORICAL]))
NEEDS = (*INPUT_COLUMNS, "orig_interest_rate", "orig_loan_term", "loan_age", "tier")


def _num(s: pd.Series) -> np.ndarray:
    """A numeric or true/false column as float64, missing as NaN."""
    if s.dtype == object or str(s.dtype) in ("bool", "boolean"):
        s = s.map(lambda v: np.nan if v is None or v is pd.NA else float(v))
    return pd.to_numeric(s, errors="coerce").astype("float64").to_numpy()


def ltv_now(df: pd.DataFrame) -> np.ndarray:
    """Original LTV times the scheduled balance share of a fixed-rate loan at its age (4.2.1, change 5)."""
    r = _num(df["orig_interest_rate"]) / 1200
    n = _num(df["orig_loan_term"])
    a = np.minimum(np.clip(_num(df["loan_age"]), 0, None), n)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        grow_n, grow_a = (1 + r) ** n, (1 + r) ** a
        share = np.where(r > 0, (grow_n - grow_a) / (grow_n - 1), 1 - a / n)
    return _num(df["orig_ltv"]) * share


def _numeric_frame(df: pd.DataFrame) -> dict[str, np.ndarray]:
    dq = _num(df["months_delinquent_now"])
    score = _num(df["credit_score"])
    tier1 = (_num(df["tier"]) == 1).astype("float64")
    forb_now = _num(df["in_forbearance_now"])
    x = {
        "min_score": score,
        "has_cob": _num(df["has_co_borrower"]),
        "n_borrowers": _num(df["num_borrowers"]),
        "dti": _num(df["dti"]),
        "ltv": _num(df["orig_ltv"]),
        "cltv": _num(df["orig_cltv"]),
        "orig_rate": _num(df["orig_interest_rate"]),
        "log_upb": np.log(_num(df["orig_upb"])),
        "term": _num(df["orig_loan_term"]),
        "mi_pct": np.nan_to_num(_num(df["mi_pct"]), nan=0.0),
        "high_balance": _num(df["high_balance"]),
        "dq1": (dq == 1).astype("float64"),
        "dq2": (dq == 2).astype("float64"),
        "forb_now": forb_now,
        "forb_6m": _num(df["forbearance_6m"]),
        "ever_forb": _num(df["ever_forbearance_3y"]),
        "months_since_forb": _num(df["months_since_forbearance"]),
        "modified": _num(df["modified"]),
        "age": _num(df["loan_age"]),
        "rate_change": _num(df["rate_change"]),
        "ever_late": _num(df["ever_late_3y"]),
        "consec_late": _num(df["consec_late"]),
        "worst_dq_12m": _num(df["worst_dq_12m"]),
        "cures_36m": _num(df["cures_36m"]),
        "forb_months_12m": _num(df["forb_months_12m"]),
        "ltv_now": ltv_now(df),
        "t1_forb": tier1 * forb_now,
        "t1_score": tier1 * np.nan_to_num((score - 700) / 100, nan=0.0),
    }
    assert list(x) == list(_NUMERIC)
    return x


def _band(values: np.ndarray, edges: tuple[int, ...], labels: tuple[str, ...]) -> np.ndarray:
    """Band label per value; a missing value counts as the lowest band's 0, as tested in issue #22."""
    v = np.nan_to_num(values, nan=0.0)
    idx = np.searchsorted(np.asarray(edges[1:], dtype="float64"), v, side="left")
    return np.asarray(labels, dtype=object)[np.clip(idx, 0, len(labels) - 1)]


def _as_level(s: pd.Series) -> pd.Series:
    """Category codes as text, so a level saved to JSON compares equal after loading."""
    return s.astype("object").where(s.notna()).map(lambda v: None if v is None else str(v))


def training_levels(df: pd.DataFrame) -> dict[str, list[str]]:
    """The category levels seen in the training rows, sorted, per categorical input."""
    return {c: sorted(_as_level(df[c]).dropna().unique().tolist()) for c in CATEGORICAL}


def columns_for(levels: dict[str, list[str]]) -> list[tuple[str, str]]:
    """(design column, gold column) for every column of the design matrix, in order."""
    cols = list(_NUMERIC.items())
    for prefix, (gold, _, labels) in _BANDS.items():
        cols += [(f"{prefix}={lab}", gold) for lab in labels]
    cols += [(f"tier={t}", "tier") for t in (1, 2, 3, 4)]
    for c in CATEGORICAL:
        cols += [(f"{c}={lev}", c) for lev in levels[c]]
    return cols


def with_kept_levels(levels: dict[str, list[str]], keep: Iterable[str]) -> dict[str, list[str]]:
    """``levels`` plus any category level ``keep`` names, so a kept column exists (all zeros if unseen)."""
    out = {c: list(v) for c, v in levels.items()}
    for name in keep:
        gold, sep, lev = name.partition("=")
        if sep and gold in out and lev not in out[gold]:
            out[gold] = sorted([*out[gold], lev])
    return out


def column_index(levels: dict[str, list[str]], columns: Iterable[str]) -> np.ndarray | None:
    """Positions of ``columns`` in the full design for ``levels``; None when they are the full design."""
    full = [c for c, _ in columns_for(levels)]
    columns = list(columns)
    if columns == full:
        return None
    pos = {c: i for i, c in enumerate(full)}
    unknown = [c for c in columns if c not in pos]
    if unknown:
        raise ValueError(f"not design columns: {unknown}")
    return np.asarray([pos[c] for c in columns])


def design_matrix(df: pd.DataFrame, levels: dict[str, list[str]]) -> np.ndarray:
    """The `L_trouble_v2` inputs for each row of ``df`` (gold columns plus ``tier``), as float64.

    Missing numeric values stay NaN for the imputer. Bands, tier and categories are 0/1 columns;
    a category level not in ``levels`` is all zeros.
    """
    missing = sorted(set(NEEDS) - set(df.columns))
    if missing:
        raise ValueError(f"rows lack columns the model needs: {missing}")
    parts = list(_numeric_frame(df).values())
    for _, (gold, edges, labels) in _BANDS.items():
        b = _band(_num(df[gold]), edges, labels)
        parts += [(b == lab).astype("float64") for lab in labels]
    tier = _num(df["tier"])
    parts += [(tier == t).astype("float64") for t in (1, 2, 3, 4)]
    for c in CATEGORICAL:
        v = _as_level(df[c]).to_numpy()
        parts += [(v == lev).astype("float64") for lev in levels[c]]
    return np.column_stack(parts) if len(df) else np.empty((0, len(parts)))


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-z))


def platt(logit: np.ndarray, y: np.ndarray, iters: int = 100) -> tuple[float, float]:
    """Platt scaling: (a, b) maximizing the likelihood of y ~ sigmoid(a · logit + b), by Newton's method."""
    x = np.column_stack([logit, np.ones_like(logit)])
    w = np.array([1.0, 0.0])
    for _ in range(iters):
        p = _sigmoid(x @ w)
        grad = x.T @ (y - p)
        hess = (x * (p * (1 - p))[:, None]).T @ x + 1e-9 * np.eye(2)
        step = np.linalg.solve(hess, grad)
        w = w + step
        if np.abs(step).max() < 1e-10:
            break
    return float(w[0]), float(w[1])


def top_defaults(p: np.ndarray, y: np.ndarray, loan_ids: np.ndarray, k: int) -> int:
    """Defaults among the k highest ``p``, ties by loan ID."""
    if k <= 0 or len(p) == 0:
        return 0
    order = pd.DataFrame({"p": -np.asarray(p), "id": np.asarray(loan_ids, dtype=str)}).sort_values(
        ["p", "id"], kind="stable"
    )
    return int(np.asarray(y)[order.index[:k]].sum())


def judged_top_defaults(p: np.ndarray, rows: pd.DataFrame, frac: float = 0.10) -> int:
    """Defaults in the top ``frac`` of each of tiers 1, 2 and 4 by ``p``, summed (rule 1)."""
    tier, y, ids = rows["tier"].to_numpy(), rows["y"].to_numpy(), rows["loan_id"].astype(str).to_numpy()
    total = 0
    for t in JUDGED_TIERS:
        m = tier == t
        total += top_defaults(p[m], y[m], ids[m], round(frac * int(m.sum())))
    return total


@dataclass
class Model:
    """A fitted model, scored with numpy. ``to_json`` / ``from_json`` round-trip it exactly.

    ``columns`` are the design columns it uses: all of :func:`columns_for` for `L_trouble_v2`, a
    subset of them for a spec like ``L43``.
    """

    model_version: str
    columns: list[str]
    drivers: list[str]  # gold column of each design column
    levels: dict[str, list[str]]
    medians: list[float]
    means: list[float]
    scales: list[float]
    coef: list[float]
    intercept: float
    c_value: float
    calib_a: float
    calib_b: float
    release: str
    holdout_release: str
    train_releases: list[str]
    name: str = MODEL_NAME
    format: str = FORMAT
    extra: dict[str, Any] = field(default_factory=dict)

    # ---- scoring
    def _z(self, df: pd.DataFrame) -> np.ndarray:
        x = design_matrix(df, self.levels)
        idx = column_index(self.levels, self.columns)
        if idx is not None:
            x = x[:, idx]
        x = np.where(np.isnan(x), np.asarray(self.medians), x)
        return (x - np.asarray(self.means)) / np.asarray(self.scales)

    def logit(self, df: pd.DataFrame) -> np.ndarray:
        return self._z(df) @ np.asarray(self.coef) + self.intercept

    def pd_raw(self, df: pd.DataFrame) -> np.ndarray:
        return _sigmoid(self.logit(df))

    def calibrate(self, logit: np.ndarray) -> np.ndarray:
        return _sigmoid(self.calib_a * logit + self.calib_b)

    def contributions(self, df: pd.DataFrame) -> tuple[list[str], np.ndarray]:
        """Coefficient × standardized value, summed per gold column: (columns, rows × columns).

        The row sums plus the intercept equal :meth:`logit`.
        """
        terms = self._z(df) * np.asarray(self.coef)
        groups = list(dict.fromkeys(self.drivers))
        index = {g: i for i, g in enumerate(groups)}
        member = np.zeros((len(self.drivers), len(groups)))
        member[np.arange(len(self.drivers)), [index[g] for g in self.drivers]] = 1.0
        return groups, terms @ member

    def varying_contributions(self, df: pd.DataFrame) -> tuple[list[str], np.ndarray]:
        """As :meth:`contributions`, but a design column that is the same for every loan in the row's
        tier (on ``df``) contributes 0 for those rows, so it cannot be a driver of a loan in that tier.

        The model is unchanged: this only leaves those terms out of the drivers. A tier with one loan
        has no varying column, so every term is 0 for it.
        """
        z = self._z(df)
        coef = np.asarray(self.coef)
        keep = np.ones(z.shape, dtype=bool)
        tier = _num(df["tier"])
        for t in np.unique(tier[~np.isnan(tier)]):
            rows = tier == t
            keep[rows] = z[rows].std(axis=0) > CONSTANT_TOL
        terms = z * coef * keep
        groups = list(dict.fromkeys(self.drivers))
        index = {g: i for i, g in enumerate(groups)}
        member = np.zeros((len(self.drivers), len(groups)))
        member[np.arange(len(self.drivers)), [index[g] for g in self.drivers]] = 1.0
        return groups, terms @ member

    def top_drivers(
        self, df: pd.DataFrame, n: int = 3, *, varying_in_tier: bool = False
    ) -> list[list[dict[str, Any]]]:
        """The ``n`` largest contributions per row, largest first (positive raises the probability).

        With ``varying_in_tier``, terms that are constant within the row's tier are left out first
        (:meth:`varying_contributions`), so a loan's drivers are the terms that vary in its tier.
        """
        groups, c = self.varying_contributions(df) if varying_in_tier else self.contributions(df)
        out = []
        for row in c:
            idx = np.argsort(-row, kind="stable")[:n]
            if varying_in_tier:  # a term left out is 0: never pad the list with it
                idx = [i for i in idx if row[i] != 0.0]
            out.append([{"feature": groups[i], "contribution": float(row[i])} for i in idx])
        return out

    # ---- JSON
    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=1, allow_nan=False)

    @classmethod
    def from_json(cls, text: str) -> Model:
        data = json.loads(text)
        if data.get("format") != FORMAT:
            raise ValueError(f"not a {FORMAT} model file: format {data.get('format')!r}")
        return cls(**data)

    def save(self, directory: Path | str) -> Path:
        """Write ``{directory}/model.json`` and return its path."""
        path = Path(directory) / MODEL_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.to_json())
        return path

    @classmethod
    def load(cls, path: Path | str) -> Model:
        """Read a ``model.json`` file, or the one in a model directory."""
        p = Path(path)
        return cls.from_json((p / MODEL_FILE if p.is_dir() else p).read_text())


def fit(
    train: pd.DataFrame,
    holdout: pd.DataFrame,
    *,
    model_version: str,
    release: str,
    holdout_release: str,
    train_releases: list[str],
    c_values: tuple[float, ...] = C_VALUES,
    name: str = DEFAULT_MODEL,
) -> tuple[Model, dict[str, Any]]:
    """Fit on ``train``, choose C and calibrate on ``holdout`` (docs/model.md 7.1, steps 1-4).

    ``name`` picks the spec in :data:`SPECS`: ``L43`` (the default) uses the 43 design columns the lasso
    check kept, `L_trouble_v2` every design column. A kept category level not seen in training is a
    column of zeros.

    Both frames are payment-trouble loan-releases with gold columns, ``tier`` and ``y`` (0/1). C is
    chosen by PR-AUC on the held-out loans in tiers 1, 2 and 4; Platt scaling is fit on every
    held-out row. Returns the model and the held-out metrics: PR-AUC, the mean probability before and
    after calibration, the actual default rate and the Brier score before and after calibration.
    """
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import average_precision_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if train["y"].nunique() < 2:
        raise ValueError("training rows need both defaults and non-defaults")
    if name not in SPECS:
        raise ValueError(f"unknown model spec {name!r}; known: {sorted(SPECS)}")
    keep = SPECS[name]
    levels = training_levels(train)
    if keep is not None:
        levels = with_kept_levels(levels, keep)
    cols = columns_for(levels)
    if keep is not None:
        idx = column_index(levels, keep)
        cols = [cols[i] for i in idx]
    else:
        idx = None
    xtr = design_matrix(train, levels)
    xh = design_matrix(holdout, levels)
    if idx is not None:
        xtr, xh = xtr[:, idx], xh[:, idx]
    ytr = train["y"].to_numpy().astype(int)
    judged = holdout["tier"].isin(JUDGED_TIERS).to_numpy()
    yh = holdout["y"].to_numpy().astype(int)

    best = None
    for c in c_values:
        pipe = make_pipeline(
            SimpleImputer(strategy="median", keep_empty_features=True),
            StandardScaler(),
            LogisticRegression(C=c, max_iter=MAX_ITER),
        ).fit(xtr, ytr)
        ap = float(average_precision_score(yh[judged], pipe.predict_proba(xh[judged])[:, 1]))
        if best is None or ap > best[0]:
            best = (ap, c, pipe)
    pr_auc, c_value, pipe = best
    imputer, scaler, lr = pipe.steps[0][1], pipe.steps[1][1], pipe.steps[2][1]
    model = Model(
        model_version=model_version,
        columns=[c for c, _ in cols],
        drivers=[g for _, g in cols],
        levels=levels,
        medians=[float(v) for v in imputer.statistics_],
        means=[float(v) for v in scaler.mean_],
        scales=[float(v) for v in scaler.scale_],
        coef=[float(v) for v in lr.coef_[0]],
        intercept=float(lr.intercept_[0]),
        c_value=float(c_value),
        calib_a=1.0,
        calib_b=0.0,
        release=release,
        holdout_release=holdout_release,
        train_releases=list(train_releases),
        name=name,
    )
    logit_h = model.logit(holdout)
    model.calib_a, model.calib_b = platt(logit_h, yh.astype("float64"))
    raw, cal = _sigmoid(logit_h), model.calibrate(logit_h)
    metrics = {
        "holdout_pr_auc": pr_auc,
        "calib_mean_pred_raw": float(raw.mean()),
        "calib_mean_pred": float(cal.mean()),
        "calib_actual": float(yh.mean()),
        "brier_raw": float(np.mean((raw - yh) ** 2)),
        "brier_calibrated": float(np.mean((cal - yh) ** 2)),
        "holdout_rows": len(holdout),
    }
    return model, metrics
