"""The live serving file: read ``serving/current.json``, fetch and check the file, switch releases.

``ServingState.refresh`` runs at startup and then every ``serving_refresh_seconds`` (900 by default)
in a background task. A pointer with a new ``sha256`` is loaded beside the current file and swapped
in only after it passes every check, so requests never see a half-loaded release and a bad pointer
leaves the API on the release it had. Requests take ``state.current`` once and read through their
own cursor; the previous file's connection closes when the last request using it lets go.

The agents' MCP server reads a local ``current.json`` (``agents_pointer``): the configured pointer when
it is local, else one written beside the downloaded file after each switch, so the agents move to a
new release with the API and never download it again.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import posixpath
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from loansight_api.config import Settings
from loansight_api.models import Release
from loansight_api.releases import build_releases
from loansight_common.schemas import SERVING_TABLES, ServingPointer

log = logging.getLogger(__name__)

WATCHLIST = SERVING_TABLES["watchlist"].name
_CHUNK = 8 * 1024 * 1024


class ServingError(Exception):
    """The pointer or the file it names can't be used; the API keeps the release it had."""


def split_s3(uri: str) -> tuple[str, str]:
    """``s3://bucket/a/b`` -> ``("bucket", "a/b")``."""
    bucket, _, key = uri.removeprefix("s3://").partition("/")
    if not bucket or not key:
        raise ServingError(f"not an s3:// object URI: {uri!r}")
    return bucket, key


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def default_s3_client() -> Any:
    import boto3

    return boto3.client("s3")


@dataclass(eq=False)
class ServingRelease:
    """One loaded serving file. Immutable once built; read it through :meth:`cursor`."""

    pointer: ServingPointer
    path: Path
    con: duckdb.DuckDBPyConnection
    releases: list[Release]
    loaded_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def cursor(self) -> duckdb.DuckDBPyConnection:
        return self.con.cursor()

    def __del__(self) -> None:
        # Closing at interpreter exit can fail harmlessly.
        with contextlib.suppress(Exception):
            self.con.close()


class ServingState:
    """Holds the live :class:`ServingRelease` and replaces it when ``current.json`` changes."""

    def __init__(self, settings: Settings, s3_client: Callable[[], Any] = default_s3_client) -> None:
        self.settings = settings
        self._s3_client = s3_client
        self._s3: Any = None
        self._lock = threading.Lock()
        self.current: ServingRelease | None = None
        self.last_checked_at: datetime | None = None
        self.last_error: str | None = None

    # ------------------------------------------------------------------ S3

    @property
    def is_s3(self) -> bool:
        return self.settings.serving_pointer.startswith("s3://")

    def s3(self) -> Any:
        if self._s3 is None:
            self._s3 = self._s3_client()
        return self._s3

    @property
    def agents_pointer(self) -> Path:
        """The local ``current.json`` the agents read: the configured pointer, or for an ``s3://`` one,
        ``current.json`` in the download folder, naming the file this API loaded."""
        if self.is_s3:
            return Path(self.settings.serving_cache_dir) / "current.json"
        return Path(self.settings.serving_pointer)

    def s3_bucket(self) -> str | None:
        """The bucket /health checks: the setting, else the pointer's bucket, else none."""
        if self.settings.s3_bucket:
            return self.settings.s3_bucket
        if self.is_s3:
            return split_s3(self.settings.serving_pointer)[0]
        return None

    # ------------------------------------------------------------- refresh

    def refresh(self) -> bool:
        """Read the pointer; load and switch to a new file. Returns True when the release changed.

        Never raises: a failure is logged and kept in ``last_error``, and the current release stays.
        """
        with self._lock:
            self.last_checked_at = datetime.now(UTC)
            try:
                pointer = self._read_pointer()
                if self.current is not None and pointer.sha256 == self.current.pointer.sha256:
                    self.last_error = None
                    return False
                loaded = self._load(pointer)
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                kept = self.current.pointer.live_release if self.current else "none"
                log.warning("serving refresh failed, keeping release %s: %s", kept, self.last_error)
                return False
            previous = self.current
            self.current = loaded
            self.last_error = None
            if self.is_s3:
                try:
                    self._write_agents_pointer(loaded)
                except OSError as exc:  # the agents stay on their release; the next switch retries
                    log.warning("can't write the agents' serving pointer: %s", exc)
            log.info(
                "serving release %s -> %s (%s)",
                previous.pointer.live_release if previous else "none",
                pointer.live_release,
                pointer.sha256[:12],
            )
            return True

    def _write_agents_pointer(self, loaded: ServingRelease) -> None:
        """``current.json`` beside the downloaded file; its ``path`` is relative to the folder above,
        as every pointer's is. Written then renamed, so the MCP server never reads half a file."""
        target = self.agents_pointer
        pointer = loaded.pointer.model_copy(update={"path": f"{target.parent.name}/{loaded.path.name}"})
        tmp = target.with_suffix(".tmp")
        tmp.write_text(pointer.model_dump_json(indent=2))
        tmp.replace(target)

    def _read_pointer(self) -> ServingPointer:
        source = self.settings.serving_pointer
        try:
            if self.is_s3:
                bucket, key = split_s3(source)
                text = self.s3().get_object(Bucket=bucket, Key=key)["Body"].read()
            else:
                text = Path(source).read_text()
        except Exception as exc:
            raise ServingError(f"can't read {source}: {exc}") from exc
        try:
            return ServingPointer.model_validate_json(text)
        except ValueError as exc:
            raise ServingError(f"{source} is not a valid serving pointer: {exc}") from exc

    def _fetch(self, pointer: ServingPointer) -> Path:
        """The serving file on local disk: beside the pointer, or downloaded from S3 once per hash."""
        source = self.settings.serving_pointer
        if not self.is_s3:
            # path is relative to the folder that holds serving/ (as check_serving resolves it).
            path = Path(source).parent.parent / pointer.path
            if not path.is_file():
                raise ServingError(f"serving file missing: {path}")
            return path
        bucket, key = split_s3(source)
        root = posixpath.dirname(posixpath.dirname(key))
        file_key = posixpath.join(root, pointer.path) if root else pointer.path
        cache = Path(self.settings.serving_cache_dir)
        cache.mkdir(parents=True, exist_ok=True)
        path = cache / f"{pointer.sha256}.duckdb"
        if path.is_file() and path.stat().st_size == pointer.size_bytes:
            return path
        part = path.with_suffix(".part")
        try:
            self.s3().download_file(bucket, file_key, str(part))
        except Exception as exc:
            part.unlink(missing_ok=True)
            raise ServingError(f"can't download s3://{bucket}/{file_key}: {exc}") from exc
        part.replace(path)
        # Keep the new file and the live one; older downloads are never read again.
        keep = {path.name}
        if self.current is not None:
            keep.add(self.current.path.name)
        for old in cache.glob("*.duckdb"):
            if old.name not in keep:
                old.unlink(missing_ok=True)
        return path

    def _load(self, pointer: ServingPointer) -> ServingRelease:
        path = self._fetch(pointer)
        size = path.stat().st_size
        if size != pointer.size_bytes:
            raise ServingError(f"{path.name}: {size} bytes, current.json says {pointer.size_bytes}")
        if sha256_of(path) != pointer.sha256:
            raise ServingError(f"{path.name}: SHA-256 does not match current.json")
        con = duckdb.connect(
            str(path),
            read_only=True,
            config={
                "memory_limit": self.settings.duckdb_memory_limit,
                "threads": self.settings.duckdb_threads,
            },
        )
        try:
            found = {
                r[0].strftime("%Y-%m")
                for r in con.execute(f"SELECT DISTINCT release_month FROM {WATCHLIST}").fetchall()  # noqa: S608
            }
            if found != set(pointer.served_releases):
                raise ServingError(
                    f"{WATCHLIST} has releases {sorted(found)}, current.json serves {pointer.served_releases}"
                )
            releases = build_releases(con.cursor(), pointer)
        except Exception:
            con.close()
            raise
        return ServingRelease(pointer=pointer, path=path, con=con, releases=releases)

    def close(self) -> None:
        with self._lock:
            self.current = None
