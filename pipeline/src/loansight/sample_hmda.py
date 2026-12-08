"""20% row sample of the HMDA bronze CSVs, kept beside the Fannie Mae samples.

HMDA rows have no loan id, so the sample keeps a row when the MD5 of the full
record (all fields) lands in bucket 0 of 5 - deterministic: re-running on the
same data gives the same rows. Reads the state CSVs the pipeline already stored
in bronze (no re-download from the CFPB), writes <year>_sample.parquet per year
plus a sample_manifest.csv.

    python -m loansight.sample_hmda 2019 2020
    python -m loansight.sample_hmda 2019-2023
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
import tempfile
from pathlib import Path

import duckdb

from loansight import files, manifest, storage
from loansight.config import expand_years, get_settings

MANIFEST_FIELDS = ["year", "version", "states", "rows_total", "rows_kept", "share", "size_mb", "sha256"]


def keep(record: list[str]) -> bool:
    digest = hashlib.md5("\x1f".join(record).encode(), usedforsecurity=False).digest()
    return int.from_bytes(digest[:8], "big") % 5 == 0


def sample_year(cfg, year: int, out_dir: Path) -> dict | None:
    out = out_dir / f"{year}_sample.parquet"
    if out.exists():
        print(f"{year}: sample exists, skipping", flush=True)
        return None
    latest = manifest.read_latest(cfg, "hmda", str(year))
    if not latest or latest.get("status") != "ok":
        raise RuntimeError(f"{year}: no ok manifest in bronze yet - run hmda_bronze first")

    rows_total = rows_kept = 0
    states = []
    with tempfile.TemporaryDirectory(dir=cfg.shared_dir) as tmp:
        sampled_csv = Path(tmp, f"{year}_sample.csv")
        with open(sampled_csv, "w", newline="", encoding="utf-8") as out_fh:
            writer = csv.writer(out_fh)
            header_written = False
            for f in latest["files"]:
                states.append(f["state"])
                key = f["s3_uri"].split("/", 3)[3]  # s3://bucket/<key>
                local = Path(tmp, f"{f['state']}.csv")
                storage.client(cfg).download_file(cfg.s3_bucket, key, str(local))
                with open(local, newline="", encoding="utf-8") as in_fh:
                    reader = csv.reader(in_fh)
                    header = next(reader)
                    if not header_written:
                        writer.writerow(header)
                        header_written = True
                    for record in reader:
                        rows_total += 1
                        if keep(record):
                            rows_kept += 1
                            writer.writerow(record)
                local.unlink()
        con = duckdb.connect()
        part = out_dir / f"{year}_sample.parquet.part"
        con.execute(
            # S608: paths come from this function's own temp dir, never user input.
            f"COPY (SELECT * FROM read_csv('{sampled_csv}', header=true, all_varchar=true)) "  # noqa: S608
            f"TO '{part}' (FORMAT PARQUET)"
        )
        part.rename(out)

    share = rows_kept / rows_total if rows_total else 0.0
    print(f"{year}: kept {rows_kept:,} of {rows_total:,} rows, share {share:.4f}", flush=True)
    return {
        "year": year,
        "version": latest["version"],
        "states": "|".join(sorted(states)),
        "rows_total": rows_total,
        "rows_kept": rows_kept,
        "share": round(share, 4),
        "size_mb": round(out.stat().st_size / 1024**2, 1),
        "sha256": files.sha256_of(out)[:16],
    }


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
    ap.add_argument("years", nargs="+", help="e.g. 2019 2020 or 2019-2023")
    ap.add_argument("--out-dir", default=str(Path(cfg.shared_dir, "samples", "hmda")))
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    failed = []
    for year in expand_years(",".join(args.years)):
        try:
            row = sample_year(cfg, year, out_dir)
        except Exception as err:
            print(f"{year}: FAILED - {err}", file=sys.stderr, flush=True)
            failed.append(str(year))
            continue
        if row:
            append_manifest(out_dir, row)
            print(f"{year}: done -> {out_dir / (str(year) + '_sample.parquet')}", flush=True)
    if failed:
        print(f"FAILED years: {', '.join(failed)}", file=sys.stderr, flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
