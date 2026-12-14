"""Decision rule 0: the chosen order against the r2 rule order (docs/model.md 8)."""

from datetime import UTC, date, datetime

import duckdb
import numpy as np
import pandas as pd
import pytest
from synth import outcomes, snapshots

from loansight_common.releases import parse_release
from loansight_common.schemas import DESIGN_CHECK, check_duckdb
from loansight_risk import design_check as dc
from loansight_risk import retrain as rt

RUN_AT = datetime(2026, 12, 14, tzinfo=UTC)


def tier_frame(tier: int, ys: list[int], rule_rank: list[int], model_rank: list[int]):
    """One tier's rows and scores, with loan ids T{tier}_{i}."""
    ids = [f"T{tier}_{i}" for i in range(len(ys))]
    rows = pd.DataFrame({"loan_id": ids, "tier": tier, "rule_rank": rule_rank, "y": ys})
    scores = pd.DataFrame({"loan_id": ids, "rank_in_tier": model_rank, "model_version": "2024-03_r1"})
    return rows, scores


def toy_release(sources):
    """Four tiers of 4 loans, queue 2. Tier t's rule queue is loans 0-1, its model queue loans 1-2."""
    parts = [tier_frame(t, [1, 0, 1, 0], [1, 2, 3, 4], [3, 1, 2, 4]) for t in (1, 2, 3, 4)]
    rows = pd.concat([p[0] for p in parts], ignore_index=True)
    scores = pd.concat([p[1] for p in parts], ignore_index=True)
    return dc.tier_rows(
        "2024-03", rows, scores, sources, population="sample", queue_size=2, run_at=RUN_AT, code_commit="abc"
    )


def test_tier_rows_count_each_queue_and_the_loans_in_one_only():
    out = toy_release({1: "rule", 2: "model", 3: "model", 4: "rule"})
    assert [r["tier"] for r in out] == [1, 2, 3, 4]
    assert all(list(r) == list(DESIGN_CHECK.names) for r in out)
    t1, t2 = out[0], out[1]
    # Rule queue: loans 0, 1 (y 1, 0). Model queue: loans 1, 2 (y 0, 1).
    assert (t1["defaults_rule"], t1["defaults_model"], t1["defaults_chosen"]) == (1, 1, 1)
    assert t1["only_chosen_loans"] == 0  # the rule's queue is the chosen one
    assert (t2["order_source"], t2["defaults_chosen"]) == ("model", 1)
    assert (t2["only_chosen_loans"], t2["only_chosen_defaults"], t2["only_rule_defaults"]) == (1, 1, 1)
    assert t1["release_month"] == date(2024, 3, 1)
    assert t1["train_includes_2020"] is False  # 2024-03 trains on March 2021 - December 2022
    assert (t1["trouble_loans"], t1["defaults"]) == (4, 2)


def test_tier_rows_refuse_missing_scores_and_bad_population():
    rows, scores = tier_frame(1, [1, 0], [1, 2], [1, 2])
    with pytest.raises(ValueError, match="no score"):
        dc.tier_rows(
            "2024-03", rows, scores.head(1), dict.fromkeys((1, 2, 3, 4), "rule"), population="sample"
        )
    with pytest.raises(ValueError, match="population"):
        dc.tier_rows("2024-03", rows, scores, dict.fromkeys((1, 2, 3, 4), "rule"), population="all")


def test_includes_2020():
    assert dc.includes_2020("2022-03")
    assert dc.includes_2020("2023-12")  # trains on December 2020 - September 2022
    assert not dc.includes_2020("2024-03")
    assert not dc.includes_2020("2026-06")


def rows_with(only_loans, chosen_only, rule_only, *, months=None):
    """design_check rows where the queues differ only in the given strata."""
    n = len(only_loans)
    months = months or [date(2022, 3, 1)] * n
    return dc.frame(
        {
            "population": "outside_sample",
            "model_name": dc.MODEL_NAME,
            "release_month": months[i],
            "tier": (i % 4) + 1,
            "model_version": "x",
            "train_includes_2020": months[i] < date(2024, 1, 1),
            "order_source": "model" if only_loans[i] else "rule",
            "trouble_loans": 1000,
            "defaults": 100,
            "queue_size": 50,
            "defaults_rule": 10 + rule_only[i],
            "defaults_model": 10 + chosen_only[i],
            "defaults_chosen": 10 + chosen_only[i],
            "only_chosen_loans": only_loans[i],
            "only_chosen_defaults": chosen_only[i],
            "only_rule_defaults": rule_only[i],
            "run_at": RUN_AT,
            "code_commit": "",
        }
        for i in range(n)
    )


def test_verdict_passes_only_with_the_interval_above_zero():
    clear = rows_with([40, 40, 40, 40], [30, 30, 30, 30], [10, 10, 10, 10])
    v = dc.verdict(clear)
    assert v.passed
    assert v.difference == 80
    assert v.lo > 0
    assert "confirmed" in v.text
    assert "every tier uses the rule" not in v.text

    # Ahead, but by too little for the interval to clear zero.
    close = rows_with([40, 40], [12, 11], [10, 10])
    v = dc.verdict(close)
    assert v.difference == 3
    assert v.lo < 0
    assert not v.passed
    assert "every tier uses the rule" in v.text

    # Every tier on the rule: the queues are the same, no difference, not confirmed.
    same = rows_with([0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0])
    v = dc.verdict(same)
    assert (v.difference, v.lo, v.hi, v.passed) == (0, 0.0, 0.0, False)


def test_interval_matches_resampling_the_loans():
    # The binomial shortcut against resampling 0/1 arrays directly, as queue_v2_r2/analyst_cuts.py did.
    rows = rows_with([50, 20], [30, 5], [20, 8])
    lo, hi = dc.interval(rows, draws=20_000)
    rng = np.random.default_rng(1)
    diff = np.zeros(20_000)
    for n, a, b in [(50, 30, 20), (20, 5, 8)]:
        xa, xb = np.r_[np.ones(a), np.zeros(n - a)], np.r_[np.ones(b), np.zeros(n - b)]
        diff += rng.choice(xa, (20_000, n)).sum(1) - rng.choice(xb, (20_000, n)).sum(1)
    want_lo, want_hi = np.percentile(diff, [2.5, 97.5])
    assert abs(lo - want_lo) <= 1
    assert abs(hi - want_hi) <= 1


def test_verdict_needs_one_population_and_model():
    rows = rows_with([40, 40], [30, 30], [10, 10])
    rows.loc[1, "population"] = "sample"
    with pytest.raises(ValueError, match="one population"):
        dc.verdict(rows)


def test_summary_splits_periods_and_tiers():
    months = [date(2022, 3, 1), date(2022, 3, 1), date(2024, 3, 1), date(2024, 3, 1)]
    rows = rows_with([40, 0, 40, 0], [30, 0, 30, 0], [10, 0, 10, 0], months=months)
    s = dc.summary(rows).set_index(["period", "scope"])
    assert s.loc[("All releases", "Tiers 1–4"), "difference"] == 40
    assert s.loc[("2020 in training", "Tiers 1–4"), "releases"] == 1
    assert s.loc[("No 2020 in training", "Tiers 1–4"), "difference"] == 20
    assert s.loc[("All releases", "Tier 2"), "difference"] == 0
    assert s.loc[("All releases", "Tiers 1–4"), "releases_ahead"] == 2


def test_report_has_the_verdict_and_one_row_per_release():
    months = [date(2022, 3, 1)] * 4 + [date(2022, 6, 1)] * 4
    rows = rows_with([40] * 8, [30] * 8, [10] * 8, months=months)
    md = dc.report_markdown(rows)
    assert "**Verdict: confirmed.**" in md
    assert "| 2022-03 |" in md
    assert "| 2022-06 |" in md
    assert "outside_sample" in md


# ------------------------------------------------------------------------------------ replay

RELEASES = ["2024-03", "2024-06"]
NEEDED = sorted(
    {r for x in RELEASES for r in [*rt.training_releases(x), rt.holdout_for(x), x]}, key=parse_release
)


@pytest.fixture(scope="module")
def replayed():
    snaps = pd.concat(
        [snapshots(700, parse_release(r), seed=i) for i, r in enumerate(NEEDED)],
        ignore_index=True,
    )
    seen = []
    out = dc.replay(
        RELEASES,
        snaps,
        outcomes(snaps, seed=3),
        population="sample",
        queue_size=20,
        code_commit="abc",
        on_release=lambda r, res, scores: seen.append((r, res.in_use.model_version, len(scores))),
    )
    return out, seen


def test_replay_writes_four_rows_a_release_matching_the_schema(replayed):
    out, seen = replayed
    rows = out.rows
    assert len(rows) == 4 * len(RELEASES)
    con = duckdb.connect()
    con.execute(DESIGN_CHECK.duckdb_ddl())
    con.register("df", rows)
    con.execute("INSERT INTO design_check SELECT * FROM df")
    assert check_duckdb(con, {"design_check": DESIGN_CHECK}) == []
    assert [r for r, _, _ in seen] == RELEASES
    assert len(out.registry) == len(RELEASES)


def test_replay_chooses_orders_from_the_registry(replayed):
    out, _ = replayed
    rows = out.rows
    for r in RELEASES:
        got = rows[rows.release_month == parse_release(r)].set_index("tier")["order_source"].to_dict()
        assert got == rt.order_sources(out.registry, r)
    # The chosen count is the rule's or the model's, as the tier's order says.
    pick = np.where(rows.order_source == "model", rows.defaults_model, rows.defaults_rule)
    assert (rows.defaults_chosen == pick).all()
    assert (
        rows.defaults_chosen - rows.defaults_rule == rows.only_chosen_defaults - rows.only_rule_defaults
    ).all()


def test_replay_fits_the_named_spec():
    snaps = pd.concat(
        [snapshots(500, parse_release(r), seed=i) for i, r in enumerate(NEEDED)],
        ignore_index=True,
    )
    seen = []
    out = dc.replay(
        RELEASES[:1],
        snaps,
        outcomes(snaps, seed=3),
        population="sample",
        model_name="L43",
        queue_size=20,
        on_release=lambda r, res, scores: seen.append(res.in_use),
    )
    assert set(out.rows.model_name) == {"L43"}
    assert seen[0].name == "L43"
    assert len(seen[0].columns) == 43


def test_input_decision_keeps_l43_only_if_at_least_as_good():
    base = rows_with([40, 40], [30, 30], [10, 10])
    l43 = base.assign(model_name="L43")
    both = pd.concat([base, l43], ignore_index=True)
    tie = dc.input_decision(both)
    assert tie.keep == "L43"  # a tie keeps the smaller model
    worse = pd.concat([base, l43.assign(defaults_model=l43.defaults_model - 1)], ignore_index=True)
    d = dc.input_decision(worse)
    assert d.keep == dc.MODEL_NAME
    assert "does not replace" in d.text
    with pytest.raises(ValueError, match="different releases"):
        dc.input_decision(pd.concat([base, l43.head(1)], ignore_index=True))
