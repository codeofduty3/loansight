"""Runtime configuration (contract C5).

Every setting can be overridden with an environment variable prefixed ``LOANSIGHT_``
(for example ``LOANSIGHT_VAR_DIR``) or from ``ai/.env``. Provider API keys use their
conventional names (``OPENAI_API_KEY``, ``GROQ_API_KEY``, ``OPENROUTER_API_KEY``, and for the provider
comparison ``ANTHROPIC_API_KEY`` and ``GEMINI_API_KEY``) so they work with other tools too.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_ROOT.parent  # ai/
REPO_ROOT = PROJECT_ROOT.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="LOANSIGHT_",
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,  # Settings(groq_api_key=...) works in tests, not only the env name
    )

    # ---- storage layout ----
    var_dir: Path = PROJECT_ROOT / "var"  # logs and llm_calls
    rag_dir: Path = PROJECT_ROOT / "var" / "rag"  # guidance index
    hf_cache_dir: Path = PROJECT_ROOT / "var" / "hf_cache"  # embedding-model cache

    # ---- serving file (issue S2) ----
    # serving/current.json; its `path` is relative to the folder that holds serving/. The default is
    # the S2 fixture (`make fixture-pull`), the same default as the API's LOANSIGHT_SERVING_POINTER.
    serving_pointer: Path = REPO_ROOT / "tests" / "fixtures" / "serving" / "current.json"
    # Folder holding gold/<table>/release=YYYY-MM/*.parquet. When set, loan_snapshots, loan_outcomes and
    # loan_scores are queryable as well (proposal 5.5). Local paths only for now; reading S3 needs I1.
    gold_root: Path | None = None

    # ---- DuckDB limits ----
    duckdb_memory_limit: str = "256MB"
    duckdb_threads: int = 2
    sql_timeout_s: float = 10.0
    sql_max_rows: int = 200  # proposal 5.5 and openapi.yaml: LIMIT ≤ 200 on Portfolio Analyst SQL
    sql_rows_to_llm: int = 50

    # ---- LLM (LiteLLM Router) ----
    # Aliases, models, fallbacks, timeout and retries live in llm_config.yaml (proposal 5.5).
    llm_config_path: Path = PACKAGE_ROOT / "llm" / "llm_config.yaml"  # LOANSIGHT_LLM_CONFIG_PATH
    # Keys keep their conventional names. They are read here because ai/.env is not exported to the
    # environment, where LiteLLM would look; the gateway hands each deployment its provider's key.
    openai_api_key: str | None = Field(default=None, validation_alias=AliasChoices("OPENAI_API_KEY"))
    # Anthropic and Google: only the provider comparison (issue A8) uses them.
    anthropic_api_key: str | None = Field(default=None, validation_alias=AliasChoices("ANTHROPIC_API_KEY"))
    gemini_api_key: str | None = Field(default=None, validation_alias=AliasChoices("GEMINI_API_KEY"))
    groq_api_key: str | None = Field(default=None, validation_alias=AliasChoices("GROQ_API_KEY"))
    openrouter_api_key: str | None = Field(default=None, validation_alias=AliasChoices("OPENROUTER_API_KEY"))
    llm_cache_enabled: bool = True

    # ---- RAG ----
    embedding_model: str = "BAAI/bge-small-en-v1.5"

    # ---- API ----
    max_concurrent_agent_requests: int = 4  # protects free-tier LLM rate limits
    agent_timeout_s: float = 60.0

    # ---- guardrails ----
    max_question_chars: int = 500
    router_min_confidence: float = 0.6

    # derived paths ---------------------------------------------------------------
    @property
    def logs_dir(self) -> Path:
        return self.var_dir / "logs"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
