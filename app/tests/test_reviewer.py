"""The reviewer gate: before anything else, the analyst picks a name; the browser remembers it."""

import pytest
from conftest import HOME
from fake_api import FakeClient
from streamlit.testing.v1 import AppTest

from loansight_app import ui

TEAM = "Dany Sigha=Dany@Example.edu, Julio Sepulveda=sepulveda.ju@example.edu"


def run_app(reviewers: str | None = TEAM, client: FakeClient | None = None) -> AppTest:
    at = AppTest.from_file(HOME, default_timeout=30)
    at.secrets["api_url"] = "http://127.0.0.1:9"  # never called: the fake client is seeded
    at.secrets["api_key"] = "test"
    if reviewers is not None:
        at.secrets["access"] = {"reviewers": reviewers}
    at.user = {}  # no sign-in: the reviewer comes from the gate
    at.session_state["_api_client"] = client or FakeClient()
    at.run()
    return at


def captions(at: AppTest) -> list[str]:
    return [c.value for c in at.sidebar.caption]


def gate_shown(at: AppTest) -> bool:
    return any(s.key == "login_name" for s in at.selectbox)


def continue_button(at: AppTest):
    return next(b for b in at.button if b.label == "Continue")


def pick(at: AppTest, name: str) -> AppTest:
    at.selectbox(key="login_name").select(name)
    continue_button(at).click().run()
    return at


@pytest.fixture
def no_cookie(monkeypatch):
    monkeypatch.setattr(ui, "_remembered_name", lambda: None)


def test_the_gate_comes_first_and_the_pages_wait(no_cookie):
    client = FakeClient()
    at = run_app(client=client)
    assert not at.exception
    assert at.selectbox(key="login_name").options == ["Dany Sigha", "Julio Sepulveda"]
    assert not at.sidebar.selectbox  # no navigation, no release list until someone is picked
    assert client.calls == []  # the API is not asked anything before the gate


def test_continuing_records_the_lower_cased_email_and_opens_the_app(no_cookie):
    at = pick(run_app(), "Dany Sigha")
    assert not at.exception
    assert at.session_state["reviewer"] == "dany@example.edu"
    assert "Reviewing as dany@example.edu" in captions(at)
    assert at.sidebar.selectbox(key="release")


def test_continue_without_a_name_asks_again(no_cookie):
    at = run_app()
    continue_button(at).click().run()
    assert "Choose your name to continue." in [e.value for e in at.error]
    assert "reviewer" not in at.session_state


def test_switch_reviewer_asks_again_even_though_the_cookie_is_still_there(monkeypatch):
    monkeypatch.setattr(ui, "_remembered_name", lambda: "Julio Sepulveda")
    at = run_app()
    assert "Reviewing as sepulveda.ju@example.edu" in captions(at)
    switch = next(b for b in at.sidebar.button if b.label == "Switch reviewer")
    switch.click().run()
    assert at.selectbox(key="login_name").options == ["Dany Sigha", "Julio Sepulveda"]
    assert "reviewer" not in at.session_state


def test_a_remembered_name_skips_the_gate(monkeypatch):
    monkeypatch.setattr(ui, "_remembered_name", lambda: "Julio Sepulveda")
    at = run_app()
    assert not at.exception
    assert at.session_state["reviewer"] == "sepulveda.ju@example.edu"
    assert not gate_shown(at)


def test_a_stale_remembered_name_shows_the_gate(monkeypatch):
    monkeypatch.setattr(ui, "_remembered_name", lambda: "Someone Who Left")
    at = run_app()
    assert at.selectbox(key="login_name").options == ["Dany Sigha", "Julio Sepulveda"]


def test_no_list_stops_with_a_message(no_cookie):
    at = run_app(reviewers=None)
    assert not at.exception
    assert any("no reviewer list is set" in e.value for e in at.error)
    assert not gate_shown(at)
