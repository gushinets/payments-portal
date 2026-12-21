from dataclasses import asdict, dataclass, replace
from datetime import date
from decimal import Decimal

import pytest

from app.domains.billing.contracts import BillingRefused
from app.domains.billing.one_time_settlement import _decode_settlement
from app.integrations.lbx.financial import Agreement, Subscription, SubscriptionService
from app.integrations.lbx.one_time import Charge, Movement, OneTimeLedger, Prepayment, WidgetPayment

DAY = date(2026, 12, 4)
AMOUNT = Decimal(10)


@dataclass(frozen=True)
class SettlementSample:
    agreement: Agreement
    subscription: Subscription
    ledger: OneTimeLedger


def sample(*, agreement_id: int = 163, subscription_id: int = 151, component: int = 1) -> SettlementSample:
    payment = WidgetPayment(
        agreement_id=agreement_id,
        payment_id=106,
        status=0,
        amount=AMOUNT,
        currency_symbol="руб",
        pay_date="2026-12-04 10:30:00",
        cancel_date=None,
    )
    charge = Charge(
        agreement_id=agreement_id,
        charge_id=326,
        subscription_id=subscription_id,
        subscription_instance_id=251,
        tariff_id=38,
        tariff_service_id=component,
        service_id=147,
        currency_id=1,
        periodic_service=0,
        is_connection_charge=0,
        amount=AMOUNT,
    )
    ledger = OneTimeLedger(
        [payment],
        [
            Prepayment(
                agreement_id=agreement_id, pre_payment_id=111, status=1, amount=AMOUNT, payment_id=payment.payment_id
            )
        ],
        [charge],
        [
            Movement(agreement_id=agreement_id, type=0, record_id=106, amount=AMOUNT),
            Movement(agreement_id=agreement_id, type=1, record_id=326, amount=AMOUNT),
        ],
        [],
    )
    return SettlementSample(
        Agreement(agreement_id=agreement_id, user_id=13, balance=Decimal(0), credit=Decimal(0)),
        Subscription(
            agreement_id=agreement_id,
            tariff_id=38,
            subscription_id=subscription_id,
            subscription_instance_id=251,
            services=[SubscriptionService(tariff_service_id=component, service_id=147)],
        ),
        ledger,
    )


def test_exact_widget_credit_and_charge_are_separate_proofs() -> None:
    record = sample()
    uncharged = replace(record.ledger, charges=[], movements=record.ledger.movements[:1])
    funded = record.agreement.model_copy(update={"balance": AMOUNT})
    assert uncharged.funded(funded, AMOUNT, DAY, DAY)
    assert uncharged.settlement(funded, record.subscription, AMOUNT, DAY, DAY, 1) is None
    assert record.ledger.settlement(record.agreement, record.subscription, AMOUNT, DAY, DAY, 1).payment_id == 106
    assert not record.ledger.funded(funded, AMOUNT, DAY, DAY)


@pytest.mark.parametrize(
    ("part", "change"),
    [
        ("payments", {"agreement_id": 23}),
        ("payments", {"amount": Decimal(11)}),
        ("payments", {"currency_symbol": "USD"}),
        ("prepayments", {"payment_id": 107}),
        ("charges", {"periodic_service": 1}),
        ("charges", {"currency_id": 2}),
        ("charges", {"service_id": 148}),
        ("charges", {"subscription_instance_id": 252}),
        ("movements", {"amount": Decimal(11)}),
    ],
)
def test_unknown_or_conflicting_ledger_cannot_grant(part: str, change: dict) -> None:
    record = sample()
    rows = getattr(record.ledger, part)
    changed = replace(record.ledger, **{part: [rows[0].model_copy(update=change), *rows[1:]]})
    assert changed.settlement(record.agreement, record.subscription, AMOUNT, DAY, DAY, 1) is None


def test_full_return_requires_cancelled_payment_missing_credit_and_original_debit() -> None:
    record = sample()
    payment = record.ledger.payments[0].model_copy(update={"status": 7, "cancel_date": "2026-12-04 11:00:00"})
    returned = record.agreement.model_copy(update={"balance": -AMOUNT})
    ledger = replace(record.ledger, payments=[payment], movements=record.ledger.movements[1:])
    result = ledger.settlement(returned, record.subscription, AMOUNT, DAY, DAY, 1)
    assert result is not None and result.reversed and result.charge_id == 326
    assert ledger.settlement(record.agreement, record.subscription, AMOUNT, DAY, DAY, 1) is None
    assert replace(ledger, movements=[]).settlement(returned, record.subscription, AMOUNT, DAY, DAY, 1) is None


@pytest.mark.parametrize(
    "changes", [{"payment_id": "106"}, {"charge_id": True}, {"paid_on": "2026-02-31"}, {"reversed": "false"}]
)
def test_retained_settlement_rejects_invalid_evidence(changes: dict[str, object]) -> None:
    record = sample()
    settlement = record.ledger.settlement(record.agreement, record.subscription, AMOUNT, DAY, DAY, 1)
    assert settlement is not None
    document = asdict(settlement)
    assert _decode_settlement(document) == settlement
    with pytest.raises(BillingRefused, match="one_time_settlement_history_unproven"):
        _decode_settlement(document | changes)


@pytest.mark.parametrize(
    ("part", "change"),
    [
        ("payments", {"status": 0}),
        ("payments", {"cancel_date": None}),
        ("payments", {"cancel_date": "2026-12-04 09:00:00"}),
        ("payments", {"currency_symbol": "USD"}),
        ("payments", {"agreement_id": 999}),
        ("prepayments", {"status": 0}),
        ("prepayments", {"payment_id": 999}),
        ("prepayments", {"agreement_id": 999}),
    ],
)
def test_release_requires_a_completed_return_for_the_original_payment(part: str, change: dict) -> None:
    record = sample()
    payment = record.ledger.payments[0].model_copy(update={"status": 7, "cancel_date": "2026-12-04 11:30:00"})
    ledger = replace(record.ledger, payments=[payment], charges=[], movements=[])
    assert ledger.returned_payments(record.agreement, DAY, DAY) == (payment.evidence(),)
    rows = getattr(ledger, part)
    changed = replace(ledger, **{part: [rows[0].model_copy(update=change)]})
    assert changed.returned_payments(record.agreement, DAY, DAY) is None
