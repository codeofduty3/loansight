"""One loan's rows from the full gold tables, for a loan that isn't on the list (issue P2, proposal 5.5).

``LOANSIGHT_GOLD_ROOT`` is the folder holding ``{table}/release=YYYY-MM/*.parquet``: ``s3://…/loansight/gold``
on AWS, read with DuckDB's ``httpfs`` and the instance role's credentials, or a local folder. Each
partition is sorted by ``loan_id``, so DuckDB reads only the row group that can hold the loan (about half
a second from S3). Each lookup opens its own in-memory DuckDB connection.
"""

from __future__ import annotations

import logging
from typing import Any

import duckdb

from loansight_common.schemas import GOLD_TABLES

log = logging.getLogger(__name__)

SNAPSHOTS = GOLD_TABLES["loan_snapshots"].name
OUTCOMES = GOLD_TABLES["loan_outcomes"].name


def quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _s3_secret() -> str:
    """A DuckDB secret with the current AWS credentials; the instance role's rotate, so they are read
    for each lookup."""
    import boto3

    session = boto3.Session()
    creds = session.get_credentials().get_frozen_credentials()
    return (
        f"CREATE OR REPLACE SECRET gold (TYPE s3, KEY_ID {quote(creds.access_key)}, "
        f"SECRET {quote(creds.secret_key)}, SESSION_TOKEN {quote(creds.token or '')}, "
        f"REGION {quote(session.region_name or 'us-east-1')})"
    )


def connect(root: str, memory_limit: str = "256MB", threads: int = 2) -> duckdb.DuckDBPyConnection:
    """An in-memory DuckDB connection that can read ``root``: with ``httpfs`` and the AWS credentials
    when it is an ``s3://`` URI, and DuckDB's memory and threads capped (Settings.lake_duckdb_memory_limit,
    duckdb_threads). Also used for silver (``silver.py``)."""
    con = duckdb.connect(config={"memory_limit": memory_limit, "threads": threads})
    if root.startswith("s3://"):
        con.execute("LOAD httpfs")  # installed in the image (api/Dockerfile)
        con.execute(_s3_secret())
    return con


class GoldTables:
    def __init__(self, root: str | None, memory_limit: str = "256MB", threads: int = 2) -> None:
        self.root = root.rstrip("/") if root else None
        self.memory_limit, self.threads = memory_limit, threads

    def _row(
        self, con: duckdb.DuckDBPyConnection, table: str, loan_id: str, release: str
    ) -> dict[str, Any] | None:
        files = quote(f"{self.root}/{table}/release={release}/*.parquet")
        result = con.execute(
            f"SELECT * FROM read_parquet({files}, hive_partitioning = false) WHERE loan_id = ?",  # noqa: S608
            [loan_id],
        )
        names = [d[0] for d in result.description]
        row = result.fetchone()
        return dict(zip(names, row, strict=True)) if row else None

    def loan(self, loan_id: str, release: str, with_outcome: bool) -> tuple[dict | None, dict | None]:
        """The loan's ``loan_snapshots`` row and, when ``with_outcome``, its ``loan_outcomes`` row at
        ``release``. (None, None) when no gold root is set or the read fails; the failure is logged."""
        if not self.root:
            return None, None
        try:
            con = connect(self.root, self.memory_limit, self.threads)
            try:
                snapshot = self._row(con, SNAPSHOTS, loan_id, release)
                outcome = self._row(con, OUTCOMES, loan_id, release) if with_outcome else None
            finally:
                con.close()
        except Exception as exc:  # S3, credentials or a missing partition: the detail goes out without it
            log.warning("gold read for %s at %s failed: %s", loan_id, release, exc)
            return None, None
        return snapshot, outcome
