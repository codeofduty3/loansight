"""Latency of ``/ask`` and ``/explain`` against a running API (issue P3: p95 under 10 seconds).

    LOANSIGHT_API_KEY=... api/.venv/bin/python api/scripts/latency.py \\
        --url http://localhost:8000 --ask 3 --loan-id <id> --loan-id <id> ...

Requests go one at a time. Each response's ``usage`` gives the tokens it used, and the next request waits
until the last minute's tokens leave room for it under ``--tpm``: Groq's free tier allows 8,000 tokens a
minute per model, and a call over the limit would go to the fallback model instead of measuring Groq.
Prints the wall-clock time per request, then n, p50, p95 and max per endpoint.
"""

from __future__ import annotations

import argparse
import math
import os
import time
from collections import deque

import httpx

QUESTIONS = [
    "How many listed loans are there in each tier?",
    "What is the average credit score of the listed loans in each tier?",
    "Which five states have the most listed loans?",
    "What is the average debt-to-income ratio of the listed loans by tier?",
    "How many listed loans are there by loan purpose?",
    "What share of listed loans are in forbearance?",
    "How many listed loans were originated in 2019?",
    "What is the median original interest rate of the listed loans?",
    "Which channel has the most listed loans?",
    "How many listed loans have at least one payment 30 days late in the last 12 months?",
    "What is the average original loan-to-value ratio by tier?",
    "How many listed loans have a co-borrower?",
    "Which ten metropolitan areas have the most listed loans?",
    "What is the average loan age of listed loans in tier 4?",
    "How many listed loans are in each property type?",
    "What is the average unpaid balance of listed loans by state for the top five states?",
    "How many listed loans were originated in each acquisition quarter?",
    "What is the distribution of credit scores among tier 1 listed loans?",
    "How many listed loans are single-family versus condo?",
    "What share of listed loans are first-time homebuyers?",
]
# Tokens to expect before an endpoint has answered once (the SQL prompt alone is about 4,700).
FIRST_GUESS = {"/ask": 6000, "/explain": 2500}


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile: with few requests, p95 is the slowest one."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--ask", type=int, default=3, help="questions to send to /ask (at most 20)")
    ap.add_argument("--loan-id", action="append", default=[], help="a listed loan to send to /explain")
    ap.add_argument("--tpm", type=int, default=7500, help="tokens a minute to stay under")
    args = ap.parse_args()

    requests = [("/ask", {"question": q}) for q in QUESTIONS[: args.ask]]
    requests += [("/explain", {"loan_id": loan_id}) for loan_id in args.loan_id]
    headers = {"X-API-Key": os.environ["LOANSIGHT_API_KEY"]}
    expected = dict(FIRST_GUESS)
    spent: deque[tuple[float, int]] = deque()  # (when, tokens) over the last minute
    times: dict[str, list[float]] = {"/ask": [], "/explain": []}

    with httpx.Client(base_url=args.url, headers=headers, timeout=90) as client:
        for path, body in requests:
            while True:
                now = time.monotonic()
                while spent and now - spent[0][0] > 60:
                    spent.popleft()
                if not spent or sum(t for _, t in spent) + expected[path] <= args.tpm:
                    break
                time.sleep(60 - (now - spent[0][0]) + 0.5)
            t0 = time.perf_counter()
            r = client.post(path, json=body)
            seconds = time.perf_counter() - t0
            r.raise_for_status()
            out = r.json()
            usage = out.get("usage") or {}
            tokens = usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)
            spent.append((time.monotonic(), tokens))
            expected[path] = max(tokens, 1)
            times[path].append(seconds)
            print(
                f"{path:9} {seconds:6.2f} s  status={out['status']} confidence={out.get('confidence')} "
                f"needs_review={out.get('needs_review')} tokens={tokens} models={usage.get('models')}"
            )

    for path, values in times.items():
        if values:
            print(
                f"{path:9} n={len(values)}  p50={percentile(values, 50):.2f} s  "
                f"p95={percentile(values, 95):.2f} s  max={max(values):.2f} s"
            )


if __name__ == "__main__":
    main()
