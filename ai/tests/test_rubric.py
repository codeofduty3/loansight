import json
import re

import pytest

from loansight_ai.agents import prompts
from loansight_ai.agents.data_client import LocalDataClient
from loansight_ai.api.service import AIService
from loansight_ai.eval import rubric
from loansight_ai.eval.rubric import CRITERIA, Grade, RubricGrades
from loansight_ai.eval.run_eval import run_rubric
from loansight_ai.eval.sets import LIVE
from loansight_ai.llm.gateway import LLMUnavailable
from loansight_ai.mcp_server.service import DataService
from tests.fakes import FakeLLM, HashEmbedder, build_environment
from tests.test_agents import tier_explanation

LOAN = "100000012345"
STATE = {
    "facts": {"loan_id": LOAN, "credit_score": 640, "months_delinquent_now": 2},
    "flag": {
        "release": "2026-06",
        "rank": 3,
        "tier": 1,
        "rank_in_tier": 3,
        "order_source": "rule",
        "reason": "60 days late now",
        "tier_reason": "60 days late now",
        "pd_calibrated": None,
        "drivers": [],
    },
    "passages": [
        {"chunk_id": "c1", "section_id": "D2-1-01", "title": "Delinquency", "text": "A loan 60 days late ..."}
    ],
    "explanation": {
        "narrative": f"Loan {LOAN} is in tier 1 because it is 60 days late now.",
        "driver_explanations": [{"feature": "tier", "explanation": "60 days late.", "citation_ids": ["c1"]}],
        "caveats": None,
        "confidence": "high",
    },
}


def grades(*scores: int) -> RubricGrades:
    return RubricGrades(**{c: Grade(score=s, reason="r") for c, s in zip(CRITERIA, scores, strict=True)})


async def test_the_judge_sees_the_explainers_input_and_its_explanation():
    llm = FakeLLM({"judge": [grades(5, 4, 5, 5)]})
    g = await rubric.judge(llm, STATE, "t-1")
    assert g.scores() == {"faithfulness": 5, "citations": 4, "clarity": 5, "prohibited": 5}
    call = llm.calls["judge"][0]
    assert call["alias"] == "llm-judge"
    assert all(name in call["system"] for name in CRITERIA)
    sent = json.loads(call["user"])
    assert sent["explainer_instructions"] == prompts.EXPLAIN_SYSTEM  # facts it was told, e.g. the tier rules
    assert sent["explanation"] == STATE["explanation"]
    assert sent["input"]["flag"]["tier_reason"] == "60 days late now"
    assert sent["input"]["passages"][0]["id"] == "c1"


def test_agreement_is_the_mean_gap_between_the_judge_and_each_person():
    rows = [
        {"item": "x01", "grader": "judge", **dict(zip(CRITERIA, (5, 4, 5, 5), strict=True))},
        {"item": "x01", "grader": "dany", **dict(zip(CRITERIA, (4, 4, 5, 5), strict=True))},
        {"item": "x01", "grader": "julio", **dict(zip(CRITERIA, (5, 2, 4, 5), strict=True))},
        {"item": "x02", "grader": "dany", **dict(zip(CRITERIA, (1, 1, 1, 1), strict=True))},  # not judged
    ]
    a = rubric.agreement(rows)
    assert a["faithfulness"] == {"judge_mean": 5, "human_mean": 4.5, "mean_abs_gap": 0.5, "pairs": 2}
    assert a["citations"]["mean_abs_gap"] == 1
    assert a["prohibited"]["mean_abs_gap"] == 0


def test_judge_scores_replace_the_judges_rows_and_keep_peoples(tmp_path):
    path = tmp_path / "grades.csv"
    rubric.write_judge_grades({"x01": dict(zip(CRITERIA, (3, 3, 3, 3), strict=True))}, path)
    with path.open("a") as f:
        f.write("x01,dany,4,4,4,4\n")
    rubric.write_judge_grades({"x01": dict(zip(CRITERIA, (5, 5, 5, 5), strict=True))}, path)
    rows = rubric.read_grades(path)
    assert [(r["grader"], r["faithfulness"]) for r in rows] == [("judge", 5), ("dany", 4)]


def test_the_grading_sheet_names_no_loan(tmp_path):
    entry = rubric.sheet_entry({"id": "x01", "tier": 1}, LOAN, STATE)
    sheet, scores = rubric.write_sheet([entry], tmp_path, "t")
    assert "<loan>" in sheet.read_text()
    assert LOAN not in sheet.read_text()
    assert prompts.EXPLAIN_SYSTEM in sheet.read_text()  # people see what the explainer was told
    assert scores.read_text().splitlines() == [
        "item,grader,faithfulness,citations,clarity,prohibited,notes",
        "x01,,,,,,",
    ]


def test_committed_grades_name_no_loan():
    if rubric.GRADES.exists():
        assert not re.search(r"\b\d{12}\b", rubric.GRADES.read_text())


async def test_a_judge_that_fails_twice_leaves_the_explanation_on_the_sheet(tmp_path, monkeypatch):
    monkeypatch.setattr(rubric, "GRADES", tmp_path / "grades.csv")
    settings = build_environment(tmp_path)
    fail = LLMUnavailable("json_validate_failed")
    llm = FakeLLM({"explain": [tier_explanation], "judge": [fail, fail, grades(4, 3, 5, 5)]})
    svc = AIService(settings, llm=llm, data=LocalDataClient(DataService(settings, embedder=HashEmbedder())))
    pick = f"SELECT loan_id FROM watchlist WHERE release_month = {LIVE} ORDER BY rank LIMIT 1 OFFSET "
    items = [{"id": f"x0{i}", "tier": 1, "rank_in_tier": i, "pick": f"{pick}{i - 1}"} for i in (1, 2)]

    report = await run_rubric(svc, items, delay_s=0)

    assert (report["n"], report["judged"]) == (2, 1)
    assert "json_validate_failed" in report["items"][0]["judge_error"]
    assert [(r["item"], r["grader"]) for r in rubric.read_grades(rubric.GRADES)] == [("x02", "judge")]
    sheet = next((settings.var_dir / "eval").glob("rubric_sheet_*.md")).read_text()
    assert "## x01" in sheet
    assert "## x02" in sheet


def test_peoples_score_files_are_checked_and_added_without_notes(tmp_path):
    path = tmp_path / "grades.csv"
    rubric.write_judge_grades({"x01": dict(zip(CRITERIA, (5, 1, 5, 5), strict=True))}, path)
    head = "item,grader,faithfulness,citations,clarity,prohibited,notes\n"
    dany = tmp_path / "dany.csv"
    dany.write_text(head + "x01,Dany,4,2,5,5,credit score 640 looks low\n")
    assert rubric.add_human_grades([dany], path) == ["dany"]
    assert "credit score" not in path.read_text()
    assert [(r["grader"], r["citations"]) for r in rubric.read_grades(path)] == [("judge", 1), ("dany", 2)]

    dany.write_text(head + "x01,dany,4,3,5,5,\n")  # graded again: replaces, doesn't add
    rubric.add_human_grades([dany], path)
    assert [(r["grader"], r["citations"]) for r in rubric.read_grades(path)] == [("judge", 1), ("dany", 3)]

    for bad in ("x01,,4,3,5,5,", "x09,julio,4,3,5,5,", "x01,julio,4,6,5,5,", "x01,julio,4,,5,5,"):
        (tmp_path / "bad.csv").write_text(head + bad + "\n")
        with pytest.raises(ValueError, match=r"bad\.csv line 2"):
            rubric.add_human_grades([tmp_path / "bad.csv"], path)
