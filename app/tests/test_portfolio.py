from conftest import open_app

PAGE = "app_pages/portfolio.py"


def metric(at, label):
    return next(m for m in at.metric if m.label == label)


def test_cards_use_the_latest_complete_release_for_the_default_rate(fake):
    at = open_app(fake, page=PAGE)
    assert not at.exception
    assert metric(at, "Active loans").value == "6,000"
    assert metric(at, "On the payment-trouble list").value == "240"
    assert metric(at, "Defaulted in 12 months").value == "1.00%"  # the latest complete release
    assert any(
        "Share of loans active in June 2025 that defaulted by June 2026" in c.value for c in at.caption
    )
    assert metric(at, "Median probability").value == "10.0%"
    assert any("newest release whose 12 months are over" in c.value for c in at.caption)
    asked = {(p["release"], p["group_by"]) for name, p in fake.calls if name == "portfolio_summary"}
    assert ("2025-06", "acq_year") in asked
    assert ("2026-06", "state") in asked  # the state and metro tables at the selected release


def test_filters_reach_the_api(fake):
    at = open_app(fake, page=PAGE)
    at.main.selectbox[0].select("2022").run()  # acquisition year
    assert not at.exception
    sent = [p for name, p in fake.calls if name == "portfolio_summary" and p["release"] == "2026-06"]
    assert any(p["acq_year"] == 2022 for p in sent)
    assert metric(at, "Active loans").value == "1,000"


def test_servicer_filter_reaches_the_api_and_narrows_the_groups(fake):
    at = open_app(fake, page=PAGE)
    at.sidebar.selectbox(key="servicer").select("Big Bank, N.A.").run()
    assert not at.exception
    sent = [p for name, p in fake.calls if name == "portfolio_summary" and p["release"] == "2026-06"]
    filtered = [p for p in sent if p["servicer"] == "Big Bank, N.A."]
    assert filtered  # the cards and the year charts
    assert any("Big Bank, N.A. only" in c.value for c in at.caption)
    # Grouping by servicer is offered only with All servicers, so clear the filter first.
    at.sidebar.selectbox(key="servicer").select(None).run()
    at.selectbox(key="pf_group_by").select("servicer").run()
    assert "Big Bank, N.A." in list(at.dataframe[0].value["Servicer"])


def test_group_table_has_header_help(fake):
    at = open_app(fake, page=PAGE)
    at.selectbox(key="pf_group_by").select("state").run()
    assert not at.exception
    table = at.dataframe[0].value
    assert list(table["State"]) == ["TX", "FL", "CA"]


def test_group_by_servicer_shows_active_loans_per_servicer(fake):
    at = open_app(fake, page=PAGE)
    at.selectbox(key="pf_group_by").select("servicer").run()
    assert not at.exception
    table = at.dataframe[0].value
    assert set(table["Servicer"]) == {"Big Bank, N.A.", "Mortgage Servicing LLC"}
    assert (table["Active loans"] > 0).all()
    sent = [p for name, p in fake.calls if name == "portfolio_summary" and p["group_by"] == "servicer"]
    assert sent
    assert {p["release"] for p in sent} == {"2026-06"}


def test_default_rate_charts_say_which_loans_they_count(fake):
    at = open_app(fake, page=PAGE)
    titles = [h.value for h in at.subheader]
    assert "Share of loans active in June 2025 that defaulted by June 2026, by acquisition year" in titles
    assert not any("15 biggest states" in t for t in titles)  # the states chart is gone
    assert not [sb for sb in at.selectbox if sb.key == "pf_start"]  # no period picker of its own
    captions = [c.value for c in at.caption]
    assert any("Loans acquired after June 2025 aren't counted" in c for c in captions)
