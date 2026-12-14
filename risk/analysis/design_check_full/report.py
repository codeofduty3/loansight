"""R4 (#23) step 3: the rule-0 report and the input decision, from the two replays' rows.

    risk/.venv/bin/python risk/analysis/design_check_full/report.py

Reads ``design_check_L_trouble_v2.csv`` and ``design_check_L43.csv``; writes ``design_check.md`` (the
input decision, then each spec's rule-0 report) and ``design_check.csv`` (both specs' rows: the
``gold.design_check`` table).
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from loansight_risk import design_check as dc

HERE = Path(__file__).resolve().parent


def load(name: str) -> pd.DataFrame:
    df = pd.read_csv(HERE / f"design_check_{name}.csv", parse_dates=["run_at"])
    df["release_month"] = pd.to_datetime(df["release_month"]).dt.date
    return df


def main() -> None:
    v2, l43 = load(dc.MODEL_NAME), load("L43")
    both = pd.concat([v2, l43], ignore_index=True)
    both.to_csv(HERE / "design_check.csv", index=False)
    decision = dc.input_decision(both)
    kept = v2 if decision.keep == dc.MODEL_NAME else l43
    v = dc.verdict(kept)
    parts = [
        "# R4: decision rule 0 on the loans outside the 20% sample",
        "",
        f"**Inputs:** {decision.text}",
        "",
        f"**Design ({decision.keep}): {'confirmed' if v.passed else 'not confirmed'}.** {v.text}",
        "",
        dc.report_markdown(kept, title=f"Rule 0 with {decision.keep}").replace("# ", "## ", 1),
        dc.report_markdown(
            l43 if decision.keep == dc.MODEL_NAME else v2, title="The other spec, for comparison"
        ).replace("# ", "## ", 1),
    ]
    text = "\n".join(parts)
    (HERE / "design_check.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
