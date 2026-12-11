"""AI service container: wires settings, LLM gateway, MCP data client and agents."""

from __future__ import annotations

import asyncio
import logging

from loansight_ai.agents.data_client import DataClient, MCPDataClient
from loansight_ai.agents.graph import LoanSightAgents
from loansight_ai.config import Settings
from loansight_ai.llm.gateway import LLMClient, LLMGateway
from loansight_common.schemas import ServingPointer

log = logging.getLogger(__name__)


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


class AIService:
    def __init__(self, settings: Settings, llm: LLMClient | None = None, data: DataClient | None = None):
        self.s = settings
        self.gateway = llm if llm is not None else LLMGateway(settings)
        self.data = data if data is not None else MCPDataClient(env=mcp_env(settings))
        self.agents = LoanSightAgents(settings, self.gateway, self.data)
        self.agent_slots = asyncio.Semaphore(settings.max_concurrent_agent_requests)

    async def start(self) -> None:
        self.snapshot_pointer()  # fail fast if there is no serving snapshot
        if isinstance(self.data, MCPDataClient):
            await self.data.start()

    async def close(self) -> None:
        if isinstance(self.data, MCPDataClient):
            await self.data.close()

    def snapshot_pointer(self) -> ServingPointer:
        """``serving/current.json``: the live release, the serving file's SHA-256 and the model in use."""
        return ServingPointer.model_validate_json(self.s.serving_pointer.read_text())

    def usage(self, trace_id: str) -> dict:
        store = getattr(self.gateway, "store", None)
        return store.usage_by_trace(trace_id) if store else {}
