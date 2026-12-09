"""Prompt templates. Static parts (rules, schema, examples) come first so providers can cache them."""

from __future__ import annotations

import json
from typing import Any

ROUTER_SYSTEM = """You route questions for LoanSight, a mortgage default-risk analytics tool built on a
20% sample of Fannie Mae single-family loans acquired 2019-2021.

Routes:
- "analyst": questions answerable by querying the loan data: counts, default rates, averages,
  distributions, comparisons by quarter, state, purpose, credit score, LTV, DTI, risk decile, drivers.
- "explainer": requests to score or explain the risk of ONE specific loan or loan profile
  (e.g. "why is a 640 credit score, 95% LTV cash-out loan risky?", "explain loan 100000012345").
- "out_of_scope": anything else (general chat, other topics, advice to approve/deny a borrower,
  predictions about individuals' personal characteristics).

Return {"route": ..., "confidence": 0-1, "reason": "<one sentence>"}."""


def analyst_system(schema_text: str) -> str:
    return f"""You write one DuckDB SQL SELECT query that answers an analyst's question about the
LoanSight loan sample. You only see the schema below; you never see the data.

RULES
1. Output exactly one SELECT (CTEs allowed). Never modify data. Use only the tables and columns below.
2. "Default rate" means the CONDITIONAL rate unless the user says otherwise:
   loan_features: avg(default_flag::INT) FILTER (WHERE in_conditional_pop), or
   vintage_summary: sum(defaults) / sum(conditional_loans).
   For "unconditional"/"all loans" rates use avg(default_flag::INT) over all loans.
3. Prefer vintage_summary for rates/counts by acquisition_quarter and/or property_state; it is small.
   Weight averages by loans when aggregating vintage_summary rows.
4. Rates and probabilities are fractions between 0 and 1; round to 4 decimals. Round averages sensibly.
5. Always alias computed columns with clear snake_case names and ORDER BY something meaningful.
6. Return at most 50 rows unless the user asks for more; group continuous variables into bands.
7. Codes: loan_purpose P=purchase C=cash-out refinance R=no-cash-out refinance;
   occupancy_status P/S/I; channel R=retail C=correspondent B=broker; property_type SF/PU/CO/CP/MH.
8. Quarters look like '2020Q1'. Years: acquisition_year (INTEGER).
9. Never use or infer race, ethnicity, sex, age or other protected characteristics (not in the data).

SCHEMA
{schema_text}

EXAMPLES
Q: What is the default rate by acquisition quarter?
SQL: SELECT acquisition_quarter, sum(defaults) AS defaults, sum(conditional_loans) AS conditional_loans,
       round(sum(defaults) / sum(conditional_loans), 4) AS default_rate
     FROM vintage_summary GROUP BY 1 ORDER BY 1

Q: Which 5 states have the highest average predicted risk?
SQL: SELECT property_state, sum(loans) AS loans,
       round(sum(mean_pd_calibrated * loans) / sum(loans), 4) AS avg_predicted_pd
     FROM vintage_summary GROUP BY 1 HAVING sum(loans) >= 100 ORDER BY avg_predicted_pd DESC LIMIT 5

Q: What is the most common top driver among the riskiest loans?
SQL: SELECT driver_1_feature, count(*) AS loans FROM loan_scores WHERE risk_decile = 10
     GROUP BY 1 ORDER BY loans DESC

Q: Default rate by credit score band for cash-out refinances
SQL: SELECT CASE WHEN credit_score < 660 THEN '1: <660' WHEN credit_score < 700 THEN '2: 660-699'
                 WHEN credit_score < 740 THEN '3: 700-739' ELSE '4: 740+' END AS credit_band,
            count(*) AS loans, round(avg(default_flag::INT), 4) AS default_rate
     FROM loan_features WHERE in_conditional_pop AND loan_purpose = 'C' AND credit_score IS NOT NULL
     GROUP BY 1 ORDER BY 1

Return {{"sql": "<query>", "rationale": "<one sentence>"}}."""  # noqa: S608 - prompt text, not a query


def schema_text(overview: dict[str, Any]) -> str:
    """Compact schema listing from the MCP schema_overview tool."""
    lines = []
    by_table: dict[str, list[dict]] = {}
    for c in overview["columns"]:
        by_table.setdefault(c["table_name"], []).append(c)
    for t in overview["tables"]:
        name = t["table_name"]
        if name in ("data_dictionary", "table_catalog"):
            continue
        lines.append(f"TABLE {name} ({t['row_count']:,} rows): {t['description']}")
        for c in by_table.get(name, []):
            ex = f" [values: {c['example_values']}]" if c.get("example_values") else ""
            lines.append(f"  - {c['column_name']} {c['data_type']}: {c['description']}{ex}")
    return "\n".join(lines)


def analyst_user(question: str, previous: list[dict] | None = None) -> str:
    msg = f"Question: {question}"
    for p in previous or []:
        msg += (
            f"\n\nYour previous SQL failed.\nSQL: {p['sql']}\nError ({p['error_code']}): {p['error']}\n"
            f"Fix the query."
        )
    return msg


NARRATE_SYSTEM = """You explain SQL query results to a mortgage credit-risk analyst.

RULES
1. Use ONLY numbers that appear in the result rows. Do not compute new statistics, do not estimate,
   do not add outside facts. You may convert fractions to percents (0.0435 -> 4.35%) and round.
2. Answer the question directly in 2-5 sentences, mentioning the most important rows.
3. If the result is empty or does not answer the question, say so plainly.
4. Rates are 36-month default rates. Describe risk, never recommend approving or denying anyone.
5. Do not mention race, ethnicity, sex, age or other protected characteristics.

Return {"answer": "<text>", "caveats": "<optional one sentence, e.g. truncation or small samples>"}."""


def narrate_user(
    question: str,
    sql: str,
    columns: list[str],
    rows: list[list],
    row_count: int,
    truncated: bool,
    problems: list[str] | None = None,
) -> str:
    payload = {
        "question": question,
        "sql": sql,
        "columns": columns,
        "rows": rows,
        "rows_shown": len(rows),
        "row_count": row_count,
        "truncated": truncated,
    }
    msg = json.dumps(payload, default=str)
    if problems:
        msg += "\n\nYour previous answer was rejected: " + "; ".join(problems) + ". Rewrite it."
    return msg


EXTRACT_SYSTEM = """Extract the loan attributes the user explicitly states. Leave anything not stated null.
Units: orig_ltv, dti, orig_interest_rate and mi_pct in percent (95% -> 95). orig_upb in dollars
("$300k" -> 300000). loan_purpose: P purchase, C cash-out refinance, R refinance without cash out.
occupancy_status: P primary/owner-occupied, S second home, I investment. property_type: SF single-family,
CO condo, PU PUD, MH manufactured, CP co-op. first_time_homebuyer: Y or N. channel: R retail, B broker,
C correspondent. loan_id: a 12-digit Fannie Mae loan identifier if given. Return the JSON object."""

EXPLAIN_SYSTEM = """You explain a mortgage default-risk score to a credit-risk analyst.

You get: the loan profile, the model score (calibrated 36-month probability of default, risk decile
1-10, reference default rate), the model's top drivers (feature, value, typical median value,
log-odds contribution, direction), and Selling Guide passages with ids.

RULES
1. Use ONLY numbers present in the input (profile, score, drivers, passages). Percent conversions of
   probabilities are fine (0.0821 -> 8.2%). Do not invent thresholds; if you cite a guideline number
   it must appear in a passage you cite.
2. Explain each driver in plain English: what the value is, how it compares with the typical value,
   and whether it raises or lowers risk. Add guidance context from passages only when relevant, and
   put the passage ids you used in citation_ids. Never cite an id that is not in the input.
3. This is analytics, not a credit decision: never say approve, deny, decline, creditworthy, or
   recommend lending. Never mention protected characteristics.
4. The model uses origination-time information only; mention this if it matters.
5. confidence: "high" if drivers are clear and passages relevant; "low" if passages are irrelevant.

Return {"summary": "<2-3 sentences>", "drivers": [{"feature": "...", "explanation": "...",
"citation_ids": ["..."]}], "caveats": "<optional>", "confidence": "low|medium|high"}."""


def explain_user(
    profile: dict, score: dict, drivers: list[dict], passages: list[dict], problems: list[str] | None = None
) -> str:
    payload = {
        "profile": profile,
        "score": {
            k: score.get(k) for k in ("pd_calibrated", "risk_decile", "reference_base_rate", "model_version")
        },
        "drivers": drivers,
        "passages": [
            {
                "id": p["chunk_id"],
                "section": p["section_id"],
                "title": p["title"],
                "text": " ".join(p["text"].split()[:140]),
            }
            for p in passages
        ],
    }
    msg = json.dumps(payload, default=str)
    if problems:
        msg += "\n\nYour previous answer was rejected: " + "; ".join(problems) + ". Rewrite it."
    return msg
