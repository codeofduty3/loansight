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
    data = [f for f in data if not f.startswith("tests/fixtures/")]
    assert not data, f"data and state files belong in S3, not Git (fixtures go in tests/fixtures/): {data}"


def test_fixtures_stay_small():
    fixtures = ROOT / "tests" / "fixtures"
    total = sum(p.stat().st_size for p in fixtures.rglob("*") if p.is_file())
    assert total < 5_000_000, f"tests/fixtures/ is {total / 1e6:.1f} MB; keep it under 5 MB"


def test_every_component_has_a_readme():
    for comp in ("common", "risk", "api", "app", "infra", "pipeline", "ai"):
        if (ROOT / comp).is_dir():
            assert (ROOT / comp / "README.md").exists(), f"{comp}/ needs a README.md"
