"""Guard the monthly fixtures against a wall-clock dependency on month length."""

from datetime import UTC, datetime

import pytest

from apps.api.tests.factories.monthly_boundaries import monthly_boundaries


@pytest.mark.parametrize(
    ("deadline", "previous", "following"),
    [
        ("2026-12-31", "2026-11-30", "2027-01-31"),
        ("2027-03-30", "2027-02-28", "2027-04-30"),
        ("2028-03-31", "2028-02-29", "2028-04-30"),
        ("2027-01-15", "2026-12-15", "2027-02-15"),
    ],
)
def test_monthly_fixture_preserves_anchor_day(deadline: str, previous: str, following: str) -> None:
    boundary = datetime.fromisoformat(deadline).replace(hour=13, minute=42, tzinfo=UTC)
    anchor, start, end = monthly_boundaries(boundary)
    assert anchor <= start < boundary < end
    assert anchor.day == boundary.day
    assert start.date().isoformat() == previous
    assert end.date().isoformat() == following
    assert anchor.timetz() == start.timetz() == boundary.timetz() == end.timetz()
