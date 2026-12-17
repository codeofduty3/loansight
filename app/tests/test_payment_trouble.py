from conftest import link_ids, link_releases, open_app

PAGE = "app_pages/payment_trouble.py"


def test_tiers_show_their_counts_and_order(fake):
    at = open_app(fake, page=PAGE)
    assert not at.exception
    assert at.title[0].value == "Payment-trouble list"
    assert [m.value for m in at.metric[:4]] == ["6", "6", "6", "6"]
    captions = [c.value for c in at.caption]
    assert "Ordered by the rule: most months behind first" in captions
    assert "Ordered by the model: highest probability of default first" in captions


def test_movement_and_groups(fake):
    at = open_app(fake, page=PAGE)
    assert at.subheader[0].value == "What changed since March 2026"
    headline = {m.label: m.value for m in at.metric[4:]}
    assert headline["New to the list"] == "4"
    assert headline["Moved to a worse tier"] == "2"
    assert headline["Defaulted"] == "1"
    assert headline["Recovered"] == "0"
    table = at.html[0].value
    assert 'data-tip="4 loans that were not on the list at March 2026 joined the list in tier 1' in table
    assert 'data-tip="1 of the 1 loans in tier 1 at March 2026 defaulted by June 2026."' in table
    assert not any(h.value == "Where the trouble is" for h in at.subheader)  # the state table is gone


def test_loans_table_and_filters(fake):
    at = open_app(fake, page=PAGE)
    loans = at.dataframe[0].value
    assert len(loans) == 24
    assert link_ids(loans)[0] == "1000-0000-1001"
    assert set(link_releases(loans)) == {"2026-06"}
    assert "What happened" not in loans.columns  # live release: outcomes unknown

    next(s for s in at.selectbox if s.label == "Tier").select(2).run()
    at.selectbox(key="pt_group_state").select("TX").run()
    assert not at.exception
    sent = fake.last("watchlist")
    assert (sent["tier"], sent["state"], sent["release"]) == (2, "TX", "2026-06")
    assert set(at.dataframe[0].value["Tier"]) == {2}


def test_past_release_shows_what_happened(fake):
    at = open_app(fake, page=PAGE)
    at.selectbox(key="release").select("2026-03").run()
    assert not at.exception
    loans = at.dataframe[0].value
    assert loans.iloc[0]["What happened"] == "Defaulted (May 2026)"
    assert set(link_releases(loans)) == {"2026-03"}  # links follow the release picked
    assert fake.last("watchlist")["release"] == "2026-03"


def test_csv_download_is_offered(fake):
    at = open_app(fake, page=PAGE)
    assert at.download_button[0].label == "Download all (CSV)"


def test_filter_by_servicer_sends_the_servicer(fake):
    at = open_app(fake, page=PAGE)
    at.selectbox(key="pt_loans_group_by").select("servicer").run()
    assert not at.exception
    at.selectbox(key="pt_group_servicer").select("Big Bank, N.A.").run()
    assert not at.exception
    assert fake.last("watchlist")["servicer"] == "Big Bank, N.A."
    assert "state" not in fake.last("watchlist")


def test_top_servicer_filter_narrows_the_summary_and_loans(fake):
    at = open_app(fake, page=PAGE)
    next(s for s in at.selectbox if s.label == "Servicer").select("Big Bank, N.A.").run()
    assert not at.exception
    summaries = [p for name, p in fake.calls if name == "watchlist_summary" and p.get("servicer")]
    assert summaries
    assert all(p["servicer"] == "Big Bank, N.A." for p in summaries)
    assert fake.last("watchlist")["servicer"] == "Big Bank, N.A."
    assert fake.last("watchlist_movement")["servicer"] == "Big Bank, N.A."


def test_channel_and_metro_filters_show_their_meaning(fake):
    at = open_app(fake, page=PAGE)
    at.selectbox(key="pt_loans_group_by").select("channel").run()
    options = at.selectbox(key="pt_group_channel").options
    assert "R (Retail)" in options
    assert "C (Correspondent)" in options
    at.selectbox(key="pt_loans_group_by").select("msa").run()
    assert any(
        o == "Los Angeles-Long Beach-Anaheim, CA (31080)" for o in at.selectbox(key="pt_group_msa").options
    )
