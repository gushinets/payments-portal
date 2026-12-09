"""Persist original send outcomes and verified point facts independently of first binding."""

from dataclasses import dataclass, replace
from datetime import datetime
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.time import utc_now
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.customers import lock_customer
from app.domains.billing.financial_point import FinancialPoint, FinancialPointHistory, ProviderObjectId
from app.domains.billing.purchase_resolution_contracts import ResolutionScope
from app.domains.billing.work import verify_claim
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.identity.services.auth import as_utc
from app.domains.purchases import service
from app.domains.purchases.evidence import FINANCIAL_HINT_SCHEMA
from app.domains.billing.operator_cases import unknown_outcome_reason
from app.domains.billing.operator_contracts import ReviewResolution
from app.domains.purchases.contracts import (
    FinancialOperation,
    FinancialRequestDocument,
    Purchase,
    PurchaseInventoryIncomplete,
    PurchaseRefused,
)
from app.infrastructure.persistence.billing_work import ensure_recovery
from app.infrastructure.queries import purchases as queries
from app.infrastructure.queries.billing_customers import (
    BillingRowLockBusy,
    customer_operation,
    open_customer_reviews,
    recovery_work,
)
from app.infrastructure.queries import billing_reconciliation
from app.models import (
    BillingWorkKind,
    BillingWorkState,
    ExternalBillingCustomer,
    ExternalBillingCustomerBindingState as Binding,
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    PurchaseIntent,
    PurchaseIntentState as IntentState,
)


class FinancialPointBoundElsewhere(PurchaseInventoryIncomplete):
    """A provider candidate already has a permanent local owner."""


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
        from app.domains.purchases.preparation import verify_automatic_recovery

        verify_automatic_recovery(db, row, purchase, expected, op, work_claim, check_generation=True)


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
        service._locked(db, purchase)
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
        if expected.bound_id is None and op.bound_external_object_id is not None:
            return False  # The ordinary bind recheck delegates a concurrent winner to reconciliation.
        if (
            op.request_correlation_key != expected.key
            or op.send_fence != expected.fence
            or op.bound_external_object_id != expected.bound_id
        ):
            raise PurchaseRefused("purchase_pending", 409)
        lock_original_customer(db, row, purchase, customer)
        if expected.bound_id is None:
            request = pending_financial_request(op, purchase)
            if point.kind == Kind.SUBSCRIPTION:
                agreement = next(item for item in operations.values() if item.operation_kind == Kind.AGREEMENT)
                original_agreement = next(item for item in purchase.operations if item.kind == Kind.AGREEMENT)
                if (
                    str(request.get("agreement_id")) != agreement.bound_external_object_id
                    or agreement.send_fence != original_agreement.fence
                    or agreement.bound_external_object_id != original_agreement.bound_id
                ):
                    raise PurchaseRefused("purchase_history_unproven", 409)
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
                from app.domains.purchases.preparation import verify_automatic_recovery

                source = recovery_operation or expected
                recovering = operations.get(source.id)
                if recovering is None or recovering.send_fence != source.fence:
                    raise PurchaseRefused("billing_work_stale", 409)
                verify_automatic_recovery(db, row, purchase, source, recovering, work_claim)

        if expected.bound_id is None and queries.financial_object_bound_elsewhere(db, op, point.provider_object_id):
            raise FinancialPointBoundElsewhere()
        points = retain_locked_point(db, op, point, now)
        db.commit()
        return points.conflict is not None


def retain_locked_point(
    db: Session, op: ExternalCreateOperation, point: FinancialPoint, now: datetime
) -> FinancialPointHistory:
    if op.unknown_since is None or not as_utc(op.unknown_since) <= point.point_read_at <= now:
        raise PurchaseRefused("purchase_history_unproven", 409)
    try:
        work = recovery_work(db, op.create_operation_id, lock=True)
        if work is None:
            ensure_recovery(db, str(op.create_operation_id), now, bound=op.bound_external_object_id is not None)
            work = recovery_work(db, op.create_operation_id, lock=True)
            assert work is not None
    except BillingRowLockBusy:
        raise PurchaseRefused("billing_busy", 503) from None
    candidate = work.payload_document.get("candidate_id")
    if candidate is not None and candidate != point.provider_object_id:
        raise PurchaseRefused("purchase_pending", 409)
    points = service.read_point_history(work, point.kind)
    retained = points.retain(point) if points is not None else FinancialPointHistory(latest=point)
    if retained != points:
        work.payload_document = {**work.payload_document, "point_facts": retained.model_dump(mode="json")}
    return retained


def proven_not_sent(
    factory: SessionFactory,
    purchase: Purchase,
    expected: FinancialOperation,
    *,
    one_time_claim: WorkClaim | None = None,
) -> None:
    """Only a completed typed no-send result, never a GET or expiry, permits resume."""
    with factory() as db:
        row = service._locked(db, purchase)
        op = next(op for op in queries.operations(db, purchase.id, lock=True) if op.create_operation_id == expected.id)
        work = recovery_work(db, op.create_operation_id)
        if (
            not expected.may_send
            or expected.fence is None
            or op.send_fence != expected.fence
            or op.operation_state not in {State.POSSIBLE_SEND, State.UNKNOWN}
            or op.bound_external_object_id is not None
            or op.unknown_since is None
            or op.recovery_hint_schema_version != FINANCIAL_HINT_SCHEMA
            or work is None
            or work.payload_document.get("candidate_id") is not None
            or service.read_point_history(work, op.operation_kind) is not None
            or row.state == IntentState.MANUAL_REVIEW
        ):
            return
        op.operation_state = State.PROVEN_NOT_SENT
        op.send_fence = uuid4()
        work.work_state = BillingWorkState.DONE
        work.payload_document = {
            **work.payload_document,
            "last_failure": {"code": "lbx_create_not_sent", "reason": "network"},
        }
        row.state = IntentState.PREPARING
        row.state_updated_at = utc_now()
        if one_time_claim is not None:
            from app.domains.billing.contracts import BillingRefused
            from app.domains.billing.work import finish
            from app.domains.purchases.preparation import require_one_time_claim

            try:
                job = require_one_time_claim(db, row, purchase, expected, one_time_claim)
            except BillingRefused as error:
                if error.code != "billing_work_stale":
                    raise
                # The financial fence still proves no send. Only the current
                # owner may finish the provisioning lease.
            else:
                finish(db, job, one_time_claim, due=billing_reconciliation.database_now(db))
        db.commit()


def record_receipt(factory: SessionFactory, purchase: Purchase, expected: FinancialOperation, provider_id: int) -> bool:
    """Store the receipt candidate, or return False if that object is already bound."""
    if type(provider_id) is not int or not 0 < provider_id < 10**20:
        raise ValueError("invalid provider receipt")
    candidate_id = str(provider_id)
    with factory() as db:
        service._locked(db, purchase)
        op = next(op for op in queries.operations(db, purchase.id, lock=True) if op.create_operation_id == expected.id)
        if expected.may_send and op.operation_state == State.BOUND and op.bound_external_object_id == candidate_id:
            return False
        if (
            op.send_fence != expected.fence
            or not expected.may_send
            or op.operation_state not in {State.POSSIBLE_SEND, State.UNKNOWN}
        ):
            raise PurchaseRefused("purchase_pending", 409)
        work = recovery_work(db, op.create_operation_id)
        if work is None or work.payload_document.get("candidate_id") not in {None, candidate_id}:
            raise PurchaseRefused("purchase_review_required", 409)
        work.payload_document = {**work.payload_document, "candidate_id": candidate_id}
        db.commit()
        return True
