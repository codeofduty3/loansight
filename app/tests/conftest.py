from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fake_api import FakeClient
from streamlit.testing.v1 import AppTest

HOME = str(Path(__file__).resolve().parents[1] / "Home.py")
ANALYST = "analyst@example.com"


def open_app(client=None, page: str | None = None, user: dict | None = None, **state) -> AppTest:
    """The app on ``page`` with the fake API seeded in session state, as the signed-in analyst."""
    at = AppTest.from_file(HOME, default_timeout=30)
    at.secrets["api_url"] = "http://127.0.0.1:9"  # never called: the fake client is seeded
    at.secrets["api_key"] = "test"
    at.user = user if user is not None else {"email": ANALYST}
    at.session_state["_api_client"] = client or FakeClient()
    for key, value in state.items():
        at.session_state[key] = value
    at.run()
    if page:
        at.switch_page(page).run()
    return at


def link_ids(frame) -> list[str]:
    """Loan IDs from a table's Loan ID links (``loan?loan_id=…&release=…``)."""
    return [parse_qs(urlsplit(url).query)["loan_id"][0] for url in frame["Loan ID"]]


def link_releases(frame) -> list[str]:
    return [parse_qs(urlsplit(url).query)["release"][0] for url in frame["Loan ID"]]


@pytest.fixture
def fake() -> FakeClient:
    return FakeClient()
