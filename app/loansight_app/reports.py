"""Table shaping and plain-words labels for pages 5–8: portfolio, fairness, Ask and releases.

No Streamlit here, so it is unit-tested. Column help texts sit next to the frames they describe.
"""

from __future__ import annotations

import pandas as pd

from loansight_app.fmt import DASH, TIERS, msa_label, release_label, signed_points

OUTCOME_BADGES = {
    "unknown": "Unknown (live release)",
    "so_far": "So far (window open)",
    "complete": "Complete",
}


def months_between(start: str, end: str) -> int:
    """Whole months from release ``start`` to ``end`` (both ``YYYY-MM``)."""
    y0, m0 = (int(x) for x in start.split("-")[:2])
    y1, m1 = (int(x) for x in end.split("-")[:2])
    return (y1 - y0) * 12 + (m1 - m0)


def add_months(release: str, months: int) -> str:
    """``2025-06`` + 12 → ``2026-06``."""
    year, month = (int(x) for x in release.split("-")[:2])
    total = year * 12 + month - 1 + months
    return f"{total // 12}-{total % 12 + 1:02d}"


def outcome_window(release: dict, live: str) -> str:
    """How much of a release's 12-month outcome window the data covers: ``9 of 12 months``."""
    status = release.get("outcome_status")
    if status == "complete":
        return "12 of 12 months"
    if status == "unknown":
        return "Not started"
    return f"{min(max(months_between(release['release'], live), 0), 12)} of 12 months"


def complete_releases(releases: list[dict]) -> list[str]:
    """Releases whose 12-month outcomes are complete, newest first."""
    return sorted((r["release"] for r in releases if r.get("outcome_status") == "complete"), reverse=True)


def latest_complete(releases: list[dict]) -> str | None:
    """The newest release whose 12-month outcomes are complete, or None."""
    done = complete_releases(releases)
    return done[0] if done else None


def share(part: float | None, whole: float | None) -> float | None:
    return part / whole if part is not None and whole else None


# Portfolio

PORTFOLIO_GROUPS = {
    "acq_year": "Acquisition year",
    "state": "State",
    "msa": "Metro area",
    "servicer": "Servicer",
}


def portfolio_frame(groups: list[dict], group_label: str) -> pd.DataFrame:
    """``/portfolio/summary`` groups as a table, one row per group."""
    rows = []
    for g in groups:
        tiers = g.get("loans_by_tier") or {}
        rows.append(
            {
                group_label: str(g.get("group")),
                "Active loans": g.get("active_loans"),
                "Balance ($M)": round(g["total_upb"] / 1e6, 1) if g.get("total_upb") is not None else None,
                "On the list": g.get("trouble_loans"),
                "Share on the list": share(g.get("trouble_loans"), g.get("active_loans")),
                **{f"Tier {t}": tiers.get(str(t)) for t in TIERS},
                "Defaults, next 12 months": g.get("defaults_next_12m"),
                "Default rate": g.get("default_rate"),
                "Median probability (list)": g.get("pd_p50"),
            }
        )
    return pd.DataFrame(rows)


def portfolio_help(group_label: str) -> dict[str, str]:
    return {
        group_label: f"The {group_label.lower()} the loans are in.",
        "Active loans": "Loans still being paid at this release, on the list or not.",
        "Balance ($M)": "Unpaid balance of the active loans, in millions of dollars.",
        "On the list": "Active loans on the payment-trouble list, in any tier.",
        "Share on the list": "On the list ÷ active loans.",
        **{f"Tier {t}": f"Loans in tier {t} of the list." for t in TIERS},
        "Defaults, next 12 months": (
            "Active loans that defaulted within 12 months of this release. Blank for the live release; "
            "a count so far while the 12 months are still running."
        ),
        "Default rate": "Defaults, next 12 months ÷ active loans.",
        "Median probability (list)": (
            "The median model probability of default among the group's loans on the list. "
            "Blank when no model scored the release."
        ),
    }


# Fairness

SCOPES = {"list": "Payment-trouble list", "queue": "Review queues (first 50 of each tier)"}
FAIRNESS_GROUPS = {"state": "State", "hmda_minority": "Minority share", "hmda_age62": "Applicants 62+"}
# The metro groups split each metro by its share against the median share of its year (the API's SIDES).
SIDE_LABELS = {"above_median": "Above the median", "at_or_below_median": "At or below the median"}
ALL_LOANS = "All loans"
ALL_METROS = "All metros"
NOT_YET = "not yet known"


def fairness_totals(rows: list[dict]) -> dict:
    """The all-loans row, summed from the groups.

    Precision and recall are rebuilt from counts: flagged defaults = precision × flagged loans, and
    the group's defaults = actual rate × active loans.
    """
    active = sum(r.get("active_loans") or 0 for r in rows)
    flagged = sum(r.get("flagged_loans") or 0 for r in rows)
    known = rows and all(r.get("precision") is not None and r.get("actual_rate") is not None for r in rows)
    hits = sum(r["precision"] * r["flagged_loans"] for r in rows) if known else None
    defaults = sum(r["actual_rate"] * r["active_loans"] for r in rows) if known else None
    return {
        "active_loans": active,
        "flagged_loans": flagged,
        "flag_rate": share(flagged, active),
        "precision": share(hits, flagged) if known else None,
        "recall": share(hits, defaults) if known else None,
    }


def _rate_text(value: float | None) -> str:
    return NOT_YET if value is None else f"{value:.1%}"


def fairness_frame(rows: list[dict], group_type: str, scope: str) -> pd.DataFrame:
    """One scope's rows for one group type as the fairness table, with an all-loans row last.

    States get a row each, largest first. A metro group (minority share or applicants 62+) gets a row
    for each side of the median, and the all-loans row is rebuilt from both.

    Precision and recall are text so "not yet known" can stand in for a release whose outcomes
    are not complete; the gap is the group's flag rate minus the all-loans rate, in points.
    """
    label = FAIRNESS_GROUPS[group_type]
    picked = [r for r in rows if r.get("scope") == scope and r.get("group_type") == group_type]
    picked.sort(key=lambda r: -(r.get("active_loans") or 0))
    total = fairness_totals(picked)
    out = []
    for r in picked:
        gap = None
        if r.get("flag_rate") is not None and total["flag_rate"] is not None:
            gap = 100 * (r["flag_rate"] - total["flag_rate"])
        # releases built before the median split still hold low/middle/high rows: shown as stored
        name = (
            r["group_value"] if group_type == "state" else SIDE_LABELS.get(r["group_value"], r["group_value"])
        )
        out.append(
            {
                label: name,
                "Active loans": r.get("active_loans"),
                "Flagged": r.get("flagged_loans"),
                "Flag rate": r.get("flag_rate"),
                "Precision": _rate_text(r.get("precision")),
                "Recall": _rate_text(r.get("recall")),
                "Gap vs all loans (points)": signed_points(gap),
            }
        )
    if picked:
        out.append(
            {
                label: ALL_LOANS,
                "Active loans": total["active_loans"],
                "Flagged": total["flagged_loans"],
                "Flag rate": total["flag_rate"],
                "Precision": _rate_text(total["precision"]),
                "Recall": _rate_text(total["recall"]),
                "Gap vs all loans (points)": DASH,
            }
        )
    return pd.DataFrame(out)


METRO_RATES = ("Denial rate", "Minority denial rate", "62+ denial rate")


def metro_frame(rows: list[dict]) -> pd.DataFrame:
    """The metros' HMDA denial rates for one release, the busiest metro first, with an all-metros row last.

    Each rate is denials over applications in the same group; the all-metros row adds the counts up
    first, so it is the release's rate over every metro in the table.
    """
    picked = sorted(rows, key=lambda r: -(r.get("applications") or 0))
    out = [
        {
            "Metro": msa_label(r["msa"]),
            "Applications": r["applications"],
            "Denial rate": r["denial_rate"],
            "Minority applications": r["minority"],
            "Minority denial rate": r["minority_denial_rate"],
            "Applications 62+": r["age62"],
            "62+ denial rate": r["age62_denial_rate"],
        }
        for r in picked
    ]
    if picked:

        def total(key: str) -> int:
            return sum(r[key] for r in picked)

        out.append(
            {
                "Metro": ALL_METROS,
                "Applications": total("applications"),
                "Denial rate": share(total("denials"), total("applications")),
                "Minority applications": total("minority"),
                "Minority denial rate": share(total("minority_denials"), total("minority")),
                "Applications 62+": total("age62"),
                "62+ denial rate": share(total("age62_denials"), total("age62")),
            }
        )
    return pd.DataFrame(out)


def metro_help() -> dict[str, str]:
    return {
        "Metro": "The metro's name and HMDA code. A code with no name on file is shown alone.",
        "Applications": "HMDA conventional applications in the metro for the release's HMDA year.",
        "Denial rate": "Applications denied ÷ applications.",
        "Minority applications": "Applications from minority applicants whose race is known.",
        "Minority denial rate": "Minority applications denied ÷ minority applications.",
        "Applications 62+": "Applications from applicants 62 or older.",
        "62+ denial rate": "Applications from applicants 62 or older that were denied ÷ those applications.",
    }


def fairness_help(scope: str, group_type: str = "state") -> dict[str, str]:
    flagged = (
        "on the payment-trouble list" if scope == "list" else "in a review queue (first 50 of each tier)"
    )
    return {
        FAIRNESS_GROUPS[group_type]: (
            "The state the loans are in, or all loans."
            if group_type == "state"
            else "Above or at/below the median share of the metro's year (the metros' own median, not a "
            "third), or all loans: the total of both sides."
        ),
        "Active loans": "Loans in the group still being paid at this release.",
        "Flagged": f"The group's active loans {flagged}.",
        "Flag rate": "Flagged ÷ active loans.",
        "Precision": (
            "Share of the flagged loans that defaulted within 12 months. Low means many false alarms. "
            "Known only once the release's 12 months are complete."
        ),
        "Recall": (
            "Share of the group's defaults that were flagged. Low means many misses. "
            "Known only once the release's 12 months are complete."
        ),
        "Gap vs all loans (points)": (
            "The group's flag rate minus the all-loans flag rate, in percentage points: "
            "+2.0 means it is flagged 2 points more often than loans overall."
        ),
    }


# Releases and model

DECISION_LABELS = {"promoted": "Promoted", "kept_current": "Kept current", None: "No model"}


def tier_order_text(tier_order: dict | None) -> str:
    """``rule · model · model · rule`` for tiers 1–4."""
    order = tier_order or {}
    return " · ".join(order.get(str(t), DASH) for t in TIERS)


def releases_frame(releases: list[dict], live: str) -> pd.DataFrame:
    rows = []
    for r in releases:
        rows.append(
            {
                "Release": release_label(r["release"]) + (" · live" if r.get("is_live") else ""),
                "Outcomes": OUTCOME_BADGES.get(r.get("outcome_status"), r.get("outcome_status")),
                "Outcome window": outcome_window(r, live),
                "Model": r.get("model_version") or "None (rule order only)",
                "Champion check": DECISION_LABELS.get(r.get("champion_decision"), r.get("champion_decision")),
                "Order, tiers 1–4": tier_order_text(r.get("tier_order")),
                "Active loans": r.get("active_loans"),
                "On the list": r.get("trouble_loans"),
                "Share on the list": share(r.get("trouble_loans"), r.get("active_loans")),
            }
        )
    return pd.DataFrame(rows)


RELEASES_HELP = {
    "Release": "A quarter-end release the app can show. Pick it in the sidebar to see its list.",
    "Outcomes": (
        "Whether the release's 12-month outcomes are known: unknown for the live release, so far while "
        "the 12 months are running, complete after."
    ),
    "Outcome window": "How many of the 12 months after the release the data covers.",
    "Model": "The model that scored the release. None when no model had been trained yet.",
    "Champion check": (
        "At the retrain for this release: promoted means the new model beat the one in use on the "
        "held-out release; kept current means it did not."
    ),
    "Order, tiers 1–4": (
        "How each tier was ordered at this release: by the rule or by the model, whichever the order "
        "check picked."
    ),
    "Active loans": "Loans still being paid at the release.",
    "On the list": "Active loans on the payment-trouble list.",
    "Share on the list": "On the list ÷ active loans.",
}


def release_span(releases: list[str]) -> str:
    """``March 2023 – March 2025 (9 releases)``; a short list in full."""
    names = [release_label(r) for r in sorted(releases)]
    if len(names) <= 2:
        return ", ".join(names) or DASH
    return f"{names[0]} – {names[-1]} ({len(names)} releases)"


def registry_frame(models: list[dict]) -> pd.DataFrame:
    rows = []
    for m in models:
        rows.append(
            {
                "Model": m["model_version"],
                "Trained": str(m.get("trained_at") or "")[:10],
                "Trained on": release_span(m.get("train_releases") or []),
                "Held out": release_label(m.get("holdout_release")),
                "C (regularization)": m.get("c_value"),
                "PR AUC (held out)": m.get("holdout_pr_auc"),
                "Top-10% defaults, new": m.get("holdout_top_defaults_model"),
                "Top-10% defaults, in use": m.get("holdout_top_defaults_current"),
                "Predicted (calibrated)": m.get("calib_mean_pred"),
                "Actual default rate": m.get("calib_actual"),
                "Decision": DECISION_LABELS.get(m.get("decision"), m.get("decision")),
                "Why": m.get("decision_reason") or "",
            }
        )
    return pd.DataFrame(rows)


REGISTRY_HELP = {
    "Model": "The model version: the release it was trained for and the retrain number.",
    "Trained": "When the model was trained.",
    "Trained on": "The releases whose loans and 12-month outcomes trained the model.",
    "Held out": "The release kept out of training to test the model and fit its calibration.",
    "C (regularization)": "Regularization strength of the logistic regression (smaller is stronger).",
    "PR AUC (held out)": "Precision-recall AUC on the held-out release's loans in tiers 1, 2 and 4.",
    "Top-10% defaults, new": "Defaults in this model's top 10% of tiers 1, 2 and 4 on the held-out release.",
    "Top-10% defaults, in use": (
        "The same for the model in use when this one was trained. Blank when there was none: the "
        "champion check compares these two."
    ),
    "Predicted (calibrated)": "Mean predicted probability on the held-out release, after calibration.",
    "Actual default rate": "Actual 12-month default rate on the held-out release.",
    "Decision": "Promoted: it replaced the model in use. Kept current: the model in use stayed.",
    "Why": "The champion check's reason, in plain words.",
}


def order_check_frame(models: list[dict]) -> pd.DataFrame:
    """The order check, long: one row per model × tier × order, for a grouped bar chart."""
    rows = []
    for m in models:
        model, rule = m.get("order_defaults_model") or [], m.get("order_defaults_rule") or []
        for t, (by_model, by_rule) in enumerate(zip(model, rule, strict=False), 1):
            rows.append(
                {"Model": m["model_version"], "Tier": f"Tier {t}", "Order": "Model", "Defaults": by_model}
            )
            rows.append(
                {"Model": m["model_version"], "Tier": f"Tier {t}", "Order": "Rule", "Defaults": by_rule}
            )
    return pd.DataFrame(rows)


def order_check_text(model: dict) -> str:
    """``Tier 1 rule (22 vs 20) · Tier 2 model (12 vs 8) …``: which order caught more defaults."""
    parts = []
    by_model, by_rule = model.get("order_defaults_model") or [], model.get("order_defaults_rule") or []
    for t, (m, r) in enumerate(zip(by_model, by_rule, strict=False), 1):
        if m == r:
            parts.append(f"Tier {t}: a tie ({m} each)")
        else:
            parts.append(f"Tier {t}: {'model' if m > r else 'rule'} ahead, {max(m, r)} to {min(m, r)}")
    return " · ".join(parts)


def rule0_verdict(body: dict | None) -> dict | None:
    """The rule-0 verdict the card shows: the confirmation on the loans outside the development sample.

    When the rows hold more than one model specification, the one whose first 50s by the model held the
    most defaults: R4's input decision (``risk/loansight_risk/design_check.py``, ``input_decision``),
    which keeps ``L43`` over ``L_trouble_v2``. None when there is no confirmation yet.
    """
    verdicts = [v for v in (body or {}).get("verdicts", []) if v["population"] == "outside_sample"]
    return max(verdicts, key=lambda v: v["defaults_model"], default=None)


def rule0_text(verdict: dict, body: dict) -> str:
    """The card's caption: what was compared, the result and its interval, and the other specs."""
    text = (
        f"Loans outside the development sample, {verdict['releases']} releases "
        f"({release_label(verdict['first_release'])} to {release_label(verdict['last_release'])}), "
        f"model {verdict['model_name']}: each tier's first {verdict['queue_size']} by the chosen order held "
        f"{verdict['defaults_chosen']:,} defaults, against {verdict['defaults_rule']:,} by the r2 rule order "
        f"(95% interval {verdict['interval_low']:+,.0f} to {verdict['interval_high']:+,.0f})."
    )
    if not verdict["confirmed"]:
        text += " The interval is not above zero, so every tier uses the rule order."
    others = [
        v
        for v in body.get("verdicts", [])
        if v["population"] == "outside_sample" and v["model_name"] != verdict["model_name"]
    ]
    for v in others:
        text += (
            f" {verdict['model_name']} was kept over {v['model_name']}: "
            f"{verdict['defaults_model']:,} defaults in the first {verdict['queue_size']}s by the model, "
            f"against {v['defaults_model']:,}."
        )
    return text


def queue_results_frame(body: dict | None) -> pd.DataFrame:
    """``/model/queue-results`` as a table: one row per release and tier, then the release's total.

    The model's column is None when no model scored the release.
    """
    n = (body or {}).get("queue_size", 50)
    rows = []
    for r in (body or {}).get("releases", []):
        label = release_label(r["release"])
        tiers = r["tiers"]
        for t in tiers:
            rows.append(
                {
                    "Release": label,
                    "Tier": f"Tier {t['tier']}",
                    "Order used": t["order_source"].capitalize(),
                    "Loans": t["trouble_loans"],
                    "Defaults": t["defaults"],
                    f"First {n}: order used": t["defaults_chosen"],
                    f"First {n}: r2 rule": t["defaults_rule"],
                    f"First {n}: model": t["defaults_model"],
                }
            )
        model = [t["defaults_model"] for t in tiers]
        rows.append(
            {
                "Release": label,
                "Tier": "All tiers",
                "Order used": tier_order_text({str(t["tier"]): t["order_source"] for t in tiers}),
                "Loans": sum(t["trouble_loans"] for t in tiers),
                "Defaults": sum(t["defaults"] for t in tiers),
                f"First {n}: order used": sum(t["defaults_chosen"] for t in tiers),
                f"First {n}: r2 rule": sum(t["defaults_rule"] for t in tiers),
                f"First {n}: model": None if None in model else sum(model),
            }
        )
    return pd.DataFrame(rows)


def queue_results_help(n: int = 50) -> dict[str, str]:
    return {
        "Release": "A served release whose 12-month outcomes are complete.",
        "Tier": "The payment-trouble tier; All tiers adds the four.",
        "Order used": (
            "What ordered the tier at the release: the rule or the model, as the order check chose."
        ),
        "Loans": "Loans in the tier at the release, the development sample included.",
        "Defaults": "Of those, the loans that defaulted within 12 months.",
        f"First {n}: order used": f"Defaults among the tier's first {n} loans in the order the list used.",
        f"First {n}: r2 rule": f"Defaults among the tier's first {n} loans by the r2 rule order.",
        f"First {n}: model": (
            f"Defaults among the tier's first {n} loans by the model's probability, highest first. "
            "Blank when no model scored the release."
        ),
    }


def queue_results_text(body: dict | None) -> str:
    """The section's caption: what the counts include, and how they differ from the design check."""
    n = (body or {}).get("queue_size", 50)
    return (
        f"Defaults among each tier's first {n} loans, the size of a review queue, in three orders: the one "
        "the list used, the r2 rule order and the model's. These count every loan on the list, the 20% "
        "development sample included, which the model and r2 were tuned on, so they are not the design "
        "check: rule 0 counts only the loans outside the sample. Releases whose 12-month outcomes are "
        "not complete are left out."
    )


# Ask LoanSight

ROUTE_LABELS = {
    "analyst": "Portfolio Analyst",
    "explainer": "Risk Explainer",
    "guardrail": "Refused by input guardrail",
    "out_of_scope": "Out of scope",
}
STATUS_LABELS = {
    "answered": "Answered",
    "fallback": "Fallback: rows without a written answer",
    "needs_confirmation": "Needs your confirmation",
    "refused": "Refused",
    "error": "Could not build the query",
}


def answer_footer(reply: dict) -> str:
    """Which data the answer was read from: the release it is about and the serving file that answered
    (its SHA-256, shortened; left out when the API did not send one). Built from the reply's own fields,
    so the text is never written by the model."""
    parts = [f"Data: {release_label(reply.get('release'))} release"]
    if reply.get("data_version"):
        parts.append(f"serving file {reply['data_version'][:12]}")
    return " · ".join(parts)


def answer_badges(reply: dict) -> list[str]:
    """Short labels shown above an answer: who answered, the grounding check, the row count."""
    badges = []
    if reply.get("route"):
        badges.append(ROUTE_LABELS.get(reply["route"], reply["route"]))
    if reply.get("status") not in (None, "answered"):
        badges.append(STATUS_LABELS.get(reply["status"], reply["status"]))
    if reply.get("grounded") is True:
        badges.append("Grounding check passed")
    elif reply.get("grounded") is False:
        badges.append("Grounding check failed")
    if reply.get("needs_review"):
        badges.append("Low confidence: check before using")
    if reply.get("columns"):
        rows = reply.get("row_count", len(reply.get("rows") or []))
        badges.append(
            f"{rows:,} row{'s' if rows != 1 else ''}" + (" (first 200)" if reply.get("truncated") else "")
        )
    return badges


def answer_rows(reply: dict) -> pd.DataFrame:
    return pd.DataFrame(reply.get("rows") or [], columns=reply.get("columns") or [])


def weighted_rate(
    groups: list[dict], rate: str = "default_rate", weight: str = "active_loans"
) -> float | None:
    """Overall rate across groups, each weighted by its loan count; None when no group has both."""
    pairs = [(g[rate], g[weight]) for g in groups if g.get(rate) is not None and g.get(weight)]
    total = sum(w for _, w in pairs)
    return sum(r * w for r, w in pairs) / total if total else None


def axis_top(values, cap: float = 1.0) -> float:
    """Top of a 0-based share axis: twice the largest value, at most `cap` (100%)."""
    biggest = max((v for v in values if v is not None), default=0)
    return min(2 * biggest, cap) if biggest > 0 else cap


def defaulted_title(start: str | None) -> str:
    """Names both ends of the 12-month window: the loans active at `start`, defaulted 12 months on."""
    if not start:
        return "12-month default rate"
    return (
        f"Share of loans active in {release_label(start)} "
        f"that defaulted by {release_label(add_months(start, 12))}"
    )
