"""Build the model-ready stack from the 20% Fannie Mae samples + HMDA MSA join.

Replicates data-prototyping/scripts/build_stack.py from the team repo, minus the
FHFA/BLS/FRED economy features (those need Dany's preprocessed files and can be
added later). Per loan: origination features, the 36-month default label, and
hmda_denial_rate joined on MSA for the prior year via the CFPB aggregation API
(parent MSA > divisions > state fallback), cached to hmda_aggregates.jsonl.

    python -m loansight.build_stack
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path

import duckdb
import pandas as pd

from loansight.config import get_settings

cfg = get_settings()
SAMPLES = Path(os.environ.get("SAMPLES_DIR", Path(cfg.shared_dir, "samples")))
CACHE = SAMPLES / "hmda_raw" / "hmda_aggregates.jsonl"
OUT = SAMPLES / "train_stack.parquet"

con = duckdb.connect()
con.execute("SET memory_limit='6GB'")
# S608: the interpolated value is a local directory from config, never user input.
con.execute(
    rf"""CREATE VIEW perf AS SELECT *,
  regexp_extract(filename, '([0-9]{{4}}Q[0-9])', 1) AS vintage
  FROM read_parquet('{SAMPLES}/fannie_mae/*_sample.parquet', filename=true)"""  # noqa: S608
)

print(
    "vintages:",
    con.execute("SELECT vintage, count(DISTINCT f2) FROM perf GROUP BY 1 ORDER BY 1").fetchall(),
    flush=True,
)

# 1. Label (age = months since first payment + 1) - same rules as the prototype
con.execute("""CREATE VIEW ev AS SELECT f2 AS loan_id, f40, f44, f102,
  (try_cast(substr(f3,3,4) AS INT)*12+try_cast(substr(f3,1,2) AS INT))
  -(try_cast(substr(f15,3,4) AS INT)*12+try_cast(substr(f15,1,2) AS INT))+1 AS age
  FROM perf""")
con.execute("""CREATE TABLE lab AS SELECT loan_id, max(age) AS maxage,
  coalesce(bool_or((try_cast(f40 AS INT)>=3 AND coalesce(f102,'')<>'F' AND age<=36)
        OR (f44 IN ('02','03','09','15') AND age<=36)), false) AS def36,
  coalesce(bool_or(f44='01' AND age<=36), false) AS pre36,
  coalesce(bool_or(f44 IN ('06','16','96') AND age<=36), false) AS nd36
  FROM ev GROUP BY loan_id""")

# 2. Origination row = earliest reporting period
con.execute("""CREATE TABLE orig AS SELECT f2 AS loan_id, vintage,
  try_cast(f8 AS DOUBLE) AS orig_rate, try_cast(f10 AS DOUBLE) AS orig_upb,
  try_cast(f13 AS DOUBLE) AS term, try_cast(f24 AS DOUBLE) AS credit_score,
  try_cast(f20 AS DOUBLE) AS ltv, try_cast(f23 AS DOUBLE) AS dti,
  f26 AS fthb, f27 AS purpose, f28 AS ptype, try_cast(f29 AS DOUBLE) AS units,
  f30 AS occ, f31 AS state, lpad(trim(f32),5,'0') AS msa, f4 AS channel,
  try_cast(f34 AS DOUBLE) AS mi_pct, f35 AS amort, f36 AS prepay_pen, f79 AS special,
  try_cast(substr(f14,3,4) AS INT) AS oy,
  substr(f14,3,4)||'-'||substr(f14,1,2) AS orig_month
  FROM perf QUALIFY row_number() OVER (PARTITION BY f2 ORDER BY substr(f3,3,4)||substr(f3,1,2)) = 1""")

df = con.execute("SELECT o.*, l.maxage, l.def36, l.pre36, l.nd36 FROM orig o JOIN lab l USING (loan_id)").df()

# 3. HMDA: prior-year rule, parent > year-specific divisions > state (as the prototype)
Y = (2018, 2019, 2020)
DIVS = {
    "14460": {y: ["14454", "15764", "40484"] for y in Y},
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
    "19100": {y: ["19124", "23104"] for y in Y},
    "19820": {y: ["19804", "47664"] for y in Y},
    "31080": {y: ["31084", "11244"] for y in Y},
    "33100": {y: ["33124", "22744", "48424"] for y in Y},
    "37980": {y: ["37964", "33874", "15804", "48864"] for y in Y},
    "41860": {y: ["41884", "36084", "42034"] for y in Y},
    "42660": {y: ["42644", "45104"] for y in Y},
}
PARENT_MAP = {"47900": "47894"}

H: dict[tuple[str, int], tuple[int, int]] = {}
CACHE.parent.mkdir(parents=True, exist_ok=True)
if CACHE.exists():
    with open(CACHE) as cache_fh:
        for line in cache_fh:
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "aggs" not in r:
                continue
            H[(str(r["code"]), int(r["year"]))] = (
                sum(a["count"] for a in r["aggs"] if a["actions_taken"] == "1"),
                sum(a["count"] for a in r["aggs"] if a["actions_taken"] == "3"),
            )

need = set()
for msa, st, oy in df[["msa", "state", "oy"]].itertuples(index=False):
    hy = oy - 1 if pd.notna(oy) else None
    if hy not in Y:
        continue
    if msa != "00000":
        need.add((PARENT_MAP.get(msa, msa), hy))
        for c in DIVS.get(msa, {}).get(hy, []):
            need.add((c, hy))
    if isinstance(st, str):
        need.add((st, hy))
missing = sorted(k for k in need if k not in H)
print("HMDA (code, year) pairs to fetch:", len(missing), flush=True)
BASE = "https://ffiec.cfpb.gov/v2/data-browser-api/view/aggregations"
with open(CACHE, "a") as f:
    for i, (code, y) in enumerate(missing):
        kind, param = ("state", "states") if len(code) == 2 else ("msa", "msamds")
        url = f"{BASE}?{param}={code}&years={y}&loan_purposes=1&actions_taken=1,3"
        try:
            # S310: url is built from the constant https BASE above.
            d = json.load(urllib.request.urlopen(url, timeout=30))  # noqa: S310
            aggs = d.get("aggregations", [])
        except Exception as e:
            print("fetch failed", code, y, e, flush=True)
            continue
        f.write(json.dumps({"kind": kind, "code": code, "year": y, "aggs": aggs}) + "\n")
        f.flush()
        H[(code, y)] = (
            sum(a["count"] for a in aggs if a["actions_taken"] == "1"),
            sum(a["count"] for a in aggs if a["actions_taken"] == "3"),
        )
        if i % 50 == 0:
            print(f"fetched {i}/{len(missing)}", flush=True)
        time.sleep(0.2)


def v(c, y):
    return H.get((c, y), (0, 0))


rates, srcs = [], []
for msa, st, oy in df[["msa", "state", "oy"]].itertuples(index=False):
    hy = oy - 1 if pd.notna(oy) else None
    if hy not in Y:
        rates.append(None)
        srcs.append("null_prior_year_unavailable")
        continue
    o = d = None
    src = "null_no_hmda"
    po, pd_ = v(PARENT_MAP.get(msa, msa), hy)
    if msa != "00000" and po + pd_ > 0:
        o, d, src = po, pd_, "parent"
    elif msa in DIVS:
        cs = DIVS[msa][hy]
        o, d = sum(v(c, hy)[0] for c in cs), sum(v(c, hy)[1] for c in cs)
        if o + d > 0:
            src = "divisions"
        else:
            o = d = None
    if src == "null_no_hmda" and isinstance(st, str):
        so, sd = v(st, hy)
        if so + sd > 0:
            o, d, src = so, sd, "state"
    rates.append(d / (o + d) if o is not None and o + d > 0 else None)
    srcs.append(src)
df["hmda_denial_rate"], df["hmda_source"] = rates, srcs

# 4. Population (conditional definition) and checks
for c in ["def36", "pre36", "nd36"]:
    df[c] = df[c].fillna(False).astype(bool)
df["in_pop"] = df.def36 | ((df.maxage >= 36) & ~df.pre36 & ~df.nd36)
df["y"] = df.def36.astype(int)
df.to_parquet(OUT, index=False)
print("wrote", OUT, "rows:", len(df), flush=True)

p = df[df.in_pop]
print("\n(vintage, loans, population, defaults, rate%)")
for vt, g in df.groupby("vintage"):
    gp = g[g.in_pop]
    print(vt, len(g), len(gp), int(gp.y.sum()), round(100 * gp.y.mean(), 2) if len(gp) else "-")
print("\nhmda_source shares in population (%):")
print(" ", (100 * p["hmda_source"].value_counts(normalize=True)).round(1).to_dict())
print("missing hmda_denial_rate in population (%):", round(100 * p["hmda_denial_rate"].isna().mean(), 2))
