"""Release-level Fannie Mae ingestion: the front half of the fannie_release DAG.

A release is one quarterly publication of the Single-Family Loan Performance
data. The API offers only the latest release, and every quarterly zip in it is
rewritten (new performance months are appended), so a run downloads every
acquisition quarter again; silver (D3) then keeps only the new months.

This module holds the logic so it can be tested with the API mocked and no
Airflow installed. dags/fannie_release.py wraps these functions in tasks, and
run() drives the same steps directly for tests and ad-hoc local runs.

What it writes:
  bronze/fannie_mae/zip/{release}/{yyyyQq}.zip   the zips, exactly as downloaded
  manifests/{release}.json                        per quarter: file name, size,
                                                  SHA-256, row count
  manifests/latest.json                           which release is ingested, so
                                                  detect() can short-circuit
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from loansight import files, storage
from loansight.config import Settings
from loansight.fannie_api import RemoteFile
from loansight.manifest import now_iso

log = logging.getLogger(__name__)

# Relative to S3_ROOT (cfg.path).
LATEST_KEY = "manifests/latest.json"


def manifest_key(release: str) -> str:
    return f"manifests/{release}.json"


def release_label(listed: list[RemoteFile]) -> str:
    """Name the release.

    Every file is rewritten at each release, so the earliest quarter's version
    (2019 Q1 is always present) identifies the release. If the source exposes
    no version at all, fall back to the newest quarter offered: a new release
    is then detected when a new acquisition quarter appears.
    """
    first = min(listed, key=lambda f: f.quarter)
    if first.version and first.version != "unversioned":
        return files.safe_label(first.version)
    return f"r-{max(f.quarter for f in listed)}"


def release_month(detected: dict) -> str:
    """The release's data-as-of month: the quarter-end of the newest quarter it
    offers, e.g. files up to 2026Q2 -> "2026-06". The gold job takes this month,
    not the release label, which can be an opaque source version string."""
    newest = max(f["quarter"] for f in detected["files"])
    year, quarter = int(newest[:4]), int(newest[-1])
    return f"{year:04d}-{quarter * 3:02d}"


def last_release(cfg: Settings) -> str | None:
    doc = storage.get_json(cfg, cfg.path(LATEST_KEY)) or {}
    return doc.get("release")


def detect(cfg: Settings, source) -> dict | None:
    """Return {"release", "files"} when the source offers a release we have not
    ingested yet, else None (the DAG short-circuits and nothing downstream runs)."""
    targets = set(cfg.fannie_quarters)
    listed = [f for f in source.list_files() if f.quarter in targets]
    if not listed:
        log.info("Source offers none of the %d target quarters yet", len(targets))
        return None
    release = release_label(listed)
    last = last_release(cfg)
    if release == last:
        log.info("Release %s is already ingested; nothing to do", release)
        return None
    log.info("New release %s (last ingested: %s), %d quarters", release, last, len(listed))
    return {
        "release": release,
        "files": [f.to_dict() for f in sorted(listed, key=lambda f: f.quarter)],
    }


def plan_quarters(cfg: Settings, detected: dict) -> list[dict]:
    """Order the download list and check it is complete: every target quarter from
    the first (2019 Q1) up to the newest one offered, with no holes. A hole means
    a bad listing or a half-published release, so the run stops before downloading."""
    offered = sorted(detected["files"], key=lambda d: d["quarter"])
    got = {d["quarter"] for d in offered}
    newest = offered[-1]["quarter"]
    missing = [q for q in cfg.fannie_quarters if q <= newest and q not in got]
    if missing:
        raise RuntimeError(
            f"Release {detected['release']} is missing quarters {', '.join(missing)} "
            f"(offers {len(offered)} up to {newest}); not downloading a partial release"
        )
    return offered


def ingest_quarter(cfg: Settings, source, remote: dict, release: str, keep_local: bool = False) -> dict:
    """Download one quarter's zip and upload it to bronze, recording SHA-256,
    size and row count. Asks the API for a fresh signed link (inside fetch),
    so a retry never reuses an expired one. With keep_local the zip stays on
    the shared volume for the silver job; cleanup_local removes it later."""
    f = RemoteFile(**remote)
    landing = Path(cfg.shared_dir, "landing", "fannie_mae", release, f"{f.quarter}.zip")
    meta = source.fetch(f, landing)
    if f.size_bytes and meta["size_bytes"] != f.size_bytes:
        raise RuntimeError(f"{f.quarter}: got {meta['size_bytes']} bytes, source listed {f.size_bytes}")
    row_count = files.zip_row_count(landing)
    zip_key = cfg.key("fannie_mae", "zip", release, f"{f.quarter}.zip")
    storage.upload_file(cfg, str(landing), zip_key, metadata={"sha256": meta["sha256"], "release": release})
    if not (keep_local or cfg.keep_local_files):
        files.remove(landing)
    return {
        "local_zip": str(landing),
        "quarter": f.quarter,
        "file_name": f.name,
        "source_version": f.version,
        "zip_s3_uri": f"s3://{cfg.s3_bucket}/{zip_key}",
        "size_bytes": meta["size_bytes"],
        "sha256": meta["sha256"],
        "row_count": row_count,
        "downloaded_at": now_iso(),
    }


def write_manifest(
    cfg: Settings,
    release: str,
    records: list[dict],
    run_id: str | None = None,
    silver: dict[str, dict] | None = None,
) -> dict:
    """Write manifests/{release}.json, then point manifests/latest.json at it.
    The pointer goes last: it is what detect() compares against, so a failed run
    never marks its release as ingested. `silver` adds each quarter's silver-job
    results (mode, new/changed months, check outcomes) under its record."""
    silver = silver or {}
    records = [
        dict(r, **({"silver": silver[r["quarter"]]} if r["quarter"] in silver else {})) for r in records
    ]
    for r in records:
        r.pop("local_zip", None)  # a scratch path, not part of the release record
    body = {
        "source": "fannie_mae",
        "release": release,
        "quarter_count": len(records),
        "quarters": sorted(records, key=lambda r: r["quarter"]),
        "dag_run_id": run_id,
        "written_at": now_iso(),
    }
    uri = storage.put_json(cfg, cfg.path(manifest_key(release)), body)
    storage.put_json(
        cfg,
        cfg.path(LATEST_KEY),
        {"release": release, "manifest": manifest_key(release), "written_at": now_iso()},
    )
    log.info("Release manifest written: %s (%d quarters)", uri, len(records))
    return body


def run(cfg: Settings, source, max_parallel: int = 2, tries: int = 3) -> dict | None:
    """Drive one release end to end the way the DAG does: detect, list, download
    at most max_parallel quarters at a time, write the manifest."""
    detected = detect(cfg, source)
    if not detected:
        return None
    quarters = plan_quarters(cfg, detected)

    def one(remote: dict) -> dict:
        last_err: Exception | None = None
        for attempt in range(1, tries + 1):
            try:
                return ingest_quarter(cfg, source, remote, detected["release"])
            except Exception as err:
                last_err = err
                log.warning("Download %s attempt %d/%d failed: %s", remote["quarter"], attempt, tries, err)
        raise RuntimeError(f"{remote['quarter']}: all {tries} download attempts failed") from last_err

    with ThreadPoolExecutor(max_workers=max_parallel) as pool:
        records = list(pool.map(one, quarters))
    return write_manifest(cfg, detected["release"], records)
