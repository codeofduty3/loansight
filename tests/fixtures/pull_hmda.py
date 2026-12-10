# ruff: noqa: E501 - long lines are SQL inside strings
"""Pull HMDA metro counts for the serving fixture (``make fixture-hmda``).

For each year, downloads every state's HMDA CSV from the CFPB Data Browser API (public, no
key), filtered to conventional (``loan_types=1``) home-purchase and refinance
(``loan_purposes=1,31,32``) records, keeps applications (``action_taken`` 1–5), counts them per
``derived_msa-md`` with DuckDB, and deletes the CSV. Only the counts are kept:
``{out}/hmda_msa_{year}.csv`` (default ``tests/fixtures/inputs/hmda_msa/``, tracked by DVC).
``build_fixture.py`` turns them into the ``fairness_report`` bands.

The full CSV is used because it is the only source with ``applicant_age_above_62``: the
aggregations endpoint splits age into bands (55-64, 65-74, ...) that do not break at 62.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

import duckdb

BASE = "https://ffiec.cfpb.gov/v2/data-browser-api/view/csv"
# The CSV endpoint takes at most two filters, so action_taken is filtered in AGGREGATE.
FILTERS = {"loan_types": "1", "loan_purposes": "1,31,32"}
STATES = [
    "AL",
    "AK",
    "AZ",
    "AR",
    "CA",
    "CO",
    "CT",
    "DE",
    "DC",
    "FL",
    "GA",
    "HI",
    "ID",
    "IL",
    "IN",
    "IA",
    "KS",
    "KY",
    "LA",
    "ME",
    "MD",
    "MA",
    "MI",
    "MN",
    "MS",
    "MO",
    "MT",
    "NE",
    "NV",
    "NH",
    "NJ",
    "NM",
    "NY",
    "NC",
    "ND",
    "OH",
    "OK",
    "OR",
    "PA",
    "RI",
    "SC",
    "SD",
    "TN",
    "TX",
    "UT",
    "VT",
    "VA",
    "WA",
    "WV",
    "WI",
    "WY",
    "PR",
]

# One row per metro (derived_msa-md; 99999 is outside any metro and is dropped).
# Minority: Hispanic or Latino, or any race other than White (Joint counts as minority);
# race_known leaves out "Race Not Available" and "Free Form Text Only".
AGGREGATE = """
    SELECT CAST(activity_year AS INTEGER) AS hmda_year,
           "derived_msa-md" AS msa,
           count(*) AS applications,
           count(*) FILTER (WHERE action_taken = '1') AS originations,
           count(*) FILTER (WHERE action_taken = '3') AS denials,
           count(*) FILTER (WHERE derived_race NOT IN ('Race Not Available', 'Free Form Text Only')) AS race_known,
           count(*) FILTER (
               WHERE derived_ethnicity = 'Hispanic or Latino'
                  OR derived_race NOT IN ('White', 'Race Not Available', 'Free Form Text Only')
           ) AS minority,
           count(*) FILTER (WHERE applicant_age_above_62 IN ('Yes', 'No')) AS age_known,
           count(*) FILTER (WHERE applicant_age_above_62 = 'Yes') AS age62
    FROM read_csv(?, all_varchar = true, header = true)
    WHERE "derived_msa-md" <> '99999' AND action_taken IN ('1', '2', '3', '4', '5')
    GROUP BY ALL
"""


def download(year: int, state: str, dest: Path) -> None:
    # curl, not urllib: the site answers Python's HTTP client with 403.
    url = f"{BASE}?{urllib.parse.urlencode({'years': year, 'states': state, **FILTERS})}"
    cmd = [
        "curl",
        "-sSfL",
        "--compressed",
        "--max-time",
        "1800",
        "-A",
        "loansight-fixture",
        "-o",
        str(dest),
        url,
    ]
    for attempt in range(4):
        try:
            subprocess.run(cmd, check=True)
            head = dest.read_bytes()[:400]
            # A repeated query is answered with a pointer to a cached file instead of the CSV.
            moved = re.search(rb'href="(https://files\.ffiec\.cfpb\.gov/[^"]+\.csv)"', head)
            if moved:
                cmd = [*cmd[:-1], moved.group(1).decode()]
                subprocess.run(cmd, check=True)
                head = dest.read_bytes()[:400]
            if head.lower().startswith(b"activity_year"):
                return
            raise RuntimeError(f"not HMDA CSV: {dest.read_bytes()[:200]!r}")
        except Exception as exc:
            if attempt == 3:
                raise
            print(f"  {year} {state}: {exc}; retrying", file=sys.stderr)
            time.sleep(10 * (attempt + 1))


def pull_year(con: duckdb.DuckDBPyConnection, year: int, out: Path, parts_dir: Path) -> None:
    # Each state's counts are saved as they come in, so a rerun skips the states already done.
    # They live outside --out so DVC doesn't track them with the inputs.
    parts = parts_dir / str(year)
    parts.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for i, state in enumerate(STATES, 1):
            part = parts / f"{state}.csv"
            if part.exists():
                continue
            csv = Path(tmp) / f"{state}.csv"
            download(year, state, csv)
            con.execute(f"COPY ({AGGREGATE}) TO '{part}.tmp' (HEADER, FORMAT csv)", [str(csv)])
            Path(f"{part}.tmp").replace(part)
            size = csv.stat().st_size
            csv.unlink()
            print(f"  {year} {state} ({i}/{len(STATES)}): {size / 1e6:,.0f} MB", flush=True)
    # A metro that crosses state lines comes from several state files: add them up.
    con.execute(
        f"COPY (SELECT hmda_year, msa, sum(applications) AS applications, sum(originations) AS originations, "
        f"sum(denials) AS denials, sum(race_known) AS race_known, sum(minority) AS minority, "
        f"sum(age_known) AS age_known, sum(age62) AS age62 "
        f"FROM read_csv('{parts}/*.csv', types = {{'msa': 'VARCHAR'}}) GROUP BY 1, 2 ORDER BY 2) "
        f"TO '{out}' (HEADER)"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("years", nargs="+", type=int)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "inputs" / "hmda_msa")
    parser.add_argument(
        "--parts",
        type=Path,
        default=Path.home() / ".cache" / "loansight" / "hmda_parts",
        help="per-state counts kept between runs",
    )
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    for year in args.years:
        target = args.out / f"hmda_msa_{year}.csv"
        print(f"HMDA {year} -> {target}", flush=True)
        pull_year(con, year, target, args.parts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
