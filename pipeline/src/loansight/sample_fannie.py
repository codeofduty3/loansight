"""Load Fannie Mae quarters with minimal storage, optionally sampling loans.

Download a quarter via the API, gate on 114 pipe-delimited fields, write
<quarter>_sample.parquet, then delete the full zip/CSV. FANNIE_SAMPLE_PCT in
.env controls how many loans are kept: 100 (the default) keeps every loan;
a smaller value keeps that percentage, chosen by DuckDB hash(f2) so the same
loans are picked on every run, with the share gated to pct +/- 1%. Appends one
row per quarter to sample_manifest.csv in the output folder.

    python -m loansight.sample_fannie 2019Q1 2019Q2
    python -m loansight.sample_fannie 2019Q1-2023Q4
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path

import duckdb

from loansight import files
from loansight.config import expand_quarters, get_settings
from loansight.fannie_api import FannieMaeApiSource

COLS = {f"f{i}": "VARCHAR" for i in range(1, 115)}
MANIFEST_FIELDS = [
    "quarter",
    "size_mb",
    "sha256",
    "fields",
    "loan_month_rows",
    "loans",
    "first_period",
    "last_period",
]
# f3 is the activity period as MMYYYY; the manifest records YYYYMM.
PERIOD = "substr(f3, 3, 4) || substr(f3, 1, 2)"


def sample_quarter(
    api: FannieMaeApiSource, quarter: str, out_dir: Path, work_root: Path, pct: int = 100
) -> dict | None:
    out = out_dir / f"{quarter}_sample.parquet"
    if out.exists():
        print(f"{quarter}: sample exists, skipping", flush=True)
        return None
    work = work_root / quarter
    files.remove(work)
    work.mkdir(parents=True)
    try:
        zip_path = work / f"{quarter}.zip"
        files.stream_download(api.signed_url(f"{quarter}.zip"), zip_path)
        extracted = files.unzip(zip_path, work / "unzipped")
        zip_path.unlink()  # the full zip is not kept: bronze is a separate, paused concern
        csvs = [p for p in extracted if p.lower().endswith((".csv", ".txt"))]
        if len(csvs) != 1:
            raise RuntimeError(f"{quarter}: expected one data file in zip, got {extracted}")
        src_csv = csvs[0]
        with open(src_csv, "rb") as fh:
            pipes = fh.readline().count(b"|")
        if pipes != 113:
            raise RuntimeError(f"{quarter}: first row has {pipes + 1} fields, expected 114")

        con = duckdb.connect()
        con.execute("SET memory_limit='6GB'")
        con.execute(f"SET temp_directory='{work / 'duck_tmp'}'")
        rel = f"read_csv('{src_csv}', delim='|', header=false, columns={COLS}, all_varchar=true)"
        part = out_dir / f"{quarter}_sample.parquet.part"
        where = "" if pct >= 100 else f" WHERE hash(f2) % 100 < {int(pct)}"
        # S608: SQL is built from local paths and constants, never user input.
        con.execute(f"COPY (SELECT * FROM {rel}{where}) TO '{part}' (FORMAT PARQUET)")  # noqa: S608
        full_loans = con.execute(f"SELECT count(DISTINCT f2) FROM {rel}").fetchone()[0]  # noqa: S608
        rows, loans, first_p, last_p = con.execute(
            f"SELECT count(*), count(DISTINCT f2), min({PERIOD}), max({PERIOD}) FROM read_parquet('{part}')"  # noqa: S608
        ).fetchone()
        share = loans / full_loans if full_loans else 0.0
        print(f"{quarter}: kept {loans:,} of {full_loans:,} loans, share {share:.4f}", flush=True)
        lo, hi = (0.99, 1.0) if pct >= 100 else (pct / 100 - 0.01, pct / 100 + 0.01)
        if not lo <= share <= hi:
            part.unlink()
            raise RuntimeError(f"{quarter}: loan share {share:.4f} outside {lo:.2f}-{hi:.2f}")
        part.rename(out)
        return {
            "quarter": quarter,
            "size_mb": round(out.stat().st_size / 1024**2, 1),
            "sha256": files.sha256_of(out)[:16],
            "fields": 114,
            "loan_month_rows": rows,
            "loans": loans,
            "first_period": first_p,
            "last_period": last_p,
        }
    finally:
        files.remove(work)  # always reclaim the multi-GB working files


def append_manifest(out_dir: Path, row: dict) -> None:
    path = out_dir / "sample_manifest.csv"
    new = not path.exists()
    with open(path, "a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=MANIFEST_FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


def main(argv: list[str] | None = None) -> int:
    cfg = get_settings()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("quarters", nargs="+", help="e.g. 2019Q1 or 2019Q1-2023Q4")
    ap.add_argument("--out-dir", default=str(Path(cfg.shared_dir, "samples", "fannie_mae")))
    args = ap.parse_args(argv)

    quarters = expand_quarters(",".join(args.quarters))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    work_root = Path(cfg.shared_dir, "staging", "fannie_sample")
    api = FannieMaeApiSource(cfg)
    pct = int(os.getenv("FANNIE_SAMPLE_PCT", "100"))

    failed = []
    for q in quarters:
        try:
            row = sample_quarter(api, q, out_dir, work_root, pct=pct)
        except Exception as err:  # keep going: one bad quarter should not stop the rest
            print(f"{q}: FAILED - {err}", file=sys.stderr, flush=True)
            failed.append(q)
            continue
        if row:
            append_manifest(out_dir, row)
            print(f"{q}: done -> {out_dir / (q + '_sample.parquet')}", flush=True)
    if failed:
        print(f"FAILED quarters: {', '.join(failed)}", file=sys.stderr, flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
