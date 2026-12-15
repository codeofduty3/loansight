"""Settings, read from environment variables prefixed ``LOANSIGHT_`` (see ``api/.env.example``)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LOANSIGHT_", env_file=".env", extra="ignore")

    env: Literal["dev", "test", "staging", "production"] = "dev"
    api_key: SecretStr
    # serving/current.json: a local path, relative to where the API starts (`make api` starts it in
    # api/), or an s3:// URI. The fixture is used in dev and tests.
    serving_pointer: str = "../tests/fixtures/serving/current.json"
    # How often the pointer is read again, in seconds.
    serving_refresh_seconds: float = Field(900, gt=0)
    # Where a serving file downloaded from S3 is kept, one file per SHA-256.
    serving_cache_dir: str = "data/serving"
    # DuckDB's own memory cap and threads, per connection. Left unset, DuckDB sizes its cache from the
    # machine's memory, not the container's (1536 MiB on the API instance), and a heavy query can
    # pass the container's limit and get it killed. The serving file's connection gets the larger
    # cap; each per-request read of the gold and silver tables in S3 (a loan off the list) the
    # smaller. The agents' connection has its own cap in ai/ (duckdb_memory_limit, 256MB).
    # Budget: docs/operations.md#api-instance-memory.
    duckdb_memory_limit: str = "512MB"
    lake_duckdb_memory_limit: str = "256MB"
    duckdb_threads: int = Field(2, ge=1)
    # rag/current.json, the guidance index the agents cite (issue P3): a local path, relative to api/,
    # or an s3:// URI. The default is the index `ai/` builds locally. An s3:// index is downloaded
    # beside the SQLite file, in ai/rag/, and read again with the serving pointer.
    rag_pointer: str = "../ai/var/rag/current.json"
    # The full gold tables, read for a loan that isn't on the list (issue P2): s3://…/loansight/gold on
    # AWS, or a local folder of {table}/release=YYYY-MM/*.parquet. Unset, such a loan has no snapshot.
    gold_root: str | None = None
    # silver/fannie_performance's parent, read for the payment history of a loan that isn't on the list
    # (issue P2): s3://…/loansight/silver on AWS, or a local folder of
    # fannie_performance/acq_quarter=YYYYQn/*.parquet. Unset, such a loan has no payment history.
    silver_root: str | None = None
    # Bucket /health checks. Left unset, an s3:// pointer's bucket is used; with a local pointer
    # and no bucket, /health leaves out `s3`.
    s3_bucket: str | None = None
    # Review decisions and LLM call logs (issue P2 adds the tables, the S3 backup and the restore).
    sqlite_path: str = "data/loansight.sqlite"
    # Where the SQLite file is copied after each review and nightly, and restored from at startup when
    # there is no file (issue P2): s3://…/loansight/backups/<environment> on AWS. Unset: no backups.
    backup_root: str | None = None
    # LLM providers, the same variables as ai/.env: OpenAI is the default (issue #160), Groq the alternative,
    # OpenRouter the last fallback.
    openai_api_key: SecretStr | None = Field(None, validation_alias=AliasChoices("OPENAI_API_KEY"))
    groq_api_key: SecretStr | None = Field(None, validation_alias=AliasChoices("GROQ_API_KEY"))
    openrouter_api_key: SecretStr | None = Field(None, validation_alias=AliasChoices("OPENROUTER_API_KEY"))


@lru_cache
def get_settings() -> Settings:
    return Settings()
