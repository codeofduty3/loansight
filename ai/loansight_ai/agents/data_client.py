"""How agents obtain data: every read is an MCP tool call to ``loansight-data``.

``MCPDataClient`` starts the MCP server as a stdio subprocess and keeps one session open for the
life of the API process; if the subprocess dies it is restarted once per failing call. The session
lives in a task of its own, which opens and closes it: the MCP client's streams must be closed by
the task that opened them, and a session can start in any request (the API starts it on the first).
``LocalDataClient`` calls the same ``DataService`` in-process (unit tests, notebooks).
Both return the tool's structured result dict unchanged.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import sys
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
        self._task: asyncio.Task | None = None
        self._stop: asyncio.Event | None = None
        self._session: ClientSession | None = None
        self._lock = asyncio.Lock()
        self.tools: list[str] = []

    async def start(self) -> None:
        async with self._lock:
            await self._start_locked()

    async def _start_locked(self) -> None:
        await self._close_locked()
        ready: asyncio.Future = asyncio.get_running_loop().create_future()
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(self._run(ready, self._stop))
        await ready  # raises if the server could not start

    async def _run(self, ready: asyncio.Future, stop: asyncio.Event) -> None:
        """Open the session, serve calls until ``stop`` is set, close it: all in this one task."""
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "loansight_ai.mcp_server"], env=self.env
        )
        try:
            async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                self.tools = [t.name for t in (await session.list_tools()).tools]
                self._session = session
                log.info("MCP session started; tools=%s", self.tools)
                ready.set_result(None)
                await stop.wait()
        except Exception as e:
            if not ready.done():
                ready.set_exception(e)
            else:
                log.warning("MCP session ended: %s", e)
        finally:
            self._session = None

    async def _close_locked(self) -> None:
        if self._task is not None:
            self._stop.set()
            with contextlib.suppress(Exception):
                await self._task
        self._task = self._stop = self._session = None

    async def close(self) -> None:
        async with self._lock:
            await self._close_locked()

    async def _session_or_start(self) -> ClientSession:
        """The open session; the first request to find none starts it, the others wait for it."""
        async with self._lock:
            if self._session is None:
                await self._start_locked()
            return self._session

    async def call(self, tool: str, **args: Any) -> dict[str, Any]:
        args = {k: v for k, v in args.items() if v is not None}
        for attempt in (1, 2):
            session = None
            try:
                session = await self._session_or_start()
                res = await asyncio.wait_for(session.call_tool(tool, args), self.call_timeout_s)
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
                    if self._session is session:  # another request may have restarted it already
                        await self._close_locked()
                if attempt == 2:
                    return {"ok": False, "error_code": "mcp_unavailable", "error": str(e)[:300]}
        return {"ok": False, "error_code": "mcp_unavailable", "error": "unreachable"}
