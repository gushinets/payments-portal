"""Lossless LBX calendar normalization. Naive timestamps never acquire a zone."""

from dataclasses import replace
from datetime import UTC, date, datetime, time

from pydantic import AwareDatetime, BaseModel, ValidationError

from app.domains.billing.paid_cycles import CalendarEvidence, CalendarPrecision
from app.domains.billing.reconciliation_contracts import (
    RECONCILIATION_READ_SCHEMAS,
    CommercialProof,
    SubscriptionProof,
)
from app.domains.catalog.commercial_offer import CommercialPeriod
from app.integrations.lbx.financial import EMPTY_CALENDAR
from app.models import BillingStateObservation, BillingStateObservationKind


class _ObservedCloseCalendar(BaseModel):
    subscription_start_date: str | None
    subscription_end_date: AwareDatetime
    subscription_instance_end_date: str | None = None


class _ObservedClose(BaseModel):
    calendar: _ObservedCloseCalendar
    cycle: CalendarEvidence | None
    preserved_close_day: date | None = None


def normalize_access_end(value: str | None) -> datetime | None:
    """Only an explicit zoned instant establishes a finite access boundary."""
    if value in EMPTY_CALENDAR or len(value) == 10:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.utcoffset() is not None else None


def _compatible_instance_end(value: str | None, cutoff: datetime) -> bool:
    return value in EMPTY_CALENDAR or normalize_access_end(value) == cutoff


def _parse_calendar_value(value: str) -> date | datetime:
    return date.fromisoformat(value) if len(value) == 10 else datetime.fromisoformat(value)


def _same_subscription_start(current: str | None, previous: str | None) -> bool:
    if current == previous:
        return True
    if current is None or previous is None or current in EMPTY_CALENDAR or previous in EMPTY_CALENDAR:
        return False
    try:
        return _parse_calendar_value(current) == _parse_calendar_value(previous)
    except ValueError:
        return False


def preserve_reencoded_close(
    proof: SubscriptionProof, period: CommercialPeriod, latest: BillingStateObservation | None
) -> SubscriptionProof:
    """Keep the proven calendar day when both reads name the same exact close."""
    cutoff = proof.access_end_at
    if (
        latest is None
        or not proof.complete
        or proof.commercial != CommercialProof.MATCH
        or proof.existing_allowance_only
        or cutoff is None
        or (period.unit, period.length, period.anchor) != ("month", 1, "instance_start")
        or not _compatible_instance_end(proof.calendar.get("subscription_instance_end_date"), cutoff)
        or latest.observation_kind != BillingStateObservationKind.AUTHORITATIVE_SUBSCRIPTION_READ
        or latest.evidence_schema_version not in RECONCILIATION_READ_SCHEMAS
        or latest.completeness_classification != "complete"
        or latest.result_classification != CommercialProof.MATCH
    ):
        return proof
    try:
        previous = _ObservedClose.model_validate(latest.evidence_document)
    except ValidationError:
        return proof
    cycle = previous.cycle
    calendar = proof.calendar
    if (
        cycle is None
        or cycle.precision != CalendarPrecision.DATE
        or previous.calendar.subscription_end_date != cutoff
        or not _compatible_instance_end(previous.calendar.subscription_instance_end_date, cutoff)
        or (proof.cycle or normalize_calendar(calendar, period)) != cycle
        or not _same_subscription_start(
            calendar.get("subscription_start_date"), previous.calendar.subscription_start_date
        )
    ):
        return proof
    close_day = previous.preserved_close_day or previous.calendar.subscription_end_date.date()
    if not cycle.start <= close_day.isoformat() <= cycle.end:
        return proof
    return replace(
        proof,
        calendar_complete=True,
        cycle=cycle,
        existing_allowance_only=True,
        preserved_close_day=close_day,
        reasons=tuple(reason for reason in proof.reasons if reason != "current_calendar_incomplete"),
    )


def monthly_instance_start_date(value: date | datetime, period: CommercialPeriod) -> date | None:
    """Interpret a start only in the observed one-month, date-cycle profile.

    Callers establish date-only cycle bounds. A naive midnight is a calendar
    representation, never proof of a timezone or an exact access deadline.
    """
    if (period.unit, period.length, period.anchor) != ("month", 1, "instance_start"):
        return None
    if isinstance(value, datetime):
        if value.utcoffset() is not None or value.time() != time.min:
            return None
        return value.date()
    return value


def normalize_calendar(calendar: dict[str, str | None], period: CommercialPeriod) -> CalendarEvidence | None:
    start = calendar.get("last_tariffication_period_start")
    end = calendar.get("last_tariffication_period_end")
    anchor = calendar.get(
        "subscription_start_date" if period.anchor == "first_instance_start" else "subscription_instance_start_date"
    )
    if period.anchor == "calendar_month":
        anchor = calendar.get("subscription_start_date")
        # Calendar-month periods are anchored to the calendar, not activation time.
        if anchor not in EMPTY_CALENDAR:
            try:
                if len(anchor) == 10:
                    anchor = date.fromisoformat(anchor).replace(day=1).isoformat()
                else:
                    parsed = datetime.fromisoformat(anchor)
                    if parsed.utcoffset() is not None:
                        anchor = parsed.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()
            except ValueError:
                return None
    if start in EMPTY_CALENDAR or end in EMPTY_CALENDAR:
        return None
    try:
        if len(start) == 10 and len(end) == 10 and anchor not in EMPTY_CALENDAR:
            parsed_anchor = _parse_calendar_value(anchor)
            calendar_anchor = monthly_instance_start_date(parsed_anchor, period)
            if calendar_anchor is not None:
                # Epoch is missing evidence, including equivalent midnight spellings.
                if calendar_anchor == date(1970, 1, 1):
                    return None
                anchor = calendar_anchor.isoformat()
        values = [start, end] + ([anchor] if anchor not in EMPTY_CALENDAR else [])
        if all(len(value) == 10 for value in values):
            for value in values:
                date.fromisoformat(value)
            precision = CalendarPrecision.DATE
        elif all(len(value) > 10 and datetime.fromisoformat(value).utcoffset() is not None for value in values):
            precision = CalendarPrecision.TIMESTAMP
        else:
            precision = CalendarPrecision.UNRESOLVED
    except ValueError:
        return None
    return CalendarEvidence(
        precision=precision, start=start, end=end, anchor=anchor if anchor not in EMPTY_CALENDAR else None
    )
