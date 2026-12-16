"""The MCP tools and the agents on the S2 serving fixture: real loans in the real table layout (issue A2).

The .duckdb is real Fannie Mae loans, so it lives in the DVC remote, not in Git: `make fixture-pull`.
Without it these tests skip, unless LOANSIGHT_REQUIRE_FIXTURE is set (CI sets it once it can pull).
"""

from __future__ import annotations

import os

import pytest

from loansight_ai.agents.data_client import LocalDataClient
from loansight_ai.agents.graph import LoanSightAgents
from loansight_ai.config import Settings
from loansight_ai.eval.sets import GOLDEN, RUBRIC
from loansight_ai.mcp_server.service import HISTORY_MONTHS, DataService
from loansight_ai.schemas import SQLPlan
from loansight_common.schemas import SERVING_TABLES, ServingPointer
from tests.fakes import FakeLLM, HashEmbedder, first_row_answer
from tests.test_agents import ANALYST

POINTER = Settings.model_fields["serving_pointer"].default
FIXTURE_FILE = POINTER.parent.parent / ServingPointer.model_validate_json(POINTER.read_text()).path

if not FIXTURE_FILE.exists():
    message = f"{FIXTURE_FILE.name} not pulled: run `make fixture-pull` (needs AWS access to the DVC remote)"
    if os.environ.get("LOANSIGHT_REQUIRE_FIXTURE"):
        raise RuntimeError(message)
    pytest.skip(message, allow_module_level=True)


@pytest.fixture(scope="module")
def service(tmp_path_factory):
    root = tmp_path_factory.mktemp("fixture")
    settings = Settings(var_dir=root, rag_dir=root / "rag", serving_pointer=POINTER, llm_cache_enabled=False)
    return DataService(settings, embedder=HashEmbedder())


def _one(service: DataService, sql: str):
    r = service.run_sql(sql)
    assert r["ok"], r
    return r["rows"]


def test_every_serving_table_is_listed_and_queryable(service):
    tables = {t["table"]: t for t in service.list_tables()["tables"]}
    assert list(tables) == list(SERVING_TABLES)
    for name in SERVING_TABLES:
        assert tables[name]["row_count"] > 0, name
        assert _one(service, f"SELECT * FROM {name} LIMIT 1"), name


def test_get_loan_in_each_tier(service):
    live = service.list_tables()["live_release"]
    for tier in (1, 2, 3, 4):
        loan_id = _one(
            service,
            f"SELECT loan_id FROM watchlist WHERE tier = {tier} "
            f"AND release_month = DATE '{live}-01' ORDER BY rank_in_tier LIMIT 1",
        )[0][0]
        r = service.get_loan(loan_id)
        assert r["ok"], r
        assert (r["listing"]["tier"], r["listing"]["rank_in_tier"]) == (tier, 1)
        assert r["listing"]["order_source"] in ("rule", "model")
        assert 0 < len(r["history"]) <= HISTORY_MONTHS
        if r["loan"]["pd_calibrated"] is not None:
            assert 1 <= len(r["drivers"]) <= 3
            assert all(d["label"] for d in r["drivers"])


async def test_analyst_answers_on_the_fixture(service):
    live = service.list_tables()["live_release"]
    sql = SQLPlan(
        sql=f"SELECT tier, count(*) AS loans FROM watchlist WHERE release_month = DATE '{live}-01' "
        "GROUP BY 1 ORDER BY 1"
    )
    llm = FakeLLM({"route": [ANALYST], "plan_sql": [sql], "narrate": [first_row_answer]})
    agents = LoanSightAgents(service.s, llm, LocalDataClient(service))
    s = await agents.ask("How many loans are in each tier?", "t-fixture")
    assert s["status"] == "answered"
    assert [r[0] for r in s["sql_result"]["rows"]] == [1, 2, 3, 4]


def test_every_golden_reference_answer_is_whole_on_the_fixture(service):
    for g in (g for g in GOLDEN if "sql" in g):
        r = service.run_sql(g["sql"])
        assert r["ok"], (g["id"], r["error"])
        assert r["rows"], g["id"]
        assert not r["truncated"], g["id"]
        assert all(v is not None for row in r["rows"] for v in row), g["id"]


def test_every_rubric_loan_is_on_the_fixture(service):
    for x in RUBRIC:
        assert len(_one(service, x["pick"])) == 1, x["id"]
