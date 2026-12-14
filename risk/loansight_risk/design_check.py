"""Decision rule 0, the confirmation (docs/model.md 8): does the per-tier order beat the r2 rule order?

Replays releases walk-forward exactly as the pipeline runs them (:func:`loansight_risk.retrain.retrain`,
:func:`~loansight_risk.retrain.score_trouble_loans`, :func:`~loansight_risk.retrain.order_sources`).
At each release R, every tier's review queue (its first 50) under the order the order check chose for
R is compared with the tier's first 50 by the r2 rule order, on R's own 12-month outcomes.

* :func:`tier_rows` turns one release into four ``gold.design_check`` rows.
* :func:`replay` runs the walk-forward and returns all the rows.
* :func:`summary` and :func:`verdict` read only those rows. The interval resamples, within each release
  and tier, the loans in one queue but not the other (2,000 draws). Their outcomes are 0/1, so each
  stratum is a binomial draw and the rows' counts are all it needs: anyone can recompute the verdict
  from the table.
* :func:`report_markdown` writes the report: the verdict, the summary, and one row per release.

The design is confirmed if the chosen queues, summed over tiers 1–4 and the releases, hold more
defaults than the rule's and the 95% interval of the difference is above zero. If it fails, every tier
uses the rule.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from loansight_common.releases import parse_release
from loansight_common.schemas import DESIGN_CHECK, POPULATIONS, TIERS
from loansight_risk import model as m
from loansight_risk import retrain as rt

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    import duckdb

DRAWS = 2000
SEED = 0
BASELINE = m.MODEL_NAME  # the spec L43 has to match (input_decision)
MODEL_NAME = m.DEFAULT_MODEL  # the spec replayed by default
PERIODS = ("All releases", "2020 in training", "No 2020 in training")


def includes_2020(release: str) -> bool:
    """Whether R's eight training releases include a 2020 release."""
    return any(r.startswith("2020-") for r in rt.training_releases(release))


# ------------------------------------------------------------------------------------ rows


def tier_rows(
    release: str,
    rows: pd.DataFrame,
    scores: pd.DataFrame,
    sources: dict[int, str],
    *,
    population: str,
    model_name: str = MODEL_NAME,
    queue_size: int = rt.QUEUE_SIZE,
    run_at: datetime | None = None,
    code_commit: str = "",
) -> list[dict[str, Any]]:
    """The four ``design_check`` rows of one release.

    ``rows`` is :func:`~loansight_risk.retrain.trouble_rows` for R with outcomes (``y``, ``rule_rank``),
    ``scores`` is ``loan_scores`` for R (``rank_in_tier``), and ``sources`` the tier orders at R.
    """
    if population not in POPULATIONS:
        raise ValueError(f"population must be one of {POPULATIONS}, not {population!r}")
    d = rows[["loan_id", "tier", "rule_rank", "y"]].merge(
        scores[["loan_id", "rank_in_tier", "model_version"]], on="loan_id", how="left", validate="1:1"
    )
    if d["rank_in_tier"].isna().any():
        raise ValueError(
            f"{release}: {int(d['rank_in_tier'].isna().sum())} payment-trouble loans have no score"
        )
    versions = d["model_version"].unique()
    if len(versions) != 1:
        raise ValueError(f"{release}: scores from {len(versions)} model versions")
    run_at = run_at or datetime.now(UTC)
    out = []
    for t in TIERS:
        x = d[d["tier"] == t]
        in_rule = x["rule_rank"] <= queue_size
        in_model = x["rank_in_tier"] <= queue_size
        in_chosen = in_model if sources[t] == "model" else in_rule
        only_c, only_r = in_chosen & ~in_rule, in_rule & ~in_chosen
        assert only_c.sum() == only_r.sum()
        out.append(
            {
                "population": population,
                "model_name": model_name,
                "release_month": parse_release(release),
                "tier": t,
                "model_version": str(versions[0]),
                "train_includes_2020": includes_2020(release),
                "order_source": sources[t],
                "trouble_loans": len(x),
                "defaults": int(x["y"].sum()),
                "queue_size": queue_size,
                "defaults_rule": int(x.loc[in_rule, "y"].sum()),
                "defaults_model": int(x.loc[in_model, "y"].sum()),
                "defaults_chosen": int(x.loc[in_chosen, "y"].sum()),
                "only_chosen_loans": int(only_c.sum()),
                "only_chosen_defaults": int(x.loc[only_c, "y"].sum()),
                "only_rule_defaults": int(x.loc[only_r, "y"].sum()),
                "run_at": run_at,
                "code_commit": code_commit,
            }
        )
    return out


def frame(rows: Iterable[dict[str, Any]]) -> pd.DataFrame:
    """``design_check`` rows as a DataFrame in the gold column order."""
    return pd.DataFrame(list(rows), columns=list(DESIGN_CHECK.names))


@dataclass
class Replay:
    """A walk-forward replay: the ``design_check`` rows and the ``model_registry`` rows behind them."""

    rows: pd.DataFrame
    registry: list[dict[str, Any]]


def replay(
    releases: Iterable[str],
    snapshots: pd.DataFrame | str,
    outcomes: pd.DataFrame | str,
    *,
    population: str,
    model_name: str = MODEL_NAME,
    queue_size: int = rt.QUEUE_SIZE,
    con: duckdb.DuckDBPyConnection | None = None,
    artifact_root: str = "models",
    code_commit: str = "",
    retrain_kwargs: dict[str, Any] | None = None,
    on_release: Callable[[str, rt.RetrainResult, pd.DataFrame], None] | None = None,
) -> Replay:
    """Retrain, score and compare each release in turn, oldest first, as the pipeline would.

    Every release needs complete outcomes, its own and its training and held-out releases'
    (:func:`~loansight_risk.retrain.trouble_rows` refuses partial ones). ``on_release(release,
    result, scores)`` is called after each release, to save the model or the scores.
    """
    current: m.Model | None = None
    registry: list[dict[str, Any]] = []
    out: list[dict[str, Any]] = []
    run_at = datetime.now(UTC)
    for r in sorted(releases, key=parse_release):
        res = rt.retrain(
            r,
            snapshots,
            outcomes,
            current,
            registry=registry,
            con=con,
            queue_size=queue_size,
            artifact_root=artifact_root,
            code_commit=code_commit,
            model_name=model_name,
            **(retrain_kwargs or {}),
        )
        registry.append(res.registry_row)
        current = res.in_use
        rows = rt.trouble_rows(snapshots, [r], outcomes=outcomes, con=con)
        scores = rt.score_trouble_loans(current, r, None, rows=rows)
        out += tier_rows(
            r,
            rows,
            scores,
            rt.order_sources(registry, r),
            population=population,
            model_name=model_name,
            queue_size=queue_size,
            run_at=run_at,
            code_commit=code_commit,
        )
        if on_release is not None:
            on_release(r, res, scores)
    return Replay(rows=frame(out), registry=registry)


# ------------------------------------------------------------------------------------ verdict


def interval(rows: pd.DataFrame, *, draws: int = DRAWS, seed: int = SEED) -> tuple[float, float]:
    """95% bootstrap interval of chosen − rule defaults, summed over ``rows``.

    Each row (one release and tier) is a stratum: its ``only_chosen_loans`` loans on each side are
    resampled with replacement, which for 0/1 outcomes is a binomial draw.
    """
    rng = np.random.default_rng(seed)
    diff = np.zeros(draws)
    for n, a, b in rows[["only_chosen_loans", "only_chosen_defaults", "only_rule_defaults"]].itertuples(
        index=False
    ):
        if n:
            diff += rng.binomial(n, a / n, draws) - rng.binomial(n, b / n, draws)
    lo, hi = np.percentile(diff, [2.5, 97.5])
    return float(lo), float(hi)


def _period(rows: pd.DataFrame, period: str) -> pd.DataFrame:
    if period == "2020 in training":
        return rows[rows["train_includes_2020"]]
    if period == "No 2020 in training":
        return rows[~rows["train_includes_2020"]]
    return rows


def summary(rows: pd.DataFrame, *, draws: int = DRAWS, seed: int = SEED) -> pd.DataFrame:
    """Chosen against rule, for all tiers and each tier, in each period: counts, difference, interval."""
    out = []
    for period in PERIODS:
        p = _period(rows, period)
        for scope, s in [("Tiers 1–4", p), *[(f"Tier {t}", p[p["tier"] == t]) for t in TIERS]]:
            if s.empty:
                continue
            per_rel = s.groupby("release_month")[["defaults_chosen", "defaults_rule"]].sum()
            lo, hi = interval(s, draws=draws, seed=seed)
            out.append(
                {
                    "period": period,
                    "scope": scope,
                    "releases": len(per_rel),
                    "queue_loans": int(s["queue_size"].clip(upper=s["trouble_loans"]).sum()),
                    "defaults_rule": int(s["defaults_rule"].sum()),
                    "defaults_chosen": int(s["defaults_chosen"].sum()),
                    "difference": int(s["defaults_chosen"].sum() - s["defaults_rule"].sum()),
                    "lo": lo,
                    "hi": hi,
                    "releases_ahead": int((per_rel["defaults_chosen"] > per_rel["defaults_rule"]).sum()),
                    "releases_behind": int((per_rel["defaults_chosen"] < per_rel["defaults_rule"]).sum()),
                    "tier_releases_on_model": int((s["order_source"] == "model").sum()),
                }
            )
    return pd.DataFrame(out)


@dataclass(frozen=True)
class Verdict:
    """Decision rule 0 on a set of ``design_check`` rows."""

    passed: bool
    releases: int
    defaults_chosen: int
    defaults_rule: int
    lo: float
    hi: float

    @property
    def difference(self) -> int:
        return self.defaults_chosen - self.defaults_rule

    @property
    def text(self) -> str:
        head = (
            f"Over {self.releases} releases, the chosen orders' review queues held {self.defaults_chosen} "
            f"defaults against {self.defaults_rule} for the r2 rule order ({self.difference:+d}, "
            f"95% interval {self.lo:+.0f} to {self.hi:+.0f})."
        )
        if self.passed:
            return head + " The interval is above zero: the design is confirmed."
        return (
            head
            + " The interval is not above zero: the design is not confirmed, and every tier uses the rule."
        )


def verdict(rows: pd.DataFrame, *, draws: int = DRAWS, seed: int = SEED) -> Verdict:
    """Rule 0 on ``rows`` (one population and model): confirmed if chosen > rule with the interval above 0."""
    keys = rows[["population", "model_name"]].drop_duplicates()
    if len(keys) != 1:
        raise ValueError(f"verdict needs one population and model, got {len(keys)}")
    lo, hi = interval(rows, draws=draws, seed=seed)
    chosen, rule = int(rows["defaults_chosen"].sum()), int(rows["defaults_rule"].sum())
    return Verdict(
        passed=bool(chosen > rule and lo > 0),
        releases=int(rows["release_month"].nunique()),
        defaults_chosen=chosen,
        defaults_rule=rule,
        lo=lo,
        hi=hi,
    )


@dataclass(frozen=True)
class InputDecision:
    """Which spec's inputs to keep: ``L43`` replaces `L_trouble_v2` only if it does at least as well."""

    keep: str
    defaults: dict[str, int]

    @property
    def text(self) -> str:
        a, b = self.defaults[BASELINE], self.defaults["L43"]
        verb = "replaces" if self.keep == "L43" else "does not replace"
        return (
            f"In each tier's first 50 by the model, summed over tiers 1–4 and the releases, L43 held {b} "
            f"defaults and {BASELINE} {a}: L43 {verb} {BASELINE}."
        )


def input_decision(rows: pd.DataFrame) -> InputDecision:
    """R4's input decision: ``L43`` is kept if its first 50s hold at least as many defaults (fewer inputs on
    a tie), summed over tiers 1–4 and the releases; ``rows`` holds both specs for one population."""
    names = set(rows["model_name"])
    if names != {BASELINE, "L43"} or rows["population"].nunique() != 1:
        raise ValueError(
            f"input_decision needs {BASELINE} and L43 rows of one population, got {sorted(names)}"
        )
    per = rows.groupby("model_name")[["release_month", "tier"]].apply(lambda g: set(map(tuple, g.to_numpy())))
    if per[BASELINE] != per["L43"]:
        raise ValueError("the two specs cover different releases or tiers")
    d = {k: int(v) for k, v in rows.groupby("model_name")["defaults_model"].sum().items()}
    return InputDecision(keep="L43" if d["L43"] >= d[BASELINE] else BASELINE, defaults=d)


# ------------------------------------------------------------------------------------ report


def _md(df: pd.DataFrame) -> str:
    head = "| " + " | ".join(df.columns) + " |"
    sep = "|" + "---|" * len(df.columns)
    body = ["| " + " | ".join(str(v) for v in row) + " |" for row in df.itertuples(index=False)]
    return "\n".join([head, sep, *body])


def release_table(rows: pd.DataFrame) -> pd.DataFrame:
    """One row per release: each tier's order and the defaults in its first 50, chosen and rule."""
    out = []
    for month, g in rows.sort_values(["release_month", "tier"]).groupby("release_month"):
        out.append(
            {
                "Release": pd.Timestamp(month).strftime("%Y-%m"),
                "Model": g["model_version"].iloc[0],
                "2020 in training": "yes" if g["train_includes_2020"].iloc[0] else "no",
                "Order per tier (1–4)": ", ".join(g["order_source"]),
                "Chosen, per tier": ", ".join(map(str, g["defaults_chosen"])),
                "r2, per tier": ", ".join(map(str, g["defaults_rule"])),
                "Model, per tier": ", ".join(map(str, g["defaults_model"])),
                "Chosen − r2": f"{int(g['defaults_chosen'].sum() - g['defaults_rule'].sum()):+d}",
            }
        )
    return pd.DataFrame(out)


def report_markdown(rows: pd.DataFrame, *, draws: int = DRAWS, seed: int = SEED, title: str = "") -> str:
    """The rule-0 report for one population and model: verdict, summary by period and tier, releases."""
    v = verdict(rows, draws=draws, seed=seed)
    s = summary(rows, draws=draws, seed=seed)
    s = s.assign(
        **{"95% interval": [f"{lo:+.0f} to {hi:+.0f}" for lo, hi in zip(s["lo"], s["hi"], strict=True)]}
    ).drop(columns=["lo", "hi"])
    s["difference"] = s["difference"].map(lambda x: f"{x:+d}")
    pop, model = rows["population"].iloc[0], rows["model_name"].iloc[0]
    q = int(rows["queue_size"].iloc[0])
    lines = [
        f"# {title or 'Decision rule 0: the chosen order against the r2 rule order'}",
        "",
        f"**Population:** {pop} · **Model:** {model} · **Queue:** first {q} per tier · "
        f"**Run:** {pd.Timestamp(rows['run_at'].iloc[0]):%Y-%m-%d %H:%M} UTC"
        + (f" · **Commit:** `{rows['code_commit'].iloc[0]}`" if rows["code_commit"].iloc[0] else ""),
        "",
        f"**Verdict: {'confirmed' if v.passed else 'not confirmed'}.** {v.text}",
        "",
        "## By period and tier",
        "",
        _md(s),
        "",
        "## By release",
        "",
        _md(release_table(rows)),
        "",
        f"The interval resamples, within each release and tier, the loans in one queue but not the other "
        f"({draws:,} draws, seed {seed}).",
        "",
    ]
    return "\n".join(lines)
