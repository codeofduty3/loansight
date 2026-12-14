"""The guidance index from rag/ in S3, in the layout the pipeline's rag_refresh writes (issue P3)."""

import json
from pathlib import Path

from fastapi.testclient import TestClient
from test_serving import FakeS3

from loansight_api.config import get_settings
from loansight_api.guidance import GuidanceState
from loansight_api.main import create_app

RAG_POINTER = "s3://lsbucket/loansight/rag/current.json"


def publish(bucket_root: Path, version: str, files: tuple[str, ...] = ("chunks.parquet", "embeddings.npy")):
    """What rag_refresh uploads: the version folder, then rag/current.json."""
    rag = bucket_root / "loansight" / "rag"
    (rag / version).mkdir(parents=True, exist_ok=True)
    for name in files:
        (rag / version / name).write_bytes(f"{version} {name}".encode())
    (rag / "current.json").write_text(json.dumps({"corpus_version": version, "dir": version, "chunks": 3}))


def test_index_is_downloaded_at_startup_for_the_agents(env, tmp_path):
    publish(tmp_path / "s3", "v1")
    s3 = FakeS3(tmp_path / "s3")
    env.setenv("LOANSIGHT_RAG_POINTER", RAG_POINTER)
    get_settings.cache_clear()
    with TestClient(create_app(s3_client=lambda: s3)) as client:
        guidance: GuidanceState = client.app.state.guidance
        assert client.app.state.ai.s.rag_dir == guidance.agents_dir
    assert guidance.agents_dir == tmp_path / "db" / "ai" / "rag"
    assert json.loads((guidance.agents_dir / "current.json").read_text())["corpus_version"] == "v1"
    assert (guidance.agents_dir / "v1" / "embeddings.npy").read_bytes() == b"v1 embeddings.npy"


def test_only_a_new_version_is_downloaded(env, tmp_path):
    publish(tmp_path / "s3", "v1")
    s3 = FakeS3(tmp_path / "s3")
    env.setenv("LOANSIGHT_RAG_POINTER", RAG_POINTER)
    get_settings.cache_clear()
    guidance = GuidanceState(get_settings(), lambda: s3)
    assert guidance.refresh() is True
    assert guidance.refresh() is False
    assert len(s3.downloads) == 2

    publish(tmp_path / "s3", "v2")
    assert guidance.refresh() is True
    assert sorted(p.name for p in guidance.agents_dir.iterdir()) == ["current.json", "v2"]


def test_an_incomplete_upload_keeps_the_index_here(env, tmp_path):
    publish(tmp_path / "s3", "v1")
    s3 = FakeS3(tmp_path / "s3")
    env.setenv("LOANSIGHT_RAG_POINTER", RAG_POINTER)
    get_settings.cache_clear()
    guidance = GuidanceState(get_settings(), lambda: s3)
    assert guidance.refresh() is True

    publish(tmp_path / "s3", "v2", files=("chunks.parquet",))  # embeddings.npy missing
    assert guidance.refresh() is False
    assert guidance.last_error
    assert json.loads((guidance.agents_dir / "current.json").read_text())["corpus_version"] == "v1"
    assert (guidance.agents_dir / "v1" / "chunks.parquet").exists()


def test_a_local_index_is_read_where_it_is(env, tmp_path):
    env.setenv("LOANSIGHT_RAG_POINTER", str(tmp_path / "built" / "current.json"))
    get_settings.cache_clear()
    guidance = GuidanceState(get_settings(), lambda: None)
    assert guidance.agents_dir == tmp_path / "built"
    assert guidance.refresh() is False
