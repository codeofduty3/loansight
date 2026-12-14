"""Driver labels for the payment-trouble model's inputs (``Driver.label``)."""

from loansight_ai.mcp_server.labels import driver_label


def test_model_input_labels():
    assert driver_label("tier", 2) == "Tier 2"
    assert driver_label("consec_late", 3) == "Late 3 months in a row"
    assert driver_label("worst_dq_12m", 4) == "Up to 4 payments behind in the last 12 months"
    assert driver_label("cures_36m", 2) == "Caught up 2 times in the last 3 years"
    assert driver_label("forb_months_12m", 5) == "Forbearance 5 of the last 12 months"
    assert driver_label("servicer", "Big Bank") == "Servicer: Big Bank"
    assert driver_label("consec_late", None) == "Consec late not reported"
