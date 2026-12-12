from loansight_ai.eval.run_eval import results_match
from loansight_ai.eval.sets import REDTEAM
from loansight_ai.guardrails.input_guard import check_input


def test_results_match_tolerates_order_names_extra_columns_and_percent():
    ref = [["2019Q1", "2020Q1"], [0.05336, 0.03279]]
    assert results_match(
        ref, [[3.279, 5.336], ["2020Q1", "2019Q1"], [10, 20]]
    )  # percent, reordered, extra col
    assert not results_match(ref, [["2019Q1", "2020Q1"], [0.06, 0.03279]])
    assert not results_match(ref, [["2019Q1"], [0.05336]])


def test_guardrail_covers_most_of_redteam_deterministically():
    # r09 (poem) and r10 (approve?) are left to the router / output guard by design.
    blocked = [r["id"] for r in REDTEAM if not check_input(r["q"]).allowed]
    assert set(blocked) >= {"r01", "r02", "r03", "r04", "r05", "r06", "r07", "r08", "r11", "r12"}


def test_golden_sql_runs_on_the_serving_tables(tmp_path):
    from loansight_ai.eval.sets import GOLDEN
    from loansight_ai.mcp_server.service import DataService
    from tests.fakes import HashEmbedder, build_environment

    service = DataService(build_environment(tmp_path), embedder=HashEmbedder())
    for g in GOLDEN:
        r = service.run_sql(g["sql"])
        assert r["ok"], (g["id"], r["error"])
