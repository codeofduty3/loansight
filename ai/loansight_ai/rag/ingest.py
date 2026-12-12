"""Build the guidance index from the Selling Guide and Servicing Guide sections listed in corpus.yaml.

Pipeline: fetch (cached HTML, polite delay) -> extract ``#topic_content`` -> split by subsection
headings -> word-bounded chunks with overlap -> embed (reusing vectors of unchanged chunks by content
hash) -> write ``rag/{corpus_version}/`` -> flip ``rag/current.json`` atomically.

Re-running with unchanged sources is a no-op ("corpus unchanged"). ``rag_refresh`` is the weekly Airflow
task (proposal 5.3): it downloads every page again and reports whether anything changed. It has no Airflow
imports, so it runs the same way in tests, from the command line and in the DAG.

Usage:
    python -m loansight_ai.rag.ingest [--refresh]   # --refresh re-downloads instead of using cached HTML
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import time
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import yaml
from bs4 import BeautifulSoup

from loansight_ai.config import PACKAGE_ROOT, Settings, get_settings
from loansight_ai.fileio import atomic_write_json
from loansight_ai.rag.index import Embedder, FastEmbedder

log = logging.getLogger(__name__)
CHUNK_WORDS = 220
OVERLAP_WORDS = 40
USER_AGENT = "loansight-rag-ingest/0.1 (academic project)"
TITLE_RE = re.compile(r"^(?P<id>[A-Z]\d[\w.\-]*),?\s+(?P<title>.*?)\s*(\((?P<date>\d{2}/\d{2}/\d{4})\))?$")


def fetch(url: str, cache: Path, refresh: bool) -> str:
    if cache.exists() and not refresh:
        return cache.read_text()
    for attempt in range(3):
        try:
            r = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=30, follow_redirects=True)
            r.raise_for_status()
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(r.text)
            time.sleep(1.0)  # be polite to the source site
            return r.text
        except httpx.HTTPError as e:
            log.warning("fetch %s failed (%s), attempt %d", url, e, attempt + 1)
            time.sleep(2**attempt)
    raise RuntimeError(f"could not fetch {url}")


def parse_section(html: str) -> tuple[str, str | None, list[tuple[str, str]]]:
    """Return (title, effective_date, [(subheading, text), ...]) from a Selling or Servicing Guide page."""
    soup = BeautifulSoup(html, "html.parser")
    content = soup.select_one("#topic_content")
    if content is None:
        raise ValueError("page layout changed: #topic_content not found")
    h1 = soup.find("h1")
    raw_title = h1.get_text(" ", strip=True) if h1 else ""
    m = TITLE_RE.match(re.sub(r"\s+", " ", raw_title))
    title = m.group("title") if m else raw_title
    date = m.group("date") if m else None

    parts: list[tuple[str, list[str]]] = [("Overview", [])]
    for el in content.find_all(["h2", "h3", "h4", "h5", "p", "li", "td"]):
        if el.name in ("h2", "h3", "h4", "h5"):
            parts.append((el.get_text(" ", strip=True), []))
            continue
        if el.find_parent(["li", "td"]) is not None and el.name == "p":
            continue  # nested paragraph already captured by its list item / cell
        text = el.get_text(" ", strip=True)
        if text:
            parts[-1][1].append(text)
    headings = {h for h, _ in parts[1:]}
    out = []
    for h, t in parts:
        text = " ".join(t)
        # The page's in-page navigation (a list of its own subheadings) carries no guidance.
        if h == "Overview" and (
            len(text.split()) < 60 or sum(x in text for x in headings) >= len(headings) > 1
        ):
            continue
        if text:
            out.append((h, text))
    return title, date, out


def chunk_words(text: str, size: int = CHUNK_WORDS, overlap: int = OVERLAP_WORDS) -> list[str]:
    words = text.split()
    if len(words) <= size:
        return [" ".join(words)] if words else []
    step = size - overlap
    return [" ".join(words[i : i + size]) for i in range(0, max(1, len(words) - overlap), step)]


def build_chunks(corpus: dict, raw_dir: Path, refresh: bool) -> pd.DataFrame:
    rows = []
    sections = [(src, sec) for src in corpus["sources"] for sec in src["sections"]]
    ids = [sec["id"] for _, sec in sections]
    if len(ids) != len(set(ids)):
        raise ValueError("section ids must be unique across guides: they name the cached page and the chunks")
    for src, sec in sections:
        url = src["base_url"] + sec["path"]
        html = fetch(url, raw_dir / f"{sec['id']}.html", refresh)
        title, date, parts = parse_section(html)
        n = 0
        for sub, text in parts:
            for piece in chunk_words(text):
                body = f"{sec['id']} {title} - {sub}: {piece}"
                rows.append(
                    {
                        "chunk_id": f"{sec['id']}#{n}",
                        "doc": src["doc"],
                        "section_id": sec["id"],
                        "title": f"{title} - {sub}" if sub != "Overview" else title,
                        "url": url,
                        "effective_date": date,
                        "topics": list(sec["topics"]),
                        "text": body,
                        "content_hash": hashlib.sha256(body.encode()).hexdigest(),
                    }
                )
                n += 1
        log.info("%s %s %s: %d chunks", src["doc"], sec["id"], title, n)
    if not rows:
        raise RuntimeError("corpus produced no chunks")
    return pd.DataFrame(rows)


def embed_with_cache(
    chunks: pd.DataFrame, rag_dir: Path, embedder: Embedder, model_name: str
) -> tuple[np.ndarray, int]:
    """Embed the chunks whose content hash isn't in the current index; return the vectors and that count."""
    cached: dict[str, np.ndarray] = {}
    ptr = rag_dir / "current.json"
    if ptr.exists():
        p = json.loads(ptr.read_text())
        if p.get("embedding_model") == model_name:
            old = pd.read_parquet(rag_dir / p["dir"] / "chunks.parquet")
            vecs = np.load(rag_dir / p["dir"] / "embeddings.npy")
            cached = dict(zip(old.content_hash, vecs, strict=True))
    todo = [i for i, h in enumerate(chunks.content_hash) if h not in cached]
    log.info("embedding %d new chunks (%d reused)", len(todo), len(chunks) - len(todo))
    new = embedder.embed_passages(chunks.text.iloc[todo].tolist()) if todo else np.empty((0, 0))
    out = []
    j = 0
    for h in chunks.content_hash:
        if h in cached:
            out.append(cached[h])
        else:
            out.append(new[j])
            j += 1
    return np.stack(out).astype(np.float32), len(todo)


def ingest(
    rag_dir: Path,
    embedder: Embedder,
    model_name: str,
    refresh: bool = False,
    corpus_file: Path = PACKAGE_ROOT / "rag" / "corpus.yaml",
) -> dict:
    """Build the index; return the pointer plus this run's ``changed``, ``embedded`` and ``reused``."""
    corpus = yaml.safe_load(corpus_file.read_text())
    chunks = build_chunks(corpus, rag_dir / "raw", refresh)
    version = hashlib.sha256((model_name + "".join(chunks.content_hash)).encode()).hexdigest()[:12]
    ptr = rag_dir / "current.json"
    if ptr.exists() and json.loads(ptr.read_text()).get("corpus_version") == version:
        log.info("corpus unchanged (%s)", version)
        return {**json.loads(ptr.read_text()), "changed": False, "embedded": 0, "reused": len(chunks)}
    emb, embedded = embed_with_cache(chunks, rag_dir, embedder, model_name)
    d = rag_dir / version
    d.mkdir(parents=True, exist_ok=True)
    chunks.to_parquet(d / "chunks.parquet", index=False)
    np.save(d / "embeddings.npy", emb)
    pointer = {
        "corpus_version": version,
        "dir": d.name,
        "embedding_model": model_name,
        "chunks": len(chunks),
        "sections": chunks.section_id.nunique(),
    }
    atomic_write_json(ptr, pointer)
    return {**pointer, "changed": True, "embedded": embedded, "reused": len(chunks) - embedded}


def rag_refresh(
    settings: Settings | None = None,
    embedder: Embedder | None = None,
    corpus_file: Path = PACKAGE_ROOT / "rag" / "corpus.yaml",
) -> dict:
    """Weekly Airflow task: download every source page again and rebuild only if a passage changed.

    Returns a JSON-safe summary (``corpus_version``, ``changed``, ``embedded``, ``reused``, ``chunks``,
    ``sections``) that the DAG can pass on. A page that can't be fetched or parsed raises, and the index
    in use stays as it was.
    """
    s = settings or get_settings()
    emb = embedder or FastEmbedder(s.embedding_model, s.hf_cache_dir)
    out = ingest(s.rag_dir, emb, s.embedding_model, refresh=True, corpus_file=corpus_file)
    log.info(
        "rag_refresh: %s, %d embedded, %d reused",
        f"new version {out['corpus_version']}" if out["changed"] else "no source changed",
        out["embedded"],
        out["reused"],
    )
    return out


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for noisy in ("httpx", "huggingface_hub"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    s = get_settings()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--refresh", action="store_true")
    a = p.parse_args(argv)
    ptr = ingest(s.rag_dir, FastEmbedder(s.embedding_model, s.hf_cache_dir), s.embedding_model, a.refresh)
    log.info(
        "guidance index %s: %d chunks from %d sections (%d embedded, %d reused)",
        ptr["corpus_version"],
        ptr["chunks"],
        ptr["sections"],
        ptr["embedded"],
        ptr["reused"],
    )


if __name__ == "__main__":
    main()
