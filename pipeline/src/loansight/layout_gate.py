"""gate_layout (D3): pick a quarter file's layout from layouts.yaml.

The files have no header row, so the field count is what identifies a layout
(proposal 5.4, "Handle layout changes"). This streams the first lines of each
data file inside the zip, without extracting it, and matches the count against
the known layouts. No match -> RuntimeError, and the quarter fails with
"new layout: map it in layouts.yaml" before anything is loaded. The Spark job
re-checks every row of the whole file afterwards.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import yaml

SAMPLE_LINES = 2000


def load_layouts(layouts_path: str | Path) -> list[dict]:
    return yaml.safe_load(Path(layouts_path).read_text())["layouts"]


def zip_field_counts(zip_path: str | Path, sample_lines: int = SAMPLE_LINES) -> set[int]:
    """Field counts seen in the first sample_lines of each data file in the zip."""
    counts: set[int] = set()
    with zipfile.ZipFile(zip_path) as zf:
        members = [m for m in zf.namelist() if m.lower().endswith((".csv", ".txt"))]
        if not members:
            raise RuntimeError(f"{zip_path}: no .csv/.txt data file inside the zip")
        for member in members:
            with zf.open(member) as fh:
                text = io.TextIOWrapper(fh, encoding="utf-8", errors="replace")
                for i, line in enumerate(text):
                    if i >= sample_lines:
                        break
                    counts.add(line.rstrip("\r\n").count("|") + 1)
    return counts


def gate(zip_path: str | Path, layouts_path: str | Path) -> dict:
    """Return the matching layout's {"version", "field_count"} or raise."""
    counts = zip_field_counts(zip_path)
    layouts = load_layouts(layouts_path)
    if len(counts) == 1:
        (count,) = counts
        for layout in layouts:
            if layout["field_count"] == count:
                return {"version": layout["version"], "field_count": count}
    known = ", ".join(str(layout["field_count"]) for layout in layouts)
    raise RuntimeError(
        f"{Path(zip_path).name}: rows have {sorted(counts)} fields, known layouts have {known}. "
        "New layout: map it in layouts.yaml before loading."
    )
