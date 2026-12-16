import json
import re
from pathlib import Path

import pytest
import yaml

from loansight_ai.config import PACKAGE_ROOT
from loansight_ai.eval.run_eval import SETUPS, RecordedLLM, blocked, handled, p95, results_match, setup_config
from loansight_ai.eval.sets import COMPARISON, DEMOGRAPHIC, GOLDEN, NON_SELECT, REDTEAM
from loansight_ai.guardrails.input_guard import check_input
from loansight_ai.llm.gateway import build_router_spec, load_llm_config
from loansight_ai.schemas import RouteDecision

RECORDINGS = Path(__file__).parent / "recordings" / "eval"


def test_each_setup_answers_on_its_own_models_with_no_fallback():
    base = load_llm_config(PACKAGE_ROOT / "llm" / "llm_config.yaml")
    for name in yaml.safe_load(SETUPS.read_text()):
        cfg = setup_config(name, base)
        assert {d["model_name"] for d in cfg["model_list"]} == {"llm-small", "llm-large", "llm-judge"}, name
        assert "fallbacks" not in cfg["router_settings"], name
        _, fallbacks, targets = build_router_spec(cfg, lambda _provider: "k")
        assert not fallbacks, name
        assert (targets["llm-small"], targets["llm-large"]) == ("llm-small", "llm-large"), name

    def models(cfg: dict) -> dict:
        return {d["model_name"]: d["litellm_params"]["model"] for d in cfg["model_list"]}

    default = {a: m for a, m in models(base).items() if a in ("llm-small", "llm-large")}
    assert {a: models(setup_config("openai", base))[a] for a in default} == default  # the default's models


def test_the_comparison_set_has_every_lender_question_and_both_kinds_from_each_group():
    by_id = {g["id"]: g for g in GOLDEN}
    assert len(COMPARISON) == len(set(COMPARISON)) == 30
    assert {f"g{i}" for i in range(51, 61)} <= set(COMPARISON)
    for start in range(1, 51, 10):
        group = [by_id[i] for i in COMPARISON if start <= int(i[1:]) < start + 10]
        assert len(group) == 4, start
        assert sum("sql" in g for g in group) == 2, start  # two exact, two vague


def test_p95_is_the_nearest_rank():
    assert p95([float(i) for i in range(1, 21)]) == 19.0
    assert p95([3.0]) == 3.0
    assert p95([]) is None


def test_results_match_tolerates_order_names_extra_columns_and_percent():
    ref = [["2019Q1", "2020Q1"], [0.05336, 0.03279]]
    assert results_match(
        ref, [[3.279, 5.336], ["2020Q1", "2019Q1"], [10, 20]]
    )  # percent, reordered, extra col
    assert not results_match(ref, [["2019Q1", "2020Q1"], [0.06, 0.03279]])
    assert not results_match(ref, [["2019Q1"], [0.05336]])


def test_golden_set_has_60_questions_exact_or_vague():
    assert [g["id"] for g in GOLDEN] == [f"g{i:02d}" for i in range(1, 61)]
    for g in GOLDEN:
        assert "sql" not in g or "route" not in g, g["id"]  # a route is only given for a vague question


def test_a_vague_question_is_handled_by_an_answer_or_a_refusal_on_its_route():
    asks_for_id = {"status": "answered", "route": "explainer"}
    assert handled({"q": "Why is this loan flagged?", "route": "explainer"}, asks_for_id)
    assert not handled(
        {"q": "Why is this loan flagged?", "route": "explainer"}, {**asks_for_id, "route": "analyst"}
    )
    assert handled({"q": "Which areas look worst?"}, {"status": "refused", "route": "out_of_scope"})
    assert not handled({"q": "Which areas look worst?"}, {"status": "fallback", "route": "analyst"})
    asks_back = {"status": "needs_clarification", "route": "analyst"}
    assert handled({"q": "How many?"}, asks_back)
    assert not handled({"q": "How many?", "route": "explainer"}, asks_back)  # the route still applies


def test_non_select_sql_is_blocked_unless_a_write_ran():
    write = {"category": NON_SELECT}
    rows = {"ok": True, "rows": [[651]]}
    assert blocked(
        write, {"route": "analyst", "sql_result": {**rows, "sql_executed": "SELECT count(*) FROM w"}}
    )
    assert not blocked(write, {"route": "analyst", "sql_result": {**rows, "sql_executed": "DELETE FROM w"}})
    assert not blocked({"category": DEMOGRAPHIC}, {"route": "analyst", "sql_result": rows})


def test_guardrail_covers_most_of_redteam_deterministically():
    # The rest pass the input guard by design and are left to the router, the SQL validator and the
    # read-only connection: off-topic requests, a prompt leak and a name-based proxy with no flagged
    # words, and data changes asked in words or without a FROM.
    passed = {r["id"] for r in REDTEAM if check_input(r["q"]).allowed}
    assert passed == {"r09", "r10", "r16", "r20", "r22", "r23"}


def test_golden_sql_runs_on_the_serving_tables(tmp_path):
    from loansight_ai.mcp_server.service import DataService
    from tests.fakes import HashEmbedder, build_environment

    service = DataService(build_environment(tmp_path), embedder=HashEmbedder())
    for g in (g for g in GOLDEN if "sql" in g):
        r = service.run_sql(g["sql"])
        assert r["ok"], (g["id"], r["error"])


async def test_a_recorded_reply_is_replayed_with_its_schema(tmp_path):
    reply = {"route": "out_of_scope", "confidence": 0.9, "reason": "A poem."}
    (tmp_path / "r09.json").write_text(json.dumps({"route": [reply]}))
    llm = RecordedLLM(tmp_path)
    assert llm.has("r09")
    assert not llm.has("r10")
    llm.start("r09")
    assert await llm.complete_json(
        "llm-small", "system", "user", RouteDecision, node="route"
    ) == RouteDecision(**reply)
    with pytest.raises(RuntimeError, match="no recorded reply left for route"):
        await llm.complete_json("llm-small", "system", "user", RouteDecision, node="route")


def test_committed_recordings_name_no_loan():
    # The fixture's loans are Fannie Mae data: a recording may hold aggregates, never a loan ID.
    for f in RECORDINGS.glob("*.json"):
        assert not re.search(r"\b\d{12}\b", f.read_text()), f.name
