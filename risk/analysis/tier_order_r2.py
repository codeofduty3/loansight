"""r2 order within a tier: candidates tested against the #20 order (r1), on the 20% sample.

r1 (rules.py r1-2026-12-10) has two weak spots (found 2026-12-11): "most recent late payment" is
always 0 in tiers 1 and 2, because a loan late now was last late this month, so tier 1 is ordered
by credit score alone and tier 2 by forbearance then credit score; and tier 2 ignores late months
in the last 12, which split its default rate from 12% (1 month) to 30% (6+).

It first reports the default rate inside tiers 1 and 2 by months behind, late months and credit
score, and tier 3 against the riskiest part of tier 4. Everything below was fixed before the first
run (2026-12-11).

Candidates (each ends: since_late, score, loan_id, as in r1):
- tier 1: r1 = score. t1_late = most late months in the last 12 first. t1_depth = most months
  behind now first. t1_noforb = not in forbearance first.
- tier 2: r1 = in forbearance first. t2_late = in forbearance first, then most late months.
  t2_late_first = most late months first, then in forbearance. t2_band = late-month band first
  (6+, 3-5, 2, 1), then in forbearance (so credit score orders loans within a band).
- tier 3: r1 = most recent late. t3_forb = in forbearance now first. t3_late = most late months first.
- tier 4: r1 = most late months first. t4_recent = most recent late first, then most late months.
  t4_lastmonth = late last month first, then as r1.

Adoption rule, per tier:
- Selection releases: the 12 from March 2021 to December 2023. Check releases: the 6 from March
  2024 to June 2025.
- The candidate with the most defaults in the top 10% of the tier, summed over the selection
  releases, is adopted for that tier only if (a) its top 10% holds more defaults than r1's in at
  least 9 of the 12 selection releases, (b) its top 25% summed over the selection releases is not
  below r1's, and (c) its top 10% holds more defaults than r1's in at least 5 of the 6 check
  releases. Otherwise the tier keeps r1.
- Reported, not adopted: the whole list in tier order with r2 inside each tier; the 14 releases
  March 2022 - June 2025 at the top 10% (the within-tier v2 test's releases); and a tier boundary
  change that moves tier 4 loans with 4+ late months that were late last month up between tiers 2
  and 3 (a tier change alters tier_reason and the API's tier values, so it needs its own issue).

Reads the 20% loan samples in $LOANSIGHT_DATA (default ~/fannie_raw). About 3 minutes, 12 GB:

    .venv/bin/python risk/analysis/tier_order_r2.py | tee risk/analysis/tier_order_r2_results.txt
"""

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


# --- What separates risk inside tiers 1 and 2 -------------------------------------------------
rates(
    "Tier 1 by months behind and forbearance",
    {
        "60 days late, not in forbearance": "dq_now = 2 AND forb_now = 0",
        "60 days late, in forbearance": "dq_now = 2 AND forb_now = 1",
        "90-150 days late, in forbearance": "dq_now BETWEEN 3 AND 5 AND forb_now = 1",
        "180+ days late, in forbearance": "dq_now >= 6 AND forb_now = 1",
    },
    "tier = 1",
)
rates(
    "Tier 2 by late months in the last 12",
    {
        "1 (this month only)": "late_12m = 1",
        "2": "late_12m = 2",
        "3-5": "late_12m BETWEEN 3 AND 5",
        "6+": "late_12m >= 6",
    },
    "tier = 2",
)
rates(
    "Tiers 1 and 2 by credit score",
    {
        f"tier {k}, {name}": f"tier = {k} AND {cond}"
        for k in (1, 2)
        for name, cond in {
            "under 660": "score < 660",
            "660-719": "score BETWEEN 660 AND 719",
            "720-759": "score BETWEEN 720 AND 759",
            "760+": "score BETWEEN 760 AND 900",
        }.items()
    },
)
rates(
    "Tier 3 against tier 4 with 4+ late months",
    {
        "tier 3": "tier = 3",
        "tier 4, 4+ late months": "tier = 4 AND late_12m >= 4",
        "tier 4, 4+ late months, late last month": "tier = 4 AND late_12m >= 4 AND since_late = 1",
    },
)

# --- r2 candidates ---------------------------------------------------------------------------
TIE = "since_late, score, loan_id"  # score 9999 = missing, so last: the same order as rules.py
CANDIDATES = {
    1: {
        "r1": "",
        "t1_late": "-late_12m",
        "t1_depth": "-dq_now",
        "t1_noforb": "forb_now",
    },
    2: {
        "r1": "-forb_now",
        "t2_late": "-forb_now, -late_12m",
        "t2_late_first": "-late_12m, -forb_now",
        "t2_band": "-(CASE WHEN late_12m >= 6 THEN 4 WHEN late_12m >= 3 THEN 3 ELSE late_12m END), -forb_now",
    },
    3: {
        "r1": "",
        "t3_forb": "-forb_now",
        "t3_late": "-late_12m",
    },
    4: {
        "r1": "-late_12m",
        "t4_recent": "since_late, -late_12m",
        "t4_lastmonth": "-(since_late = 1)::INT, -late_12m",
    },
}
SELECT_YEARS = (2021, 2022, 2023)
FRACS = (0.10, 0.25)


def keyed(prefix: str) -> str:
    return f"{prefix}, {TIE}" if prefix else TIE


def tier_tops(tier: int, prefix: str) -> pd.DataFrame:
    """Defaults in the top 10% and 25% of one tier, per release."""
    return con.execute(f"""
        WITH r AS (SELECT s, yr, y,
            row_number() OVER (PARTITION BY s ORDER BY {keyed(prefix)}) AS rk,
            count(*) OVER (PARTITION BY s) AS n FROM g WHERE tier = {tier})
        SELECT s, yr, sum(CASE WHEN rk <= 0.10 * n THEN y ELSE 0 END)::INT AS top10,
                      sum(CASE WHEN rk <= 0.25 * n THEN y ELSE 0 END)::INT AS top25
        FROM r GROUP BY s, yr ORDER BY s""").df()


# Dead keys: in tiers 1 and 2 every loan was last late this month.
dead = con.execute(
    "SELECT tier, min(since_late), max(since_late) FROM g WHERE tier IN (1, 2) GROUP BY tier ORDER BY tier"
).fetchall()
print("\n=== since_late in tiers 1 and 2 (min, max) ===")
for t_, lo, hi in dead:
    print(f"  tier {t_}: {lo} to {hi}")

chosen: dict[int, str] = {}
per_release: dict[tuple[int, str], pd.DataFrame] = {}
for tier, cands in CANDIDATES.items():
    res = {name: tier_tops(tier, pre) for name, pre in cands.items()}
    for name, df in res.items():
        per_release[(tier, name)] = df
    base = res["r1"]
    sel = base.yr.isin(SELECT_YEARS)
    print(f"\n=== Tier {tier}: defaults in the top 10% / top 25%, by release ===")
    wide = pd.DataFrame({"release": base.s.map(label)})
    for name, df in res.items():
        wide[name] = df.top10.astype(str) + " / " + df.top25.astype(str)
    print(wide.to_string(index=False))
    summary = []
    for name, df in res.items():
        if name == "r1":
            continue
        summary.append(
            {
                "candidate": name,
                "sel top10": int(df.top10[sel].sum()),
                "r1 sel top10": int(base.top10[sel].sum()),
                "sel wins": int((df.top10[sel] > base.top10[sel]).sum()),
                "of": int(sel.sum()),
                "sel top25": int(df.top25[sel].sum()),
                "r1 sel top25": int(base.top25[sel].sum()),
                "check top10": int(df.top10[~sel].sum()),
                "r1 check top10": int(base.top10[~sel].sum()),
                "check wins": int((df.top10[~sel] > base.top10[~sel]).sum()),
                "of ": int((~sel).sum()),
            }
        )
    sm = pd.DataFrame(summary)
    print(f"\nTier {tier} summary:")
    print(sm.to_string(index=False))
    best = sm.sort_values("sel top10", ascending=False).iloc[0]
    ok_a = best["sel wins"] >= 9
    ok_b = best["sel top25"] >= best["r1 sel top25"]
    ok_c = best["check wins"] >= 5
    adopt = bool(ok_a and ok_b and ok_c)
    chosen[tier] = best.candidate if adopt else "r1"
    ok = {True: "ok", False: "FAILS"}
    print(
        f"Tier {tier}: best on selection = {best.candidate}; "
        f"(a) {best['sel wins']} of 12 wins {ok[ok_a]}, "
        f"(b) top 25% {best['sel top25']} vs {best['r1 sel top25']} {ok[ok_b]}, "
        f"(c) {best['check wins']} of 6 check wins {ok[ok_c]} -> tier {tier} uses {chosen[tier]}"
    )

print("\n=== r2 (fixed by the rule above) ===")
for tier in CANDIDATES:
    print(f"  tier {tier}: {chosen[tier]}  ({CANDIDATES[tier][chosen[tier]] or 'no prefix'}, then {TIE})")

# Reported: the 14 releases of the within-tier v2 test, top 10% of each tier.
V2_RELEASES = [s for s in RELEASES if s >= 2022 * 12 + 3]
print("\n=== 14 releases March 2022 - June 2025, top 10% of each tier: r1 against r2 ===")
for tier in CANDIDATES:
    a = per_release[(tier, "r1")]
    b = per_release[(tier, chosen[tier])]
    m = a.s.isin(V2_RELEASES)
    wins = int((b.top10[m] > a.top10[m]).sum())
    print(
        f"  tier {tier}: r1 {int(a.top10[m].sum())}, r2 {int(b.top10[m].sum())} "
        f"({100 * (b.top10[m].sum() / a.top10[m].sum() - 1):+.1f}%), r2 ahead in {wins} of {int(m.sum())}"
    )


# Reported: whole list, tier order then the order inside each tier.
def whole_order(choice: dict[int, str], tier_expr: str = "tier") -> str:
    """Tier first, then each tier's keys (one CASE per key, so tiers don't mix), then the tie-breaks."""
    cases = [
        f"CASE WHEN tier = {t} THEN {key.strip()} END"
        for t, c in choice.items()
        for key in CANDIDATES[t][c].split(",")
        if key.strip()
    ]
    return ", ".join([tier_expr, *cases, TIE])


BOUNDARY = (
    "CASE WHEN tier = 4 AND late_12m >= 4 AND since_late = 1 THEN 2.5 WHEN tier = 3 THEN 3 ELSE tier END"
)
orders = {
    "r1": whole_order(dict.fromkeys(CANDIDATES, "r1")),
    "r2": whole_order(chosen),
    "r2 + boundary": whole_order(chosen, BOUNDARY),
}
print("\n=== Whole list: defaults in the first X%, 18 releases summed ===")
rows = []
for name, order in orders.items():
    df = con.execute(f"""
        WITH r AS (SELECT s, y, row_number() OVER (PARTITION BY s ORDER BY {order}) AS rk,
                   count(*) OVER (PARTITION BY s) AS n FROM g WHERE r9)
        SELECT sum(CASE WHEN rk <= 0.05 * n THEN y ELSE 0 END)::INT AS "5%",
               sum(CASE WHEN rk <= 0.10 * n THEN y ELSE 0 END)::INT AS "10%",
               sum(CASE WHEN rk <= 0.25 * n THEN y ELSE 0 END)::INT AS "25%",
               sum(CASE WHEN rk <= 0.50 * n THEN y ELSE 0 END)::INT AS "50%" FROM r""").df()
    df.insert(0, "order", name)
    rows.append(df)
print(pd.concat(rows).to_string(index=False))
print(f"({time.time() - t0:.0f}s)")
