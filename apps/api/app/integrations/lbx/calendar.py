"""Lossless LBX calendar normalization. Naive timestamps never acquire a zone."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from enum import Enum, auto
from zoneinfo import ZoneInfo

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
from app.models import ExternalSubscriptionFinancialAccessStatus as Financial


class _ObservedCloseCalendar(BaseModel):
    subscription_start_date: str | None
    subscription_end_date: AwareDatetime
    subscription_instance_end_date: str | None = None


class _ObservedClose(BaseModel):
    calendar: _ObservedCloseCalendar
    cycle: CalendarEvidence | None
    preserved_close_day: date | None = None
    reencoded_close_restricted_cycle: CalendarEvidence | None = None


BILLING_TIMEZONE = ZoneInfo("Europe/Moscow")


def billing_date_at(instant: datetime) -> date:
    return instant.astimezone(BILLING_TIMEZONE).date()


def agreement_close_date_matches(create_date: date, close_date: date, point_read_at: datetime) -> bool:
    """Validate agreement date ordering for local maintenance in the Portal RU calendar."""
    return create_date <= close_date <= billing_date_at(point_read_at)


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


def _confirmed_subscription_start(value: str | None) -> date | datetime | None:
    if value is None or value in EMPTY_CALENDAR:
        return None
    try:
        start = _parse_calendar_value(value)
    except ValueError:
        return None
    return None if start == datetime(1970, 1, 1) else start


def offset_free_timestamp_close_zone(
    cycle: CalendarEvidence, end: date | datetime, frozen_offset: tzinfo | None
) -> tzinfo | None:
    """Use the zoned cycle anchor's calendar to check an offset-free close for reuse."""
    if cycle.anchor is None:
        return None
    zone = frozen_offset or datetime.fromisoformat(cycle.anchor).tzinfo
    if zone is None:
        return None
    cycle_start = datetime.fromisoformat(cycle.start).astimezone(zone).replace(tzinfo=None)
    cycle_end = datetime.fromisoformat(cycle.end).astimezone(zone).replace(tzinfo=None)
    if isinstance(end, datetime):
        in_cycle = cycle_start <= end < cycle_end
    else:
        # A date can name any point on that day within the half-open cycle.
        in_cycle = cycle_start.date() <= end <= (cycle_end - timedelta(microseconds=1)).date()
    return zone if in_cycle else None


def offset_free_close_ordered(start: date | datetime, end: date | datetime, zone: tzinfo) -> bool:
    if isinstance(start, datetime):
        if start.utcoffset() is not None:
            start = start.astimezone(zone).replace(tzinfo=None)
        if isinstance(end, datetime):
            return start < end
        start = start.date()
    return start <= (end.date() if isinstance(end, datetime) else end)


class CalendarUse(Enum):
    STANDARD = auto()
    EXISTING_ALLOWANCE_ONLY = auto()


def _calendar_ordered(left: date | datetime, right: date | datetime, *, strict: bool = False) -> bool:
    if type(left) is type(right):
        if isinstance(left, datetime) and isinstance(right, datetime):
            if (left.utcoffset() is None) != (right.utcoffset() is None):
                return False
        return left < right if strict else left <= right
    left_day = left.date() if isinstance(left, datetime) else left
    right_day = right.date() if isinstance(right, datetime) else right
    # A date carries no time. Different days prove order without inventing a
    # timezone or midnight; a shared day at mixed precision proves neither.
    return left_day < right_day


def calendar_use(
    calendar: dict[str, str | None],
    *,
    period: CommercialPeriod,
    cycle: CalendarEvidence | None,
    frozen_offset: tzinfo | None = None,
) -> CalendarUse | None:
    """Validate calendar ordering and identify evidence that can only preserve an allowance."""
    parsed: dict[str, date | datetime] = {}
    try:
        for key, value in calendar.items():
            if value not in EMPTY_CALENDAR:
                parsed[key] = date.fromisoformat(value) if len(value) == 10 else datetime.fromisoformat(value)
    except ValueError:
        return None
    cycle_start = parsed.get("last_tariffication_period_start")
    cycle_end = parsed.get("last_tariffication_period_end")
    if (
        cycle_start is None
        or cycle_end is None
        or not _calendar_ordered(
            cycle_start, cycle_end, strict=isinstance(cycle_start, datetime) or isinstance(cycle_end, datetime)
        )
    ):
        return None

    subscription_end = parsed.get("subscription_end_date")
    date_cycle = cycle is not None and cycle.precision == CalendarPrecision.DATE
    timestamp_cycle = cycle is not None and cycle.precision == CalendarPrecision.TIMESTAMP
    close_day: date | None = None
    offset_free_close_zone = None
    early_close = False
    if (
        cycle is not None
        and subscription_end is not None
        and (period.unit, period.length, period.anchor) == ("month", 1, "instance_start")
    ):
        if date_cycle:
            close_day = subscription_end.date() if isinstance(subscription_end, datetime) else subscription_end
            # The paid calendar is inclusive. A date alone on its final day follows the standard path.
            early_close = cycle_start <= close_day <= cycle_end and (
                close_day < cycle_end or isinstance(subscription_end, datetime)
            )
        elif timestamp_cycle:
            if isinstance(subscription_end, datetime) and subscription_end.utcoffset() is not None:
                early_close = cycle_start <= subscription_end < cycle_end
            else:
                offset_free_close_zone = offset_free_timestamp_close_zone(cycle, subscription_end, frozen_offset)
                early_close = offset_free_close_zone is not None
    instance_end = parsed.get("subscription_instance_end_date")
    compatible_close = early_close and (instance_end is None or subscription_end == instance_end)
    # Keep the existing all-date completeness policy; the new start-order proof
    # is required only when interpreting the observed naive-midnight form.
    monthly_midnight = date_cycle and any(
        isinstance(value, datetime) and monthly_instance_start_date(value, period) is not None
        for value in (parsed.get("subscription_start_date"), parsed.get("subscription_instance_start_date"))
    )
    for prefix in ("subscription", "subscription_instance"):
        start, end = parsed.get(prefix + "_start_date"), parsed.get(prefix + "_end_date")
        calendar_start = monthly_instance_start_date(start, period) if start is not None and monthly_midnight else None
        if start is not None and end is not None:
            scheduled_start = monthly_instance_start_date(start, period) if compatible_close and date_cycle else None
            comparable_times = (
                isinstance(start, datetime)
                and isinstance(end, datetime)
                and (start.utcoffset() is None) == (end.utcoffset() is None)
            )
            if compatible_close and offset_free_close_zone is not None:
                interval_ordered = offset_free_close_ordered(start, end, offset_free_close_zone)
            elif scheduled_start is not None and close_day is not None and not comparable_times:
                # Equivalent instants use the subscription end's day for the date cycle.
                interval_ordered = scheduled_start <= close_day
            else:
                interval_ordered = _calendar_ordered(
                    start, end, strict=isinstance(start, datetime) or isinstance(end, datetime)
                )
            if not interval_ordered:
                return None
        if calendar_start is not None:
            if not _calendar_ordered(calendar_start, cycle_start):
                return None
        # Calendar dates may straddle activation/termination. Only explicit
        # timestamps or the bounded monthly start representation prove more.
        elif (
            start
            and (isinstance(start, datetime) or isinstance(cycle_start, datetime))
            and not _calendar_ordered(start, cycle_start)
        ):
            return None
        if (
            not compatible_close
            and end
            and (isinstance(end, datetime) or isinstance(cycle_end, datetime))
            and not _calendar_ordered(cycle_end, end)
        ):
            return None
    return CalendarUse.EXISTING_ALLOWANCE_ONLY if early_close else CalendarUse.STANDARD


def preserve_reencoded_close(
    proof: SubscriptionProof, period: CommercialPeriod, latest: BillingStateObservation | None
) -> SubscriptionProof:
    """Keep supported allowance constraints when both reads name the same exact close."""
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
    restricted_cycle = previous.reencoded_close_restricted_cycle
    cycle = restricted_cycle or previous.cycle
    calendar = proof.calendar
    if (
        cycle is None
        or cycle.precision != CalendarPrecision.DATE
        or previous.calendar.subscription_end_date != cutoff
        or not _compatible_instance_end(previous.calendar.subscription_instance_end_date, cutoff)
        or (proof.cycle or normalize_calendar(calendar, period)) != cycle
    ):
        return proof
    close_day = previous.preserved_close_day or previous.calendar.subscription_end_date.date()
    if restricted_cycle is None and not cycle.start <= close_day.isoformat() <= cycle.end:
        return proof
    current_start = _confirmed_subscription_start(calendar.get("subscription_start_date"))
    previous_start = _confirmed_subscription_start(previous.calendar.subscription_start_date)
    if current_start is not None and previous_start is not None and current_start != previous_start:
        return proof
    if restricted_cycle is not None or current_start is None or previous_start is None:
        # Carry the issuance limit across rereads. Only the fresh cycle supports reuse.
        return replace(proof, existing_allowance_only=True, reencoded_close_restricted_cycle=cycle)
    return replace(
        proof,
        calendar_complete=True,
        cycle=cycle,
        existing_allowance_only=True,
        preserved_close_day=close_day,
        reasons=tuple(reason for reason in proof.reasons if reason != "current_calendar_incomplete"),
    )


def retain_calendar(
    proof: SubscriptionProof,
    period: CommercialPeriod,
    latest: BillingStateObservation | None,
    find_frozen_offset: Callable[[CalendarEvidence], tzinfo | None],
) -> SubscriptionProof:
    if proof.access_end_at is not None:
        return preserve_reencoded_close(proof, period, latest)
    if (
        not proof.complete
        or proof.commercial != CommercialProof.MATCH
        or proof.financial != Financial.ALLOWED
        or proof.calendar.get("subscription_end_date") in EMPTY_CALENDAR
        or (period.unit, period.length, period.anchor) != ("month", 1, "instance_start")
    ):
        return proof
    cycle = proof.cycle or normalize_calendar(proof.calendar, period)
    if cycle is None or cycle.precision != CalendarPrecision.TIMESTAMP:
        return proof
    offset = find_frozen_offset(cycle)
    if offset is None:
        return proof
    use = calendar_use(proof.calendar, period=period, cycle=cycle, frozen_offset=offset)
    reasons = tuple(reason for reason in proof.reasons if reason != "current_calendar_incomplete")
    if use is None:
        reasons += ("current_calendar_incomplete",)
    return replace(
        proof,
        calendar_complete=use is not None,
        cycle=cycle if use is not None else None,
        existing_allowance_only=use is CalendarUse.EXISTING_ALLOWANCE_ONLY,
        reasons=reasons,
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
