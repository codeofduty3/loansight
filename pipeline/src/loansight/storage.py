"""Small S3 helpers for the bronze layer (boto3)."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from functools import lru_cache
from typing import Any

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.exceptions import ClientError

from loansight.config import Settings

log = logging.getLogger(__name__)

# Large multipart parts so a 1-2 GB zip uploads in a reasonable number of requests.
_TRANSFER = TransferConfig(
    multipart_threshold=64 * 1024**2, multipart_chunksize=64 * 1024**2, max_concurrency=8
)


@lru_cache(maxsize=4)
def _client(endpoint_url: str, region: str):
    return boto3.client("s3", endpoint_url=endpoint_url or None, region_name=region)


def client(cfg: Settings):
    return _client(cfg.s3_endpoint_url, cfg.aws_region)


def upload_file(cfg: Settings, local_path: str, key: str, metadata: dict[str, str] | None = None) -> str:
    extra = {"Metadata": {k: str(v) for k, v in (metadata or {}).items()}}
    client(cfg).upload_file(local_path, cfg.s3_bucket, key, ExtraArgs=extra, Config=_TRANSFER)
    uri = f"s3://{cfg.s3_bucket}/{key}"
    log.info("Uploaded %s -> %s", local_path, uri)
    return uri


def download_file(cfg: Settings, key: str, local_path: str) -> bool:
    """Download a key into local_path; False (not an error) when it doesn't exist."""
    from pathlib import Path

    Path(local_path).parent.mkdir(parents=True, exist_ok=True)
    try:
        client(cfg).download_file(cfg.s3_bucket, key, local_path, Config=_TRANSFER)
    except ClientError as err:
        if err.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
            return False
        raise
    log.info("Downloaded s3://%s/%s -> %s", cfg.s3_bucket, key, local_path)
    return True


def put_json(cfg: Settings, key: str, obj: Any) -> str:
    body = json.dumps(obj, indent=2, sort_keys=True, default=str).encode()
    client(cfg).put_object(Bucket=cfg.s3_bucket, Key=key, Body=body, ContentType="application/json")
    return f"s3://{cfg.s3_bucket}/{key}"


def get_json(cfg: Settings, key: str) -> Any | None:
    try:
        obj = client(cfg).get_object(Bucket=cfg.s3_bucket, Key=key)
    except ClientError as err:
        if err.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
            return None
        raise
    return json.loads(obj["Body"].read())


def list_keys(cfg: Settings, prefix: str) -> Iterator[str]:
    paginator = client(cfg).get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=cfg.s3_bucket, Prefix=prefix):
        for item in page.get("Contents", []):
            yield item["Key"]


def delete_prefix(cfg: Settings, prefix: str) -> int:
    """Delete every key under prefix (so stale Spark part files don't pile up)."""
    keys = [{"Key": k} for k in list_keys(cfg, prefix)]
    for i in range(0, len(keys), 1000):
        client(cfg).delete_objects(Bucket=cfg.s3_bucket, Delete={"Objects": keys[i : i + 1000]})
    return len(keys)


def sync_dir(cfg: Settings, local_dir: str, prefix: str, pattern: str = "*.parquet") -> list[str]:
    """Replace the contents of an S3 prefix with the files matching pattern in local_dir."""
    from pathlib import Path

    files = sorted(Path(local_dir).glob(pattern))
    if not files:
        raise RuntimeError(f"No files matching {pattern!r} in {local_dir}")
    delete_prefix(cfg, prefix.rstrip("/") + "/")
    return [upload_file(cfg, str(f), f"{prefix.rstrip('/')}/{f.name}") for f in files]


def check_bucket(cfg: Settings) -> None:
    """Fail early, with a clear message, if the bucket is missing or credentials are wrong."""
    try:
        client(cfg).head_bucket(Bucket=cfg.s3_bucket)
    except ClientError as err:
        raise RuntimeError(
            f"Cannot reach S3 bucket {cfg.s3_bucket!r}: {err}. "
            "Check S3_BUCKET, AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY and AWS_DEFAULT_REGION in .env."
        ) from err
