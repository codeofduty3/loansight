"""Reading serving/current.json and switching releases without a restart (issue P1's Done when)."""

import json
import shutil
import time
from pathlib import Path

import pytest
from conftest import build_serving, write_json
from fastapi.testclient import TestClient

from loansight_api.config import get_settings
from loansight_api.main import create_app
from loansight_api.serving import ServingState


def _pointer_file(root: Path) -> Path:
    return root / "serving" / "current.json"


def _live(client, api_key) -> list:
    return [r["release"] for r in client.get("/releases", headers={"X-API-Key": api_key}).json()]


def test_refresh_switches_to_a_new_release(client, api_key, serving_root):
    assert client.get("/health").json()["live_release"] == "2025-12"
    state: ServingState = client.app.state.serving
    old = state.current

    build_serving(serving_root, ["2025-06", "2025-12", "2026-06"], model_version="2026-06_r1")
    assert state.refresh() is True

    assert client.get("/health").json()["live_release"] == "2026-06"
    assert _live(client, api_key) == ["2026-06", "2025-12", "2025-06"]
    # The previous file stays usable for a request that took it before the switch.
    assert old.cursor().execute("SELECT count(*) FROM watchlist").fetchone()[0] == 24


def test_same_pointer_is_not_reloaded(client):
    state: ServingState = client.app.state.serving
    loaded = state.current
    assert state.refresh() is False
    assert state.current is loaded
    assert state.last_checked_at is not None


def test_background_refresh_switches_within_one_interval(env, serving_root, api_key):
    """Done when: pointing current.json at a new release switches the API within one refresh."""
    env.setenv("LOANSIGHT_SERVING_REFRESH_SECONDS", "0.2")
    get_settings.cache_clear()
    with TestClient(create_app()) as client:
        assert client.get("/health").json()["live_release"] == "2025-12"
        build_serving(serving_root, ["2025-12", "2026-06"], model_version="2026-06_r1")
        deadline = time.monotonic() + 0.2 * 10
        while time.monotonic() < deadline:
            if client.get("/health").json()["live_release"] == "2026-06":
                break
            time.sleep(0.05)
        assert client.get("/health").json()["live_release"] == "2026-06"
        assert _live(client, api_key) == ["2026-06", "2025-12"]


@pytest.mark.parametrize(
    "break_it",
    [
        pytest.param(lambda p: {**p, "sha256": "0" * 64}, id="wrong-sha256"),
        pytest.param(lambda p: {**p, "size_bytes": p["size_bytes"] + 1}, id="wrong-size"),
        pytest.param(lambda p: {**p, "path": "serving/2099-03/loansight.duckdb"}, id="file-missing"),
        pytest.param(lambda p: {**p, "schema_version": 2}, id="schema-version"),
        pytest.param(lambda p: {**p, "served_releases": ["2026-06", "2025-12"]}, id="releases-out-of-order"),
        pytest.param(lambda p: {**p, "served_releases": ["2025-12", "2026-06"]}, id="releases-not-in-file"),
    ],
)
def test_a_bad_pointer_keeps_the_live_release(client, serving_root, break_it):
    state: ServingState = client.app.state.serving
    loaded = state.current
    pointer = build_serving(serving_root, ["2025-03", "2025-12", "2026-06"], write_pointer=False)
    write_json(_pointer_file(serving_root), break_it(pointer))

    assert state.refresh() is False
    assert state.current is loaded
    assert state.last_error
    assert client.get("/health").json()["live_release"] == "2025-12"


def test_unreadable_pointer_keeps_the_live_release(client, serving_root):
    state: ServingState = client.app.state.serving
    _pointer_file(serving_root).write_text("{not json")
    assert state.refresh() is False
    assert client.get("/health").json()["live_release"] == "2025-12"
    _pointer_file(serving_root).unlink()
    assert state.refresh() is False
    assert client.get("/health").json()["live_release"] == "2025-12"


def test_starts_without_a_pointer_and_loads_it_when_it_appears(env, tmp_path, api_key):
    root = tmp_path / "later"
    env.setenv("LOANSIGHT_SERVING_POINTER", str(_pointer_file(root)))
    get_settings.cache_clear()
    with TestClient(create_app()) as client:
        assert client.get("/health").status_code == 503
        assert client.get("/releases", headers={"X-API-Key": api_key}).status_code == 503
        build_serving(root, ["2025-12"])
        assert client.app.state.serving.refresh() is True
        assert client.get("/health").status_code == 200


class FakeS3:
    """Serves objects from a local folder that stands for the bucket."""

    def __init__(self, bucket_root: Path, bucket: str = "lsbucket") -> None:
        self.root = bucket_root
        self.bucket = bucket
        self.downloads: list[str] = []
        self.reachable = True

    def _path(self, bucket: str, key: str) -> Path:
        assert bucket == self.bucket
        return self.root / key

    def get_object(self, Bucket, Key):
        data = self._path(Bucket, Key).read_bytes()
        return {"Body": type("Body", (), {"read": lambda self: data})()}

    def download_file(self, bucket, key, filename):
        self.downloads.append(key)
        shutil.copyfile(self._path(bucket, key), filename)

    def head_bucket(self, Bucket):
        if not self.reachable:
            raise ConnectionError("no route to S3")
        assert Bucket == self.bucket


def test_s3_pointer_downloads_once_per_file_and_checks_the_bucket(env, tmp_path, api_key):
    bucket_root = tmp_path / "s3"
    build_serving(bucket_root / "loansight", ["2025-06", "2025-12"], complete=("2025-06",))
    s3 = FakeS3(bucket_root)
    env.setenv("LOANSIGHT_SERVING_POINTER", "s3://lsbucket/loansight/serving/current.json")
    get_settings.cache_clear()
    with TestClient(create_app(s3_client=lambda: s3)) as client:
        assert client.get("/health").json() == {
            "status": "ok",
            "live_release": "2025-12",
            "serving_file": "ok",
            "s3": "ok",
            "sqlite": "ok",
            "llm": "ok",
        }
        assert s3.downloads == ["loansight/serving/2025-12/loansight.duckdb"]
        state: ServingState = client.app.state.serving
        assert state.refresh() is False
        assert len(s3.downloads) == 1

        pointer = build_serving(bucket_root / "loansight", ["2025-12", "2026-06"], model_version="2026-06_r1")
        assert state.refresh() is True
        assert s3.downloads[-1] == "loansight/serving/2026-06/loansight.duckdb"
        assert _live(client, api_key) == ["2026-06", "2025-12"]
        cached = sorted(p.name for p in (tmp_path / "cache").glob("*.duckdb"))
        assert f"{pointer['sha256']}.duckdb" in cached

        s3.reachable = False
        body = client.get("/health").json()
        assert (body["s3"], body["status"]) == ("unreachable", "degraded")


def test_pointer_file_format_matches_the_fixture(tmp_path):
    """The pointer the tests write has the same fields as the committed fixture pointer."""
    fixture = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "serving" / "current.json"
    built = build_serving(tmp_path, ["2025-12"], write_pointer=False)
    assert set(json.loads(fixture.read_text())) == set(built)


def _setting(con, name: str) -> str:
    return con.execute(f"SELECT current_setting('{name}')").fetchone()[0]


def test_duckdb_connections_are_capped(env, api_key, tmp_path):
    """Every DuckDB connection the API opens has its memory and threads capped: left to itself DuckDB
    sizes its cache from the machine, not the container, and a heavy query can get the container killed."""
    from loansight_api.gold import connect

    env.setenv("LOANSIGHT_DUCKDB_MEMORY_LIMIT", "300MB")
    env.setenv("LOANSIGHT_LAKE_DUCKDB_MEMORY_LIMIT", "200MB")
    env.setenv("LOANSIGHT_DUCKDB_THREADS", "1")
    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        cur = c.app.state.serving.current.cursor()
        assert _setting(cur, "memory_limit") == "286.1 MiB"  # 300 MB as DuckDB reports it
        assert _setting(cur, "threads") == 1
        gold, silver = c.app.state.gold, c.app.state.silver
        assert (gold.memory_limit, gold.threads) == ("200MB", 1)
        assert (silver.memory_limit, silver.threads) == ("200MB", 1)
    lake = connect(str(tmp_path), "200MB", 1)
    assert (_setting(lake, "memory_limit"), _setting(lake, "threads")) == ("190.7 MiB", 1)


def _reload(client, key=None):
    headers = {"X-API-Key": key} if key is not None else {}
    return client.post("/serving/reload", headers=headers)


def test_reload_switches_now_and_says_so(client, api_key, serving_root):
    """export_serving calls this after it writes the pointer: the new file is live at once."""
    assert _reload(client, api_key).json()["changed"] is False  # same pointer: nothing to do
    build_serving(serving_root, ["2025-06", "2025-12", "2026-06"], model_version="2026-06_r1")

    body = _reload(client, api_key).json()

    assert body["changed"] is True
    assert body["live_release"] == "2026-06"
    assert client.get("/health").json()["live_release"] == "2026-06"


def test_reload_needs_the_api_key(client, api_key):
    assert _reload(client).status_code == 401
    assert _reload(client, "wrong").status_code == 401


def test_reload_with_a_bad_pointer_is_503_and_keeps_the_release(client, api_key, serving_root):
    pointer = build_serving(serving_root, ["2025-03", "2025-12", "2026-06"], write_pointer=False)
    write_json(_pointer_file(serving_root), {**pointer, "schema_version": 0})

    response = _reload(client, api_key)

    assert response.status_code == 503
    assert client.get("/health").json()["live_release"] == "2025-12"
