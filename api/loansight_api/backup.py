"""Copies of the API's SQLite file in S3, and the restore on startup (issue P2, proposal 5.3).

The file (``LOANSIGHT_SQLITE_PATH``) holds the reviews and the agents' ``llm_calls``. ``backup`` copies it
with SQLite's backup command, so the copy is consistent while the API writes, and uploads it as
``{LOANSIGHT_BACKUP_ROOT}/app-{UTC time}.sqlite``: right after each review decision, and once a night from
a task in the API (each environment's container backs up its own file, under its own folder). S3 is read
only at startup: with no SQLite file on the disk (a new or rebuilt instance), ``restore`` downloads the
newest copy. If that read fails, the API starts without one and makes no backups until it restarts, so
the newest copy in S3 is never replaced by a nearly empty file.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from loansight_api.serving import split_s3

log = logging.getLogger(__name__)

PREFIX, SUFFIX = "app-", ".sqlite"
STAMP = "%Y%m%dT%H%M%S.%fZ"  # fixed width, so the newest copy has the largest key
NIGHTLY_HOUR_UTC = 3


class Backups:
    def __init__(self, root: str | None, sqlite_path: str, s3: Callable[[], Any]) -> None:
        self.bucket, self.prefix = split_s3(root.rstrip("/") + "/") if root else (None, "")
        self.path = Path(sqlite_path)
        self._s3 = s3
        self._lock = threading.Lock()
        self.restored = False  # /health sqlite: restored
        self.restore_failed = False
        self.last_backup_at: datetime | None = None

    def _copies(self) -> list[str]:
        """Every backup key, oldest first."""
        keys, token = [], None
        while True:
            page = self._s3().list_objects_v2(
                Bucket=self.bucket,
                Prefix=self.prefix + PREFIX,
                **({"ContinuationToken": token} if token else {}),
            )
            keys += [o["Key"] for o in page.get("Contents", []) if o["Key"].endswith(SUFFIX)]
            if not page.get("IsTruncated"):
                return sorted(keys)
            token = page["NextContinuationToken"]

    @staticmethod
    def _time(key: str) -> datetime:
        stamp = key.rsplit("/", 1)[-1].removeprefix(PREFIX).removesuffix(SUFFIX)
        return datetime.strptime(stamp, STAMP).replace(tzinfo=UTC)

    def restore(self) -> None:
        """At startup: download the newest copy when there is no SQLite file, and note when the newest copy
        was made (``last_backup_at``)."""
        if self.bucket is None:
            return
        try:
            copies = self._copies()
            if copies:
                self.last_backup_at = self._time(copies[-1])
            if self.path.exists() or not copies:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".restore")
            tmp.write_bytes(self._s3().get_object(Bucket=self.bucket, Key=copies[-1])["Body"].read())
            os.replace(tmp, self.path)
            self.restored = True
            log.info("restored %s from s3://%s/%s", self.path, self.bucket, copies[-1])
        except Exception as exc:
            self.restore_failed = True
            log.error(
                "restore from s3://%s/%s failed, no backups until a restart: %s",
                self.bucket,
                self.prefix,
                exc,
            )

    def backup(self) -> None:
        """Copy the SQLite file to S3. Failures are logged: the decision is already saved."""
        if self.bucket is None or self.restore_failed or not self.path.exists():
            return
        with self._lock:
            now = datetime.now(UTC)
            key = f"{self.prefix}{PREFIX}{now.strftime(STAMP)}{SUFFIX}"
            tmp = self.path.with_suffix(".backup")
            try:
                src, dst = sqlite3.connect(self.path), sqlite3.connect(tmp)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
                    src.close()
                self._s3().put_object(Bucket=self.bucket, Key=key, Body=tmp.read_bytes())
                self.last_backup_at = now
            except Exception as exc:
                log.warning("backup to s3://%s/%s failed: %s", self.bucket, key, exc)
            finally:
                tmp.unlink(missing_ok=True)


def seconds_to_nightly(now: datetime) -> float:
    """Seconds from ``now`` to the next ``NIGHTLY_HOUR_UTC``:00 UTC."""
    at = now.replace(hour=NIGHTLY_HOUR_UTC, minute=0, second=0, microsecond=0)
    if at <= now:
        at += timedelta(days=1)
    return (at - now).total_seconds()
