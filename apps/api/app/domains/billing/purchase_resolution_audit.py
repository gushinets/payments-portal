"""Exact terminal audit readers shared by first binding and inventory."""

from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.domains.billing.late_object_contracts import (
    LATE_CASE_SCHEMA,
    LATE_CASE_SCOPE,
    LATE_CLOSURE_SCHEMA,
    LATE_DISPROOF_SCHEMA,
)
from app.domains.billing.operator_cases import digest
from app.domains.billing.purchase_resolution_contracts import (
    AUDIT_REASON,
    AUDIT_SCHEMA,
    OBJECT_SCHEMA,
    OBJECT_SCOPE,
    PurchaseResolutionAudit,
    TerminalAgreement,
    TerminalSubscription,
)
from app.domains.purchases.contracts import PurchaseRefused
from app.infrastructure.persistence.billing_maintenance import lock_financial_object
from app.infrastructure.queries.billing_customers import BillingRowLockBusy
from app.infrastructure.queries.billing_operator import exact_cases
from app.infrastructure.queries.purchases import owned
from app.models import (
    ExternalCreateOperationKind as Kind,
    ExternalSubscription,
    ManualReviewCase,
    PurchaseIntentState as Intent,
)
from app.models.enums import ManualReviewCaseState as CaseState


def object_reference(account: str, kind: Kind, provider_id: str) -> str:
    return digest((account, kind.value, provider_id))


def _retired_objects(db: Session, references: tuple[str, ...]) -> bool:
    query = select(ManualReviewCase.review_case_id).where(
        ManualReviewCase.scope_reference.in_(references),
        or_(
            and_(
                ManualReviewCase.scope_kind == OBJECT_SCOPE, ManualReviewCase.evidence_schema_version == OBJECT_SCHEMA
            ),
            and_(
                ManualReviewCase.scope_kind == LATE_CASE_SCOPE,
                ManualReviewCase.evidence_schema_version == LATE_CASE_SCHEMA,
                ManualReviewCase.resolution_schema_version.is_distinct_from(LATE_DISPROOF_SCHEMA),
                or_(
                    ManualReviewCase.evidence_document["agreement_number_match_only"].as_boolean().is_not(True),
                    and_(
                        ManualReviewCase.case_state == CaseState.RESOLVED,
                        ManualReviewCase.resolution_schema_version == LATE_CLOSURE_SCHEMA,
                    ),
                ),
            ),
        ),
    )
    return db.scalar(query.limit(1)) is not None


def subscription_objects_retired(db: Session, subscription: ExternalSubscription) -> bool:
    account = subscription.external_billing_account_id
    return _retired_objects(
        db,
        (
            object_reference(account, Kind.SUBSCRIPTION, subscription.external_subscription_id),
            object_reference(account, Kind.AGREEMENT, subscription.external_agreement_id),
        ),
    )


def require_available_object(db: Session, account: str, kind: Kind, provider_id: str) -> None:
    try:
        lock_financial_object(db, account, kind, provider_id)
    except BillingRowLockBusy:
        raise PurchaseRefused("billing_busy", 503) from None
    if _retired_objects(db, (object_reference(account, kind, provider_id),)):
        raise PurchaseRefused("purchase_financial_object_retired", 409)


def purchase_audit(db: Session, purchase_id: UUID) -> PurchaseResolutionAudit | None:
    cases = exact_cases(db, "purchase_intent", str(purchase_id), AUDIT_SCHEMA)
    if not cases:
        return None
    case = cases[0]
    try:
        audit = PurchaseResolutionAudit.model_validate(case.resolution_document)
    except ValidationError:
        raise PurchaseRefused("purchase_resolution_history_unproven", 409) from None
    if (
        len(cases) != 1
        or case.reason_code != AUDIT_REASON
        or case.case_state != "resolved"
        or case.resolution_schema_version != AUDIT_SCHEMA
        or audit.result.review_case_id != case.review_case_id
        or audit.result.scope != audit.before.scope
        or audit.result.scope != audit.request.evidence.scope
        or audit.result.scope.purchase_id != purchase_id
        or audit.request_digest != digest((case.resolved_by_principal, audit.request.model_dump(mode="json")))
    ):
        raise PurchaseRefused("purchase_resolution_history_unproven", 409)
    return audit


def audited_terminal_subscription(db: Session, sub: ExternalSubscription) -> bool:
    purchase = owned(db, sub.user_id, sub.purchase_intent_id)
    if purchase is None or purchase.state != Intent.RESOLVED_EXTERNAL_TERMINAL:
        return False
    try:
        audit = purchase_audit(db, purchase.purchase_intent_id)
    except PurchaseRefused:
        return False  # Keep the ordinary local competitor when its audit is unproven.
    if audit is None or audit.result.state != Intent.RESOLVED_EXTERNAL_TERMINAL:
        return False
    scope = audit.result.scope
    original = audit.before.subscription
    agreement = audit.request.evidence.agreement
    subscription = audit.request.evidence.subscription
    return (
        original is not None
        and scope.account_id == sub.external_billing_account_id == purchase.external_billing_account_id
        and scope.customer_id == sub.customer_id == purchase.customer_id
        and scope.user_id == sub.user_id == purchase.user_id
        and scope.product_id == sub.product_id == purchase.product_id
        and scope.purchase_id == sub.purchase_intent_id
        and original.subscription_id == sub.subscription_id
        and isinstance(agreement, TerminalAgreement)
        and original.agreement_id == agreement.provider_object_id == sub.external_agreement_id
        and isinstance(subscription, TerminalSubscription)
        and subscription.agreement_id == sub.external_agreement_id
        and original.provider_id == subscription.provider_object_id == sub.external_subscription_id
    )
