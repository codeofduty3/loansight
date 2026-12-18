"""DuckDB SQL for the serving-only tables (docs/data.md, Serving file).

One definition for the tables that exist only in the serving file: ``listed_loans``,
``loan_history``, ``portfolio_summary``, ``code_labels`` and ``loan_index``. The pipeline's
``export_serving`` task runs these over the real gold and silver data; the fixture build
(``tests/fixtures/build_fixture.py``) covers the same shapes over its sample.

Every function takes table or view names and returns a SELECT, like ``risk/``'s ``*_sql``
functions, so the caller decides where the data comes from. Two source shapes are expected:

- gold tables as in ``schemas.py`` (``loan_snapshots``, ``loan_flags``, ``loan_outcomes``,
  ``loan_scores``, ``watchlist``);
- ``performance``: one row per loan and month with ``loan_id``, ``month``, ``months_delinquent``,
  ``in_forbearance`` (bool), ``modified`` (bool), ``current_upb``, ``current_interest_rate``,
  ``zero_balance_code``, ``zero_balance_date`` and ``acquisition_quarter``. In the pipeline this is
  a view over ``silver/fannie_performance`` joined to origination for the quarter; the fixture
  derives the same shape from its sampled history.

``served`` is a table or view with one ``release_month`` DATE row per served release;
``live`` is the live release as ``DATE 'YYYY-MM-01'`` SQL text. Outcome columns are nulled at the
live release: its 12-month window has only begun (docs/data.md, Serving file).
"""

from __future__ import annotations

from loansight_common.schemas import LISTED_LOANS, REVIEW_QUEUE_SIZE, SERVICER_NOT_REPORTED, ColType

# The Risk Explainer's typical values (typical_values): every numeric column of listed_loans
# except these. The tier has its own item in an explanation, and pd_calibrated is the probability.
TYPICAL_NOT_COMPARED = frozenset({"tier", "pd_calibrated"})
# A percentile of one loan is that loan's value: no typical value below two loans on the list.
TYPICAL_MIN_LOANS = 2
TYPICAL_FEATURES = tuple(
    c.name
    for c in LISTED_LOANS.columns
    if c.type in (ColType.INT, ColType.DECIMAL) and c.name not in TYPICAL_NOT_COMPARED
)

# Why a loan left the book (performance field 44).
DEFAULT_CODES = ("02", "03", "09", "15")
PREPAID_CODE = "01"

# Text the app shows for Fannie Mae's codes: the code_labels serving table.
CODE_LABELS: dict[str, dict[str, str]] = {
    "channel": {"R": "Retail", "C": "Correspondent", "B": "Broker"},
    "loan_purpose": {
        "P": "Purchase",
        "C": "Cash-out refinance",
        "R": "No cash-out refinance",
        "U": "Refinance, not specified",
    },
    "property_type": {
        "SF": "Single-family",
        "CO": "Condominium",
        "CP": "Co-operative",
        "MH": "Manufactured housing",
        "PU": "Planned unit development",
    },
    "occupancy_status": {
        "P": "Principal residence",
        "S": "Second home",
        "I": "Investment property",
        "U": "Unknown",
    },
    "first_time_homebuyer": {"Y": "Yes", "N": "No", "U": "Unknown"},
    "special_eligibility": {
        "H": "HomeReady",
        "F": "HFA Preferred",
        "R": "RefiNow",
        "O": "Other",
        "7": "None",
    },
    "amortization_type": {"FRM": "Fixed rate", "ARM": "Adjustable rate"},
    "prepayment_penalty": {"Y": "Yes", "N": "No"},
}

CODE_LABEL_ROWS: list[tuple[str, str, str]] = [
    (field, code, label) for field, codes in CODE_LABELS.items() for code, label in codes.items()
]


def _sql_list(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


def _live_outcome(snap: str, out: str, live: str) -> str:
    """``outcome`` and ``outcome_status``. Gold has no loan_outcomes partition for the live release
    (gold_fannie_mae.py writes outcomes for the four releases before t), so outcomes are a LEFT JOIN
    and the live release's window, not yet begun, reads ``active`` / ``so_far``. At any other
    release a missing outcome stays null, and check_duckdb fails the file on it."""
    return (
        f"CASE WHEN {snap}.release_month = {live} THEN coalesce({out}.outcome, 'active') "
        f"ELSE {out}.outcome END AS outcome, "
        f"CASE WHEN {snap}.release_month = {live} THEN coalesce({out}.outcome_status, 'so_far') "
        f"ELSE {out}.outcome_status END AS outcome_status"
    )


def listed_loans_sql(
    watchlist: str, snapshots: str, flags: str, outcomes: str, scores: str, served: str, live: str
) -> str:
    """One wide row per listed loan and served release: the list screen's single SELECT."""
    return f"""
        SELECT s.*, f.r1_30dpd, f.r2_60dpd, f.r3_late_12m, f.r4_forbearance_6m, f.payment_trouble,
               f.tier, f.tier_reason,
               sc.pd_calibrated, sc.top_drivers,
               CASE WHEN s.release_month = {live} THEN NULL ELSE o.default_next_12m END AS default_next_12m,
               {_live_outcome("s", "o", live)}
        FROM {watchlist} w
        JOIN {snapshots} s USING (loan_id, release_month)
        JOIN {flags} f USING (loan_id, release_month)
        LEFT JOIN {outcomes} o USING (loan_id, release_month)
        LEFT JOIN {scores} sc USING (loan_id, release_month)
        WHERE w.release_month IN (SELECT release_month FROM {served})"""  # noqa: S608 - table names, not user input


def typical_values_sql(listed_loans: str) -> str:
    """The ``typical_values`` table: for each release and numeric feature of the list, how many loans
    have a value and the 25th, 50th and 75th percentile of that value.

    One SELECT per feature, joined with UNION ALL, so each aggregate holds one column at a time. The
    single query over every column ran out of the explainer's 256 MB DuckDB limit on staging (Dec 16,
    2026). Built at export, so the API reads these few rows instead of aggregating listed_loans per
    request. Column names come from ``common/`` only, never from a request."""
    parts = [
        f"SELECT release_month, '{f}' AS feature, count({f}) AS n, "  # noqa: S608 - names from common/
        f"quantile_cont({f}, 0.25) AS p25, quantile_cont({f}, 0.5) AS median, "
        f"quantile_cont({f}, 0.75) AS p75 FROM {listed_loans} GROUP BY release_month "
        f"HAVING count({f}) >= {TYPICAL_MIN_LOANS}"
        for f in TYPICAL_FEATURES
    ]
    return " UNION ALL ".join(parts)


def queue_results_sql(watchlist: str, listed_loans: str, queue_size: int = REVIEW_QUEUE_SIZE) -> str:
    """The ``queue_results`` table: one row per release and tier, with each order's defaults in the
    tier's first ``queue_size`` loans. The chosen order is ``rank_in_tier`` and the rule's is
    ``rule_rank_in_tier``; the model's is ``pd_calibrated`` highest first, ties by ``loan_id``. A
    release is ``complete`` when every tier's outcomes are complete. Counts every loan on the list,
    the 20% development sample included (the Releases and model page, not decision rule 0)."""
    n = int(queue_size)
    return f"""
        WITH j AS (
            SELECT w.release_month, w.tier, w.order_source, w.rank_in_tier, w.rule_rank_in_tier,
                   w.pd_calibrated, l.default_next_12m AS d, l.outcome_status,
                   row_number() OVER (PARTITION BY w.release_month, w.tier
                                      ORDER BY w.pd_calibrated DESC, w.loan_id) AS model_rank
            FROM {watchlist} w LEFT JOIN {listed_loans} l USING (loan_id, release_month)),
        t AS (
            SELECT release_month, tier, min(order_source) AS order_source, count(*) AS trouble_loans,
                   count(*) FILTER (d) AS defaults,
                   count(*) FILTER (d AND rank_in_tier <= {n}) AS defaults_chosen,
                   count(*) FILTER (d AND rule_rank_in_tier <= {n}) AS defaults_rule,
                   CASE WHEN count(pd_calibrated) = count(*)
                        THEN count(*) FILTER (d AND model_rank <= {n}) END AS defaults_model,
                   bool_and(outcome_status IS NOT DISTINCT FROM 'complete' AND d IS NOT NULL) AS done
            FROM j GROUP BY release_month, tier)
        SELECT release_month, tier, order_source, trouble_loans, defaults, defaults_chosen, defaults_rule,
               defaults_model, bool_and(done) OVER (PARTITION BY release_month) AS complete
        FROM t"""  # noqa: S608 - table names, not user input


def loan_history_sql(listed_loans: str, performance: str) -> str:
    """Monthly payment history for every listed loan, from 36 months before its first listing."""
    return f"""
        WITH first_listed AS (
            SELECT loan_id, min(release_month) AS first_release FROM {listed_loans} GROUP BY 1
        )
        SELECT h.loan_id, h.month, h.months_delinquent, h.in_forbearance,
               coalesce(h.modified, false) AS modified, h.current_upb, h.current_interest_rate
        FROM {performance} h JOIN first_listed f USING (loan_id)
        WHERE h.month > f.first_release - INTERVAL 36 MONTH"""  # noqa: S608 - table names, not user input


def portfolio_summary_sql(
    snapshots: str, flags: str, outcomes: str, scores: str, watchlist: str, served: str, live: str
) -> str:
    """Counts and balances per release, acquisition year, state and metro: the overview page."""
    return f"""
        SELECT s.release_month,
               CAST(left(s.acquisition_quarter, 4) AS BIGINT) AS acquisition_year,
               s.property_state, s.msa,
               coalesce(s.servicer, '{SERVICER_NOT_REPORTED}') AS servicer,
               count(*) AS active_loans,
               sum(coalesce(s.current_upb, 0)) AS total_upb,
               count(w.loan_id) AS trouble_loans,
               [count(*) FILTER (WHERE f.tier = 1), count(*) FILTER (WHERE f.tier = 2),
                count(*) FILTER (WHERE f.tier = 3), count(*) FILTER (WHERE f.tier = 4)] AS loans_by_tier,
               CASE WHEN s.release_month = {live} THEN NULL
                    ELSE count(*) FILTER (WHERE o.default_next_12m) END AS defaults_next_12m,
               CASE WHEN s.release_month = {live} THEN NULL
                    ELSE count(*) FILTER (WHERE o.default_next_12m) / count(*) END AS default_rate,
               CASE WHEN s.release_month = {live} THEN 'so_far' ELSE min(o.outcome_status) END
                   AS outcome_status,
               quantile_cont(sc.pd_calibrated, 0.5) AS pd_p50,
               quantile_cont(sc.pd_calibrated, 0.9) AS pd_p90,
               quantile_cont(sc.pd_calibrated, 0.99) AS pd_p99
        FROM {snapshots} s
        JOIN {flags} f USING (loan_id, release_month)
        LEFT JOIN {outcomes} o USING (loan_id, release_month)
        LEFT JOIN {scores} sc USING (loan_id, release_month)
        LEFT JOIN {watchlist} w USING (loan_id, release_month)
        WHERE s.release_month IN (SELECT release_month FROM {served})
        GROUP BY 1, 2, 3, 4, 5"""  # noqa: S608 - table names, not user input


def code_labels_sql() -> str:
    """The code_labels rows as literal VALUES."""
    rows = ", ".join(f"('{f}', '{c}', '{label}')" for f, c, label in CODE_LABEL_ROWS)
    return f"SELECT col0 AS field, col1 AS code, col2 AS label FROM (VALUES {rows})"  # noqa: S608


def loan_index_sql(snapshots: str, performance: str) -> str:
    """One row per loan that was ever snapshotted: where Find a loan starts.

    ``first_release``/``last_release`` come straight from ``loan_snapshots``. The outcome comes
    from the loan's last performance row: a zero-balance code decides it, and a loan still on the
    book 90+ days behind (and not in forbearance) counts as ``defaulted``, dated by the first month
    of that delinquency spell.
    """
    return f"""
        WITH span AS (
            SELECT loan_id, min(release_month) AS first_release, max(release_month) AS last_release
            FROM {snapshots} GROUP BY 1
        ),
        marked AS (
            SELECT *, (coalesce(months_delinquent, 0) >= 3 AND NOT coalesce(in_forbearance, false))
                       OR coalesce(zero_balance_code IN {_sql_list(DEFAULT_CODES)}, false) AS is_default
            FROM {performance}
        ),
        last_row AS (
            SELECT * FROM marked QUALIFY row_number() OVER (PARTITION BY loan_id ORDER BY month DESC) = 1
        ),
        spell AS (
            SELECT loan_id, max(month) FILTER (WHERE NOT is_default) AS last_ok FROM marked GROUP BY 1
        )
        SELECT l.loan_id, l.acquisition_quarter, s.first_release, s.last_release,
               CASE WHEN l.zero_balance_code IN {_sql_list(DEFAULT_CODES)}
                         OR (l.zero_balance_code IS NULL AND l.is_default) THEN 'defaulted'
                    WHEN l.zero_balance_code = '{PREPAID_CODE}' THEN 'prepaid'
                    WHEN l.zero_balance_code IS NOT NULL THEN 'other_exit'
                    ELSE 'active' END AS final_outcome,
               CASE WHEN l.zero_balance_code IS NOT NULL THEN coalesce(l.zero_balance_date, l.month)
                    WHEN l.is_default THEN
                        (SELECT min(m.month) FROM marked m
                          WHERE m.loan_id = l.loan_id AND m.is_default
                            AND m.month > coalesce(sp.last_ok, DATE '1900-01-01'))
               END AS outcome_month
        FROM last_row l
        JOIN span s USING (loan_id)
        JOIN spell sp USING (loan_id)"""  # noqa: S608 - table names, not user input


def metro_denials_sql(hmda: str, served: str) -> str:
    """``metro_denials``: each served release's HMDA year (the latest up to the year before its year,
    as in risk/fairness.py, ``HMDA_LAG_YEARS`` = 1), with that year's metro counts and rates.

    ``hmda`` is ``gold/hmda_context`` over every year; ``served`` has one ``release_month`` per release.
    """
    return f"""
        WITH yr AS (
            SELECT r.release_month,
                   (SELECT max(hmda_year) FROM {hmda}
                     WHERE hmda_year <= year(r.release_month) - 1) AS hmda_year
            FROM {served} r
        )
        SELECT yr.release_month, h.hmda_year, h.msa, h.applications, h.denials, h.denial_rate,
               h.minority, h.minority_denials, h.minority_denial_rate,
               h.age62, h.age62_denials, h.age62_denial_rate
        FROM yr JOIN {hmda} h ON h.hmda_year = yr.hmda_year"""  # noqa: S608 - table names, not user input
