"""Each input's share of the model's contributions, from the walk-forward run's saved models (R2, #21).

For a model and a release: the mean absolute contribution (coefficient × standardized value) of each
input, summed per gold column as the drivers are, as a share of the total, over the release's
payment-trouble loans. A descriptive measure only: correlated inputs split their weight, so a small
share does not prove an input useless. Reads the files ``retrain_walk_forward.py`` leaves in
``$LOANSIGHT_WORK``.

    risk/.venv/bin/python risk/analysis/input_shares.py > risk/analysis/input_shares_results.txt
"""

# The SQL is built from a fixed path only.
# ruff: noqa: S608

from __future__ import annotations

import os
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from loansight_risk import model as m
from loansight_risk import retrain as rt

WORK = Path(os.path.expanduser(os.environ.get("LOANSIGHT_WORK", "~/fannie_raw/analysis/r2_walk_forward")))
MODELS = ("2024-03_r1", "2025-06_r1")  # the first model trained without 2020, and the last
RELEASE = "2025-06"


def main() -> None:
    con = duckdb.connect()
    con.execute(
        "CREATE VIEW s AS SELECT * EXCLUDE (default_next_12m, outcome_status) "
        f"FROM read_parquet('{WORK / 'trouble_gold.parquet'}')"
    )
    rows = rt.trouble_rows("s", [RELEASE], con=con)
    shares, ncols = [], {}
    for v in MODELS:
        model = m.Model.load(WORK / "models" / v)
        groups, c = model.contributions(rows)
        a = np.abs(c).mean(axis=0)
        shares.append(pd.Series(100 * a / a.sum(), index=groups, name=f"{v} %"))
        ncols[v] = len(model.columns)
    t = pd.concat(shares, axis=1).sort_values(f"{MODELS[-1]} %", ascending=False).round(1)
    print(f"{len(rows):,} payment-trouble loans of {RELEASE} (20% sample)")
    print(
        "Design columns: "
        + ", ".join(f"{v} {n}" for v, n in ncols.items())
        + f"; inputs (gold columns): {len(t)}"
    )
    print(t.to_string())


if __name__ == "__main__":
    main()
