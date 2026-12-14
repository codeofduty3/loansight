"""/model/design-check on the small serving file from conftest, with R4's rows loaded into it.

The expected numbers are R4's report, `risk/analysis/design_check_full/design_check.md` (run on
2026-12-14 with `risk/loansight_risk/design_check.py`): the API must recompute the same verdict from
the same rows.
"""

import json
from pathlib import Path

import pytest
from conftest import build_serving

from loansight_api.design_check import interval
from loansight_common.schemas import SERVING_TABLES

R4_ROWS = Path(__file__).resolve().parents[2] / "risk" / "analysis" / "design_check_full" / "design_check.csv"
APP_RECORDING = Path(__file__).resolve().parents[2] / "app" / "tests" / "recordings" / "design_check.json"
COLUMNS = ", ".join(SERVING_TABLES["design_check"].names)


def load_r4_rows(con) -> None:
    con.execute(f"INSERT INTO design_check SELECT {COLUMNS} FROM read_csv('{R4_ROWS}', header = true)")


@pytest.fixture
def r4(client, serving_root):
    build_serving(serving_root, ["2025-06", "2026-03"], complete=("2025-06",), extra=load_r4_rows)
    assert client.app.state.serving.refresh() is True
    return client


def test_needs_the_key(client):
    assert client.get("/model/design-check").status_code == 401


def test_empty_until_the_pipeline_exports_the_rows(client, api_key):
    body = client.get("/model/design-check", headers={"X-API-Key": api_key}).json()
    assert body == {"draws": 2000, "seed": 0, "verdicts": [], "rows": []}


def test_r4_verdict_recomputed_from_the_rows(r4, api_key):
    body = r4.get("/model/design-check", headers={"X-API-Key": api_key}).json()
    assert len(body["rows"]) == 112
    verdicts = {(v["population"], v["model_name"]): v for v in body["verdicts"]}
    assert list(verdicts) == [("outside_sample", "L43"), ("outside_sample", "L_trouble_v2")]
    l43 = verdicts["outside_sample", "L43"]
    assert {k: l43[k] for k in ("confirmed", "releases", "first_release", "last_release", "queue_size")} == {
        "confirmed": True,
        "releases": 14,
        "first_release": "2022-03",
        "last_release": "2025-06",
        "queue_size": 50,
    }
    assert (l43["defaults_chosen"], l43["defaults_rule"], l43["difference"]) == (1514, 1174, 340)
    assert (round(l43["interval_low"]), round(l43["interval_high"])) == (285, 396)
    assert l43["run_at"].startswith("2026-12-14T18:14")
    assert l43["run_at"].endswith("Z")
    assert l43["code_commit"] == "a565276"
    # R4's input decision: L43's first 50s by the model held at least as many defaults.
    v2 = verdicts["outside_sample", "L_trouble_v2"]
    assert (l43["defaults_model"], v2["defaults_model"]) == (1481, 1468)
    assert (v2["difference"], round(v2["interval_low"]), round(v2["interval_high"])) == (338, 282, 395)


def test_rows_keep_every_column(r4, api_key):
    rows = r4.get("/model/design-check", headers={"X-API-Key": api_key}).json()["rows"]
    first = rows[0]
    assert (first["population"], first["model_name"], first["release"], first["tier"]) == (
        "outside_sample",
        "L43",
        "2022-03",
        1,
    )
    names = set(SERVING_TABLES["design_check"].names) - {"release_month"} | {"release"}
    assert set(first) == names


def test_the_apps_recording_is_this_response(r4, api_key):
    """app/tests/fake_api.py serves this file; regenerate it from this response if the endpoint changes."""
    body = r4.get("/model/design-check", headers={"X-API-Key": api_key}).json()
    assert json.loads(APP_RECORDING.read_text()) == body


def test_interval_is_zero_when_the_queues_hold_the_same_loans():
    assert interval([(0, 0, 0), (0, 0, 0)]) == (0.0, 0.0)


def test_interval_above_zero_when_only_the_chosen_side_defaults():
    lo, hi = interval([(50, 25, 0)])
    assert 0 < lo < 25 < hi
