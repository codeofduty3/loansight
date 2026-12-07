from pathlib import Path

from streamlit.testing.v1 import AppTest

HOME = str(Path(__file__).resolve().parents[1] / "Home.py")


def test_home_renders_without_the_api():
    at = AppTest.from_file(HOME, default_timeout=30)
    at.secrets["api_url"] = "http://127.0.0.1:9"  # nothing listens here
    at.secrets["api_key"] = "test"
    at.run()
    assert not at.exception
    assert at.title[0].value == "LoanSight"
