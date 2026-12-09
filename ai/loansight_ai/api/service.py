"""AI service container: wires settings, LLM gateway, MCP data client and agents."""

from __future__ import annotations

import asyncio
import json
import logging

from loansight_ai.agents.data_client import DataClient, MCPDataClient
from loansight_ai.agents.graph import LoanSightAgents
from loansight_ai.config import Settings
from loansight_ai.llm.gateway import LLMClient, LLMGateway

log = logging.getLogger(__name__)


class AIService:
    def __init__(self, settings: Settings, llm: LLMClient | None = None, data: DataClient | None = None):
        self.s = settings
        self.gateway = llm if llm is not None else LLMGateway(settings)
        self.data = (
            data
            if data is not None
            else MCPDataClient(
                env={"LOANSIGHT_VAR_DIR": str(settings.var_dir), "LOANSIGHT_RAG_DIR": str(settings.rag_dir)}
            )
        )
        self.agents = LoanSightAgents(settings, self.gateway, self.data)
        self.agent_slots = asyncio.Semaphore(settings.max_concurrent_agent_requests)

    async def start(self) -> None:
        self.snapshot_pointer()  # fail fast if there is no serving snapshot
        if isinstance(self.data, MCPDataClient):
            await self.data.start()

    async def close(self) -> None:
        if isinstance(self.data, MCPDataClient):
            await self.data.close()

    def snapshot_pointer(self) -> dict:
        """``serving/current.json``: the live data version and the model that produced its scores."""
        return json.loads((self.s.serving_dir / "current.json").read_text())

    def usage(self, trace_id: str) -> dict:
        store = getattr(self.gateway, "store", None)
        return store.usage_by_trace(trace_id) if store else {}
