"""The daily_run rag_refresh task: refresh the guidance index and keep it in S3.

The index itself is built by ai/loansight_ai/rag/ingest.py (docs/agents.md,
"Guidance index"): it downloads the two Fannie Mae guides again, reads the
glossary PDF from rag/raw/ (saved by hand: the site answers scripts with
HTTP 403), and re-embeds only the passages that changed. This module adds what
a stateless instance needs around that call:

  pull   bring the current index and the glossary PDF down from S3, so the
         build can reuse the stored vectors instead of re-embedding everything
         (the instance's disk starts empty on every boot)
  build  rag_refresh() from loansight_ai (imported lazily: the ai package and
         its models are only in the pipeline image, not in the test env)
  push   when a passage changed, upload the new version folder, then
         rag/current.json last, so a failed push leaves the pointer on the
         index that is still fully uploaded

S3 layout, under cfg.path() (the API instance's role reads loansight/rag/):
  rag/current.json                      which version is live
  rag/{corpus_version}/chunks.parquet   the passages
  rag/{corpus_version}/embeddings.npy   their vectors
  rag/raw/glossary.pdf                  uploaded by hand, new edition over it
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path

from loansight import storage
from loansight.config import Settings

log = logging.getLogger(__name__)

POINTER_KEY = "rag/current.json"
GLOSSARY_KEY = "rag/raw/glossary.pdf"
INDEX_FILES = ("chunks.parquet", "embeddings.npy")


def pull_index(cfg: Settings, rag_dir: Path) -> dict | None:
    """Download the live index (pointer, version folder) and the glossary PDF
    into rag_dir. Returns the pointer, or None when S3 has no index yet."""
    storage.download_file(cfg, cfg.path(GLOSSARY_KEY), str(rag_dir / "raw" / "glossary.pdf"))
    pointer = storage.get_json(cfg, cfg.path(POINTER_KEY))
    if not pointer:
        log.info("No rag/current.json in S3 yet: first build embeds everything")
        return None
    version_dir = pointer["dir"]
    for name in INDEX_FILES:
        key = cfg.path("rag", version_dir, name)
        if not storage.download_file(cfg, key, str(rag_dir / version_dir / name)):
            log.warning("S3 index incomplete (%s missing): rebuilding from scratch", key)
            return None
    (rag_dir / "current.json").write_text(json.dumps(pointer, indent=2))
    return pointer


def push_index(cfg: Settings, rag_dir: Path, result: dict) -> list[str]:
    """Upload the new version folder, then the pointer last."""
    uploaded = []
    for name in INDEX_FILES:
        local = rag_dir / result["dir"] / name
        uploaded.append(storage.upload_file(cfg, str(local), cfg.path("rag", result["dir"], name)))
    uploaded.append(storage.upload_file(cfg, str(rag_dir / "current.json"), cfg.path(POINTER_KEY)))
    return uploaded


def _default_refresh(rag_dir: Path) -> dict:
    from loansight_ai.config import Settings as AiSettings
    from loansight_ai.rag.ingest import rag_refresh

    return rag_refresh(settings=AiSettings(rag_dir=rag_dir))


def refresh_and_sync(
    cfg: Settings,
    rag_dir: Path | None = None,
    refresh: Callable[[Path], dict] | None = None,
) -> dict:
    """Pull the index, refresh it, push it back when it changed."""
    rag_dir = rag_dir or Path(cfg.shared_dir, "rag")
    rag_dir.mkdir(parents=True, exist_ok=True)
    pull_index(cfg, rag_dir)
    result = (refresh or _default_refresh)(rag_dir)
    if result.get("changed"):
        uploaded = push_index(cfg, rag_dir, result)
        log.info("Guidance index %s pushed: %d files", result["corpus_version"], len(uploaded))
    else:
        log.info("Guidance index unchanged (%s)", result.get("corpus_version"))
    return result
