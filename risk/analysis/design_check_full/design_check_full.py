"""R4 (#23) step 2: decision rule 0 on every loan outside the 20% sample.

Replays the 14 releases March 2022 – June 2025 with ``loansight_risk.design_check.replay`` on the rows
``pull_trouble_rows.py`` wrote, with the first 50 per tier. ``MODEL`` picks the spec: ``L_trouble_v2``
(default) or ``L43``; run both, then ``report.py``.

    MODEL=L_trouble_v2 risk/.venv/bin/python risk/analysis/design_check_full/design_check_full.py

Writes, with no loan IDs: ``design_check_{MODEL}.csv`` (the ``gold.design_check`` rows) and
``registry_{MODEL}.csv`` (the ``model_registry`` rows). The models and the replay releases' scores
(``loan_scores`` rows, with loan IDs) go under ``$LOANSIGHT_WORK``.
"""

# The SQL is built from a fixed local path only.
# ruff: noqa: S608

from __future__ import annotations

import os
import time
from pathlib import Path

import duckdb
import pandas as pd

from loansight_risk import design_check as dc
from loansight_risk import retrain as rt

HERE = Path(__file__).resolve().parent
WORK = Path(os.path.expanduser(os.environ.get("LOANSIGHT_WORK", "~/fannie_raw/analysis/r4")))
MODEL = os.environ.get("MODEL", dc.MODEL_NAME)
RELEASES = [f"{y}-{m:02d}" for y in range(2022, 2026) for m in (3, 6, 9, 12) if f"{y}-{m:02d}" <= "2025-06"]
RELEASES = RELEASES[: int(os.environ.get("N_RELEASES", len(RELEASES)))]

t0 = time.time()


def log(msg: str) -> None:
    print(f"[{time.time() - t0:5.0f}s] {msg}", flush=True)


def main() -> None:
    con = duckdb.connect()
    con.execute("SET enable_progress_bar=false")
    con.execute(f"CREATE VIEW snapshots AS SELECT * FROM read_parquet('{WORK / 'snapshots' / '*.parquet'}')")
    con.execute(f"CREATE VIEW outcomes AS SELECT * FROM read_parquet('{WORK / 'outcomes' / '*.parquet'}')")
    scores_dir = WORK / f"scores_{MODEL}"
    scores_dir.mkdir(parents=True, exist_ok=True)
    models = WORK / f"models_{MODEL}"

    def done(r: str, res: rt.RetrainResult, scores: pd.DataFrame) -> None:
        if res.promoted:
            res.refit.save(models / res.refit.model_version)
        scores.to_parquet(scores_dir / f"{r}.parquet", index=False)
        row = res.registry_row
        log(
            f"{r}: {row['model_version']} C={row['c_value']} {row['decision']} "
            f"({row['holdout_top_defaults_model']} vs {row['holdout_top_defaults_current']}), "
            f"{row['train_rows']:,} training rows; order check model/rule "
            f"{row['order_defaults_model']} / {row['order_defaults_rule']}"
        )

    log(f"{MODEL}: replaying {RELEASES[0]} … {RELEASES[-1]}")
    out = dc.replay(
        RELEASES,
        "snapshots",
        "outcomes",
        population="outside_sample",
        model_name=MODEL,
        con=con,
        artifact_root=str(models),
        code_commit=os.environ.get("CODE_COMMIT", ""),
        on_release=done,
    )
    out.rows.to_csv(HERE / f"design_check_{MODEL}.csv", index=False)
    rt.registry_frame(out.registry).drop(columns=["artifact_path"]).to_csv(
        HERE / f"registry_{MODEL}.csv", index=False
    )
    print(dc.verdict(out.rows).text)
    log("done")


if __name__ == "__main__":
    main()
