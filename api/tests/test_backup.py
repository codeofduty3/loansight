"""The SQLite file's copies in S3: after each review, nightly, and the restore at startup (issue P2).

An in-memory S3 stands for the bucket; it lists 2 keys a page, so the listing follows its pages.
"""

import sqlite3
from datetime import UTC, datetime

import pytest
from conftest import build_serving
from fastapi.testclient import TestClient

from loansight_api.backup import seconds_to_nightly
from loansight_api.config import get_settings
from loansight_api.main import create_app

ROOT = "s3://lsbucket/loansight/backups/test"
PREFIX = "loansight/backups/test/"
ANALYST = {"X-Analyst": "ana@example.com"}


class MemoryS3:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.fail: set[str] = set()  # methods that raise

    def _check(self, method: str, bucket: str) -> None:
        if method in self.fail:
            raise ConnectionError("no route to S3")
        assert bucket == "lsbucket"

    def put_object(self, Bucket, Key, Body):
        self._check("put_object", Bucket)
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):
        self._check("get_object", Bucket)
        data = self.objects[Key]
        return {"Body": type("Body", (), {"read": lambda self: data})()}

    def list_objects_v2(self, Bucket, Prefix, ContinuationToken=None):
        self._check("list_objects_v2", Bucket)
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        start = int(ContinuationToken or 0)
        page = {"Contents": [{"Key": k} for k in keys[start : start + 2]]}
        if start + 2 < len(keys):
            page |= {"IsTruncated": True, "NextContinuationToken": str(start + 2)}
        return page

    def copies(self) -> list[str]:
        return sorted(k for k in self.objects if k.startswith(PREFIX))


def _loans(con) -> None:
    con.execute("""
        INSERT INTO loan_index
        SELECT DISTINCT loan_id, '2019Q1', DATE '2025-12-01', DATE '2025-12-01', 'active', NULL FROM watchlist
    """)


@pytest.fixture
def s3():
    return MemoryS3()


@pytest.fixture
def start(env, tmp_path, api_key, s3):
    """Starts the API with the in-memory S3 and the SQLite file at ``db``."""
    root = tmp_path / "serving"
    build_serving(root, ["2025-12"], extra=_loans)
    env.setenv("LOANSIGHT_SERVING_POINTER", str(root / "serving" / "current.json"))
    env.setenv("LOANSIGHT_BACKUP_ROOT", ROOT)

    def run(db):
        env.setenv("LOANSIGHT_SQLITE_PATH", str(db))
        get_settings.cache_clear()
        return TestClient(create_app(s3_client=lambda: s3), headers={"X-API-Key": api_key})

    return run


def review(client, loan_id):
    body = {"release": "2025-12", "decision": "confirm"}
    return client.post(f"/watchlist/{loan_id}/review", json=body, headers=ANALYST)


def reviewed_ids(db) -> list[str]:
    con = sqlite3.connect(db)
    try:
        return [r[0] for r in con.execute("SELECT loan_id FROM reviews ORDER BY id")]
    finally:
        con.close()


def test_each_review_is_copied_to_s3(start, s3, tmp_path):
    db = tmp_path / "one" / "loansight.sqlite"
    with start(db) as c:
        assert "last_backup_at" not in c.get("/health").json()
        assert review(c, "L10").status_code == 201
        assert review(c, "L11").status_code == 201
        health = c.get("/health").json()
    copies = s3.copies()
    assert len(copies) == 2
    assert all(k.startswith(PREFIX + "app-") and k.endswith(".sqlite") for k in copies)
    newest = tmp_path / "newest.sqlite"
    newest.write_bytes(s3.objects[copies[-1]])
    assert reviewed_ids(newest) == ["L10", "L11"]
    assert health["sqlite"] == "ok"
    assert health["last_backup_at"].startswith(copies[-1].removeprefix(PREFIX + "app-")[:4])


def test_a_new_instance_restores_the_newest_copy(start, s3, tmp_path):
    with start(tmp_path / "old" / "loansight.sqlite") as c:
        for loan in ("L10", "L11", "L12"):
            review(c, loan)
    assert len(s3.copies()) == 3  # listed over two pages
    db = tmp_path / "new" / "loansight.sqlite"
    with start(db) as c:
        health = c.get("/health").json()
        items = c.get("/reviews").json()["items"]
    assert (health["status"], health["sqlite"]) == ("ok", "restored")
    assert [i["loan_id"] for i in items] == ["L12", "L11", "L10"]
    assert reviewed_ids(db) == ["L10", "L11", "L12"]


def test_an_existing_file_is_kept(start, s3, tmp_path):
    with start(tmp_path / "old" / "loansight.sqlite") as c:
        review(c, "L10")
    db = tmp_path / "kept" / "loansight.sqlite"
    db.parent.mkdir()
    sqlite3.connect(db).close()  # the instance's own file, though empty
    with start(db) as c:
        review(c, "L20")
        health = c.get("/health").json()
    assert health["sqlite"] == "ok"
    assert health["last_backup_at"]
    assert reviewed_ids(db) == ["L20"]


def test_a_failed_restore_stops_the_backups(start, s3, tmp_path):
    with start(tmp_path / "old" / "loansight.sqlite") as c:
        review(c, "L10")
    s3.fail.add("list_objects_v2")
    with start(tmp_path / "new" / "loansight.sqlite") as c:
        health = c.get("/health").json()
        assert review(c, "L11").status_code == 201  # saved on the disk
    assert (health["status"], health["sqlite"]) == ("degraded", "error")
    assert len(s3.copies()) == 1  # the newest copy is still the real one


def test_a_failed_backup_keeps_the_review(start, s3, tmp_path):
    s3.fail.add("put_object")
    db = tmp_path / "db" / "loansight.sqlite"
    with start(db) as c:
        assert review(c, "L10").status_code == 201
        assert "last_backup_at" not in c.get("/health").json()
    assert reviewed_ids(db) == ["L10"]
    assert s3.copies() == []


def test_no_backup_root_means_no_backups(env, tmp_path, api_key, s3):
    env.delenv("LOANSIGHT_BACKUP_ROOT", raising=False)
    get_settings.cache_clear()
    with TestClient(create_app(s3_client=lambda: s3), headers={"X-API-Key": api_key}) as c:
        assert c.get("/health").json()["sqlite"] == "ok"
    assert s3.objects == {}


@pytest.mark.parametrize(
    ("now", "hours"),
    [
        (datetime(2026, 12, 14, 2, 0, tzinfo=UTC), 1),
        (datetime(2026, 12, 14, 3, 0, tzinfo=UTC), 24),
        (datetime(2026, 12, 14, 15, 0, tzinfo=UTC), 12),
    ],
)
def test_nightly_backup_is_at_three_utc(now, hours):
    assert seconds_to_nightly(now) == hours * 3600
