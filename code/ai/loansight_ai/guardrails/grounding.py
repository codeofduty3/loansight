"""Grounding check: every number in a generated narrative must come from the evidence.

Evidence = tool results (SQL rows, score, drivers, loan profile) + the user's question. A narrative
number written with d decimals is grounded if some evidence value v satisfies round(v, d) == x,
or round(100*v, d) == x (fraction shown as a percent), or round(v/1000, d) / round(v/1e6, d) == x
(shown as "12.3K" / "1.2M"). Small integers (0-10) are exempt: ordinal and count words such as
"top 3" or "decile 10" are low-risk and very common.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

NUM_RE = re.compile(r"(?<![\w.])[-+]?\$?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(%|percent|[kKmM]\b)?")


def extract_numbers(text: str) -> list[tuple[str, float, int, str]]:
    """Return (raw, value, decimals, suffix) for each number in text."""
    out = []
    for m in NUM_RE.finditer(text or ""):
        whole, frac, suffix = m.group(1), m.group(2) or "", (m.group(3) or "").lower()
        value = float(whole.replace(",", "") + frac)
        out.append((m.group(0).strip(), value, max(0, len(frac) - 1), suffix))
    return out


def _evidence_values(evidence: Iterable[Any]) -> set[float]:
    vals: set[float] = set()

    def walk(x: Any) -> None:
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, (int, float)):
            vals.add(float(x))
        elif isinstance(x, str):
            for _, v, _, _ in extract_numbers(x):
                vals.add(v)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, (list, tuple, set)):
            for v in x:
                walk(v)

    for e in evidence:
        walk(e)
    return vals


def _matches(x: float, decimals: int, suffix: str, values: set[float]) -> bool:
    for v in values:
        candidates = [v, 100 * v] if suffix in ("%", "percent", "") else [v]
        if suffix in ("k",):
            candidates = [v / 1_000]
        elif suffix in ("m",):
            candidates = [v / 1_000_000]
        for c in candidates:
            if round(c, decimals) == x or round(abs(c), decimals) == x:
                return True
            # tolerate one less/more decimal of rounding noise (e.g. 4.349 shown as 4.35 or 4.3)
            if decimals > 0 and abs(c - x) <= 0.5 * 10 ** (-decimals) + 1e-9:
                return True
    return False


def check_grounding(narrative: str, evidence: Iterable[Any]) -> tuple[bool, list[str]]:
    values = _evidence_values(evidence)
    ungrounded = []
    for raw, x, d, suffix in extract_numbers(narrative):
        if d == 0 and suffix == "" and 0 <= x <= 10:
            continue
        if not _matches(x, d, suffix, values):
            ungrounded.append(raw)
    return (not ungrounded), ungrounded
