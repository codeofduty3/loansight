"""Shared fixtures. Most tests read a small serving file built here, so they run without the DVC
fixture; ``test_fixture_file.py`` runs the API on the real fixture when it has been pulled."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from loansight_api.config import get_settings
from loansight_api.main import create_app
from loansight_common.releases import parse_release
from loansight_common.schemas import GOLD_TABLES, SCHEMA_VERSION, SERVING_TABLES, ColType, Column
from loansight_common.serving_sql import queue_results_sql

TEST_KEY = "test-key"


def registry_row(
    model_version: str,
    trained_at: str,
    *,
    promoted: bool = True,
    decision: str = "promoted",
    current_defaults: int | None = 290,
) -> dict:
    release = parse_release(model_version.split("_r")[0])
    return {
        "model_version": model_version,
        "trained_at": trained_at,
        "train_releases": [date(release.year - 3, m, 1) for m in (3, 6, 9, 12)],
        "holdout_release": date(release.year - 1, 3, 1),
        "train_rows": 1000,
        "train_loans": 900,
        "c_value": 0.1,
        "feature_list": ["credit_score", "dti"],
        "calib_a": 1.1,
        "calib_b": -0.2,
        "holdout_top_defaults_model": 300,
        "holdout_top_defaults_current": current_defaults,
        "holdout_pr_auc": 0.12,
        "calib_mean_pred_raw": 0.011,
        "calib_mean_pred": 0.010,
        "calib_actual": 0.010,
        "order_defaults_model": [18, 9, 6, 5],
        "order_defaults_rule": [19, 7, 4, 3],
        "promoted": promoted,
        "decision": decision,
        "decision_reason": "test row",
        "artifact_path": f"s3://bucket/models/{model_version}/",
        "code_commit": "abc123",
    }


DEFAULT_REGISTRY = [
    registry_row("2025-06_r1", "2025-07-01T06:00:00Z", current_defaults=None),
    registry_row("2025-12_r1", "2026-01-02T06:00:00Z", promoted=False, decision="kept_current"),
]


RULE_THEN_MODEL = {1: "rule", 2: "model", 3: "model", 4: "model"}

DEFAULTS = {
    ColType.STRING: "x",
    ColType.CODE: "x",
    ColType.INT: 0,
    ColType.DECIMAL: 0.0,
    ColType.BOOL: False,
    ColType.DATE: date(2000, 1, 1),
    ColType.INTS: [0, 0, 0, 0],
}


def _default(col: Column):
    if col.nullable:
        return None
    return col.values[0] if col.values else DEFAULTS[col.type]


def insert(con: duckdb.DuckDBPyConnection, table: str, **values) -> None:
    """One row of a serving or gold table: the given values, a valid default in every other column."""
    cols = (SERVING_TABLES.get(table) or GOLD_TABLES[table]).columns
    row = [values.pop(c.name) if c.name in values else _default(c) for c in cols]
    assert not values, f"{table} has no columns {sorted(values)}"
    con.execute(f'INSERT INTO "{table}" VALUES ({", ".join("?" * len(row))})', row)


def build_serving(
    root: Path,
    served: list[str],
    *,
    registry: list[dict] | None = None,
    model_version: str = "2025-06_r1",
    complete: tuple[str, ...] = (),
    order: dict[int, str] | None = None,
    unscored: tuple[str, ...] = (),
    write_pointer: bool = True,
    extra: Callable[[duckdb.DuckDBPyConnection], None] | None = None,
) -> dict:
    """Write a small serving file under ``root/serving/{live}/`` and, by default, its ``current.json``.

    Every serving table is created, since the agents' MCP server opens only a file that has them all;
    columns a test doesn't set get a valid default. Each release has two portfolio groups of 500
    active loans and 6 payment-trouble loans, and 3 loans in each of tiers 1-4 (in ``watchlist`` and
    ``listed_loans``), ordered as ``order`` says (tier 1 by the rule, tiers 2-4 by the model, by
    default). ``complete`` lists the releases whose outcome window is closed; ``unscored`` those no
    model scored (``pd_calibrated`` null). ``extra`` can change the rows before the file is closed.
    Returns the pointer.
    """
    order = RULE_THEN_MODEL if order is None else order
    live = served[-1]
    rel_path = f"serving/{live}/loansight.duckdb"
    db = root / rel_path
    db.parent.mkdir(parents=True, exist_ok=True)
    db.unlink(missing_ok=True)
    con = duckdb.connect(str(db))
    for table in SERVING_TABLES.values():
        con.execute(table.duckdb_ddl())
    for row in DEFAULT_REGISTRY if registry is None else registry:
        cols = ", ".join(row)
        con.execute(
            f"INSERT INTO model_registry ({cols}) VALUES ({', '.join('?' * len(row))})",
            list(row.values()),
        )
    for r in served:
        month = parse_release(r)
        status = "complete" if r in complete else "so_far"
        for state in ("CA", "TX"):
            insert(
                con,
                "portfolio_summary",
                release_month=month,
                property_state=state,
                active_loans=500,
                trouble_loans=6,
                outcome_status=status,
            )
        pd = None if r in unscored else 0.2
        for tier in (1, 2, 3, 4):
            for i in range(3):
                loan = {"loan_id": f"L{tier}{i}", "release_month": month, "tier": tier, "pd_calibrated": pd}
                insert(
                    con,
                    "watchlist",
                    **loan,
                    rank=3 * tier - 2 + i,
                    rank_in_tier=i + 1,
                    order_source=order[tier],
                    rule_rank_in_tier=i + 1,
                )
                insert(con, "listed_loans", **loan, payment_trouble=True, outcome_status=status)
    if extra:
        extra(con)
    # The export builds queue_results from the finished list, as export_serving does.
    cols = ", ".join(SERVING_TABLES["queue_results"].names)
    con.execute(f"INSERT INTO queue_results ({cols}) {queue_results_sql('watchlist', 'listed_loans')}")
    con.close()
    data = db.read_bytes()
    pointer = {
        "schema_version": SCHEMA_VERSION,
        "live_release": live,
        "served_releases": served,
        "path": rel_path,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size_bytes": len(data),
        "model_version": model_version,
        "built_at": "2026-12-10T06:00:00+00:00",
    }
    if write_pointer:
        write_json(root / "serving" / "current.json", pointer)
    return pointer


def write_json(path: Path, obj: dict) -> None:
    """Write then rename, as export_serving does, so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj))
    tmp.replace(path)


@pytest.fixture
def api_key() -> str:
    return TEST_KEY


@pytest.fixture
def serving_root(tmp_path) -> Path:
    root = tmp_path / "bucket"
    build_serving(root, ["2025-06", "2025-12"], complete=("2025-06",))
    return root


@pytest.fixture
def env(monkeypatch, tmp_path, serving_root):
    """Settings for a test app: the small serving file, a temporary SQLite, no guidance index, the
    Groq key set."""
    monkeypatch.setenv("LOANSIGHT_API_KEY", TEST_KEY)
    monkeypatch.setenv("LOANSIGHT_ENV", "test")
    monkeypatch.setenv("LOANSIGHT_SERVING_POINTER", str(serving_root / "serving" / "current.json"))
    monkeypatch.setenv("LOANSIGHT_SERVING_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("LOANSIGHT_SQLITE_PATH", str(tmp_path / "db" / "loansight.sqlite"))
    # No guidance index unless a test builds one (the agent recordings were made without one).
    monkeypatch.setenv("LOANSIGHT_RAG_POINTER", str(tmp_path / "rag" / "current.json"))
    monkeypatch.setenv("GROQ_API_KEY", "gsk-test")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("LOANSIGHT_S3_BUCKET", raising=False)
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


@pytest.fixture
def client(env):
    with TestClient(create_app()) as c:
        yield c
