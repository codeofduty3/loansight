"""Guidance vector index: exact cosine search over a small, versioned corpus.

Layout (built by ``loansight_ai.rag.ingest``):
    rag/current.json                         {"corpus_version", "dir", "embedding_model", "chunks"}
    rag/{corpus_version}/chunks.parquet      chunk_id, doc, section_id, title, url, page, topics, text,
                                             content_hash
    rag/{corpus_version}/embeddings.npy      float32 [n_chunks, dim], L2-normalized

Why not a vector database: the corpus is a few hundred to a few thousand chunks. Exact search on a
normalized float32 matrix takes well under a millisecond, adds no service or memory overhead
(important on a 512 MB host), and is deterministic. The ``Embedder`` protocol lets tests inject a
fake and lets us swap to Chroma or pgvector if the corpus ever grows.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

import numpy as np
import pandas as pd

from loansight_ai.schemas import GuidanceChunk


class Embedder(Protocol):
    def embed_passages(self, texts: list[str]) -> np.ndarray: ...
    def embed_query(self, text: str) -> np.ndarray: ...


class FastEmbedder:
    """Local ONNX embeddings via fastembed (no API calls, no rate limits)."""

    def __init__(self, model_name: str, cache_dir: Path | None = None):
        from fastembed import TextEmbedding  # imported lazily: ~1 s and ~100 MB

        self.model_name = model_name
        self._m = TextEmbedding(model_name=model_name, cache_dir=str(cache_dir) if cache_dir else None)

    @staticmethod
    def _norm(x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        return x / np.clip(np.linalg.norm(x, axis=-1, keepdims=True), 1e-12, None)

    def embed_passages(self, texts: list[str]) -> np.ndarray:
        return self._norm(np.stack(list(self._m.passage_embed(texts))))

    def embed_query(self, text: str) -> np.ndarray:
        return self._norm(np.stack(list(self._m.query_embed([text])))[0])


class GuidanceIndex:
    def __init__(self, chunks: pd.DataFrame, embeddings: np.ndarray, corpus_version: str, embedder: Embedder):
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings are misaligned")
        self.chunks = chunks.reset_index(drop=True)
        self.emb = embeddings.astype(np.float32)
        self.corpus_version = corpus_version
        self.embedder = embedder

    @classmethod
    def load(cls, rag_dir: Path, embedder: Embedder) -> GuidanceIndex:
        ptr = json.loads((rag_dir / "current.json").read_text())
        d = rag_dir / ptr["dir"]
        return cls(
            pd.read_parquet(d / "chunks.parquet"),
            np.load(d / "embeddings.npy"),
            ptr["corpus_version"],
            embedder,
        )

    def search(
        self, query: str, k: int = 4, topics: list[str] | None = None, min_score: float = 0.0
    ) -> list[GuidanceChunk]:
        q = self.embedder.embed_query(query)
        scores = self.emb @ q
        mask = np.ones(len(scores), dtype=bool)
        if topics:
            wanted = set(topics)
            mask = self.chunks.topics.map(lambda ts: bool(wanted & set(ts))).to_numpy()
            if not mask.any():  # topic filter matched nothing: fall back to the whole corpus
                mask[:] = True
        scores = np.where(mask, scores, -np.inf)
        order = np.argsort(-scores)[:k]
        out = []
        for i in order:
            if not np.isfinite(scores[i]) or scores[i] < min_score:
                continue
            r = self.chunks.iloc[i]
            page = r.get("page")  # an index built before pages were stored has no page column
            out.append(
                GuidanceChunk(
                    chunk_id=r.chunk_id,
                    doc=r.doc,
                    section_id=r.section_id,
                    title=r.title,
                    url=r.url,
                    page=None if page is None or pd.isna(page) else int(page),
                    text=r.text,
                    score=round(float(scores[i]), 4),
                )
            )
        return out
