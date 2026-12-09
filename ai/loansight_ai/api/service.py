"""AI service container: wires settings, LLM gateway, MCP data client, agents and the scoring model."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from loansight_ai.agents.data_client import DataClient, MCPDataClient
from loansight_ai.agents.graph import LoanSightAgents
from loansight_ai.config import Settings
from loansight_ai.llm.gateway import LLMClient, LLMGateway
from loansight_ai.models.model import LoanDefaultModel

log = logging.getLogger(__name__)


class ModelHolder:
    """Serves /score in-process (no MCP hop, <1 s p95). Tracks the serving snapshot's model version so
    /score, the agents and loan_scores always agree on which model is live."""

    def __init__(self, settings: Settings):
        self.s = settings
        self._model: LoanDefaultModel | None = None
        self._mtime = 0.0

    def _pointer(self) -> Path:
        return self.s.serving_dir / "current.json"

    def get(self) -> LoanDefaultModel:
        p = self._pointer()
        mtime = p.stat().st_mtime
        if self._model is None or mtime != self._mtime:
            mv = json.loads(p.read_text())["model_version"]
            if self._model is None or self._model.model_version != mv:
                self._model = LoanDefaultModel.load(self.s.models_dir / mv)
                log.info("scoring model %s loaded", mv)
            self._mtime = mtime
        return self._model

    def pointer(self) -> dict:
        return json.loads(self._pointer().read_text())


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
        self.models = ModelHolder(settings)
        self.agent_slots = asyncio.Semaphore(settings.max_concurrent_agent_requests)

    async def start(self) -> None:
        self.models.get()  # fail fast if no snapshot/model
        if isinstance(self.data, MCPDataClient):
            await self.data.start()

    async def close(self) -> None:
        if isinstance(self.data, MCPDataClient):
            await self.data.close()

    def usage(self, trace_id: str) -> dict:
        store = getattr(self.gateway, "store", None)
        return store.usage_by_trace(trace_id) if store else {}
