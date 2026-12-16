"""One loan's monthly payment record from silver, for a loan that isn't on the list (issue P2, proposal 5.5).

``LOANSIGHT_SILVER_ROOT`` is the folder holding ``fannie_performance/acq_quarter=YYYYQn/*.parquet``:
``s3://…/loansight/silver`` on AWS, or a local folder. A loan's rows are in its acquisition quarter's
partition, sorted by ``loan_id`` and ``period``, so DuckDB reads only the row groups that can hold the loan
(about half a second from S3). ``common/`` has no silver schema: the columns are those of
``docs/data.md#silverfannie_performance``, mapped to ``loan_history``'s as the serving file maps them.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from loansight_api.gold import connect, quote

log = logging.getLogger(__name__)

PERFORMANCE = "fannie_performance"
# loan_history column <- silver/fannie_performance (field 102 = F is forbearance, field 42 = Y modified)
HISTORY_COLUMNS = {
    "month": "period",
    "months_delinquent": "months_delinquent",
    "in_forbearance": "coalesce(borrower_assistance = 'F', false)",
    "modified": "coalesce(modified = 'Y', false)",
    "current_upb": "CAST(current_upb AS DOUBLE)",
    "current_interest_rate": "CAST(current_interest_rate AS DOUBLE)",
}


class SilverHistory:
    def __init__(self, root: str | None, memory_limit: str = "256MB", threads: int = 2) -> None:
        self.root = root.rstrip("/") if root else None
        self.memory_limit, self.threads = memory_limit, threads

    def months(self, loan_id: str, quarter: str, after: date, through: date) -> list[dict[str, Any]] | None:
        """The loan's months in (``after``, ``through``], oldest first, with ``loan_history``'s columns.
        None when no silver root is set or the read fails; the failure is logged."""
        if not self.root:
            return None
        files = quote(f"{self.root}/{PERFORMANCE}/acq_quarter={quarter}/*.parquet")
        columns = ", ".join(f"{expr} AS {name}" for name, expr in HISTORY_COLUMNS.items())
        try:
            con = connect(self.root, self.memory_limit, self.threads)
            try:
                result = con.execute(
                    f"""SELECT {columns} FROM read_parquet({files}, hive_partitioning = false)
                        WHERE loan_id = ? AND period > ? AND period <= ? ORDER BY period""",  # noqa: S608
                    [loan_id, after, through],
                )
                names = [d[0] for d in result.description]
                return [dict(zip(names, row, strict=True)) for row in result.fetchall()]
            finally:
                con.close()
        except Exception as exc:  # S3, credentials or a missing partition: the detail goes out without it
            log.warning("silver read for %s in %s failed: %s", loan_id, quarter, exc)
            return None
