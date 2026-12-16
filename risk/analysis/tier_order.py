"""Evidence for the payment-trouble list's order within a tier (issue #20, docs/model.md 6.1).

Rebuilds the snapshot features and 12-month outcome of notebook 09 for the 18 quarter-end releases
March 2021 - June 2025 (every release with a complete outcome in data through June 2026), then:

1. checks the R9 tiers against docs/model.md 6.1;
2. measures payment history that R9 leaves out (older lateness and forbearance, modification,
   repayment and trial plans in field 102);
3. splits tiers 2 and 4 by forbearance now and by late months in the last 12;
4. compares the current order within a tier with the new one: defaults caught in the top 10%,
   25% and 50% of each tier and of the whole list, each release ranked on its own.

Reads the 20% loan samples in $LOANSIGHT_DATA (default ~/fannie_raw), as the notebooks do.
Takes about 2 minutes and 12 GB of memory:

    .venv/bin/python risk/analysis/tier_order.py | tee risk/analysis/tier_order_results.txt
"""

# The SQL is built from integer release months and fixed strings only.
# ruff: noqa: S608

import math
import os
import time

import duckdb
import pandas as pd

DATA = os.path.expanduser(os.environ.get("LOANSIGHT_DATA", "~/fannie_raw"))
RELEASES = [y * 12 + mo for y in range(2021, 2026) for mo in (3, 6, 9, 12) if y * 12 + mo <= 2025 * 12 + 6]
PLAN_CODES = "('R', 'T')"  # field 102: repayment plan, trial period plan

con = duckdb.connect()
con.execute("SET memory_limit='12GB'")
con.execute("SET enable_progress_bar=false")
pd.set_option("display.width", 220)
pd.set_option("display.max_columns", 40)
t0 = time.time()


def label(s: int) -> str:
    return f"{(s - 1) // 12}-{(s - 1) % 12 + 1:02d}"


def snapshot_sql(s: int) -> str:
    """Eligible loans at release month s: history from months <= s, outcome from months s+1..s+12."""
    return f"""SELECT * FROM (
    WITH h AS (SELECT * FROM m WHERE t BETWEEN {s} - 36 AND {s} + 12),
    now AS (SELECT loan_id, coalesce(dq, 0) AS dq_now, (bap = 'F')::INT AS forb_now,
                   (coalesce(modflag, '') = 'Y')::INT AS modified,
                   (coalesce(bap, '') IN {PLAN_CODES})::INT AS plan_now
            FROM h WHERE t = {s} AND coalesce(zb, '') = ''
              AND NOT (coalesce(dq, 0) >= 3 AND coalesce(bap, '') <> 'F')),
    past AS (SELECT loan_id,
      sum((t > {s} - 12 AND dq >= 1)::INT) AS late_12m,
      max(CASE WHEN dq >= 1 THEN t END) AS last_late_t,
      max(CASE WHEN bap = 'F' THEN t END) AS last_forb_t,
      max(CASE WHEN bap IN {PLAN_CODES} THEN t END) AS last_plan_t
      FROM h WHERE t <= {s} GROUP BY loan_id),
    fut AS (SELECT loan_id, bool_or((dq >= 3 AND coalesce(bap, '') <> 'F')
                                    OR zb IN ('02', '03', '09', '15')) AS y
            FROM h WHERE t > {s} GROUP BY loan_id)
    SELECT {s} AS s, ({s} - 1) // 12 AS yr, now.*, coalesce(fut.y, false)::INT AS y, past.late_12m,
      coalesce({s} - past.last_late_t, 999) AS since_late,
      coalesce({s} - past.last_forb_t, 999) AS since_forb,
      coalesce({s} - past.last_plan_t, 999) AS since_plan
    FROM now JOIN past USING (loan_id) LEFT JOIN fut USING (loan_id))"""


def wilson(d: int, n: int, z: float = 1.96) -> str:
    p, den = d / n, 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return f"{100 * (c - h):.2f}-{100 * (c + h):.2f}"


def rates(title: str, groups: dict[str, str], base: str = "TRUE") -> None:
    """Default rate % by release year for each group, then all releases with a Wilson 95% interval."""
    rows = []
    for name, cond in groups.items():
        df = con.execute(f"""SELECT yr, count(*) AS n, coalesce(sum(y), 0)::INT AS d FROM g
                             WHERE {base} AND {cond} GROUP BY ROLLUP (yr) ORDER BY yr NULLS LAST""").df()
        for r in df.itertuples():
            rows.append(
                {
                    "group": name,
                    "year": "all" if pd.isna(r.yr) else str(int(r.yr)),
                    "n": r.n,
                    "defaults": r.d,
                    "rate": round(100 * r.d / r.n, 2),
                    "ci95": wilson(r.d, r.n),
                }
            )
    t = pd.DataFrame(rows)
    print(f"\n=== {title} ===\nDefault rate % by release year:")
    print(t.pivot_table(index="group", columns="year", values="rate", sort=False).to_string())
    print("All 18 releases:")
    print(t[t.year == "all"].set_index("group")[["n", "defaults", "rate", "ci95"]].to_string())


# Monthly records and the first-record credit score.
con.execute(f"""CREATE TABLE m AS SELECT f2 AS loan_id,
  try_cast(substr(f3, 3, 4) AS INT) * 12 + try_cast(substr(f3, 1, 2) AS INT) AS t,
  try_cast(f40 AS INT) AS dq, f102 AS bap, f44 AS zb, f42 AS modflag
  FROM read_parquet('{DATA}/*_sample.parquet')""")
con.execute(f"""CREATE TABLE orig AS SELECT f2 AS loan_id,
  least(try_cast(f24 AS INT), coalesce(try_cast(f25 AS INT), 9999)) AS score
  FROM read_parquet('{DATA}/*_sample.parquet')
  QUALIFY row_number() OVER (PARTITION BY f2 ORDER BY substr(f3, 3, 4) || substr(f3, 1, 2)) = 1""")
last_t = con.execute("SELECT max(t) FROM m").fetchone()[0]
assert len(RELEASES) == 18
assert max(RELEASES) + 12 <= last_t, "every outcome window must be complete"
print(f"data through {label(last_t)}; releases {label(RELEASES[0])} to {label(RELEASES[-1])}")

con.execute(f"CREATE TABLE f AS {snapshot_sql(RELEASES[0])}")
for s in RELEASES[1:]:
    con.execute(f"INSERT INTO f {snapshot_sql(s)}")
con.execute("""CREATE TABLE g AS SELECT f.*, coalesce(o.score, 9999) AS score,
  (dq_now >= 1 OR late_12m > 0 OR forb_now = 1 OR since_forb < 6) AS r9,
  CASE WHEN dq_now >= 2 THEN 1 WHEN dq_now = 1 THEN 2
       WHEN forb_now = 1 OR since_forb < 6 THEN 3 WHEN late_12m > 0 THEN 4 END AS tier
  FROM f LEFT JOIN orig o USING (loan_id)""")
print(f"snapshots built ({time.time() - t0:.0f}s)")

print("\n=== Loan-releases and defaults by release year ===")
print(
    con.execute("""SELECT coalesce(yr::VARCHAR, 'all') AS yr, count(*) AS n, sum(y)::INT AS defaults,
  round(100 * avg(y), 3) AS rate, round(100 * avg((NOT r9)::INT), 1) AS clean_pct,
  round(100 * sum(y * (NOT r9)::INT) / sum(y), 1) AS clean_share_of_defaults,
  round(100 * sum(y * (NOT r9)::INT) / sum((NOT r9)::INT), 3) AS clean_rate
  FROM g GROUP BY ROLLUP (yr) ORDER BY yr NULLS LAST""")
    .df()
    .to_string(index=False)
)

# 1. Tiers, to check against docs/model.md 6.1 (the 2024 column).
rates("R9 tiers", {f"tier {k}": f"tier = {k}" for k in (1, 2, 3, 4)})

# 2. Payment history R9 leaves out (groups overlap).
gap = "since_plan <= 36 OR plan_now = 1 OR modified = 1 OR since_forb <= 36 OR since_late <= 36"
rates(
    "Clean payment records (R9 false): history R9 leaves out",
    {
        "plan now (field 102 R or T)": "plan_now = 1",
        "plan in last 12 months": "since_plan < 12",
        "plan 12-36 months ago": "since_plan BETWEEN 12 AND 36",
        "modified": "modified = 1",
        "forbearance 6-11 months ago": "since_forb BETWEEN 6 AND 11",
        "forbearance 12-36 months ago": "since_forb BETWEEN 12 AND 36",
        "late 12-17 months ago": "since_late BETWEEN 12 AND 17",
        "late 18-36 months ago": "since_late BETWEEN 18 AND 36",
        "any of the above": f"({gap})",
        "none of the above": f"NOT ({gap})",
    },
    base="NOT r9",
)

# 3. Splits inside the tiers.
rates("R9 loans by plan now", {"plan now": "plan_now = 1", "no plan now": "plan_now = 0"}, base="r9")
rates(
    "Tiers 1 and 2 by forbearance now",
    {
        "tier 1, not in forbearance": "tier = 1 AND forb_now = 0",
        "tier 1, in forbearance now": "tier = 1 AND forb_now = 1",
        "tier 2, not in forbearance": "tier = 2 AND forb_now = 0",
        "tier 2, in forbearance now": "tier = 2 AND forb_now = 1",
    },
)
rates(
    "Tier 4 by late months in the last 12",
    {
        "1 late month": "tier = 4 AND late_12m = 1",
        "2 late months": "tier = 4 AND late_12m = 2",
        "3 late months": "tier = 4 AND late_12m = 3",
        "4+ late months": "tier = 4 AND late_12m >= 4",
    },
)

# 4. Order within a tier: defaults caught near the top.
TIE = "since_late, score, loan_id"  # score 9999 = missing, so last: the same order as rules.py
NEW = "CASE WHEN tier = 2 THEN -forb_now END, CASE WHEN tier = 4 THEN -late_12m END"
ORDERS = {
    "current": f"tier, {TIE}",
    "new": f"tier, {NEW}, {TIE}",
    "new + plan now first": f"tier, -plan_now, {NEW}, {TIE}",
}
rows = []
for name, order in ORDERS.items():
    con.execute(f"""CREATE OR REPLACE TABLE r AS SELECT s, yr, tier, y,
      row_number() OVER (PARTITION BY s ORDER BY {order}) AS rk,
      count(*) OVER (PARTITION BY s) AS n_list,
      row_number() OVER (PARTITION BY s, tier ORDER BY {order}) AS rk_t,
      count(*) OVER (PARTITION BY s, tier) AS n_t
      FROM g WHERE r9""")
    for frac in (0.10, 0.25, 0.50):
        scopes = {"whole list": f"rk <= {frac} * n_list"} | {
            f"tier {k}": f"tier = {k} AND rk_t <= {frac} * n_t" for k in (1, 2, 3, 4)
        }
        for scope, cond in scopes.items():
            df = con.execute(f"""SELECT coalesce(yr::VARCHAR, 'all') AS yr, sum(y)::INT AS d FROM r
                                 WHERE {cond} GROUP BY ROLLUP (yr)""").df()
            for r in df.itertuples():
                rows.append(
                    {"order": name, "scope": scope, "top": f"{frac:.0%}", "year": r.yr, "defaults": r.d}
                )
t = pd.DataFrame(rows)

allyr = t[t.year == "all"].pivot_table(index=["scope", "top"], columns="order", values="defaults", sort=False)
allyr = allyr[list(ORDERS)]
for name in list(ORDERS)[1:]:
    allyr[f"{name}: change %"] = (100 * (allyr[name] / allyr["current"] - 1)).round(1)
print("\n=== Order within a tier: defaults in the top X%, 18 releases summed ===")
print(allyr.to_string())

yearly = t[(t.year != "all") & (t.order != "new + plan now first") & (t.scope.isin(["tier 2", "tier 4"]))]
yearly = yearly.pivot_table(index=["scope", "top", "year"], columns="order", values="defaults", sort=False)
yearly["change %"] = (100 * (yearly["new"] / yearly["current"] - 1)).round(1)
print("\n=== Tiers 2 and 4, new order against current, by release year ===")
print(yearly.to_string())

n, d = con.execute("SELECT count(*), sum(y)::INT FROM g WHERE NOT r9 AND plan_now = 1").fetchone()
total = con.execute("SELECT sum(y)::INT FROM g").fetchone()[0]
print(f"\nClean-record loans on a plan now (would join R9): {n} loan-releases, {d} defaults of {total:,}")
print(f"({time.time() - t0:.0f}s)")
