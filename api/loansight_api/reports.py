"""What ``/portfolio/summary`` and ``/fairness`` return, read from the serving file (issue P2).

``portfolio_summary`` has one row per release × acquisition year × state × metro × servicer; a group here
adds its rows up. Its probability percentiles can't be added up, so they are computed again from the group's
payment-trouble loans with the same ``quantile_cont``. ``fairness_report`` rows are returned as stored.
"""

from __future__ import annotations

from typing import Any

from loansight_api.lists import GROUPS, LIST_FROM, records
from loansight_api.models import (
    FairnessReport,
    FairnessRow,
    MetroDenialRow,
    MetroDenialsReport,
    OutcomeStatus,
    PortfolioRow,
    PortfolioSummary,
)
from loansight_common.releases import parse_release
from loansight_common.schemas import SCOPES, SERVING_TABLES, SIDES, TIERS

PORTFOLIO = SERVING_TABLES["portfolio_summary"].name
FAIRNESS = SERVING_TABLES["fairness_report"].name
METRO = SERVING_TABLES["metro_denials"].name
PERCENTILES = (0.5, 0.9, 0.99)  # pd_p50, pd_p90, pd_p99
TOTALS = "All"  # PortfolioSummary.totals.group


def _status(cur: Any, release: str, live_release: str) -> OutcomeStatus:
    """The release's outcome status, as ``/releases`` gives it: ``unknown`` for the live release."""
    if release == live_release:
        return "unknown"
    open_window = cur.execute(
        f"SELECT bool_or(outcome_status = 'so_far') FROM {PORTFOLIO} WHERE release_month = ?",  # noqa: S608
        [parse_release(release)],
    ).fetchone()[0]
    return "complete" if open_window is False else "so_far"


def _percentiles(cur: Any, expr: str, release: str, where: str, params: list[Any]) -> dict[str, list]:
    """Per group: pd_p50, pd_p90 and pd_p99 of its payment-trouble loans (None when none was scored)."""
    out = {}
    for group, q in cur.execute(
        f"""SELECT {expr}, quantile_cont(w.pd_calibrated, {list(PERCENTILES)})
            FROM {LIST_FROM} WHERE w.release_month = ?{where} GROUP BY 1""",  # noqa: S608
        [parse_release(release), *params],
    ).fetchall():
        out[str(group)] = q or [None] * len(PERCENTILES)
    return out


def read_portfolio(
    cur: Any,
    release: str,
    live_release: str,
    group_by: str,
    acq_year: int | None,
    state: str | None,
    servicer: str | None = None,
) -> PortfolioSummary:
    """Totals and one row per group (``acq_year``, ``state``, ``msa`` or ``servicer``) of the loans
    matching the filters, groups in ascending order."""
    where, params, list_where, list_params = "", [], "", []
    if acq_year is not None:
        where += " AND acquisition_year = ?"
        params.append(acq_year)
        list_where += f" AND {GROUPS['acq_year'][0]} = ?"
        list_params.append(str(acq_year))
    if state is not None:
        where += " AND property_state = ?"
        params.append(state)
        list_where += f" AND {GROUPS['state'][0]} = ?"
        list_params.append(state)
    if servicer is not None:
        where += " AND servicer = ?"
        params.append(servicer)
        list_where += f" AND {GROUPS['servicer'][0]} = ?"
        list_params.append(servicer)

    status = _status(cur, release, live_release)
    list_expr, portfolio_expr, _ = GROUPS[group_by]
    pds = _percentiles(cur, list_expr, release, list_where, list_params)
    pds[TOTALS] = _percentiles(cur, f"'{TOTALS}'", release, list_where, list_params).get(
        TOTALS, [None] * len(PERCENTILES)
    )
    tiers = ", ".join(f"sum(loans_by_tier[{t}])" for t in TIERS)

    def rows(expr: str) -> list[PortfolioRow]:
        out = []
        for group, active, upb, trouble, defaults, *by_tier in cur.execute(
            f"""SELECT {expr}, sum(active_loans), sum(total_upb), sum(trouble_loans),
                       sum(defaults_next_12m), {tiers}
                FROM {PORTFOLIO} WHERE release_month = ?{where} GROUP BY 1 ORDER BY 1""",  # noqa: S608
            [parse_release(release), *params],
        ).fetchall():
            p50, p90, p99 = pds.get(str(group), [None] * len(PERCENTILES))
            out.append(
                PortfolioRow(
                    group=str(group),
                    active_loans=int(active),
                    total_upb=float(upb),
                    trouble_loans=int(trouble),
                    loans_by_tier={str(t): int(n) for t, n in zip(TIERS, by_tier, strict=True)},
                    defaults_next_12m=None if defaults is None else int(defaults),
                    default_rate=None if defaults is None else int(defaults) / int(active),
                    outcome_status=status,
                    pd_p50=p50,
                    pd_p90=p90,
                    pd_p99=p99,
                )
            )
        return out

    totals = rows(f"'{TOTALS}'")
    if not totals:  # no active loans match the filters
        totals = [
            PortfolioRow(
                group=TOTALS,
                active_loans=0,
                total_upb=0.0,
                trouble_loans=0,
                loans_by_tier={str(t): 0 for t in TIERS},
                defaults_next_12m=None,
                default_rate=None,
                outcome_status=status,
                pd_p50=None,
                pd_p90=None,
                pd_p99=None,
            )
        ]
    return PortfolioSummary(release=release, totals=totals[0], groups=rows(portfolio_expr))


def read_metro_denials(cur: Any, release: str) -> MetroDenialsReport:
    """The release's ``metro_denials`` rows: one per HMDA metro, by code."""
    found = records(
        cur,
        f"""SELECT hmda_year, msa, applications, denials, denial_rate, minority, minority_denials,
                   minority_denial_rate, age62, age62_denials, age62_denial_rate
            FROM {METRO} WHERE release_month = ? ORDER BY msa""",  # noqa: S608
        [parse_release(release)],
    )
    return MetroDenialsReport(release=release, rows=[MetroDenialRow(**r) for r in found])


def read_fairness(cur: Any, release: str, live_release: str, group_type: str) -> FairnessReport:
    """The release's ``fairness_report`` rows for one grouping: the list's rows, then the queues';
    states in code order, HMDA groups above_median then at_or_below_median."""
    month = parse_release(release)
    found = records(
        cur,
        f"""SELECT * EXCLUDE (release_month, hmda_year) FROM {FAIRNESS}
            WHERE release_month = ? AND group_type = ?""",  # noqa: S608
        [month, group_type],
    )
    found.sort(
        key=lambda r: (
            SCOPES.index(r["scope"]),
            SIDES.index(r["group_value"]) if r["group_value"] in SIDES else len(SIDES),
            r["group_value"],
        )
    )
    if release == live_release:
        for r in found:
            r["outcome_status"] = "unknown"
    report = FairnessReport(release=release, rows=[FairnessRow(**r) for r in found])
    hmda_year = cur.execute(
        f"SELECT max(hmda_year) FROM {FAIRNESS} WHERE release_month = ?",  # noqa: S608
        [month],
    ).fetchone()[0]
    if hmda_year is not None:  # the HMDA year the release's bands use
        report.hmda_year = int(hmda_year)
    return report
