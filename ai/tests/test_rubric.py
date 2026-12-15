import json
import re

from loansight_ai.eval import rubric
from loansight_ai.eval.rubric import CRITERIA, Grade, RubricGrades
from tests.fakes import FakeLLM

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
    assert scores.read_text().splitlines() == [
        "item,grader,faithfulness,citations,clarity,prohibited,notes",
        "x01,,,,,,",
    ]


def test_committed_grades_name_no_loan():
    if rubric.GRADES.exists():
        assert not re.search(r"\b\d{12}\b", rubric.GRADES.read_text())
