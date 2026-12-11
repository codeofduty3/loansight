"""The tables the agents can read, with their columns, all taken from ``loansight_common.schemas``.

Proposal 5.5, "What data the agents can see": every table in the serving file, plus three full gold
tables (``loan_snapshots``, ``loan_outcomes``, ``loan_scores``) for questions that need every active
loan. The gold tables are visible only when a gold root is configured (``LOANSIGHT_GOLD_ROOT``).
``hmda_context`` is never visible, and review decisions live in SQLite on the API instance, outside
the serving file, so no tool can read them.
"""

from __future__ import annotations

from typing import Any

from loansight_common.schemas import GOLD_TABLES, SERVING_TABLES, WATCHLIST, ColType, Table

GOLD_FOR_AGENTS: tuple[str, ...] = ("loan_snapshots", "loan_outcomes", "loan_scores")

REVIEW_QUEUE_NOTE = (
    "The review queue and analysts' review decisions are not in this data: the API builds the queue "
    "from the reviews it keeps in SQLite, which no tool can read."
)
NOTES: dict[str, str] = {WATCHLIST.name: REVIEW_QUEUE_NOTE}


def agent_tables(gold: frozenset[str] = frozenset()) -> dict[str, Table]:
    """Serving tables, then the gold tables in ``gold`` (those found under the gold root)."""
    unknown = gold - set(GOLD_FOR_AGENTS)
    if unknown:
        raise ValueError(f"gold tables the agents may not read: {sorted(unknown)}")
    return {**SERVING_TABLES, **{name: GOLD_TABLES[name] for name in GOLD_FOR_AGENTS if name in gold}}


def describe_columns(table: Table, codes: dict[str, dict[str, str]] | None = None) -> list[dict[str, Any]]:
    """One record per column: name, DuckDB type, meaning, whether it can be null, allowed values.

    ``codes`` maps a ``code`` column to its ``code_labels`` (code -> text), shown as its values.
    """
    out = []
    for c in table.columns:
        values: list[Any] | None = list(c.values) if c.values is not None else None
        if c.type is ColType.CODE and codes and codes.get(c.name):
            values = [f"{code} = {label}" for code, label in sorted(codes[c.name].items())]
        out.append(
            {
                "column": c.name,
                "type": c.type.duckdb,
                "meaning": c.description,
                "nullable": c.nullable,
                "values": values,
            }
        )
    return out
