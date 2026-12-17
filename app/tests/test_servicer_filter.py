"""The sidebar's Servicer filter: one choice in session state that every page reads."""

from conftest import open_app

PT = "app_pages/payment_trouble.py"
QUEUES = "app_pages/review_queues.py"
LOAN = "app_pages/loan_detail.py"
FAIRNESS = "app_pages/fairness.py"
BIG = "Big Bank, N.A."


def test_sidebar_filter_is_one_choice_for_every_page(fake):
    at = open_app(fake, page=PT)
    at.sidebar.selectbox(key="servicer").select(BIG).run()
    assert not at.exception
    assert fake.last("watchlist_movement")["servicer"] == BIG
    at.switch_page(QUEUES).run()
    assert not at.exception
    assert fake.last("review_queue")["servicer"] == BIG
    assert any("Showing Big Bank, N.A.'s loans only" in c.value for c in at.caption)


def test_no_servicer_means_every_servicer(fake):
    at = open_app(fake, page=QUEUES)
    assert fake.last("review_queue")["servicer"] is None
    assert not any("loans only" in c.value for c in at.caption)


def test_pages_the_filter_does_not_reach_say_so(fake):
    at = open_app(fake, page=FAIRNESS)
    at.sidebar.selectbox(key="servicer").select(BIG).run()
    assert not at.exception
    assert any("covers all servicers" in i.value for i in at.info)


def test_loan_detail_notes_a_loan_of_another_servicer(fake):
    at = open_app(fake, page=LOAN)
    at.sidebar.selectbox(key="servicer").select("Mortgage Servicing LLC").run()
    assert not at.exception
    assert any("not Mortgage Servicing LLC" in i.value for i in at.info)


def test_a_servicer_from_another_release_goes_back_to_all(fake):
    at = open_app(fake, page=PT, servicer="Gone Servicer LLC")
    assert not at.exception
    assert at.session_state["servicer"] is None



def test_group_by_servicer_is_offered_only_with_all_servicers(fake):
    at = open_app(fake, page="app_pages/portfolio.py")
    assert "Servicer" in at.selectbox(key="pf_group_by").options
    at.sidebar.selectbox(key="servicer").select(BIG).run()
    assert not at.exception
    assert "Servicer" not in at.selectbox(key="pf_group_by").options
    at.sidebar.selectbox(key="servicer").select(None).run()
    assert "Servicer" in at.selectbox(key="pf_group_by").options


def test_a_servicer_group_picked_before_a_servicer_is_chosen_falls_back(fake):
    at = open_app(fake, page="app_pages/portfolio.py")
    at.selectbox(key="pf_group_by").select("servicer").run()
    assert not at.exception
    at.sidebar.selectbox(key="servicer").select(BIG).run()
    assert not at.exception
    assert at.selectbox(key="pf_group_by").value == "acq_year"


def test_payment_trouble_offers_no_servicer_filter_group_with_one_servicer(fake):
    at = open_app(fake, page=PT)
    assert "Servicer" in at.selectbox(key="pt_loans_group_by").options
    at.sidebar.selectbox(key="servicer").select(BIG).run()
    assert not at.exception
    assert "Servicer" not in at.selectbox(key="pt_loans_group_by").options
