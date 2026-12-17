from conftest import ANALYST, HOME, open_app
from fake_api import GONE, UNLISTED, FakeClient, loan_id
from streamlit.testing.v1 import AppTest

PAGE = "app_pages/loan_detail.py"


def test_opens_the_riskiest_listed_loan_when_none_is_picked(fake):
    at = open_app(fake, page=PAGE)
    assert not at.exception
    assert "riskiest loan on the payment-trouble list" in at.info[0].value
    assert fake.last("loan") == {"loan_id": "1000-0000-1001", "release": "2026-06"}  # the first in list order
    assert "1000-0000-1001" in at.info[0].value
    assert "type its ID above" in at.info[0].value


def test_search_on_the_page_switches_the_loan(fake):
    at = open_app(fake, page=PAGE, loan_id=loan_id(1, 1))
    at.text_input(key="ld_find").set_value(" 1000-0000-1002 ")
    at.main.form_submit_button[0].click().run()
    assert not at.exception
    assert fake.last("loan") == {"loan_id": "1000-0000-1002", "release": "2026-06"}
    assert at.session_state["loan_id"] == "1000-0000-1002"
    assert at.query_params["loan_id"] == "1000-0000-1002"


def test_listed_loan_shows_why_it_is_flagged(fake):
    at = open_app(fake, page=PAGE, loan_id=loan_id(1, 1))
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "Payment-trouble list" in text
    assert "Tier 1" in text
    assert "60 days late now" in text
    assert "1 of 6" in text  # rank in tier
    assert at.query_params["loan_id"] == loan_id(1, 1)
    assert at.subheader[0].value == "Why it is flagged"


def test_risk_explainer_shows_its_tool_calls(fake):
    lid = loan_id(1, 1)
    at = open_app(fake, page=PAGE, loan_id=lid)
    at.button(key="ld_explain").click().run()
    assert not at.exception
    labels = [e.label for e in at.expander]
    assert "Tool calls (2)" in labels
    frame = at.dataframe[-1].value
    assert list(frame["Tool"]) == ["get_loan", "search_guidance"]
    assert list(frame["Result"]) == ["ok", "rag_unavailable"]


def test_review_from_loan_detail(fake):
    lid = loan_id(1, 1)
    at = open_app(fake, page=PAGE, loan_id=lid)
    at.button(key=f"ld_2026-06_{lid}_confirm").click().run()
    assert not at.exception
    assert fake.last("review")["loan_id"] == lid
    assert "Confirmed** by analyst@example.com" in " ".join(m.value for m in at.markdown)


def test_no_review_step_outside_the_queue(fake):
    at = open_app(fake, page=PAGE, loan_id=loan_id(1, 5))  # in tier 1, past the queue
    assert not at.exception
    assert not [b for b in at.button if b.key and b.key.endswith("_confirm")]


def test_unknown_loan(fake):
    at = open_app(fake, page=PAGE, loan_id="9999")
    assert not at.exception
    assert "acquired by Fannie Mae from 2019 Q1 onward" in at.error[0].value


def test_loan_no_longer_active(fake):
    at = open_app(fake, page=PAGE, loan_id=GONE)
    assert not at.exception
    assert "Not active at June 2026: paid off in May 2026" in at.warning[0].value
    assert "March 2026" in at.warning[0].value


def test_loan_on_no_list(fake):
    at = open_app(fake, page=PAGE, loan_id=UNLISTED)
    assert not at.exception
    assert "Not on the payment-trouble list" in at.info[0].value
    assert at.subheader[0].value == "Where it stands"


def test_explain_this_flag(fake):
    lid = loan_id(1, 1)
    at = open_app(fake, page=PAGE, loan_id=lid)
    at.button(key="ld_explain").click().run()
    assert not at.exception
    assert fake.last("explain") == {"loan_id": lid, "release": "2026-06"}
    assert "Template explanation" in " ".join(m.value for m in at.markdown)
    assert "Data: June 2026 release · serving file a1b2c3d4e5f6" in [c.value for c in at.caption]


def test_a_loan_link_opens_in_a_new_session_at_its_release(fake):
    """What a Loan ID link does: a new tab on loan?loan_id=…&release=…."""
    at = AppTest.from_file(HOME, default_timeout=30)
    at.secrets["api_url"] = "http://127.0.0.1:9"
    at.secrets["api_key"] = "test"
    at.user = {"email": ANALYST}
    at.session_state["_api_client"] = fake
    at.query_params["loan_id"] = loan_id(2, 1)
    at.query_params["release"] = "2026-03"
    at.run()
    at.switch_page(PAGE).run()
    assert not at.exception
    assert at.selectbox(key="release").value == "2026-03"
    assert fake.last("loan") == {"loan_id": loan_id(2, 1), "release": "2026-03"}


class ExplainerDown(FakeClient):
    """The explainer fails on the server (a 500, as on staging's OutOfMemoryException); the rest works."""

    def explain(self, loan_id: str, release: str | None = None) -> dict:
        from loansight_app.api_client import APIError

        raise APIError(500, "Internal Server Error")


def test_explainer_server_error_stays_in_its_panel():
    """A 500 from /explain shows the explainer's message and leaves the page up, with no API-down banner."""
    lid = loan_id(1, 1)
    at = open_app(ExplainerDown(), page=PAGE, loan_id=lid)
    at.button(key="ld_explain").click().run()
    assert not at.exception
    assert any("Explanation unavailable" in w.value for w in at.warning)
    assert not any("not responding" in e.value for e in at.error)
    assert "Risk Explainer" in [h.value for h in at.subheader]


class ExplainerWithDrivers(FakeClient):
    """An explanation whose narrative leaves the drivers out, as the explainer's narrative may."""

    def explain(self, loan_id: str, release: str | None = None) -> dict:
        self._log("explain", loan_id=loan_id, release=release)
        return {
            "status": "answered",
            "confidence": "medium",
            "grounded": True,
            "fallback_used": False,
            "answer": "",
            "explanation": {
                "narrative": "The loan is on the list because it is 4 months behind now.",
                "driver_explanations": [
                    {
                        "feature": "since_late",
                        "explanation": "Up to 5 payments behind: 1.13 times the odds.",
                        "citation_ids": [],
                    },
                    {
                        "feature": "orig_interest_rate",
                        "explanation": "Rate at origination 7.625%.",
                        "citation_ids": [],
                    },
                ],
            },
            "citations": [],
        }


def test_explanation_shows_each_driver_sentence(fake):
    lid = loan_id(1, 1)
    at = open_app(ExplainerWithDrivers(), page=PAGE, loan_id=lid)
    at.button(key="ld_explain").click().run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "**Drivers**" in text
    assert "- Up to 5 payments behind: 1.13 times the odds." in text
    assert "- Rate at origination 7.625%." in text
