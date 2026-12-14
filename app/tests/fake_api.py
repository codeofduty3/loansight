"""An in-memory stand-in for LoanSightClient that answers in the shapes of docs/api/openapi.yaml.

It keeps the review rules the spec gives: each tier's queue is its ``QUEUE_SIZE`` unreviewed
loans with the lowest ``rank_in_tier``; a reviewed loan leaves and the next one fills in; a loan
can be reviewed while queued or once it has a review for that release, otherwise 409; a dismissal
needs a reason (422). Every call is recorded in ``calls`` so tests can check the parameters sent.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from loansight_app.api_client import APIError

LIVE, PAST = "2026-06", "2026-03"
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
        self.reviews_made: list[dict] = []
        self.rows = {
            rel: [_row(t, n, rel) for t in (1, 2, 3, 4) for n in range(1, LOANS_PER_TIER + 1)]
            for rel in (LIVE, PAST)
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
            {"release": LIVE, "is_live": True, "outcome_status": "unknown", "tier_order": TIER_ORDER},
            {"release": PAST, "is_live": False, "outcome_status": "so_far", "tier_order": TIER_ORDER},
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

    def watchlist_summary(self, release: str | None, group_by: str) -> dict:
        self._log("watchlist_summary", release=release, group_by=group_by)
        release = self._release(release)
        groups = []
        for state in STATES:
            rows = [r for r in self.rows[release] if r["state"] == state]
            groups.append(
                {
                    "group": state,
                    "active_loans": 1000,
                    "on_list": len(rows),
                    "share_on_list": len(rows) / 1000,
                    "share_change_points": 0.1,
                    "by_tier": {str(t): sum(r["tier"] == t for r in rows) for t in (1, 2, 3, 4)},
                    "new_this_release": sum(r["change_since_previous"] == "new" for r in rows),
                    "default_rate": None,
                }
            )
        return {"release": release, "group_by": group_by, "groups": groups}

    def watchlist_movement(self, release: str | None = None) -> dict:
        self._log("watchlist_movement", release=release)
        return {
            "release": self._release(release),
            "previous_release": "2026-03",
            "cells": [
                {"from_status": "not_listed", "to_status": "tier_1", "loans": 4, "upb": 1.0e6},
                {"from_status": "tier_2", "to_status": "tier_1", "loans": 2, "upb": 5.0e5},
                {"from_status": "tier_1", "to_status": "defaulted", "loans": 1, "upb": 2.0e5},
            ],
        }

    def review_queue(self, release: str | None = None, tier: int | None = None) -> dict:
        self._log("review_queue", release=release, tier=tier)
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
            "confidence": "low",
            "grounded": None,
            "fallback_used": True,
            "answer": "Template explanation.",
            "explanation": {"narrative": f"Loan {loan_id} is 60 days late now.", "template": True},
            "citations": [],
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
