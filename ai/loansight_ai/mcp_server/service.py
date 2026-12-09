"""Data-access service behind the MCP tools. Plain Python so it is unit-testable without MCP.

Every agent data access goes through one of these methods, and every call is audited
(JSON line to stderr + ``logs/tool_calls.jsonl``) with the caller's trace_id.
"""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from loansight_ai.config import Settings
from loansight_ai.mcp_server.engine import QueryEngine
from loansight_ai.models.model import LoanDefaultModel
from loansight_ai.models.scoring import ProfileError, score_profile
from loansight_ai.rag.index import Embedder, FastEmbedder, GuidanceIndex
from loansight_ai.schemas import LoanProfile

log = logging.getLogger(__name__)


class Auditor:
    def __init__(self, logs_dir: Path):
        logs_dir.mkdir(parents=True, exist_ok=True)
        self.path = logs_dir / "tool_calls.jsonl"
        self._lock = threading.Lock()

    def write(self, record: dict[str, Any]) -> None:
        line = json.dumps(record, default=str)
        print(line, file=sys.stderr, flush=True)  # stdout is the MCP stdio channel: never print there
        with self._lock, open(self.path, "a") as f:
            f.write(line + "\n")


class DataService:
    def __init__(self, settings: Settings, embedder: Embedder | None = None):
        self.s = settings
        self.engine = QueryEngine(
            settings.serving_dir,
            settings.duckdb_memory_limit,
            settings.duckdb_threads,
            settings.sql_timeout_s,
            settings.sql_max_rows,
        )
        self.audit = Auditor(settings.logs_dir)
        self._model: LoanDefaultModel | None = None
        self._embedder = embedder
        self._index: GuidanceIndex | None = None
        self._index_error: str | None = None
        self._index_failed_at = 0.0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ dependencies
    @property
    def model(self) -> LoanDefaultModel:
        """The model that produced the snapshot's scores (kept in lockstep with the data)."""
        self.engine.maybe_reload()
        mv = self.engine.snapshot.model_version
        if self._model is None or self._model.model_version != mv:
            self._model = LoanDefaultModel.load(self.s.models_dir / mv)
        return self._model

    def index(self) -> GuidanceIndex | None:
        with self._lock:
            retry_due = time.monotonic() - self._index_failed_at > 60
            if self._index is None and retry_due:
                try:
                    if not (self.s.rag_dir / "current.json").exists():
                        raise FileNotFoundError("guidance index not built (run loansight_ai.rag.ingest)")
                    embedder = self._embedder or FastEmbedder(self.s.embedding_model, self.s.hf_cache_dir)
                    self._embedder = embedder
                    self._index = GuidanceIndex.load(self.s.rag_dir, embedder)
                    self._index_error = None
                except Exception as e:  # index missing or embedder failed: degrade, don't crash
                    self._index_failed_at = time.monotonic()
                    self._index_error = f"{type(e).__name__}: {e}"
                    log.warning("guidance index unavailable: %s", self._index_error)
            return self._index

    # ------------------------------------------------------------------ audit wrapper
    def _call(self, tool: str, trace_id: str | None, args: dict[str, Any], fn) -> dict[str, Any]:
        t0 = time.perf_counter()
        try:
            result = fn()
        except Exception as e:  # tool code must never take the server down
            log.exception("tool %s failed", tool)
            result = {"ok": False, "error_code": "internal_error", "error": f"{type(e).__name__}: {e}"}
        record = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "tool": tool,
            "trace_id": trace_id,
            "args": args,
            "ok": result.get("ok", True),
            "error_code": result.get("error_code"),
            "latency_ms": round(1000 * (time.perf_counter() - t0), 1),
            "data_version": self.engine.snapshot.data_version,
        }
        if tool == "run_sql":
            record |= {"sql_executed": result.get("sql_executed"), "row_count": result.get("row_count")}
        self.audit.write(record)
        return result

    # ------------------------------------------------------------------ tools
    def list_tables(self, trace_id: str | None = None) -> dict[str, Any]:
        def fn():
            rows = self.engine.query_internal("SELECT * FROM table_catalog ORDER BY table_name")
            return {"ok": True, "tables": rows, "data_version": self.engine.snapshot.data_version}

        return self._call("list_tables", trace_id, {}, fn)

    def describe_table(self, table: str, trace_id: str | None = None) -> dict[str, Any]:
        def fn():
            rows = self.engine.query_internal(
                "SELECT column_name, data_type, description, example_values FROM data_dictionary "
                "WHERE table_name = ? ORDER BY rowid",
                [table.lower()],
            )
            if not rows:
                return {"ok": False, "error_code": "unknown_table", "error": f"no table {table!r}"}
            return {"ok": True, "table": table.lower(), "columns": rows}

        return self._call("describe_table", trace_id, {"table": table}, fn)

    def schema_overview(self) -> dict[str, Any]:
        """All tables with columns; used once at agent startup to build the cached schema prompt."""
        tables = self.engine.query_internal("SELECT * FROM table_catalog ORDER BY table_name")
        cols = self.engine.query_internal(
            "SELECT table_name, column_name, data_type, description, example_values FROM data_dictionary "
            "ORDER BY table_name, rowid"
        )
        return {
            "data_version": self.engine.snapshot.data_version,
            "model_version": self.engine.snapshot.model_version,
            "tables": tables,
            "columns": cols,
        }

    def run_sql(self, sql: str, trace_id: str | None = None) -> dict[str, Any]:
        return self._call(
            "run_sql", trace_id, {"sql": sql[:2000]}, lambda: self.engine.run_sql(sql).model_dump()
        )

    def get_loan(self, loan_id: str, trace_id: str | None = None) -> dict[str, Any]:
        def fn():
            rows = self.engine.query_internal(
                "SELECT f.*, s.pd_calibrated, s.risk_decile, s.model_version FROM loan_features f "
                "JOIN loan_scores s USING (loan_id) WHERE f.loan_id = ?",
                [loan_id.strip()],
            )
            if not rows:
                return {
                    "ok": False,
                    "error_code": "not_found",
                    "error": f"loan {loan_id!r} not in the sample",
                }
            loan = rows[0]
            import pandas as pd

            drivers = self.model.explain(pd.DataFrame([loan]), top_k=5)[0]
            return {
                "ok": True,
                "loan": loan,
                "drivers": drivers,
                "reference_base_rate": self.model.reference_base_rate,
            }

        return self._call("get_loan", trace_id, {"loan_id": loan_id}, fn)

    def score_loan(self, profile: dict[str, Any], trace_id: str | None = None) -> dict[str, Any]:
        def fn():
            try:
                p = LoanProfile.model_validate(profile)
                return {"ok": True, **score_profile(self.model, p).model_dump()}
            except (ValidationError, ProfileError) as e:
                return {"ok": False, "error_code": "invalid_profile", "error": str(e)[:1000]}

        return self._call("score_loan", trace_id, {"profile": profile}, fn)

    def search_guidance(
        self, query: str, k: int = 4, topics: list[str] | None = None, trace_id: str | None = None
    ) -> dict[str, Any]:
        def fn():
            idx = self.index()
            if idx is None:
                return {"ok": False, "error_code": "rag_unavailable", "error": self._index_error}
            hits = idx.search(query, k=max(1, min(k, 8)), topics=topics)
            return {
                "ok": True,
                "corpus_version": idx.corpus_version,
                "chunks": [h.model_dump() for h in hits],
            }

        return self._call("search_guidance", trace_id, {"query": query, "k": k, "topics": topics}, fn)
