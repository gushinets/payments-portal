"""Regression coverage for the rolling timestamp fixtures used by paid reads."""

from datetime import datetime

import pytest

from app.domains.billing.paid_cycles import CalendarEvidence, CalendarPrecision, CycleKind, classify_cycle
from app.domains.catalog.commercial_offer import CommercialPeriod
from apps.api.tests.factories.paid_runtime import timestamp_cycle_ending_at


@pytest.mark.parametrize(
    ("previous", "boundary"),
    [
        ("2026-11-30", "2026-12-31"),
        ("2026-02-28", "2026-03-29"),
        ("2028-02-29", "2028-03-31"),
        ("2026-12-31", "2027-01-31"),
    ],
)
def test_timestamp_fixture_preserves_anniversary(previous: str, boundary: str) -> None:
    time = "T12:34:56.123456+00:00"
    end = datetime.fromisoformat(boundary + time)
    source = timestamp_cycle_ending_at(end)
    evidence = CalendarEvidence(
        precision=CalendarPrecision.TIMESTAMP,
        anchor=source["subscription_instance_start_date"],
        start=source["last_tariffication_period_start"],
        end=source["last_tariffication_period_end"],
    )
    assert evidence.start == previous + time
    assert evidence.end == boundary + time
    period = CommercialPeriod("month", 1, "instance_start", end.date().replace(month=1, day=1), None)
    assert classify_cycle(evidence, period).kind == CycleKind.FIRST
