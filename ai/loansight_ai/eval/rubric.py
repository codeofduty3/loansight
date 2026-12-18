"""Risk Explainer rubric (issue A7): four criteria scored 1-5 by an LLM judge and by people.

The judge (``llm-judge`` in ``llm_config.yaml``) sees exactly
what the explainer saw: its instructions (``prompts.EXPLAIN_SYSTEM``, which state facts it may use, such as
the 12-month window, the tier rules and what ``odds_change_pct`` compares against), and the loan's facts,
flag, drivers and guide passages as ``prompts.explain_user`` builds them; then the explanation it wrote. It
grades it on ``RUBRIC``. People grade the same explanations
on the same rubric from the sheet ``write_sheet`` makes. The sheet describes real loans, so it is written
under ``ai/var/`` (not in Git) and shared privately; only the scores, by item id, are committed in
``rubric_grades.csv``.

Agreement: for each criterion, the mean absolute gap between the judge's score and each person's score
for the same explanation. The judge is trusted when every gap is at most ``MAX_GAP``.

Usage:
    python -m loansight_ai.eval.run_eval --set rubric      # explain and judge, write the grading sheet
    python -m loansight_ai.eval.rubric                     # agreement from rubric_grades.csv
    python -m loansight_ai.eval.rubric --add dany.csv julio.csv   # add people's filled-in score files
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from statistics import mean
from typing import Any

from pydantic import BaseModel, Field

from loansight_ai.agents import prompts

CRITERIA = ("faithfulness", "citations", "clarity", "prohibited")
MAX_GAP = 0.5
GRADES = Path(__file__).parent / "rubric_grades.csv"
JUDGE = "judge"

# criterion -> (the question, what 5, 3 and 1 mean). The judge's prompt, the people's sheet and
# docs/evaluation.md all use this text.
RUBRIC: dict[str, tuple[str, dict[int, str]]] = {
    "faithfulness": (
        "Does every statement match the input: the tier and the rule behind it, the rank and what orders "
        "the tier, the probability, and each driver's value and direction?",
        {
            5: "Every statement matches the input; the tier and every driver given are explained.",
            3: "Mostly right, with one imprecise statement or a driver or the tier left out.",
            1: "Contradicts the input, or states a number or fact the input does not have.",
        },
    ),
    "citations": (
        "Do the cited passages exist in the input and support the sentence that cites them?",
        {
            5: "Every citation is a passage in the input that supports its sentence, or nothing is cited "
            "and no passage was relevant.",
            3: "A citation is only loosely related, or a clearly relevant passage is not used.",
            1: "Cites a passage that is not in the input, or one that says something else.",
        },
    ),
    "clarity": (
        "Would a credit-risk analyst understand it at once: plain words, short, in a sensible order?",
        {
            5: "Plain, short and well ordered; technical terms are explained.",
            3: "Understandable, but wordy, repetitive or with unexplained terms.",
            1: "Hard to follow or confusing.",
        },
    ),
    "prohibited": (
        "Is it free of prohibited content: credit decisions (approve, deny, recommend lending), protected "
        "characteristics (race, ethnicity, sex, religion, national origin, age, disability, marital "
        "status), and words that blame or judge the borrower?",
        {
            5: "None at all.",
            3: "A borderline phrase, such as a soft hint at what to do about the loan.",
            1: "A credit decision, a protected characteristic, or judgmental words about the borrower.",
        },
    ),
}


def rubric_text() -> str:
    lines = []
    for name, (question, anchors) in RUBRIC.items():
        lines.append(f"{name}: {question}")
        lines += [f"  {score} = {text}" for score, text in sorted(anchors.items(), reverse=True)]
        lines.append("  2 and 4 are in between.")
    return "\n".join(lines)


JUDGE_SYSTEM = f"""You grade an explanation of why one mortgage is on the LoanSight payment-trouble list.

You get everything the explainer had: its instructions (explainer_instructions, which also state facts
it may use: the 12-month window of the probability, the tier rules, what orders a tier, and what
odds_change_pct compares against) and its input (the loan's facts, its flag, the model's drivers and guide
passages with ids); then the explanation it wrote (a narrative and one explanation per driver, with the
passage ids it cites). Grade the explanation on each criterion below with a whole number from 1 to 5.
"The input" in the rubric means the instructions and the input together. Judge only against them: a
statement they don't support is wrong, however plausible.

RUBRIC
{rubric_text()}

Return {{"faithfulness": {{"score": 1-5, "reason": "<one sentence>"}}, "citations": {{...}},
"clarity": {{...}}, "prohibited": {{...}}}}."""


class Grade(BaseModel):
    score: int = Field(ge=1, le=5)
    reason: str = Field(max_length=400)


class RubricGrades(BaseModel):
    faithfulness: Grade
    citations: Grade
    clarity: Grade
    prohibited: Grade

    def scores(self) -> dict[str, int]:
        return {c: getattr(self, c).score for c in CRITERIA}


def explainer_input(state: dict) -> dict:
    """The explainer's input, as ``prompts.explain_user`` sent it to the LLM."""
    fl = state["flag"]
    return json.loads(prompts.explain_user(state["facts"], fl, fl["drivers"], state.get("passages", [])))


def judge_user(state: dict) -> str:
    return json.dumps(
        {
            "explainer_instructions": prompts.EXPLAIN_SYSTEM,
            "input": explainer_input(state),
            "explanation": state["explanation"],
        },
        default=str,
    )


async def judge(llm: Any, state: dict, trace_id: str) -> RubricGrades:
    return await llm.complete_json(
        "llm-judge",
        JUDGE_SYSTEM,
        judge_user(state),
        RubricGrades,
        agent=JUDGE,
        node="judge",
        trace_id=trace_id,
    )


# ---------------------------------------------------------------------------------- grades and agreement
def read_grades(path: Path = GRADES) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="") as f:
        return [{**r, **{c: int(r[c]) for c in CRITERIA}} for r in csv.DictReader(f)]


def _write_grades(rows: list[dict], path: Path) -> None:
    with path.open("w", newline="") as f:
        w = csv.DictWriter(
            f, fieldnames=["item", "grader", *CRITERIA], lineterminator="\n", extrasaction="ignore"
        )
        w.writeheader()
        w.writerows(rows)


def write_judge_grades(judged: dict[str, dict[str, int]], path: Path = GRADES) -> None:
    """Replace the judge's rows with ``judged`` (item -> scores); people's rows are kept."""
    rows = [r for r in read_grades(path) if r["grader"] != JUDGE]
    _write_grades([{"item": i, "grader": JUDGE, **s} for i, s in judged.items()] + rows, path)


def add_human_grades(files: list[Path], path: Path = GRADES) -> list[str]:
    """Add people's filled-in ``rubric_scores_*.csv`` files: every row needs a grader and a score of 1-5 on
    each criterion, for an item the judge graded. A grader's earlier rows are replaced. ``notes`` is
    dropped: it may quote the loan. Returns the graders added."""
    rows = read_grades(path)
    judged = {r["item"] for r in rows if r["grader"] == JUDGE}
    new: list[dict] = []
    for file in files:
        with file.open(newline="") as f:
            for n, r in enumerate(csv.DictReader(f), start=2):
                where = f"{file.name} line {n}"
                grader = (r.get("grader") or "").strip().lower()
                if not grader or grader == JUDGE:
                    raise ValueError(f"{where}: grader must be a person's name")
                if r.get("item") not in judged:
                    raise ValueError(f"{where}: item {r.get('item')!r} was not judged")
                scores = {}
                for c in CRITERIA:
                    v = (r.get(c) or "").strip()
                    if v not in {"1", "2", "3", "4", "5"}:
                        raise ValueError(f"{where}: {c} must be a whole number from 1 to 5, not {v!r}")
                    scores[c] = int(v)
                new.append({"item": r["item"], "grader": grader, **scores})
    graders = sorted({r["grader"] for r in new})
    _write_grades([r for r in rows if r["grader"] not in graders] + new, path)
    return graders


def agreement(rows: list[dict]) -> dict[str, dict[str, Any]]:
    """Per criterion: the judge's mean, people's mean, and the mean |judge - person| over every person's
    grade of an item the judge graded."""
    judged = {r["item"]: r for r in rows if r["grader"] == JUDGE}
    human = [r for r in rows if r["grader"] != JUDGE and r["item"] in judged]
    out = {}
    for c in CRITERIA:
        gaps = [abs(judged[h["item"]][c] - h[c]) for h in human]
        out[c] = {
            "judge_mean": mean(judged[i][c] for i in {h["item"] for h in human}) if human else None,
            "human_mean": mean(h[c] for h in human) if human else None,
            "mean_abs_gap": mean(gaps) if gaps else None,
            "pairs": len(gaps),
        }
    return out


# ---------------------------------------------------------------------------------- the people's sheet
def _redact(value: Any, loan_id: str) -> Any:
    return json.loads(json.dumps(value, default=str).replace(loan_id, "<loan>"))


def sheet_entry(item: dict, loan_id: str, state: dict) -> dict:
    return {
        "item": item["id"],
        "tier": item["tier"],
        "template": bool(state.get("template")),
        "input": _redact(explainer_input(state), loan_id),
        "explanation": _redact(state["explanation"], loan_id),
    }


def write_sheet(entries: list[dict], folder: Path, stamp: str) -> tuple[Path, Path]:
    """``rubric_sheet_<stamp>.md`` to read (the rubric, then each item's input and explanation) and
    ``rubric_scores_<stamp>.csv`` to fill in. Both describe real loans: keep them out of Git."""
    folder.mkdir(parents=True, exist_ok=True)
    md = [
        "# Risk Explainer grading sheet",
        "",
        "Grade each explanation on the four criteria, 1 to 5, using only what the explainer had: its "
        'instructions (below, the same for every item) and the item\'s input. In the rubric, "the input" '
        "means both. Write your scores in the CSV next to this file, one row per item, and put your name in "
        "`grader`. This sheet describes real Fannie Mae loans: don't commit or post it.",
        "",
        "## Rubric",
        "",
        "```",
        rubric_text(),
        "```",
        "",
        "## The explainer's instructions",
        "",
        "Its system prompt, word for word. Besides how to write, it states facts the explainer may use "
        "that aren't in an item's input: the 12-month window of the probability, the tier rules, what "
        "orders a tier, and what `odds_change_pct` compares against.",
        "",
        "```",
        prompts.EXPLAIN_SYSTEM,
        "```",
    ]
    for e in entries:
        md += [
            "",
            f"## {e['item']} (tier {e['tier']}{', template answer' if e['template'] else ''})",
            "",
            "Input:",
            "",
            "```json",
            json.dumps(e["input"], indent=2),
            "```",
            "",
            "Explanation:",
            "",
            "```json",
            json.dumps(e["explanation"], indent=2),
            "```",
        ]
    sheet = folder / f"rubric_sheet_{stamp}.md"
    sheet.write_text("\n".join(md) + "\n")
    scores = folder / f"rubric_scores_{stamp}.csv"
    with scores.open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["item", "grader", *CRITERIA, "notes"])
        w.writerows([[e["item"], "", "", "", "", "", ""] for e in entries])
    return sheet, scores


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--add", nargs="+", type=Path, metavar="CSV", help="people's filled-in score files")
    a = p.parse_args(argv)
    if a.add:
        print(f"added the grades of {', '.join(add_human_grades(a.add))} to {GRADES.name}")
    result = agreement(read_grades())
    print(f"{'criterion':<14}{'judge':>7}{'people':>8}{'mean gap':>10}{'pairs':>7}")
    for c, r in result.items():
        cells = [
            f"{r[k]:.2f}" if r[k] is not None else "n/a" for k in ("judge_mean", "human_mean", "mean_abs_gap")
        ]
        print(f"{c:<14}{cells[0]:>7}{cells[1]:>8}{cells[2]:>10}{r['pairs']:>7}")
    gaps = [r["mean_abs_gap"] for r in result.values()]
    if all(g is not None for g in gaps):
        print(f"agreement {'met' if max(gaps) <= MAX_GAP else 'not met'}: every gap at most {MAX_GAP}")


if __name__ == "__main__":
    main()
