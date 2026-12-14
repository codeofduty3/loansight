from conftest import ANALYST, link_ids, link_releases, open_app
from fake_api import loan_id

PAGE = "app_pages/confirmed_loans.py"


def reviewed(fake):
    fake.review(loan_id(1, 1), "2026-06", "confirm", ANALYST)
    fake.review(loan_id(1, 2), "2026-06", "confirm", "other@example.com")
    fake.review(loan_id(2, 1), "2026-06", "dismiss", ANALYST, "Forbearance ended last month")
    return fake


def test_lists_confirmed_loans_with_outcomes(fake):
    at = open_app(reviewed(fake), page=PAGE)
    assert not at.exception
    assert [m.value for m in at.metric] == ["2", "1", "50.0%"]
    table = at.dataframe[0].value
    assert set(table["Decision"]) == {"Confirmed"}
    assert link_ids(table) == [loan_id(1, 2), loan_id(1, 1)]  # newest first
    assert link_releases(table) == ["2026-06", "2026-06"]  # each opens at its review release
    row = table.assign(id=link_ids(table)).set_index("id").loc[loan_id(1, 1)]
    assert row["Reviewer"] == ANALYST
    assert row["Outcome so far"] == "Defaulted (May 2026)"
    assert row["Tier now"] == 1


def test_filters_reach_the_api(fake):
    at = open_app(reviewed(fake), page=PAGE)
    at.selectbox(key="cl_decision").select("dismiss").run()
    at.selectbox(key="cl_release").select("2026-06").run()
    at.text_input(key="cl_reviewer").set_value(ANALYST).run()
    assert not at.exception
    assert fake.last("reviews") == {
        "page": 1,
        "decision": "dismiss",
        "reviewed_release": "2026-06",
        "reviewer": ANALYST,
    }
    table = at.dataframe[0].value
    assert link_ids(table) == [loan_id(2, 1)]
    assert table.iloc[0]["Note"] == "Forbearance ended last month"


def test_empty_and_csv(fake):
    at = open_app(fake, page=PAGE)
    assert not at.exception
    assert "No reviewed loans" in at.info[0].value
    assert at.download_button[0].disabled
