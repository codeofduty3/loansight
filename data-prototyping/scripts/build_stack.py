import duckdb, json, os, time, urllib.request
import pandas as pd

LAG = 2
con = duckdb.connect()
con.execute("SET memory_limit='10GB'")
con.execute(r"""CREATE VIEW perf AS SELECT *,
  regexp_extract(filename, '([0-9]{4}Q[0-9])', 1) AS vintage
  FROM read_parquet('*_sample.parquet', filename=true)""")

print("vintages:", con.execute("SELECT vintage, count(DISTINCT f2) FROM perf GROUP BY 1 ORDER BY 1").fetchall())
print("loans in more than one vintage:", con.execute(
  "SELECT count(*) FROM (SELECT f2 FROM perf GROUP BY f2 HAVING count(DISTINCT vintage) > 1)").fetchone()[0])

# 1. Label (age = months since first payment + 1)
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

# 2. Origination row = earliest reporting period, sorted as YYYYMM
con.execute("""CREATE TABLE orig AS SELECT f2 AS loan_id, vintage,
  try_cast(f8 AS DOUBLE) AS orig_rate, try_cast(f10 AS DOUBLE) AS orig_upb,
  try_cast(f13 AS DOUBLE) AS term, try_cast(f24 AS DOUBLE) AS credit_score,
  try_cast(f20 AS DOUBLE) AS ltv, try_cast(f23 AS DOUBLE) AS dti,
  f26 AS fthb, f27 AS purpose, f28 AS ptype, try_cast(f29 AS DOUBLE) AS units,
  f30 AS occ, f31 AS state, lpad(trim(f32),5,'0') AS msa, f4 AS channel,
  try_cast(f34 AS DOUBLE) AS mi_pct, f35 AS amort, f36 AS prepay_pen, f79 AS special,
  try_cast(substr(f14,3,4) AS INT) AS oy,
  substr(f14,3,4)||'-'||substr(f14,1,2) AS orig_month,
  try_cast(substr(f14,3,4) AS INT)*12+try_cast(substr(f14,1,2) AS INT)-1 AS om,
  try_cast(substr(f14,3,4) AS INT)*4+(try_cast(substr(f14,1,2) AS INT)-1)//3 AS yq
  FROM perf QUALIFY row_number() OVER (PARTITION BY f2 ORDER BY substr(f3,3,4)||substr(f3,1,2)) = 1""")

# 3. HPI tiers
opts = "delim='\\t', header=true, all_varchar=true"
con.execute(f"""CREATE TABLE geo_q AS
  SELECT 'M' AS src, lpad(cbsa,5,'0') AS key,
         try_cast(yr AS INT)*4+try_cast(qtr AS INT)-1 AS yq, try_cast(index_nsa AS DOUBLE) AS idx
  FROM read_csv('hpi_multid_parent.tsv', {opts})
  UNION ALL
  SELECT 'P', lpad(cbsa,5,'0'), try_cast(yr AS INT)*4+try_cast(qtr AS INT)-1, try_cast(index_nsa AS DOUBLE)
  FROM read_csv('hpi_po_metro_mapped.txt', {opts}) WHERE metro_name NOT LIKE '%(MSAD)%'
  UNION ALL
  SELECT 'S', state, try_cast(yr AS INT)*4+try_cast(qtr AS INT)-1, try_cast(indx_nsa AS DOUBLE)
  FROM read_csv('hpi_po_state.txt', {opts})""")
con.execute("""CREATE TABLE msrc AS SELECT key AS msa,
  CASE WHEN bool_or(src='M') THEN 'M' ELSE 'P' END AS src
  FROM geo_q WHERE src IN ('M','P') GROUP BY key""")
con.execute(f"""CREATE TABLE hpi AS
  WITH k AS (SELECT o.loan_id, o.yq, coalesce(m.src,'S') AS src, coalesce(m.msa,o.state) AS key
             FROM orig o LEFT JOIN msrc m ON m.msa=o.msa)
  SELECT k.loan_id, k.src AS hpi_src,
         100.0*(max(CASE WHEN q.yq=k.yq-{LAG} THEN q.idx END)
              / max(CASE WHEN q.yq=k.yq-{LAG}-4 THEN q.idx END) - 1) AS hpi_chg
  FROM k LEFT JOIN geo_q q ON q.src=k.src AND q.key=k.key AND q.yq IN (k.yq-{LAG}, k.yq-{LAG}-4)
  GROUP BY k.loan_id, k.src""")

# 4. BLS (one-month lag) and FRED
con.execute("""CREATE TABLE ur_m AS SELECT CASE WHEN cbsa='17410' THEN '17460' ELSE cbsa END AS msa,
  try_cast(year AS INT)*12+try_cast(month AS INT)-1 AS m, try_cast(value AS DOUBLE) AS ur
  FROM read_csv('bls_metro_unemp.csv', header=true, all_varchar=true) WHERE try_cast(value AS DOUBLE) IS NOT NULL""")
con.execute("""CREATE TABLE ur_s AS SELECT st, try_cast(year AS INT)*12+try_cast(month AS INT)-1 AS m,
  try_cast(value AS DOUBLE) AS ur
  FROM read_csv('bls_state_unemp.csv', header=true, all_varchar=true) WHERE try_cast(value AS DOUBLE) IS NOT NULL""")
con.execute("""CREATE TABLE fred AS SELECT month, try_cast(mortgage_rate_30y AS DOUBLE) AS mkt
  FROM read_csv('fred_mortgage30_monthly_clean.csv', header=true, all_varchar=true)""")
con.execute("""CREATE TABLE econ AS SELECT o.loan_id, h.hpi_src, h.hpi_chg,
  coalesce(um.ur, us.ur) AS ur,
  CASE WHEN um.ur IS NOT NULL THEN 'metro' WHEN us.ur IS NOT NULL THEN 'state' ELSE 'none' END AS ur_src,
  o.orig_rate - f.mkt AS fred_spread
  FROM orig o
  LEFT JOIN hpi h ON h.loan_id=o.loan_id
  LEFT JOIN ur_m um ON um.msa=o.msa AND um.m=o.om-1
  LEFT JOIN ur_s us ON us.st=o.state AND us.m=o.om-1
  LEFT JOIN fred f ON f.month=o.orig_month""")

df = con.execute("""SELECT o.*, l.maxage, l.def36, l.pre36, l.nd36,
  e.hpi_src, e.hpi_chg, e.ur, e.ur_src, e.fred_spread
  FROM orig o JOIN lab l USING (loan_id) JOIN econ e USING (loan_id)""").df()

# 5. HMDA: prior-year rule, parent > year-specific divisions > state
Y = (2018, 2019, 2020)
DIVS = {
 "14460": {y: ["14454","15764","40484"] for y in Y},
 "16980": {2018: ["16974","20994","23844","29404"], 2019: ["16984","20994","23844","29404"],
           2020: ["16984","20994","23844","29404"]},
 "35620": {2018: ["35614","35004","35084"], 2019: ["35614","35004","35084","35154"],
           2020: ["35614","35004","35084","35154"]},
 "19100": {y: ["19124","23104"] for y in Y}, "19820": {y: ["19804","47664"] for y in Y},
 "31080": {y: ["31084","11244"] for y in Y}, "33100": {y: ["33124","22744","48424"] for y in Y},
 "37980": {y: ["37964","33874","15804","48864"] for y in Y},
 "41860": {y: ["41884","36084","42034"] for y in Y}, "42660": {y: ["42644","45104"] for y in Y},
}
PARENT_MAP = {"47900": "47894"}
H = {}
for path in ["hmda_raw/hmda_aggregates.jsonl", "hmda_raw/hmda_divisions.jsonl", "hmda_raw/hmda_final.jsonl"]:
    if not os.path.exists(path): continue
    for line in open(path):
        try: r = json.loads(line)
        except json.JSONDecodeError: continue
        if "aggs" not in r: continue
        H[(str(r["code"]), int(r["year"]))] = (
            sum(a["count"] for a in r["aggs"] if a["actions_taken"] == "1"),
            sum(a["count"] for a in r["aggs"] if a["actions_taken"] == "3"))

need = set()
for msa, st, oy in df[["msa","state","oy"]].itertuples(index=False):
    hy = oy - 1 if pd.notna(oy) else None
    if hy not in Y: continue
    if msa != "00000":
        need.add((PARENT_MAP.get(msa, msa), hy))
        for c in DIVS.get(msa, {}).get(hy, []): need.add((c, hy))
    if isinstance(st, str): need.add((st, hy))
missing = sorted(k for k in need if k not in H)
print("HMDA (code, year) pairs to fetch:", len(missing))
BASE = "https://ffiec.cfpb.gov/v2/data-browser-api/view/aggregations"
with open("hmda_raw/hmda_aggregates.jsonl", "a") as f:
    for code, y in missing:
        kind, param = ("state", "states") if len(code) == 2 else ("msa", "msamds")
        url = f"{BASE}?{param}={code}&years={y}&loan_purposes=1&actions_taken=1,3"
        try:
            d = json.load(urllib.request.urlopen(url, timeout=30))
            aggs = d.get("aggregations", [])
        except Exception as e:
            print("fetch failed", code, y, e); continue
        f.write(json.dumps({"kind": kind, "code": code, "year": y, "aggs": aggs}) + "\n"); f.flush()
        H[(code, y)] = (sum(a["count"] for a in aggs if a["actions_taken"] == "1"),
                        sum(a["count"] for a in aggs if a["actions_taken"] == "3"))
        time.sleep(0.2)

def v(c, y): return H.get((c, y), (0, 0))
rates, srcs = [], []
for msa, st, oy in df[["msa","state","oy"]].itertuples(index=False):
    hy = oy - 1 if pd.notna(oy) else None
    if hy not in Y:
        rates.append(None); srcs.append("null_prior_year_unavailable"); continue
    o = d = None; src = "null_no_hmda"
    po, pd_ = v(PARENT_MAP.get(msa, msa), hy)
    if msa != "00000" and po + pd_ > 0:
        o, d, src = po, pd_, "parent"
    elif msa in DIVS:
        cs = DIVS[msa][hy]
        o, d = sum(v(c, hy)[0] for c in cs), sum(v(c, hy)[1] for c in cs)
        if o + d > 0: src = "divisions"
        else: o = d = None
    if src == "null_no_hmda" and isinstance(st, str):
        so, sd = v(st, hy)
        if so + sd > 0: o, d, src = so, sd, "state"
    rates.append(d / (o + d) if o is not None and o + d > 0 else None)
    srcs.append(src)
df["hmda_denial_rate"], df["hmda_source"] = rates, srcs

# 6. Population (conditional definition) and checks
for c in ["def36","pre36","nd36"]:
    df[c] = df[c].fillna(False).astype(bool)
df["in_pop"] = df.def36 | ((df.maxage >= 36) & ~df.pre36 & ~df.nd36)
df["y"] = df.def36.astype(int)
df.to_parquet("train_stack.parquet", index=False)

p = df[df.in_pop]
print("\n(vintage, loans, population, defaults, rate%)")
for vt, g in df.groupby("vintage"):
    gp = g[g.in_pop]
    print(vt, len(g), len(gp), int(gp.y.sum()), round(100*gp.y.mean(), 2))
print("\nsource shares in population (%):")
for col in ["hpi_src","ur_src","hmda_source"]:
    print(" ", col, (100*p[col].value_counts(normalize=True)).round(1).to_dict())
print("missing in population (%):",
      (100*p[["hpi_chg","ur","fred_spread","hmda_denial_rate"]].isna().mean()).round(2).to_dict())
