"""The only way the app reaches data: calls to the LoanSight API with the shared key."""

from __future__ import annotations

from typing import Any

import httpx


class LoanSightClient:
    def __init__(self, base_url: str, api_key: str, timeout: float = 15.0) -> None:
        self._http = httpx.Client(base_url=base_url, headers={"X-API-Key": api_key}, timeout=timeout)

    def get(self, path: str, **params: Any) -> Any:
        response = self._http.get(path, params={k: v for k, v in params.items() if v is not None})
        response.raise_for_status()
        return response.json()

    def health(self) -> dict:
        return self.get("/health")
