"""One final local payment Widget decision, after all source I/O."""

from app.core.settings import Settings
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.customers import require_widget_session
from app.domains.catalog.publication import SessionFactory
from app.domains.identity.services.auth import as_utc
from app.domains.purchases import financial
from app.domains.purchases.contracts import ONE_TIME_PAYMENT_REVIEW, CheckoutPayment, Purchase, PurchaseRefused
from app.domains.purchases.preparation import one_time_deadline_review
from app.domains.billing.reconciliation_contracts import ReconciliationResult, SubscriptionLifecycleReason
from app.infrastructure.queries.billing_reconciliation import database_now, open_reviews
from app.domains.purchases.service import _locked, _snapshot, _verify_original_consent
from app.domains.purchases.widget_activation import WidgetActivationOpening
from app.infrastructure.queries import purchases
from app.models import (
    BillingWorkItem,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    ExternalSubscriptionLifecycleStatus as Lifecycle,
    PurchaseIntentState,
    ExternalSubscriptionCommercialAccessStatus as Commercial,
)


def review_one_time_widget_payments(
    factory: SessionFactory, purchase: Purchase, payments: tuple[CheckoutPayment, ...]
) -> None:
    with factory() as db:
        row = _locked(db, purchase)
        _verify_original_consent(db, row, purchase.accepted)
        operations = purchases.operations(db, purchase.id, lock=True)
        agreement = next(op for op in operations if op.operation_kind == Kind.AGREEMENT)
        subscription = next(op for op in operations if op.operation_kind == Kind.SUBSCRIPTION)
        expected_agreement = next(op for op in purchase.operations if op.kind == Kind.AGREEMENT)
        job = db.get(BillingWorkItem, subscription.create_operation_id)
        if (
            agreement.operation_state != State.BOUND
            or agreement.bound_external_object_id != expected_agreement.bound_id
            or subscription.bound_external_object_id is not None
            or job is None
            or "assignment" in job.payload_document
            or (
                row.state == PurchaseIntentState.MANUAL_REVIEW
                and one_time_deadline_review(
                    db, subscription.create_operation_id, tuple(op.create_operation_id for op in operations)
                )
                is None
            )
        ):
            return
        financial._review(db, row, subscription, ONE_TIME_PAYMENT_REVIEW, payments=payments)
        db.commit()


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
) -> WidgetActivationOpening | None:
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
        if prepare_activation and SubscriptionLifecycleReason.WAITING in result.proof.reasons:
            return WidgetActivationOpening(
                user_id=row.user_id,
                purchase_id=row.purchase_intent_id,
                customer_id=row.customer_id,
                account_id=row.external_billing_account_id,
                subscription_id=subscription.subscription_id,
                prepared_at=as_utc(database_now(db)),
            )
        return None
