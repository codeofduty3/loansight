from datetime import date

import pytest

from loansight_common.releases import format_release, parse_release, previous_release


def test_round_trip():
    assert format_release(parse_release("2026-06")) == "2026-06"


@pytest.mark.parametrize("bad", ["2026-05", "2026-6", "26-06", "2026-06-01", ""])
def test_rejects_non_release_months(bad):
    with pytest.raises(ValueError):
        parse_release(bad)


def test_format_rejects_non_quarter_end():
    with pytest.raises(ValueError):
        format_release(date(2026, 5, 1))


@pytest.mark.parametrize(("release", "expected"), [("2026-06", "2026-03"), ("2026-03", "2025-12")])
def test_previous_release(release, expected):
    assert previous_release(release) == expected
