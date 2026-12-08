"""Atomically release a closed checkout after matching the retained financial evidence."""

from datetime import timedelta
from uuid import uuid4

from pydantic import ValidationError

from app.domains.billing.operator_contracts import ClosedCheckoutProof, ReviewResolution
from app.domains.billing.operator_review import authorize_resolution, audit_resolution
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import service
from app.domains.purchases.contracts import (
    CheckoutPayment,
    ONE_TIME_PAYMENT_REVIEW,
    ONE_TIME_WORK_SCHEMA,
    PurchaseRefused,
)
from app.infrastructure.queries import purchases
from app.models import (
    BillingWorkKind,
    BillingWorkState,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    PurchaseIntentState,
)


def release_closed_checkout(factory: SessionFactory, resolution: ReviewResolution, proof: ClosedCheckoutProof) -> None:
    from app.infrastructure.queries.billing_work import item as lock_work_item

    purchase, request = resolution.purchase, resolution.request
    with factory() as db:
        row = service._locked(db, purchase)
        operations = purchases.operations(db, purchase.id, lock=True)
        subscription = purchases.linked_subscription(db, purchase.id)
        if (
            request.resolution != "release-closed-agreement"
            or subscription is not None
            or not resolution.started_at <= proof.read_finished_at < resolution.expires_at - timedelta(seconds=30)
            or not any(
                op.operation_kind == Kind.AGREEMENT and op.bound_external_object_id == proof.agreement_id
                for op in operations
            )
        ):
            raise PurchaseRefused("billing_review_proof_incomplete", 409)
        case = authorize_resolution(db, resolution, row, operations, subscription, restoring=False)
        target = next(op for op in operations if op.create_operation_id == request.operation_id)
        recorded = case.evidence_document.get("payments", [])
        if (
            "payment_ids" in case.evidence_document  # Older ID-only evidence cannot establish the amount.
            or not isinstance(recorded, list)
            or (case.reason_code == ONE_TIME_PAYMENT_REVIEW and not recorded)
            or (proof.subscription_id is not None) != (resolution.saved_request is not None)
        ):
            raise PurchaseRefused("billing_review_proof_incomplete", 409)
        funding = (target.recovery_hint_document or {}).get("funding")
        if funding is not None:
            recorded = [*recorded, funding]
        if proof.subscription_id is not None:
            # Before funding snapshots were retained, CREATE still required the exact accepted price.
            if not any(
                payment.amount == purchase.accepted.offer.one_time_amount
                and payment.currency == purchase.accepted.offer.money.currency
                for payment in proof.returned_payments
            ):
                raise PurchaseRefused("billing_review_proof_incomplete", 409)
        try:
            matched = all(CheckoutPayment.model_validate(entry) in proof.returned_payments for entry in recorded)
        except ValidationError:
            matched = False
        if not matched:
            raise PurchaseRefused("billing_review_proof_incomplete", 409)
        job = lock_work_item(db, target.create_operation_id)
        if (
            job is None
            or job.work_kind != BillingWorkKind.ONE_TIME_PURCHASE
            or job.payload_schema_version != ONE_TIME_WORK_SCHEMA
            or "assignment" in job.payload_document
        ):
            raise PurchaseRefused("purchase_history_unproven", 409)
        job.work_state = BillingWorkState.COMPLETED
        job.last_error_classification = None
        job.lease_owner = None
        job.lease_expires_at = None
        if proof.subscription_id is None:
            target.operation_state = State.PROVEN_NOT_SENT
        else:
            target.operation_state = State.BOUND
            target.bound_external_object_id = proof.subscription_id
        target.send_fence = uuid4()
        target.resolved_at = case.resolved_at
        row.state = PurchaseIntentState.RESOLVED_NO_EXTERNAL_EFFECT
        row.resolved_at = row.state_updated_at = case.resolved_at
        db.delete(purchases.hold(db, row.user_id, row.product_id))
        audit_resolution(
            db,
            case,
            operations,
            None,
            observation_id=None,
            proof={
                "schema": "closed-one-time-checkout:v2",
                "agreement_id": proof.agreement_id,
                "closed_on": proof.closed_on.isoformat(),
                "subscription_id": proof.subscription_id,
                "returned_payments": [payment.model_dump(mode="json") for payment in proof.returned_payments],
                "read_finished_at": proof.read_finished_at.isoformat(),
            },
        )
        db.commit()
