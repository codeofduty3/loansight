"""The guidance index the agents cite (issue P3): ``rag/current.json`` and the version folder it names.

With a local ``LOANSIGHT_RAG_POINTER`` the agents read the index where it is. With an ``s3://`` one,
``refresh`` runs with the serving file's (at startup, then every ``LOANSIGHT_SERVING_REFRESH_SECONDS``):
when the pointer names a ``corpus_version`` not here yet, it downloads that version's files into
``ai/rag/`` beside the SQLite file, then writes ``current.json`` last, so the agents' MCP server never
reads a half-copied index; it loads the new version on its next search. A failed refresh keeps the
index here. The layout is the one the pipeline's ``rag_refresh`` writes
(``pipeline/src/loansight/rag_sync.py``):

    rag/current.json                      {"corpus_version", "dir", ...}
    rag/{dir}/chunks.parquet              the passages
    rag/{dir}/embeddings.npy              their vectors
"""

from __future__ import annotations

import json
import logging
import posixpath
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from loansight_api.config import Settings
from loansight_api.serving import ServingError, split_s3

log = logging.getLogger(__name__)

INDEX_FILES = ("chunks.parquet", "embeddings.npy")


class GuidanceState:
    def __init__(self, settings: Settings, s3: Callable[[], Any]) -> None:
        """``s3`` returns the S3 client (the serving file's, so both share one)."""
        self.settings = settings
        self._s3 = s3
        self.last_error: str | None = None

    @property
    def is_s3(self) -> bool:
        return self.settings.rag_pointer.startswith("s3://")

    @property
    def agents_dir(self) -> Path:
        """The folder the agents read ``current.json`` and the index from."""
        if self.is_s3:
            return Path(self.settings.sqlite_path).resolve().parent / "ai" / "rag"
        return Path(self.settings.rag_pointer).resolve().parent

    def refresh(self) -> bool:
        """Download a new index version from S3. True when the agents' index changed. Never raises."""
        if not self.is_s3:
            return False
        try:
            changed = self._refresh()
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            log.warning("guidance index refresh failed, keeping the index here: %s", self.last_error)
            return False
        self.last_error = None
        return changed

    def _refresh(self) -> bool:
        bucket, key = split_s3(self.settings.rag_pointer)
        s3 = self._s3()
        raw = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        pointer = json.loads(raw)
        version, folder = pointer["corpus_version"], pointer["dir"]
        if not folder or folder in (".", "..") or "/" in folder:
            raise ServingError(f"{self.settings.rag_pointer}: dir {folder!r} is not a folder name")
        local = self.agents_dir / "current.json"
        if local.exists() and json.loads(local.read_text()).get("corpus_version") == version:
            return False
        target = self.agents_dir / folder
        part = target.with_name(f"{folder}.part")
        shutil.rmtree(part, ignore_errors=True)
        part.mkdir(parents=True)
        root = posixpath.dirname(key)
        for name in INDEX_FILES:
            s3.download_file(bucket, posixpath.join(root, folder, name), str(part / name))
        shutil.rmtree(target, ignore_errors=True)
        part.rename(target)
        tmp = local.with_suffix(".tmp")
        tmp.write_bytes(raw)
        tmp.replace(local)
        # The MCP server holds the index it loaded in memory, so older folders are not read again.
        for old in self.agents_dir.iterdir():
            if old.is_dir() and old.name != folder:
                shutil.rmtree(old, ignore_errors=True)
        log.info("guidance index %s downloaded", version)
        return True
