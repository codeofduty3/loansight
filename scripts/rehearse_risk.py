"""Rehearse the risk chain on a sample of the real lake, from a laptop, before an AWS run.

The risk steps (pipeline/src/loansight/risk_tasks.py) join the risk/ code to the real S3
layout: partition folders, file types, which columns are in the files and which only in the
folder names. Unit tests use in-memory frames and miss that, so bugs surfaced one per AWS
boot cycle. This runs the same code risk_backfill runs, on 1 loan in N of the real data,
copied under a scratch root, so the whole chain runs in minutes.

    # 1. copy a sample of the inputs under <root>/_rehearsal (reads loansight/, writes only there)
    python scripts/rehearse_risk.py sample
    # 2. run risk_backfill's steps for every release, then export_serving, against the sample
    python scripts/rehearse_risk.py run [--start 2022-03] [--end 2026-06] [--fresh]

Needs AWS credentials (eval "$(aws configure export-credentials --format env)") and
PYTHONPATH=pipeline/src:common:risk. Nothing outside the scratch root is written.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
import time

BUCKET = os.environ.get("S3_BUCKET", "damg7245-codeofduty3")
SOURCE_ROOT = os.environ.get("REHEARSAL_SOURCE_ROOT", "loansight")
SCRATCH_ROOT = f"{SOURCE_ROOT}/_rehearsal"
RELEASE_TABLES = ("loan_snapshots", "loan_outcomes")
# Copied byte for byte: small, and their exact files are part of what is rehearsed.
WHOLE_TABLES = ("hmda_context", "design_check", "model_registry")

log = logging.getLogger("rehearse_risk")


def refresh_credentials(margin_s: int = 300) -> None:
    """Keep AWS credentials fresh: `aws login` sessions export short-lived keys.

    Re-exports through the AWS CLI when the keys in the environment expire within
    ``margin_s``; duckdb and boto3 pick them up from the environment (risk_tasks makes a
    new duckdb connection per step; the cached boto3 client is cleared here).
    """
    import subprocess
    from datetime import UTC, datetime

    exp = os.environ.get("AWS_CREDENTIAL_EXPIRATION")
    if exp and (datetime.fromisoformat(exp) - datetime.now(UTC)).total_seconds() > margin_s:
        return
    if not exp and os.environ.get("AWS_ACCESS_KEY_ID"):
        return  # long-lived keys
    for _ in range(3):
        out = subprocess.run(
            ["aws", "configure", "export-credentials", "--format", "env-no-export"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        for line in out.splitlines():
            k, _, v = line.partition("=")
            if k.startswith("AWS_"):
                os.environ[k] = v
        exp = os.environ.get("AWS_CREDENTIAL_EXPIRATION")
        left = (datetime.fromisoformat(exp) - datetime.now(UTC)).total_seconds() if exp else margin_s + 1
        if left > margin_s:
            break
        # The CLI hands back its cached keys until they lapse: wait them out, then ask again.
        time.sleep(max(left, 0) + 2)
    try:
        from loansight import storage

        storage._client.cache_clear()
    except ImportError:
        pass
    log.info("AWS credentials refreshed (expire %s)", os.environ.get("AWS_CREDENTIAL_EXPIRATION"))


def _connect():
    refresh_credentials()
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    region = os.environ.get("AWS_DEFAULT_REGION", os.environ.get("AWS_REGION", "us-east-1"))
    con.execute(f"CREATE SECRET s (TYPE s3, PROVIDER credential_chain, REGION '{region}')")
    return con


def _s3():
    import boto3

    refresh_credentials()
    return boto3.client("s3")


def _folders(s3, prefix: str) -> list[str]:
    out, token = [], None
    while True:
        kw = {"Bucket": BUCKET, "Prefix": prefix, "Delimiter": "/"}
        if token:
            kw["ContinuationToken"] = token
        page = s3.list_objects_v2(**kw)
        out += [p["Prefix"] for p in page.get("CommonPrefixes", [])]
        token = page.get("NextContinuationToken")
        if not token:
            return out


def _delete_prefix(s3, prefix: str) -> None:
    assert prefix.startswith(SCRATCH_ROOT + "/"), prefix
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=BUCKET, Prefix=prefix):
        keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if keys:
            s3.delete_objects(Bucket=BUCKET, Delete={"Objects": keys})


def _copy_whole(s3, tables) -> None:
    paginator = s3.get_paginator("list_objects_v2")
    for table in tables:
        _delete_prefix(s3, f"{SCRATCH_ROOT}/gold/{table}/")
        for page in paginator.paginate(Bucket=BUCKET, Prefix=f"{SOURCE_ROOT}/gold/{table}/"):
            for obj in page.get("Contents", []):
                dest = obj["Key"].replace(SOURCE_ROOT, SCRATCH_ROOT, 1)
                s3.copy_object(Bucket=BUCKET, Key=dest, CopySource={"Bucket": BUCKET, "Key": obj["Key"]})
                log.info("copied %s", dest)


def sample(every: int, resume: bool) -> None:
    """Copy 1 loan in `every` of the risk chain's inputs into the scratch root, same layout."""
    s3 = _s3()
    if not resume:
        _delete_prefix(s3, SCRATCH_ROOT + "/")
    keep = f"hash(loan_id) % {every} = 0"
    jobs: list[tuple[str, str, str]] = []  # (source folder, dest key, where)
    for table in RELEASE_TABLES:
        for folder in _folders(s3, f"{SOURCE_ROOT}/gold/{table}/"):
            jobs.append((folder, folder.replace(SOURCE_ROOT, SCRATCH_ROOT, 1), keep))
    for folder in _folders(s3, f"{SOURCE_ROOT}/silver/fannie_performance/"):
        jobs.append((folder, folder.replace(SOURCE_ROOT, SCRATCH_ROOT, 1), keep))
    _copy_whole(s3, WHOLE_TABLES)
    for i, (src, dest, where) in enumerate(jobs, 1):
        if resume and s3.list_objects_v2(Bucket=BUCKET, Prefix=dest, MaxKeys=1).get("KeyCount"):
            continue
        con, t = _connect(), time.time()
        # Files as they are: a column only in the folder name stays out of the file, as Spark writes it.
        con.execute(
            f"COPY (SELECT * FROM read_parquet('s3://{BUCKET}/{src}*.parquet') WHERE {where}) "  # noqa: S608
            f"TO 's3://{BUCKET}/{dest}part-00000.parquet' (FORMAT parquet)"
        )
        log.info("[%s/%s] %s (%.1fs)", i, len(jobs), dest, time.time() - t)


def run(start: str, end: str | None, fresh: bool) -> int:
    os.environ["S3_BUCKET"] = BUCKET
    os.environ["S3_ROOT"] = SCRATCH_ROOT
    os.environ.setdefault("SHARED_DIR", tempfile.mkdtemp(prefix="rehearse_risk_"))
    from loansight import risk_tasks
    from loansight.config import get_settings
    from loansight_common.releases import parse_release, previous_release

    cfg = get_settings()
    assert cfg.s3_root == SCRATCH_ROOT, cfg.s3_root  # never the real lake
    s3 = _s3()
    if fresh:
        for out in ("loan_flags", "loan_scores", "watchlist", "list_movement", "fairness_report"):
            _delete_prefix(s3, f"{SCRATCH_ROOT}/gold/{out}/")
        for out in ("models", "serving"):
            _delete_prefix(s3, f"{SCRATCH_ROOT}/{out}/")
        _copy_whole(s3, ("model_registry",))  # back to the lake's registry

    end = end or risk_tasks.latest_gold_release(cfg)
    releases, r = [], end
    while parse_release(r) >= parse_release(start):
        releases.append(r)
        r = previous_release(r)
    releases.reverse()

    steps = [
        ("rules_and_tiers", risk_tasks.run_rules),
        ("retrain_model", risk_tasks.run_retrain),
        ("score_trouble_loans", risk_tasks.run_scores),
        ("build_watchlist", risk_tasks.run_watchlist),
        ("fairness_report", risk_tasks.run_fairness),
    ]
    for release in releases:
        for name, fn in steps:
            refresh_credentials()
            t = time.time()
            log.info("%s %s: %s (%.1fs)", release, name, fn(release, cfg), time.time() - t)
    refresh_credentials()
    t = time.time()
    log.info("export_serving %s: %s (%.1fs)", end, risk_tasks.run_export(end, cfg), time.time() - t)
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample", help="copy a sample of the inputs under the scratch root")
    s.add_argument("--every", type=int, default=100, help="keep 1 loan in EVERY (default 100)")
    s.add_argument("--resume", action="store_true", help="keep what is copied; copy the rest")
    r = sub.add_parser("run", help="run the risk steps and the export on the sample")
    r.add_argument("--start", default="2022-03")
    r.add_argument("--end", default=None)
    r.add_argument("--fresh", action="store_true", help="delete earlier rehearsal outputs first")
    a = ap.parse_args()
    if a.cmd == "sample":
        sample(a.every, a.resume)
        return 0
    return run(a.start, a.end, a.fresh)


if __name__ == "__main__":
    sys.exit(main())
