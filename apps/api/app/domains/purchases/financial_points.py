"""Retain a positively identified original independently of its first bind."""

from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.customers import lock_customer
from app.domains.billing.financial_point import FinancialPoint, FinancialPointHistory, ProviderObjectId
from app.domains.billing.purchase_resolution_contracts import ResolutionScope
from app.domains.billing.work import verify_claim, verify_operation_claim
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.identity.services.auth import as_utc
from app.domains.purchases import service
from app.domains.purchases.contracts import (
    FinancialOperation,
    FinancialRequestDocument,
    Purchase,
    PurchaseInventoryIncomplete,
    PurchaseRefused,
)
from app.infrastructure.persistence.billing_work import ensure_recovery
from app.infrastructure.queries import purchases as queries
from app.infrastructure.queries.billing_customers import BillingRowLockBusy, customer_operation, recovery_work
from app.infrastructure.queries import billing_reconciliation
from app.models import (
    BillingWorkKind,
    ExternalBillingCustomer,
    ExternalBillingCustomerBindingState as Binding,
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    PurchaseIntent,
)


class FinancialPointBoundElsewhere(PurchaseInventoryIncomplete):
    """A provider candidate already has a permanent local owner."""


FINANCIAL_HINT_SCHEMA = "financial-create:v1"
BOUND_FROM_SEND_FENCE = "bound_from_send_fence"


@dataclass(frozen=True)
class FinancialRecoverySubject:
    purchase: Purchase
    operation: FinancialOperation
    candidate_id: ProviderObjectId


def lock_financial_recovery_source(
    db: Session, source: FinancialRecoverySubject, scope: ResolutionScope, work_claim: WorkClaim | None
) -> None:
    purchase, expected = source.purchase, source.operation
    if (purchase.user_id, purchase.account_id, purchase.customer_id) != (
        scope.user_id,
        scope.account_id,
        scope.customer_id,
    ):
        raise PurchaseRefused("purchase_late_case_stale", 409)
    row = service._locked(db, purchase)
    operations = queries.operations(db, purchase.id, lock=True)
    op = next((item for item in operations if item.create_operation_id == expected.id), None)

    def recovery_snapshot(item: ExternalCreateOperation) -> FinancialOperation:
        version = service._operation(db, item).admission_snapshot()
        if version.id != expected.id:
            return version
        # A failed concurrent GET can classify the same fenced possible send as unknown.
        if expected.state == State.POSSIBLE_SEND and version.state == State.UNKNOWN:
            version = replace(version, state=expected.state)
        # A concurrent receipt for this exact GET candidate is compatible with the snapshot.
        if expected.candidate_id is None and version.candidate_id == source.candidate_id:
            version = replace(version, candidate_id=None)
        return version

    if (
        (row.external_billing_account_id, row.customer_id) != (scope.account_id, scope.customer_id)
        or service.accepted(row) != purchase.accepted
        or op is None
        or expected not in purchase.operations
        or tuple(recovery_snapshot(item) for item in operations)
        != tuple(item.admission_snapshot() for item in purchase.operations)
    ):
        raise PurchaseRefused("purchase_late_case_stale", 409)
    if work_claim is not None:
        from app.domains.billing.background_recovery import pause_expired_recovery

        work = verify_operation_claim(db, work_claim, op.create_operation_id)
        if work.enqueue_generation != work_claim.generation:
            raise PurchaseRefused("billing_work_stale", 409)
        if pause_expired_recovery(db, op, scope.account_id):
            db.commit()
            raise PurchaseRefused("billing_work_stale", 409)


def frozen_financial_request(operation: ExternalCreateOperation, purchase: Purchase) -> FinancialRequestDocument:
    hint = operation.recovery_hint_document
    if (
        operation.unknown_since is None
        or operation.unknown_recovery_deadline_at is None
        or operation.send_fence is None
        or operation.recovery_hint_schema_version != FINANCIAL_HINT_SCHEMA
        or not isinstance(hint, dict)
        or hint.get("purchase_intent_id") != str(purchase.id)
        or hint.get("accepted_fingerprint") != purchase.accepted.offer.fingerprint
        or not isinstance(hint.get("request"), dict)
    ):
        raise PurchaseRefused("purchase_history_unproven", 409)
    return hint["request"]


def pending_financial_request(operation: ExternalCreateOperation, purchase: Purchase) -> FinancialRequestDocument:
    if operation.operation_state not in {State.POSSIBLE_SEND, State.UNKNOWN, State.MANUAL_REVIEW}:
        raise PurchaseRefused("purchase_history_unproven", 409)
    return frozen_financial_request(operation, purchase)


def lock_original_customer(
    db: Session, row: PurchaseIntent, purchase: Purchase, expected: CustomerOpen
) -> tuple[ExternalBillingCustomer, ExternalCreateOperation]:
    customer = lock_customer(db, row.customer_id)
    operation = customer_operation(db, customer.customer_id)
    if (
        customer.customer_id != expected.customer_id
        or customer.user_id != purchase.user_id
        or customer.external_billing_account_id != purchase.account_id
        or customer.binding_state != Binding.BOUND
        or customer.provider_customer_id != expected.provider_id
        or customer.billing_customer_key != expected.outer_key
        or customer.provider_origin != purchase.accepted.provider_origin
        or operation is None
        or operation.create_operation_id != expected.operation_id
        or operation.request_correlation_key != expected.outer_key
        or operation.send_fence != expected.fence
        or operation.operation_state != State.BOUND
        or operation.bound_external_object_id != expected.provider_id
    ):
        raise PurchaseRefused("billing_identity_unproven", 409)
    return customer, operation


def _check_unbound_subscription(
    purchase: Purchase, expected: FinancialOperation, op: ExternalCreateOperation, agreement: ExternalCreateOperation
) -> datetime | None:
    """Use the bound agreement as the read window's start for a subscription before its first send."""
    original = next(item for item in purchase.operations if item.kind == Kind.AGREEMENT)
    agreement_id = agreement.bound_external_object_id
    if agreement_id is None or agreement.send_fence != original.fence or agreement_id != original.bound_id:
        raise PurchaseRefused("purchase_history_unproven", 409)
    if (
        op.unknown_since is None
        and op.operation_state == expected.state
        and (expected.state == State.PENDING or expected.pre_send_review)
    ):
        if agreement.operation_state != State.BOUND or agreement.resolved_at is None:
            raise PurchaseRefused("purchase_history_unproven", 409)
        return agreement.resolved_at
    if op.operation_state == State.BOUND or op.operation_state == expected.state == State.PROVEN_NOT_SENT:
        request = frozen_financial_request(op, purchase)
    else:
        request = pending_financial_request(op, purchase)
    if str(request.get("agreement_id")) != agreement_id:
        raise PurchaseRefused("purchase_history_unproven", 409)
    return None


def retain_original_point(
    factory: SessionFactory,
    purchase: Purchase,
    expected: FinancialOperation,
    customer: CustomerOpen,
    point: FinancialPoint,
    *,
    work_claim: WorkClaim | None = None,
    recovery_operation: FinancialOperation | None = None,
) -> bool:
    """Check the owned point and its producer fences. Return whether IDs conflict."""
    with factory() as db:
        row = service._locked(db, purchase)
        operations = {op.create_operation_id: op for op in queries.operations(db, purchase.id, lock=True)}
        op = operations.get(expected.id)
        if (
            op is None
            or row.customer_id != purchase.customer_id
            or row.external_billing_account_id != purchase.account_id
            or service.accepted(row) != purchase.accepted
            or op.operation_kind != expected.kind
            or point.kind != expected.kind
        ):
            raise PurchaseRefused("purchase_pending", 409)
        bound_during_read = expected.bound_id is None and op.bound_external_object_id is not None
        if bound_during_read and point.provider_object_id == op.bound_external_object_id:
            return False  # A matching ID can use the ordinary bound reconciliation path.
        if (
            op.request_correlation_key != expected.key
            or bound_during_read
            and (op.operation_state != State.BOUND or expected.fence is None)
            or not bound_during_read
            and (op.send_fence != expected.fence or op.bound_external_object_id != expected.bound_id)
        ):
            raise PurchaseRefused("purchase_pending", 409)
        lock_original_customer(db, row, purchase, customer)
        bound_agreement_at = None
        if expected.bound_id is None:
            if point.kind == Kind.SUBSCRIPTION:
                agreement = next(item for item in operations.values() if item.operation_kind == Kind.AGREEMENT)
                bound_agreement_at = _check_unbound_subscription(purchase, expected, op, agreement)
            elif bound_during_read or op.operation_state == expected.state == State.PROVEN_NOT_SENT:
                frozen_financial_request(op, purchase)
            else:
                pending_financial_request(op, purchase)
        elif point.provider_object_id != expected.bound_id:
            raise PurchaseRefused("purchase_history_unproven", 409)

        now = as_utc(billing_reconciliation.database_now(db))
        if work_claim is not None:
            if work_claim.kind == BillingWorkKind.CUSTOMER_INVENTORY:
                work = verify_claim(db, work_claim)
                if (
                    work_claim.reference != str(purchase.customer_id)
                    or work.coalescing_key != f"{purchase.account_id}:{purchase.customer_id}"
                ):
                    raise PurchaseRefused("billing_work_stale", 409)
            else:
                from app.domains.billing.background_recovery import pause_expired_recovery

                source = recovery_operation or expected
                recovering = operations.get(source.id)
                if recovering is None or (
                    recovering.send_fence != source.fence and not (bound_during_read and source == expected)
                ):
                    raise PurchaseRefused("billing_work_stale", 409)
                verify_operation_claim(db, work_claim, source.id)
                if pause_expired_recovery(db, recovering, purchase.account_id):
                    db.commit()
                    raise PurchaseRefused("billing_work_stale", 409)

        if expected.bound_id is None and queries.financial_object_bound_elsewhere(db, op, point.provider_object_id):
            raise FinancialPointBoundElsewhere()
        points, receipt_conflict = retain_locked_point(
            db,
            op,
            point,
            now,
            bound_agreement_at=bound_agreement_at,
            prior_send_fence=expected.fence if bound_during_read else None,
        )
        db.commit()
        if receipt_conflict and not bound_during_read:
            raise PurchaseRefused("purchase_pending", 409)
        return bound_during_read or points.conflict is not None


def retain_locked_point(
    db: Session,
    op: ExternalCreateOperation,
    point: FinancialPoint,
    now: datetime,
    *,
    bound_agreement_at: datetime | None = None,
    prior_send_fence: UUID | None = None,
) -> tuple[FinancialPointHistory, bool]:
    """Retain the point and report a conflicting receipt."""
    since = bound_agreement_at or op.unknown_since
    if since is None or not as_utc(since) <= point.point_read_at <= now:
        raise PurchaseRefused("purchase_history_unproven", 409)
    try:
        work = recovery_work(db, op.create_operation_id, lock=True)
        if prior_send_fence is not None and (
            work is None or work.payload_document.get(BOUND_FROM_SEND_FENCE) != str(prior_send_fence)
        ):
            raise PurchaseRefused("purchase_pending", 409)
        if work is None:
            if op.operation_state == State.PROVEN_NOT_SENT:
                raise PurchaseRefused("purchase_history_unproven", 409)
            ensure_recovery(
                db,
                str(op.create_operation_id),
                now,
                done=op.bound_external_object_id is not None or bound_agreement_at is not None,
            )
            work = recovery_work(db, op.create_operation_id, lock=True)
            assert work is not None
    except BillingRowLockBusy:
        raise PurchaseRefused("billing_busy", 503) from None
    candidate = work.payload_document.get("candidate_id")
    receipt_conflict = candidate is not None and candidate != point.provider_object_id
    if receipt_conflict and op.bound_external_object_id is not None and prior_send_fence is None:
        raise PurchaseRefused("purchase_pending", 409)
    points = service.read_point_history(work, point.kind)
    retained = points.retain(point) if points is not None else FinancialPointHistory(latest=point)
    if retained != points:
        work.payload_document = {**work.payload_document, "point_facts": retained.model_dump(mode="json")}
    return retained, receipt_conflict
