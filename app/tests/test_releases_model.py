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


def queue_table(at):
    return next(df.value for df in at.dataframe if "First 50: r2 rule" in df.value.columns)


def test_queue_results_without_a_model(fake):
    """The fake's complete release had no model: every tier used the rule, and the model column is blank."""
    at = open_app(fake, page=PAGE)
    assert not at.exception
    table = queue_table(at)
    assert list(table["Tier"]) == ["Tier 1", "Tier 2", "Tier 3", "Tier 4", "All tiers"]
    assert set(table["Release"]) == {"June 2025"}
    total = table.iloc[-1]
    assert (total["Loans"], total["Defaults"], total["First 50: order used"], total["First 50: r2 rule"]) == (
        40,
        12,
        12,
        12,
    )
    assert table["First 50: model"].isna().all()
    assert total["Order used"] == "rule · rule · rule · rule"


def test_queue_results_by_each_order(fake):
    fake.queue_results_body = {
        "queue_size": 50,
        "releases": [
            {
                "release": "2025-06",
                "model_version": "2025-06_r1",
                "tiers": [
                    {
                        "tier": t,
                        "order_source": "rule" if t == 1 else "model",
                        "trouble_loans": 100,
                        "defaults": 30,
                        "defaults_chosen": chosen,
                        "defaults_rule": rule,
                        "defaults_model": model,
                    }
                    for t, chosen, rule, model in (
                        (1, 20, 20, 18),
                        (2, 12, 9, 12),
                        (3, 5, 6, 5),
                        (4, 4, 4, 4),
                    )
                ],
            }
        ],
    }
    at = open_app(fake, page=PAGE)
    total = queue_table(at).iloc[-1]
    assert (total["First 50: order used"], total["First 50: r2 rule"], total["First 50: model"]) == (
        41,
        39,
        39,
    )
    assert total["Order used"] == "rule · model · model · model"


def test_queue_results_labelled_apart_from_the_design_check(fake):
    at = open_app(fake, page=PAGE)
    assert any(
        "Not the design check: these include the 20% development sample" in c.value for c in at.caption
    )


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"queue_size": 50, "releases": []}, "No served release has complete 12-month outcomes yet."),
        (None, "This API has no queue results yet (`/model/queue-results`)."),
    ],
    ids=["no-complete-release", "no-endpoint"],
)
def test_queue_results_empty(fake, body, message):
    fake.queue_results_body = body
    at = open_app(fake, page=PAGE)
    assert not at.exception
    assert message in [i.value for i in at.info]
