from conftest import HOME, open_app
from fake_api import DownClient
from streamlit.testing.v1 import AppTest


def test_home_renders_without_the_api():
    at = AppTest.from_file(HOME, default_timeout=30)
    at.secrets["api_url"] = "http://127.0.0.1:9"  # nothing listens here
    at.secrets["api_key"] = "test"
    at.run()
    assert not at.exception
    assert at.title[0].value == "LoanSight"
    assert at.sidebar.warning  # no releases, said so


def test_sidebar_has_the_release_selector_and_find_a_loan(fake):
    at = open_app(fake)
    assert not at.exception
    release = at.sidebar.selectbox(key="release")
    assert release.value == "2026-06"
    assert release.format_func("2026-06") == "June 2026 · live"
    assert at.sidebar.text_input[0].label.startswith("Find a loan")
    assert "Reviewing as analyst@example.com" in at.sidebar.caption[-1].value


def test_find_a_loan_opens_loan_detail(fake):
    at = open_app(fake, page="app_pages/payment_trouble.py")
    at.sidebar.text_input[0].set_value(" 1000-0000-1001 ")
    at.sidebar.form_submit_button[0].click().run()
    assert not at.exception
    assert at.session_state["loan_id"] == "1000-0000-1001"
    assert at.title[0].value == "Loan detail"
    assert fake.last("loan") == {"loan_id": "1000-0000-1001", "release": "2026-06"}


def test_every_page_shows_the_banner_when_the_api_is_down():
    for page in (
        "app_pages/payment_trouble.py",
        "app_pages/review_queues.py",
        "app_pages/confirmed_loans.py",
        "app_pages/loan_detail.py",
    ):
        at = open_app(DownClient(), page=page)
        assert not at.exception, page
        assert "not responding" in at.error[0].value, page


def test_home_groups_its_links_like_the_sidebar(fake):
    at = open_app(fake)
    assert not at.exception
    headings = [m.value for m in at.markdown]
    for section in ("**Work the list**", "**The book**", "**The model**"):
        assert section in headings
