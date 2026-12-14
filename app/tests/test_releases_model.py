import pytest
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


def test_rule0_card_shows_r4s_verdict(fake):
    """The fake serves the API's response on R4's rows; the expected values are R4's report
    (risk/analysis/design_check_full/design_check.md, 2026-12-14)."""
    at = open_app(fake, page=PAGE)
    card = next(m for m in at.metric if m.label == "Design check (rule 0)")
    assert (card.value, card.delta) == ("Confirmed", "+340 defaults over the r2 order")
    caption = next(c.value for c in at.caption if c.value.startswith("Loans outside the development sample"))
    assert "14 releases (March 2022 to June 2025), model L43" in caption
    assert "held 1,514 defaults, against 1,174 by the r2 rule order (95% interval +285 to +396)" in caption
    assert (
        "L43 was kept over L_trouble_v2: 1,481 defaults in the first 50s by the model, against 1,468"
        in caption
    )


@pytest.mark.parametrize(
    "body", [{"draws": 2000, "seed": 0, "verdicts": [], "rows": []}, None], ids=["no-rows", "no-endpoint"]
)
def test_rule0_card_not_published_without_the_rows(fake, body):
    fake.design_check_body = body
    at = open_app(fake, page=PAGE)
    assert not at.exception
    card = next(m for m in at.metric if m.label == "Design check (rule 0)")
    assert card.value == "Not published"


def test_order_check_caption(fake):
    at = open_app(fake, page=PAGE)
    caption = next(c.value for c in at.caption if "first 50 loans of each tier" in c.value)
    assert "Tier 1: rule ahead, 22 to 20" in caption
    assert "Tier 3: a tie (9 each)" in caption
