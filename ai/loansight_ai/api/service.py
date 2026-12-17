"""AI service container: wires settings, LLM gateway, MCP data client and agents."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import secrets
import time
from collections import OrderedDict
from time import perf_counter
from typing import Any

from loansight_ai.agents.data_client import DataClient, MCPDataClient
from loansight_ai.agents.graph import LoanSightAgents
from loansight_ai.config import Settings
from loansight_ai.llm.gateway import LLMClient, LLMGateway
from loansight_common.schemas import ServingPointer

log = logging.getLogger(__name__)

CONFIRM_TTL_S = 600  # openapi.yaml: a confirm_token is valid for 10 minutes, for this question only
EXPLAIN_CACHE_SIZE = 500  # answered explanations kept in memory; the least recently asked are dropped first
TOOL_TRACE_SIZE = 500  # requests whose tool calls are kept in memory; the least recent are dropped first


def mcp_env(settings: Settings) -> dict[str, str]:
    """Settings the MCP server subprocess needs, so it reads the same files as this process."""
    env = {
        "LOANSIGHT_VAR_DIR": str(settings.var_dir),
        "LOANSIGHT_RAG_DIR": str(settings.rag_dir),
        "LOANSIGHT_SERVING_POINTER": str(settings.serving_pointer),
    }
    if settings.gold_root is not None:
        env["LOANSIGHT_GOLD_ROOT"] = str(settings.gold_root)
    return env


class ToolTrace:
    """Wraps the data client: every data-tool call an agent makes with a trace ID is kept under that
    trace, so the response can list the calls it made (``tool_calls``)."""

    def __init__(self, inner: DataClient):
        self.inner = inner
        self._calls: OrderedDict[str, list[dict]] = OrderedDict()

    async def call(self, tool: str, **args: Any) -> dict[str, Any]:
        t0 = perf_counter()
        result = await self.inner.call(tool, **args)
        if (trace_id := args.get("trace_id")) is not None:
            record = {
                "tool": tool,
                "args": {k: v for k, v in args.items() if k != "trace_id" and v is not None},
                "ok": bool(result.get("ok", True)),
                "error_code": result.get("error_code"),
                "latency_ms": round((perf_counter() - t0) * 1000, 1),
            }
            self._calls.setdefault(trace_id, []).append(record)
            self._calls.move_to_end(trace_id)
            while len(self._calls) > TOOL_TRACE_SIZE:
                self._calls.popitem(last=False)
        return result

    def calls(self, trace_id: str) -> list[dict]:
        return list(self._calls.get(trace_id, []))


class AIService:
    def __init__(self, settings: Settings, llm: LLMClient | None = None, data: DataClient | None = None):
        self.s = settings
        self.gateway = llm if llm is not None else LLMGateway(settings)
        self._data = data if data is not None else MCPDataClient(env=mcp_env(settings))
        self.data = ToolTrace(self._data)
        self.agents = LoanSightAgents(settings, self.gateway, self.data)
        self.agent_slots = asyncio.Semaphore(settings.max_concurrent_agent_requests)
        self._confirm_key = secrets.token_bytes(32)  # per process: a restart voids open tokens
        # Answered /explain responses, by loan, release and serving file (see explain_key)
        self._explain_cache: OrderedDict[tuple[str, str, str], dict] = OrderedDict()

    async def start(self) -> None:
        self.snapshot_pointer()  # fail fast if there is no serving snapshot
        if isinstance(self._data, MCPDataClient):
            await self._data.start()

    async def close(self) -> None:
        if isinstance(self._data, MCPDataClient):
            await self._data.close()

    def tool_calls(self, trace_id: str) -> list[dict]:
        """The data-tool calls this request made, in order (empty when it made none)."""
        return self.data.calls(trace_id)

    def snapshot_pointer(self) -> ServingPointer:
        """``serving/current.json``: the live release, the serving file's SHA-256 and the model in use."""
        return ServingPointer.model_validate_json(self.s.serving_pointer.read_text())

    def explain_key(self, loan_id: str, release: str | None) -> tuple[str, str, str]:
        """The cache key of an explanation: the loan, the release (the live one by default) and the serving
        file's SHA-256, so a new release or a changed file is never answered from the old explanation."""
        ptr = self.snapshot_pointer()
        return (loan_id, release or ptr.live_release, ptr.sha256)

    def explain_cached(self, key: tuple[str, str, str]) -> dict | None:
        if (hit := self._explain_cache.get(key)) is None:
            return None
        self._explain_cache.move_to_end(key)
        return hit

    def explain_store(self, key: tuple[str, str, str], body: dict) -> None:
        self._explain_cache[key] = body
        self._explain_cache.move_to_end(key)
        while len(self._explain_cache) > EXPLAIN_CACHE_SIZE:
            self._explain_cache.popitem(last=False)

    def _confirm_sig(self, expires: int, question: str, release: str) -> str:
        msg = f"{expires}\n{release}\n{question.strip()}".encode()
        return hmac.new(self._confirm_key, msg, hashlib.sha256).hexdigest()

    def confirm_token(self, question: str, release: str) -> str:
        """A token that confirms this question at this release, for ``CONFIRM_TTL_S`` seconds."""
        expires = int(time.time()) + CONFIRM_TTL_S
        return f"{expires}.{self._confirm_sig(expires, question, release)}"

    def confirmed(self, token: str, question: str, release: str) -> bool:
        """True when ``token`` is ``confirm_token``'s for this question and release, and hasn't expired."""
        expires, _, sig = token.partition(".")
        if not expires.isdigit() or int(expires) < time.time():
            return False
        return hmac.compare_digest(sig, self._confirm_sig(int(expires), question, release))

    def usage(self, trace_id: str) -> dict:
        store = getattr(self.gateway, "store", None)
        return store.usage_by_trace(trace_id) if store else {}
