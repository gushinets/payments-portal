"""Fenced financial claims, subscription recovery and original binding."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.settings import Settings
from app.core.time import utc_now
from app.domains.billing.customer_reviews import customer_admission_reviews, restrict_subscription
from app.domains.billing.customers import authenticate, lock_customer
from app.domains.billing.late_purchase_cases import require_clear_late_scope
from app.domains.catalog.publication import SessionFactory
from app.domains.identity.services.auth import as_utc
from app.domains.purchases.contracts import (
    PREPARATION_INCIDENT,
    RECOVERY_WINDOW,
    CheckoutPayment,
    FinancialOperation,
    FinancialRequestDocument,
    FinancialFailureFacts,
    InterruptedSend,
    PreparedSubscriptionObservation,
    Purchase,
    PurchaseRefused,
    PurchaseInventoryIncomplete,
)
from app.domains.purchases.financial_points import (
    FINANCIAL_HINT_SCHEMA,
    pending_financial_request,
    proven_not_sent as proven_not_sent,
    record_receipt as record_receipt,
)
from app.domains.billing.purchase_resolution_audit import require_available_object
from app.domains.purchases.preparation import record_first_binding, record_preparation_incident, require_one_time_claim, verify_binding_proof, verify_financial_worker, verify_automatic_bind
from app.domains.purchases.service import _locked, _operation, _verify_original_consent, read_point_history
from app.infrastructure.queries import purchases as queries
from app.infrastructure.queries.billing_customers import customer_operation, open_customer_reviews, recovery_work
from app.infrastructure.queries.billing_reconciliation import database_now
from app.domains.billing.work_contracts import SendInterruption, WorkClaim
from app.domains.billing.operator_cases import unknown_outcome_reason
from app.domains.billing.operator_contracts import OriginalOperationProof, ReviewResolution
from app.models import (
    BillingWorkItem,
    BillingWorkState,
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    ManualReviewCase,
    PurchaseIntent,
    PurchaseIntentState as IntentState,
)

if TYPE_CHECKING:
    from app.domains.purchases.inventory_contracts import InventoryResult


class _ConflictingReceipt(Exception):
    """A receipt committed during proof names a different object."""


def _require_open_agreement(db: Session, row: PurchaseIntent, operations: list[ExternalCreateOperation]) -> None:
    agreement = next(op for op in operations if op.operation_kind == Kind.AGREEMENT)
    if agreement.operation_state != State.BOUND or agreement.bound_external_object_id is None:
        raise PurchaseRefused("purchase_pending", 409)
    if queries.closed_original_agreement(db, row.purchase_intent_id, agreement.bound_external_object_id):
        raise PurchaseRefused("purchase_not_prepared", 409)
    require_available_object(db, row.external_billing_account_id, Kind.AGREEMENT, agreement.bound_external_object_id)


def claim_financial(
    factory: SessionFactory,
    purchase: Purchase,
    expected: FinancialOperation,
    request_document: FinancialRequestDocument,
    *,
    configuration: Settings,
    token: str | None = None,
    inventory: "InventoryResult | None" = None,
    one_time_claim: WorkClaim | None = None,
    funding: CheckoutPayment | None = None,
) -> FinancialOperation:
    with factory() as db:
        if token is not None and authenticate(db, configuration, token).id != purchase.user_id:
            raise PurchaseRefused("purchase_not_found", 404)
        row = _locked(db, purchase)
        if token is None:
            require_one_time_claim(db, row, purchase, expected, one_time_claim)
            if inventory is None:
                raise PurchaseInventoryIncomplete()
        if inventory is not None:
            from app.domains.purchases.inventory import validate_inventory

            inventory.require_clear(purchase)
            validate_inventory(db, inventory)
        operations = queries.operations(db, row.purchase_intent_id, lock=True)
        operation = next(op for op in operations if op.create_operation_id == expected.id)
        if (
            row.state == IntentState.MANUAL_REVIEW
            or operation.operation_state not in {State.PENDING, State.PROVEN_NOT_SENT}
            or operation.send_fence != expected.fence
            or operation.bound_external_object_id is not None
        ):
            return _operation(db, operation)
        retry_unsent = operation.operation_state == State.PROVEN_NOT_SENT
        if not retry_unsent and operation.unknown_since is not None:
            return _operation(db, operation)
        # Serialize customer conflicts arriving during source I/O with the new possible-send claim.
        customer = lock_customer(db, row.customer_id)
        customer_create = customer_operation(db, customer.customer_id)
        if customer_create is None:
            raise PurchaseRefused("billing_identity_unproven", 409)
        customer_admission_reviews(db, customer, customer_create)
        require_clear_late_scope(db, row)
        work = recovery_work(db, operation.create_operation_id)
        if retry_unsent and (
            operation.unknown_since is None
            or operation.recovery_hint_schema_version != FINANCIAL_HINT_SCHEMA
            or not isinstance(operation.recovery_hint_document, dict)
            or operation.recovery_hint_document.get("request") != request_document
            or work is None
            or work.payload_document.get("candidate_id") is not None
            or read_point_history(work, operation.operation_kind) is not None
        ):
            raise PurchaseRefused("purchase_history_unproven", 409)
        if operation.operation_kind == Kind.SUBSCRIPTION:
            _require_open_agreement(db, row, operations)
        now = as_utc(database_now(db))
        operation.send_fence = uuid4()
        operation.operation_state = State.POSSIBLE_SEND
        if not retry_unsent:
            operation.unknown_since = now
            operation.unknown_recovery_deadline_at = now + RECOVERY_WINDOW
            operation.recovery_hint_schema_version = FINANCIAL_HINT_SCHEMA
            operation.recovery_hint_document = {
                "request": request_document,
                "purchase_intent_id": str(purchase.id),
                "accepted_fingerprint": purchase.accepted.offer.fingerprint,
            }
            if funding is not None:
                operation.recovery_hint_document["funding"] = funding.model_dump(mode="json")
        elif funding is not None:
            try:
                original_funding = CheckoutPayment.model_validate(operation.recovery_hint_document.get("funding"))
            except ValidationError:
                raise PurchaseRefused("purchase_history_unproven", 409) from None
            if funding != original_funding:
                raise PurchaseRefused("purchase_history_unproven", 409)
        if work is None:
            work = BillingWorkItem(
                work_kind="external_create_recovery",
                scope_kind="create_operation",
                scope_reference=str(operation.create_operation_id),
                coalescing_key=str(operation.create_operation_id),
                payload_schema_version="financial-recovery:v1",
                payload_document={
                    "purchase_intent_id": str(purchase.id),
                    "create_operation_id": str(operation.create_operation_id),
                },
                next_attempt_at=now + RECOVERY_WINDOW,
                active_recovery_deadline_at=now + RECOVERY_WINDOW,
                work_state="pending",
                attempt_count=1,
            )
            db.add(work)
        else:
            work.work_state = "pending"
            work.active_recovery_deadline_at = now + RECOVERY_WINDOW
            work.next_attempt_at = work.active_recovery_deadline_at
            work.attempt_count += 1
        from app.domains.billing.background_recovery import enroll_operation

        db.flush()
        enroll_operation(db, operation, row.external_billing_account_id, sent=True)
        row.state = IntentState.PREPARING
        row.state_updated_at = now
        db.flush()
        result = _operation(db, operation, may_send=True)
        db.commit()
        return result


def claim_subscription_repeat(
    factory: SessionFactory,
    purchase: Purchase,
    expected: FinancialOperation,
    command: FinancialRequestDocument,
    inventory: InventoryResult,
    claim: WorkClaim,
) -> FinancialOperation:
    """Consume this send's interruption after the worker's fresh empty pair."""
    from app.domains.billing.background_recovery import pause_expired_recovery
    from app.domains.billing.work import verify_operation_claim
    from app.domains.purchases.inventory import validate_inventory

    with factory() as db:
        row = _locked(db, purchase)
        inventory.require_clear(purchase)
        validate_inventory(db, inventory)
        operations = queries.operations(db, purchase.id, lock=True)
        op = next(item for item in operations if item.create_operation_id == expected.id)
        if (
            row.state == IntentState.MANUAL_REVIEW
            or not expected.repeat_candidate
            or op.send_fence != expected.fence
            or pending_financial_request(op, purchase) != command
            or queries.linked_subscription(db, purchase.id) is not None
            or any(open_customer_reviews(db, item.create_operation_id) for item in operations)
        ):
            raise PurchaseRefused("purchase_pending", 409)
        require_clear_late_scope(db, row)
        _require_open_agreement(db, row, operations)
        work = verify_operation_claim(db, claim, expected.id)
        if work.enqueue_generation != claim.generation or work.coalescing_key != str(expected.id):
            raise PurchaseRefused("billing_work_stale", 409)
        current = _operation(db, op)
        if not current.repeat_candidate or current.deadline != expected.deadline:
            raise PurchaseRefused("purchase_pending", 409)
        if pause_expired_recovery(db, op, row.external_billing_account_id):
            db.commit()
            raise PurchaseRefused("billing_work_stale", 409)
        # Keep this running lease and the active deadline. A crash after
        # commit leaves only possible-send evidence, never a reusable search.
        payload = dict(work.payload_document)
        del payload["interrupted_send"]
        work.payload_document = payload
        op.send_fence = uuid4()
        op.operation_state = State.POSSIBLE_SEND
        result = _operation(db, op, may_send=True)
        db.commit()
        return result


def _review(
    db: Session,
    row: PurchaseIntent,
    operation: ExternalCreateOperation,
    reason: str,
    *,
    payments: tuple[CheckoutPayment, ...] = (),
) -> None:
    if not any(case.reason_code == reason for case in open_customer_reviews(db, operation.create_operation_id)):
        db.add(
            ManualReviewCase(
                reason_code=reason,
                scope_kind="create_operation",
                scope_reference=str(operation.create_operation_id),
                evidence_schema_version="financial-review:v1",
                evidence_document={
                    "purchase_intent_id": str(row.purchase_intent_id),
                    "create_operation_id": str(operation.create_operation_id),
                    "operation_state_at_conflict": operation.operation_state.value,
                    **({"payments": [payment.model_dump(mode="json") for payment in payments]} if payments else {}),
                    "send_fence_at_conflict": str(operation.send_fence) if operation.send_fence else None,
                },
                case_state="open",
            )
        )
    operation.operation_state = State.MANUAL_REVIEW
    operation.send_fence = uuid4()
    sub = queries.linked_subscription(db, row.purchase_intent_id)
    if sub is not None:
        restrict_subscription(sub)
    row.state = IntentState.MANUAL_REVIEW
    row.state_updated_at = utc_now()


def financial_pending(
    factory: SessionFactory,
    purchase: Purchase,
    expected: FinancialOperation,
    *,
    conflict: bool = False,
    failure_facts: FinancialFailureFacts | None = None,
    interruption: SendInterruption | None = None,
    work_claim: WorkClaim | None = None,
) -> None:
    with factory() as db:
        row = _locked(db, purchase)
        op = next(op for op in queries.operations(db, purchase.id, lock=True) if op.create_operation_id == expected.id)
        if op.send_fence != expected.fence:
            return  # A stale failure cannot demote a newer proven result.
        work = recovery_work(db, op.create_operation_id)
        deadline = queries.financial_recovery_deadline(op, work)
        if conflict:
            _review(db, row, op, "financial_binding_conflict")
        elif op.operation_state == State.PROVEN_NOT_SENT:
            return  # A failed GET cannot erase completed no-send evidence.
        elif op.operation_state != State.BOUND:
            if deadline and as_utc(database_now(db)) >= as_utc(deadline):
                reason = unknown_outcome_reason(op.operation_kind)
                # Repeating an incomplete read must leave an active recovery's fence valid.
                if (
                    purchase.accepted.offer.one_time_amount is None
                    or op.operation_state != State.MANUAL_REVIEW
                    or not any(case.reason_code == reason for case in open_customer_reviews(db, op.create_operation_id))
                ):
                    _review(db, row, op, reason)
            elif op.operation_state != State.MANUAL_REVIEW:
                op.operation_state = State.UNKNOWN if op.unknown_since else State.PENDING
                row.state = IntentState.AWAITING_EXTERNAL_RESULT
                row.state_updated_at = utc_now()
        elif row.state not in {IntentState.MANUAL_REVIEW, IntentState.LINKED}:
            # Keep proven preparation LINKED across incomplete reads. Each
            # payment opening still requires complete fresh point proof.
            row.state = IntentState.AWAITING_EXTERNAL_RESULT
            row.state_updated_at = utc_now()
        if work and op.operation_state == State.BOUND:
            work.work_state = "pending"
            work.next_attempt_at = utc_now()
        if work and failure_facts:
            work.payload_document = {**work.payload_document, "last_failure": failure_facts}
        elif failure_facts and failure_facts.get("code") == PREPARATION_INCIDENT:
            record_preparation_incident(db, op)
        if (
            work is not None
            and interruption is not None
            and expected.may_send
            and op.operation_kind == Kind.SUBSCRIPTION
            and op.operation_state == State.UNKNOWN
        ):
            evidence = InterruptedSend(fence=expected.fence, reason=interruption)
            work.payload_document = {**work.payload_document, "interrupted_send": evidence.model_dump(mode="json")}
        from app.domains.billing.paid_access import reduce_paid_access

        reduce_paid_access(db, row.user_id)
        if work_claim is not None:
            # The final lease check reloads this row with populate_existing.
            db.flush()
            verify_financial_worker(db, row, purchase, expected, work_claim)
        db.commit()


def changed_unsent_terms(factory: SessionFactory, purchase: Purchase) -> None:
    with factory() as db:
        row = _locked(db, purchase)
        operations = queries.operations(db, purchase.id, lock=True)
        # Source I/O used this frozen snapshot. A later send, receipt or binding
        # invalidates its decision; the caller reloads the current purchase.
        if (
            row.state == IntentState.LINKED
            or row.state != purchase.state
            or tuple(_operation(db, op) for op in operations) != purchase.operations
        ):
            return
        if any(
            op.operation_state not in {State.PENDING, State.PROVEN_NOT_SENT} or op.bound_external_object_id
            for op in operations
        ):
            target = next(op for op in operations if op.operation_kind == Kind.SUBSCRIPTION)
            _review(db, row, target, "accepted_terms_changed_after_preparation")
        else:
            row.state = IntentState.FAILED_BEFORE_EXTERNAL_EFFECT
            row.resolved_at = utc_now()
            row.state_updated_at = utc_now()
            db.delete(queries.hold(db, row.user_id, row.product_id))
        from app.domains.billing.paid_access import reduce_paid_access

        reduce_paid_access(db, row.user_id)
        db.commit()


def original_request(
    factory: SessionFactory,
    purchase: Purchase,
    expected: FinancialOperation,
    command: FinancialRequestDocument,
    *,
    resolution: ReviewResolution | None = None,
) -> bool:
    """Reject unproved history before discovery; recheck it at the actual bind."""
    with factory() as db:
        _locked(db, purchase)
        operation = next(
            op for op in queries.operations(db, purchase.id, lock=True) if op.create_operation_id == expected.id
        )
        if operation.bound_external_object_id is not None:
            if resolution is not None:
                raise PurchaseRefused("billing_review_stale", 409)
            return False
        if operation.send_fence != expected.fence:
            raise PurchaseRefused("billing_review_stale" if resolution is not None else "purchase_pending", 409)
        if pending_financial_request(operation, purchase) != command:
            raise PurchaseRefused("purchase_history_unproven", 409)
        if resolution is None and any(
            case.reason_code != unknown_outcome_reason(operation.operation_kind)
            for case in open_customer_reviews(db, operation.create_operation_id)
        ):
            raise PurchaseRefused("purchase_review_required", 409)
        return True


def _bind_financial(
    factory: SessionFactory,
    purchase: Purchase,
    expected: FinancialOperation,
    provider_id: int,
    *,
    proof: OriginalOperationProof,
    observation: PreparedSubscriptionObservation | None = None,
    work_claim: WorkClaim | None = None,
    resolution: ReviewResolution | None = None,
) -> bool:
    with factory() as db:
        row = _locked(db, purchase)
        _verify_original_consent(db, row, purchase.accepted)
        operations = queries.operations(db, purchase.id, lock=True)
        op = next(op for op in operations if op.create_operation_id == expected.id)
        if op.bound_external_object_id is not None:
            if resolution is not None:
                raise PurchaseRefused("billing_review_stale", 409)
            return False  # Discard the stale candidate; caller uses claimed reconciliation.
        if op.send_fence != expected.fence:
            raise PurchaseRefused("billing_review_stale" if resolution is not None else "purchase_pending", 409)
        now = verify_binding_proof(db, row, op, purchase, proof)
        require_clear_late_scope(db, row)
        require_available_object(db, row.external_billing_account_id, op.operation_kind, str(provider_id))
        if work_claim is not None:
            verify_automatic_bind(db, row, purchase, expected, op, work_claim)
        existing = queries.linked_subscription(db, purchase.id)
        if existing is not None:
            raise PurchaseRefused("purchase_review_required", 409)
        work = recovery_work(db, op.create_operation_id)
        if work is not None and work.payload_document.get("candidate_id") not in (None, str(provider_id)):
            if resolution is not None:
                raise PurchaseRefused("billing_review_stale", 409)
            raise _ConflictingReceipt()
        points = read_point_history(work, op.operation_kind)
        if points is not None and (points.conflict is not None or points.latest.provider_object_id != str(provider_id)):
            raise PurchaseRefused("purchase_review_required", 409)
        resolved_case = None
        if resolution is not None:
            from app.domains.billing.operator_review import authorize_original_binding

            resolved_case = authorize_original_binding(db, resolution, proof, row, operations, existing, expected)
        elif any(
            case.reason_code != unknown_outcome_reason(op.operation_kind)
            for case in open_customer_reviews(db, op.create_operation_id)
        ):
            raise PurchaseRefused("purchase_review_required", 409)
        op.send_fence = uuid4()
        op.bound_external_object_id = str(provider_id)
        op.operation_state = State.BOUND
        op.resolved_at = now
        if work is not None:
            if work_claim is not None and work_claim.id == work.work_item_id:
                from app.domains.billing.work import finish

                finish(db, work, work_claim, due=None)
            elif work.work_state != BillingWorkState.RUNNING:
                work.work_state = BillingWorkState.DONE
        for case in open_customer_reviews(db, op.create_operation_id):
            if case.reason_code == unknown_outcome_reason(op.operation_kind):
                case.case_state = "resolved"
                case.resolved_at = now
                case.resolved_by_principal = "system:financial-point-read"
                case.resolution_schema_version = "financial-resolution:v1"
                case.resolution_document = {
                    "create_operation_id": str(op.create_operation_id),
                    "proof": "original_point_read",
                }
        if row.state == IntentState.MANUAL_REVIEW and not any(
            item.operation_state == State.MANUAL_REVIEW for item in operations
        ):
            row.state = IntentState.PREPARING
            row.state_updated_at = now
        sub = record_first_binding(db, row, op, operations, provider_id, observation, proof)
        if resolved_case is not None:
            from app.domains.billing.operator_review import audit_original_binding

            audit_original_binding(db, resolved_case, operations, sub, proof=proof)
        db.commit()
        return True


def bind_financial(
    factory: SessionFactory,
    purchase: Purchase,
    expected: FinancialOperation,
    provider_id: int,
    *,
    proof: OriginalOperationProof,
    observation: PreparedSubscriptionObservation | None = None,
    work_claim: WorkClaim | None = None,
    resolution: ReviewResolution | None = None,
) -> bool:
    if type(provider_id) is not int or not 0 < provider_id < 10**20:
        raise ValueError("invalid financial provider identity")
    try:
        return _bind_financial(
            factory,
            purchase,
            expected,
            provider_id,
            proof=proof,
            observation=observation,
            work_claim=work_claim,
            resolution=resolution,
        )
    except (IntegrityError, _ConflictingReceipt):
        if resolution is not None:
            raise PurchaseRefused("purchase_review_required", 409) from None
        financial_pending(factory, purchase, expected, conflict=True, work_claim=work_claim)
        raise PurchaseRefused("purchase_review_required", 409) from None
