from conftest import open_app

PAGE = "app_pages/ask.py"


def ask(at, question):
    at.chat_input[0].set_value(question).run()
    assert not at.exception
    return at


def test_a_data_question_shows_its_sql_and_rows(fake):
    at = ask(open_app(fake, page=PAGE), "Which states have the most tier 1 loans?")
    assert fake.last("ask") == {
        "question": "Which states have the most tier 1 loans?",
        "release": "2026-06",
        "confirm_token": None,
    }
    assert "Portfolio Analyst" in at.markdown[1].value
    assert list(at.dataframe[0].value.columns) == ["state", "loans"]
    assert at.code[0].value.startswith("SELECT state")
    assert at.get("download_button")


def test_why_flagged_goes_to_the_explainer(fake):
    at = ask(open_app(fake, page=PAGE), "Why was 1000-0000-1001 flagged?")
    assert "Risk Explainer" in " ".join(m.value for m in at.markdown)
    assert at.button(key="ask_open_0").label == "Open loan 1000-0000-1001"


def test_refused_and_error(fake):
    at = ask(open_app(fake, page=PAGE), "What is the race of the borrower on loan 1?")
    assert "does not infer" in at.warning[0].value
    at = ask(at, "broken question")
    assert at.code[0].value == "SELECT nonsense"


def test_expensive_query_runs_after_confirmation(fake):
    at = ask(open_app(fake, page=PAGE), "Count every loan by servicer")
    assert fake.last("ask")["confirm_token"] is None
    at.button(key="ask_confirm_0").click().run()
    assert not at.exception
    assert fake.last("ask")["confirm_token"] == "tok-1"
    assert len(at.chat_message) == 2  # the answer replaced the confirmation, not a new message


def test_a_suggestion_asks_it(fake):
    at = open_app(fake, page=PAGE)
    at.button(key="ask_suggest_2").click().run()
    assert not at.exception
    assert fake.last("ask")["question"] == "Which states have the most tier 1 loans?"
