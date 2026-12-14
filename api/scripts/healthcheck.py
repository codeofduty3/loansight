"""The image's Docker health check: the API is healthy when it answers ``/health``.

200 (``ok`` or ``degraded``) and 503 (``down``: no serving file yet) both pass. A 503 means the API runs
but has no data, which is the pipeline's to fix, not the deploy's, so a deploy shouldn't fail on it;
``/health`` still reports ``down``. Anything else, or no answer, fails.
"""

from __future__ import annotations

import sys
import urllib.error
import urllib.request

URL = "http://127.0.0.1:8000/health"
ANSWERS = {200, 503}


def check(url: str = URL, timeout: float = 2.0) -> int:
    """Exit code for Docker: 0 when ``url`` answers 200 or 503, else 1."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 (a fixed local URL)
            code = resp.status
    except urllib.error.HTTPError as err:
        code = err.code
    except (urllib.error.URLError, OSError):
        return 1
    return 0 if code in ANSWERS else 1


if __name__ == "__main__":
    sys.exit(check())
