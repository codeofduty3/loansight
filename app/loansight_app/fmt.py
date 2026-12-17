"""Plain-words labels and table shaping for the pages. No Streamlit here, so it is unit-tested."""

from __future__ import annotations

import calendar
import math
from datetime import date
from html import escape
from typing import Any
from urllib.parse import urlencode

import pandas as pd

TIERS = (1, 2, 3, 4)

# What puts a loan in each tier (risk/loansight_risk/rules.py, TIER).
TIER_LABELS = {
    1: "60+ days late now",
    2: "30 days late now",
    3: "In forbearance now or in the last 6 months",
    4: "Current now, late in the last 12 months",
}

# How each tier is ordered by the rule (docs/api/openapi.yaml, GET /watchlist) or by the model.
RULE_ORDER = {
    1: "most months behind first",
    2: "in forbearance first, then most late months in the last 12",
    3: "most recent late payment first",
    4: "most late months in the last 12 first",
}
MODEL_ORDER = "highest probability of default first"

CHANGE_LABELS = {
    "new": "New",
    "moved_up": "Moved up the list",
    "moved_down": "Moved down the list",
    "same": "Same place",
}
FROM_LABELS = {"not_listed": "Not on the list", **{f"tier_{t}": f"Tier {t}" for t in TIERS}}
TO_LABELS = {
    **{f"tier_{t}": f"Tier {t}" for t in TIERS},
    "off_list": "Off the list, still paying",
    "defaulted": "Defaulted",
    "exited": "Paid off or left",
}
OUTCOME_LABELS = {
    "defaulted": "Defaulted",
    "prepaid": "Paid off",
    "other_exit": "Left the book",
    "active": "Still paying",
}
OUTCOME_STATUS_LABELS = {
    "unknown": "Unknown (live release)",
    "so_far": "So far (window still open)",
    "complete": "Complete",
}
DECISION_LABELS = {"confirm": "Confirmed", "dismiss": "Dismissed"}

# Plain words for the loan_snapshots columns a driver can name, used when the API sends no `label`.
FEATURE_LABELS = {
    "credit_score": "Credit score",
    "dti": "DTI",
    "orig_ltv": "LTV",
    "orig_cltv": "CLTV",
    "orig_interest_rate": "Original rate",
    "orig_upb": "Original balance",
    "num_borrowers": "Number of borrowers",
    "has_co_borrower": "Co-borrower",
    "mi_pct": "Mortgage insurance",
    "months_delinquent_now": "Months late now",
    "late_months_6m": "Late months, last 6",
    "late_months_12m": "Late months, last 12",
    "months_since_last_late": "Months since last late",
    "in_forbearance_now": "In forbearance now",
    "forbearance_6m": "Forbearance, last 6 months",
    "months_since_forbearance": "Months since forbearance",
    "forb_months_12m": "Forbearance months, last 12",
    "modified": "Modified",
    "loan_age": "Loan age",
    "rate_change": "Rate change",
    "current_upb": "Balance",
    "consec_late": "Months late in a row",
    "worst_dq_12m": "Worst delinquency, last 12",
    "cures_36m": "Cures, last 36 months",
}


def driver_name(driver: dict) -> str:
    """The API's label, else plain words for the feature."""
    feature = driver["feature"]
    return driver.get("label") or FEATURE_LABELS.get(feature, feature.replace("_", " ").capitalize())


LOAN_PAGE = "loan"  # url_path of the loan-detail page (Home.py)


def loan_url(loan_id: str, release: str | None) -> str:
    """Relative link to a loan's detail page at a release, as the loan tables show it."""
    params = {"loan_id": loan_id, **({"release": release} if release else {})}
    return f"{LOAN_PAGE}?{urlencode(params)}"


def release_label(release: str | None) -> str:
    """``2026-06`` → ``June 2026``."""
    if not release:
        return "—"
    year, month = release.split("-")[:2]
    return f"{calendar.month_name[int(month)]} {year}"


def month_label(value: str | None) -> str:
    """An ISO date (a month's first day) → ``Jun 2026``; ``—`` when empty."""
    if not value:
        return "—"
    d = date.fromisoformat(str(value)[:10])
    return f"{calendar.month_abbr[d.month]} {d.year}"


def pct(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def order_text(tier: int, source: str | None) -> str:
    """What orders a tier, for a caption: ``Ordered by the rule: most months behind first``."""
    if source == "model":
        return f"Ordered by the model: {MODEL_ORDER}"
    return f"Ordered by the rule: {RULE_ORDER[tier]}"


def order_short(source: str | None) -> str:
    return "Model order" if source == "model" else "Rule order"


def odds_change_pct(contribution: float) -> int:
    """The change in the odds of default a driver causes, in whole percent, against a loan at the model's
    average for the feature: (exp(contribution) − 1) × 100. Computed from the unrounded contribution."""
    return round((math.exp(contribution) - 1) * 100)


# A bar stops at this many percent, so one very large change doesn't flatten the others.
# Its label keeps the true value.
BAR_CAP_PCT = 300


def driver_chart_rows(drivers: list[dict] | None) -> pd.DataFrame:
    """One row per driver for the drivers chart: its name, the change in the odds of default in percent (the
    label), the bar length (that change, capped at ±BAR_CAP_PCT), and whether it raises or lowers risk.
    Readers see percentages, never the log-odds contribution."""
    rows = []
    for d in drivers or []:
        change = odds_change_pct(d["contribution"])
        rows.append(
            {
                "Driver": driver_name(d),
                "Change in odds": change,
                "Bar": max(-BAR_CAP_PCT, min(BAR_CAP_PCT, change)),
                "Direction": "raises risk" if d["contribution"] > 0 else "lowers risk",
            }
        )
    return pd.DataFrame(rows, columns=["Driver", "Change in odds", "Bar", "Direction"])


def driver_text(drivers: list[dict] | None) -> str:
    """Top drivers as one line, ``DTI 49% ↑ · Credit score 641 ↑``; arrows show the direction."""
    if not drivers:
        return ""
    parts = []
    for d in drivers:
        arrow = "↑" if d.get("contribution", 0) > 0 else "↓"
        parts.append(f"{driver_name(d)} {arrow}")
    return " · ".join(parts)


def outcome_text(outcome: dict | None) -> str:
    """``Defaulted (Mar 2026)``, ``Still paying (so far)``; ``—`` for the live release."""
    if not outcome or not outcome.get("outcome"):
        return "—"
    text = OUTCOME_LABELS.get(outcome["outcome"], outcome["outcome"])
    if outcome.get("outcome_month"):
        text += f" ({month_label(outcome['outcome_month'])})"
    elif outcome.get("outcome_status") == "so_far":
        text += " (so far)"
    return text


# The headline counts above the movement table, in the order the page shows them.
MOVEMENT_HEADLINES = {
    "new": ("New to the list", "Not on the list at the previous release, on it now"),
    "worse": ("Moved to a worse tier", "Still on the list, in a lower-numbered tier (tier 1 is the worst)"),
    "better": ("Moved to a better tier", "Still on the list, in a higher-numbered tier"),
    "stayed": ("Stayed in the same tier", "On the list in the same tier at both releases"),
    "off_list": ("Recovered", "Off the list now and still paying"),
    "defaulted": ("Defaulted", "Defaulted since the previous release"),
    "exited": ("Paid off or left", "Paid off, or left the book another way, since the previous release"),
}


def movement_summary(movement: dict) -> dict[str, int]:
    """``list_movement`` cells → the headline counts in ``MOVEMENT_HEADLINES``."""
    counts = dict.fromkeys(MOVEMENT_HEADLINES, 0)
    for cell in movement.get("cells", []):
        src, dst, n = cell["from_status"], cell["to_status"], cell["loans"] or 0
        if dst in ("off_list", "defaulted", "exited"):
            if src != "not_listed":
                counts[dst] += n
        elif src == "not_listed":
            counts["new"] += n
        else:
            before, now = int(src.removeprefix("tier_")), int(dst.removeprefix("tier_"))
            counts["stayed" if now == before else "worse" if now < before else "better"] += n
    return counts


def movement_tooltip(src: str, dst: str, n: int, row_total: int, previous: str, now: str) -> str:
    """What one movement cell means, in a sentence (the cell's tooltip)."""
    if src == "not_listed":
        if not dst.startswith("tier_"):
            return f"Not counted: this table follows loans that were on the list at {previous}."
        if not n:
            return f"No loans that were off the list at {previous} joined tier {dst[-1]} by {now}."
        return (
            f"{n:,} loans that were not on the list at {previous} joined the list in tier {dst[-1]} at {now}."
        )
    before = int(src[-1])
    whose = f"the {row_total:,} loans in tier {before} at {previous}"
    if dst.startswith("tier_"):
        after = int(dst[-1])
        where = (
            f"are still in tier {after} at {now}"
            if after == before
            else f"moved to tier {after}, a {'worse' if after < before else 'better'} tier, by {now}"
        )
    else:
        where = {
            "off_list": f"are off the list at {now} and still paying (recovered)",
            "defaulted": f"defaulted by {now}",
            "exited": f"paid off or left the book by {now}",
        }[dst]
    if not n:
        return f"None of {whose} {where}."
    return f"{n:,} of {whose} {where}."


# Instant tooltips for the movement table: the browser's own (the title attribute) wait about a
# second and can't be sped up. Cells in the right half open leftwards so they stay on the page.
MOVEMENT_CSS = """
.ls-mv { border-collapse: collapse; width: 100%; font-size: 0.85rem; }
.ls-mv th, .ls-mv td { padding: 6px 10px; text-align: right;
  border-bottom: 1px solid rgba(128, 128, 128, 0.2); }
.ls-mv th.ls-row, .ls-mv thead th:first-child { text-align: left; }
.ls-mv th.ls-row { font-weight: 500; }
.ls-mv td.ls-total { font-weight: 600; }
.ls-mv td.ls-stay { font-weight: 700; outline: 2px solid #1f77b4; outline-offset: -2px; }
.ls-mv [data-tip] { position: relative; cursor: help; }
.ls-mv [data-tip]:hover, .ls-mv [data-tip]:focus { box-shadow: inset 0 0 0 2px rgba(31, 119, 180, 0.6); }
.ls-mv [data-tip]:hover::after, .ls-mv [data-tip]:focus::after {
  content: attr(data-tip); position: absolute; bottom: calc(100% + 6px); left: 50%;
  transform: translateX(-50%); z-index: 20; width: max-content; max-width: 260px;
  white-space: normal; text-align: left; font-size: 0.78rem; font-weight: 400; line-height: 1.35;
  color: #fff; background: #262730; padding: 6px 9px; border-radius: 6px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.25); pointer-events: none; }
.ls-mv .ls-left[data-tip]:hover::after, .ls-mv .ls-left[data-tip]:focus::after {
  left: auto; right: 0; transform: none; }
.ls-mv .ls-right[data-tip]:hover::after, .ls-mv .ls-right[data-tip]:focus::after {
  left: 0; transform: none; }
.ls-mv thead [data-tip]:hover::after, .ls-mv thead [data-tip]:focus::after {
  bottom: auto; top: calc(100% + 6px); }
.ls-mv [data-tip]:focus { outline: none; }
"""


def movement_header_tips(previous: str, now: str) -> dict[str, str]:
    """Tooltips for the movement table's headers.

    Keys: ``corner``, each to_status, ``total``, and ``from_<from_status>`` for the row headers.
    """
    tips = {
        "corner": (
            f"Each row is a group of loans at {previous}; each column is where those loans are at {now}. "
            "Tier 1 is the worst."
        ),
        **{f"tier_{t}": f"On the list at {now}, in tier {t}: {TIER_LABELS[t].lower()}." for t in TIERS},
        "off_list": f"Off the list at {now} and still paying: no longer in payment trouble.",
        "defaulted": f"Defaulted between {previous} and {now}.",
        "exited": f"Paid off, or left the book another way, between {previous} and {now}.",
        "total": f"All the loans in the row's {previous} group.",
        "from_not_listed": (
            f"Loans that were not on the list at {previous}. Only those that joined it are counted."
        ),
        **{f"from_tier_{t}": f"Loans in tier {t} at {previous}: {TIER_LABELS[t].lower()}." for t in TIERS},
    }
    return tips


def movement_html(movement: dict) -> str:
    """The full movement table as HTML: every cell shaded by size with an instant tooltip saying what
    it means (``data-tip``, drawn by ``MOVEMENT_CSS``; also its ``aria-label`` for screen readers).

    HTML rather than st.dataframe, which can't show a tooltip per cell.
    """
    previous = release_label(movement.get("previous_release"))
    now = release_label(movement.get("release"))
    loans = {(c["from_status"], c["to_status"]): c["loans"] or 0 for c in movement.get("cells", [])}
    top = max(loans.values(), default=0) or 1
    columns = list(TO_LABELS)

    def td(text: str, tip: str, classes: list[str], style: str = "") -> str:
        t = escape(tip, quote=True)
        cls = f' class="{" ".join(classes)}"' if classes else ""
        css = f' style="{style}"' if style else ""
        return f'<td{cls}{css} data-tip="{t}" aria-label="{t}" tabindex="0">{text}</td>'

    def th(text: str, tip: str, classes: list[str]) -> str:
        t = escape(tip, quote=True)
        cls = f' class="{" ".join(classes)}"' if classes else ""
        return f'<th{cls} data-tip="{t}" aria-label="{t}" tabindex="0">{escape(text)}</th>'

    head_tips = movement_header_tips(previous, now)
    head = [th(f"Was at {previous} ↓ · Now at {now} →", head_tips["corner"], ["ls-right"])]
    head += [
        th(label, head_tips[dst], ["ls-left"] if k >= len(columns) // 2 else [])
        for k, (dst, label) in enumerate(TO_LABELS.items())
    ]
    head.append(th("Total", head_tips["total"], ["ls-left"]))
    body = []
    for src, src_label in FROM_LABELS.items():
        total = sum(loans.get((src, dst), 0) for dst in columns)
        tds = [th(src_label, head_tips[f"from_{src}"], ["ls-row", "ls-right"])]
        for k, dst in enumerate(columns):
            n = loans.get((src, dst), 0)
            classes = ["ls-left"] if k >= len(columns) // 2 else []
            if src.startswith("tier_") and src == dst:
                classes.append("ls-stay")
            shade = f"background:rgba(31,119,180,{0.08 + 0.5 * (n / top) ** 0.5:.2f})" if n else ""
            tip = movement_tooltip(src, dst, n, total, previous, now)
            tds.append(td(f"{n:,}" if n else "", tip, classes, shade))
        total_tip = (
            f"{total:,} loans joined the list at {now}."
            if src == "not_listed"
            else f"{total:,} loans were in tier {src[-1]} at {previous}."
        )
        tds.append(td(f"{total:,}", total_tip, ["ls-total", "ls-left"]))
        body.append("<tr>" + "".join(tds) + "</tr>")
    # No overflow wrapper: it would clip the tooltips. The headers wrap, so the table fits the page.
    return (
        f"<style>{MOVEMENT_CSS}</style>"
        f'<table class="ls-mv"><thead><tr>{"".join(head)}</tr></thead><tbody>{"".join(body)}</tbody></table>'
    )


DASH = "—"


def signed_points(value: float | None) -> str:
    """A change in percentage points, ``+2.5``; ``—`` when there is none."""
    return DASH if value is None else f"{value:+.1f}"


def group_columns_help(group_label: str, previous: str | None, past: bool) -> dict[str, str]:
    """Header tooltips for the "Where the trouble is" table."""
    since = f"since {previous}" if previous else "since the previous release"
    help_text = {
        "Group": f"The {group_label.lower()} the loans are in.",
        "Active loans": "Loans in the group still being paid at this release (on the list or not).",
        "On the list": "The group's loans on the payment-trouble list now, in any tier.",
        "Share on the list": "On the list ÷ active loans: the share of the group's loans in payment trouble.",
        **{f"Tier {t}": f"Loans in tier {t}: {TIER_LABELS[t].lower()}." for t in TIERS},
        "New this release": f"Loans on the list now that were not on it {since}.",
        "Change in share (points)": (
            f"How much the share on the list moved {since}, in percentage points: "
            "+2.5 means it went from, say, 33.0% to 35.5%. "
            "— when there is no earlier release to compare with."
        ),
    }
    if past:
        help_text["Default rate"] = (
            "Share of the group's active loans that defaulted within 12 months of this release "
            "(so far, while the window is open). — when not known."
        )
    return help_text


def group_frame(groups: list[dict], past: bool) -> pd.DataFrame:
    """``/watchlist/summary`` groups as the "Where the trouble is" table.

    The two columns the API may leave empty are text, so a blank shows as ``—`` rather than "None".
    """
    rows = []
    for g in groups:
        row = {
            "Group": str(g["group"]),
            "Active loans": g.get("active_loans"),
            "On the list": g.get("on_list"),
            "Share on the list": g.get("share_on_list"),
            **{f"Tier {t}": (g.get("by_tier") or {}).get(str(t)) for t in TIERS},
            "New this release": g.get("new_this_release"),
            "Change in share (points)": signed_points(g.get("share_change_points")),
        }
        if past:
            row["Default rate"] = pct(g.get("default_rate"))
        rows.append(row)
    return pd.DataFrame(rows)


def tier_counts(summary: dict) -> dict[int, int]:
    """Loans per tier, summed over the groups of a ``/watchlist/summary`` response."""
    counts = dict.fromkeys(TIERS, 0)
    for group in summary.get("groups", []):
        for tier, n in (group.get("by_tier") or {}).items():
            counts[int(tier)] += n or 0
    return counts


LOAN_ID_HELP = "The loan's ID. Click it to open the loan's page in a new tab."


def loan_columns_help(previous: str | None, queue: bool = False) -> dict[str, str]:
    """Header tooltips for the tables ``watchlist_frame`` builds: the loans list and a tier's review queue."""
    since = f"since {previous}" if previous else "since the previous release"
    return {
        "#": (
            "Position in this tier's review queue: the next loan to review is 1."
            if queue
            else "Position in the whole list: tier 1 first, then each tier in its own order."
        ),
        "Loan ID": LOAN_ID_HELP,
        "Status": (
            "Waiting: still to review. ✓ Confirmed or ✗ Dismissed: you reviewed it on this page, "
            "so it has left the queue; it stays here, greyed, until you leave the page."
        ),
        "Tier": "Its payment-trouble tier. "
        + " ".join(f"{t}: {TIER_LABELS[t].lower()}." for t in TIERS)
        + " Tier 1 is the worst.",
        "Rank in tier": (
            "Position within its tier, 1 = riskiest, in the tier's order at this release "
            "(the rule's or the model's, as the tier card says)."
        ),
        "Why it is on the list": "What put the loan in its tier, in plain words.",
        "Probability (12 months)": (
            "The model's estimated chance the loan defaults in the next 12 months. "
            "Blank when no model scored this release."
        ),
        "Top drivers": (
            "The loan details that moved its probability most. "
            "↑ pushed the risk up, ↓ pulled it down. Open the loan for the values."
        ),
        "Months late now": "Monthly payments it is behind at this release. 0 means it is current.",
        "Last late month": "The most recent month it was behind on a payment.",
        "Credit score": "The borrower's credit score when the loan was made.",
        "State": "The state the property is in.",
        "Loan age (months)": "Months since the loan was made, at this release.",
        "Change since previous": (
            f"How its place in the list changed {since}: New (not on the list then), "
            "Moved up the list (riskier position), Moved down the list, or Same place."
        ),
        "What happened": (
            "What the loan did in the 12 months after this release: defaulted, paid off, "
            "left the book, or still paying. (so far) while the 12 months are still running."
        ),
    }


REVIEW_COLUMNS_HELP = {
    "Loan ID": "The loan's ID. Click it to open the loan at the release it was reviewed for, in a new tab.",
    "Decision": (
        "Confirmed: the reviewer agreed the loan is in payment trouble. Dismissed: they judged it is not."
    ),
    "Reviewed for": "The release the decision is for. A loan can be reviewed again at a later release.",
    "Decided at": "Date and time the decision was saved.",
    "Reviewer": "Who made the decision.",
    "Note": "The reviewer's optional note on the decision.",
    "Tier then": "Its tier at the release it was reviewed for.",
    "Probability then": (
        "The model's 12-month default probability at the release it was reviewed for. "
        "Blank when no model scored that release."
    ),
    "Live release": "The newest release LoanSight serves.",
    "On the list now": "Whether the loan is on the payment-trouble list at the live release.",
    "Tier now": "Its tier at the live release. Blank when it is off the list.",
    "Probability now": "The model's 12-month default probability at the live release.",
    "Outcome so far": (
        "What the loan has done since: defaulted, paid off, left the book, or still paying. "
        "— when not known yet."
    ),
}


def watchlist_frame(items: list[dict], past_release: bool, release: str | None = None) -> pd.DataFrame:
    """Rows of ``/watchlist`` (or a tier queue) as the table the list pages show.

    With ``release``, the Loan ID column holds links to each loan at that release.
    """
    rows = []
    for item in items:
        row = {
            "#": item.get("queue_rank", item.get("rank")),
            "Loan ID": loan_url(item["loan_id"], release) if release else item["loan_id"],
            "Tier": item["tier"],
            "Rank in tier": item["rank_in_tier"],
            "Why it is on the list": item.get("reason"),
            "Probability (12 months)": item.get("pd_calibrated"),
            "Top drivers": driver_text(item.get("top_drivers")),
            "Months late now": item.get("months_delinquent_now"),
            "Last late month": month_label(item.get("last_late_month")),
            "Credit score": item.get("credit_score"),
            "State": item.get("state"),
            "Loan age (months)": item.get("loan_age"),
            "Change since previous": CHANGE_LABELS.get(item.get("change_since_previous"), "—"),
        }
        if past_release:
            row["What happened"] = outcome_text(item.get("outcome"))
        rows.append(row)
    return pd.DataFrame(rows)


QUEUE_STATUS = {"confirm": "✓ Confirmed", "dismiss": "✗ Dismissed"}
WAITING = "Waiting"
REVIEWED_STYLE = "color: #9aa0a6"


def review_result(review: dict) -> str:
    """The panel's line for a decision just saved: ``Confirmed by you at 15:00 UTC.``"""
    when = str(review.get("decided_at") or "")
    time = when[11:16] if len(when) >= 16 else ""
    if time and (when.endswith("Z") or when.endswith("+00:00")):
        time += " UTC"
    text = f"{DECISION_LABELS[review['decision']]} by you" + (f" at {time}" if time else "") + "."
    if review.get("reason"):
        text += f" Note: {review['reason']}"
    return text


def queue_frame(rows: list[dict], decisions: dict[str, str], release: str) -> pd.DataFrame:
    """A tier's queue table: the waiting loans and the ones reviewed on the page, with a Status column.

    ``decisions`` maps the loans reviewed on the page to ``confirm`` or ``dismiss``. They have left
    the API's queue, so their ``#`` is blank. ``#`` is text so the blank shows as nothing: a styled
    table shows a missing number as "None".
    """
    frame = watchlist_frame(rows, past_release=False, release=release).drop(
        columns=["Tier", "Change since previous"]
    )
    ids = [row["loan_id"] for row in rows]
    status = [QUEUE_STATUS.get(decisions.get(lid), WAITING) for lid in ids]
    frame.insert(1, "Status", status)
    frame["#"] = ["" if lid in decisions else str(n) for lid, n in zip(ids, frame["#"], strict=True)]
    return frame


def style_reviewed(frame: pd.DataFrame) -> Any:
    """Grey out the rows of loans already reviewed (``Status`` not ``Waiting``)."""
    styles = ["" if status == WAITING else REVIEWED_STYLE for status in frame["Status"]]
    return frame.style.apply(lambda col: styles, axis=0)


def reviews_frame(items: list[dict]) -> pd.DataFrame:
    """Rows of ``/reviews`` for the confirmed-loans table; Loan ID links to the loan at its review release."""
    rows = []
    for item in items:
        review, then = item["review"], item.get("at_review") or {}
        live, outcome = item.get("live") or {}, item.get("outcome_so_far") or {}
        rows.append(
            {
                "Loan ID": loan_url(item["loan_id"], review["release"]),
                "Decision": DECISION_LABELS.get(review["decision"], review["decision"]),
                "Reviewed for": release_label(review["release"]),
                "Decided at": str(review["decided_at"])[:16].replace("T", " "),
                "Reviewer": review["reviewer"],
                "Note": review.get("reason") or "",
                "Tier then": then.get("tier"),
                "Probability then": then.get("pd_calibrated"),
                "Live release": release_label(live.get("release")),
                "On the list now": "Yes" if live.get("on_list") else "No",
                "Tier now": live.get("tier"),
                "Probability now": live.get("pd_calibrated"),
                "Outcome so far": outcome_text(
                    {"outcome": outcome.get("final_outcome"), "outcome_month": outcome.get("outcome_month")}
                ),
            }
        )
    return pd.DataFrame(rows)


def history_frame(history: list[dict]) -> pd.DataFrame:
    """``payment_history`` → one row per month with a status the chart colors by."""

    def status(month: dict) -> str:
        late = month.get("months_delinquent")
        if late is None:
            return "Left the book"
        if late == 0:
            return "Paid on time"
        if late == 1:
            return "30 days late"
        return "60+ days late"

    return pd.DataFrame(
        [
            {
                "Month": str(m["month"])[:7],
                "Status": status(m),
                "Forbearance": "F" if m.get("in_forbearance") else "",
                "Months late": m.get("months_delinquent"),
                "Balance": m.get("current_upb"),
            }
            for m in history
        ]
    )
