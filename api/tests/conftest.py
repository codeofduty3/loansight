import pytest
from fastapi.testclient import TestClient

from loansight_api.config import get_settings
from loansight_api.main import create_app

TEST_KEY = "test-key"


@pytest.fixture
def api_key() -> str:
    return TEST_KEY


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("LOANSIGHT_API_KEY", TEST_KEY)
    monkeypatch.setenv("LOANSIGHT_ENV", "test")
    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        yield c
    get_settings.cache_clear()
