"""Recorded LLM responses for the agent tests (issue P3): real replies, replayed without a provider.

``RecordedLLM(name)`` answers each agent call with the next reply recorded for that graph node in
``recordings/<name>.json``, validated with the call's schema as the gateway validates a live reply.

To record again (free Groq models, about 5 calls per test):

    LOANSIGHT_RECORD_LLM=1 GROQ_API_KEY=... make test-api

The calls then go through the real LiteLLM gateway (``llm_config.yaml``) and the replies are written
back to the files. The recordings use the test serving file only: made-up loans, no Fannie Mae data.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

from loansight_ai.config import Settings as AISettings
from loansight_ai.llm.gateway import LLMGateway

RECORDINGS = Path(__file__).parent / "recordings"
RECORDING = bool(os.environ.get("LOANSIGHT_RECORD_LLM"))
# Read at import, before the test fixtures replace GROQ_API_KEY with a fake one.
_GROQ_KEY = os.environ.get("GROQ_API_KEY")


def wait_for_the_token_limit() -> None:
    """Between two questions of one test, while recording: the Portfolio Analyst's SQL prompt is about
    4,700 tokens and Groq's free tier allows 8,000 a minute, so the second must wait for the minute."""
    if RECORDING:
        time.sleep(61)


class RecordedLLM:
    def __init__(self, name: str) -> None:
        self.path = RECORDINGS / f"{name}.json"
        self.replies: dict[str, list[dict]] = {} if RECORDING else json.loads(self.path.read_text())
        self._gateway: LLMGateway | None = None

    def gateway(self) -> LLMGateway:
        if self._gateway is None:
            folder = Path(tempfile.mkdtemp(prefix="llm-record-"))
            self._gateway = LLMGateway(
                AISettings(var_dir=folder, llm_cache_enabled=False, groq_api_key=_GROQ_KEY)
            )
        return self._gateway

    async def complete_json(self, alias, system, user, schema, *, node, **kwargs):
        if RECORDING:
            out = await self.gateway().complete_json(alias, system, user, schema, node=node, **kwargs)
            self.replies.setdefault(node, []).append(out.model_dump(mode="json"))
            RECORDINGS.mkdir(exist_ok=True)
            self.path.write_text(json.dumps(self.replies, indent=2) + "\n")
            return out
        queue = self.replies.get(node)
        assert queue, f"{self.path.name} has no recorded reply left for {node}: record again"
        return schema.model_validate(queue.pop(0))
