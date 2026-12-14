"""Read-only query engine over the serving file (SQL safety layer 2).

* The serving file comes from ``serving/current.json``, read with ``ServingPointer`` from ``common/``.
  ``path`` is relative to the folder that holds ``serving/``, as ``check_serving`` resolves it. Before
  a file is used, its size and SHA-256 must match the pointer and every serving table must be present.
* ``data_version`` is the file's SHA-256: it changes exactly when the data does, so it scopes caches.
* Connection: ``read_only=True``; extension autoload/autoinstall off; memory and thread caps. Gold
  tables, when a gold root is configured, are temporary views over its Parquet files, created on each
  query's cursor (a temporary view belongs to one connection). External access is turned off (only
  the gold root stays readable) and the configuration is locked (no SET).
* A query that reads a gold table (the full tables in S3, seconds rather than milliseconds; proposal 5.5)
  runs only when ``confirmed``: otherwise ``run_sql`` returns ``needs_confirmation`` with DuckDB's
  ``EXPLAIN`` estimate of the rows it reads, and the analyst decides (proposal 5.6, human approval).
* Each query runs on its own cursor with a watchdog that calls ``interrupt()`` at the timeout.
  Results are fetched with ``fetchmany(max_rows + 1)`` to detect truncation.
* Hot reload: ``maybe_reload()`` re-reads ``current.json`` when it changes; on a new ``sha256`` it
  opens the new file and swaps atomically. Cursors already running on the old connection finish,
  unless the new file has the same path (a release exported again): then the old one closes first.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from loansight_ai.guardrails.sql_validator import SQLValidationError, validate_sql
from loansight_ai.mcp_server.catalog import GOLD_FOR_AGENTS, agent_tables
from loansight_ai.schemas import SQLResult
from loansight_common.schemas import GOLD_TABLES, SERVING_TABLES, ServingPointer, Table

log = logging.getLogger(__name__)


class ServingFileError(RuntimeError):
    """The pointer or the serving file it names can't be used."""


def _jsonable(v: Any) -> Any:
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, float) and math.isnan(v):
        return None
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    return v


def _sql_str(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


@dataclass
class Snapshot:
    pointer: ServingPointer
    path: Path
    tables: dict[str, Table]  # what the agents can query: serving tables + gold views found
    gold: frozenset[str]
    gold_views: tuple[str, ...]  # CREATE TEMP VIEW statements, run on every cursor
    row_counts: dict[str, int | None]
    con: duckdb.DuckDBPyConnection
    allowed: frozenset[str] = field(init=False)

    def __post_init__(self) -> None:
        self.allowed = frozenset(self.tables)

    @property
    def data_version(self) -> str:
        return self.pointer.sha256

    @property
    def model_version(self) -> str:
        return self.pointer.model_version


class QueryEngine:
    def __init__(
        self,
        pointer_file: Path,
        gold_root: Path | None = None,
        memory_limit: str = "256MB",
        threads: int = 2,
        timeout_s: float = 10.0,
        max_rows: int = 200,
    ):
        self.pointer_file = Path(pointer_file)
        self.gold_root = Path(gold_root).resolve() if gold_root else None
        self.memory_limit = memory_limit
        self.threads = threads
        self.timeout_s = timeout_s
        self.max_rows = max_rows
        self._lock = threading.Lock()
        self._snap: Snapshot | None = None
        self._pointer_mtime = 0.0
        self.maybe_reload(force=True)

    # ------------------------------------------------------------------ lifecycle
    def _read_pointer(self) -> ServingPointer:
        try:
            return ServingPointer.model_validate_json(self.pointer_file.read_text())
        except FileNotFoundError as e:
            raise ServingFileError(
                f"{self.pointer_file} missing: set LOANSIGHT_SERVING_POINTER, or run `make fixture-pull`"
            ) from e
        except ValueError as e:
            raise ServingFileError(f"{self.pointer_file}: {e}") from e

    def _gold_views(self) -> dict[str, str]:
        """``CREATE TEMP VIEW`` per gold table that has Parquet files under the gold root."""
        if self.gold_root is None:
            return {}
        views = {}
        for name in GOLD_FOR_AGENTS:
            folder = self.gold_root / name
            if not any(folder.glob("**/*.parquet")):
                continue
            cols = ", ".join(_quote(c) for c in GOLD_TABLES[name].names)
            files = _sql_str(f"{folder}/**/*.parquet")
            views[name] = (
                f"CREATE OR REPLACE TEMP VIEW {_quote(name)} AS SELECT {cols} "  # noqa: S608 - names from common/
                f"FROM read_parquet({files}, hive_partitioning = false, union_by_name = true)"
            )
        return views

    def _resolve(self, pointer: ServingPointer) -> Path:
        return (self.pointer_file.parent.parent / pointer.path).resolve()

    def _open(self, pointer: ServingPointer) -> Snapshot:
        path = self._resolve(pointer)
        if not path.is_file():
            raise ServingFileError(f"{path}: serving file missing")
        if path.stat().st_size != pointer.size_bytes:
            raise ServingFileError(f"{path.name}: size does not match current.json")
        if sha256_file(path) != pointer.sha256:
            raise ServingFileError(f"{path.name}: SHA-256 does not match current.json")
        con = duckdb.connect(
            str(path),
            read_only=True,
            config={
                "autoload_known_extensions": False,
                "autoinstall_known_extensions": False,
                "memory_limit": self.memory_limit,
                "threads": self.threads,
            },
        )
        try:
            present: dict[str, set[str]] = {}
            for t, c in con.execute(
                "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'main'"
            ).fetchall():
                present.setdefault(t, set()).add(c)
            missing = [
                f"{name}.{col}"
                for name, table in SERVING_TABLES.items()
                for col in table.names
                if col not in present.get(name, set())
            ]
            if missing:
                raise ServingFileError(f"{path.name} lacks serving columns: {missing[:5]}")
            views = self._gold_views()
            setting = "SELECT current_setting(?)"
            if con.execute(setting, ["lock_configuration"]).fetchone()[0]:
                # Another engine in this process opened the same file: DuckDB shares one instance per
                # path, already locked by that engine. Use it only if external access is off.
                if con.execute(setting, ["enable_external_access"]).fetchone()[0]:
                    raise ServingFileError(f"{path.name} is already open with external access on")
            else:
                if views:
                    con.execute("SET allowed_directories = ?", [[f"{self.gold_root}/"]])
                con.execute("SET enable_external_access = false")
                con.execute("SET lock_configuration = true")
            counts: dict[str, int | None] = {
                name: con.execute(f"SELECT count(*) FROM {_quote(name)}").fetchone()[0]  # noqa: S608
                for name in SERVING_TABLES
            }
        except Exception:
            con.close()
            raise
        gold = frozenset(views)
        counts |= dict.fromkeys(gold)  # gold row counts would mean scanning every partition
        return Snapshot(pointer, path, agent_tables(gold), gold, tuple(views.values()), counts, con)

    def maybe_reload(self, force: bool = False) -> bool:
        try:
            mtime = self.pointer_file.stat().st_mtime
        except FileNotFoundError:
            if self._snap is not None and not force:
                return False  # keep serving the open file
            raise ServingFileError(
                f"{self.pointer_file} missing: set LOANSIGHT_SERVING_POINTER, or run `make fixture-pull`"
            ) from None
        if not force and mtime == self._pointer_mtime:
            return False
        pointer = self._read_pointer()
        if not force and self._snap and pointer.sha256 == self._snap.data_version:
            self._pointer_mtime = mtime
            return False
        same_path = self._snap is not None and self._snap.path == self._resolve(pointer)
        if same_path:  # DuckDB keeps one instance per open path: close the old one first
            with self._lock:
                self._snap.con.close()
        new = self._open(pointer)
        with self._lock:
            old, self._snap, self._pointer_mtime = self._snap, new, mtime
        log.info("serving file %s loaded (release %s)", new.path.name, pointer.live_release)
        if old is not None and not same_path:
            # Close later so in-flight cursors on the old connection can finish.
            threading.Timer(max(30.0, 3 * self.timeout_s), old.con.close).start()
        return True

    @property
    def snapshot(self) -> Snapshot:
        if self._snap is None:
            raise ServingFileError("no serving file open")
        return self._snap

    # ------------------------------------------------------------------ queries
    def _execute(self, sql: str, params: list | None, max_rows: int) -> tuple[list[str], list[list], bool]:
        snap = self.snapshot
        cur = snap.con.cursor()
        for view in snap.gold_views:
            cur.execute(view)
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

    def estimate_rows(self, sql: str) -> int | None:
        """DuckDB's ``EXPLAIN`` estimate: the most rows any step of the plan reads or produces."""
        _, rows, _ = self._execute(f"EXPLAIN (FORMAT JSON) {sql}", None, 10)
        found: list[int] = []

        def walk(node: dict) -> None:
            value = str(node.get("extra_info", {}).get("Estimated Cardinality", ""))
            if m := re.search(r"\d+", value):
                found.append(int(m.group()))
            for child in node.get("children", []):
                walk(child)

        for root in json.loads(rows[0][-1]):
            walk(root)
        return max(found, default=None)

    def run_sql(self, sql: str, confirmed: bool = False) -> SQLResult:
        """Validate then execute LLM-generated SQL. Never raises; errors come back in the result.

        A query on a gold table needs ``confirmed``; without it the result is ``needs_confirmation``."""
        self.maybe_reload()
        snap = self.snapshot
        t0 = time.perf_counter()
        try:
            v = validate_sql(sql, snap.allowed, self.max_rows)
        except SQLValidationError as e:
            return SQLResult(ok=False, error_code=e.code, error=e.message, data_version=snap.data_version)
        gold = sorted(v.tables & snap.gold)
        if gold and not confirmed:
            try:
                estimated = self.estimate_rows(v.sql)
            except duckdb.Error:
                estimated = None
            return SQLResult(
                ok=False,
                sql_executed=v.sql,
                error_code="needs_confirmation",
                error=f"reads the full tables in S3 ({', '.join(gold)}); it runs once confirmed",
                estimated_rows=estimated,
                data_version=snap.data_version,
            )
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
