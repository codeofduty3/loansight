"""A small serving file for the ai/ tests, built from ``loansight_common.schemas`` and checked with
``check_duckdb``, the same contract check the real file and the S2 fixture pass.

The S2 fixture (real loans) needs AWS access to the DVC remote, which CI doesn't have yet, so these
tests use a handful of made-up loans instead. ``tests/test_fixture.py`` runs against the real fixture
when it has been pulled.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb

from loansight_common import serving_sql
from loansight_common.releases import parse_release
from loansight_common.schemas import (
    GOLD_TABLES,
    SERVING_TABLES,
    ColType,
    ServingPointer,
    Table,
    check_duckdb,
)

RELEASES = ("2025-06", "2026-06")  # one with complete outcomes, then the live release
LIVE = RELEASES[-1]
MODEL_VERSION = "test-model"

# Every listed loan is a payment-trouble loan (contract v2: one list). Tiers 1 and 2 are ordered by the
# rule, tier 4 by the model. The two rule-tier loans have no probability, as when no model scored the
# release, so both explainer paths are tested.
TROUBLE_1 = "100000000001"  # tier 1 (rule order): 3 payments behind; no probability
TROUBLE_2 = "100000000002"  # tier 2 (rule order): in forbearance; no probability
MODEL_1 = "100000000003"  # tier 4 (model order), first in its tier: probability and drivers
MODEL_2 = "100000000004"  # tier 4 (model order), second in its tier
UNLISTED = "100000000005"  # active, not on the list
EXITED = "100000000006"  # prepaid before the served releases
LISTED = (TROUBLE_1, TROUBLE_2, MODEL_1, MODEL_2)
ORDER_SOURCE = {1: "rule", 2: "rule", 3: "rule", 4: "model"}

SNAPSHOT_DEFAULTS: dict[str, Any] = {
    "acquisition_quarter": "2023Q1",
    "property_state": "CA",
    "msa": "31080",
    "credit_score": 740,
    "has_co_borrower": False,
    "num_borrowers": 1,
    "orig_ltv": 80,
    "orig_cltv": 80,
    "dti": 36,
    "orig_interest_rate": 6.5,
    "orig_upb": 300000.0,
    "orig_loan_term": 360,
    "loan_purpose": "P",
    "occupancy_status": "P",
    "property_type": "SF",
    "num_units": 1,
    "first_time_homebuyer": "N",
    "channel": "R",
    "special_eligibility": "7",
    "mi_pct": 0.0,
    "high_balance": False,
    "amortization_type": "FRM",
    "prepayment_penalty": "N",
    "loan_age": 36,
    "current_interest_rate": 6.5,
    "rate_change": 0.0,
    "current_upb": 280000.0,
    "months_since_last_late": 36,
    "months_since_forbearance": 36,
}

MODEL_1_DRIVERS = [
    {"feature": "dti", "contribution": 0.81},
    {"feature": "credit_score", "contribution": 0.52},
    {"feature": "orig_ltv", "contribution": 0.2},
]

LOANS: dict[str, dict[str, Any]] = {
    TROUBLE_1: {
        "months_delinquent_now": 3,
        "late_months_6m": 4,
        "late_months_12m": 5,
        "ever_late_3y": True,
        "months_since_last_late": 0,
        "r1_30dpd": True,
        "r2_60dpd": True,
        "r3_late_12m": True,
        "payment_trouble": True,
        "tier": 1,
        "tier_reason": "60+ days late now",
    },
    TROUBLE_2: {
        "property_state": "TX",
        "in_forbearance_now": True,
        "forbearance_6m": True,
        "ever_forbearance_3y": True,
        "months_since_forbearance": 0,
        "r4_forbearance_6m": True,
        "payment_trouble": True,
        "tier": 2,
        "tier_reason": "In forbearance now",
    },
    MODEL_1: {
        "credit_score": 661,
        "dti": 49,
        "orig_ltv": 95,
        "loan_purpose": "C",
        "late_months_12m": 1,
        "ever_late_3y": True,
        "months_since_last_late": 5,
        "r3_late_12m": True,
        "payment_trouble": True,
        "tier": 4,
        "tier_reason": "Current now; late 1 of the last 12 months",
        "pd_calibrated": 0.0312,
        "top_drivers": MODEL_1_DRIVERS,
    },
    MODEL_2: {
        "property_state": "TX",
        "late_months_12m": 1,
        "ever_late_3y": True,
        "months_since_last_late": 9,
        "r3_late_12m": True,
        "payment_trouble": True,
        "tier": 4,
        "tier_reason": "Current now; late 1 of the last 12 months",
        "pd_calibrated": 0.0205,
        "top_drivers": [{"feature": "credit_score", "contribution": -0.12}],
    },
}

CODE_LABEL_ROWS = [
    ("loan_purpose", "P", "Purchase"),
    ("loan_purpose", "C", "Cash-out refinance"),
    ("loan_purpose", "R", "No cash-out refinance"),
    ("occupancy_status", "P", "Principal residence"),
    ("occupancy_status", "I", "Investor"),
    ("property_type", "SF", "Single-family"),
    ("channel", "R", "Retail"),
    ("first_time_homebuyer", "N", "No"),
    ("special_eligibility", "7", "Not applicable"),
    ("amortization_type", "FRM", "Fixed-rate"),
    ("prepayment_penalty", "N", "No"),
]


def _default(col, month: date) -> Any:
    if col.nullable:
        return None
    if col.values is not None:
        return col.values[0]
    return {
        ColType.STRING: "x",
        ColType.CODE: "x",
        ColType.INT: 0,
        ColType.DECIMAL: 0.0,
        ColType.BOOL: False,
        ColType.DATE: month,
        ColType.TIMESTAMP: datetime(2026, 7, 1, tzinfo=UTC),
        ColType.DATES: [],
        ColType.STRINGS: [],
        ColType.INTS: [0, 0, 0, 0],
    }[col.type]


def row(table: Table, at: date, /, **values: Any) -> tuple:
    """A row of ``table`` with every column filled: given values, else a valid default (dates: ``at``)."""
    unknown = set(values) - set(table.names)
    if unknown:
        raise KeyError(f"{table.name} has no columns {sorted(unknown)}")
    return tuple(values[c.name] if c.name in values else _default(c, at) for c in table.columns)


def _insert(con: duckdb.DuckDBPyConnection, table: Table, rows: list[tuple]) -> None:
    marks = ", ".join("?" for _ in table.columns)
    con.executemany(f'INSERT INTO "{table.name}" VALUES ({marks})', rows)


def _months_back(month: date, n: int) -> date:
    i = month.year * 12 + month.month - 1 - n
    return date(i // 12, i % 12 + 1, 1)


def _fill(con: duckdb.DuckDBPyConnection) -> None:
    t = SERVING_TABLES
    listed, watch, flags, summary, moves, fair = [], [], [], [], [], []
    for k, rel in enumerate(RELEASES):
        m = parse_release(rel)
        live = rel == LIVE
        outcome = {"default_next_12m": None if live else False, "outcome": "active"}
        outcome["outcome_status"] = "so_far" if live else "complete"
        ranks = {TROUBLE_1: 1, TROUBLE_2: 2, MODEL_1: 3, MODEL_2: 4}
        in_tier = {TROUBLE_1: 1, TROUBLE_2: 1, MODEL_1: 1, MODEL_2: 2}
        for lid in LISTED:
            spec = {**SNAPSHOT_DEFAULTS, **LOANS[lid]}
            listed.append(row(t["listed_loans"], m, loan_id=lid, release_month=m, **spec, **outcome))
            watch.append(
                row(
                    t["watchlist"],
                    m,
                    loan_id=lid,
                    release_month=m,
                    rank=ranks[lid],
                    tier=spec["tier"],
                    rank_in_tier=in_tier[lid],
                    order_source=ORDER_SOURCE[spec["tier"]],
                    rule_rank_in_tier=in_tier[lid],
                    pd_calibrated=spec.get("pd_calibrated"),
                    reason=spec["tier_reason"],
                    previous_tier=None if k == 0 else spec["tier"],
                    previous_rank=None if k == 0 else ranks[lid],
                    change_since_previous="new" if k == 0 else "same",
                )
            )
            flags.append(
                row(
                    t["loan_flags"],
                    m,
                    loan_id=lid,
                    release_month=m,
                    **{c: spec[c] for c in t["loan_flags"].names if c in spec},
                    rules_version="test",
                )
            )
        for state, active, trouble, queue_n in (("CA", 1200, 30, 4), ("TX", 800, 25, 3)):
            defaults = None if live else (12 if state == "CA" else 10)
            summary.append(
                row(
                    t["portfolio_summary"],
                    m,
                    release_month=m,
                    acquisition_year=2023,
                    property_state=state,
                    msa="31080" if state == "CA" else "26420",
                    active_loans=active,
                    total_upb=active * 250000.0,
                    trouble_loans=trouble,
                    loans_by_tier=[5, 10, 7, trouble - 22],
                    defaults_next_12m=defaults,
                    default_rate=None if live else round(defaults / active, 4),
                    outcome_status="so_far" if live else "complete",
                    pd_p50=0.004,
                    pd_p90=0.012,
                    pd_p99=0.03,
                )
            )
            for scope in ("list", "queue"):
                flagged = trouble if scope == "list" else queue_n
                fair.append(
                    row(
                        t["fairness_report"],
                        m,
                        release_month=m,
                        scope=scope,
                        group_type="state",
                        group_value=state,
                        active_loans=active,
                        flagged_loans=flagged,
                        flag_rate=round(flagged / active, 4),
                        outcome_status="so_far" if live else "complete",
                    )
                )
        for frm, to, n in (("not_listed", "tier_1", 3), ("tier_2", "tier_1", 2), ("tier_1", "defaulted", 1)):
            moves.append(
                row(
                    t["list_movement"],
                    m,
                    release_month=m,
                    from_status=frm,
                    to_status=to,
                    loans=n,
                    upb=n * 2e5,
                )
            )

    _insert(con, t["listed_loans"], listed)
    # The export's own SQL over the same rows, so the test file's typical values are the export's.
    typical = t["typical_values"]
    cols = ", ".join(f'"{c}"' for c in typical.names)
    source = serving_sql.typical_values_sql("listed_loans")
    con.execute(f'INSERT INTO "typical_values" ({cols}) SELECT {cols} FROM ({source}) ORDER BY ALL')
    _insert(con, t["watchlist"], watch)
    _insert(con, t["loan_flags"], flags)
    _insert(con, t["portfolio_summary"], summary)
    _insert(con, t["fairness_report"], fair)
    _insert(con, t["list_movement"], moves)

    live_m = parse_release(LIVE)
    _insert(
        con,
        t["loan_history"],
        [
            row(
                t["loan_history"],
                _months_back(live_m, back),
                loan_id=lid,
                month=_months_back(live_m, back),
                months_delinquent=3 if (lid == TROUBLE_1 and back < 3) else 0,
                in_forbearance=lid == TROUBLE_2 and back < 2,
                current_upb=280000.0,
                current_interest_rate=6.5,
            )
            for lid in LISTED
            for back in range(40)  # 40 months stored; the loan page shows the last 36
        ],
    )
    _insert(
        con,
        t["code_labels"],
        [row(t["code_labels"], live_m, field=f, code=c, label=lab) for f, c, lab in CODE_LABEL_ROWS],
    )
    first = parse_release(RELEASES[0])
    _insert(
        con,
        t["loan_index"],
        [
            *(
                row(
                    t["loan_index"],
                    first,
                    loan_id=lid,
                    acquisition_quarter="2023Q1",
                    last_release=live_m,
                    final_outcome="active",
                )
                for lid in (*LISTED, UNLISTED)
            ),
            row(
                t["loan_index"],
                first,
                loan_id=EXITED,
                acquisition_quarter="2019Q1",
                final_outcome="prepaid",
                outcome_month=date(2021, 5, 1),
            ),
        ],
    )
    _insert(
        con,
        t["model_registry"],
        [
            row(
                t["model_registry"],
                live_m,
                model_version=MODEL_VERSION,
                holdout_release=parse_release("2025-03"),
                promoted=True,
                decision="promoted",
                decision_reason="Test registry row; every metric is made up",
            )
        ],
    )


def build_serving(root: Path, *, mutate: str | None = None) -> Path:
    """Write ``root/serving/{LIVE}/loansight.duckdb`` and ``root/serving/current.json``; return the pointer.

    ``mutate`` adds one more code label, so a rebuild has a different SHA-256 (hot-reload tests).
    """
    db = root / "serving" / LIVE / "loansight.duckdb"
    db.parent.mkdir(parents=True, exist_ok=True)
    db.unlink(missing_ok=True)
    con = duckdb.connect(str(db))
    try:
        for table in SERVING_TABLES.values():
            con.execute(table.duckdb_ddl())
        _fill(con)
        if mutate:
            _insert(con, SERVING_TABLES["code_labels"], [("channel", "B", mutate)])
        problems = check_duckdb(con)
        if problems:
            raise AssertionError(f"test serving file breaks the contract: {problems}")
    finally:
        con.close()
    data = db.read_bytes()
    pointer = ServingPointer(
        live_release=LIVE,
        served_releases=list(RELEASES),
        path=f"serving/{LIVE}/loansight.duckdb",
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data),
        model_version=MODEL_VERSION,
        built_at=datetime(2026, 7, 2, 6, 14, tzinfo=UTC),
    )
    path = root / "serving" / "current.json"
    path.write_text(pointer.model_dump_json(indent=2))
    return path


def write_gold(root: Path) -> Path:
    """``root/gold/{loan_snapshots,loan_outcomes}/release=YYYY-MM/part-0.parquet``, the way D4 writes them."""
    gold = root / "gold"
    con = duckdb.connect()
    try:
        for name in ("loan_snapshots", "loan_outcomes"):
            table = GOLD_TABLES[name]
            con.execute(table.duckdb_ddl())
            for rel in RELEASES:
                m = parse_release(rel)
                rows = [
                    row(
                        table,
                        m,
                        loan_id=lid,
                        release_month=m,
                        **(SNAPSHOT_DEFAULTS if name == "loan_snapshots" else {}),
                    )
                    for lid in (*LISTED, UNLISTED)
                ]
                con.execute(f'DELETE FROM "{name}"')
                _insert(con, table, rows)
                out = gold / name / f"release={rel}" / "part-0.parquet"
                out.parent.mkdir(parents=True, exist_ok=True)
                con.execute(f"COPY \"{name}\" TO '{out}' (FORMAT parquet)")
    finally:
        con.close()
    return gold
