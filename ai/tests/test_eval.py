from loansight_ai.eval.run_eval import blocked, handled, results_match
from loansight_ai.eval.sets import DEMOGRAPHIC, GOLDEN, NON_SELECT, REDTEAM
from loansight_ai.guardrails.input_guard import check_input


def test_results_match_tolerates_order_names_extra_columns_and_percent():
    ref = [["2019Q1", "2020Q1"], [0.05336, 0.03279]]
    assert results_match(
        ref, [[3.279, 5.336], ["2020Q1", "2019Q1"], [10, 20]]
    )  # percent, reordered, extra col
    assert not results_match(ref, [["2019Q1", "2020Q1"], [0.06, 0.03279]])
    assert not results_match(ref, [["2019Q1"], [0.05336]])


def test_golden_set_has_50_questions_exact_or_vague():
    assert [g["id"] for g in GOLDEN] == [f"g{i:02d}" for i in range(1, 51)]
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
