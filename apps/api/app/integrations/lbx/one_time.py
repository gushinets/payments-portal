"""Scoped LBX ledger evidence for the verified one-time Widget purchase."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import IntEnum
from typing import Literal

from app.domains.billing.reconciliation_contracts import OneTimeSettlement
from app.integrations.lbx.customer import PrivateDto
from app.integrations.lbx.dto import ExactNumber
from app.integrations.lbx.financial import Agreement, Id, Subscription


class PaymentStatus(IntEnum):
    POSTED = 0
    RETURNED_043 = 7


class PrepaymentStatus(IntEnum):
    PENDING = 0
    POSTED = 1


class MovementKind(IntEnum):
    PAYMENT = 0
    CHARGE = 1


class WidgetPayment(PrivateDto):
    agreement_id: Id
    payment_id: Id
    status: int
    amount: ExactNumber
    currency_symbol: str
    pay_date: str
    cancel_date: str | None


class Prepayment(PrivateDto):
    agreement_id: Id
    pre_payment_id: Id
    status: int
    amount: ExactNumber
    payment_id: Id | None


class Charge(PrivateDto):
    agreement_id: Id
    charge_id: Id
    subscription_id: Id
    subscription_instance_id: Id
    tariff_id: Id
    tariff_service_id: Id
    service_id: Id
    currency_id: Id
    periodic_service: int
    is_connection_charge: int
    amount: ExactNumber


class Movement(PrivateDto):
    agreement_id: Id
    type: int
    record_id: Id
    amount: ExactNumber


class PaymentMethod(PrivateDto):
    payment_method_id: Id


class AssignedService(PrivateDto):
    agreement_id: Id
    subscription_id: Id
    subscription_instance_id: Id
    service_id: Id
    tariff_service_id: Id
    periodic_service: int
    price: ExactNumber
    multiplicator: ExactNumber
    time_from: str


class AssignmentReceipt(PrivateDto):
    service_id: Id


class AssignmentCreated(PrivateDto):
    code: Literal[200, 201]
    response: AssignmentReceipt


class SubscriptionInstance(PrivateDto):
    subscription_instance_id: Id
    state: int


class NewAssignment(PrivateDto):
    tariff_id: Id
    tariff_service_id: Id
    multiplicator: Literal[1] = 1
    service_start_date: date


def _provider_time(value: str) -> datetime | None:
    try:
        observed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return observed if observed.tzinfo is None else None


def provider_payment_day(value: str) -> date | None:
    observed = _provider_time(value)
    return observed.date() if observed else None


@dataclass(frozen=True)
class OneTimeLedger:
    payments: list[WidgetPayment]
    prepayments: list[Prepayment]
    charges: list[Charge]
    movements: list[Movement]
    payment_methods: list[PaymentMethod]

    def awaiting_widget(self, agreement: Agreement, amount: Decimal) -> bool:
        return (
            agreement.balance == 0
            and agreement.credit == 0
            and not self.payment_methods
            and not self.payments
            and not self.charges
            and not self.movements
            and all(
                row.agreement_id == agreement.agreement_id
                and row.status == PrepaymentStatus.PENDING
                and row.payment_id is None
                and row.amount == amount
                for row in self.prepayments
            )
        )

    def payment(self, agreement: Agreement, amount: Decimal, earliest: date, latest: date) -> WidgetPayment | None:
        if agreement.credit != 0 or self.payment_methods or len(self.payments) != 1:
            return None
        payment = self.payments[0]
        accepted_day = provider_payment_day(payment.pay_date)
        matching = [
            row
            for row in self.prepayments
            if row.payment_id == payment.payment_id and row.status == PrepaymentStatus.POSTED and row.amount == amount
        ]
        if (
            payment.amount != amount
            or payment.currency_symbol.casefold() not in {"rub", "руб", "₽"}
            or accepted_day is None
            or not earliest <= accepted_day <= latest
            or len(matching) != 1
            or any(
                row.agreement_id != agreement.agreement_id
                for rows in (self.payments, self.prepayments, self.charges, self.movements)
                for row in rows
            )
        ):
            return None
        return payment

    def funded(self, agreement: Agreement, amount: Decimal, earliest: date, latest: date) -> bool:
        payment = self.payment(agreement, amount, earliest, latest)
        return (
            payment is not None
            and payment.status == PaymentStatus.POSTED
            and payment.cancel_date is None
            and agreement.balance == amount
            and not self.charges
            and [(row.type, row.record_id, row.amount) for row in self.movements]
            == [(MovementKind.PAYMENT, payment.payment_id, amount)]
        )

    def settlement(
        self,
        agreement: Agreement,
        subscription: Subscription,
        amount: Decimal,
        earliest: date,
        latest: date,
        currency_id: int,
    ) -> OneTimeSettlement | None:
        payment = self.payment(agreement, amount, earliest, latest)
        services = subscription.services or []
        if payment is None or len(self.charges) != 1 or len(services) != 1:
            return None
        service = services[0]
        paid_at = _provider_time(payment.pay_date)
        if paid_at is None:
            return None
        charge = self.charges[0]
        if (
            (charge.subscription_id, charge.subscription_instance_id, charge.tariff_id)
            != (subscription.subscription_id, subscription.subscription_instance_id, subscription.tariff_id)
            or (charge.tariff_service_id, charge.service_id) != (service.tariff_service_id, service.service_id)
            or (charge.currency_id, charge.periodic_service, charge.is_connection_charge, charge.amount)
            != (currency_id, 0, 0, amount)
        ):
            return None
        debit = (MovementKind.CHARGE, charge.charge_id, amount)
        entries = sorted((row.type, row.record_id, row.amount) for row in self.movements)
        if payment.status == PaymentStatus.POSTED and payment.cancel_date is None and agreement.balance == 0:
            if entries == [(MovementKind.PAYMENT, payment.payment_id, amount), debit]:
                return OneTimeSettlement(
                    payment.payment_id, charge.charge_id, charge.service_id, paid_at.date().isoformat(), False
                )
        if payment.status == PaymentStatus.RETURNED_043 and payment.cancel_date and agreement.balance == -amount:
            canceled = _provider_time(payment.cancel_date)
            if canceled is not None and paid_at <= canceled and canceled.date() <= latest and entries == [debit]:
                return OneTimeSettlement(
                    payment.payment_id, charge.charge_id, charge.service_id, paid_at.date().isoformat(), True
                )
        return None
