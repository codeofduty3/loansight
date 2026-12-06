"""Runtime configuration (contract C5).

Every setting can be overridden with an environment variable prefixed ``LOANSIGHT_``
(for example ``LOANSIGHT_VAR_DIR``) or from ``code/ai/.env``. Provider API keys use their
conventional names (``GROQ_API_KEY``, ``OPENROUTER_API_KEY``) so they work with other tools too.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent  # code/ai


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LOANSIGHT_",
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---- storage layout (local paths for the PoC; S3 prefixes in deployment) ----
    var_dir: Path = PROJECT_ROOT / "var"
    raw_dir: Path = Path.home() / "fannie_raw"  # *_sample.parquet written by sample_quarters.sh
    # Shared across data sets (real vs synthetic): guidance index and model-weights cache.
    rag_dir: Path = PROJECT_ROOT / "var" / "rag"
    hf_cache_dir: Path = PROJECT_ROOT / "var" / "hf_cache"

    # ---- serving snapshot / DuckDB limits ----
    duckdb_memory_limit: str = "256MB"
    duckdb_threads: int = 2
    sql_timeout_s: float = 10.0
    sql_max_rows: int = 1000
    sql_rows_to_llm: int = 50

    # ---- LLM providers (OpenAI-compatible endpoints) ----
    llm_providers: list[str] = ["groq", "openrouter"]  # order = fallback order
    groq_api_key: str | None = Field(default=None, validation_alias=AliasChoices("GROQ_API_KEY"))
    openrouter_api_key: str | None = Field(
        default=None, validation_alias=AliasChoices("OPENROUTER_API_KEY")
    )
    # Checked Dec 2026: Groq shut down the Llama 3.x models on 2026-08-16 and recommends gpt-oss.
    # Free lineups change often: confirm with GET {provider}/models before a demo.
    groq_model_large: str = "openai/gpt-oss-120b"
    groq_model_small: str = "openai/gpt-oss-20b"
    openrouter_model_large: str = "google/gemma-4-31b-it:free"
    openrouter_model_small: str = "google/gemma-4-26b-a4b-it:free"
    # Reasoning models spend hidden tokens before answering; keep effort low for latency and budget.
    llm_reasoning_effort: str = "low"
    llm_timeout_s: float = 30.0
    llm_max_retries: int = 2
    llm_cache_enabled: bool = True

    # ---- RAG ----
    embedding_model: str = "BAAI/bge-small-en-v1.5"

    # ---- API ----
    max_concurrent_agent_requests: int = 4   # protects free-tier LLM rate limits
    agent_timeout_s: float = 60.0

    # ---- guardrails ----
    max_question_chars: int = 500
    router_min_confidence: float = 0.6

    # derived paths ---------------------------------------------------------------
    @property
    def gold_dir(self) -> Path:
        return self.var_dir / "gold"

    @property
    def models_dir(self) -> Path:
        return self.var_dir / "models"

    @property
    def serving_dir(self) -> Path:
        return self.var_dir / "serving"

    @property
    def logs_dir(self) -> Path:
        return self.var_dir / "logs"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
