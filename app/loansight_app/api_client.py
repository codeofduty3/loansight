"""The only way the app reaches data: calls to the LoanSight API with the shared key.

One method per operation the app uses in ``docs/api/openapi.yaml``. Errors come back as
:class:`APIError` with the HTTP status and the API's ``detail``; network failures stay
``httpx.HTTPError`` so the pages can tell "the API said no" from "the API is not there".
"""

from __future__ import annotations

from typing import Any

import httpx

AGENT_TIMEOUT = 45.0  # seconds: an agent makes one or two LLM calls, usually 5–10 seconds each


class APIError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail


def _clean(params: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in params.items() if v is not None and v != ""}


def _raise_for(response: httpx.Response) -> None:
    if response.is_success:
        return
    try:
        detail = response.json().get("detail", response.text)
    except ValueError:
        detail = response.text
    if not isinstance(detail, str):  # FastAPI validation errors are a list
        detail = str(detail)
    raise APIError(response.status_code, detail)


class LoanSightClient:
    def __init__(self, base_url: str, api_key: str, timeout: float = 15.0) -> None:
        self._http = httpx.Client(base_url=base_url, headers={"X-API-Key": api_key}, timeout=timeout)

    # Generic calls

    def get(self, path: str, **params: Any) -> Any:
        response = self._http.get(path, params=_clean(params))
        _raise_for(response)
        return response.json()

    def get_csv(self, path: str, **params: Any) -> str:
        response = self._http.get(path, params=_clean({**params, "format": "csv"}))
        _raise_for(response)
        return response.text

    def post(
        self, path: str, body: dict, headers: dict[str, str] | None = None, timeout: float | None = None
    ) -> Any:
        response = self._http.post(
            path, json=_clean(body), headers=headers, timeout=timeout or httpx.USE_CLIENT_DEFAULT
        )
        _raise_for(response)
        return response.json()

    # Service and releases

    def health(self) -> dict:
        """The health body, also when the API answers 503 (``status: down``)."""
        response = self._http.get("/health")
        if response.status_code == 503:
            return response.json()
        _raise_for(response)
        return response.json()

    def releases(self) -> list[dict]:
        return self.get("/releases")

    # Loans and the payment-trouble list

    def loan(self, loan_id: str, release: str | None = None) -> dict:
        return self.get(f"/loans/{loan_id}", release=release)

    def watchlist(self, release: str | None = None, page: int = 1, **filters: Any) -> dict:
        return self.get("/watchlist", release=release, page=page, **filters)

    def watchlist_csv(self, release: str | None = None, **filters: Any) -> str:
        return self.get_csv("/watchlist", release=release, **filters)

    def watchlist_summary(self, release: str | None, group_by: str, servicer: str | None = None) -> dict:
        return self.get("/watchlist/summary", release=release, group_by=group_by, servicer=servicer)

    def watchlist_movement(self, release: str | None = None, servicer: str | None = None) -> dict:
        return self.get("/watchlist/movement", release=release, servicer=servicer)

    # Reviews

    def review_queue(
        self, release: str | None = None, tier: int | None = None, servicer: str | None = None
    ) -> dict:
        return self.get("/review-queue", release=release, tier=tier, servicer=servicer)

    def review(
        self, loan_id: str, release: str, decision: str, analyst: str, reason: str | None = None
    ) -> dict:
        return self.post(
            f"/watchlist/{loan_id}/review",
            {"release": release, "decision": decision, "reason": reason},
            headers={"X-Analyst": analyst},
        )

    def reviews(self, page: int = 1, **filters: Any) -> dict:
        return self.get("/reviews", page=page, **filters)

    def reviews_csv(self, **filters: Any) -> str:
        return self.get_csv("/reviews", **filters)

    # Portfolio, fairness and the model

    def portfolio_summary(
        self,
        release: str | None = None,
        group_by: str = "acq_year",
        acq_year: int | None = None,
        state: str | None = None,
        servicer: str | None = None,
    ) -> dict:
        return self.get(
            "/portfolio/summary",
            release=release,
            group_by=group_by,
            acq_year=acq_year,
            state=state,
            servicer=servicer,
        )

    def fairness(self, release: str | None = None, group_type: str = "hmda_minority") -> dict:
        return self.get("/fairness", release=release, group_type=group_type)

    def fairness_metros(self, release: str | None = None) -> dict:
        return self.get("/fairness/metros", release=release)

    def model_registry(self) -> list[dict]:
        return self.get("/model/registry")

    def design_check(self) -> dict:
        return self.get("/model/design-check")

    def queue_results(self) -> dict:
        return self.get("/model/queue-results")

    # Agents

    def explain(self, loan_id: str, release: str | None = None) -> dict:
        return self.post("/explain", {"loan_id": loan_id, "release": release}, timeout=AGENT_TIMEOUT)

    def ask(
        self,
        question: str,
        release: str | None = None,
        confirm_token: str | None = None,
        history: list[dict] | None = None,
    ) -> dict:
        """``history``: the earlier turns, each {question, answer, release}, oldest first."""
        body = {
            "question": question,
            "release": release,
            "confirm_token": confirm_token,
            "history": history or [],
        }
        return self.post("/ask", body, timeout=AGENT_TIMEOUT)
