"""Read-only query engine over the serving snapshot (SQL safety layer 2).

* Connection: ``read_only=True``; ``enable_external_access=false`` (no files, no network);
  extension autoload/autoinstall off; ``lock_configuration=true`` (no SET); memory and thread caps.
* Each query runs on its own cursor with a watchdog that calls ``interrupt()`` at the timeout.
* Results are fetched with ``fetchmany(max_rows + 1)`` to detect truncation without materializing
  more than needed.
* Hot reload: ``maybe_reload()`` compares ``current.json`` with the open snapshot; on change it
  opens the new file and swaps atomically. Cursors already running on the old connection finish.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from loansight_ai.guardrails.sql_validator import SQLValidationError, validate_sql
from loansight_ai.schemas import SQLResult

log = logging.getLogger(__name__)
INTERNAL_TABLES = {"snapshot_meta"}


def _jsonable(v: Any) -> Any:
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


@dataclass
class Snapshot:
    path: Path
    data_version: str
    model_version: str
    tables: frozenset[str]
    con: duckdb.DuckDBPyConnection


class QueryEngine:
    def __init__(
        self,
        serving_dir: Path,
        memory_limit: str = "256MB",
        threads: int = 2,
        timeout_s: float = 10.0,
        max_rows: int = 1000,
    ):
        self.serving_dir = serving_dir
        self.memory_limit = memory_limit
        self.threads = threads
        self.timeout_s = timeout_s
        self.max_rows = max_rows
        self._lock = threading.Lock()
        self._snap: Snapshot | None = None
        self._pointer_mtime = 0.0
        self.maybe_reload(force=True)

    # ------------------------------------------------------------------ lifecycle
    def _open(self, pointer: dict) -> Snapshot:
        path = self.serving_dir / pointer["path"]
        con = duckdb.connect(
            str(path),
            read_only=True,
            config={
                "enable_external_access": False,
                "autoload_known_extensions": False,
                "autoinstall_known_extensions": False,
                "memory_limit": self.memory_limit,
                "threads": self.threads,
                "lock_configuration": True,
            },
        )
        catalog = {r[0] for r in con.execute("SELECT table_name FROM table_catalog").fetchall()}
        return Snapshot(
            path,
            pointer["data_version"],
            pointer["model_version"],
            frozenset(catalog | {"data_dictionary", "table_catalog"}),
            con,
        )

    def maybe_reload(self, force: bool = False) -> bool:
        pointer_file = self.serving_dir / "current.json"
        if not pointer_file.exists():
            raise FileNotFoundError(f"{pointer_file} missing; run loansight_ai.data.build_snapshot")
        mtime = pointer_file.stat().st_mtime
        if not force and mtime == self._pointer_mtime:
            return False
        pointer = json.loads(pointer_file.read_text())
        if not force and self._snap and pointer["data_version"] == self._snap.data_version:
            self._pointer_mtime = mtime
            return False
        new = self._open(pointer)
        with self._lock:
            old, self._snap, self._pointer_mtime = self._snap, new, mtime
        log.info("serving snapshot %s loaded (%s)", new.data_version, new.path.name)
        if old is not None:
            # Close later so in-flight cursors on the old connection can finish.
            threading.Timer(max(30.0, 3 * self.timeout_s), old.con.close).start()
        return True

    @property
    def snapshot(self) -> Snapshot:
        assert self._snap is not None
        return self._snap

    # ------------------------------------------------------------------ queries
    def _execute(self, sql: str, params: list | None, max_rows: int) -> tuple[list[str], list[list], bool]:
        snap = self.snapshot
        cur = snap.con.cursor()
        timer = threading.Timer(self.timeout_s, cur.interrupt)
        timer.start()
        try:
            cur.execute(sql, params or [])
            cols = [d[0] for d in cur.description]
            rows = cur.fetchmany(max_rows + 1)
        finally:
            timer.cancel()
            cur.close()
        truncated = len(rows) > max_rows
        return cols, [[_jsonable(v) for v in r] for r in rows[:max_rows]], truncated

    def run_sql(self, sql: str) -> SQLResult:
        """Validate then execute LLM-generated SQL. Never raises; errors come back in the result."""
        self.maybe_reload()
        snap = self.snapshot
        t0 = time.perf_counter()
        try:
            v = validate_sql(sql, snap.tables - INTERNAL_TABLES, self.max_rows)
        except SQLValidationError as e:
            return SQLResult(ok=False, error_code=e.code, error=e.message, data_version=snap.data_version)
        try:
            cols, rows, truncated = self._execute(v.sql, None, self.max_rows)
        except duckdb.InterruptException:
            return SQLResult(
                ok=False,
                sql_executed=v.sql,
                error_code="timeout",
                error=f"query exceeded {self.timeout_s:.0f}s",
                data_version=snap.data_version,
            )
        except duckdb.Error as e:
            msg = str(e).split("\n")[0][:500]
            return SQLResult(
                ok=False,
                sql_executed=v.sql,
                error_code="execution_error",
                error=msg,
                data_version=snap.data_version,
            )
        return SQLResult(
            ok=True,
            sql_executed=v.sql,
            columns=cols,
            rows=rows,
            row_count=len(rows),
            truncated=truncated,
            elapsed_ms=round(1000 * (time.perf_counter() - t0), 1),
            data_version=snap.data_version,
        )

    def query_internal(self, sql: str, params: list | None = None, max_rows: int = 10_000) -> list[dict]:
        """Trusted, parameterized queries issued by tool code (never LLM text)."""
        self.maybe_reload()
        cols, rows, _ = self._execute(sql, params, max_rows)
        return [dict(zip(cols, r, strict=True)) for r in rows]
