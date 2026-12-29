"""Durable first-activation hints for the LBX 043 create_subscription contract."""

import logging
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.settings import Settings
from app.domains.billing.customer_scope import connection_account
from app.domains.billing.customers import lock_customer, lock_user
from app.domains.billing.first_activation import hint_reconciliation
from app.domains.billing.first_activation_contracts import ActivationDecision, ActivationPair
from app.domains.catalog.publication import SessionFactory
from app.domains.identity.services.auth import as_utc
from app.domains.purchases.widget_activation import awaiting_first_activation
from app.infrastructure.queries import billing_activation_receipts, billing_customers, billing_reconciliation, purchases
from app.models import (
    ExternalBillingCustomerBindingState as Binding,
    ExternalBillingWebhookDelivery,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    ExternalSubscription,
    PurchaseIntentState,
    WebhookDeliveryState,
)

RECEIPT_SCHEMA = "lbx-first-activation-receipt:v1"
logger = logging.getLogger("payment_portal.billing")


class _ReceiptCorrelation(ActivationPair):
    local_subscription_id: UUID | None

    @classmethod
    def retained_subscription_id(cls, receipt: ExternalBillingWebhookDelivery) -> UUID | None:
        if receipt.correlation_schema_version != RECEIPT_SCHEMA:
            return None
        try:
            return cls.model_validate(receipt.correlation_document).local_subscription_id
        except ValidationError:
            # A damaged correlation cannot supply a log value. The receipt still deduplicates.
            return None


def _eligible_subscription(
    db: Session, configuration: Settings, account_id: str, pair: ActivationPair
) -> ExternalSubscription | None:
    agreement_id, subscription_id = str(pair.agreement_id), str(pair.subscription_id)
    candidate = billing_activation_receipts.subscription_for_pair(
        db, account_id=account_id, agreement_id=agreement_id, subscription_id=subscription_id
    )
    if candidate is None or candidate.purchase_intent_id is None:
        return None
    user = lock_user(db, candidate.user_id)
    if (user.tenant_id, user.region) != (configuration.instance_tenant_id, configuration.instance_region):
        return None
    customer = lock_customer(db, candidate.customer_id)
    customer_op = billing_customers.customer_operation(db, customer.customer_id)
    if (
        customer.binding_state != Binding.BOUND
        or customer.provider_origin != configuration.lbx_provider_origin
        or not customer.provider_customer_id
        or customer_op is None
        or customer_op.operation_state != State.BOUND
        or customer_op.bound_external_object_id != customer.provider_customer_id
        or customer_op.request_correlation_key != customer.billing_customer_key
        or billing_customers.open_customer_reviews(db, customer_op.create_operation_id)
    ):
        return None
    purchase = purchases.owned(db, user.id, candidate.purchase_intent_id, lock=True)
    if purchase is None or purchase.state != PurchaseIntentState.LINKED:
        return None
    hold = purchases.hold(db, user.id, purchase.product_id)
    if hold is None or hold.purchase_intent_id != purchase.purchase_intent_id:
        return None
    operations = purchases.operations(db, purchase.purchase_intent_id, lock=True)
    if any(billing_customers.open_customer_reviews(db, operation.create_operation_id) for operation in operations):
        return None
    bindings = {
        operation.operation_kind: operation.bound_external_object_id
        for operation in operations
        if operation.operation_state == State.BOUND
    }
    if (bindings.get(Kind.AGREEMENT), bindings.get(Kind.SUBSCRIPTION)) != (agreement_id, subscription_id):
        return None
    # The authoritative worker takes the scope lock before the subscription lock.
    scope = billing_reconciliation.scope(db, user.id, purchase.product_id)
    if scope is None or scope.primary_subscription_id is not None:
        return None
    sub = billing_reconciliation.subscription(db, candidate.subscription_id, lock=True)
    if (
        sub is None
        or (sub.purchase_intent_id, sub.customer_id, sub.user_id, sub.external_billing_account_id)
        != (purchase.purchase_intent_id, customer.customer_id, user.id, account_id)
        or (sub.external_agreement_id, sub.external_subscription_id) != (agreement_id, subscription_id)
        or billing_reconciliation.open_reviews(db, sub.subscription_id)
        or not awaiting_first_activation(db, purchase, sub, existing_window=True)
    ):
        return None
    return sub


def receive(
    factory: SessionFactory,
    configuration: Settings,
    pair: ActivationPair,
    payload_hash: str,
    request_id: str,
    *,
    source_event: str,
) -> None:
    with factory() as db:
        billing_customers.bound_transaction(db)
        account_id = connection_account(db, configuration)
        previous = billing_activation_receipts.receipt(
            db, account_id=account_id, payload_hash=payload_hash, schema=RECEIPT_SCHEMA
        )
        if previous is not None:
            delivery_id = previous.delivery_id
            decision = ActivationDecision.DUPLICATE
            local_subscription_id = _ReceiptCorrelation.retained_subscription_id(previous)
        else:
            delivery_id = uuid4()
            received = as_utc(billing_reconciliation.database_now(db))
            sub = _eligible_subscription(db, configuration, account_id, pair)
            decision = (
                hint_reconciliation(db, sub, receipt_id=delivery_id, received_at=received)
                if sub is not None
                else ActivationDecision.IGNORED
            )
            local_subscription_id = sub.subscription_id if sub is not None else None
            correlation = _ReceiptCorrelation(
                agreement_id=pair.agreement_id,
                subscription_id=pair.subscription_id,
                local_subscription_id=local_subscription_id,
            )
            db.add(
                ExternalBillingWebhookDelivery(
                    delivery_id=delivery_id,
                    external_billing_account_id=account_id,
                    payload_hash=payload_hash,
                    correlation_schema_version=RECEIPT_SCHEMA,
                    correlation_document=correlation.model_dump(mode="json"),
                    evidence_schema_version=RECEIPT_SCHEMA,
                    evidence_document={"event": source_event, "decision": decision},
                    processing_state=WebhookDeliveryState.IGNORED
                    if decision == ActivationDecision.IGNORED
                    else WebhookDeliveryState.PROCESSED,
                    received_at=received,
                    processed_at=as_utc(billing_reconciliation.database_now(db)),
                )
            )
        db.commit()
    logger.info(
        "lbx_activation_webhook",
        extra={
            "structured": {
                "request_id": request_id,
                "delivery_id": str(delivery_id),
                "subscription_id": str(local_subscription_id) if local_subscription_id is not None else None,
                "decision": decision,
            }
        },
    )
