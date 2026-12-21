"""Bounded enrollment and subject reads for recovery and customer inventory."""

from uuid import UUID

from sqlalchemy import Text, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.core.settings import Settings
from app.models.enums import RESOLVED_PURCHASE_STATES
from app.models import (
    BillingPurchaseScopeHold,
    BillingWorkItem,
    BillingWorkKind,
    BillingWorkState,
    ExternalBillingCustomer,
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    ManualReviewCase,
    PurchaseIntent,
    PurchaseIntentState,
    User,
)


def operation_subject(db: Session, identity: UUID) -> tuple[ExternalCreateOperation, ExternalBillingCustomer] | None:
    return db.execute(
        select(ExternalCreateOperation, ExternalBillingCustomer)
        .join(ExternalBillingCustomer, ExternalBillingCustomer.customer_id == ExternalCreateOperation.customer_id)
        .where(ExternalCreateOperation.create_operation_id == identity)
    ).first()


def missing_operations(db: Session, configuration: Settings, *, account: str) -> list[ExternalCreateOperation]:
    op = ExternalCreateOperation
    customer = ExternalBillingCustomer
    recovery = exists().where(
        BillingWorkItem.work_kind == "external_create_recovery",
        BillingWorkItem.coalescing_key == func.cast(op.create_operation_id, Text),
        BillingWorkItem.work_state.in_(("pending", "running", "invalid", "paused")),
        # Legacy recovery was due only at escalation. Repair its schedule once.
        BillingWorkItem.priority > 0,
    )
    deadline = exists().where(
        BillingWorkItem.work_kind == "external_create_deadline",
        BillingWorkItem.coalescing_key == account + ":" + func.cast(op.create_operation_id, Text),
    )
    return list(
        db.scalars(
            select(op)
            .join(customer, customer.customer_id == op.customer_id)
            .join(User, User.id == customer.user_id)
            .where(
                customer.external_billing_account_id == account,
                User.tenant_id == configuration.instance_tenant_id,
                User.region == configuration.instance_region,
                op.operation_state.in_((State.POSSIBLE_SEND, State.UNKNOWN, State.MANUAL_REVIEW)),
                or_(op.operation_kind == Kind.CUSTOMER, op.bound_external_object_id.is_(None)),
                op.unknown_since.is_not(None),
                op.unknown_recovery_deadline_at.is_not(None),
                ~exists().where(
                    PurchaseIntent.purchase_intent_id == op.purchase_intent_id,
                    PurchaseIntent.state.in_(RESOLVED_PURCHASE_STATES),
                ),
                or_(~recovery, ~deadline),
            )
            .order_by(op.create_operation_id)
            .limit(configuration.billing_worker_scan_batch_size)
        )
    )


def missing_inventory(db: Session, configuration: Settings, *, account: str) -> list[ExternalBillingCustomer]:
    customer = ExternalBillingCustomer
    enrolled = exists().where(
        BillingWorkItem.work_kind == "customer_inventory",
        BillingWorkItem.coalescing_key == account + ":" + func.cast(customer.customer_id, Text),
        BillingWorkItem.work_state.in_(("pending", "running", "invalid")),
    )
    return list(
        db.scalars(
            select(customer)
            .join(User, User.id == customer.user_id)
            .where(
                customer.external_billing_account_id == account,
                customer.provider_customer_id.is_not(None),
                User.tenant_id == configuration.instance_tenant_id,
                User.region == configuration.instance_region,
                ~enrolled,
            )
            .order_by(customer.customer_id)
            .limit(configuration.billing_worker_scan_batch_size)
        )
    )


def completed_one_time_deadline_work(
    db: Session, configuration: Settings, *, account: str, deadline_reason: str
) -> list[BillingWorkItem]:
    job = BillingWorkItem
    operation = ExternalCreateOperation
    purchase = PurchaseIntent
    review = ManualReviewCase
    purchase_operations = (
        select(func.cast(operation.create_operation_id, Text))
        .where(operation.purchase_intent_id == purchase.purchase_intent_id)
        .correlate(purchase)
    )
    deadline_only = (
        select(func.count())
        .where(
            review.scope_kind == "create_operation",
            review.scope_reference.in_(purchase_operations),
            review.case_state == "open",
        )
        .having(
            func.count() == 1,
            func.count().filter(review.scope_reference == job.scope_reference, review.reason_code == deadline_reason)
            == 1,
        )
        .correlate(purchase, job)
        .exists()
    )
    recovery = aliased(BillingWorkItem)
    original_known = (
        select(recovery.work_item_id)
        .where(
            recovery.work_kind == BillingWorkKind.EXTERNAL_CREATE_RECOVERY,
            recovery.coalescing_key == job.scope_reference,
            recovery.payload_document["candidate_id"].as_string().is_not(None),
        )
        .correlate(job)
        .exists()
    )
    return list(
        db.scalars(
            select(job)
            .join(operation, operation.create_operation_id == job.work_item_id)
            .join(purchase, purchase.purchase_intent_id == operation.purchase_intent_id)
            .join(BillingPurchaseScopeHold, BillingPurchaseScopeHold.purchase_intent_id == purchase.purchase_intent_id)
            .join(User, User.id == purchase.user_id)
            .where(
                job.work_kind == BillingWorkKind.ONE_TIME_PURCHASE,
                job.work_state == BillingWorkState.COMPLETED,
                purchase.external_billing_account_id == account,
                purchase.state == PurchaseIntentState.MANUAL_REVIEW,
                operation.operation_state == State.MANUAL_REVIEW,
                operation.bound_external_object_id.is_(None),
                User.tenant_id == configuration.instance_tenant_id,
                User.region == configuration.instance_region,
                deadline_only,
                original_known,
            )
            .order_by(job.work_item_id)
            .limit(configuration.billing_worker_scan_batch_size)
            .with_for_update(of=job, skip_locked=True)
        )
    )


def customer(db: Session, identity: UUID) -> ExternalBillingCustomer | None:
    return db.get(ExternalBillingCustomer, identity)


def customer_purchases(db: Session, identity: UUID) -> list[PurchaseIntent]:
    return list(
        db.scalars(
            select(PurchaseIntent)
            .join(
                BillingPurchaseScopeHold,
                BillingPurchaseScopeHold.purchase_intent_id == PurchaseIntent.purchase_intent_id,
            )
            .where(PurchaseIntent.customer_id == identity)
            .order_by(PurchaseIntent.purchase_intent_id)
            .limit(100)
        )
    )
