"""Close one late-object review from quiesced local point evidence."""

from datetime import datetime

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.core.settings import Settings
from app.domains.billing.late_inventory_rechecks import acknowledge_recheck, dismiss_agreement_rechecks
from app.domains.billing.late_object_contracts import (
    LateCaseEvidence,
    LateClosureAudit,
    LateClosureEvidence,
    LateClosureRequest,
    LateClosureResult,
    LateDisproofEvidence,
    LateTerminalAgreement,
)
from app.domains.billing.late_purchase_cases import (
    LateOwner,
    closure_audit,
    late_owner,
    latest_late_point_at,
    read_case,
)
from app.domains.billing.operator_cases import case_digest, digest
from app.domains.billing.purchase_resolution_audit import object_reference
from app.domains.billing.purchase_resolution_contracts import ConfirmationMeaning, ResolutionScope
from app.domains.billing.purchase_resolution_state import (
    check_maintenance_drain,
    latest_financial_work_point_at,
    latest_subscription_point,
    require_local_maintenance,
    resolution_state,
    scoped_purchase,
)
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases.contracts import PurchaseRefused
from app.infrastructure.persistence.billing_maintenance import lock_financial_object
from app.infrastructure.queries import billing_operator as queries
from app.infrastructure.queries.billing_customers import BillingRowLockBusy
from app.integrations.lbx.calendar import agreement_close_date_matches
from app.models import ExternalBillingCustomerBindingState as Binding
from app.models import ExternalCreateOperationKind as Kind
from app.models import ExternalCreateOperationState as State
from app.models.enums import ManualReviewCaseState as CaseState


def _validate_times(
    drained_at: datetime, point_times: tuple[datetime, ...], now: datetime, latest_live_at: datetime
) -> None:
    if min(point_times) <= latest_live_at:
        raise PurchaseRefused("purchase_late_case_evidence_stale", 409)
    if not latest_live_at <= drained_at < min(point_times) <= max(point_times) <= now:
        raise PurchaseRefused("purchase_late_case_evidence_time_invalid", 409)


def _validate_terminal(
    owner: LateOwner, case: LateCaseEvidence, evidence: LateClosureEvidence, now: datetime, latest_live_at: datetime
) -> None:
    point = evidence.point
    if (
        point.kind != case.point.kind
        or point.provider_object_id != case.point.provider_object_id
        or point.provider_customer_id != owner.agreement.provider_customer_id
    ):
        raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
    _validate_times(evidence.drained_at, (point.point_read_at, point.confirmation.confirmed_at), now, latest_live_at)
    if isinstance(point, LateTerminalAgreement):
        if (
            point.confirmation.meaning != ConfirmationMeaning.AGREEMENT
            or (point.seller_id, point.agreement_number, point.create_date)
            != (owner.agreement.seller_id, owner.agreement.agreement_number, owner.agreement.create_date)
            or not agreement_close_date_matches(point.create_date, point.close_date, point.point_read_at)
        ):
            raise PurchaseRefused("purchase_late_case_proof_unproven", 409)
    elif point.agreement_id != case.agreement_id or point.confirmation.meaning != ConfirmationMeaning.SUBSCRIPTION:
        raise PurchaseRefused("purchase_late_case_proof_unproven", 409)


def _validate_disproof(owner: LateOwner, case: LateCaseEvidence, evidence: LateDisproofEvidence) -> None:
    expected = owner.agreement
    original = evidence.original_agreement
    observed = evidence.observed_agreement
    subscription = evidence.subscription
    # The audit also identifies legacy cases recorded before the number-match flag.
    if (
        case.agreement_id == expected.provider_object_id
        or original.provider_object_id != expected.provider_object_id
        or observed.provider_object_id == expected.provider_object_id
        or any(
            (point.provider_customer_id, point.seller_id) != (expected.provider_customer_id, expected.seller_id)
            for point in (original, observed)
        )
    ):
        raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
    if case.point.kind == Kind.AGREEMENT:
        if subscription is not None or observed.provider_object_id != case.agreement_id:
            raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
    elif (
        subscription is None
        or subscription.provider_object_id != case.point.provider_object_id
        or subscription.agreement_id != observed.provider_object_id
        or (owner.subscription is not None and subscription.provider_object_id == owner.subscription.provider_object_id)
    ):
        raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
    if (
        (observed.agreement_number, observed.create_date) == (expected.agreement_number, expected.create_date)
        or not agreement_close_date_matches(original.create_date, original.close_date, original.point_read_at)
        or (subscription is not None and observed.point_read_at < subscription.point_read_at)
    ):
        raise PurchaseRefused("purchase_late_case_proof_unproven", 409)


def _latest_retained_point(db: Session, scope: ResolutionScope, kind: Kind, provider_id: str) -> datetime | None:
    latest = latest_late_point_at(db, object_reference(scope.account_id, kind, provider_id))
    try:
        work_point = latest_financial_work_point_at(db, scope, kind, provider_id)
        if kind == Kind.SUBSCRIPTION:
            canonical = queries.subscription_by_provider(db, scope.account_id, provider_id)
            if canonical is not None:
                if (canonical.user_id, canonical.customer_id) != (scope.user_id, scope.customer_id):
                    raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
                current_point = latest_subscription_point(db, canonical)
                if current_point is not None:
                    latest = max(current_point.point_read_at, latest or current_point.point_read_at)
        return max(work_point, latest or work_point) if work_point is not None else latest
    except ValueError:
        raise PurchaseRefused("purchase_late_case_history_unproven", 409) from None


def close_late_case(
    factory: SessionFactory, configuration: Settings, request: LateClosureRequest, principal: str
) -> LateClosureResult:
    try:
        with factory() as db:
            require_local_maintenance(db, configuration)
            row = scoped_purchase(db, configuration, request.user_id, request.purchase_id, lock=True)
            owner = late_owner(db, row, lock=True)
            case = queries.review(db, request.case_id)
            if case is None or owner is None or request.evidence.case_id != request.case_id:
                raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
            evidence = read_case(case)
            scope = request.evidence.scope
            if evidence.scope != owner.scope or evidence.scope != scope or evidence.purchase_audit_id != owner.audit_id:
                raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
            request_digest = digest((principal, request.model_dump(mode="json")))
            if case.case_state == CaseState.RESOLVED:
                saved = closure_audit(case, evidence)
                if saved.request_digest != request_digest:
                    raise PurchaseRefused("purchase_late_case_replay_mismatch", 409)
                return saved.result

            target = resolution_state(db, configuration, row, lock=True)
            now = check_maintenance_drain(db, target)
            if (
                target.customer.binding_state != Binding.BOUND
                or target.customer.provider_customer_id != owner.agreement.provider_customer_id
                or target.customer_op is None
                or target.customer_op.operation_state != State.BOUND
                or target.customer_op.bound_external_object_id != target.customer.provider_customer_id
                or target.customer_op.request_correlation_key != target.customer.billing_customer_key
            ):
                raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
            lock_financial_object(db, scope.account_id, evidence.point.kind, evidence.point.provider_object_id)
            case = queries.review(db, request.case_id, lock=True)
            if case is None or case.case_state != CaseState.OPEN or case_digest(case) != request.expected_case_digest:
                raise PurchaseRefused("purchase_late_case_stale", 409)
            evidence = read_case(case)
            identifier = evidence.point.provider_object_id
            kind = evidence.point.kind
            latest = _latest_retained_point(db, scope, kind, identifier)
            if latest is None:
                raise PurchaseRefused("purchase_late_case_history_unproven", 409)
            proof = request.evidence
            disproved = isinstance(proof, LateDisproofEvidence)
            if isinstance(proof, LateDisproofEvidence):
                _validate_disproof(owner, evidence, proof)
                for agreement_id in sorted(
                    {
                        evidence.agreement_id,
                        proof.original_agreement.provider_object_id,
                        proof.observed_agreement.provider_object_id,
                    }
                ):
                    lock_financial_object(db, scope.account_id, Kind.AGREEMENT, agreement_id)
                    if queries.financial_object_owned_by_other_customer(
                        db, scope.account_id, Kind.AGREEMENT, agreement_id, scope.customer_id
                    ):
                        raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
                    retained = _latest_retained_point(db, scope, Kind.AGREEMENT, agreement_id)
                    if retained is not None:
                        latest = max(latest, retained)
                _validate_times(proof.drained_at, proof.point_times, now, latest)
            else:
                _validate_terminal(owner, evidence, proof, now, latest)
            result = LateClosureResult(scope=scope, case_id=case.review_case_id, point=evidence.point, closed_at=now)
            audit = LateClosureAudit(request_digest=request_digest, request=request, before=evidence, result=result)
            case.case_state = CaseState.RESOLVED
            case.resolved_at = now
            case.resolved_by_principal = principal
            case.resolution_schema_version = proof.audit_schema
            case.resolution_document = audit.model_dump(mode="json")
            if kind == Kind.SUBSCRIPTION:
                acknowledge_recheck(
                    db,
                    target.customer,
                    owner,
                    evidence.agreement_id,
                    identifier,
                    queries.maintenance_observation_order(db),
                    relationship_proven=not disproved,
                    disproof_verified=disproved,
                )
            elif disproved:
                dismiss_agreement_rechecks(
                    db, target.customer, owner, evidence.agreement_id, queries.maintenance_observation_order(db)
                )
            db.commit()
            return result
    except BillingRowLockBusy:
        raise PurchaseRefused("purchase_resolution_busy", 409) from None
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == "55P03":
            raise PurchaseRefused("purchase_resolution_busy", 409) from None
        raise
