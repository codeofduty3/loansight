"""Download, checksum and unzip helpers."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import zipfile
from pathlib import Path

import requests

log = logging.getLogger(__name__)
CHUNK = 8 * 1024 * 1024


def safe_label(value: str) -> str:
    """Make a string safe for an S3 key segment / folder name."""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(value)).strip("-") or "unknown"


def sha256_of(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def stream_download(
    url: str,
    dest: str | os.PathLike,
    session: requests.Session | None = None,
    params: dict | None = None,
    headers: dict | None = None,
    timeout: tuple[int, int] = (30, 600),
) -> dict:
    """Stream a URL to disk via a .part file. Returns size and sha256."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    h = hashlib.sha256()
    size = 0
    http = session or requests
    with http.get(url, params=params, headers=headers, stream=True, timeout=timeout) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=CHUNK):
                if chunk:
                    fh.write(chunk)
                    h.update(chunk)
                    size += len(chunk)
    if size == 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Empty download from {url}")
    tmp.replace(dest)
    log.info("Downloaded %s (%.1f MB)", dest, size / 1024**2)
    return {"size_bytes": size, "sha256": h.hexdigest()}


def zip_row_count(zip_path: str | os.PathLike) -> int:
    """Count data rows across every member of a zip, read streaming.

    A quarter's zip holds gigabytes of pipe-delimited text, so nothing is
    unzipped to disk. A final line without a trailing newline still counts.
    """
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            last = b""
            with zf.open(member) as fh:
                while chunk := fh.read(CHUNK):
                    total += chunk.count(b"\n")
                    last = chunk[-1:]
            if last and last != b"\n":
                total += 1
    return total


def unzip(zip_path: str | os.PathLike, out_dir: str | os.PathLike) -> list[str]:
    """Extract a zip (guarding against path traversal) and return extracted file paths."""
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    root = out_dir.resolve()
    extracted: list[str] = []
    with zipfile.ZipFile(zip_path) as zf:
        bad = zf.testzip()
        if bad:
            raise RuntimeError(f"Corrupt member {bad!r} in {zip_path}")
        for member in zf.infolist():
            if member.is_dir():
                continue
            target = (out_dir / member.filename).resolve()
            if root not in target.parents:
                raise RuntimeError(f"Unsafe path in zip: {member.filename!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, CHUNK)
            extracted.append(str(target))
    if not extracted:
        raise RuntimeError(f"No files inside {zip_path}")
    return extracted


def remove(path: str | os.PathLike) -> None:
    p = Path(path)
    if p.is_dir():
        shutil.rmtree(p, ignore_errors=True)
    else:
        p.unlink(missing_ok=True)
