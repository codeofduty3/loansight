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
    assert list(at.dataframe[0].value["Group"]) == ["TX", "FL", "CA"]
    assert set(at.dataframe[0].value["Change in share (points)"]) == {"+0.1"}


def test_loans_table_and_filters(fake):
    at = open_app(fake, page=PAGE)
    loans = at.dataframe[1].value
    assert len(loans) == 24
    assert link_ids(loans)[0] == "1000-0000-1001"
    assert set(link_releases(loans)) == {"2026-06"}
    assert "What happened" not in loans.columns  # live release: outcomes unknown

    at.selectbox[1].select(2).run()  # tier
    at.selectbox(key="pt_group_state").select("TX").run()
    assert not at.exception
    sent = fake.last("watchlist")
    assert (sent["tier"], sent["state"], sent["release"]) == (2, "TX", "2026-06")
    assert set(at.dataframe[1].value["Tier"]) == {2}


def test_past_release_shows_what_happened(fake):
    at = open_app(fake, page=PAGE)
    at.sidebar.selectbox(key="release").select("2026-03").run()
    assert not at.exception
    loans = at.dataframe[1].value
    assert loans.iloc[0]["What happened"] == "Defaulted (May 2026)"
    assert set(link_releases(loans)) == {"2026-03"}  # links follow the release picked
    assert fake.last("watchlist")["release"] == "2026-03"


def test_csv_download_is_offered(fake):
    at = open_app(fake, page=PAGE)
    assert at.download_button[0].label == "Download all (CSV)"


def test_the_two_group_pickers_are_independent(fake):
    at = open_app(fake, page=PAGE)
    at.selectbox(key="pt_group_state").select("TX").run()
    at.selectbox(key="pt_group_by").select("channel").run()  # the groups table only
    assert not at.exception
    assert at.selectbox(key="pt_loans_group_by").value == "state"
    assert fake.last("watchlist")["state"] == "TX"

    at.selectbox(key="pt_loans_group_by").select("channel").run()  # the loans only
    assert not at.exception
    assert at.selectbox(key="pt_group_by").value == "channel"
    assert "state" not in fake.last("watchlist")
