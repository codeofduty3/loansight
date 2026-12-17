"""Data-access service behind the MCP tools. Plain Python so it is unit-testable without MCP.

Every agent data access goes through one of these methods, and every call is audited
(JSON line to stderr + ``logs/tool_calls.jsonl``) with the caller's trace_id.
Table and column names come from ``loansight_common.schemas``; scores, flags and drivers come from the
pipeline's serving file, and nothing is recomputed here.
"""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from loansight_ai.config import Settings
from loansight_ai.mcp_server.catalog import NOTES, describe_columns
from loansight_ai.mcp_server.comparison import (
    TYPICAL_ROWS_SQL,
    odds_change_pct,
    odds_multiplier,
    position,
    typical_from_rows,
)
from loansight_ai.mcp_server.engine import QueryEngine
from loansight_ai.mcp_server.labels import driver_label
from loansight_ai.rag.index import Embedder, FastEmbedder, GuidanceIndex
from loansight_common.releases import parse_release
from loansight_common.schemas import (
    CODE_LABELS,
    LISTED_LOANS,
    LOAN_HISTORY,
    LOAN_INDEX,
    WATCHLIST,
    ColType,
)

log = logging.getLogger(__name__)
HISTORY_MONTHS = 36  # the loan page's payment chart: the 36 months up to the release
CODE_COLUMNS = tuple(c.name for c in LISTED_LOANS.columns if c.type is ColType.CODE)
WATCHLIST_FIELDS = (
    "rank",
    "tier",
    "rank_in_tier",
    "order_source",
    "reason",
    "previous_tier",
    "previous_rank",
    "change_since_previous",
)
HISTORY_FIELDS = tuple(c for c in LOAN_HISTORY.names if c != "loan_id")


def stored_drivers(
    loan: dict[str, Any],
    top_drivers: list[dict] | None,
    code_text: dict[str, str],
    typical: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """The loan's stored top drivers, each with the loan's value, a plain-words label, its contribution
    (log-odds), its direction, and, for a numeric feature, the typical value of the list at the release
    (``typical``: {feature: {median, p25, p75, n}}), the loan's position against it and the odds
    multiplier of its contribution. ``typical`` is None for a feature the list has no typical value for."""
    out = []
    for d in top_drivers or []:
        feature, contribution = d["feature"], d["contribution"]
        value = loan.get(feature)
        # A value the loan doesn't have, or a contribution of zero, says nothing about its risk
        if value is None or contribution == 0:
            continue
        # months_delinquent_now only matters at 60 days late; elsewhere its term is a tiny constant
        if feature == "months_delinquent_now" and abs(contribution) < 0.01:
            continue
        # Fixed by the tier, so the same for every loan in it: it says nothing about this loan. The tier is
        # stated on its own in the explanation. In tiers 1 and 2 the last late payment is always this month.
        if feature == "tier" or (feature == "months_since_last_late" and loan.get("tier") in (1, 2)):
            continue
        stats = (typical or {}).get(feature)
        out.append(
            {
                "feature": feature,
                "label": driver_label(feature, value, code_text.get(feature)),
                "value": value,
                "contribution": contribution,
                "direction": "increases_risk" if contribution > 0 else "decreases_risk",
                "typical": stats if value is not None else None,
                "position": position(value, stats),
                "odds_multiplier": odds_multiplier(contribution),
                "odds_change_pct": odds_change_pct(contribution),
            }
        )
    return out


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
            settings.serving_pointer,
            settings.gold_root,
            settings.duckdb_memory_limit,
            settings.duckdb_threads,
            settings.sql_timeout_s,
            settings.sql_max_rows,
        )
        self.audit = Auditor(settings.logs_dir)
        self._embedder = embedder
        self._index: GuidanceIndex | None = None
        self._index_error: str | None = None
        self._index_failed_at = 0.0
        self._lock = threading.Lock()
        self._codes: tuple[str, dict[str, dict[str, str]]] | None = None  # (data_version, labels)
        self._typical: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}  # (data_version, release)

    # ------------------------------------------------------------------ dependencies
    def index(self) -> GuidanceIndex | None:
        """The guidance index ``rag_dir/current.json`` names. A new ``corpus_version`` there (the API
        downloads a new one from S3) is loaded on the next search; until it loads, the open index stays.
        A failed load is tried again after 60 seconds."""
        with self._lock:
            pointer = self.s.rag_dir / "current.json"
            if self._index is not None:
                try:
                    live = json.loads(pointer.read_text())["corpus_version"]
                except (OSError, ValueError, KeyError):
                    live = self._index.corpus_version  # pointer unreadable: keep the open index
                if live == self._index.corpus_version:
                    return self._index
            if time.monotonic() - self._index_failed_at <= 60:
                return self._index
            try:
                if not pointer.exists():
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

    def code_labels(self) -> dict[str, dict[str, str]]:
        """``code_labels`` as {field: {code: label}}, read once per serving file."""
        self.engine.maybe_reload()
        version = self.engine.snapshot.data_version
        if self._codes is None or self._codes[0] != version:
            rows = self.engine.query_internal(f"SELECT field, code, label FROM {CODE_LABELS.name}")  # noqa: S608
            labels: dict[str, dict[str, str]] = {}
            for r in rows:
                labels.setdefault(r["field"], {})[r["code"]] = r["label"]
            self._codes = (version, labels)
        return self._codes[1]

    def typical_values(self, month: date) -> dict[str, dict[str, Any]]:
        """The typical value of each numeric feature of the list at one release, from the serving file's
        ``typical_values`` table, read once per serving file and release. A file without the table, or a
        failed read, gives {} (the explanation then leaves the typical range out) and is not cached, so
        the next explanation tries again."""
        self.engine.maybe_reload()
        key = (self.engine.snapshot.data_version, month.isoformat())
        if key in self._typical:
            return self._typical[key]
        try:
            rows = self.engine.query_internal(TYPICAL_ROWS_SQL, [month])
        except Exception:
            log.warning(
                "typical values unavailable at %s; the explanation leaves the typical range out",
                month,
                exc_info=True,
            )
            return {}
        self._typical[key] = typical_from_rows(rows)
        return self._typical[key]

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

    def _release_info(self) -> dict[str, Any]:
        p = self.engine.snapshot.pointer
        return {
            "data_version": p.sha256,
            "model_version": p.model_version,
            "live_release": p.live_release,
            "served_releases": list(p.served_releases),
        }

    def _table_record(self, name: str) -> dict[str, Any]:
        snap = self.engine.snapshot
        t = snap.tables[name]
        return {
            "table": name,
            "source": "gold" if name in snap.gold else "serving",
            "grain": t.grain,
            "description": t.description,
            "row_count": snap.row_counts.get(name),
            "note": NOTES.get(name),
        }

    # ------------------------------------------------------------------ tools
    def list_tables(self, trace_id: str | None = None) -> dict[str, Any]:
        def fn():
            self.engine.maybe_reload()
            tables = [self._table_record(n) for n in self.engine.snapshot.tables]
            return {"ok": True, **self._release_info(), "tables": tables}

        return self._call("list_tables", trace_id, {}, fn)

    def describe_table(self, table: str, trace_id: str | None = None) -> dict[str, Any]:
        def fn():
            self.engine.maybe_reload()
            name = table.strip().lower()
            tables = self.engine.snapshot.tables
            if name not in tables:
                return {
                    "ok": False,
                    "error_code": "unknown_table",
                    "error": f"no table {table!r}; tables: {', '.join(tables)}",
                }
            cols = describe_columns(tables[name], self.code_labels())
            return {"ok": True, **self._table_record(name), "columns": cols}

        return self._call("describe_table", trace_id, {"table": table}, fn)

    def schema_overview(self) -> dict[str, Any]:
        """Every table and column in one call; builds the Portfolio Analyst's schema prompt."""
        self.engine.maybe_reload()
        codes = self.code_labels()
        tables = [
            {**self._table_record(name), "columns": describe_columns(t, codes)}
            for name, t in self.engine.snapshot.tables.items()
        ]
        return {"ok": True, **self._release_info(), "tables": tables}

    def run_sql(self, sql: str, trace_id: str | None = None, confirmed: bool = False) -> dict[str, Any]:
        return self._call(
            "run_sql",
            trace_id,
            {"sql": sql[:2000], "confirmed": confirmed},
            lambda: self.engine.run_sql(sql, confirmed).model_dump(),
        )

    def get_loan(
        self, loan_id: str, release: str | None = None, trace_id: str | None = None
    ) -> dict[str, Any]:
        """A loan on the payment-trouble list at one release: its snapshot, flags and tier, its stored
        probability and drivers (when a model scored the release), its place on the list and in its tier,
        its outcome so far and its 36-month payment history. Fixed queries; no LLM SQL."""

        def fn():
            self.engine.maybe_reload()
            info = self._release_info()
            rel = release or info["live_release"]
            if rel not in info["served_releases"]:
                return {
                    "ok": False,
                    "error_code": "release_not_served",
                    "error": f"release {rel!r} is not served; served: {', '.join(info['served_releases'])}",
                }
            lid, month = loan_id.strip(), parse_release(rel)
            rows = self.engine.query_internal(
                f"SELECT * FROM {LISTED_LOANS.name} WHERE loan_id = ? AND release_month = ?",  # noqa: S608
                [lid, month],
            )
            if not rows:
                return self._not_listed(lid, rel)
            loan = rows[0]
            top = loan.pop("top_drivers", None)
            listing = self.engine.query_internal(
                f"SELECT {', '.join(WATCHLIST_FIELDS)} FROM {WATCHLIST.name} "  # noqa: S608
                "WHERE loan_id = ? AND release_month = ?",
                [lid, month],
            )
            history = self.engine.query_internal(
                f"SELECT {', '.join(HISTORY_FIELDS)} FROM {LOAN_HISTORY.name} "  # noqa: S608
                f"WHERE loan_id = ? AND month > ? - INTERVAL {HISTORY_MONTHS} MONTH AND month <= ? "
                "ORDER BY month",
                [lid, month, month],
            )
            codes = self.code_labels()
            code_text = {c: codes.get(c, {}).get(loan[c]) for c in CODE_COLUMNS if loan.get(c) is not None}
            code_text = {k: v for k, v in code_text.items() if v}
            return {
                "ok": True,
                **info,
                "release": rel,
                "loan": loan,
                "listing": listing[0] if listing else None,
                "drivers": stored_drivers(loan, top, code_text, self.typical_values(month)),
                "code_text": code_text,
                "history": history,
            }

        return self._call("get_loan", trace_id, {"loan_id": loan_id, "release": release}, fn)

    def _not_listed(self, loan_id: str, release: str) -> dict[str, Any]:
        idx = self.engine.query_internal(
            f"SELECT * FROM {LOAN_INDEX.name} WHERE loan_id = ?",  # noqa: S608
            [loan_id],
        )
        if not idx:
            return {
                "ok": False,
                "error_code": "not_found",
                "error": f"no loan {loan_id!r} in LoanSight's data",
            }
        return {
            "ok": False,
            "error_code": "not_listed",
            "error": f"loan {loan_id} is not on the payment-trouble list at release {release}",
            "loan_index": idx[0],
        }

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
