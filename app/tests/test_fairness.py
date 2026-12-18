import pandas as pd
import pytest
from conftest import open_app

PAGE = "app_pages/fairness.py"


def test_page_shows_only_the_metro_table(fake):
    at = open_app(fake, page=PAGE)
    assert not at.exception
    assert len(at.dataframe) == 1  # no state table
    assert len(at.selectbox) == 2  # release and servicer in the sidebar; no "Flagged by" or group choice
    assert fake.last("fairness_metros") == {"release": "2026-06"}
    assert "Minority share" not in str(at.markdown[0].value)


def test_metro_denial_rates_busiest_first_with_an_all_metros_row(fake):
    at = open_app(fake, page=PAGE)
    assert not at.exception
    metro = at.dataframe[0].value
    assert list(metro["Metro"]) == [
        "Los Angeles-Long Beach-Anaheim, CA (31080)",
        "Dallas-Fort Worth-Arlington, TX (19100)",
        "New York-Newark-Jersey City, NY-NJ (35620)",
        "All metros",
    ]  # busiest first: 200, 100, 50 applications, with each metro's name
    total = metro.iloc[-1]
    assert total["Applications"] == 350
    assert total["Denial rate"] == pytest.approx(45 / 350)  # 20 + 20 + 5 denied
    assert total["Minority denial rate"] == pytest.approx(17 / 90)  # 5 + 12 of 40 + 50 minority
    assert total["62+ denial rate"] == pytest.approx(16 / 85)  # 6 + 10 of 60 + 25 applicants 62+
    assert pd.isna(metro.iloc[2]["Minority denial rate"])  # no minority application: left empty
