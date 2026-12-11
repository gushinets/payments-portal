"""Narrow Swagger agreement/subscription contracts and accepted-term proof.

No balance, credit or payment eligibility is inferred. Missing effective facts
are incomplete proof; mutable outer_id and catalog tariff_price are not identity.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator

from app.domains.billing.reconciliation_contracts import SubscriptionLifecycleReason
from app.domains.catalog.product_link import CurrentOffer, ProductLinkRequest
from app.integrations.lbx.customer import PrivateDto
from app.integrations.lbx.dto import ExactNumber
from app.integrations.lbx.errors import LbxResponseInvalid, LbxScopeMismatch
from app.models import (
    ExternalSubscriptionFinancialAccessStatus as Financial,
    ExternalSubscriptionLifecycleStatus as Lifecycle,
)

Id = Annotated[int, Field(strict=True, gt=0)]
MAX_FINANCIAL_INVENTORY_ROWS = 100
ADMINISTRATIVE_BLOCKING = 3
EMPTY_CALENDAR = {None, "", "0000-00-00", "0000-00-00 00:00:00", "1970-01-01", "1970-01-01 00:00:00"}


@dataclass
class CreateCancellation:
    """Send evidence for one CREATE attempt, recorded before propagating cancellation."""

    proven_not_sent: bool = False


def require_provider_identity(value: int) -> None:
    if type(value) is not int or value <= 0:
        raise LbxScopeMismatch()


class Agreement(PrivateDto):
    agreement_id: Id
    user_id: Id
    organization_id: Id | None = None
    agreement_number: str | None = None
    is_offer: bool | None = None
    create_date: str | None = None
    close_date: str | None = None
    balance: ExactNumber | None = None
    credit: ExactNumber | None = None


class SubscriptionService(PrivateDto):
    tariff_service_id: Id
    service_id: Id | None = None
    is_taxed: bool | None = None
    multiplicator: ExactNumber | None = None
    price: ExactNumber | None = None
    connection_price: ExactNumber | None = None
    bulk_price: ExactNumber | None = None
    bulk_include_amount: ExactNumber | None = None
    periodic_service: int | None = None
    bulk_service: bool | None = None


class Subscription(PrivateDto):
    subscription_id: Id
    subscription_instance_id: Id | None = None
    outer_id: str | None = None
    agreement_id: Id
    tariff_id: Id
    period_id: Id | None = None
    period_type: int | None = None
    period_length: int | None = None
    state: int | None = None
    current_blocking: int | None = None
    is_demo: bool | None = None
    is_offer_agrm: bool | None = None
    currency_symbol: str | None = None
    total_price: ExactNumber | None = None
    services: list[SubscriptionService] | None = None
    subscription_start_date: str | None = None
    subscription_end_date: str | None = None
    subscription_instance_start_date: str | None = None
    subscription_instance_end_date: str | None = None
    last_tariffication_period_start: str | None = None
    last_tariffication_period_end: str | None = None

    @field_validator(
        "subscription_start_date",
        "subscription_end_date",
        "subscription_instance_start_date",
        "subscription_instance_end_date",
        "last_tariffication_period_start",
        "last_tariffication_period_end",
    )
    @classmethod
    def provider_calendar(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?)?",
            value,
        ):
            raise ValueError("invalid provider calendar evidence")
        return value


class AgreementReceipt(PrivateDto):
    agreement_id: Id


class SubscriptionReceipt(PrivateDto):
    subscription_id: Id


class AgreementCreated(PrivateDto):
    code: Literal[200, 201]
    response: AgreementReceipt


class SubscriptionCreated(PrivateDto):
    code: Literal[200, 201]
    response: SubscriptionReceipt


class NewAgreement(PrivateDto):
    user_id: Id
    organization_id: Id
    agreement_number: str
    create_date: date
    is_offer: Literal[False] = False

    def request_document(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class NewSubscription(PrivateDto):
    agreement_id: Id
    tariff_id: Id
    period_id: Id
    tariff_service_id: Id
    quantity: Id
    outer_id: str
    blank_starts_on: date | None = None

    def request_document(self) -> dict[str, Any]:
        if self.blank_starts_on is not None:
            return {
                "agreement_id": self.agreement_id,
                "tariff_id": self.tariff_id,
                "period_id": self.period_id,
                "outer_id": self.outer_id,
                "activate_by_balance": False,
                "activate_manually": False,
                "demo_period_length": 0,
                "subscription_start_date": f"{self.blank_starts_on.isoformat()} 00:00:00",
                "services": [],
            }
        return {
            "agreement_id": self.agreement_id,
            "tariff_id": self.tariff_id,
            "period_id": self.period_id,
            "outer_id": self.outer_id,
            "activate_by_balance": True,
            "activate_manually": False,
            "demo_period_length": 0,
            "services": [{"tariff_service_id": self.tariff_service_id, "multiplicator": self.quantity}],
        }


def prove_agreement(point: Agreement, *, user_id: int, seller_id: int, number: str) -> None:
    if point.organization_id is None or point.agreement_number is None or point.is_offer is None:
        raise LbxResponseInvalid()
    if (point.user_id, point.organization_id, point.agreement_number, point.is_offer) != (
        user_id,
        seller_id,
        number,
        False,
    ):
        raise LbxScopeMismatch()


def agreement_is_closed(point: Agreement) -> bool:
    """Validate calendar evidence without assigning a timezone or an instant."""
    if point.close_date in EMPTY_CALENDAR:
        return False
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?: [0-9]{2}:[0-9]{2}:[0-9]{2})?", point.close_date):
        raise LbxResponseInvalid()
    try:
        datetime.fromisoformat(point.close_date)
    except ValueError:
        raise LbxResponseInvalid() from None
    return True


def subscription_lifecycle(point: Subscription) -> tuple[Lifecycle, Financial, SubscriptionLifecycleReason]:
    """Recognized canonical states; unknown codes never prove a negative."""
    states = {
        (-2, 0): (Lifecycle.INACTIVE, Financial.BLOCKED, SubscriptionLifecycleReason.WAITING),
        (-1, 0): (Lifecycle.INACTIVE, Financial.BLOCKED, SubscriptionLifecycleReason.INACTIVE),
        (0, 0): (Lifecycle.INACTIVE, Financial.BLOCKED, SubscriptionLifecycleReason.INACTIVE),
        (2, 0): (Lifecycle.ACTIVE, Financial.ALLOWED, SubscriptionLifecycleReason.ACTIVE),
        (2, 1): (Lifecycle.ACTIVE, Financial.BLOCKED, SubscriptionLifecycleReason.FINANCIAL_BLOCK),
        (2, ADMINISTRATIVE_BLOCKING): (
            Lifecycle.ACTIVE,
            Financial.BLOCKED,
            SubscriptionLifecycleReason.ADMINISTRATIVE_BLOCK,
        ),
        (3, 0): (Lifecycle.ENDED, Financial.BLOCKED, SubscriptionLifecycleReason.ENDED),
        (3, 1): (Lifecycle.ENDED, Financial.BLOCKED, SubscriptionLifecycleReason.ENDED),
        (3, ADMINISTRATIVE_BLOCKING): (Lifecycle.ENDED, Financial.BLOCKED, SubscriptionLifecycleReason.ENDED),
    }
    result = states.get((point.state, point.current_blocking))
    if result is None:
        raise LbxResponseInvalid()
    return result


def require_preparable_agreement(point: Agreement) -> None:
    if agreement_is_closed(point):
        raise LbxResponseInvalid()


def require_payable_subscription(point: Subscription) -> None:
    if subscription_lifecycle(point)[0] == Lifecycle.ENDED:
        raise LbxResponseInvalid()


def prove_subscription(
    point: Subscription, *, agreement_id: int, selection: ProductLinkRequest, offer: CurrentOffer
) -> None:
    """Original effective-term proof is independent of current payability."""
    prove_effective_terms(point, agreement_id=agreement_id, selection=selection, offer=offer)


def prove_effective_terms(
    point: Subscription, *, agreement_id: int, selection: ProductLinkRequest, offer: CurrentOffer
) -> None:
    """Compare accepted effective terms, independently of lifecycle/calendar."""
    # Relationship contradictions are independent of commercial completeness.
    if point.agreement_id != agreement_id:
        raise LbxScopeMismatch()
    expected = (
        (point.agreement_id, agreement_id),
        (point.tariff_id, selection.tariff_id),
        (point.period_id, selection.period_id),
        (point.period_type, {"day": 1, "week": 2, "month": 3, "year": 4}[offer.period.unit]),
        (point.period_length, offer.period.length),
        (point.is_demo, False),
        (point.is_offer_agrm, False),
        (point.total_price, offer.money.recurring_amount),
    )
    required = (
        point.period_id,
        point.period_type,
        point.period_length,
        point.is_demo,
        point.is_offer_agrm,
        point.currency_symbol,
        point.total_price,
        point.services,
    )
    for service in point.services or ():
        required += (service.multiplicator, service.price, service.periodic_service, service.bulk_service)
        # Zero accepted connection charges need no unrelated optional field.
        if offer.money.connection_amount != 0:
            required += (service.connection_price,)
    if any(value is None for value in required):
        raise LbxResponseInvalid()
    # A known difference becomes COMPLETE_MISMATCH only after full material
    # reconstruction. Current catalog prices never substitute for these facts.
    if any(value != wanted for value, wanted in expected):
        raise LbxScopeMismatch()
    if offer.money.currency != "RUB" or point.currency_symbol.casefold() not in {"rub", "руб", "₽"}:
        raise LbxScopeMismatch()
    if len(point.services) != 1:
        if offer.one_time_amount is not None and not point.services:
            raise LbxResponseInvalid()
        raise LbxScopeMismatch()
    service = point.services[0]
    one_time = offer.one_time_amount is not None
    if one_time and (service.service_id is None or service.is_taxed is None):
        raise LbxResponseInvalid()
    expected_service = (
        (service.tariff_service_id, selection.tariff_service_id),
        (service.multiplicator, Decimal(selection.quantity)),
        (service.price, offer.one_time_amount if one_time else offer.money.recurring_unit_amount),
        (service.periodic_service, 0 if one_time else 1),
        (service.is_taxed, False if one_time else service.is_taxed),
        (service.bulk_service, False),
        (service.connection_price, offer.money.connection_unit_amount),
    )
    if (
        any(value is not None and value != wanted for value, wanted in expected_service)
        or service.bulk_price not in {None, Decimal(0)}
        or service.bulk_include_amount not in {None, Decimal(0)}
    ):
        raise LbxScopeMismatch()


def inventory_terminal(point: Subscription) -> bool:
    return subscription_lifecycle(point)[0] == Lifecycle.ENDED
