"""Exact subscription rechecks retained by the customer inventory job."""

from datetime import datetime
from itertools import chain
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.domains.billing.contracts import CustomerOpen
from app.domains.billing.customers import lock_user
from app.domains.billing.financial_point import ProviderObjectId
from app.domains.billing.late_purchase_cases import (
    LATE_OBJECT_BLOCKED,
    LateOwner,
    closure_audit,
    has_open_subscription_case,
    late_owner,
    lock_late_object,
    late_scope_blocked as has_open_case,
    read_case,
)
from app.domains.billing.purchase_resolution_contracts import ExactTime, PositiveId, ResolutionModel, ResolutionScope
from app.domains.billing.late_object_contracts import (
    LATE_CASE_SCHEMA,
    LATE_CASE_SCOPE,
    LATE_DISPROOF_SCHEMA,
    LateClosureEvidence,
    LateRead,
    LateTerminalSubscription,
)
from app.domains.billing.purchase_resolution_audit import object_reference
from app.domains.billing.work_contracts import WorkClaim
from app.domains.identity.services.auth import as_utc
from app.domains.catalog.publication import SessionFactory
from app.domains.purchases import service
from app.domains.purchases.contracts import PurchaseInventoryIncomplete, PurchaseRefused
from app.domains.purchases.financial_points import lock_original_customer
from app.infrastructure.queries import billing_operator as queries, billing_work, purchases
from app.infrastructure.queries.billing_reconciliation import database_now
from app.models import (
    BillingWorkItem,
    BillingWorkKind,
    BillingWorkState,
    ExternalBillingCustomer,
    ExternalCreateOperationKind as Kind,
    ManualReviewCase,
    PurchaseIntent,
)
from app.models.enums import ManualReviewCaseState as CaseState

_PAYLOAD_FIELD = "late_subscription_rechecks"


class LateSubscriptionRecheck(ResolutionModel):
    scope: ResolutionScope
    audit_id: UUID
    agreement_id: ProviderObjectId
    subscription_id: ProviderObjectId
    listed_order: PositiveId | None = None
    checked_order: PositiveId | None = None
    relationship_proven: bool | None = None
    # Legacy payloads used database wall time or just a revision.
    listed_at: ExactTime | None = None
    checked_before: ExactTime | None = None
    revision: UUID | None = None

    @property
    def pair(self) -> tuple[int, int]:
        return int(self.subscription_id), int(self.agreement_id)

    @property
    def has_proven_relationship(self) -> bool:
        if self.relationship_proven is not None:
            return self.relationship_proven
        # Legacy acknowledgements required proof of the exact pair.
        return self.checked_order is not None or self.checked_before is not None

    @property
    def pending(self) -> bool:
        if self.checked_order is not None:
            return self.listed_order is not None and self.listed_order > self.checked_order
        if self.listed_order is not None:
            return True
        return self.checked_before is None or self.listed_at is not None and self.listed_at >= self.checked_before


_RECHECKS = TypeAdapter(tuple[LateSubscriptionRecheck, ...])


def _rechecks(row: BillingWorkItem | None) -> tuple[LateSubscriptionRecheck, ...]:
    if row is None:
        return ()
    try:
        rechecks = _RECHECKS.validate_python(row.payload_document.get(_PAYLOAD_FIELD, ()))
    except ValidationError:
        raise PurchaseRefused("purchase_late_case_history_unproven", 409) from None
    if len({item.pair for item in rechecks}) != len(rechecks) or any(
        row.coalescing_key != f"{item.scope.account_id}:{item.scope.customer_id}"
        or row.scope_reference != str(item.scope.customer_id)
        for item in rechecks
    ):
        raise PurchaseRefused("purchase_late_case_history_unproven", 409)
    return rechecks


def _job(db: Session, account: str, customer_id: UUID, *, lock: bool = False) -> BillingWorkItem | None:
    return billing_work.by_key(db, BillingWorkKind.CUSTOMER_INVENTORY, f"{account}:{customer_id}", lock=lock)


def pending_rechecks(factory: SessionFactory, customer: CustomerOpen) -> tuple[LateSubscriptionRecheck, ...]:
    with factory() as db:
        bound = db.get(ExternalBillingCustomer, customer.customer_id)
        if bound is None:
            return ()
        job = _job(db, bound.external_billing_account_id, bound.customer_id)
        return tuple(item for item in _rechecks(job) if item.pending)


def has_pending_rechecks(row: BillingWorkItem) -> bool:
    return any(item.pending for item in _rechecks(row))


def reviewed_late_relationship_owners(
    factory: SessionFactory, customer_id: UUID, candidates: set[tuple[str, str]]
) -> dict[tuple[Kind, str, str], LateOwner]:
    """Read point-backed subscription pairs and agreement identities, including audited closures."""
    if not candidates:
        return {}
    with factory() as db:
        customer = db.get(ExternalBillingCustomer, customer_id)
        if customer is None:
            return {}
        account, user_id = customer.external_billing_account_id, customer.user_id
        relationships = {(Kind.SUBSCRIPTION, sub, agreement) for sub, agreement in candidates} | {
            (Kind.AGREEMENT, agreement, agreement) for _, agreement in candidates
        }
        pairs = tuple(
            (object_reference(account, kind, provider_id), agreement) for kind, provider_id, agreement in relationships
        )
        query = queries.case_customer(
            queries.case_scope(LATE_CASE_SCOPE, LATE_CASE_SCHEMA), account, user_id, customer_id
        ).where(ManualReviewCase.resolution_schema_version.is_distinct_from(LATE_DISPROOF_SCHEMA))
        exact = db.scalars(queries.exact_relationship_cases(query, pairs))
        agreements = db.scalars(
            queries.subscription_cases_by_agreement(query, {agreement for _, agreement in candidates})
        )
        cases = {case.review_case_id: case for case in chain(exact, agreements)}
        owners: dict[tuple[Kind, str, str], LateOwner] = {}
        loaded: dict[UUID, LateOwner | None] = {}
        opened: set[tuple[Kind, str, str]] = set()
        for case in cases.values():
            evidence = read_case(case)
            key = (evidence.point.kind, evidence.point.provider_object_id, evidence.agreement_id)
            agreement_key = (Kind.AGREEMENT, evidence.agreement_id, evidence.agreement_id)
            attributed = {key, agreement_key} & relationships
            purchase_id = evidence.scope.purchase_id
            if purchase_id not in loaded:
                row = purchases.owned(db, user_id, purchase_id)
                loaded[purchase_id] = late_owner(db, row) if row is not None else None
            owner = loaded[purchase_id]
            if (
                owner is None
                or not attributed
                or (evidence.scope, evidence.purchase_audit_id) != (owner.scope, owner.audit_id)
                or any(owners.get(attribution, owner) != owner for attribution in attributed)
            ):
                raise PurchaseRefused("purchase_late_case_history_unproven", 409)
            if case.case_state == CaseState.RESOLVED:
                terminal = closure_audit(case, evidence).request.evidence
                if (
                    not isinstance(terminal, LateClosureEvidence)
                    or (terminal.point.kind, terminal.point.provider_object_id, terminal.point.provider_customer_id)
                    != (
                        evidence.point.kind,
                        evidence.point.provider_object_id,
                        owner.agreement.provider_customer_id,
                    )
                    or (
                        isinstance(terminal.point, LateTerminalSubscription)
                        and terminal.point.agreement_id != evidence.agreement_id
                    )
                ):
                    raise PurchaseRefused("purchase_late_case_history_unproven", 409)
            elif key in opened:
                raise PurchaseRefused("purchase_late_case_history_unproven", 409)
            else:
                opened.add(key)
            owners.update(dict.fromkeys(attributed, owner))
        return owners


def _save(job: BillingWorkItem, retained: dict[tuple[int, int], LateSubscriptionRecheck]) -> None:
    job.payload_document = {
        **job.payload_document,
        _PAYLOAD_FIELD: _RECHECKS.dump_python(tuple(retained.values()), mode="json", exclude_none=True),
    }


def _existing_job(db: Session, bound: ExternalBillingCustomer) -> BillingWorkItem:
    from app.domains.billing.background_recovery import hint_inventory

    job = _job(db, bound.external_billing_account_id, bound.customer_id, lock=True)
    if job is None:
        hint_inventory(db, bound)
        job = _job(db, bound.external_billing_account_id, bound.customer_id, lock=True)
        assert job is not None
    return job


def _require_same_owner(current: LateSubscriptionRecheck, scope: ResolutionScope, audit_id: UUID) -> None:
    if (current.scope, current.audit_id) != (scope, audit_id):
        raise PurchaseRefused("purchase_late_case_history_unproven", 409)


def register_rechecks(
    factory: SessionFactory, customer: CustomerOpen, *, pending: tuple[LateSubscriptionRecheck, ...]
) -> set[tuple[int, int]]:
    """A verified LIST can retain an ID even when its worker lost the claim."""
    from app.domains.billing.background_recovery import hint_inventory

    scope = pending[0].scope
    with factory() as db:
        lock_user(db, scope.user_id)
        row = purchases.owned(db, scope.user_id, scope.purchase_id)
        if row is None:
            raise PurchaseRefused("purchase_late_case_stale", 409)
        bound, _ = lock_original_customer(db, row, service._snapshot(db, row), customer)
        job = _existing_job(db, bound)
        retained = {item.pair: item for item in _rechecks(job)}
        wake = False
        for hint in pending:
            if (hint.scope.account_id, hint.scope.customer_id, hint.scope.user_id) != (
                bound.external_billing_account_id,
                bound.customer_id,
                bound.user_id,
            ) or hint.listed_order is None:
                raise PurchaseRefused("purchase_late_case_history_unproven", 409)
            current = retained.get(hint.pair)
            if current is not None:
                _require_same_owner(current, hint.scope, hint.audit_id)
                if hint.listed_order <= max(current.listed_order or 0, current.checked_order or 0):
                    continue
            if has_open_subscription_case(db, hint.scope, hint.subscription_id):
                continue
            retained[hint.pair] = hint.model_copy(
                update={
                    "checked_order": current.checked_order if current else None,
                    "relationship_proven": hint.has_proven_relationship
                    or bool(current and current.has_proven_relationship),
                }
            )
            wake |= current is None or not current.pending or not job.priority
        if wake and job.work_state != BillingWorkState.RUNNING:
            hint_inventory(db, bound)
        _save(job, retained)
        db.commit()
        return {hint.pair for hint in pending if hint.pair in retained and retained[hint.pair].pending}


def acknowledge_recheck(
    db: Session,
    bound: ExternalBillingCustomer,
    owner: LateOwner,
    agreement_id: str,
    subscription_id: str,
    order: int,
    *,
    relationship_proven: bool = True,
    disproof_verified: bool = False,
) -> bool:
    """Cover LISTs through this exact read under the business locks."""
    job = _existing_job(db, bound)
    retained = {item.pair: item for item in _rechecks(job)}
    proof = LateSubscriptionRecheck(
        scope=owner.scope,
        audit_id=owner.audit_id,
        agreement_id=agreement_id,
        subscription_id=subscription_id,
        checked_order=order,
        relationship_proven=relationship_proven,
    )
    current = retained.get(proof.pair)
    if not (relationship_proven or disproof_verified) and (current is None or current.has_proven_relationship):
        return False
    if current is not None:
        _require_same_owner(current, owner.scope, owner.audit_id)
        proof = current.model_copy(
            update={
                "checked_order": max(order, current.checked_order or 0),
                "relationship_proven": relationship_proven,
            }
        )
    # Keep the covering stamp even if an earlier LIST has not published its ID yet.
    retained[proof.pair] = proof
    _save(job, retained)
    return True


def dismiss_agreement_rechecks(
    db: Session, bound: ExternalBillingCustomer, owner: LateOwner, agreement_id: str, order: int
) -> None:
    job = _job(db, owner.scope.account_id, bound.customer_id, lock=True)
    if job is None:
        return
    retained = {item.pair: item for item in _rechecks(job)}
    audited_subscription = owner.subscription.provider_object_id if owner.subscription is not None else None
    candidates = {
        object_reference(owner.scope.account_id, Kind.SUBSCRIPTION, item.subscription_id): item
        for item in retained.values()
        if item.pending
        and item.scope == owner.scope
        and item.audit_id == owner.audit_id
        and item.agreement_id == agreement_id
        and item.subscription_id != audited_subscription
    }
    if not candidates:
        return
    query = queries.case_customer(
        queries.case_scope(LATE_CASE_SCOPE, LATE_CASE_SCHEMA),
        owner.scope.account_id,
        owner.scope.user_id,
        owner.scope.customer_id,
    ).where(ManualReviewCase.resolution_schema_version.is_distinct_from(LATE_DISPROOF_SCHEMA))
    reviewed = {
        case.scope_reference
        for case in db.scalars(
            queries.exact_relationship_cases(query, tuple((ref, agreement_id) for ref in candidates))
        )
        if read_case(case).scope == owner.scope
    }
    for reference, item in candidates.items():
        if reference not in reviewed:
            retained[item.pair] = item.model_copy(update={"checked_order": order, "relationship_proven": False})
    _save(job, retained)


def acknowledge_point_recheck(
    factory: SessionFactory,
    customer: CustomerOpen,
    owner: LateOwner,
    agreement_id: str,
    subscription_id: str,
    read: LateRead,
    point_at: datetime,
    work_claim: WorkClaim | None,
    *,
    relationship_proven: bool = True,
) -> bool:
    from app.domains.billing.work import verify_claim

    scope = owner.scope
    if read.recheck_order is None:
        return False
    with factory() as db:
        lock_user(db, scope.user_id)
        bound = lock_late_object(db, owner, customer, Kind.SUBSCRIPTION, subscription_id)
        if read.object_reference != object_reference(
            scope.account_id, Kind.SUBSCRIPTION, subscription_id
        ) or not owner.resolved_at <= read.started_at <= point_at <= as_utc(database_now(db)):
            raise PurchaseRefused("purchase_late_case_stale", 409)
        if work_claim is not None:
            job = verify_claim(db, work_claim)
            if (
                job.work_kind != BillingWorkKind.CUSTOMER_INVENTORY
                or job.coalescing_key != f"{scope.account_id}:{scope.customer_id}"
                or job.enqueue_generation != work_claim.generation
                or not work_claim.started_at <= read.started_at <= point_at < work_claim.expires_at
            ):
                raise PurchaseRefused("billing_work_stale", 409)
        acknowledged = acknowledge_recheck(
            db, bound, owner, agreement_id, subscription_id, read.recheck_order, relationship_proven=relationship_proven
        )
        db.commit()
        return acknowledged


def _pending_scope(db: Session, account: str, customer_id: UUID, product: str) -> bool:
    return any(item.scope.product_id == product and item.pending for item in _rechecks(_job(db, account, customer_id)))


def late_scope_blocked(db: Session, account: str, user: UUID, customer: UUID, product: str) -> bool:
    return has_open_case(db, account, user, customer, product) or _pending_scope(db, account, customer, product)


def require_no_open_late_case(db: Session, row: PurchaseIntent) -> None:
    if has_open_case(db, row.external_billing_account_id, row.user_id, row.customer_id, row.product_id):
        raise PurchaseRefused(LATE_OBJECT_BLOCKED, 409)


def require_clear_late_scope(db: Session, row: PurchaseIntent) -> None:
    require_no_open_late_case(db, row)
    if _pending_scope(db, row.external_billing_account_id, row.customer_id, row.product_id):
        raise PurchaseInventoryIncomplete()
