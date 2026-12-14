"""R4 (#23) dry run: decision rule 0 with ``loansight_risk.design_check`` on the 20% sample.

Replays the 14 releases March 2022 – June 2025 on the development sample, exactly as the confirmation
will on the loans outside it, with the sample's first 10 per tier standing in for the full data's
first 50. Its totals must match the walk-forward in ``docs/model.md`` 7.3 (298 chosen, 249 rule).
``MODEL=L43`` replays ``L43`` instead (files suffixed ``_L43``), to compare with
``lasso_stability/queue_l43.py``.

    risk/.venv/bin/python risk/analysis/design_check_sample/design_check_sample.py \
        | tee risk/analysis/design_check_sample/design_check_sample_log.txt

Builds the gold-shaped payment-trouble rows with ``retrain_walk_forward.build_gold`` (cached under
``$LOANSIGHT_WORK``). Writes, with no loan IDs: ``design_check_sample.csv`` (the ``gold.design_check``
rows) and ``design_check_sample.md`` (the report), each with the model's suffix.
"""

# The SQL is built from a fixed local path only.
# ruff: noqa: S608

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import retrain_walk_forward as wf  # noqa: E402

from loansight_risk import design_check as dc  # noqa: E402

MODEL = os.environ.get("MODEL", dc.MODEL_NAME)
SUFFIX = "" if MODEL == dc.MODEL_NAME else f"_{MODEL}"

t0 = time.time()


def log(msg: str) -> None:
    print(f"[{time.time() - t0:5.0f}s] {msg}", flush=True)


def main() -> None:
    gold = wf.WORK / "trouble_gold.parquet"
    if not gold.exists():
        log(f"building {gold}")
        wf.build_gold(gold)
    con = duckdb.connect()
    con.execute("SET enable_progress_bar=false")
    con.execute(
        "CREATE VIEW snapshots AS SELECT * EXCLUDE (default_next_12m, outcome_status) "
        f"FROM read_parquet('{gold}')"
    )
    con.execute(
        "CREATE VIEW outcomes AS SELECT loan_id, release_month, default_next_12m, outcome_status "
        f"FROM read_parquet('{gold}')"
    )

    def done(r, res, scores) -> None:
        row = res.registry_row
        log(f"{r}: {row['model_version']} {row['decision']}, in use {res.in_use.model_version}")

    out = dc.replay(
        [wf.label(s) for s in wf.CHECK],
        "snapshots",
        "outcomes",
        population="sample",
        model_name=MODEL,
        queue_size=wf.QUEUE,
        con=con,
        artifact_root=str(wf.WORK / f"models_design_check{SUFFIX}"),
        code_commit=os.environ.get("CODE_COMMIT", ""),
        on_release=done,
    )
    rows = out.rows
    rows.to_csv(HERE / f"design_check_sample{SUFFIX}.csv", index=False)
    md = dc.report_markdown(rows, title=f"Decision rule 0, dry run on the 20% sample: {MODEL}")
    (HERE / f"design_check_sample{SUFFIX}.md").write_text(md)
    print()
    print(md)
    log("done")


if __name__ == "__main__":
    main()
