"""The agents behind ``/ask`` and ``/explain`` (issue P3): the ``loansight_ai`` service, run inside the API.

The routes are ``loansight_ai.api.routes.router``, mounted on the protected router in ``main.py``. The
agents read data only through the MCP server (``loansight-data``), a child process started on the first
agent request, so the API starts even when no serving file is loaded yet. The MCP server reads the
serving file this API has loaded (``ServingState.agents_pointer``) and the guidance index in
``GuidanceState.agents_dir``. Each LLM call goes to ``llm_calls`` in the API's SQLite file
(``LOANSIGHT_SQLITE_PATH``); the agents' tool-call log is kept in ``ai/`` beside it.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from pydantic import SecretStr

from loansight_ai.api.service import AIService
from loansight_ai.config import Settings as AISettings
from loansight_ai.llm.gateway import CallStore, LLMClient, LLMGateway
from loansight_api.config import Settings

log = logging.getLogger(__name__)


def _secret(value: SecretStr | None) -> str | None:
    return value.get_secret_value() if value is not None else None


def ai_settings(settings: Settings, serving_pointer: Path, rag_dir: Path) -> AISettings:
    """The ``loansight_ai`` settings for the agents in this API, from the API's own settings."""
    return AISettings(
        var_dir=Path(settings.sqlite_path).resolve().parent / "ai",
        rag_dir=rag_dir,
        serving_pointer=serving_pointer.resolve(),
        openai_api_key=_secret(settings.openai_api_key),
        groq_api_key=_secret(settings.groq_api_key),
        openrouter_api_key=_secret(settings.openrouter_api_key),
        # LOANSIGHT_GOLD_ROOT is the API's (/loans reads gold in S3); the agents' MCP server can't read
        # S3, so it must not pick the variable up from the environment.
        gold_root=None,
    )


def build_agents(
    settings: Settings, serving_pointer: Path, rag_dir: Path, llm: LLMClient | None = None
) -> AIService:
    """``llm`` replaces the LiteLLM gateway in tests (recorded responses)."""
    s = ai_settings(settings, serving_pointer, rag_dir)
    if llm is None:
        try:
            store = CallStore(Path(settings.sqlite_path))
        except sqlite3.Error as exc:  # /health reports the SQLite error; the agents still answer
            log.warning("llm_calls kept in memory, %s can't be opened: %s", settings.sqlite_path, exc)
            store = CallStore(Path(":memory:"))
        llm = LLMGateway(s, store=store)
    return AIService(s, llm=llm)
