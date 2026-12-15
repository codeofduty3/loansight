"""The reviewer picker: a team member's name in the sidebar becomes the email reviews are recorded under."""

from conftest import HOME
from fake_api import FakeClient
from streamlit.testing.v1 import AppTest

TEAM = "Dany Sigha=Dany@Example.edu, Julio Sepulveda=sepulveda.ju@example.edu"


def run_app(reviewers: str | None = TEAM) -> AppTest:
    at = AppTest.from_file(HOME, default_timeout=30)
    at.secrets["api_url"] = "http://127.0.0.1:9"  # never called: the fake client is seeded
    at.secrets["api_key"] = "test"
    if reviewers is not None:
        at.secrets["access"] = {"reviewers": reviewers}
    at.user = {}  # not signed in: the reviewer comes from the picker
    at.session_state["_api_client"] = FakeClient()
    at.run()
    return at


def captions(at: AppTest) -> list[str]:
    return [c.value for c in at.sidebar.caption]


def test_the_picker_offers_the_team_and_asks_for_a_choice():
    at = run_app()
    assert not at.exception
    assert at.sidebar.selectbox(key="reviewer_name").options == ["—", "Dany Sigha", "Julio Sepulveda"]
    assert "Choose your name in the sidebar to review loans." in captions(at)


def test_choosing_a_name_records_its_lower_cased_email():
    at = run_app()
    at.sidebar.selectbox(key="reviewer_name").select("Dany Sigha").run()
    assert "Reviewing as dany@example.edu" in captions(at)
    assert at.session_state["reviewer"] == "dany@example.edu"


def test_back_to_the_dash_turns_reviews_off_again():
    at = run_app()
    at.sidebar.selectbox(key="reviewer_name").select("Dany Sigha").run()
    at.sidebar.selectbox(key="reviewer_name").select("—").run()
    assert "Choose your name in the sidebar to review loans." in captions(at)


def test_no_list_means_reviews_are_off():
    at = run_app(reviewers=None)
    assert not at.exception
    assert "Reviews are off: no reviewer list is set." in captions(at)
