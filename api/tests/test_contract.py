"""The running app must match docs/api/openapi.yaml, the contract the app and agents build against."""

from pathlib import Path

import pytest
import yaml

SPEC_PATH = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.yaml"
METHODS = {"get", "post", "put", "patch", "delete"}


def operations(paths: dict) -> dict[tuple[str, str], str | None]:
    return {
        (path, method): op.get("operationId")
        for path, item in paths.items()
        for method, op in item.items()
        if method in METHODS
    }


@pytest.fixture(scope="module")
def spec_ops():
    return operations(yaml.safe_load(SPEC_PATH.read_text())["paths"])


def test_every_route_is_in_the_spec(client, spec_ops):
    app_ops = operations(client.get("/openapi.json").json()["paths"])
    extra = {k: v for k, v in app_ops.items() if k not in spec_ops}
    assert not extra, f"routes not in docs/api/openapi.yaml (add them to the spec in the same PR): {extra}"
    wrong_ids = {k: (v, spec_ops[k]) for k, v in app_ops.items() if spec_ops[k] != v}
    assert not wrong_ids, f"operationId differs from the spec (app, spec): {wrong_ids}"


@pytest.mark.xfail(reason="endpoints arrive in issues P1-P3; remove this mark when done", strict=False)
def test_every_spec_operation_is_implemented(client, spec_ops):
    app_ops = operations(client.get("/openapi.json").json()["paths"])
    missing = sorted(k for k in spec_ops if k not in app_ops)
    assert not missing, f"in the spec but not implemented: {missing}"
