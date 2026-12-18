"""An in-memory stand-in for LoanSightClient that answers in the shapes of docs/api/openapi.yaml.

It keeps the review rules the spec gives: each tier's queue is its ``QUEUE_SIZE`` unreviewed
loans with the lowest ``rank_in_tier``; a reviewed loan leaves and the next one fills in; a loan
can be reviewed while queued or once it has a review for that release, otherwise 409; a note over
1,000 characters is refused (422). Every call is recorded in ``calls`` so tests can check the parameters sent.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loansight_app.api_client import APIError

LIVE, PAST, COMPLETE = "2026-06", "2026-03", "2025-06"
OUTCOMES = {LIVE: "unknown", PAST: "so_far", COMPLETE: "complete"}
YEARS = (2019, 2020, 2021, 2022, 2023, 2024)
SIDES = ("above_median", "at_or_below_median")
TIER_ORDER = {"1": "rule", "2": "model", "3": "rule", "4": "rule"}
LOANS_PER_TIER = 6
QUEUE_SIZE = 3
STATES = ("TX", "FL", "CA")
REASONS = {
    1: "60 days late now",
    2: "30 days late now; late 2 of the last 12 months",
    3: "In forbearance now",
    4: "Current now; late 1 of the last 12 months",
}
# /model/design-check as the API answers it on R4's 112 rule-0 rows (api/tests/test_design_check.py
# checks that this file is the API's response, so its verdicts are computed, not typed in).
DESIGN_CHECK = json.loads((Path(__file__).parent / "recordings" / "design_check.json").read_text())
# /model/queue-results: the complete release, which no model scored, so every tier used the rule.
QUEUE_RESULTS = {
    "queue_size": 50,
    "releases": [
        {
            "release": COMPLETE,
            "model_version": None,
            "tiers": [
                {
                    "tier": t,
                    "order_source": "rule",
                    "trouble_loans": 10,
                    "defaults": d,
                    "defaults_chosen": d,
                    "defaults_rule": d,
                    "defaults_model": None,
                }
                for t, d in zip((1, 2, 3, 4), (6, 3, 2, 1), strict=True)
            ],
        }
    ],
}
GONE = "1000-0000-9000"  # paid off before the live release
UNLISTED = "1000-0000-8000"  # active, on no list


def loan_id(tier: int, n: int) -> str:
    return f"1000-0000-{tier}{n:03d}"


def _row(tier: int, n: int, release: str) -> dict:
    return {
        "loan_id": loan_id(tier, n),
        "rank": (tier - 1) * LOANS_PER_TIER + n,
        "tier": tier,
        "rank_in_tier": n,
        "order_source": TIER_ORDER[str(tier)],
        "rule_rank_in_tier": n,
        "reason": REASONS[tier],
        "pd_calibrated": round(0.5 / (tier + n), 4),
        "top_drivers": [
            {"feature": "dti", "label": "DTI 49%", "contribution": 0.4},
            {"feature": "credit_score", "label": "Credit score 641", "contribution": 0.3},
        ],
        "months_delinquent_now": {1: 2, 2: 1}.get(tier, 0),
        "last_late_month": f"{release}-01",
        "credit_score": 640 + n,
        "state": STATES[n % len(STATES)],
        "loan_age": 20 + n,
        "change_since_previous": "new" if n == 1 else "same",
        "in_review_queue": False,
        "outcome": {"outcome": "defaulted", "outcome_month": "2026-05-01", "outcome_status": "so_far"}
        if release == PAST and n == 1
        else ({"outcome": "active", "outcome_status": "so_far"} if release == PAST else {}),
    }


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        # Set to {"verdicts": [], "rows": []} for a file without the rows, or None for an API without
        # the endpoint (404).
        self.design_check_body: dict | None = DESIGN_CHECK
        # None for an API without /model/queue-results (404).
        self.queue_results_body: dict | None = QUEUE_RESULTS
        self.reviews_made: list[dict] = []
        self.rows = {
            rel: [_row(t, n, rel) for t in (1, 2, 3, 4) for n in range(1, LOANS_PER_TIER + 1)]
            for rel in (LIVE, PAST, COMPLETE)
        }

    def _log(self, name: str, **params: Any) -> None:
        self.calls.append((name, params))

    def last(self, name: str) -> dict:
        return next(params for called, params in reversed(self.calls) if called == name)

    def _release(self, release: str | None) -> str:
        release = release or LIVE
        if release not in self.rows:
            raise APIError(404, "Release not served")
        return release

    def _reviewed(self, release: str) -> dict[str, dict]:
        latest: dict[str, dict] = {}
        for review in self.reviews_made:
            if review["release"] == release:
                latest[review["loan_id"]] = review
        return latest

    def _queue(self, release: str, tier: int) -> list[dict]:
        reviewed = self._reviewed(release)
        rows = [r for r in self.rows[release] if r["tier"] == tier and r["loan_id"] not in reviewed]
        rows.sort(key=lambda r: r["rank_in_tier"])
        return [{**r, "in_review_queue": True, "queue_rank": i} for i, r in enumerate(rows[:QUEUE_SIZE], 1)]

    # The client's methods

    def health(self) -> dict:
        self._log("health")
        return {"status": "ok", "live_release": LIVE}

    def releases(self) -> list[dict]:
        self._log("releases")
        return [
            {
                "release": rel,
                "is_live": rel == LIVE,
                "outcome_status": OUTCOMES[rel],
                "outcome_window_end": {LIVE: "2027-06", PAST: "2027-03", COMPLETE: "2026-06"}[rel],
                "model_version": {LIVE: "2026-06_r1", PAST: "2026-03_r1", COMPLETE: None}[rel],
                "champion_decision": {LIVE: "kept_current", PAST: "promoted", COMPLETE: None}[rel],
                "tier_order": TIER_ORDER if rel != COMPLETE else {str(t): "rule" for t in (1, 2, 3, 4)},
                "active_loans": 1000,
                "trouble_loans": {LIVE: 24, PAST: 30, COMPLETE: 40}[rel],
            }
            for rel in (LIVE, PAST, COMPLETE)
        ]

    def watchlist(self, release: str | None = None, page: int = 1, **filters: Any) -> dict:
        self._log("watchlist", release=release, page=page, **filters)
        release = self._release(release)
        rows = self.rows[release]
        if filters.get("tier"):
            rows = [r for r in rows if r["tier"] == filters["tier"]]
        if filters.get("state"):
            rows = [r for r in rows if r["state"] == filters["state"]]
        if filters.get("change"):
            rows = [r for r in rows if r["change_since_previous"] == filters["change"]]
        if filters.get("loan_id"):
            rows = [r for r in rows if r["loan_id"] == filters["loan_id"]]
        if filters.get("servicer"):
            rows = [r for r in rows if r.get("servicer", "Big Bank, N.A.") == filters["servicer"]]
        queued = {r["loan_id"] for t in (1, 2, 3, 4) for r in self._queue(release, t)}
        items = [{**r, "in_review_queue": r["loan_id"] in queued} for r in rows]
        return {
            "release": release,
            "tier_order": TIER_ORDER,
            "total": len(items),
            "page": page,
            "page_size": 100,
            "items": items[(page - 1) * 100 : page * 100],
        }

    def watchlist_csv(self, release: str | None = None, **filters: Any) -> str:
        self._log("watchlist_csv", release=release, **filters)
        items = self.watchlist(release, **filters)["items"]
        return "loan_id,tier\n" + "".join(f"{r['loan_id']},{r['tier']}\n" for r in items)

    def watchlist_summary(self, release: str | None, group_by: str, servicer: str | None = None) -> dict:
        self._log("watchlist_summary", release=release, group_by=group_by, servicer=servicer)
        release = self._release(release)
        values = {
            "state": [(s, s, None) for s in STATES],
            "servicer": [("Big Bank, N.A.", "servicer", None), ("Other Servicer", "servicer", None)],
            "channel": [("R", "channel", "Retail"), ("C", "channel", "Correspondent")],
            "msa": [("31080", "msa", None), ("12060", "msa", None)],
        }[group_by]
        groups = []
        default = {"servicer": "Big Bank, N.A.", "channel": "R", "msa": "31080"}
        for group, _field, label in values:
            key = "state" if group_by == "state" else group_by
            rows = [r for r in self.rows[release] if r.get(key, default.get(key)) == group]
            if servicer:
                rows = [r for r in rows if r.get("servicer", "Big Bank, N.A.") == servicer]
            groups.append(
                {
                    "group": group,
                    "label": label,
                    "active_loans": 1000 if group_by in ("state", "acq_year") else None,
                    "on_list": len(rows),
                    "share_on_list": len(rows) / 1000 if group_by == "state" else None,
                    "share_change_points": 0.1 if group_by == "state" else None,
                    "by_tier": {str(t): sum(r["tier"] == t for r in rows) for t in (1, 2, 3, 4)},
                    "new_this_release": sum(r["change_since_previous"] == "new" for r in rows),
                    "default_rate": None,
                }
            )
        return {"release": release, "group_by": group_by, "groups": groups}

    def watchlist_movement(self, release: str | None = None, servicer: str | None = None) -> dict:
        self._log("watchlist_movement", release=release, servicer=servicer)
        return {
            "release": self._release(release),
            "previous_release": "2026-03",
            "cells": [
                {"from_status": "not_listed", "to_status": "tier_1", "loans": 4, "upb": 1.0e6},
                {"from_status": "tier_2", "to_status": "tier_1", "loans": 2, "upb": 5.0e5},
                {"from_status": "tier_1", "to_status": "defaulted", "loans": 1, "upb": 2.0e5},
            ],
        }

    def review_queue(
        self, release: str | None = None, tier: int | None = None, servicer: str | None = None
    ) -> dict:
        self._log("review_queue", release=release, tier=tier, servicer=servicer)
        release = self._release(release)
        tiers = []
        for t in [tier] if tier else (1, 2, 3, 4):
            reviewed = [
                r
                for lid, r in self._reviewed(release).items()
                if any(row["loan_id"] == lid and row["tier"] == t for row in self.rows[release])
            ]
            tiers.append(
                {
                    "tier": t,
                    "order_source": TIER_ORDER[str(t)],
                    "tier_loans": LOANS_PER_TIER,
                    "reviewed": len(reviewed),
                    "confirmed": sum(r["decision"] == "confirm" for r in reviewed),
                    "dismissed": sum(r["decision"] == "dismiss" for r in reviewed),
                    "items": self._queue(release, t),
                }
            )
        return {"release": release, "size": QUEUE_SIZE, "tiers": tiers}

    def review(
        self, loan_id: str, release: str, decision: str, analyst: str, reason: str | None = None
    ) -> dict:
        self._log(
            "review", loan_id=loan_id, release=release, decision=decision, analyst=analyst, reason=reason
        )
        release = self._release(release)
        if reason and len(reason) > 1000:
            raise APIError(422, "The note is over 1,000 characters")
        queued = {r["loan_id"] for t in (1, 2, 3, 4) for r in self._queue(release, t)}
        if loan_id not in queued and loan_id not in self._reviewed(release):
            raise APIError(409, "Not in the review queue and no review for this release")
        review = {
            "loan_id": loan_id,
            "release": release,
            "decision": decision,
            "reason": reason,
            "reviewer": analyst,
            "decided_at": datetime(2026, 12, 13, 15, 0, tzinfo=UTC).isoformat(),
        }
        self.reviews_made.append(review)
        return review

    def reviews(self, page: int = 1, **filters: Any) -> dict:
        self._log("reviews", page=page, **filters)
        decision = filters.get("decision") or "confirm"
        latest = {(r["loan_id"], r["release"]): r for r in self.reviews_made}
        rows = [r for r in latest.values() if decision == "all" or r["decision"] == decision]
        if filters.get("reviewed_release"):
            rows = [r for r in rows if r["release"] == filters["reviewed_release"]]
        if filters.get("reviewer"):
            rows = [r for r in rows if r["reviewer"] == filters["reviewer"]]
        items = []
        for review in reversed(rows):
            row = next(x for x in self.rows[review["release"]] if x["loan_id"] == review["loan_id"])
            defaulted = row["rank_in_tier"] == 1
            items.append(
                {
                    "loan_id": review["loan_id"],
                    "review": review,
                    "at_review": {
                        "tier": row["tier"],
                        "rank_in_tier": row["rank_in_tier"],
                        "order_source": row["order_source"],
                        "pd_calibrated": row["pd_calibrated"],
                        "top_drivers": row["top_drivers"],
                    },
                    "live": {"release": LIVE, "on_list": True, "tier": row["tier"], "pd_calibrated": 0.2},
                    "outcome_so_far": {
                        "final_outcome": "defaulted" if defaulted else "active",
                        "outcome_month": "2026-05-01" if defaulted else None,
                    },
                }
            )
        return {
            "total": len(items),
            "defaulted": sum(i["outcome_so_far"]["final_outcome"] == "defaulted" for i in items),
            "page": page,
            "page_size": 100,
            "items": items[(page - 1) * 100 : page * 100],
        }

    def reviews_csv(self, **filters: Any) -> str:
        self._log("reviews_csv", **filters)
        return "loan_id\n" + "".join(i["loan_id"] + "\n" for i in self.reviews(**filters)["items"])

    def loan(self, loan_id: str, release: str | None = None) -> dict:
        self._log("loan", loan_id=loan_id, release=release)
        release = self._release(release)
        history = [
            {
                "month": f"2025-{m:02d}-01",
                "months_delinquent": m % 3,
                "in_forbearance": m == 4,
                "modified": False,
            }
            for m in range(1, 13)
        ]
        base = {
            "loan_id": loan_id,
            "release": release,
            "data_as_of": release,
            "acquisition_quarter": "2021Q2",
            "snapshot": {
                "credit_score": 642,
                "dti": 44,
                "orig_ltv": 92,
                "orig_cltv": 92,
                "orig_upb": 312000.0,
                "property_state": "TX",
                "msa": "19100",
                "months_delinquent_now": 2,
                "loan_age": 22,
            },
            "payment_history": history,
            "release_history": [
                {"release": PAST, "on_list": True, "tier": 2, "pd_calibrated": 0.1},
                {"release": LIVE, "on_list": True, "tier": 1, "pd_calibrated": 0.2},
            ],
            "latest_review": None,
        }
        if loan_id == GONE:
            return {
                **base,
                "status": "prepaid",
                "as_of_release": PAST,
                "on_list": False,
                "outcome": {"outcome": "prepaid", "outcome_month": "2026-05-01", "outcome_status": "so_far"},
            }
        if loan_id == UNLISTED:
            return {
                **base,
                "status": "active",
                "as_of_release": release,
                "on_list": False,
                "in_review_queue": False,
            }
        row = next((r for r in self.rows[release] if r["loan_id"] == loan_id), None)
        if row is None:
            raise APIError(404, "No loan with this ID was acquired from 2019 Q1 onward")
        queued = {r["loan_id"] for r in self._queue(release, row["tier"])}
        reviewed = self._reviewed(release).get(loan_id)
        return {
            **base,
            "status": "active",
            "as_of_release": release,
            "on_list": True,
            "in_review_queue": loan_id in queued,
            "flag": {"payment_trouble": True, "tier": row["tier"], "tier_reason": row["reason"]},
            "score": {
                "model_version": "2026-06_r1",
                "pd_calibrated": row["pd_calibrated"],
                "rank_in_tier": row["rank_in_tier"],
                "tier_loans": LOANS_PER_TIER,
                "top_drivers": row["top_drivers"],
            },
            "outcome": row["outcome"],
            "latest_review": reviewed,
        }

    def explain(self, loan_id: str, release: str | None = None) -> dict:
        self._log("explain", loan_id=loan_id, release=release)
        return {
            "status": "fallback",
            "release": "2026-06",
            "data_version": "a1b2c3d4e5f6789012ab",
            "confidence": "low",
            "grounded": None,
            "fallback_used": True,
            "answer": "Template explanation.",
            "explanation": {"narrative": f"Loan {loan_id} is 60 days late now.", "template": True},
            "citations": [],
            "tool_calls": [
                {"tool": "get_loan", "args": {"loan_id": loan_id}, "ok": True, "latency_ms": 9.4},
                {
                    "tool": "search_guidance",
                    "args": {"query": "60 days late", "k": 3},
                    "ok": False,
                    "error_code": "rag_unavailable",
                    "latency_ms": 0.3,
                },
            ],
        }

    def portfolio_summary(
        self,
        release: str | None = None,
        group_by: str = "acq_year",
        acq_year: int | None = None,
        state: str | None = None,
        servicer: str | None = None,
    ) -> dict:
        self._log(
            "portfolio_summary",
            release=release,
            group_by=group_by,
            acq_year=acq_year,
            state=state,
            servicer=servicer,
        )
        release = self._release(release)
        known = OUTCOMES[release] != "unknown"
        names = {
            "acq_year": [str(y) for y in YEARS],
            "state": list(STATES),
            "msa": ["19100", "26420"],
            "servicer": ["Big Bank, N.A.", "Mortgage Servicing LLC"],
        }
        if group_by == "acq_year" and acq_year:
            names["acq_year"] = [str(acq_year)]
        if group_by == "state" and state:
            names["state"] = [state]
        if servicer:
            names["servicer"] = [s for s in names["servicer"] if s == servicer]

        def row(group: str, k: int, n: int) -> dict:
            defaults = 10 + k if known else None
            return {
                "group": group,
                "active_loans": 1000 * n,
                "total_upb": 2.5e8 * n,
                "trouble_loans": (40 + k) * n,
                "loans_by_tier": {"1": 5 * n, "2": 10 * n, "3": 5 * n, "4": (20 + k) * n},
                "defaults_next_12m": defaults * n if known else None,
                "default_rate": defaults / 1000 if known else None,
                "outcome_status": OUTCOMES[release],
                "pd_p50": 0.1 if release != COMPLETE else None,
                "pd_p90": 0.4 if release != COMPLETE else None,
                "pd_p99": 0.8 if release != COMPLETE else None,
            }

        groups = [row(g, k, 1) for k, g in enumerate(names[group_by])]
        return {"release": release, "totals": row("All", 0, len(groups)), "groups": groups}

    def fairness_metros(self, release: str | None = None) -> dict:
        self._log("fairness_metros", release=release)
        release = self._release(release)
        # Three metros, counts the app can check by hand: 19100 has 100 applications, 31080 200, 35620 50.
        rows = [
            {"hmda_year": 2024, "msa": "19100", "applications": 100, "denials": 20, "denial_rate": 0.2,
             "minority": 40, "minority_denials": 12, "minority_denial_rate": 0.3,
             "age62": 25, "age62_denials": 10, "age62_denial_rate": 0.4},
            {"hmda_year": 2024, "msa": "31080", "applications": 200, "denials": 20, "denial_rate": 0.1,
             "minority": 50, "minority_denials": 5, "minority_denial_rate": 0.1,
             "age62": 60, "age62_denials": 6, "age62_denial_rate": 0.1},
            {"hmda_year": 2024, "msa": "35620", "applications": 50, "denials": 5, "denial_rate": 0.1,
             "minority": 0, "minority_denials": 0, "minority_denial_rate": None,
             "age62": 0, "age62_denials": 0, "age62_denial_rate": None},
        ]  # fmt: skip
        return {"release": release, "rows": rows}

    def fairness(self, release: str | None = None, group_type: str = "hmda_minority") -> dict:
        self._log("fairness", release=release, group_type=group_type)
        release = self._release(release)
        complete = OUTCOMES[release] == "complete"
        values = list(STATES) if group_type == "state" else list(SIDES)
        rows = []
        for scope, flagged in (("list", 50), ("queue", 10)):
            for k, value in enumerate(values):
                rows.append(
                    {
                        "scope": scope,
                        "group_type": group_type,
                        "group_value": value,
                        "active_loans": 1000,
                        "flagged_loans": flagged + 10 * k,
                        "flag_rate": (flagged + 10 * k) / 1000,
                        "precision": 0.2 + 0.05 * k if complete else None,
                        "recall": 0.5 if complete else None,
                        "mean_pd": 0.1,
                        "actual_rate": (0.2 + 0.05 * k) * (flagged + 10 * k) / 1000 / 0.5
                        if complete
                        else None,
                        "outcome_status": OUTCOMES[release],
                    }
                )
        return {"release": release, "hmda_year": 2024, "rows": rows}

    def model_registry(self) -> list[dict]:
        self._log("model_registry")
        return [
            {
                "model_version": version,
                "trained_at": trained,
                "train_releases": ["2024-03", "2024-06"],
                "holdout_release": holdout,
                "train_rows": 50000,
                "train_loans": 20000,
                "c_value": 0.1,
                "calib_a": 1.0,
                "calib_b": -2.0,
                "holdout_top_defaults_model": 40,
                "holdout_top_defaults_current": current,
                "holdout_pr_auc": 0.31,
                "calib_mean_pred_raw": 0.12,
                "calib_mean_pred": 0.09,
                "calib_actual": 0.09,
                "order_defaults_model": [20, 12, 9, 7],
                "order_defaults_rule": [22, 8, 9, 5],
                "promoted": decision == "promoted",
                "decision": decision,
                "decision_reason": reason,
            }
            for version, trained, holdout, current, decision, reason in (
                (
                    "2026-06_r1",
                    "2026-12-01T06:00:00Z",
                    "2025-06",
                    41,
                    "kept_current",
                    "Did not beat the model in use",
                ),
                ("2026-03_r1", "2026-09-01T06:00:00Z", "2025-03", None, "promoted", "First model"),
            )
        ]

    def design_check(self) -> dict:
        self._log("design_check")
        if self.design_check_body is None:
            raise APIError(404, "Not Found")
        return self.design_check_body

    def queue_results(self) -> dict:
        self._log("queue_results")
        if self.queue_results_body is None:
            raise APIError(404, "Not Found")
        return self.queue_results_body

    def ask(
        self,
        question: str,
        release: str | None = None,
        confirm_token: str | None = None,
        history: list[dict] | None = None,
    ) -> dict:
        self._log(
            "ask", question=question, release=release, confirm_token=confirm_token, history=history or []
        )
        release = self._release(release)
        base = {
            "trace_id": f"t{len(self.calls)}",
            "release": release,
            "grounded": None,
            "fallback_used": False,
            "warnings": [],
            "latency_ms": 900,
            "sql": None,
            "columns": [],
            "rows": [],
            "row_count": 0,
            "truncated": False,
            "explanation": None,
            "citations": [],
        }
        text = question.lower()
        if "race" in text:
            return {
                **base,
                "status": "refused",
                "route": "guardrail",
                "answer": "LoanSight does not infer or use borrowers' race, ethnicity, sex or age.",
            }
        if text.startswith("why"):
            lid = next((w for w in question.split() if w.count("-") == 2), loan_id(1, 1))
            return {
                **base,
                "status": "answered",
                "route": "explainer",
                "grounded": True,
                "confidence": "high",
                "answer": f"Loan {lid} is 60 days late now.",
                "tool_calls": [
                    {"tool": "get_loan", "args": {"loan_id": lid}, "ok": True, "latency_ms": 9.1},
                    {
                        "tool": "search_guidance",
                        "args": {"query": "60 days late, workout options", "k": 3},
                        "ok": True,
                        "latency_ms": 22.4,
                    },
                ],
                "explanation": {
                    "loan_id": lid,
                    "release": release,
                    "data_as_of": release,
                    "tier": 1,
                    "reason": REASONS[1],
                    "narrative": f"Loan {lid} is 60 days late now.",
                    "template": False,
                },
                "citations": [
                    {
                        "chunk_id": "c1",
                        "doc": "Servicing Guide",
                        "section_id": "D2-1-01",
                        "title": "Delinquency management",
                        "url": "https://servicing-guide.fanniemae.com/",
                    }
                ],
            }
        if "every loan" in text and not confirm_token:
            return {
                **base,
                "status": "needs_confirmation",
                "route": "analyst",
                "answer": "This query would scan about 2,400,000 rows. Run it anyway?",
                "estimated_rows": 2_400_000,
                "confirm_token": "tok-1",
            }
        if text == "which ones?" and not history:  # too vague: the agent asks back
            return {
                **base,
                "status": "needs_clarification",
                "route": "analyst",
                "answer": "Which loans: the whole list, or one tier?",
            }
        if "broken" in text:
            return {
                **base,
                "status": "error",
                "route": "analyst",
                "answer": "The query could not be built after 3 attempts.",
                "sql": "SELECT nonsense",
            }
        return {
            **base,
            "status": "answered",
            "route": "analyst",
            "tool_calls": [
                {
                    "tool": "run_sql",
                    "args": {"sql": "SELECT property_state, count(*) FROM listed_loans GROUP BY 1"},
                    "ok": True,
                    "latency_ms": 41.7,
                },
            ],
            "grounded": True,
            "confidence": "medium",
            "needs_review": "review" in text,
            "answer": "Texas has the most loans in tier 1.",
            "sql": "SELECT state, count(*) AS loans FROM watchlist WHERE tier = 1 GROUP BY 1 ORDER BY 2 DESC",
            "columns": ["state", "loans"],
            "rows": [["TX", 2], ["FL", 2], ["CA", 2]],
            "row_count": 3,
        }


class DownClient(FakeClient):
    """Every call fails as if the API were unreachable."""

    def __getattribute__(self, name: str) -> Any:
        if name in {"releases", "watchlist", "review_queue", "reviews", "loan", "health"}:
            import httpx

            def fail(*args: Any, **kwargs: Any) -> Any:
                raise httpx.ConnectError("connection refused")

            return fail
        return super().__getattribute__(name)
