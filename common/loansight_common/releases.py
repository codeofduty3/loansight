"""Release months: a release is identified by its quarter-end data-as-of month, ``YYYY-MM``."""

from __future__ import annotations

import re
from datetime import date

RELEASE_PATTERN = re.compile(r"^(\d{4})-(03|06|09|12)$")


def parse_release(value: str) -> date:
    """Turn ``"2026-06"`` into ``date(2026, 6, 1)``; reject anything that is not a quarter-end month."""
    match = RELEASE_PATTERN.match(value)
    if not match:
        raise ValueError(f"not a release month (YYYY-MM, quarter-end): {value!r}")
    return date(int(match.group(1)), int(match.group(2)), 1)


def format_release(month: date) -> str:
    """Turn a date in a quarter-end month into ``"YYYY-MM"``."""
    if month.month not in (3, 6, 9, 12):
        raise ValueError(f"not a quarter-end month: {month.isoformat()}")
    return f"{month.year:04d}-{month.month:02d}"


def previous_release(value: str) -> str:
    """The release one quarter before ``value``."""
    month = parse_release(value)
    year, mon = (month.year, month.month - 3) if month.month > 3 else (month.year - 1, 12)
    return format_release(date(year, mon, 1))
