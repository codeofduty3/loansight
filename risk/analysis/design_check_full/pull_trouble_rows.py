"""R4 (#23) step 1: the payment-trouble rows outside the 20% sample, from gold in S3.

For each release March 2019 – June 2025 (the 14 replay releases, their held-out and training releases),
reads ``gold/loan_snapshots/release=…`` and ``gold/loan_outcomes/release=…``, keeps the R9 loans
(``rules.R9``) that are **not** in the development sample (the loan IDs of ``$LOANSIGHT_DATA/*_sample
.parquet``), and writes them under ``$LOANSIGHT_WORK`` (default ``~/fannie_raw/analysis/r4``):
``snapshots/{release}.parquet`` and ``outcomes/{release}.parquet``. They hold loan IDs, so they stay out
of Git. A release already written is skipped, so a rerun resumes.

Credentials come from the AWS CLI (``aws login``), refreshed before each release.

    risk/.venv/bin/python risk/analysis/design_check_full/pull_trouble_rows.py \
        | tee risk/analysis/design_check_full/pull_trouble_rows_log.txt
"""

# The SQL is built from fixed paths and release labels only.
# ruff: noqa: S608

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import duckdb

from loansight_common.schemas import LOAN_OUTCOMES, LOAN_SNAPSHOTS
from loansight_risk import rules

BUCKET = os.environ.get("LOANSIGHT_GOLD", "s3://damg7245-codeofduty3/loansight/gold")
DATA = Path(os.path.expanduser(os.environ.get("LOANSIGHT_DATA", "~/fannie_raw")))
WORK = Path(os.path.expanduser(os.environ.get("LOANSIGHT_WORK", "~/fannie_raw/analysis/r4")))
AWS = shutil.which("aws") or "aws"
RELEASES = [f"{y}-{m:02d}" for y in range(2019, 2026) for m in (3, 6, 9, 12) if f"{y}-{m:02d}" <= "2025-06"]

t0 = time.time()


def log(msg: str) -> None:
    print(f"[{time.time() - t0:5.0f}s] {msg}", flush=True)


def refresh_secret(con: duckdb.DuckDBPyConnection) -> None:
    """(Re)create the S3 secret from the AWS CLI's current credentials (``aws login`` tokens expire)."""
    creds = json.loads(
        subprocess.run(  # noqa: S603 (fixed arguments)
            [AWS, "configure", "export-credentials", "--format", "process"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    region = os.environ.get("AWS_REGION", "us-east-1")
    con.execute(
        f"CREATE OR REPLACE SECRET s3_gold (TYPE s3, KEY_ID '{creds['AccessKeyId']}', "
        f"SECRET '{creds['SecretAccessKey']}', SESSION_TOKEN '{creds.get('SessionToken', '')}', "
        f"REGION '{region}')"
    )


def main() -> None:
    (WORK / "snapshots").mkdir(parents=True, exist_ok=True)
    (WORK / "outcomes").mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute("SET enable_progress_bar=false")
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute(
        "CREATE TABLE sample_ids AS SELECT DISTINCT f2 AS loan_id "
        f"FROM read_parquet('{DATA}/*_sample.parquet')"
    )
    n_sample = con.execute("SELECT count(*) FROM sample_ids").fetchone()[0]
    log(f"{n_sample:,} loans in the development sample")

    snap_cols = ", ".join(f's."{c}"' for c in LOAN_SNAPSHOTS.names)
    out_cols = ", ".join(f'o."{c}"' for c in LOAN_OUTCOMES.names)
    for r in RELEASES:
        snap_path, out_path = WORK / "snapshots" / f"{r}.parquet", WORK / "outcomes" / f"{r}.parquet"
        if not (snap_path.exists() and out_path.exists()):
            refresh_secret(con)
            src = f"read_parquet('{BUCKET}/loan_snapshots/release={r}/*.parquet')"
            osrc = f"read_parquet('{BUCKET}/loan_outcomes/release={r}/*.parquet')"
            con.execute(
                f"""CREATE OR REPLACE TABLE snaps AS SELECT {snap_cols} FROM {src} s
                    WHERE {rules.R9} AND s.loan_id NOT IN (SELECT loan_id FROM sample_ids)"""
            )
            con.execute(
                f"""CREATE OR REPLACE TABLE outs AS SELECT {out_cols} FROM {osrc} o
                    WHERE o.loan_id IN (SELECT loan_id FROM snaps)"""
            )
            con.execute(f"COPY outs TO '{out_path}.tmp' (FORMAT parquet)")
            con.execute(f"COPY snaps TO '{snap_path}.tmp' (FORMAT parquet)")
            Path(f"{out_path}.tmp").rename(out_path)
            Path(f"{snap_path}.tmp").rename(snap_path)
        n, d, st, overlap = con.execute(
            f"""SELECT count(*), count(*) FILTER (WHERE o.default_next_12m),
                       string_agg(DISTINCT o.outcome_status, ','),
                       count(*) FILTER (WHERE s.loan_id IN (SELECT loan_id FROM sample_ids))
                FROM read_parquet('{snap_path}') s LEFT JOIN read_parquet('{out_path}') o
                USING (loan_id, release_month)"""
        ).fetchone()
        assert overlap == 0, f"{r}: {overlap} sample loans"
        log(f"{r}: {n:,} payment-trouble loans outside the sample, {d:,} defaults, outcomes {st}")
    log("done")


if __name__ == "__main__":
    main()
