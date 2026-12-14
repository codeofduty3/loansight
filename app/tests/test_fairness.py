from conftest import open_app

PAGE = "app_pages/fairness.py"


def test_bands_with_an_all_loans_row_and_unknown_precision(fake):
    at = open_app(fake, page=PAGE)
    assert not at.exception
    table = at.dataframe[0].value
    assert list(table["Group"]) == [
        "Low minority share (lowest third)",
        "Middle third",
        "High minority share (highest third)",
        "All loans",
    ]
    assert set(table["Precision"]) == {"not yet known"}  # live release
    assert list(table["Gap vs all loans (points)"]) == ["-1.0", "+0.0", "+1.0", "—"]
    assert fake.last("fairness") == {"release": "2026-06", "group_type": "hmda_minority"}
    assert "not the borrower" in at.markdown[0].value


def test_queue_scope_and_complete_outcomes(fake):
    at = open_app(fake, page=PAGE)
    at.sidebar.selectbox(key="release").select("2025-06").run()
    at.selectbox(key="fr_scope").select("queue").run()
    assert not at.exception
    table = at.dataframe[0].value
    assert table.iloc[0]["Flagged"] == 10
    assert table.iloc[0]["Precision"] == "20.0%"
    assert table.iloc[-1]["Recall"] == "50.0%"


def test_group_by_state(fake):
    at = open_app(fake, page=PAGE)
    at.selectbox(key="fr_group").select("state").run()
    assert not at.exception
    assert fake.last("fairness")["group_type"] == "state"
    assert list(at.dataframe[0].value["Group"])[-1] == "All loans"
