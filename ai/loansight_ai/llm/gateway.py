"""LLM gateway: every model call goes through one LiteLLM Router (proposal 5.5, "API usage pattern").

* Aliases, not models: agents ask for ``llm-small`` or ``llm-large``; ``llm_config.yaml`` maps each alias
  to a provider and model, with a fallback alias on another provider. The Router applies the timeout
  (30 s), retries (2, with backoff) and the fallback.
* Structured output: the Pydantic class is passed to LiteLLM as ``response_format`` and the reply is
  checked with ``model_validate_json``. A reply that fails is sent back once with the validation error.
* Settings a model rejects are dropped (LiteLLM ``drop_params``): calls ask for ``temperature`` 0, but
  reasoning models such as OpenAI's gpt-6 family and Claude accept only their default, so they get none.
* Logging: a LiteLLM success and failure callback writes every call (each retry and fallback attempt
  too) to ``llm_calls`` in SQLite: agent, alias, provider and model, input, cached and output tokens,
  latency, cost from LiteLLM's price table (``completion_cost``), request id. Cache hits are logged
  too, with no tokens. The token and cost report (proposal 10) and each response's ``usage`` read it.
* Response cache: SQLite, keyed by alias, the models behind it, prompts, output schema and ``cache_scope``
  (the data version), so a new model in ``llm_config.yaml`` or new data never reuses an old reply.
* Request limits: each deployment's ``rpm``/``tpm`` in ``llm_config.yaml`` (the provider's free-tier limits
  for that model on our key), enforced by the Router's ``usage-based-routing-v2``; a deployment at its limit
  raises ``RateLimitError`` and the call moves to the alias's fallback.

No code calls a provider SDK directly; when every deployment fails, ``LLMUnavailable`` is raised and the
agent returns its deterministic fallback.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol, TypeVar

import litellm
import yaml
from litellm import Router
from litellm.integrations.custom_logger import CustomLogger
from litellm.types.router import RetryPolicy
from pydantic import BaseModel, ValidationError

from loansight_ai.config import Settings

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
Alias = Literal["llm-small", "llm-large", "llm-judge"]
CALL_LOG_FLUSH_TIMEOUT_S = 2.0
# Output cap per call. Reasoning models (Gemini, Claude) count their hidden reasoning in it: at 2,000,
# Gemini 4 Hydrogen often used it all on reasoning and returned no text (issue A8, docs/evaluation.md).
MAX_TOKENS = 8000


class LLMUnavailable(RuntimeError):
    """Every deployment failed or returned unusable output."""


class LLMClient(Protocol):
    async def complete_json(
        self,
        alias: Alias,
        system: str,
        user: str,
        schema: type[T],
        *,
        agent: str,
        node: str,
        trace_id: str | None = None,
        cache_scope: str = "",
        temperature: float = 0.0,
        max_tokens: int = MAX_TOKENS,
    ) -> T: ...


def _is_invalid_json_reply(message: str) -> bool:
    """True when Groq's own JSON check refused the reply ("Failed to validate JSON" in its error)."""
    return "failed to validate json" in message.lower()


def _failed_generation(message: str) -> str | None:
    """The reply Groq rejected, from its error body (``error.failed_generation``), or None if it has none."""
    start = message.find("{")
    if start < 0:
        return None
    try:
        body, _ = json.JSONDecoder().raw_decode(message[start:])
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
    text = error.get("failed_generation") if isinstance(error, dict) else None
    return text if isinstance(text, str) and text.strip() else None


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


# ============================================================================== llm_calls and cache
LLM_CALLS_COLUMNS = (
    "ts",
    "trace_id",
    "request_id",
    "agent",
    "node",
    "alias",
    "provider",
    "model",
    "input_tokens",
    "cached_tokens",
    "output_tokens",
    "latency_ms",
    "cost_usd",
    "status",
    "cache_hit",
    "error",
)


class CallStore:
    """SQLite response cache and ``llm_calls`` log (thread-safe; tiny writes)."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._con = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            cols = {r[1] for r in self._con.execute("PRAGMA table_info(llm_calls)")}
            if cols and "agent" not in cols:  # table from the prototype: keep it, start a new one
                self._con.execute("ALTER TABLE llm_calls RENAME TO llm_calls_prototype")
            self._con.executescript("""
                CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, response TEXT, created TEXT);
                CREATE TABLE IF NOT EXISTS llm_calls (
                    ts TEXT, trace_id TEXT, request_id TEXT, agent TEXT, node TEXT, alias TEXT,
                    provider TEXT, model TEXT, input_tokens INTEGER, cached_tokens INTEGER,
                    output_tokens INTEGER, latency_ms REAL, cost_usd REAL, status TEXT,
                    cache_hit INTEGER, error TEXT);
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

    def log(self, **r: Any) -> None:
        r.setdefault("ts", datetime.now(UTC).isoformat(timespec="milliseconds"))
        r["cache_hit"] = int(bool(r.get("cache_hit")))
        with self._lock:
            self._con.execute(
                f"INSERT INTO llm_calls ({', '.join(LLM_CALLS_COLUMNS)}) "  # noqa: S608 - fixed column names
                f"VALUES ({', '.join('?' * len(LLM_CALLS_COLUMNS))})",
                [r.get(c) for c in LLM_CALLS_COLUMNS],
            )
            self._con.commit()
        # The same row, one JSON line on stdout: the API container's output goes to CloudWatch,
        # where a trace id finds its calls with their timings (the SQLite copy stays the record).
        fields = {k: r.get(k) for k in LLM_CALLS_COLUMNS if k != "request_id"}
        log.info(json.dumps({"llm_call": fields}, default=str))

    def calls(self, trace_id: str) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._con.execute(
                f"SELECT {', '.join(LLM_CALLS_COLUMNS)} FROM llm_calls WHERE trace_id = ? ORDER BY rowid",  # noqa: S608 - fixed column names
                [trace_id],
            )
            return [dict(zip(LLM_CALLS_COLUMNS, row, strict=True)) for row in cur.fetchall()]

    def usage_by_trace(self, trace_id: str) -> dict[str, Any]:
        """The ``usage`` block of the API response (``Usage`` in openapi.yaml)."""
        with self._lock:
            row = self._con.execute(
                "SELECT count(*), coalesce(sum(input_tokens), 0), coalesce(sum(output_tokens), 0), "
                "coalesce(sum(cache_hit), 0), coalesce(sum(cost_usd), 0), "
                "group_concat(DISTINCT model) FROM llm_calls WHERE trace_id = ?",
                [trace_id],
            ).fetchone()
        return {
            "llm_calls": row[0],
            "prompt_tokens": row[1],
            "completion_tokens": row[2],
            "cache_hits": row[3],
            "cost_usd": round(row[4], 6),
            "models": [m for m in (row[5] or "").split(",") if m],
        }


# ============================================================================== LiteLLM callback
# litellm.callbacks is process-wide, so one logger serves every gateway; each request names its
# gateway in its metadata and the row goes to that gateway's store.
_STORES: dict[str, CallStore] = {}


def _usage_numbers(usage: Any) -> tuple[int | None, int | None, int | None]:
    if usage is None:
        return None, None, None
    details = getattr(usage, "prompt_tokens_details", None)
    cached = getattr(details, "cached_tokens", None) if details is not None else None
    return getattr(usage, "prompt_tokens", None), cached, getattr(usage, "completion_tokens", None)


class LLMCallLogger(CustomLogger):
    """Writes every LiteLLM call, success or failure, to ``llm_calls``."""

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        self._write(kwargs, response_obj, start_time, end_time, error=None)

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        exc = kwargs.get("exception")
        err = (
            f"{type(exc).__name__}: {exc}"
            if exc
            else (kwargs.get("standard_logging_object") or {}).get("error_str")
        )
        self._write(kwargs, None, start_time, end_time, error=str(err or "unknown error")[:300])

    def _write(self, kwargs: dict, response_obj: Any, start_time, end_time, error: str | None) -> None:
        meta = (kwargs.get("litellm_params") or {}).get("metadata") or {}
        store = _STORES.get(meta.get("loansight_gateway", ""))
        if store is None:  # a call made outside a LoanSight gateway
            return
        slo = kwargs.get("standard_logging_object") or {}
        input_tokens, cached_tokens, output_tokens = _usage_numbers(getattr(response_obj, "usage", None))
        try:
            latency_ms = round((end_time - start_time).total_seconds() * 1000, 1)
        except (AttributeError, TypeError):
            latency_ms = None
        store.log(
            trace_id=meta.get("trace_id"),
            request_id=slo.get("id") or kwargs.get("litellm_call_id"),
            agent=meta.get("agent"),
            node=meta.get("node"),
            alias=slo.get("model_group") or meta.get("model_group"),
            provider=slo.get("custom_llm_provider") or kwargs.get("custom_llm_provider"),
            model=slo.get("model") or kwargs.get("model"),
            input_tokens=input_tokens,
            cached_tokens=cached_tokens,
            output_tokens=output_tokens,
            latency_ms=latency_ms,
            cost_usd=slo.get("response_cost") if error is None else 0.0,
            status="error" if error else "ok",
            cache_hit=False,
            error=error,
        )


_CALL_LOGGER = LLMCallLogger()


async def _flush_call_log() -> None:
    """Wait until LiteLLM's background logging worker has written this request's rows."""
    try:
        from litellm.litellm_core_utils.logging_worker import GLOBAL_LOGGING_WORKER
    except ImportError:  # pragma: no cover - pinned version has it
        return
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(GLOBAL_LOGGING_WORKER.flush(), CALL_LOG_FLUSH_TIMEOUT_S)


# ============================================================================== Router config
def load_llm_config(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text())


def _provider(model: str) -> str:
    return model.split("/", 1)[0]


def build_router_spec(
    config: dict[str, Any], provider_key: Any
) -> tuple[list[dict], list[dict], dict[str, str | None]]:
    """Keep the deployments whose provider has a key; return (model_list, fallbacks, alias -> target).

    ``provider_key(provider) -> key or None``. An alias with no usable deployment of its own is sent to
    its first usable fallback; with none, it maps to None (calls raise ``LLMUnavailable``).
    """
    model_list = []
    for d in config.get("model_list", []):
        params = dict(d["litellm_params"])
        if not params.get("api_key"):
            key = provider_key(_provider(params["model"]))
            if not key:
                log.info("LLM deployment %s skipped: no key for %s", d["model_name"], params["model"])
                continue
            params["api_key"] = key
        model_list.append({"model_name": d["model_name"], "litellm_params": params})
    names = {d["model_name"] for d in model_list}
    settings = config.get("router_settings", {})
    fallbacks, targets = [], {}
    for entry in settings.get("fallbacks", []):
        for alias, chain in entry.items():
            usable = [c for c in chain if c in names]
            if alias in names and usable:
                fallbacks.append({alias: usable})
            targets[alias] = alias if alias in names else (usable[0] if usable else None)
    for name in names:
        targets.setdefault(name, name)
    return model_list, fallbacks, targets


# ============================================================================== gateway
class LLMGateway:
    def __init__(
        self, settings: Settings, store: CallStore | None = None, config: dict[str, Any] | None = None
    ):
        self.s = settings
        self.store = store or CallStore(settings.logs_dir / "llm.sqlite")
        self.id = uuid.uuid4().hex
        _STORES[self.id] = self.store
        if _CALL_LOGGER not in litellm.callbacks:
            litellm.callbacks.append(_CALL_LOGGER)

        config = config if config is not None else load_llm_config(settings.llm_config_path)
        model_list, fallbacks, self.targets = build_router_spec(config, self._provider_key)
        by_name = {d["model_name"]: d["litellm_params"]["model"] for d in model_list}
        chains = {alias: chain for f in fallbacks for alias, chain in f.items()}
        # The models that can answer each alias (its target, then the fallbacks), part of the cache key.
        self.models = {
            alias: [by_name[t], *(by_name[c] for c in chains.get(t, []))]
            for alias, t in self.targets.items()
            if t
        }
        self.providers = sorted({_provider(d["litellm_params"]["model"]) for d in model_list})
        rs = config.get("router_settings", {})
        self.router = (
            Router(
                model_list=model_list,
                fallbacks=fallbacks,
                timeout=rs.get("timeout"),
                num_retries=rs.get("num_retries", 0),
                routing_strategy=rs.get("routing_strategy", "simple-shuffle"),
                retry_policy=RetryPolicy(**rs["retry_policy"]) if rs.get("retry_policy") else None,
            )
            if model_list
            else None
        )
        if self.router is None:
            log.warning(
                "no LLM deployment has a key (set OPENAI_API_KEY, GROQ_API_KEY and/or OPENROUTER_API_KEY)"
            )

    def _provider_key(self, provider: str) -> str | None:
        known = {
            "openai": self.s.openai_api_key,
            "anthropic": self.s.anthropic_api_key,
            "gemini": self.s.gemini_api_key,
            "groq": self.s.groq_api_key,
            "openrouter": self.s.openrouter_api_key,
        }
        return known.get(provider) or os.environ.get(f"{provider.upper()}_API_KEY")

    @property
    def available(self) -> bool:
        return self.router is not None

    def _cache_key(self, alias: str, system: str, user: str, schema: type[BaseModel], scope: str) -> str:
        blob = json.dumps(
            [alias, self.models.get(alias), system, user, schema.__name__, schema.model_json_schema(), scope],
            sort_keys=True,
        )
        return hashlib.sha256(blob.encode()).hexdigest()

    async def complete_json(
        self,
        alias: Alias,
        system: str,
        user: str,
        schema: type[T],
        *,
        agent: str,
        node: str,
        trace_id: str | None = None,
        cache_scope: str = "",
        temperature: float = 0.0,
        max_tokens: int = MAX_TOKENS,
    ) -> T:
        key = self._cache_key(alias, system, user, schema, cache_scope)
        if self.s.llm_cache_enabled and (hit := self.store.get(key)) is not None:
            try:
                out = schema.model_validate_json(hit)
                self.store.log(
                    trace_id=trace_id,
                    agent=agent,
                    node=node,
                    alias=alias,
                    status="ok",
                    cache_hit=True,
                    cost_usd=0.0,
                )
                return out
            except ValidationError:
                pass  # schema changed since caching: fall through to a live call

        target = self.targets.get(alias)
        if self.router is None or target is None:
            raise LLMUnavailable(f"no LLM deployment available for {alias}")
        sys_prompt = system + "\n\nRespond with a single JSON object only, no prose, no code fences."
        messages = [{"role": "system", "content": sys_prompt}, {"role": "user", "content": user}]
        call = {"target": target, "agent": agent, "trace_id": trace_id, "schema": schema}
        try:
            text = await self._call(messages, node, temperature, max_tokens, **call)
            try:
                out = schema.model_validate_json(extract_json(text))
            except (ValueError, ValidationError) as e:
                repair = [
                    *messages,
                    {"role": "assistant", "content": text[:4000]},
                    {
                        "role": "user",
                        "content": f"Your output failed validation:\n{str(e)[:800]}\n"
                        "Return only the corrected JSON object.",
                    },
                ]
                text = await self._call(repair, node + ":repair", temperature, max_tokens, **call)
                try:
                    out = schema.model_validate_json(extract_json(text))
                except (ValueError, ValidationError) as e2:
                    raise LLMUnavailable(f"invalid output after repair: {str(e2)[:300]}") from e2
        finally:
            await _flush_call_log()
        if self.s.llm_cache_enabled:
            self.store.put(key, out.model_dump_json())
        return out

    async def _call(
        self,
        messages: list[dict],
        node: str,
        temperature: float,
        max_tokens: int,
        *,
        target: str,
        agent: str,
        trace_id: str | None,
        schema: type[BaseModel],
    ) -> str:
        if self.router is None:
            raise LLMUnavailable("no LLM deployment available")
        metadata = {"loansight_gateway": self.id, "agent": agent, "node": node, "trace_id": trace_id}
        response_format: Any = schema
        for attempt in range(2):
            try:
                resp = await self.router.acompletion(
                    model=target,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format=response_format,
                    metadata=metadata,
                    drop_params=True,  # a model that rejects a setting (temperature) is called without it
                )
                break
            except litellm.BadRequestError as e:
                # A model without JSON-schema output (some free models): ask for plain JSON mode instead;
                # the reply is still validated against the schema.
                schema_rejected = any(w in str(e).lower() for w in ("response_format", "json_schema"))
                if response_format is schema and schema_rejected:
                    response_format = {"type": "json_object"}
                    continue
                if _is_invalid_json_reply(str(e)):
                    # Groq checked the reply's JSON itself and rejected it, but it returns the reply it
                    # rejected as failed_generation: validate that text like any reply (complete_json
                    # repairs it once if it is still invalid). Without it, retry the same call once.
                    failed = _failed_generation(str(e))
                    if failed is not None:
                        log.warning("recovered a reply Groq rejected as invalid JSON (%d chars)", len(failed))
                        return failed
                    log.warning(
                        "Groq rejected a reply as invalid JSON with no failed_generation; retrying once"
                    )
                    if attempt == 0:
                        continue
                raise LLMUnavailable(f"BadRequestError: {str(e)[:300]}") from e
            except Exception as e:  # LiteLLM maps provider errors to its own types; all mean "unavailable"
                raise LLMUnavailable(f"{type(e).__name__}: {str(e)[:300]}") from e
        content = resp.choices[0].message.content if resp.choices else None
        if not content:  # finish_reason "length": the output cap was used up, often by hidden reasoning
            finish = resp.choices[0].finish_reason if resp.choices else None
            raise LLMUnavailable(f"empty completion (finish_reason={finish})")
        return content
