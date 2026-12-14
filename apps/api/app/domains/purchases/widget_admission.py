"""One final local payment Widget decision, after all source I/O."""

from dataclasses import dataclass

from app.core.settings import Settings
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.customers import require_widget_session
from app.domains.catalog.publication import SessionFactory
from app.domains.identity.services.auth import as_utc
from app.domains.purchases.contracts import Purchase, PurchaseRefused
from app.domains.billing.reconciliation_contracts import ReconciliationResult, SubscriptionLifecycleReason
from app.infrastructure.queries.billing_reconciliation import database_now, open_reviews
from app.domains.purchases.service import _locked, _snapshot, _verify_original_consent
from app.domains.purchases.widget_activation import WidgetActivationOpening, awaiting_first_activation
from app.infrastructure.queries import purchases
from app.models import (
    ExternalSubscriptionLifecycleStatus as Lifecycle,
    PurchaseIntentState,
    ExternalSubscriptionCommercialAccessStatus as Commercial,
)


@dataclass(frozen=True)
class PaymentPurchaseAdmission:
    first_activation_pending: bool = False
    activation_opening: WidgetActivationOpening | None = None


def recheck_one_time_widget(
    factory: SessionFactory, configuration: Settings, token: str, expected: Purchase, customer: CustomerOpen
) -> None:
    with factory() as db:
        user = require_widget_session(db, configuration, token, customer)
        if user.id != expected.user_id or customer.customer_id != expected.customer_id:
            raise PurchaseRefused("purchase_not_found", 404)
        row = _locked(db, expected)
        _verify_original_consent(db, row, expected.accepted)
        current = _snapshot(db, row)
        if (
            not current.one_time_payment_ready
            or current.accepted != expected.accepted
            or tuple(op.admission_snapshot() for op in current.operations)
            != tuple(op.admission_snapshot() for op in expected.operations)
        ):
            raise PurchaseRefused("purchase_not_prepared", 409)


def recheck_payment_purchase(
    factory: SessionFactory,
    configuration: Settings,
    token: str,
    result: ReconciliationResult,
    customer: CustomerOpen,
    *,
    prepare_activation: bool,
) -> PaymentPurchaseAdmission:
    """Hold user, customer and purchase locks until their combined check ends."""
    expected = result.subject.purchase
    with factory() as db:
        user = require_widget_session(db, configuration, token, customer)
        if user.id != expected.user_id:
            raise PurchaseRefused("purchase_not_found", 404)
        if customer.customer_id != expected.customer_id:
            raise PurchaseRefused("billing_identity_unproven", 409)
        row = _locked(db, expected)
        _verify_original_consent(db, row, expected.accepted)
        current = _snapshot(db, row)
        subscription = purchases.linked_subscription(db, row.purchase_intent_id)
        if (
            subscription is None
            or subscription.subscription_id != result.subject.subscription_id
            or subscription.commercial_access_status != Commercial.ELIGIBLE
            or open_reviews(db, subscription.subscription_id)
            or subscription.lifecycle_status == Lifecycle.ENDED
            or current.state != PurchaseIntentState.LINKED
            or current.accepted != expected.accepted
            or tuple(op.admission_snapshot() for op in current.operations)
            != tuple(op.admission_snapshot() for op in expected.operations)
        ):
            raise PurchaseRefused("purchase_not_prepared", 409)
        waiting = SubscriptionLifecycleReason.WAITING in result.proof.reasons
        first_activation_pending = (
            waiting
            and current.accepted.technical_terms is not None
            and row.customer_id == customer.customer_id
            and awaiting_first_activation(db, row, subscription)
        )
        opening = None
        if prepare_activation and waiting:
            opening = WidgetActivationOpening(
                user_id=row.user_id,
                purchase_id=row.purchase_intent_id,
                customer_id=row.customer_id,
                account_id=row.external_billing_account_id,
                subscription_id=subscription.subscription_id,
                prepared_at=as_utc(database_now(db)),
            )
        return PaymentPurchaseAdmission(first_activation_pending, opening)
