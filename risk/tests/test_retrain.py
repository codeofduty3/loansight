"""Walk-forward retraining, the champion check, the order check and scoring (docs/model.md 7.2, 8)."""

from datetime import UTC, date, datetime

import duckdb
import pandas as pd
import pytest
from synth import outcomes, snapshots

from loansight_common.releases import parse_release
from loansight_common.schemas import LOAN_SCORES, MODEL_REGISTRY, check_duckdb
from loansight_risk import model as m
from loansight_risk import retrain as rt

RELEASE = "2024-03"
NEEDED = [*rt.training_releases(RELEASE), rt.holdout_for(RELEASE)]


@pytest.fixture(scope="module")
def gold():
    snaps = pd.concat(
        [snapshots(900, parse_release(r), seed=i) for i, r in enumerate([*NEEDED, RELEASE])],
        ignore_index=True,
    )
    outs = outcomes(snaps[snaps.release_month != parse_release(RELEASE)], seed=7)
    return snaps, outs


@pytest.fixture(scope="module")
def first(gold):
    snaps, outs = gold
    return rt.retrain(
        RELEASE,
        snaps,
        outs,
        artifact_root="s3://bucket/loansight/models/",
        code_commit="abc123",
        trained_at=datetime(2026, 12, 13, tzinfo=UTC),
    )


def test_release_windows():
    assert rt.holdout_for("2022-03") == "2021-03"
    assert rt.training_releases("2022-03") == [
        "2019-03",
        "2019-06",
        "2019-09",
        "2019-12",
        "2020-03",
        "2020-06",
        "2020-09",
        "2020-12",
    ]
    # docs/model.md 7.2: the live June 2026 release holds out June 2025, trains on June 2023 - March 2025.
    assert rt.holdout_for("2026-06") == "2025-06"
    assert rt.training_releases("2026-06")[0] == "2023-06"
    assert rt.training_releases("2026-06")[-1] == "2025-03"


def test_trouble_rows_are_r9_with_tier_and_rule_rank(gold):
    snaps, outs = gold
    rows = rt.trouble_rows(snaps, ["2023-03"], outcomes=outs)
    one = snaps[snaps.release_month == date(2023, 3, 1)]
    from loansight_risk import rules

    want = rules.trouble_ranks(one)
    assert len(rows) == len(want)
    assert set(rows.tier) <= {1, 2, 3, 4}
    # rule_rank follows the list's rank inside each tier.
    merged = rows.merge(want[["loan_id", "rank"]], on="loan_id")
    for _, t in merged.groupby("tier"):
        assert t.sort_values("rank").rule_rank.tolist() == list(range(1, len(t) + 1))


def test_trouble_rows_refuse_partial_outcomes(gold):
    snaps, outs = gold
    partial = outs.assign(outcome_status="so_far")
    with pytest.raises(ValueError, match="complete outcome"):
        rt.trouble_rows(snaps, ["2023-03"], outcomes=partial)
    with pytest.raises(ValueError, match="2019-03"):
        rt.trouble_rows(snaps[snaps.release_month != date(2019, 3, 1)], ["2019-03"])


def test_trouble_rows_read_a_duckdb_source(gold, tmp_path):
    snaps, outs = gold
    snaps.to_parquet(tmp_path / "s.parquet")
    outs.to_parquet(tmp_path / "o.parquet")
    a = rt.trouble_rows(
        f"read_parquet('{tmp_path}/s.parquet')", ["2023-03"], outcomes=f"read_parquet('{tmp_path}/o.parquet')"
    )
    b = rt.trouble_rows(snaps, ["2023-03"], outcomes=outs)
    assert a.loan_id.tolist() == b.loan_id.tolist()
    assert a.y.tolist() == b.y.tolist()


def test_first_retrain_is_promoted_and_row_matches_the_schema(first):
    row = first.registry_row
    assert first.promoted
    assert first.in_use is first.refit
    assert row["model_version"] == "2024-03_r1"
    assert row["holdout_release"] == date(2023, 3, 1)
    assert row["train_releases"][0] == date(2021, 3, 1)
    assert len(row["train_releases"]) == 8
    assert row["holdout_top_defaults_current"] is None
    assert row["decision"] == "promoted"
    assert "No model in use yet" in row["decision_reason"]
    assert row["artifact_path"] == "s3://bucket/loansight/models/2024-03_r1/"
    assert row["feature_list"] == first.refit.columns
    assert len(row["order_defaults_model"]) == len(row["order_defaults_rule"]) == 4
    assert row["train_loans"] <= row["train_rows"]

    con = duckdb.connect()
    con.execute(MODEL_REGISTRY.duckdb_ddl())
    reg = rt.registry_frame([row])  # noqa: F841 - read by DuckDB below
    con.execute("INSERT INTO model_registry SELECT * FROM reg")
    assert check_duckdb(con, {"model_registry": MODEL_REGISTRY}) == []


def test_champion_check_keeps_a_better_model(gold, first):
    snaps, outs = gold
    # A model in use that scores the held-out loans by their own outcome can't be beaten.
    oracle = m.Model.from_json(first.refit.to_json())
    oracle.model_version = "2023-12_r1"
    held = rt.trouble_rows(snaps, [rt.holdout_for(RELEASE)], outcomes=outs)
    oracle_logit = pd.Series(held.y.to_numpy() * 10.0 - 5, index=held.loan_id)

    class Oracle(m.Model):
        def logit(self, df):
            return oracle_logit.loc[df.loan_id.astype(str)].to_numpy()

    best = Oracle(**dict(vars(oracle).items()))
    res = rt.retrain(RELEASE, snaps, outs, best, registry=[first.registry_row])
    row = res.registry_row
    assert row["model_version"] == "2024-03_r2"
    assert not res.promoted
    assert res.in_use is best
    assert row["decision"] == "kept_current"
    assert "2023-12_r1 stays in use" in row["decision_reason"]
    assert row["holdout_top_defaults_current"] > row["holdout_top_defaults_model"]
    # The order check uses the model in use: the oracle fills every first 50 with defaults.
    n_def = held.groupby("tier").y.sum()
    n_loans = held.groupby("tier").size()
    assert row["order_defaults_model"] == [
        int(min(n_def.get(t, 0), 50, n_loans.get(t, 0))) for t in (1, 2, 3, 4)
    ]


def test_order_check_counts_each_tier():
    rows = pd.DataFrame(
        {
            "loan_id": [f"L{i}" for i in range(8)],
            "tier": [1, 1, 1, 2, 2, 3, 4, 4],
            "rule_rank": [1, 2, 3, 1, 2, 1, 1, 2],
            "y": [0, 1, 1, 1, 0, 0, 0, 1],
        }
    )
    p = pd.Series([0.1, 0.9, 0.8, 0.2, 0.3, 0.5, 0.4, 0.6]).to_numpy()
    assert rt.order_check(p, rows, queue_size=1) == ([1, 0, 0, 1], [0, 1, 0, 0])
    assert rt.order_check(p, rows, queue_size=2) == ([2, 1, 0, 1], [1, 1, 0, 1])


def _check(h, model, rule, at="2026-01-01"):
    return {
        "holdout_release": parse_release(h),
        "trained_at": pd.Timestamp(at, tz="UTC"),
        "order_defaults_model": model,
        "order_defaults_rule": rule,
    }


def test_order_sources_sum_the_latest_four_checks():
    assert rt.order_sources([], "2024-03") == {1: "rule", 2: "rule", 3: "rule", 4: "rule"}
    reg = [
        _check("2022-03", [0, 0, 0, 0], [0, 99, 0, 0]),  # outside the window of 4 for 2024-03
        _check("2022-06", [10, 5, 3, 2], [12, 4, 3, 1]),
        _check("2022-09", [10, 5, 3, 2], [12, 4, 3, 1]),
        _check("2022-12", [10, 5, 3, 2], [12, 4, 3, 1]),
        _check("2023-03", [10, 5, 3, 2], [12, 4, 3, 1]),
        _check("2023-06", [0, 0, 0, 0], [50, 50, 50, 50]),  # later than 2024-03's held-out release
    ]
    # Tier 1: model 40 < rule 48; tier 2: 20 > 16; tier 3: a tie goes to the rule; tier 4: 8 > 4.
    assert rt.order_sources(reg, "2024-03") == {1: "rule", 2: "model", 3: "rule", 4: "model"}
    # Fewer than 4 checks: the ones there are.
    assert rt.order_sources(reg[:2], "2022-06") == {1: "rule", 2: "rule", 3: "rule", 4: "rule"}
    assert rt.order_sources(reg[1:2], "2023-06") == {1: "rule", 2: "model", 3: "rule", 4: "model"}


def test_order_sources_use_the_last_retrain_of_a_release():
    reg = [
        _check("2023-03", [0, 0, 0, 0], [5, 5, 5, 5], at="2026-01-01"),
        _check("2023-03", [9, 9, 9, 9], [5, 5, 5, 5], at="2026-02-01"),
    ]
    assert set(rt.order_sources(reg, "2024-03").values()) == {"model"}


def test_score_trouble_loans(gold, first):
    snaps, _ = gold
    scores = rt.score_trouble_loans(first.in_use, RELEASE, snaps)
    rows = rt.trouble_rows(snaps, [RELEASE])
    assert list(scores.columns) == list(LOAN_SCORES.names)
    assert sorted(scores.loan_id) == sorted(rows.loan_id)
    assert (scores.model_version == "2024-03_r1").all()
    assert scores.pd_calibrated.between(0, 1).all()
    # rank_in_tier runs 1..n in each tier, highest pd_calibrated first.
    s = scores.merge(rows[["loan_id", "tier"]], on="loan_id")
    for _, t in s.groupby("tier"):
        t = t.sort_values("rank_in_tier")
        assert t.rank_in_tier.tolist() == list(range(1, len(t) + 1))
        assert t.pd_calibrated.is_monotonic_decreasing
    assert all(len(d) == 3 for d in scores.top_drivers)

    con = duckdb.connect()
    con.execute(LOAN_SCORES.duckdb_ddl())
    con.register("scores_df", scores)
    con.execute("INSERT INTO loan_scores SELECT * FROM scores_df")
    assert check_duckdb(con, {"loan_scores": LOAN_SCORES}) == []


def test_next_version_counts_the_release():
    assert rt.next_version("2024-03", None) == "2024-03_r1"
    reg = [{"model_version": "2024-03_r1"}, {"model_version": "2023-12_r1"}, {"model_version": "2024-03_r2"}]
    assert rt.next_version("2024-03", reg) == "2024-03_r3"


def test_retrain_refuses_a_model_of_another_spec(gold, first):
    snaps, outs = gold
    assert first.in_use.name == "L43"  # the default spec
    with pytest.raises(ValueError, match="model in use is L43"):
        rt.retrain(RELEASE, snaps, outs, first.in_use, model_name="L_trouble_v2")
