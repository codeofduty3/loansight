"""LLM gateway: OpenAI-compatible providers (Groq, OpenRouter) behind one schema-validated call.

Design choices for free-tier models:
* No native tool calling. Agents are explicit LangGraph state machines; the LLM is asked for JSON
  matching a Pydantic schema at specific nodes, and code validates it ("the LLM proposes, code decides").
* Validation repair: an output that fails the schema is sent back once with the validation error.
* Resilience: per-provider retries with exponential backoff and jitter (honoring Retry-After) on
  429/5xx/timeouts; non-retryable errors (auth, bad model) skip to the next provider. When every
  provider fails, ``LLMUnavailable`` is raised and the agent returns its deterministic fallback.
* Cost control: SQLite response cache keyed by (role, prompts, schema, data_version); every call,
  cached or not, is logged to ``llm_calls`` (tokens, latency, provider, model, status) for the
  token/cost report.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import random
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol, TypeVar

import openai
from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError

from loansight_ai.config import Settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
Role = Literal["small", "large"]

PROVIDER_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}


class LLMUnavailable(RuntimeError):
    """All providers failed or returned unusable output."""


class LLMClient(Protocol):
    async def complete_json(
        self,
        role: Role,
        system: str,
        user: str,
        schema: type[T],
        *,
        node: str,
        trace_id: str | None = None,
        cache_scope: str = "",
        temperature: float = 0.0,
        max_tokens: int = 2000,
    ) -> T: ...


@dataclass
class Provider:
    name: str
    client: AsyncOpenAI
    models: dict[str, str]  # role -> model id
    json_mode: bool = True  # flipped off if the provider rejects response_format
    reasoning: bool = True  # send reasoning_effort to reasoning models; flipped off if rejected


REASONING_MODEL_PREFIXES = ("openai/gpt-oss", "gpt-oss", "qwen/qwen3", "deepseek-r1")


def _is_reasoning_model(model: str) -> bool:
    return model.lower().startswith(REASONING_MODEL_PREFIXES)


def extract_json(text: str) -> str:
    """Pull the first balanced JSON object out of a model reply (handles ```json fences, prose)."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.MULTILINE)
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON object in output")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    raise ValueError("unterminated JSON object in output")


class CallStore:
    """SQLite response cache + call log (thread-safe; tiny writes)."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._con.executescript("""
                CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, response TEXT, created TEXT);
                CREATE TABLE IF NOT EXISTS llm_calls (
                    ts TEXT, trace_id TEXT, node TEXT, role TEXT, provider TEXT, model TEXT,
                    prompt_tokens INTEGER, completion_tokens INTEGER, latency_ms REAL,
                    status TEXT, cache_hit INTEGER, error TEXT);
            """)

    def get(self, key: str) -> str | None:
        with self._lock:
            row = self._con.execute("SELECT response FROM cache WHERE key = ?", [key]).fetchone()
        return row[0] if row else None

    def put(self, key: str, response: str) -> None:
        with self._lock:
            self._con.execute(
                "INSERT OR REPLACE INTO cache VALUES (?, ?, ?)",
                [key, response, datetime.now(UTC).isoformat()],
            )
            self._con.commit()

    def log(self, **r) -> None:
        with self._lock:
            self._con.execute(
                "INSERT INTO llm_calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    datetime.now(UTC).isoformat(timespec="milliseconds"),
                    r.get("trace_id"),
                    r.get("node"),
                    r.get("role"),
                    r.get("provider"),
                    r.get("model"),
                    r.get("prompt_tokens"),
                    r.get("completion_tokens"),
                    r.get("latency_ms"),
                    r.get("status"),
                    int(r.get("cache_hit", False)),
                    r.get("error"),
                ],
            )
            self._con.commit()

    def usage_by_trace(self, trace_id: str) -> dict:
        with self._lock:
            row = self._con.execute(
                "SELECT count(*), coalesce(sum(prompt_tokens),0), coalesce(sum(completion_tokens),0), "
                "sum(cache_hit), group_concat(DISTINCT model) FROM llm_calls WHERE trace_id = ?",
                [trace_id],
            ).fetchone()
        return {
            "llm_calls": row[0],
            "prompt_tokens": row[1],
            "completion_tokens": row[2],
            "cache_hits": row[3] or 0,
            "models": [m for m in (row[4] or "").split(",") if m],
        }


class LLMGateway:
    def __init__(self, settings: Settings, store: CallStore | None = None):
        self.s = settings
        self.store = store or CallStore(settings.logs_dir / "llm.sqlite")
        self.providers: list[Provider] = []
        keys = {"groq": settings.groq_api_key, "openrouter": settings.openrouter_api_key}
        models = {
            "groq": {"small": settings.groq_model_small, "large": settings.groq_model_large},
            "openrouter": {
                "small": settings.openrouter_model_small,
                "large": settings.openrouter_model_large,
            },
        }
        for name in settings.llm_providers:
            if keys.get(name):
                self.providers.append(
                    Provider(
                        name,
                        AsyncOpenAI(
                            api_key=keys[name],
                            base_url=PROVIDER_URLS[name],
                            timeout=settings.llm_timeout_s,
                            max_retries=0,
                        ),
                        models[name],
                    )
                )
        if not self.providers:
            log.warning("no LLM provider configured (set GROQ_API_KEY and/or OPENROUTER_API_KEY)")

    @property
    def available(self) -> bool:
        return bool(self.providers)

    @staticmethod
    def _cache_key(role: str, system: str, user: str, schema: type[BaseModel], scope: str) -> str:
        blob = json.dumps(
            [role, system, user, schema.__name__, schema.model_json_schema(), scope], sort_keys=True
        )
        return hashlib.sha256(blob.encode()).hexdigest()

    async def complete_json(
        self,
        role: Role,
        system: str,
        user: str,
        schema: type[T],
        *,
        node: str,
        trace_id: str | None = None,
        cache_scope: str = "",
        temperature: float = 0.0,
        max_tokens: int = 2000,
    ) -> T:
        key = self._cache_key(role, system, user, schema, cache_scope)
        if self.s.llm_cache_enabled and (hit := self.store.get(key)) is not None:
            try:
                out = schema.model_validate_json(hit)
                self.store.log(trace_id=trace_id, node=node, role=role, status="ok", cache_hit=True)
                return out
            except ValidationError:
                pass  # schema changed since caching: fall through to a live call

        if not self.providers:
            raise LLMUnavailable("no LLM provider configured")
        sys_prompt = system + "\n\nRespond with a single JSON object only, no prose, no code fences."
        messages = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user}]
        last_error = "unknown"
        for provider in self.providers:
            try:
                out = await self._call_with_repair(
                    provider, role, messages, schema, node, trace_id, temperature, max_tokens
                )
                if self.s.llm_cache_enabled:
                    self.store.put(key, out.model_dump_json())
                return out
            except LLMUnavailable as e:
                last_error = f"{provider.name}: {e}"
                log.warning("provider %s failed for node %s: %s", provider.name, node, e)
        raise LLMUnavailable(last_error)

    async def _call_with_repair(
        self,
        p: Provider,
        role: Role,
        messages: list[dict],
        schema: type[T],
        node: str,
        trace_id: str | None,
        temperature: float,
        max_tokens: int,
    ) -> T:
        text = await self._call(p, role, messages, node, trace_id, temperature, max_tokens)
        try:
            return schema.model_validate_json(extract_json(text))
        except (ValueError, ValidationError) as e:
            err = str(e)[:800]
        repair = [
            *messages,
            {"role": "assistant", "content": text[:4000]},
            {
                "role": "user",
                "content": f"Your output failed validation:\n{err}\nReturn only the corrected JSON object.",
            },
        ]
        text = await self._call(p, role, repair, node + ":repair", trace_id, temperature, max_tokens)
        try:
            return schema.model_validate_json(extract_json(text))
        except (ValueError, ValidationError) as e:
            raise LLMUnavailable(f"invalid output after repair: {str(e)[:300]}") from e

    async def _call(
        self,
        p: Provider,
        role: Role,
        messages: list[dict],
        node: str,
        trace_id: str | None,
        temperature: float,
        max_tokens: int,
    ) -> str:
        model = p.models[role]
        for attempt in range(self.s.llm_max_retries + 1):
            t0 = time.perf_counter()
            kwargs = {
                "model": model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            if p.json_mode:
                kwargs["response_format"] = {"type": "json_object"}
            if p.reasoning and _is_reasoning_model(model):
                kwargs["reasoning_effort"] = self.s.llm_reasoning_effort
            try:
                resp = await p.client.chat.completions.create(**kwargs)
                usage = resp.usage
                self.store.log(
                    trace_id=trace_id,
                    node=node,
                    role=role,
                    provider=p.name,
                    model=model,
                    prompt_tokens=getattr(usage, "prompt_tokens", None),
                    completion_tokens=getattr(usage, "completion_tokens", None),
                    latency_ms=round(1000 * (time.perf_counter() - t0), 1),
                    status="ok",
                )
                content = resp.choices[0].message.content if resp.choices else None
                if not content:
                    raise LLMUnavailable("empty completion")
                return content
            except openai.BadRequestError as e:
                self._log_error(p, model, role, node, trace_id, t0, e)
                if p.json_mode and "response_format" in str(e).lower():
                    p.json_mode = False  # provider/model lacks JSON mode: retry in plain mode
                    continue
                if p.reasoning and "reasoning" in str(e).lower():
                    p.reasoning = False  # model rejects reasoning_effort: retry without it
                    continue
                raise LLMUnavailable(f"bad request: {str(e)[:200]}") from e
            except (openai.AuthenticationError, openai.PermissionDeniedError, openai.NotFoundError) as e:
                self._log_error(p, model, role, node, trace_id, t0, e)
                raise LLMUnavailable(f"{type(e).__name__}: {str(e)[:200]}") from e
            except (
                openai.RateLimitError,
                openai.APITimeoutError,
                openai.APIConnectionError,
                openai.InternalServerError,
                openai.APIStatusError,
            ) as e:
                self._log_error(p, model, role, node, trace_id, t0, e)
                if attempt == self.s.llm_max_retries:
                    raise LLMUnavailable(f"{type(e).__name__} after {attempt + 1} attempts") from e
                await asyncio.sleep(self._backoff(e, attempt))
        raise LLMUnavailable("retries exhausted")

    @staticmethod
    def _backoff(e: Exception, attempt: int) -> float:
        retry_after = None
        resp = getattr(e, "response", None)
        if resp is not None:
            with contextlib.suppress(TypeError, ValueError):
                retry_after = float(resp.headers.get("retry-after"))
        base = retry_after if retry_after is not None else 1.5 * 2**attempt
        return min(20.0, base) + random.uniform(0, 0.5)  # noqa: S311 - backoff jitter, not crypto

    def _log_error(
        self, p: Provider, model: str, role: str, node: str, trace_id: str | None, t0: float, e: Exception
    ) -> None:
        self.store.log(
            trace_id=trace_id,
            node=node,
            role=role,
            provider=p.name,
            model=model,
            latency_ms=round(1000 * (time.perf_counter() - t0), 1),
            status="error",
            error=f"{type(e).__name__}: {str(e)[:300]}",
        )
