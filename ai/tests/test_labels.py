"""Driver labels for the payment-trouble model's inputs (``Driver.label``)."""

from loansight_ai.mcp_server.labels import driver_label


def test_model_input_labels():
    assert driver_label("tier", 2) == "Tier 2 (30 days late now)"
    assert driver_label("tier", 4) == "Tier 4 (current now, late in the last 12 months)"
    assert driver_label("consec_late", 3) == "Late 3 months in a row"
    assert driver_label("worst_dq_12m", 4) == "Up to 4 payments behind in the last 12 months"
    assert driver_label("cures_36m", 2) == "Caught up 2 times in the last 3 years"
    assert driver_label("forb_months_12m", 5) == "Forbearance 5 of the last 12 months"
    assert driver_label("servicer", "Big Bank") == "Servicer: Big Bank"
    assert driver_label("consec_late", None) == "Consec late not reported"


def test_last_late_and_delinquency_read_as_english():
    assert driver_label("months_since_last_late", 0) == "Last late payment: this month"
    assert driver_label("months_since_last_late", 1) == "Last late payment: 1 month ago"
    assert driver_label("months_since_last_late", 5) == "Last late payment: 5 months ago"
    assert driver_label("months_delinquent_now", 2) == "2 months delinquent now"
    assert driver_label("months_delinquent_now", 0) == "Not delinquent now"


def test_worst_delinquency_at_the_cap_and_months_delinquent_read_correctly():
    assert driver_label("worst_dq_12m", 6) == "6 or more payments behind in the last 12 months"
    assert driver_label("worst_dq_12m", 3) == "Up to 3 payments behind in the last 12 months"
    assert driver_label("months_delinquent_now", 1) == "1 month delinquent now"
    assert driver_label("months_delinquent_now", 16) == "16 months delinquent now"
