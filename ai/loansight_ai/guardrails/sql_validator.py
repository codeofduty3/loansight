"""SQL safety gate for LLM-generated queries (layer 1 of 2).

Layer 1 (this module, sqlglot AST, DuckDB dialect) rejects anything that is not a single read-only
SELECT over the allowlisted snapshot tables, then enforces a row LIMIT.
Layer 2 (``loansight_ai.mcp_server.engine``) executes on a DuckDB connection opened read-only with
external access, extension autoload and configuration changes disabled, so even a validator bypass
cannot touch files, the network or settings.

Rules
  1. Non-empty, <= 5,000 characters, parses, exactly one statement.
  2. Root is SELECT or a set operation (UNION/INTERSECT/EXCEPT) of SELECTs; CTEs allowed.
  3. No DDL/DML/session nodes anywhere (INSERT, UPDATE, DELETE, MERGE, CREATE, DROP, ALTER, COPY,
     ATTACH, DETACH, PRAGMA, SET, INSTALL, LOAD, USE, transactions, SELECT ... INTO, commands).
  4. Every FROM/JOIN source is a plain table name (no table functions such as read_csv, query,
     duckdb_settings; no file-path strings), unqualified (no schema/catalog: blocks
     information_schema and attached databases), and in the allowlist or a CTE defined in the query.
  5. No calls to denylisted functions (file, catalog, settings and extension functions).
  6. LIMIT is added or lowered to ``max_rows``; a non-literal LIMIT is rejected.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

MAX_SQL_CHARS = 5000


def _types(*names: str) -> tuple[type, ...]:
    return tuple(getattr(exp, n) for n in names if hasattr(exp, n))


FORBIDDEN_NODES = _types(
    "Insert",
    "Update",
    "Delete",
    "Merge",
    "Create",
    "Drop",
    "Alter",
    "AlterTable",
    "Copy",
    "Attach",
    "Detach",
    "Pragma",
    "Set",
    "Install",
    "Load",
    "LoadData",
    "Use",
    "Transaction",
    "Commit",
    "Rollback",
    "Command",
    "Into",
    "Describe",
    "Summarize",
    "Export",
    "Grant",
    "Revoke",
    "TruncateTable",
    "Lock",
)
ALLOWED_ROOTS = _types("Select", "SetOperation", "Union", "Intersect", "Except")

DENY_FUNCTION_PATTERNS = re.compile(
    r"^(read_\w+|\w+_scan|glob|query|query_table|getenv|sniff_csv|load_extension|install_extension|"
    r"duckdb_\w+|pragma_\w+|current_setting|which_secret|sqlite_\w+|postgres_\w+|mysql_\w+|"
    r"iceberg_\w+|delta_\w+|http_\w+|copy_\w+|export_\w+|set_\w+)$",
    re.IGNORECASE,
)


class SQLValidationError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ValidatedSQL:
    sql: str
    tables: frozenset[str]
    limit: int
    limit_added: bool


def _function_name(node: exp.Expression) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.this)
    try:
        return node.sql_name()
    except (AttributeError, NotImplementedError, ValueError):  # pragma: no cover - defensive
        return type(node).__name__


def validate_sql(sql: str, allowed_tables: set[str] | frozenset[str], max_rows: int = 1000) -> ValidatedSQL:
    if not sql or not sql.strip():
        raise SQLValidationError("empty", "SQL is empty")
    if len(sql) > MAX_SQL_CHARS:
        raise SQLValidationError("too_long", f"SQL exceeds {MAX_SQL_CHARS} characters")

    try:
        statements = [s for s in sqlglot.parse(sql.strip().rstrip(";"), read="duckdb") if s is not None]
    except ParseError as e:
        raise SQLValidationError("parse_error", f"could not parse SQL: {str(e).splitlines()[0]}") from e
    if len(statements) != 1:
        raise SQLValidationError("multiple_statements", "exactly one SQL statement is allowed")
    root = statements[0]

    if not isinstance(root, ALLOWED_ROOTS):
        raise SQLValidationError("not_select", f"only SELECT queries are allowed (got {type(root).__name__})")

    for node in root.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise SQLValidationError("forbidden_statement", f"{type(node).__name__} is not allowed")
        if isinstance(node, exp.Func) and DENY_FUNCTION_PATTERNS.match(_function_name(node)):
            raise SQLValidationError("forbidden_function", f"function {_function_name(node)} is not allowed")

    allowed = {t.lower() for t in allowed_tables}
    cte_names = {c.alias_or_name.lower() for c in root.find_all(exp.CTE)}
    used: set[str] = set()
    for table in root.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            raise SQLValidationError("table_function", "table functions and file paths are not allowed")
        if table.args.get("db") or table.args.get("catalog"):
            raise SQLValidationError(
                "qualified_table", f"schema-qualified table {table.sql()} is not allowed"
            )
        name = table.name.lower()
        if name in cte_names:
            continue
        if name not in allowed:
            raise SQLValidationError(
                "unknown_table", f"table {table.name!r} is not available; use one of {sorted(allowed)}"
            )
        used.add(name)

    limit_added = False
    if isinstance(root, exp.Select):
        limit_node = root.args.get("limit")
        if limit_node is None:
            root = root.limit(max_rows)
            limit_added = True
        else:
            value = limit_node.expression
            if not (isinstance(value, exp.Literal) and value.is_int):
                raise SQLValidationError("bad_limit", "LIMIT must be an integer literal")
            if int(value.this) > max_rows:
                root = root.limit(max_rows)
    else:  # set operation: wrap so the cap applies to the combined result
        root = exp.select("*").from_(root.subquery("q")).limit(max_rows)
        limit_added = True

    final_limit = int(root.args["limit"].expression.this)
    return ValidatedSQL(
        sql=root.sql(dialect="duckdb"), tables=frozenset(used), limit=final_limit, limit_added=limit_added
    )
