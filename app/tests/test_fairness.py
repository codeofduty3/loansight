from conftest import open_app

PAGE = "app_pages/fairness.py"


def test_states_with_an_all_loans_row_last_and_unknown_precision(fake):
    at = open_app(fake, page=PAGE)
    assert not at.exception
    table = at.dataframe[0].value
    assert list(table["State"])[-1] == "All loans"  # the total is the last row
    assert set(table["State"]) - {"All loans"} == {"TX", "FL", "CA"}
    assert set(table["Precision"]) == {"not yet known"}  # live release
    assert fake.last("fairness") == {"release": "2026-06", "group_type": "state"}
    assert "metro areas" in at.markdown[0].value  # says what the page does not show


def test_queue_scope_and_complete_outcomes(fake):
    at = open_app(fake, page=PAGE)
    at.selectbox(key="release").select("2025-06").run()
    at.selectbox(key="fr_scope").select("queue").run()
    assert not at.exception
    table = at.dataframe[0].value
    assert table.iloc[0]["Flagged"] == 10
    assert table.iloc[0]["Precision"] == "20.0%"
    assert table.iloc[-1]["Recall"] == "50.0%"


def test_only_states_are_offered(fake):
    at = open_app(fake, page=PAGE)
    assert not [sb for sb in at.selectbox if sb.key == "fr_group"]  # no metro-band groups any more
