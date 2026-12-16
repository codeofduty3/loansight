"""Unit tests for the fannie_release ingestion logic, with the API mocked.

Covers the D1 acceptance: a mocked run lists every quarter 2019Q1 -> newest,
downloads at most two at a time, retries with a fresh signed link, and writes
a manifest with SHA-256, size and row count per quarter. No network, no AWS,
no Airflow needed (the one DAG-shape test skips itself when Airflow is absent).
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import threading
import zipfile
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

from loansight import files, release, storage  # noqa: E402
from loansight.config import current_quarter, get_settings  # noqa: E402
from loansight.fannie_api import FannieMaeApiSource, RemoteFile  # noqa: E402

API = "https://api.example.test/v1"
TOKEN_URL = "https://auth.example.test/token"
SIGNED = "https://signed.example.test"
RELEASE_DATE = "2026-11-18"
ROWS_PER_QUARTER = 7


def small_zip(quarter: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{quarter}.csv", "".join(f"{quarter}|{i}\n" for i in range(ROWS_PER_QUARTER)))
    return buf.getvalue()


class FakeResponse:
    def __init__(self, json_body=None, body: bytes = b"", status: int = 200):
        self._json = json_body
        self.body = body
        self.status_code = status
        self.headers = {"Content-Type": "application/json" if json_body is not None else "application/zip"}
        self.text = json.dumps(json_body) if json_body is not None else ""

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"status {self.status_code}")

    def iter_content(self, chunk_size):
        yield self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeFannieApi:
    """Stands in for requests.Session: token, listing, signed links, downloads."""

    def __init__(self, quarters: list[str], fail_first_download: bool = False):
        self.zips = {q: small_zip(q) for q in quarters}
        self.signed_url_calls: dict[str, int] = dict.fromkeys(quarters, 0)
        self.fail_first_download = fail_first_download
        self.failed_once: set[str] = set()
        self.lock = threading.Lock()
        self.concurrent = 0
        self.peak_concurrent = 0
        self.barrier: threading.Barrier | None = None

    def post(self, url, data=None, auth=None, timeout=None):
        assert url == TOKEN_URL
        return FakeResponse({"access_token": "tok", "expires_in": 3600})

    def get(self, url, params=None, headers=None, stream=False, timeout=None):
        if url == f"{API}/loan-performance/files":
            return FakeResponse(
                {
                    "data": [
                        {"fileName": f"{q}.zip", "lastModified": RELEASE_DATE, "size": len(b)}
                        for q, b in self.zips.items()
                    ]
                }
            )
        if url.startswith(f"{API}/loan-performance/files/") and url.endswith("/url"):
            quarter = url.rsplit("/", 2)[-2].removesuffix(".zip")
            self.signed_url_calls[quarter] += 1
            return FakeResponse({"url": f"{SIGNED}/{quarter}.zip?try={self.signed_url_calls[quarter]}"})
        if url.startswith(f"{SIGNED}/"):
            quarter = url.rsplit("/", 1)[-1].split(".zip")[0]
            if self.fail_first_download and quarter not in self.failed_once:
                self.failed_once.add(quarter)
                return FakeResponse(status=503)
            with self.lock:
                self.concurrent += 1
                self.peak_concurrent = max(self.peak_concurrent, self.concurrent)
            try:
                if self.barrier is not None:
                    self.barrier.wait(timeout=20)
                return FakeResponse(body=self.zips[quarter])
            finally:
                with self.lock:
                    self.concurrent -= 1
        raise AssertionError(f"unexpected URL {url}")


@pytest.fixture
def fake_s3(monkeypatch):
    """In-memory stand-ins for the storage helpers release.py uses."""
    box = {"json": {}, "files": {}}

    def put_json(cfg, key, obj):
        box["json"][key] = json.loads(json.dumps(obj, default=str))
        return f"s3://{cfg.s3_bucket}/{key}"

    def upload_file(cfg, local_path, key, metadata=None):
        box["files"][key] = Path(local_path).read_bytes()
        return f"s3://{cfg.s3_bucket}/{key}"

    monkeypatch.setattr(storage, "get_json", lambda cfg, key: box["json"].get(key))
    monkeypatch.setattr(storage, "put_json", put_json)
    monkeypatch.setattr(storage, "upload_file", upload_file)
    return box


@pytest.fixture
def api_env(monkeypatch, tmp_path):
    monkeypatch.setenv("SHARED_DIR", str(tmp_path / "shared"))
    monkeypatch.setenv("S3_BUCKET", "loansight-test")
    monkeypatch.delenv("S3_ROOT", raising=False)
    monkeypatch.setenv("FANNIE_TOKEN_URL", TOKEN_URL)
    monkeypatch.setenv("FANNIE_CLIENT_ID", "id")
    monkeypatch.setenv("FANNIE_CLIENT_SECRET", "secret")
    monkeypatch.setenv("FANNIE_API_BASE", API)
    monkeypatch.setenv("FANNIE_LIST_PATH", "/loan-performance/files")
    monkeypatch.setenv("FANNIE_FILE_URL_PATH", "/loan-performance/files/{file}/url")


def source_for(fake: FakeFannieApi):
    return FannieMaeApiSource(get_settings(), session=fake)


def test_default_scope_runs_from_2019q1_to_today(monkeypatch):
    monkeypatch.delenv("FANNIE_QUARTERS", raising=False)
    quarters = get_settings().fannie_quarters
    assert quarters[0] == "2019Q1"
    assert quarters[-1] == current_quarter()
    assert len(quarters) >= 28  # 2019Q1-2025Q4 alone is 28


def test_current_quarter():
    assert current_quarter(date(2026, 12, 8)) == "2026Q4"
    assert current_quarter(date(2026, 1, 1)) == "2026Q1"


def test_release_label_falls_back_to_newest_quarter():
    unversioned = [
        RemoteFile(name="2019Q1.zip", quarter="2019Q1", version="unversioned"),
        RemoteFile(name="2025Q3.zip", quarter="2025Q3", version="unversioned"),
    ]
    assert release.release_label(unversioned) == "r-2025Q3"


def test_release_month_is_the_newest_quarters_end():
    detected = {"files": [{"quarter": q} for q in ("2019Q1", "2026Q1", "2026Q2")]}
    assert release.release_month(detected) == "2026-06"
    assert release.release_month({"files": [{"quarter": "2019Q1"}]}) == "2019-03"
    assert release.release_month({"files": [{"quarter": "2025Q3"}]}) == "2025-09"


def test_detect_short_circuits_on_same_release(api_env, fake_s3, monkeypatch):
    monkeypatch.setenv("FANNIE_QUARTERS", "2019Q1-2019Q2")
    cfg = get_settings()
    fake = FakeFannieApi(["2019Q1", "2019Q2"])

    detected = release.detect(cfg, source_for(fake))
    assert detected is not None
    assert detected["release"] == RELEASE_DATE
    assert [f["quarter"] for f in detected["files"]] == ["2019Q1", "2019Q2"]

    fake_s3["json"][release.LATEST_KEY] = {"release": RELEASE_DATE}
    assert release.detect(cfg, source_for(fake)) is None


def test_plan_quarters_fails_on_a_hole(api_env, monkeypatch):
    monkeypatch.setenv("FANNIE_QUARTERS", "2019Q1-2019Q3")
    cfg = get_settings()
    fake = FakeFannieApi(["2019Q1", "2019Q3"])  # 2019Q2 missing
    detected = {"release": RELEASE_DATE, "files": [f.to_dict() for f in source_for(fake).list_files()]}
    with pytest.raises(RuntimeError, match="2019Q2"):
        release.plan_quarters(cfg, detected)


def test_mocked_run_lists_all_downloads_two_at_a_time_writes_manifest(api_env, fake_s3, monkeypatch):
    monkeypatch.setenv("FANNIE_QUARTERS", "2019Q1-2025Q4")  # 28 quarters, an even number
    cfg = get_settings()
    quarters = cfg.fannie_quarters
    fake = FakeFannieApi(quarters)
    fake.barrier = threading.Barrier(2)  # both download slots must be busy at once

    manifest = release.run(cfg, source_for(fake), max_parallel=2)

    assert manifest is not None
    assert manifest["quarter_count"] == len(quarters) == 28
    assert [r["quarter"] for r in manifest["quarters"]] == quarters
    assert fake.peak_concurrent == 2
    for rec in manifest["quarters"]:
        body = fake.zips[rec["quarter"]]
        assert rec["sha256"] == hashlib.sha256(body).hexdigest()
        assert rec["size_bytes"] == len(body)
        assert rec["row_count"] == ROWS_PER_QUARTER
        key = f"bronze/fannie_mae/zip/{RELEASE_DATE}/{rec['quarter']}.zip"
        assert rec["zip_s3_uri"] == f"s3://{cfg.s3_bucket}/{key}"
        assert fake_s3["files"][key] == body
    assert fake_s3["json"][release.manifest_key(RELEASE_DATE)]["quarter_count"] == 28
    assert fake_s3["json"][release.LATEST_KEY]["release"] == RELEASE_DATE


def test_retry_asks_for_a_fresh_signed_link(api_env, fake_s3, monkeypatch):
    monkeypatch.setenv("FANNIE_QUARTERS", "2019Q1")
    cfg = get_settings()
    fake = FakeFannieApi(["2019Q1"], fail_first_download=True)

    manifest = release.run(cfg, source_for(fake), max_parallel=1)

    assert manifest is not None
    assert fake.signed_url_calls["2019Q1"] == 2  # second attempt got a new link
    assert manifest["quarters"][0]["row_count"] == ROWS_PER_QUARTER


def test_zip_row_count_counts_final_line_without_newline(tmp_path):
    p = tmp_path / "x.zip"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("a.csv", "1\n2\n3\n")
        zf.writestr("b.csv", "4\n5")  # no trailing newline
    assert files.zip_row_count(p) == 5


def test_dag_downloads_two_at_a_time():
    pytest.importorskip("airflow")
    sys.path.insert(0, str(ROOT / "dags"))
    import fannie_release as dag_module

    dag = dag_module.fannie_release()
    assert dag.get_task("download_zip").max_active_tis_per_dag == 2


def test_s3_root_puts_every_key_under_it(monkeypatch):
    monkeypatch.setenv("S3_BUCKET", "course-bucket")
    monkeypatch.setenv("S3_ROOT", "/loansight/")
    monkeypatch.delenv("S3_PREFIX", raising=False)
    monkeypatch.delenv("SILVER_PREFIX", raising=False)
    monkeypatch.delenv("GOLD_PREFIX", raising=False)
    cfg = get_settings()
    assert cfg.key("fannie_mae", "zip", "r", "2019Q1.zip") == "loansight/bronze/fannie_mae/zip/r/2019Q1.zip"
    assert cfg.path(release.LATEST_KEY) == "loansight/manifests/latest.json"
    assert cfg.path("gold/loans") == "loansight/gold/loans"
    assert cfg.s3_uri("hmda") == "s3://course-bucket/loansight/bronze/hmda"
    assert cfg.silver_s3a() == "s3a://course-bucket/loansight/silver"
    assert cfg.gold_s3a() == "s3a://course-bucket/loansight/gold"


def test_without_s3_root_keys_are_unchanged(monkeypatch):
    monkeypatch.delenv("S3_ROOT", raising=False)
    monkeypatch.delenv("S3_PREFIX", raising=False)
    cfg = get_settings()
    assert cfg.key("hmda") == "bronze/hmda"
    assert cfg.path(release.LATEST_KEY) == "manifests/latest.json"


def test_release_run_writes_under_s3_root(api_env, fake_s3, monkeypatch):
    monkeypatch.setenv("S3_ROOT", "loansight")
    monkeypatch.setenv("FANNIE_QUARTERS", "2019Q1-2019Q2")
    cfg = get_settings()
    fake = FakeFannieApi(["2019Q1", "2019Q2"])

    manifest = release.run(cfg, source_for(fake), max_parallel=2)

    assert manifest is not None
    assert sorted(fake_s3["files"]) == [
        f"loansight/bronze/fannie_mae/zip/{RELEASE_DATE}/2019Q1.zip",
        f"loansight/bronze/fannie_mae/zip/{RELEASE_DATE}/2019Q2.zip",
    ]
    assert sorted(fake_s3["json"]) == [
        f"loansight/manifests/{RELEASE_DATE}.json",
        "loansight/manifests/latest.json",
    ]
    # The next run reads the latest release from under the root, so it sees nothing new.
    assert release.detect(cfg, source_for(fake)) is None
