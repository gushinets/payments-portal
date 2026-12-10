"""Fenced subscription replay claims and financial CREATE receipts."""

from __future__ import annotations

from time import monotonic
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy.orm import Session

from app.domains.billing.late_inventory_rechecks import require_clear_late_scope
from app.domains.billing.purchase_resolution_audit import require_available_object
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.identity.services.auth import as_utc
from app.domains.purchases.contracts import (
    SUBSCRIPTION_REPLAY_FIELD,
    EmptySubscriptionLookup,
    FinancialOperation,
    FinancialRequestDocument,
    Purchase,
    PurchaseRefused,
    SubscriptionReplayClaim,
    SubscriptionReplayEvidence,
    SubscriptionSendInterruption,
)
from app.domains.purchases.financial_points import pending_financial_request
from app.domains.purchases.service import _locked, _operation, read_point_history
from app.infrastructure.queries import purchases as queries
from app.infrastructure.queries.billing_customers import open_customer_reviews, recovery_work
from app.infrastructure.queries.billing_reconciliation import database_now
from app.models import (
    BillingWorkItem,
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    PurchaseIntentState as IntentState,
)

if TYPE_CHECKING:
    from app.domains.purchases.inventory_contracts import InventoryResult


def owned_replay_work(db: Session, claim: WorkClaim, operation: ExternalCreateOperation) -> BillingWorkItem:
    from app.domains.billing.work import verify_operation_claim

    work = verify_operation_claim(db, claim, operation.create_operation_id)
    if work.enqueue_generation != claim.generation:
        raise PurchaseRefused("billing_work_stale", 409)
    return work


def retain_subscription_send_outcome(
    work: BillingWorkItem,
    operation: ExternalCreateOperation,
    interruption: SubscriptionSendInterruption | None,
    *,
    replay_not_sent: bool,
) -> None:
    if operation.operation_kind != Kind.SUBSCRIPTION or operation.send_fence is None:
        return
    if interruption is not None:
        evidence = SubscriptionReplayEvidence(send_fence=operation.send_fence, interruption=interruption)
    elif replay_not_sent and (previous := SubscriptionReplayEvidence.from_work_payload(work.payload_document)):
        # No dispatch on this fence says nothing about the prior send.
        evidence = previous.model_copy(update={"unsent_replay_fence": operation.send_fence})
    else:
        return
    work.payload_document = {**work.payload_document, SUBSCRIPTION_REPLAY_FIELD: evidence.model_dump(mode="json")}


def claim_subscription_replay(
    factory: SessionFactory,
    purchase: Purchase,
    expected: FinancialOperation,
    lookup: EmptySubscriptionLookup,
    command: FinancialRequestDocument,
    inventory: InventoryResult,
    claim: WorkClaim,
) -> SubscriptionReplayClaim | None:
    from app.domains.billing.background_recovery import pause_expired_recovery
    from app.domains.purchases.inventory import validate_inventory

    with factory() as db:
        row = _locked(db, purchase)
        if row.state != IntentState.AWAITING_EXTERNAL_RESULT:
            return None
        inventory.require_clear(purchase)
        validate_inventory(db, inventory)
        operations = queries.operations(db, row.purchase_intent_id, lock=True)
        operation = next(op for op in operations if op.operation_kind == Kind.SUBSCRIPTION)
        agreement = next(op for op in operations if op.operation_kind == Kind.AGREEMENT)
        if (
            operation.create_operation_id != expected.id
            or operation.send_fence != expected.fence
            or operation.operation_state != State.UNKNOWN
            or operation.bound_external_object_id is not None
        ):
            return None
        if (
            lookup.provider_customer_id != inventory.customer.provider_id
            or lookup.agreement_id != agreement.bound_external_object_id
            or lookup.outer_id != operation.request_correlation_key
            or pending_financial_request(operation, purchase) != command
        ):
            raise PurchaseRefused("purchase_history_unproven", 409)
        if agreement.operation_state != State.BOUND or queries.closed_original_agreement(
            db, purchase.id, lookup.agreement_id
        ):
            raise PurchaseRefused("purchase_not_prepared", 409)
        require_available_object(db, row.external_billing_account_id, Kind.AGREEMENT, lookup.agreement_id)
        require_clear_late_scope(db, row)
        if open_customer_reviews(db, operation.create_operation_id):
            raise PurchaseRefused("purchase_review_required", 409)
        work = owned_replay_work(db, claim, operation)
        replay = SubscriptionReplayEvidence.from_work_payload(work.payload_document)
        if (
            replay is None
            or not replay.applies_to(operation.send_fence)
            or work.payload_document.get("candidate_id") is not None
            or read_point_history(work, Kind.SUBSCRIPTION) is not None
        ):
            return None
        if pause_expired_recovery(db, operation, row.external_billing_account_id):
            db.commit()
            return None
        sampled_at = monotonic()
        now = as_utc(database_now(db))
        deadline = queries.financial_recovery_deadline(operation, work)
        if deadline is None or deadline <= now or claim.expires_at <= now:
            return None
        operation.send_fence = uuid4()
        operation.operation_state = State.POSSIBLE_SEND
        # Keep the same running work and its deadline. Its old evidence cannot
        # authorize a send with this new fence until the attempt has an outcome.
        result = _operation(db, operation, may_send=True)
        db.commit()
        return SubscriptionReplayClaim(result, sampled_at + (min(deadline, claim.expires_at) - now).total_seconds())


def record_receipt(
    factory: SessionFactory,
    purchase: Purchase,
    expected: FinancialOperation,
    provider_id: int,
    *,
    work_claim: WorkClaim | None = None,
) -> bool:
    """Store the receipt candidate, or return False if that object is already bound."""
    from app.domains.billing.work import verify_operation_claim

    if type(provider_id) is not int or not 0 < provider_id < 10**20:
        raise ValueError("invalid provider receipt")
    candidate_id = str(provider_id)
    with factory() as db:
        _locked(db, purchase)
        op = next(op for op in queries.operations(db, purchase.id, lock=True) if op.create_operation_id == expected.id)
        if expected.may_send and op.operation_state == State.BOUND and op.bound_external_object_id == candidate_id:
            return False
        if (
            op.send_fence != expected.fence
            or not expected.may_send
            or op.operation_state not in {State.POSSIBLE_SEND, State.UNKNOWN}
        ):
            raise PurchaseRefused("purchase_pending", 409)
        work = (
            verify_operation_claim(db, work_claim, op.create_operation_id)
            if work_claim
            else recovery_work(db, op.create_operation_id)
        )
        if work is None or work.payload_document.get("candidate_id") not in {None, candidate_id}:
            raise PurchaseRefused("purchase_review_required", 409)
        work.payload_document = {**work.payload_document, "candidate_id": candidate_id}
        db.commit()
        return True
