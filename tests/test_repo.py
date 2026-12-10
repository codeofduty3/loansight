"""Repo-wide checks that don't belong to one component."""

import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def tracked(pattern: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", pattern], cwd=ROOT, capture_output=True, text=True, check=True)
    return out.stdout.split()


def test_openapi_spec_parses():
    spec = yaml.safe_load((ROOT / "docs/api/openapi.yaml").read_text())
    assert spec["openapi"].startswith("3.1")
    assert "/health" in spec["paths"]


def test_no_env_files_committed():
    candidates = tracked("*.env") + tracked("*.env.*") + tracked("*secrets.toml")
    env_files = [f for f in candidates if not f.endswith(".example")]
    assert not env_files, f"secrets files must not be committed: {env_files}"


def test_no_data_files_committed():
    data = [f for ext in ("*.parquet", "*.duckdb", "*.zip", "*.tfstate", "*.sqlite") for f in tracked(ext)]
    assert not data, f"data and state files belong in S3 or the DVC remote, not Git: {data}"


def test_fixtures_stay_small():
    # Files in Git only; the DVC-tracked serving fixture has its own 4 MB cap in build_fixture.py.
    total = sum((ROOT / f).stat().st_size for f in tracked("tests/fixtures/") if (ROOT / f).is_file())
    assert total < 5_000_000, f"tests/fixtures/ is {total / 1e6:.1f} MB in Git; keep it under 5 MB"


def test_every_component_has_a_readme():
    for comp in ("common", "risk", "api", "app", "infra", "pipeline", "ai"):
        if (ROOT / comp).is_dir():
            assert (ROOT / comp / "README.md").exists(), f"{comp}/ needs a README.md"
