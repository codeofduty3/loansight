"""HMDA MSA-level denial-rate aggregates from the CFPB data-browser API.

Used by the train_stack DAG (and the standalone build_stack script): for each
loan's (msa, state, origination-year) the prior-year denial rate is looked up
with the prototype's fallback tiers: parent MSA > year-specific divisions >
state. Aggregates are fetched once and cached to hmda_aggregates.jsonl.
"""

from __future__ import annotations

import csv
import json
import logging
import time
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)

BASE = "https://ffiec.cfpb.gov/v2/data-browser-api/view/aggregations"
YEARS = (2018, 2019, 2020)
DIVS = {
    "14460": {y: ["14454", "15764", "40484"] for y in YEARS},
    "16980": {
        2018: ["16974", "20994", "23844", "29404"],
        2019: ["16984", "20994", "23844", "29404"],
        2020: ["16984", "20994", "23844", "29404"],
    },
    "35620": {
        2018: ["35614", "35004", "35084"],
        2019: ["35614", "35004", "35084", "35154"],
        2020: ["35614", "35004", "35084", "35154"],
    },
    "19100": {y: ["19124", "23104"] for y in YEARS},
    "19820": {y: ["19804", "47664"] for y in YEARS},
    "31080": {y: ["31084", "11244"] for y in YEARS},
    "33100": {y: ["33124", "22744", "48424"] for y in YEARS},
    "37980": {y: ["37964", "33874", "15804", "48864"] for y in YEARS},
    "41860": {y: ["41884", "36084", "42034"] for y in YEARS},
    "42660": {y: ["42644", "45104"] for y in YEARS},
}
PARENT_MAP = {"47900": "47894"}


def load_cache(cache: Path) -> dict[tuple[str, int], tuple[int, int]]:
    out: dict[tuple[str, int], tuple[int, int]] = {}
    if cache.exists():
        with open(cache) as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if "aggs" not in r:
                    continue
                out[(str(r["code"]), int(r["year"]))] = (
                    sum(a["count"] for a in r["aggs"] if a["actions_taken"] == "1"),
                    sum(a["count"] for a in r["aggs"] if a["actions_taken"] == "3"),
                )
    return out


def codes_needed(triples: list[tuple[str, str, int | None]]) -> set[tuple[str, int]]:
    need: set[tuple[str, int]] = set()
    for msa, state, oy in triples:
        hy = oy - 1 if oy is not None else None
        if hy not in YEARS:
            continue
        if msa != "00000":
            need.add((PARENT_MAP.get(msa, msa), hy))
            for c in DIVS.get(msa, {}).get(hy, []):
                need.add((c, hy))
        if isinstance(state, str) and state:
            need.add((state, hy))
    return need


def fetch_missing(
    cache: Path, need: set[tuple[str, int]], cached: dict[tuple[str, int], tuple[int, int]]
) -> None:
    missing = sorted(k for k in need if k not in cached)
    log.info("HMDA aggregates: %d cached, %d to fetch", len(cached), len(missing))
    cache.parent.mkdir(parents=True, exist_ok=True)
    with open(cache, "a") as fh:
        for i, (code, year) in enumerate(missing):
            kind, param = ("state", "states") if len(code) == 2 else ("msa", "msamds")
            url = f"{BASE}?{param}={code}&years={year}&loan_purposes=1&actions_taken=1,3"
            try:
                # S310: url is built from the constant https BASE above.
                d = json.load(urllib.request.urlopen(url, timeout=30))  # noqa: S310
                aggs = d.get("aggregations", [])
            except Exception as err:
                log.warning("fetch failed %s %s: %s", code, year, err)
                continue
            fh.write(json.dumps({"kind": kind, "code": code, "year": year, "aggs": aggs}) + "\n")
            fh.flush()
            cached[(code, year)] = (
                sum(a["count"] for a in aggs if a["actions_taken"] == "1"),
                sum(a["count"] for a in aggs if a["actions_taken"] == "3"),
            )
            if i and i % 50 == 0:
                log.info("fetched %d/%d", i, len(missing))
            time.sleep(0.2)


def rate_for(cached: dict, msa: str, state: str | None, oy: int | None) -> tuple[float | None, str]:
    hy = oy - 1 if oy is not None else None
    if hy not in YEARS:
        return None, "null_prior_year_unavailable"

    def v(code: str) -> tuple[int, int]:
        return cached.get((code, hy), (0, 0))

    orig = den = None
    src = "null_no_hmda"
    po, pd_ = v(PARENT_MAP.get(msa, msa))
    if msa != "00000" and po + pd_ > 0:
        orig, den, src = po, pd_, "parent"
    elif msa in DIVS:
        cs = DIVS[msa][hy]
        orig, den = sum(v(c)[0] for c in cs), sum(v(c)[1] for c in cs)
        if orig + den > 0:
            src = "divisions"
        else:
            orig = den = None
    if src == "null_no_hmda" and isinstance(state, str) and state:
        so, sd = v(state)
        if so + sd > 0:
            orig, den, src = so, sd, "state"
    rate = den / (orig + den) if orig is not None and orig + den > 0 else None
    return rate, src


def write_rates_csv(cache: Path, triples: list[tuple[str, str, int | None]], out_csv: Path) -> int:
    """Fetch what's missing, then write one (msa, state, oy) -> rate row per triple."""
    cached = load_cache(cache)
    fetch_missing(cache, codes_needed(triples), cached)
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with open(out_csv, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["msa", "state", "oy", "hmda_denial_rate", "hmda_source"])
        for msa, state, oy in triples:
            rate, src = rate_for(cached, msa, state, oy)
            w.writerow(
                [msa, state, oy if oy is not None else "", f"{rate:.6f}" if rate is not None else "", src]
            )
    return len(triples)
