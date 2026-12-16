"""LoanSight MCP server ("loansight-data"): the only path by which agents read data.

Transport: stdio. The AI service starts it as a subprocess at startup and keeps one session open,
so it works the same locally, in Docker and on Render.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from loansight_ai.config import get_settings
from loansight_ai.mcp_server.service import DataService

READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
)


def build_server(service: DataService) -> MCPServer:
    mcp = MCPServer(
        name="loansight-data",
        instructions=(
            "Read-only access to the LoanSight serving file (the payment-trouble list, ordered by tier, "
            "the listed loans and summary tables for every served quarterly release of Fannie Mae "
            "single-family loans) and to Fannie Mae guide excerpts. Only SELECT queries on the listed "
            "tables are accepted; results are capped at 200 rows."
        ),
    )

    @mcp.tool(annotations=READ_ONLY)
    def list_tables(trace_id: str | None = None) -> dict[str, Any]:
        """List queryable tables with descriptions and row counts."""
        return service.list_tables(trace_id)

    @mcp.tool(annotations=READ_ONLY)
    def describe_table(table: str, trace_id: str | None = None) -> dict[str, Any]:
        """Columns of one table: type, description and example values for coded columns."""
        return service.describe_table(table, trace_id)

    @mcp.tool(annotations=READ_ONLY)
    def schema_overview() -> dict[str, Any]:
        """All tables and columns in one call (used to build the analyst's schema prompt)."""
        return service.schema_overview()

    @mcp.tool(annotations=READ_ONLY)
    def run_sql(sql: str, trace_id: str | None = None, confirmed: bool = False) -> dict[str, Any]:
        """Run one read-only DuckDB SELECT. Returns columns, rows (max 200) or a structured error. A query
        on a gold table (the full tables in S3) runs only with confirmed=true; otherwise it returns
        error_code needs_confirmation and estimated_rows."""
        return service.run_sql(sql, trace_id, confirmed)

    @mcp.tool(annotations=READ_ONLY)
    def get_loan(loan_id: str, release: str | None = None, trace_id: str | None = None) -> dict[str, Any]:
        """A loan on the payment-trouble list at one release (default: the live release, YYYY-MM): its
        details, flags and tier, its stored probability and top 3 drivers when a model scored the release,
        its place in its tier, its outcome so far and 36-month history."""
        return service.get_loan(loan_id, release, trace_id)

    @mcp.tool(annotations=READ_ONLY)
    def search_guidance(
        query: str, k: int = 4, topics: list[str] | None = None, trace_id: str | None = None
    ) -> dict[str, Any]:
        """Semantic search over Fannie Mae guide excerpts. Optional topic filter
        (credit_score, dti, ltv, mortgage_insurance, cash_out, occupancy, property_type, general)."""
        return service.search_guidance(query, k, topics, trace_id)

    return mcp


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s [mcp] %(message)s"
    )
    for noisy in ("httpx", "huggingface_hub", "mcp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    build_server(DataService(get_settings())).run(transport="stdio")


if __name__ == "__main__":
    main()
