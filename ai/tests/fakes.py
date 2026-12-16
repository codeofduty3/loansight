"""Test doubles: a scripted LLM, a deterministic embedder, and a full synthetic environment."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from loansight_ai.config import Settings
from loansight_ai.fileio import atomic_write_json
from loansight_ai.llm.gateway import LLMUnavailable
from tests.serving_fake import build_serving, write_gold


class FakeLLM:
    """Scripted responses per node. A script item is a model instance, a callable(system, user) ->
    model instance, or an Exception (raised)."""

    def __init__(self, scripts: dict[str, list]):
        self.scripts = {k: list(v) for k, v in scripts.items()}
        self.calls: dict[str, list[dict]] = defaultdict(list)

    async def complete_json(
        self,
        alias,
        system,
        user,
        schema,
        *,
        agent,
        node,
        trace_id=None,
        cache_scope="",
        temperature=0.0,
        max_tokens=2000,
    ):
        self.calls[node].append(
            {"alias": alias, "agent": agent, "system": system, "user": user, "cache_scope": cache_scope}
        )
        queue = self.scripts.get(node)
        if not queue:
            raise LLMUnavailable(f"no scripted response for {node}")
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        out = item(system, user) if callable(item) else item
        return schema.model_validate(out.model_dump() if hasattr(out, "model_dump") else out)


class HashEmbedder:
    """Bag-of-words hashing embedder: deterministic, no downloads."""

    dim = 256

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        for w in text.lower().split():
            w = "".join(ch for ch in w if ch.isalnum())
            if w:
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % self.dim] += 1
        n = np.linalg.norm(v)
        return v / n if n else v

    def embed_passages(self, texts):
        return np.stack([self._vec(t) for t in texts])

    def embed_query(self, text):
        return self._vec(text)


GUIDE = [
    (
        "B3-6-02#1",
        "B3-6-02",
        "Debt-to-Income Ratios - Maximum DTI Ratios",
        ["dti"],
        (
            "For manually underwritten loans the maximum total debt-to-income ratio is 36 percent of stable "
            "monthly income; the maximum can be exceeded up to 45 percent with strong compensating factors. "
            "DTI ratio."
        ),
    ),
    (
        "B3-5.1-01#4",
        "B3-5.1-01",
        "General Requirements for Credit Scores - Minimum Credit Score",
        ["credit_score"],
        "The minimum credit score requirement is 620 for fixed-rate loans. Credit score requirements apply.",
    ),
    (
        "B2-1.2-01#1",
        "B2-1.2-01",
        "Loan-to-Value (LTV) Ratios",
        ["ltv"],
        (
            "The LTV ratio is the loan amount divided by the property value. Maximum loan-to-value ratio "
            "limits apply."
        ),
    ),
    (
        "B7-1-02#0",
        "B7-1-02",
        "Mortgage Insurance Coverage Requirements",
        ["mortgage_insurance", "ltv"],
        (
            "Mortgage insurance is required for loans with LTV ratios above 80 percent. Coverage "
            "requirements vary."
        ),
    ),
    (
        "B2-1.3-03#1",
        "B2-1.3-03",
        "Cash-Out Refinance Transactions - Eligibility",
        ["cash_out", "loan_purpose"],
        "Cash-out refinance transactions have eligibility requirements including maximum LTV ratios.",
    ),
]
SERVICING_GUIDE = [
    (
        "D2-3.1-01#0",
        "D2-3.1-01",
        "Determining the Appropriate Workout Option",
        ["delinquency", "workout"],
        "When a borrower is 60 or more days delinquent the servicer must evaluate the borrower for workout "
        "options.",
    ),
]


def build_environment(root: Path, *, gold: bool = False) -> Settings:
    """Settings over a test serving file (and optional gold Parquet) plus a tiny guidance index."""
    settings = Settings(
        var_dir=root,
        rag_dir=root / "rag",
        hf_cache_dir=root / "hf",
        serving_pointer=build_serving(root),
        gold_root=write_gold(root) if gold else None,
        llm_cache_enabled=False,
        openai_api_key=None,  # a key in ai/.env must not reach a test
        anthropic_api_key=None,
        gemini_api_key=None,
        groq_api_key=None,
        openrouter_api_key=None,
    )

    chunks = pd.DataFrame(
        [
            {
                "chunk_id": c,
                "doc": doc,
                "section_id": s,
                "title": t,
                "url": f"{site}/{s.lower()}",
                "effective_date": None,
                "topics": topics,
                "text": f"{s} {t}: {text}",
                "content_hash": c,
            }
            for doc, site, guide in (
                ("Selling Guide", "https://selling-guide.fanniemae.com/sel", GUIDE),
                ("Servicing Guide", "https://servicing-guide.fanniemae.com/svc", SERVICING_GUIDE),
            )
            for c, s, t, topics, text in guide
        ]
    )
    d = settings.rag_dir / "test"
    d.mkdir(parents=True)
    chunks.to_parquet(d / "chunks.parquet", index=False)
    np.save(d / "embeddings.npy", HashEmbedder().embed_passages(chunks.text.tolist()))
    atomic_write_json(
        settings.rag_dir / "current.json",
        {"corpus_version": "test", "dir": d.name, "embedding_model": "hash", "chunks": len(chunks)},
    )
    return settings


def first_row_answer(system: str, user: str) -> dict:
    """Narration that only restates the first result row (always grounded)."""
    payload = json.loads(user.split("\n\nYour previous")[0])
    if not payload["rows"]:
        return {"answer": "The query returned no rows."}
    cells = ", ".join(f"{c} = {v}" for c, v in zip(payload["columns"], payload["rows"][0], strict=False))
    return {"answer": f"The first result row is: {cells}."}
