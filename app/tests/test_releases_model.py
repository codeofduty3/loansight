from conftest import open_app

PAGE = "app_pages/releases_model.py"


def test_releases_and_retrains(fake):
    at = open_app(fake, page=PAGE)
    assert not at.exception
    releases = at.dataframe[0].value
    assert list(releases["Release"]) == ["June 2026 · live", "March 2026", "June 2025"]
    assert list(releases["Outcome window"]) == ["Not started", "3 of 12 months", "12 of 12 months"]
    assert releases.iloc[0]["Order, tiers 1–4"] == "rule · model · rule · rule"
    assert releases.iloc[2]["Model"] == "None (rule order only)"
    registry = at.dataframe[1].value
    assert list(registry["Decision"]) == ["Kept current", "Promoted"]
    assert "Not published" in [m.value for m in at.metric]


def test_order_check_caption(fake):
    at = open_app(fake, page=PAGE)
    caption = next(c.value for c in at.caption if "first 50 loans of each tier" in c.value)
    assert "Tier 1: rule ahead, 22 to 20" in caption
    assert "Tier 3: a tie (9 each)" in caption
