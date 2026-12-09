"""Test doubles: a scripted LLM, a deterministic embedder, and a full synthetic environment."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from loansight_ai.config import Settings
from loansight_ai.data.build_gold import build_quarter
from loansight_ai.data.build_snapshot import build_snapshot
from loansight_ai.data.synthetic import simulate_raw
from loansight_ai.fileio import atomic_write_json
from loansight_ai.llm.gateway import LLMUnavailable

TEST_MODEL_VERSION = "test-model"
# Synthetic score: log-odds weight per standardized feature (stands in for the pipeline's model)
SCORE_WEIGHTS = {"credit_score": -0.9, "orig_ltv": 0.6, "dti": 0.5, "orig_interest_rate": 0.4}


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
        self.calls[node].append({"alias": alias, "agent": agent, "system": system, "user": user})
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


def write_scores(gold_dir: Path, model_version: str = TEST_MODEL_VERSION) -> None:
    """Write gold loan_scores partitions the way the pipeline does: score, decile, top 3 stored drivers.

    The score is a fixed logistic formula, not a trained model: the AI layer only reads scores.
    """
    parts = sorted((gold_dir / "loan_features").glob("acq_year=*/acq_quarter=*"))
    frames = {part: pd.read_parquet(part / "part-0.parquet") for part in parts}
    allf = pd.concat(frames.values())
    stats = {f: (allf[f].mean(), allf[f].std() or 1.0) for f in SCORE_WEIGHTS}
    for part, df in frames.items():
        contrib = pd.DataFrame(
            {f: w * (df[f].fillna(stats[f][0]) - stats[f][0]) / stats[f][1] for f, w in SCORE_WEIGHTS.items()}
        )
        pd_cal = 1 / (1 + np.exp(-(contrib.sum(axis=1) - 4.0)))
        order = np.argsort(-contrib.abs().to_numpy(), axis=1)[:, :3]
        feats = np.asarray(contrib.columns)
        out = pd.DataFrame(
            {
                "loan_id": df.loan_id.to_numpy(),
                "acquisition_quarter": df.acquisition_quarter.to_numpy(),
                "model_version": model_version,
                "pd_raw": pd_cal.round(6).to_numpy(),
                "pd_calibrated": pd_cal.round(6).to_numpy(),
                "risk_decile": (np.ceil(pd_cal.rank(pct=True) * 10)).clip(1, 10).astype("int16").to_numpy(),
            }
        )
        rows = np.arange(len(df))[:, None]
        top = contrib.to_numpy()[rows, order]
        for k in range(3):
            out[f"driver_{k + 1}_feature"] = feats[order[:, k]]
            out[f"driver_{k + 1}_logodds"] = top[:, k].round(4)
        out["scored_at"] = pd.Timestamp("2026-12-01")
        dest = gold_dir / "loan_scores" / part.parent.name / part.name
        dest.mkdir(parents=True)
        out.to_parquet(dest / "part-0.parquet", index=False)


def build_environment(root: Path, loans_per_quarter: int = 3000) -> Settings:
    settings = Settings(
        var_dir=root,
        rag_dir=root / "rag",
        hf_cache_dir=root / "hf",
        llm_cache_enabled=False,
        groq_api_key=None,
        openrouter_api_key=None,
    )
    raw = root / "raw"
    raw.mkdir(parents=True)
    for k, q in enumerate(["2019Q1", "2020Q1"]):
        f = raw / f"{q}_sample.parquet"
        simulate_raw(q, loans_per_quarter, seed=100 + k, id_offset=k * 10_000_000).to_parquet(f, index=False)
        build_quarter(f, q, settings.gold_dir)
    write_scores(settings.gold_dir)
    build_snapshot(settings.gold_dir, settings.serving_dir, TEST_MODEL_VERSION)

    chunks = pd.DataFrame(
        [
            {
                "chunk_id": c,
                "doc": "Fannie Mae Selling Guide",
                "section_id": s,
                "title": t,
                "url": f"https://selling-guide.fanniemae.com/sel/{s.lower()}",
                "effective_date": None,
                "topics": topics,
                "text": f"{s} {t}: {text}",
                "content_hash": c,
            }
            for c, s, t, topics, text in GUIDE
        ]
    )
    d = settings.rag_dir / "corpus_test"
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
