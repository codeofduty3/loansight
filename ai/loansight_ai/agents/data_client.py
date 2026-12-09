"""How agents obtain data: every read is an MCP tool call to ``loansight-data``.

``MCPDataClient`` starts the MCP server as a stdio subprocess and keeps one session open for the
life of the API process; if the subprocess dies it is restarted once per failing call.
``LocalDataClient`` calls the same ``DataService`` in-process (unit tests, notebooks).
Both return the tool's structured result dict unchanged.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from contextlib import AsyncExitStack
from typing import Any, Protocol

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from loansight_ai.mcp_server.service import DataService

log = logging.getLogger(__name__)


class DataClient(Protocol):
    async def call(self, tool: str, **args: Any) -> dict[str, Any]: ...


class LocalDataClient:
    def __init__(self, service: DataService):
        self.service = service

    async def call(self, tool: str, **args: Any) -> dict[str, Any]:
        fn = getattr(self.service, tool)
        return await asyncio.to_thread(fn, **args)


class MCPDataClient:
    def __init__(self, env: dict[str, str] | None = None, call_timeout_s: float = 30.0):
        self.env = {**os.environ, **(env or {})}
        self.call_timeout_s = call_timeout_s
        self._stack: AsyncExitStack | None = None
        self._session: ClientSession | None = None
        self._lock = asyncio.Lock()
        self.tools: list[str] = []

    async def start(self) -> None:
        async with self._lock:
            await self._start_locked()

    async def _start_locked(self) -> None:
        if self._stack is not None:
            await self._stack.aclose()
        stack = AsyncExitStack()
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "loansight_ai.mcp_server"], env=self.env
        )
        read, write = await stack.enter_async_context(stdio_client(params))
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        self.tools = [t.name for t in (await session.list_tools()).tools]
        self._stack, self._session = stack, session
        log.info("MCP session started; tools=%s", self.tools)

    async def close(self) -> None:
        async with self._lock:
            if self._stack is not None:
                await self._stack.aclose()
            self._stack = self._session = None

    async def call(self, tool: str, **args: Any) -> dict[str, Any]:
        args = {k: v for k, v in args.items() if v is not None}
        for attempt in (1, 2):
            if self._session is None:
                await self.start()
            try:
                res = await asyncio.wait_for(self._session.call_tool(tool, args), self.call_timeout_s)
                if res.structured_content is not None:
                    sc = res.structured_content
                    return sc.get("result", sc) if set(sc) == {"result"} else sc
                text = res.content[0].text if res.content else ""
                return {
                    "ok": False,
                    "error_code": "tool_error" if res.is_error else "unstructured",
                    "error": text[:1000],
                }
            except TimeoutError:
                return {
                    "ok": False,
                    "error_code": "tool_timeout",
                    "error": f"{tool} exceeded {self.call_timeout_s}s",
                }
            except Exception as e:  # mcp/anyio raise many types when the subprocess dies; restart once
                log.warning("MCP call %s failed (%s); restarting session", tool, e)
                async with self._lock:
                    self._session = None
                if attempt == 2:
                    return {"ok": False, "error_code": "mcp_unavailable", "error": str(e)[:300]}
        return {"ok": False, "error_code": "mcp_unavailable", "error": "unreachable"}
