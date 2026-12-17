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
    assert at.warning  # no releases, said so


def test_sidebar_has_the_release_selector_and_the_reviewer(fake):
    at = open_app(fake)
    assert not at.exception
    release = at.selectbox(key="release")
    assert release.value == "2026-06"
    assert release.format_func("2026-06") == "June 2026 · live"
    assert not at.sidebar.text_input  # finding a loan is on the Loan detail page, not here
    assert "Reviewing as analyst@example.com" in at.sidebar.caption[-1].value


def test_release_is_at_the_top_of_home_and_in_the_sidebar_on_other_pages(fake):
    home = open_app(fake)
    assert [s.key for s in home.sidebar.selectbox] == []  # no release or servicer in the sidebar on Home
    # the release and the servicer side by side, first in the main area
    assert [s.key for s in home.main.selectbox][:2] == ["release", "servicer"]
    other = open_app(fake, page="app_pages/payment_trouble.py")
    assert [s.key for s in other.sidebar.selectbox] == ["release", "servicer"]
    assert "release" not in [s.key for s in other.main.selectbox]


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
