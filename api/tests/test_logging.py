import logging

from loansight_api.main import create_app


def test_info_lines_are_enabled_after_the_app_starts():
    # Uvicorn configures only its own loggers; the API's INFO lines (serving loads, backups, agent
    # traces) reach stderr, and so CloudWatch, only if the root logger lets INFO through.
    create_app()
    assert logging.getLogger().getEffectiveLevel() <= logging.INFO
    assert logging.getLogger("loansight_api.serving").isEnabledFor(logging.INFO)
    assert logging.getLogger("httpx").level == logging.WARNING
