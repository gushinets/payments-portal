"""Fenced reservation and pre-dispatch cancellation of one-time service assignments."""

from datetime import date

from app.domains.billing import work
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.customer_reviews import customer_admission_reviews
from app.domains.billing.customers import lock_customer
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import service
from app.domains.purchases.contracts import (
    RECOVERY_WINDOW,
    CheckoutPayment,
    FinancialOperation,
    FinancialRequestDocument,
    OneTimeFundingMismatch,
    Purchase,
    PurchaseRefused,
)
from app.domains.purchases.preparation import (
    one_time_deadline_review,
    one_time_discovery_expired,
    remember_subscription_candidate,
    saved_financial_request,
    saved_one_time_funding,
)
from app.infrastructure.queries import billing_work as work_queries, purchases as purchase_queries
from app.infrastructure.queries.billing_customers import customer_operation
from app.infrastructure.queries.billing_reconciliation import database_now
from app.models import (
    BillingWorkState,
    ExternalBillingCustomerBindingState as Binding,
    ExternalCreateOperationState as State,
    PurchaseIntentState as IntentState,
)


def claim_assignment(
    factory: SessionFactory,
    claim: WorkClaim,
    purchase: Purchase,
    expected: FinancialOperation,
    customer: CustomerOpen,
    subscription_id: int,
    instance: int,
    today: date,
    funding: CheckoutPayment,
    request: FinancialRequestDocument,
) -> bool:
    with factory() as db:
        row = service._locked(db, purchase)
        service._verify_original_consent(db, row, purchase.accepted)
        operations = purchase_queries.operations(db, purchase.id, lock=True)
        operation = next(op for op in operations if op.create_operation_id == expected.id)
        owner = lock_customer(db, row.customer_id)
        owner_op = customer_operation(db, owner.customer_id)
        if (
            owner.binding_state != Binding.BOUND
            or owner.provider_customer_id != customer.provider_id
            or owner_op is None
            or owner_op.create_operation_id != customer.operation_id
            or owner_op.send_fence != customer.fence
            or owner_op.operation_state != State.BOUND
        ):
            raise PurchaseRefused("billing_identity_unproven", 409)
        customer_admission_reviews(db, owner, owner_op)
        job = work.verify_claim(db, claim)
        if (
            "assignment" in job.payload_document
            or operation.send_fence != expected.fence
            or operation.bound_external_object_id is not None
        ):
            return False
        assignment = {"instance_id": instance, "started_on": today.isoformat()}
        if row.state == IntentState.MANUAL_REVIEW and operation.operation_state == State.MANUAL_REVIEW:
            case = one_time_deadline_review(
                db, operation.create_operation_id, tuple(op.create_operation_id for op in operations)
            )
            if case is None:
                return False
            assignment["deadline_review_case_id"] = str(case)
            job.active_recovery_deadline_at = database_now(db) + RECOVERY_WINDOW
        elif row.state == IntentState.MANUAL_REVIEW or operation.operation_state not in {
            State.POSSIBLE_SEND,
            State.UNKNOWN,
        }:
            return False
        if saved_financial_request(operation, purchase) != request:
            raise PurchaseRefused("purchase_history_unproven", 409)
        if funding != saved_one_time_funding(operation):
            raise OneTimeFundingMismatch()
        # After the general discovery deadline the worker can only continue
        # recovery of this already identified original subscription.
        if one_time_discovery_expired(db, operation):
            raise PurchaseRefused("one_time_discovery_expired", 409)
        remember_subscription_candidate(db, operation.create_operation_id, subscription_id)
        job.payload_document = {"assignment": assignment, "assignment_owner": claim.owner}
        db.commit()
        return True


def record_assignment_not_sent(
    factory: SessionFactory, claim: WorkClaim, *, cancelled_before_dispatch: bool = False
) -> None:
    with factory() as db:
        job = work_queries.item(db, claim.id)
        if job is None:
            return
        owns_lease = job.work_state == BillingWorkState.RUNNING and job.lease_owner == claim.owner
        if job.payload_document.get("assignment_owner") == claim.owner:
            # Proof of no dispatch belongs to this reservation even after lease turnover.
            job.payload_document = {}
            job.active_recovery_deadline_at = None
        if cancelled_before_dispatch and owns_lease:
            # Fence a reservation still running in the shielded DB thread.
            work.finish(db, job, claim, due=database_now(db))
        db.commit()
