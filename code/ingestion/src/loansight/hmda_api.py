"""HMDA client for the CFPB Data Browser API (public, no key).

Docs: https://ffiec.cfpb.gov/documentation/api/data-browser/

How new data is detected:
* New year: /filers?years=Y returns institutions only once year Y is published.
* Revised year: the published dataset for a year can be replaced (snapshot, then
  one-year and three-year datasets). We fingerprint each year with the
  nationwide aggregation counts and sums; when the fingerprint changes, the year
  is ingested again as a new version.
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from urllib.parse import parse_qsl

import requests

from loansight import files
from loansight.config import Settings

log = logging.getLogger(__name__)


class HmdaClient:
    def __init__(self, cfg: Settings, session: requests.Session | None = None):
        self.cfg = cfg
        self.base = cfg.hmda_api_base
        self.http = session or requests.Session()
        self.http.headers.setdefault("User-Agent", "loansight-ingestion (DAMG 7245 class project)")
        self.filters = dict(parse_qsl(cfg.hmda_filters))
        if not self.filters:
            raise RuntimeError("HMDA_FILTERS needs at least one data filter, e.g. loan_types=1")

    def year_available(self, year: int, probe_state: str = "RI") -> bool:
        resp = self.http.get(f"{self.base}/filers", params={"years": year, "states": probe_state}, timeout=60)
        if resp.status_code != 200:
            return False
        try:
            body = resp.json()
        except ValueError:
            return False
        institutions = body.get("institutions") if isinstance(body, dict) else body
        return bool(institutions)

    def fingerprint(self, year: int) -> str:
        params = {"years": year, **self.filters}
        resp = self.http.get(f"{self.base}/nationwide/aggregations", params=params, timeout=120)
        resp.raise_for_status()
        body = resp.json()
        body.pop("servedFrom", None)  # cache vs. database; not part of the data
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()

    def download_state(self, year: int, state: str, dest: Path) -> dict:
        params = {"years": year, "states": state, **self.filters}
        meta = files.stream_download(f"{self.base}/csv", dest, session=self.http, params=params,
                                     timeout=(30, 1800))
        with open(dest, "r", encoding="utf-8", errors="replace") as fh:
            header = fh.readline().strip().lower()
        if header.startswith("{") or "activity_year" not in header or "lei" not in header:
            raise RuntimeError(f"HMDA {year} {state}: response is not HMDA CSV: {header[:200]}")
        return meta
