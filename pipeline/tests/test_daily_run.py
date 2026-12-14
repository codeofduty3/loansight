"""Unit tests for the daily_run controller's pieces (D7, #19): the quiet wait
and self-stop in loansight.instance, the guidance-index S3 sync in
loansight.rag_sync, and the DAG shapes. No network, no AWS; the two DAG-shape
tests skip themselves when Airflow is absent (CI does not install it)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src")]

from loansight import instance, rag_sync, storage  # noqa: E402
from loansight.config import get_settings  # noqa: E402

# ------------------------------------------------------------- instance.py --


def test_wait_until_quiet_returns_once_checks_clear():
    busy = iter([True, True, False])
    slept = []
    assert instance.wait_until_quiet(
        "daily_run",
        max_wait_minutes=5,
        poll_seconds=1,
        checks=(lambda: next(busy),),
        sleep=slept.append,
    )
    assert slept == [1, 1]


def test_wait_until_quiet_gives_up_after_the_deadline(monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(instance.time, "monotonic", lambda: clock["now"])

    def sleep(seconds):
        clock["now"] += seconds

    assert not instance.wait_until_quiet(
        "daily_run", max_wait_minutes=2, poll_seconds=60, checks=(lambda: True,), sleep=sleep
    )


def test_airflow_busy_ignores_own_dag_and_rescheduled_sensors(monkeypatch):
    calls = []

    def fake_cli(*args):
        calls.append(args)
        if args[:2] == ("dags", "list-runs"):
            return [
                {"dag_id": "daily_run", "run_id": "own"},
                {"dag_id": "hmda_bronze", "run_id": "r1"},
            ]
        return [
            {"task_id": "wait_for_new_hmda", "state": "up_for_reschedule"},
            {"task_id": "download_state", "state": None},
        ]

    monkeypatch.setattr(instance, "_airflow_cli", fake_cli)
    assert not instance.airflow_busy("daily_run")
    # Only the other DAG's run was inspected.
    assert ("tasks", "states-for-dag-run", "hmda_bronze", "r1") in calls


def test_airflow_busy_sees_a_running_task(monkeypatch):
    def fake_cli(*args):
        if args[:2] == ("dags", "list-runs"):
            return [{"dag_id": "hmda_bronze", "run_id": "r1"}]
        return [{"task_id": "spark_silver", "state": "running"}]

    monkeypatch.setattr(instance, "_airflow_cli", fake_cli)
    assert instance.airflow_busy("daily_run")


def test_airflow_busy_treats_cli_failure_as_quiet(monkeypatch):
    monkeypatch.setattr(instance, "_airflow_cli", lambda *a: None)
    assert not instance.airflow_busy("daily_run")


def test_stop_self_off_aws_does_nothing(monkeypatch):
    monkeypatch.setattr(instance, "instance_id", lambda: None)
    assert instance.stop_self("us-east-1") == {"stopped": False, "reason": "not on EC2"}


def test_stop_self_stops_its_own_instance(monkeypatch):
    monkeypatch.setattr(instance, "instance_id", lambda: "i-0abc")
    stopped = {}

    class FakeEc2:
        def stop_instances(self, InstanceIds):
            stopped["ids"] = InstanceIds
            return {"StoppingInstances": [{"CurrentState": {"Name": "stopping"}}]}

    fake_boto3 = type("B", (), {"client": staticmethod(lambda service, region_name: FakeEc2())})
    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)
    out = instance.stop_self("us-east-1")
    assert out == {"stopped": True, "instance_id": "i-0abc", "state": "stopping"}
    assert stopped["ids"] == ["i-0abc"]


# ------------------------------------------------------------- rag_sync.py --


@pytest.fixture
def fake_s3(monkeypatch):
    """In-memory stand-ins for the storage helpers rag_sync uses."""
    box = {"objects": {}, "uploads": []}

    def download_file(cfg, key, local_path):
        if key not in box["objects"]:
            return False
        Path(local_path).parent.mkdir(parents=True, exist_ok=True)
        Path(local_path).write_bytes(box["objects"][key])
        return True

    def upload_file(cfg, local_path, key, metadata=None):
        box["objects"][key] = Path(local_path).read_bytes()
        box["uploads"].append(key)
        return f"s3://test/{key}"

    monkeypatch.setattr(storage, "download_file", download_file)
    monkeypatch.setattr(storage, "upload_file", upload_file)
    monkeypatch.setattr(
        storage,
        "get_json",
        lambda cfg, key: json.loads(box["objects"][key]) if key in box["objects"] else None,
    )
    return box


@pytest.fixture
def cfg(monkeypatch):
    monkeypatch.setenv("S3_ROOT", "loansight")
    return get_settings()


def _fake_refresh(changed: bool, version: str = "v2"):
    def refresh(rag_dir: Path) -> dict:
        if changed:
            d = rag_dir / version
            d.mkdir(parents=True, exist_ok=True)
            (d / "chunks.parquet").write_bytes(b"chunks")
            (d / "embeddings.npy").write_bytes(b"vectors")
            (rag_dir / "current.json").write_text(json.dumps({"corpus_version": version, "dir": version}))
        return {"corpus_version": version, "dir": version, "changed": changed}

    return refresh


def test_refresh_and_sync_pushes_a_changed_index_pointer_last(tmp_path, cfg, fake_s3):
    out = rag_sync.refresh_and_sync(cfg, rag_dir=tmp_path, refresh=_fake_refresh(changed=True))
    assert out["changed"]
    assert fake_s3["uploads"] == [
        "loansight/rag/v2/chunks.parquet",
        "loansight/rag/v2/embeddings.npy",
        "loansight/rag/current.json",  # the pointer goes last
    ]


def test_refresh_and_sync_uploads_nothing_when_unchanged(tmp_path, cfg, fake_s3):
    out = rag_sync.refresh_and_sync(cfg, rag_dir=tmp_path, refresh=_fake_refresh(changed=False))
    assert not out["changed"]
    assert fake_s3["uploads"] == []


def test_pull_index_brings_down_the_live_version_and_glossary(tmp_path, cfg, fake_s3):
    fake_s3["objects"]["loansight/rag/raw/glossary.pdf"] = b"pdf"
    fake_s3["objects"]["loansight/rag/current.json"] = json.dumps(
        {"corpus_version": "v1", "dir": "v1"}
    ).encode()
    fake_s3["objects"]["loansight/rag/v1/chunks.parquet"] = b"chunks"
    fake_s3["objects"]["loansight/rag/v1/embeddings.npy"] = b"vectors"

    pointer = rag_sync.pull_index(cfg, tmp_path)
    assert pointer == {"corpus_version": "v1", "dir": "v1"}
    assert (tmp_path / "raw" / "glossary.pdf").read_bytes() == b"pdf"
    assert (tmp_path / "v1" / "embeddings.npy").read_bytes() == b"vectors"
    assert json.loads((tmp_path / "current.json").read_text())["dir"] == "v1"


def test_pull_index_rebuilds_when_s3_index_is_incomplete(tmp_path, cfg, fake_s3):
    fake_s3["objects"]["loansight/rag/current.json"] = json.dumps(
        {"corpus_version": "v1", "dir": "v1"}
    ).encode()
    # v1/chunks.parquet and embeddings.npy are missing.
    assert rag_sync.pull_index(cfg, tmp_path) is None


# -------------------------------------------------------------- DAG shapes --


def test_daily_run_dag_shape():
    pytest.importorskip("airflow")
    sys.path.insert(0, str(ROOT / "dags"))
    import daily_run as dag_module

    dag = dag_module.daily_run()
    assert dag.timetable.summary in ("@daily", "0 0 * * *")  # Airflow shows @daily as its cron form
    assert dag.dagrun_timeout.total_seconds() == 8 * 3600
    trigger = dag.get_task("run_fannie_release")
    assert trigger.wait_for_completion
    assert trigger.retries == 0
    stop = dag.get_task("stop_instance")
    assert stop.trigger_rule == "all_done"
    assert set(stop.upstream_task_ids) == {"run_fannie_release", "rag_refresh"}


def test_fannie_release_chains_gold_after_the_manifest():
    pytest.importorskip("airflow")
    sys.path.insert(0, str(ROOT / "dags"))
    import fannie_release as dag_module

    dag = dag_module.fannie_release()
    assert dag.timetable.summary in ("None", "Never, external triggers only")
    # Detect path: manifest -> build_gold_auto -> record_gold_auto.
    gold_auto = dag.get_task("build_gold_auto")
    assert "write_manifest" in gold_auto.upstream_task_ids
    assert "gold_release_month" in gold_auto.upstream_task_ids
    assert "record_gold_auto" in gold_auto.downstream_task_ids
    # Param path unchanged: choose_mode -> build_gold -> record_gold.
    gold = dag.get_task("build_gold")
    assert "choose_mode" in gold.upstream_task_ids
    assert "record_gold" in gold.downstream_task_ids


# ----------------------------------------------------- compose environment --


def test_compose_pythonpath_covers_the_image_paths():
    """The compose environment's PYTHONPATH overrides the image's ENV, so every
    path the Dockerfile puts there must also be listed in docker-compose.yaml.
    A path only in the Dockerfile is invisible at runtime: that is how
    rag_refresh lost loansight_ai on Dec 14 2026."""
    import re

    compose = (ROOT / "docker-compose.yaml").read_text()
    dockerfile = (ROOT / "docker" / "Dockerfile").read_text()
    image = re.search(r"PYTHONPATH=([^\s\\]+)", dockerfile)
    override = re.search(r"PYTHONPATH: (\S+)", compose)
    assert image, "PYTHONPATH not found in the Dockerfile"
    assert override, "PYTHONPATH not found in docker-compose.yaml"
    missing = set(image.group(1).split(":")) - set(override.group(1).split(":"))
    assert not missing, f"compose PYTHONPATH hides image paths: {sorted(missing)}"
