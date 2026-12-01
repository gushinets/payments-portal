"""Scoped late-object evidence, read witnesses and admission guards."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import DateTime, Select, cast, func, select, true
from sqlalchemy.orm import Session

from app.core.settings import Settings
from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.customer_scope import connection_account
from app.domains.billing.customers import lock_user
from app.domains.billing.financial_point import FinancialPoint, ProviderObjectId
from app.domains.billing.late_object_contracts import (
    LATE_CASE_REASON,
    LATE_CASE_SCHEMA,
    LATE_CASE_SCOPE,
    LATE_CLOSURE_SCHEMA,
    LateCaseEvidence,
    LateCaseInspection,
    LateClosureAudit,
    LateRead,
    LateTerminalSubscription,
)
from app.domains.billing.operator_cases import case_digest, digest
from app.domains.billing.purchase_resolution_audit import object_reference, purchase_audit
from app.domains.billing.purchase_resolution_contracts import (
    OBJECT_SCHEMA,
    OBJECT_SCOPE,
    ResolutionScope,
    RetiredObject,
    TerminalAgreement,
    TerminalSubscription,
)
from app.domains.billing.reconciliation_contracts import ReconciliationSubject
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.identity.services.auth import as_utc
from app.domains.purchases import service
from app.domains.purchases.contracts import PurchaseRefused
from app.domains.purchases.financial_points import (
    FinancialRecoverySubject,
    lock_financial_recovery_source,
    lock_original_customer,
)
from app.infrastructure.persistence.billing_maintenance import lock_financial_object
from app.infrastructure.queries import billing_operator as queries, purchases
from app.infrastructure.queries.billing_customers import BillingRowLockBusy
from app.infrastructure.queries.billing_reconciliation import database_clock, database_now
from app.models import (
    BillingWorkKind,
    ExternalBillingCustomer,
    ExternalCreateOperationKind as Kind,
    ManualReviewCase,
    PurchaseIntent,
)
from app.models.enums import ManualReviewCaseState as CaseState, RESOLVED_PURCHASE_STATES

LATE_OBJECT_BLOCKED = "purchase_late_object_review_required"
PROVIDER_OBJECT_ID = TypeAdapter(ProviderObjectId)


@dataclass(frozen=True)
class LateOwner:
    scope: ResolutionScope
    audit_id: UUID
    resolved_at: datetime
    agreement: TerminalAgreement
    subscription: TerminalSubscription | None


def late_owner(db: Session, row: PurchaseIntent, *, lock: bool = False) -> LateOwner | None:
    if row.state not in RESOLVED_PURCHASE_STATES:
        return None
    audit = purchase_audit(db, row.purchase_intent_id)
    if audit is None:
        return None
    scope = ResolutionScope(
        account_id=row.external_billing_account_id,
        customer_id=row.customer_id,
        user_id=row.user_id,
        product_id=row.product_id,
        purchase_id=row.purchase_intent_id,
    )
    agreement = audit.request.evidence.agreement
    subscription = audit.request.evidence.subscription
    operations = purchases.operations(db, row.purchase_intent_id, lock=lock)
    if (
        audit.result.state != row.state
        or audit.result.scope != scope
        or len(operations) != 2
        or tuple(op.send_fence for op in operations) != audit.operation_fences
        or tuple(op.create_operation_id for op in operations) != (agreement.operation_id, subscription.operation_id)
    ):
        raise PurchaseRefused("purchase_resolution_history_unproven", 409)
    if isinstance(agreement, TerminalAgreement):
        return LateOwner(
            scope,
            audit.result.review_case_id,
            audit.result.resolved_at,
            agreement,
            subscription if isinstance(subscription, TerminalSubscription) else None,
        )
    return None


def late_original(
    factory: SessionFactory, configuration: Settings, user_id: UUID, purchase_id: UUID
) -> LateOwner | None:
    with factory() as db:
        row = purchases.owned(db, user_id, purchase_id)
        if row is None or row.external_billing_account_id != connection_account(db, configuration):
            return None
        return late_owner(db, row)


def reviewed_subscription_ids(factory: SessionFactory, owner: LateOwner, *, limit: int) -> tuple[str, ...]:
    with factory() as db:
        scope = owner.scope
        query = queries.case_customer(
            queries.case_scope(LATE_CASE_SCOPE, LATE_CASE_SCHEMA), scope.account_id, scope.user_id, scope.customer_id
        )
        doc = ManualReviewCase.evidence_document
        identity = doc["point"]["provider_object_id"].as_string()
        ids = tuple(
            db.scalars(
                query.where(
                    doc["scope"]["purchase_id"].as_string() == str(scope.purchase_id),
                    doc["purchase_audit_id"].as_string() == str(owner.audit_id),
                    doc["point"]["kind"].as_string() == Kind.SUBSCRIPTION,
                )
                .with_only_columns(identity)
                .distinct()
                .order_by(identity)
                .limit(limit)
            )
        )
        try:
            return tuple(PROVIDER_OBJECT_ID.validate_python(provider_id) for provider_id in ids)
        except ValidationError:
            raise PurchaseRefused("purchase_late_case_history_unproven", 409) from None


def late_owners(
    factory: SessionFactory,
    customer_id: UUID,
    identities: set[tuple[Kind, str]],
) -> dict[tuple[Kind, str], LateOwner]:
    if not identities:
        return {}
    with factory() as db:
        customer = db.get(ExternalBillingCustomer, customer_id)
        if customer is None:
            return {}
        account, user_id = customer.external_billing_account_id, customer.user_id
        refs = {object_reference(account, kind, provider_id) for kind, provider_id in identities}
        query = queries.case_customer(
            queries.case_scope(OBJECT_SCOPE, OBJECT_SCHEMA, references=refs), account, user_id, customer_id
        )
        owners = {}
        loaded: dict[UUID, LateOwner | None] = {}
        for case in db.scalars(query.limit(len(refs) + 1)):
            try:
                marker = RetiredObject.model_validate(case.evidence_document)
            except ValidationError:
                raise PurchaseRefused("purchase_resolution_history_unproven", 409) from None
            key = (marker.kind, marker.provider_object_id)
            if key not in identities or key in owners:
                raise PurchaseRefused("purchase_resolution_history_unproven", 409)
            if marker.scope.purchase_id not in loaded:
                row = purchases.owned(db, user_id, marker.scope.purchase_id)
                loaded[marker.scope.purchase_id] = late_owner(db, row) if row is not None else None
            owner = loaded[marker.scope.purchase_id]
            proof = (owner.agreement if marker.kind == Kind.AGREEMENT else owner.subscription) if owner else None
            if (
                owner is None
                or (marker.scope, marker.audit_id) != (owner.scope, owner.audit_id)
                or case.scope_reference != object_reference(account, *key)
                or proof is None
                or proof.provider_object_id != marker.provider_object_id
            ):
                raise PurchaseRefused("purchase_resolution_history_unproven", 409)
            owners[key] = owner
        return owners


def late_owner_by_agreement_number(
    factory: SessionFactory, customer_id: UUID, agreement_id: str, number: str
) -> LateOwner | None:
    if len(number) > 100:
        return None
    with factory() as db:
        customer = db.get(ExternalBillingCustomer, customer_id)
        if customer is None:
            return None
        rows = queries.completed_by_agreement_number(
            db, customer.external_billing_account_id, customer.user_id, customer_id, number
        )
        if len(rows) > 1:
            raise PurchaseRefused("purchase_resolution_history_unproven", 409)
        owner = late_owner(db, rows[0]) if rows else None
        if owner is not None and owner.agreement.provider_object_id == agreement_id:
            return owner
        return None


def read_case(case: ManualReviewCase) -> LateCaseEvidence:
    try:
        evidence = LateCaseEvidence.model_validate(case.evidence_document)
    except ValidationError:
        raise PurchaseRefused("purchase_late_case_history_unproven", 409) from None
    if (
        case.scope_kind != LATE_CASE_SCOPE
        or case.reason_code != LATE_CASE_REASON
        or case.evidence_schema_version != LATE_CASE_SCHEMA
        or case.scope_reference
        != object_reference(evidence.scope.account_id, evidence.point.kind, evidence.point.provider_object_id)
    ):
        raise PurchaseRefused("purchase_late_case_history_unproven", 409)
    return evidence


def known_late_subscription_pairs(
    factory: SessionFactory, candidates: dict[tuple[str, str], LateOwner]
) -> set[tuple[str, str]]:
    """Match listed relationships to exact case history, including audited closures."""
    if not candidates:
        return set()
    scope = next(iter(candidates.values())).scope
    pairs = tuple(
        (object_reference(scope.account_id, Kind.SUBSCRIPTION, provider_id), agreement_id)
        for provider_id, agreement_id in candidates
    )
    scoped = queries.case_scope(LATE_CASE_SCOPE, LATE_CASE_SCHEMA, references=tuple(ref for ref, _ in pairs))
    scoped = queries.case_customer(scoped, scope.account_id, scope.user_id, scope.customer_id)
    confirmed: set[tuple[str, str]] = set()
    opened: set[tuple[str, str]] = set()
    with factory() as db:
        for case in db.scalars(queries.exact_relationship_cases(scoped, pairs)):
            evidence = read_case(case)
            pair = (evidence.point.provider_object_id, evidence.agreement_id)
            owner = candidates.get(pair)
            if owner is None or (evidence.scope, evidence.purchase_audit_id) != (owner.scope, owner.audit_id):
                raise PurchaseRefused("purchase_late_case_history_unproven", 409)
            if case.case_state == CaseState.RESOLVED:
                terminal = closure_audit(case, evidence).request.evidence.point
                if not isinstance(terminal, LateTerminalSubscription) or (
                    terminal.provider_object_id,
                    terminal.agreement_id,
                    terminal.provider_customer_id,
                ) != (*pair, owner.agreement.provider_customer_id):
                    raise PurchaseRefused("purchase_late_case_history_unproven", 409)
            elif pair in opened:
                raise PurchaseRefused("purchase_late_case_history_unproven", 409)
            else:
                opened.add(pair)
            confirmed.add(pair)
    return confirmed


def closure_audit(case: ManualReviewCase, evidence: LateCaseEvidence) -> LateClosureAudit:
    try:
        audit = LateClosureAudit.model_validate(case.resolution_document)
    except ValidationError:
        raise PurchaseRefused("purchase_late_case_history_unproven", 409) from None
    if (
        case.case_state != CaseState.RESOLVED
        or case.resolution_schema_version != LATE_CLOSURE_SCHEMA
        or case.resolved_at != audit.result.closed_at
        or audit.result.case_id != case.review_case_id
        or audit.request.case_id != case.review_case_id
        or audit.request.evidence.case_id != case.review_case_id
        or audit.request.evidence.scope != evidence.scope
        or audit.request.purchase_id != evidence.scope.purchase_id
        or audit.request.user_id != evidence.scope.user_id
        or audit.result.scope != evidence.scope
        or audit.result.point != evidence.point
        or audit.before != evidence
        or audit.request_digest != digest((case.resolved_by_principal, audit.request.model_dump(mode="json")))
    ):
        raise PurchaseRefused("purchase_late_case_history_unproven", 409)
    return audit


def _object_cases(reference: str) -> Select[tuple[ManualReviewCase]]:
    return queries.case_scope(LATE_CASE_SCOPE, LATE_CASE_SCHEMA, references=(reference,))


def latest_late_point_at(db: Session, reference: str) -> datetime | None:
    time = cast(ManualReviewCase.evidence_document["latest_point_at"].as_string(), DateTime(timezone=True))
    case = db.scalar(_object_cases(reference).order_by(time.desc(), ManualReviewCase.review_case_id).limit(1))
    return read_case(case).latest_point_at if case is not None else None


def _scoped_object_cases(reference: str, purchase_id: UUID) -> Select[tuple[ManualReviewCase]]:
    return _object_cases(reference).where(
        ManualReviewCase.evidence_document["scope"]["purchase_id"].as_string() == str(purchase_id)
    )


def _latest_closure(db: Session, reference: str, purchase_id: UUID) -> ManualReviewCase | None:
    query = _scoped_object_cases(reference, purchase_id).where(ManualReviewCase.case_state == CaseState.RESOLVED)
    return db.scalar(query.order_by(queries.closure_order(), ManualReviewCase.review_case_id).limit(1))


def start_late_read(factory: SessionFactory, account: str, kind: Kind, provider_id: str, customer_id: UUID) -> LateRead:
    # A canonical GET may reveal its historical purchase only after dispatch.
    # Snapshot just the latest closure for each possible scope of this exact ID.
    reference = object_reference(account, kind, provider_id)
    scope = ManualReviewCase.evidence_document["scope"]
    purchase_id = scope["purchase_id"].as_string()
    ranked = (
        _object_cases(reference)
        .where(ManualReviewCase.case_state == CaseState.RESOLVED, scope["customer_id"].as_string() == str(customer_id))
        .with_only_columns(
            purchase_id.label("purchase_id"),
            ManualReviewCase.review_case_id,
            func.row_number()
            .over(
                partition_by=purchase_id,
                order_by=(queries.closure_order(), ManualReviewCase.review_case_id),
            )
            .label("rank"),
        )
        .subquery()
    )
    closed = select(ranked.c.purchase_id, ranked.c.review_case_id).where(ranked.c.rank == 1).limit(101).subquery()
    with factory() as db:
        clock = select(database_clock(db).label("started_at")).cte()
        rows = db.execute(
            select(clock.c.started_at, closed.c.purchase_id, closed.c.review_case_id).select_from(
                clock.outerjoin(closed, true())
            )
        ).all()
        if len(rows) > 100:
            raise PurchaseRefused("purchase_late_case_history_unproven", 409)
        try:
            closures = {UUID(purchase): case for _, purchase, case in rows if case is not None}
        except (AttributeError, TypeError, ValueError):
            raise PurchaseRefused("purchase_late_case_history_unproven", 409) from None
        return LateRead(reference, as_utc(rows[0].started_at), closures)


def _product_cases(account: str, user: UUID, customer: UUID, product: str) -> Select[tuple[ManualReviewCase]]:
    query = queries.case_customer(queries.case_scope(LATE_CASE_SCOPE, LATE_CASE_SCHEMA), account, user, customer)
    return query.where(
        ManualReviewCase.case_state == CaseState.OPEN,
        ManualReviewCase.evidence_document["scope"]["product_id"].as_string() == product,
    )


def inspect_late_cases(
    db: Session, account: str, user: UUID, customer: UUID, product: str
) -> tuple[LateCaseInspection, ...]:
    query = _product_cases(account, user, customer, product)
    cases = list(db.scalars(query.order_by(ManualReviewCase.created_at, ManualReviewCase.review_case_id).limit(101)))
    if len(cases) > 100:
        raise PurchaseRefused("purchase_late_case_history_unproven", 409)
    return tuple(
        LateCaseInspection(
            case_id=case.review_case_id, expected_case_digest=case_digest(case), evidence=read_case(case)
        )
        for case in cases
    )


def late_scope_blocked(db: Session, account: str, user: UUID, customer: UUID, product: str) -> bool:
    query = _product_cases(account, user, customer, product)
    return db.scalar(query.with_only_columns(ManualReviewCase.review_case_id).limit(1)) is not None


def require_clear_late_scope(db: Session, row: PurchaseIntent) -> None:
    if late_scope_blocked(db, row.external_billing_account_id, row.user_id, row.customer_id, row.product_id):
        raise PurchaseRefused(LATE_OBJECT_BLOCKED, 409)


def record_late_point(
    factory: SessionFactory,
    owner: LateOwner,
    customer: CustomerOpen,
    read: LateRead,
    point: FinancialPoint,
    *,
    observed_agreement_id: str,
    source: ReconciliationSubject | FinancialRecoverySubject | None = None,
    work_claim: WorkClaim | None = None,
) -> None:
    from app.domains.billing.reconciliation_evidence import lock_reconciliation
    from app.domains.billing.work import verify_claim

    scope = owner.scope
    if observed_agreement_id != owner.agreement.provider_object_id or (
        point.kind == Kind.AGREEMENT and point.provider_object_id != observed_agreement_id
    ):
        raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
    reference = object_reference(scope.account_id, point.kind, point.provider_object_id)
    if reference != read.object_reference:
        raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
    try:
        with factory() as db:
            lock_user(db, scope.user_id)
            if (
                work_claim is not None
                and not work_claim.started_at <= read.started_at <= point.point_read_at < work_claim.expires_at
            ):
                raise PurchaseRefused("billing_work_stale", 409)
            if isinstance(source, FinancialRecoverySubject):
                lock_financial_recovery_source(db, source, scope, work_claim)
            elif source is not None:
                if (
                    source.customer != customer
                    or source.purchase.account_id != scope.account_id
                    or source.purchase.user_id != scope.user_id
                    or (point.kind == Kind.SUBSCRIPTION and source.provider_subscription_id != point.provider_object_id)
                ):
                    raise PurchaseRefused("purchase_late_case_stale", 409)
                target = lock_reconciliation(db, source, read.started_at, point.point_read_at, work_claim)
                if work_claim is not None and (
                    target.queue_row is None or target.queue_row.enqueue_generation != work_claim.generation
                ):
                    raise PurchaseRefused("billing_work_stale", 409)
            elif work_claim is not None:
                work = verify_claim(db, work_claim)
                if (
                    work_claim.kind != BillingWorkKind.CUSTOMER_INVENTORY
                    or work_claim.reference != str(scope.customer_id)
                    or work.coalescing_key != f"{scope.account_id}:{scope.customer_id}"
                    or work.enqueue_generation != work_claim.generation
                ):
                    raise PurchaseRefused("billing_work_stale", 409)
            row = purchases.owned(db, scope.user_id, scope.purchase_id, lock=True)
            if row is None or late_owner(db, row, lock=True) != owner:
                raise PurchaseRefused("purchase_late_case_stale", 409)
            purchase = service._snapshot(db, row)
            if purchase.held or customer.provider_id != owner.agreement.provider_customer_id:
                raise PurchaseRefused("purchase_late_case_stale", 409)
            lock_original_customer(db, row, purchase, customer)
            lock_financial_object(db, scope.account_id, point.kind, point.provider_object_id)
            now = as_utc(database_now(db))
            if queries.financial_object_owned_by_other_customer(
                db, scope.account_id, point.kind, point.provider_object_id, scope.customer_id
            ):
                raise PurchaseRefused("purchase_late_case_scope_mismatch", 409)
            if not owner.resolved_at <= read.started_at <= point.point_read_at <= now:
                raise PurchaseRefused("purchase_late_case_stale", 409)
            closed = _latest_closure(db, reference, scope.purchase_id)
            if (closed.review_case_id if closed else None) != read.committed_closures.get(scope.purchase_id):
                return  # The point did not start after the latest closure committed.
            if closed is not None:
                closed_evidence = read_case(closed)
                audit = closure_audit(closed, closed_evidence)
                if (closed_evidence.scope, closed_evidence.agreement_id) != (scope, owner.agreement.provider_object_id):
                    raise PurchaseRefused("purchase_late_case_history_unproven", 409)
                terminal = audit.request.evidence.point
                if read.started_at <= max(terminal.point_read_at, terminal.confirmation.confirmed_at):
                    return
            cases = list(
                db.scalars(
                    _scoped_object_cases(reference, scope.purchase_id)
                    .where(ManualReviewCase.case_state == CaseState.OPEN)
                    .limit(2)
                )
            )
            if cases:
                current = read_case(cases[0])
                if len(cases) != 1 or (current.scope, current.purchase_audit_id, current.agreement_id) != (
                    scope,
                    owner.audit_id,
                    owner.agreement.provider_object_id,
                ):
                    raise PurchaseRefused("purchase_late_case_history_unproven", 409)
                if point.point_read_at > current.latest_point_at:
                    cases[0].evidence_document = current.model_copy(
                        update={"latest_point_at": point.point_read_at}
                    ).model_dump(mode="json")
            else:
                evidence = LateCaseEvidence(
                    scope=scope,
                    purchase_audit_id=owner.audit_id,
                    agreement_id=owner.agreement.provider_object_id,
                    point=point,
                    latest_point_at=point.point_read_at,
                )
                db.add(
                    ManualReviewCase(
                        reason_code=LATE_CASE_REASON,
                        scope_kind=LATE_CASE_SCOPE,
                        scope_reference=reference,
                        evidence_schema_version=LATE_CASE_SCHEMA,
                        evidence_document=evidence.model_dump(mode="json"),
                        case_state=CaseState.OPEN,
                    )
                )
            db.commit()
    except BillingRowLockBusy:
        raise PurchaseRefused("billing_busy", 503) from None
