"""Close one late-object review from quiesced local terminal evidence."""

from datetime import datetime

from sqlalchemy.exc import DBAPIError

from app.core.settings import Settings
from app.domains.billing.late_inventory_rechecks import acknowledge_recheck
from app.domains.billing.late_object_contracts import (
    LATE_CLOSURE_SCHEMA,
    LateCaseEvidence,
    LateClosureAudit,
    LateClosureRequest,
    LateClosureResult,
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
from app.domains.billing.purchase_resolution_contracts import ConfirmationMeaning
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


def _validate_proof(
    owner: LateOwner, case: LateCaseEvidence, request: LateClosureRequest, now: datetime, latest_live_at: datetime
) -> None:
    evidence = request.evidence
    point = evidence.point
    if (
        point.kind != case.point.kind
        or point.provider_object_id != case.point.provider_object_id
        or point.provider_customer_id != owner.agreement.provider_customer_id
    ):
        raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
    if min(point.point_read_at, point.confirmation.confirmed_at) <= latest_live_at:
        raise PurchaseRefused("purchase_late_case_evidence_stale", 409)
    if not (
        latest_live_at <= evidence.drained_at < min(point.point_read_at, point.confirmation.confirmed_at)
        and max(point.point_read_at, point.confirmation.confirmed_at) <= now
    ):
        raise PurchaseRefused("purchase_late_case_evidence_time_invalid", 409)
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
            latest = latest_late_point_at(db, object_reference(scope.account_id, kind, identifier))
            if latest is None:
                raise PurchaseRefused("purchase_late_case_history_unproven", 409)
            try:
                work_point_at = latest_financial_work_point_at(db, scope, kind, identifier)
            except ValueError:
                raise PurchaseRefused("purchase_late_case_history_unproven", 409) from None
            if work_point_at is not None:
                latest = max(latest, work_point_at)
            if kind == Kind.SUBSCRIPTION:
                canonical = queries.subscription_by_provider(db, scope.account_id, identifier)
                if canonical is not None:
                    if (canonical.user_id, canonical.customer_id) != (scope.user_id, scope.customer_id):
                        raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
                    try:
                        current_point = latest_subscription_point(db, canonical)
                    except ValueError:
                        raise PurchaseRefused("purchase_late_case_history_unproven", 409) from None
                    if current_point is not None:
                        latest = max(latest, current_point.point_read_at)
            _validate_proof(owner, evidence, request, now, latest)
            result = LateClosureResult(scope=scope, case_id=case.review_case_id, point=evidence.point, closed_at=now)
            audit = LateClosureAudit(request_digest=request_digest, request=request, before=evidence, result=result)
            case.case_state = CaseState.RESOLVED
            case.resolved_at = now
            case.resolved_by_principal = principal
            case.resolution_schema_version = LATE_CLOSURE_SCHEMA
            case.resolution_document = audit.model_dump(mode="json")
            if kind == Kind.SUBSCRIPTION:
                acknowledge_recheck(
                    db,
                    target.customer,
                    owner,
                    evidence.agreement_id,
                    identifier,
                    queries.maintenance_observation_order(db),
                )
            db.commit()
            return result
    except BillingRowLockBusy:
        raise PurchaseRefused("purchase_resolution_busy", 409) from None
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) == "55P03":
            raise PurchaseRefused("purchase_resolution_busy", 409) from None
        raise
