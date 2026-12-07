"""Settings, read from environment variables prefixed ``LOANSIGHT_`` (see ``api/.env.example``)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LOANSIGHT_", env_file=".env", extra="ignore")

    env: Literal["dev", "test", "staging", "production"] = "dev"
    api_key: SecretStr
    # Local path or s3:// URI of serving/current.json; the fixture is used in dev and tests.
    serving_pointer: str = "tests/fixtures/serving/current.json"
    serving_refresh_seconds: int = 900


@lru_cache
def get_settings() -> Settings:
    return Settings()
