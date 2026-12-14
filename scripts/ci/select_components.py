"""Decide which CI jobs run. Reads the paths-filter result; writes GitHub Actions outputs.

On a pull request, a component is tested when its files, common/ or the CI itself changed;
common, api and ai also run when tests/fixtures/ (the serving fixture they test on) changed.
On a push or a manual run, every component that exists is tested.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

COMPONENTS = ["common", "risk", "api", "app", "pipeline", "ai"]
# Images CI builds (never pushes): name -> (Dockerfile, build context)
IMAGES = {
    "api": ("api/Dockerfile", "."),
    "app": ("app/Dockerfile", "."),
    "pipeline": ("pipeline/docker/Dockerfile", "."),
}


def is_testable(comp: str) -> bool:
    d = Path(comp)
    markers = ("pyproject.toml", "requirements-dev.txt", "requirements.txt")
    return d.is_dir() and any((d / f).exists() for f in markers)


def main() -> None:
    changed = set(json.loads(os.environ.get("CHANGES") or "[]"))
    run_all = os.environ.get("EVENT") != "pull_request" or "ci" in changed
    components = [c for c in COMPONENTS if is_testable(c) and (run_all or c in changed)]
    images = [
        {"name": name, "dockerfile": dockerfile, "context": context}
        for name, (dockerfile, context) in IMAGES.items()
        if name in components and Path(dockerfile).exists()
    ]
    infra = Path("infra").is_dir() and (run_all or "infra" in changed)
    outputs = {"components": json.dumps(components), "images": json.dumps(images), "infra": json.dumps(infra)}
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as fh:
        for key, value in outputs.items():
            fh.write(f"{key}={value}\n")
    print(json.dumps(outputs, indent=2))


if __name__ == "__main__":
    main()
