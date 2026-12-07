"""Fail if a Markdown file in the repo links to a local file that doesn't exist.

Checks relative links and images in every tracked *.md file (web links are not fetched).
Run: python scripts/check_links.py
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE = re.compile(r"^\s*(```|~~~)")
SKIP = ("http://", "https://", "mailto:", "#", "tel:")


def tracked_markdown(root: Path) -> list[Path]:
    out = subprocess.run(["git", "ls-files", "*.md"], cwd=root, capture_output=True, text=True, check=True)
    return [root / line for line in out.stdout.splitlines() if line]


def broken_links(path: Path) -> list[tuple[int, str]]:
    broken, in_fence = [], False
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for target in LINK.findall(re.sub(r"`[^`]*`", "", line)):
            if target.startswith(SKIP):
                continue
            file_part = unquote(target.split("#", 1)[0])
            if file_part and not (path.parent / file_part).exists():
                broken.append((lineno, target))
    return broken


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    failures = 0
    for md in tracked_markdown(root):
        for lineno, target in broken_links(md):
            print(f"{md.relative_to(root)}:{lineno}: broken link -> {target}")
            failures += 1
    print(f"{failures} broken link(s)" if failures else "all local links resolve")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
