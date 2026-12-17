"""Stored drivers that say something about risk, and one sentence per driver in the template explanation."""

from loansight_ai.agents.graph import _driver_sentence
from loansight_ai.mcp_server.service import stored_drivers


def test_a_driver_with_no_value_or_no_effect_is_left_out():
    loan = {"credit_score": None, "modified": False, "rate_change": 0.0}
    top = [
        {"feature": "rate_change", "contribution": 0.0109},
        {"feature": "credit_score", "contribution": -0.0},
        {"feature": "modified", "contribution": -0.043},
    ]
    kept = [d["feature"] for d in stored_drivers(loan, top, {})]
    assert kept == ["rate_change", "modified"]


def test_a_lowering_driver_keeps_its_direction():
    loan = {"modified": False}
    (d,) = stored_drivers(loan, [{"feature": "modified", "contribution": -0.043}], {})
    assert d["direction"] == "decreases_risk"
    assert _driver_sentence(1, d) == (
        "Loan not modified (reduces the odds of default by 4% against a loan at the model's average) "
        "pulls it down."
    )


def test_the_three_sentences_do_not_repeat():
    up = {"label": "Rate change 0.0 points", "direction": "increases_risk"}
    down = {"label": "Loan not modified", "direction": "decreases_risk"}
    first = _driver_sentence(0, up)
    assert first.startswith("The largest push is Rate change 0.0 points")
    assert "raises the estimated probability of default" in first
    assert _driver_sentence(1, down) != _driver_sentence(2, up)
    assert _driver_sentence(0, down).startswith("The largest offset is Loan not modified")


def test_tier_one_reason_is_in_months_not_days():
    from loansight_ai.agents.graph import _tier_reason

    loan = {
        "tier": 1,
        "months_delinquent_now": 16,
        "in_forbearance_now": True,
        "tier_reason": "480 days late now",
    }
    assert _tier_reason(loan) == "16 months behind now (60 or more days late), in forbearance now"
    assert _tier_reason({**loan, "months_delinquent_now": 1}).startswith("1 month behind")
    assert _tier_reason({"tier": 2, "tier_reason": "30 days late now"}) == "30 days late now"


def test_delinquency_driver_says_it_only_marks_the_60_day_point():
    from loansight_ai.agents.graph import _driver_sentence, _with_note

    d = _with_note(
        {
            "feature": "months_delinquent_now",
            "label": "16 months delinquent now",
            "value": 16,
            "direction": "increases_risk",
            "contribution": 1.8,
        }
    )
    sentence = _driver_sentence(0, d)
    assert "16 months delinquent now" in sentence
    assert "does not grow with how far behind" in sentence
    two = _with_note(
        {
            "feature": "months_delinquent_now",
            "label": "2 months delinquent now",
            "value": 2,
            "direction": "increases_risk",
            "contribution": 1.8,
        }
    )
    assert "60-day point" in two["note"]
    other = _with_note(
        {
            "feature": "credit_score",
            "label": "Credit score 640",
            "value": 640,
            "direction": "increases_risk",
            "contribution": 0.2,
        }
    )
    assert "note" not in other


def test_a_tiny_months_delinquent_term_is_not_shown():
    loan = {"months_delinquent_now": 1, "rate_change": 0.02}
    top = [
        {"feature": "months_delinquent_now", "contribution": 0.0058},
        {"feature": "rate_change", "contribution": 0.3},
    ]
    assert [d["feature"] for d in stored_drivers(loan, top, {})] == ["rate_change"]


def test_tier_constant_drivers_are_left_out():
    tier1 = {"tier": 1, "rate_change": 0.02}
    top = [{"feature": "tier", "contribution": 2.1}, {"feature": "rate_change", "contribution": 0.3}]
    assert [d["feature"] for d in stored_drivers(tier1, top, {})] == ["rate_change"]
    tier2 = {"tier": 2, "months_since_last_late": 0}
    top2 = [{"feature": "months_since_last_late", "contribution": 0.27}]
    assert stored_drivers(tier2, top2, {}) == []
    tier1_late = {"tier": 1, "months_since_last_late": 0}
    assert stored_drivers(tier1_late, [{"feature": "months_since_last_late", "contribution": 0.27}], {}) == []
    tier3 = {"tier": 3, "months_since_last_late": 2}
    top3 = [{"feature": "months_since_last_late", "contribution": 0.27}]
    assert [d["feature"] for d in stored_drivers(tier3, top3, {})] == ["months_since_last_late"]


def test_odds_change_is_a_whole_percent_from_the_weight():
    from loansight_ai.mcp_server.comparison import odds_change_pct

    assert odds_change_pct(-0.043) == -4
    assert odds_change_pct(0.81) == 125
    assert odds_change_pct(0.0) == 0
    assert odds_change_pct(0.004) == 0


def test_a_driver_that_leaves_the_odds_unchanged_says_so():
    d = {"feature": "x", "label": "X 1", "direction": "increases_risk", "odds_change_pct": 0}
    assert _driver_sentence(1, d) == (
        "X 1 (leaves the odds of default about unchanged against a loan at the model's average) "
        "also raises it."
    )


def test_the_percent_in_the_sentence_is_grounded_in_the_driver():
    from loansight_ai.guardrails.grounding import check_grounding

    d = {
        "feature": "modified",
        "label": "Loan not modified",
        "direction": "decreases_risk",
        "odds_change_pct": -4,
    }
    sentence = _driver_sentence(1, d)
    assert "4%" in sentence
    assert check_grounding(sentence, [[d]]) == (True, [])


def test_the_explainer_words_its_own_sentences_and_copies_the_numbers():
    """The explainer writes its sentences in its own words; the numbers stay as the code gives them."""
    from loansight_ai.agents import prompts

    rules = prompts.EXPLAIN_SYSTEM
    assert "Say it exactly as given" not in rules
    assert "quote its tier_reason" not in rules
    assert "in your own words" in rules
    assert "Copy each number exactly as" in rules


def test_the_explainer_states_each_fact_once():
    """The narrative gives the tier, rank and probability; the tier item the payment record; each
    driver a fact no other item gives. Probabilities are written as percents."""
    from loansight_ai.agents import prompts

    rules = prompts.EXPLAIN_SYSTEM
    assert "Say each fact once" in rules
    assert "does not repeat the rank" in rules
    assert "never repeat the payment record" in rules
    assert "0.936 -> 93.6%" in rules
