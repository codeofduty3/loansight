"""Retraining each release, the champion check, the order check and scoring (docs/model.md 7.2, 8).

At release R (``"YYYY-MM"``):

1. The held-out release is R − 12 months, the latest with a complete outcome; the training releases
   are the 8 before it. :func:`holdout_for` and :func:`training_releases`.
2. :func:`retrain` fits the model (``L43`` by default) on every payment-trouble (R9) loan-release of
   the training releases (``model.fit``), chooses C and calibrates on the held-out release.
3. Champion check (decision rule 1): the refit replaces the model in use only if its top 10% of
   tiers 1, 2 and 4 on the held-out release holds at least as many defaults. With no model in use,
   the refit is promoted.
4. Order check (decision rule 2): on the held-out release, defaults in each tier's first
   ``queue_size`` (50) by the model in use and by the r2 rule order. :func:`order_sources` picks a
   tier's order at R: the model if, over the latest 4 order checks, its first 50 held more defaults
   than the rule's; otherwise, or on a tie, the rule.
5. :func:`retrain` returns the ``gold.model_registry`` row; :func:`score_trouble_loans` writes
   ``gold.loan_scores`` for every R9 loan of R with the model in use.

Inputs are ``gold.loan_snapshots`` and ``gold.loan_outcomes``, given as DataFrames or as anything
DuckDB can select from (a table or view name, or ``read_parquet('…/*.parquet',
hive_partitioning = true)``), so only the R9 rows of the releases needed are loaded. No Airflow,
S3 or file layout here: the pipeline (D7) reads and writes the files.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

import duckdb
import numpy as np
import pandas as pd

from loansight_common.releases import format_release, parse_release, previous_release
from loansight_common.schemas import LOAN_SCORES, MODEL_REGISTRY, TIERS
from loansight_risk import model as m
from loansight_risk import rules

if TYPE_CHECKING:
    from collections.abc import Iterable

TRAIN_RELEASES = 8
HOLDOUT_LAG_QUARTERS = 4  # R − 12 months: the latest release with a complete 12-month outcome
QUEUE_SIZE = 50  # review_queue_size: the order check compares each tier's first 50
ORDER_WINDOW = 4  # order checks summed per tier (this release's and the 3 before)
CHAMPION_FRAC = 0.10


# ------------------------------------------------------------------------------------ releases


def _back(release: str, quarters: int) -> str:
    for _ in range(quarters):
        release = previous_release(release)
    return release


def holdout_for(release: str) -> str:
    """The held-out release for R: R − 12 months."""
    return _back(release, HOLDOUT_LAG_QUARTERS)


def training_releases(release: str) -> list[str]:
    """The 8 releases before R's held-out release, oldest first."""
    h = holdout_for(release)
    return [_back(h, k) for k in range(TRAIN_RELEASES, 0, -1)]


def _date(release: str) -> date:
    return parse_release(release)


def _release(value: Any) -> str:
    return format_release(pd.Timestamp(value).date().replace(day=1))


# ------------------------------------------------------------------------------------ rows


def _relation(obj: pd.DataFrame | str, name: str, con: duckdb.DuckDBPyConnection) -> str:
    if isinstance(obj, str):
        return obj
    con.register(name, obj)
    return name


def trouble_rows(
    snapshots: pd.DataFrame | str,
    releases: Iterable[str],
    *,
    outcomes: pd.DataFrame | str | None = None,
    con: duckdb.DuckDBPyConnection | None = None,
) -> pd.DataFrame:
    """Payment-trouble (R9) loan-releases of ``releases``, with gold columns, ``tier`` and ``rule_rank``.

    ``rule_rank`` is the loan's place in its tier under the r2 rule order (1 = first). With
    ``outcomes``, adds ``y`` (``default_next_12m`` as 0/1) and raises unless every row has a
    complete outcome: partial outcomes are never used for training or checks (docs/model.md 7.2).
    """
    con = con if con is not None else duckdb.connect()
    rel = list(releases)
    months = ", ".join(f"DATE '{_date(r).isoformat()}'" for r in rel)
    snap = _relation(snapshots, "_retrain_snapshots", con)
    con.execute(
        f"CREATE OR REPLACE TEMP VIEW _retrain_snap AS SELECT * FROM {snap} WHERE release_month IN ({months})"  # noqa: S608
    )
    ranks = rules.trouble_ranks_sql("_retrain_snap")
    sql = f"""
        WITH r AS ({ranks}),
        k AS (SELECT loan_id, release_month, tier,
                     row_number() OVER (PARTITION BY release_month, tier ORDER BY rank) AS rule_rank
              FROM r)
        SELECT s.*, k.tier, k.rule_rank FROM _retrain_snap s JOIN k USING (loan_id, release_month)"""  # noqa: S608
    if outcomes is not None:
        out = _relation(outcomes, "_retrain_outcomes", con)
        sql = f"""
            WITH t AS ({sql})
            SELECT t.*, o.default_next_12m::INT AS y, o.outcome_status AS _outcome_status
            FROM t LEFT JOIN {out} o USING (loan_id, release_month)"""  # noqa: S608
    df = con.execute(sql + " ORDER BY release_month, loan_id").df()
    if outcomes is not None:
        bad = df["_outcome_status"].ne("complete") | df["y"].isna()
        if bad.any():
            where = sorted({_release(v) for v in df.loc[bad, "release_month"]})
            raise ValueError(f"{int(bad.sum())} payment-trouble rows without a complete outcome in {where}")
        df = df.drop(columns="_outcome_status")
        df["y"] = df["y"].astype(int)
    found = {_release(v) for v in df["release_month"].unique()}
    missing = [r for r in rel if r not in found]
    if missing:
        raise ValueError(f"no payment-trouble loans in releases {missing}: are their snapshots loaded?")
    df["loan_id"] = df["loan_id"].astype(str)
    return df


# ------------------------------------------------------------------------------------ checks


def order_check(
    p: np.ndarray, rows: pd.DataFrame, queue_size: int = QUEUE_SIZE
) -> tuple[list[int], list[int]]:
    """Defaults in each tier's first ``queue_size``, by ``p`` (highest first) and by the rule order.

    Returns two lists, tiers 1, 2, 3 and 4 in that order: (model, rule).
    """
    by_model, by_rule = [], []
    tier, y = rows["tier"].to_numpy(), rows["y"].to_numpy()
    ids, rank = rows["loan_id"].astype(str).to_numpy(), rows["rule_rank"].to_numpy()
    for t in TIERS:
        sel = tier == t
        by_model.append(m.top_defaults(p[sel], y[sel], ids[sel], queue_size))
        by_rule.append(int(y[sel][rank[sel] <= queue_size].sum()))
    return by_model, by_rule


def order_sources(
    registry: pd.DataFrame | list[dict], release: str, window: int = ORDER_WINDOW
) -> dict[int, str]:
    """Each tier's order at ``release``: ``"model"`` or ``"rule"`` (decision rule 2).

    Sums ``order_defaults_model`` and ``order_defaults_rule`` over the latest ``window`` order checks
    up to this release's held-out release (the last retrain per held-out release). A tier uses the
    model only if its sum is higher; with no order check yet, every tier uses the rule.
    """
    reg = pd.DataFrame(registry)
    if reg.empty:
        return dict.fromkeys(TIERS, "rule")
    h = _date(holdout_for(release))
    reg = reg.assign(_h=pd.to_datetime(reg["holdout_release"]).dt.date)
    reg = reg[reg["_h"] <= h].sort_values(["_h", "trained_at"]).groupby("_h").tail(1).tail(window)
    if reg.empty:
        return dict.fromkeys(TIERS, "rule")
    mod = np.sum(np.stack([np.asarray(v, dtype=int) for v in reg["order_defaults_model"]]), axis=0)
    rul = np.sum(np.stack([np.asarray(v, dtype=int) for v in reg["order_defaults_rule"]]), axis=0)
    return {t: ("model" if mod[i] > rul[i] else "rule") for i, t in enumerate(TIERS)}


def next_version(release: str, registry: pd.DataFrame | list[dict] | None) -> str:
    """``{release}_r{n}``: n counts this release's retrains, from 1."""
    reg = pd.DataFrame(registry if registry is not None else [])
    n = 0 if reg.empty else int(reg["model_version"].astype(str).str.startswith(f"{release}_r").sum())
    return f"{release}_r{n + 1}"


# ------------------------------------------------------------------------------------ retrain


@dataclass
class RetrainResult:
    """One retrain: the refit, the model in use after the champion check, and the registry row."""

    refit: m.Model
    in_use: m.Model
    registry_row: dict[str, Any]
    metrics: dict[str, Any]  # held-out metrics of the refit, Brier scores included

    @property
    def promoted(self) -> bool:
        return bool(self.registry_row["promoted"])


def retrain(
    release: str,
    snapshots: pd.DataFrame | str,
    outcomes: pd.DataFrame | str,
    current: m.Model | None = None,
    *,
    registry: pd.DataFrame | list[dict] | None = None,
    con: duckdb.DuckDBPyConnection | None = None,
    queue_size: int = QUEUE_SIZE,
    c_values: tuple[float, ...] = m.C_VALUES,
    artifact_root: str = "models",
    code_commit: str = "",
    trained_at: datetime | None = None,
    model_name: str = m.DEFAULT_MODEL,
) -> RetrainResult:
    """Refit for release R, run the champion and order checks, and build the ``model_registry`` row.

    ``current`` is the model in use before this release (None at the first retrain); ``registry``
    the earlier ``model_registry`` rows, for the version number. ``artifact_root`` is where model
    directories live (``s3://bucket/loansight/models`` in the pipeline): the row's
    ``artifact_path`` is ``{artifact_root}/{model_version}/``. Saving the file is the caller's step
    (``result.refit.save(...)``), and only a promoted refit needs it to score. ``model_name`` picks
    the spec in ``model.SPECS`` (``L43`` by default, or `L_trouble_v2`); ``current`` must be the same.
    """
    if current is not None and current.name != model_name:
        raise ValueError(f"model in use is {current.name}, the refit would be {model_name}")
    con = con if con is not None else duckdb.connect()
    holdout = holdout_for(release)
    train_rel = training_releases(release)
    rows = trouble_rows(snapshots, [*train_rel, holdout], outcomes=outcomes, con=con)
    h_month = pd.Timestamp(_date(holdout))
    is_h = pd.to_datetime(rows["release_month"]) == h_month
    train, held = rows[~is_h].reset_index(drop=True), rows[is_h].reset_index(drop=True)

    version = next_version(release, registry)
    refit, metrics = m.fit(
        train,
        held,
        model_version=version,
        release=release,
        holdout_release=holdout,
        train_releases=train_rel,
        c_values=c_values,
        name=model_name,
    )

    # Champion check (rule 1): top 10% of tiers 1, 2 and 4 on the held-out release.
    refit_top = m.judged_top_defaults(refit.logit(held), held, CHAMPION_FRAC)
    current_top = None if current is None else m.judged_top_defaults(current.logit(held), held, CHAMPION_FRAC)
    promoted = current_top is None or refit_top >= current_top
    in_use = refit if promoted else current
    if current is None:
        reason = (
            f"No model in use yet: the refit holds {refit_top} defaults in the top 10% of tiers 1, 2 "
            f"and 4 on {holdout}"
        )
    elif promoted:
        reason = (
            f"The refit holds {refit_top} defaults in the top 10% of tiers 1, 2 and 4 on {holdout}, "
            f"{current.model_version} {current_top}: at least as many, so it replaces it"
        )
    else:
        reason = (
            f"The refit holds {refit_top} defaults in the top 10% of tiers 1, 2 and 4 on {holdout}, "
            f"{current.model_version} {current_top}: fewer, so {current.model_version} stays in use"
        )

    # Order check (rule 2): the model in use against the r2 rule order, each tier's first 50.
    by_model, by_rule = order_check(in_use.logit(held), held, queue_size)

    row = {
        "model_version": version,
        "trained_at": trained_at or datetime.now(UTC),
        "train_releases": [_date(r) for r in train_rel],
        "holdout_release": _date(holdout),
        "train_rows": len(train),
        "train_loans": int(train["loan_id"].nunique()),
        "c_value": refit.c_value,
        "feature_list": list(refit.columns),
        "calib_a": refit.calib_a,
        "calib_b": refit.calib_b,
        "holdout_top_defaults_model": refit_top,
        "holdout_top_defaults_current": current_top,
        "holdout_pr_auc": metrics["holdout_pr_auc"],
        "calib_mean_pred_raw": metrics["calib_mean_pred_raw"],
        "calib_mean_pred": metrics["calib_mean_pred"],
        "calib_actual": metrics["calib_actual"],
        "order_defaults_model": by_model,
        "order_defaults_rule": by_rule,
        "promoted": promoted,
        "decision": "promoted" if promoted else "kept_current",
        "decision_reason": reason,
        "artifact_path": f"{artifact_root.rstrip('/')}/{version}/",
        "code_commit": code_commit,
    }
    assert list(row) == list(MODEL_REGISTRY.names)
    metrics = {**metrics, "in_use": in_use.model_version, "train_rows": len(train)}
    return RetrainResult(refit=refit, in_use=in_use, registry_row=row, metrics=metrics)


def registry_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """``model_registry`` rows as a DataFrame in the gold column order."""
    return pd.DataFrame(rows, columns=list(MODEL_REGISTRY.names))


# ------------------------------------------------------------------------------------ scoring


def score_trouble_loans(
    model: m.Model,
    release: str,
    snapshots: pd.DataFrame | str,
    *,
    con: duckdb.DuckDBPyConnection | None = None,
    rows: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """``gold.loan_scores`` for release R: every payment-trouble loan, scored by ``model``.

    ``rank_in_tier`` is by ``pd_calibrated``, highest first, ties by ``loan_id``. ``rows`` may be
    given instead of ``snapshots`` (the output of :func:`trouble_rows` for this release).
    """
    d = rows if rows is not None else trouble_rows(snapshots, [release], con=con)
    logit = model.logit(d)
    out = pd.DataFrame(
        {
            "loan_id": d["loan_id"].astype(str).to_numpy(),
            "release_month": _date(release),
            "model_version": model.model_version,
            "pd_raw": m._sigmoid(logit),
            "pd_calibrated": model.calibrate(logit),
            "tier": d["tier"].to_numpy(),
            "top_drivers": model.top_drivers(d, varying_in_tier=True),
        }
    )
    out = out.sort_values(["tier", "pd_calibrated", "loan_id"], ascending=[True, False, True], kind="stable")
    out["rank_in_tier"] = out.groupby("tier").cumcount() + 1
    return out.sort_values("loan_id", kind="stable")[list(LOAN_SCORES.names)].reset_index(drop=True)
