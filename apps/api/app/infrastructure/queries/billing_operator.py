"""Bounded local evidence reads and review locks for privileged operations."""

from collections.abc import Collection, Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, DateTime, Select, Text, and_, cast, func, null, or_, select, true, tuple_
from sqlalchemy.engine import Row, ScalarResult
from sqlalchemy.orm import Session

from app.infrastructure.queries.billing_reconciliation import database_clock
from app.models.enums import ManualReviewCaseState as CaseState, RESOLVED_PURCHASE_STATES
from app.models import (
    BillingProductAccessScope,
    BillingStateObservation,
    BillingWorkItem,
    BillingWorkKind,
    BillingWorkScope,
    ExternalBillingCustomer,
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalSubscription,
    ManualReviewCase,
    PurchaseIntent,
    PurchaseIntentState,
)


def review(db: Session, case_id: UUID, *, lock: bool = False) -> ManualReviewCase | None:
    query = select(ManualReviewCase).where(ManualReviewCase.review_case_id == case_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return db.scalar(query)


def reviews(
    db: Session,
    purchase_id: UUID,
    customer_id: UUID,
    subscription_id: UUID | None,
    *,
    open_only: bool = False,
    lock: bool = False,
    include_paid_diagnostics: bool = False,
) -> list[ManualReviewCase]:
    operations = select(ExternalCreateOperation.create_operation_id).where(
        (ExternalCreateOperation.purchase_intent_id == purchase_id)
        | (
            (ExternalCreateOperation.customer_id == customer_id)
            & (ExternalCreateOperation.purchase_intent_id.is_(None))
        )
    )
    scopes = [
        and_(
            ManualReviewCase.scope_kind == "create_operation",
            ManualReviewCase.scope_reference.in_(select(cast(operations.subquery().c.create_operation_id, Text))),
        ),
        and_(ManualReviewCase.scope_kind == "subscription", ManualReviewCase.scope_reference == str(subscription_id)),
        and_(ManualReviewCase.scope_kind == "purchase_intent", ManualReviewCase.scope_reference == str(purchase_id)),
    ]
    if include_paid_diagnostics:
        access_scopes = (
            select(cast(BillingProductAccessScope.access_scope_id, Text))
            .join(
                PurchaseIntent,
                (PurchaseIntent.user_id == BillingProductAccessScope.user_id)
                & (PurchaseIntent.product_id == BillingProductAccessScope.product_id),
            )
            .where(PurchaseIntent.purchase_intent_id == purchase_id)
        )
        scopes.append(
            and_(
                ManualReviewCase.scope_kind == "product_competitor",
                ManualReviewCase.scope_reference.in_(access_scopes),
            )
        )
        if subscription_id is not None:
            scopes.append(
                and_(
                    ManualReviewCase.scope_kind == "subscription_metric",
                    ManualReviewCase.scope_reference.startswith(f"{subscription_id}:", autoescape=True),
                )
            )
    # Diagnostic visibility does not authorize either scope for resolution.
    # validate_case keeps the original exact purchase/operation/subscription set.
    query = select(ManualReviewCase).where(or_(*scopes))
    if open_only:
        query = query.where(ManualReviewCase.case_state == "open")
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return list(
        db.scalars(query.order_by(ManualReviewCase.created_at.desc(), ManualReviewCase.review_case_id).limit(101))
    )


def subscription(db: Session, purchase_id: UUID) -> ExternalSubscription | None:
    return db.scalar(select(ExternalSubscription).where(ExternalSubscription.purchase_intent_id == purchase_id))


def observations(db: Session, subscription_id: UUID) -> list[BillingStateObservation]:
    return list(
        db.scalars(
            select(BillingStateObservation)
            .where(BillingStateObservation.subscription_id == subscription_id)
            .order_by(BillingStateObservation.created_at.desc(), BillingStateObservation.observation_id)
            .limit(20)
        )
    )


def work(db: Session, references: tuple[str, ...]) -> list[BillingWorkItem]:
    return list(
        db.scalars(
            select(BillingWorkItem)
            .where(BillingWorkItem.scope_reference.in_(references))
            .order_by(BillingWorkItem.work_item_id)
            .limit(101)
        )
    )


def exact_cases(db: Session, scope_kind: str, reference: str, schema: str) -> list[ManualReviewCase]:
    return list(
        db.scalars(
            select(ManualReviewCase)
            .where(
                ManualReviewCase.scope_kind == scope_kind,
                ManualReviewCase.scope_reference == reference,
                ManualReviewCase.evidence_schema_version == schema,
            )
            .limit(2)
        )
    )


def case_scope(
    scope_kind: str, schema: str, *, references: Collection[str] | None = None
) -> Select[tuple[ManualReviewCase]]:
    query = select(ManualReviewCase).where(
        ManualReviewCase.scope_kind == scope_kind,
        ManualReviewCase.evidence_schema_version == schema,
    )
    if references is not None:
        query = query.where(ManualReviewCase.scope_reference.in_(references))
    return query


def case_customer(
    query: Select[tuple[ManualReviewCase]], account: str, user_id: UUID, customer_id: UUID
) -> Select[tuple[ManualReviewCase]]:
    scope = ManualReviewCase.evidence_document["scope"]
    return query.where(
        scope["account_id"].as_string() == account,
        scope["user_id"].as_string() == str(user_id),
        scope["customer_id"].as_string() == str(customer_id),
    )


def closure_order() -> ColumnElement[datetime]:
    # A new case's first point follows the prior terminal proof, which follows
    # the prior case's live point. This order survives corrections to the DB clock.
    first_point = ManualReviewCase.evidence_document["point"]["point_read_at"].as_string()
    return cast(first_point, DateTime(timezone=True)).desc()


def reviewed_late_relationships(
    db: Session, query: Select[tuple[ManualReviewCase]], purchase_id: UUID, audit_id: UUID, limit: int
) -> tuple[tuple[str, str, str], ...]:
    doc = ManualReviewCase.evidence_document
    agreement_id = doc["agreement_id"].as_string()
    kind = doc["point"]["kind"].as_string()
    object_id = doc["point"]["provider_object_id"].as_string()
    rows = db.execute(
        query.where(
            doc["scope"]["purchase_id"].as_string() == str(purchase_id),
            doc["purchase_audit_id"].as_string() == str(audit_id),
            kind.in_((Kind.AGREEMENT, Kind.SUBSCRIPTION)),
        )
        .with_only_columns(kind, agreement_id, object_id)
        .distinct()
        .order_by(agreement_id, object_id)
        .limit(limit)
    )
    return tuple((kind, agreement_id, object_id) for kind, agreement_id, object_id in rows)


def observation_order(db: Session, ordered: bool) -> ColumnElement[str | None]:
    # Terminal maintenance is PostgreSQL-only. xid8 orders observation boundaries
    # across connections, including transactions that later commit in reverse order.
    return cast(func.pg_current_xact_id(), Text) if ordered and db.get_bind().dialect.name == "postgresql" else null()


def maintenance_observation_order(db: Session) -> int:
    return int(db.scalar(select(func.pg_current_xact_id())))


def closure_witness(
    db: Session, cases: Select[tuple[ManualReviewCase]], customer_id: UUID, *, ordered: bool
) -> Sequence[Row[tuple[datetime, str | None, str | None, UUID | None]]]:
    scope = ManualReviewCase.evidence_document["scope"]
    purchase_id = scope["purchase_id"].as_string()
    ranked = (
        cases.where(
            ManualReviewCase.case_state == CaseState.RESOLVED, scope["customer_id"].as_string() == str(customer_id)
        )
        .with_only_columns(
            purchase_id.label("purchase_id"),
            ManualReviewCase.review_case_id,
            func.row_number()
            .over(
                partition_by=purchase_id,
                order_by=(closure_order(), ManualReviewCase.review_case_id),
            )
            .label("rank"),
        )
        .subquery()
    )
    closed = select(ranked.c.purchase_id, ranked.c.review_case_id).where(ranked.c.rank == 1).limit(101).subquery()
    clock = select(
        database_clock(db).label("started_at"), observation_order(db, ordered).label("observation_order")
    ).cte()
    return db.execute(
        select(
            clock.c.started_at, clock.c.observation_order, closed.c.purchase_id, closed.c.review_case_id
        ).select_from(clock.outerjoin(closed, true()))
    ).all()


def exact_relationship_cases(
    scoped: Select[tuple[ManualReviewCase]], pairs: tuple[tuple[str, str], ...]
) -> Select[tuple[ManualReviewCase]]:
    """Read the latest closure and up to two open cases per requested relationship."""
    reference = ManualReviewCase.scope_reference
    agreement = ManualReviewCase.evidence_document["agreement_id"].as_string()
    state = ManualReviewCase.case_state
    ranked = (
        scoped.where(tuple_(reference, agreement).in_(pairs), state.in_((CaseState.OPEN, CaseState.RESOLVED)))
        .with_only_columns(
            ManualReviewCase.review_case_id,
            state,
            func.row_number()
            .over(
                partition_by=(reference, agreement, state), order_by=(closure_order(), ManualReviewCase.review_case_id)
            )
            .label("position"),
        )
        .subquery()
    )
    return (
        select(ManualReviewCase)
        .join(ranked, ManualReviewCase.review_case_id == ranked.c.review_case_id)
        .where((ranked.c.position == 1) | ((ranked.c.case_state == CaseState.OPEN) & (ranked.c.position == 2)))
    )


def subscription_cases_by_agreement(
    scoped: Select[tuple[ManualReviewCase]], agreement_ids: set[str]
) -> Select[tuple[ManualReviewCase]]:
    """Bound the evidence read while preserving conflicting agreement owners."""
    doc = ManualReviewCase.evidence_document
    agreement = doc["agreement_id"].as_string()
    purchase = doc["scope"]["purchase_id"].as_string()
    audit = doc["purchase_audit_id"].as_string()
    ranked = (
        scoped.where(
            agreement.in_(agreement_ids),
            doc["point"]["kind"].as_string() == Kind.SUBSCRIPTION,
            ManualReviewCase.case_state.in_((CaseState.OPEN, CaseState.RESOLVED)),
        )
        .with_only_columns(
            ManualReviewCase.review_case_id,
            func.row_number()
            .over(
                partition_by=(agreement, purchase, audit), order_by=(closure_order(), ManualReviewCase.review_case_id)
            )
            .label("position"),
        )
        .subquery()
    )
    # More than one distinct owner for an agreement is an attribution conflict.
    selected = select(ranked.c.review_case_id).where(ranked.c.position == 1).limit(len(agreement_ids) + 1)
    return select(ManualReviewCase).where(ManualReviewCase.review_case_id.in_(selected))


def resolution_observations(
    db: Session, subscription_id: UUID, schemas: tuple[str, ...]
) -> ScalarResult[BillingStateObservation]:
    return db.scalars(
        select(BillingStateObservation)
        .where(
            BillingStateObservation.subscription_id == subscription_id,
            BillingStateObservation.evidence_schema_version.in_(schemas),
        )
        .execution_options(yield_per=100)
    )


def completed_by_agreement_number(
    db: Session, account: str, user_id: UUID, customer_id: UUID, number: str
) -> list[PurchaseIntent]:
    return list(
        db.scalars(
            select(PurchaseIntent)
            .join(
                ExternalCreateOperation, ExternalCreateOperation.purchase_intent_id == PurchaseIntent.purchase_intent_id
            )
            .where(
                PurchaseIntent.external_billing_account_id == account,
                PurchaseIntent.user_id == user_id,
                PurchaseIntent.customer_id == customer_id,
                PurchaseIntent.state.in_(RESOLVED_PURCHASE_STATES),
                ExternalCreateOperation.operation_kind == Kind.AGREEMENT,
                ExternalCreateOperation.request_correlation_key == number,
            )
            .limit(2)
        )
    )


def terminal_purchase_products(db: Session, customer: ExternalBillingCustomer) -> set[str]:
    return set(
        db.scalars(
            select(PurchaseIntent.product_id)
            .where(
                PurchaseIntent.external_billing_account_id == customer.external_billing_account_id,
                PurchaseIntent.user_id == customer.user_id,
                PurchaseIntent.customer_id == customer.customer_id,
                PurchaseIntent.state == PurchaseIntentState.RESOLVED_EXTERNAL_TERMINAL,
            )
            .distinct()
        )
    )


def financial_object_owned_by_other_customer(
    db: Session, account: str, kind: Kind, provider_id: str, customer_id: UUID
) -> bool:
    operation = select(ExternalCreateOperation.create_operation_id).where(
        ExternalCreateOperation.external_billing_account_id == account,
        ExternalCreateOperation.operation_kind == kind,
        ExternalCreateOperation.bound_external_object_id == provider_id,
        ExternalCreateOperation.customer_id != customer_id,
    )
    identity = (
        ExternalSubscription.external_agreement_id
        if kind == Kind.AGREEMENT
        else ExternalSubscription.external_subscription_id
    )
    subscription = select(ExternalSubscription.subscription_id).where(
        ExternalSubscription.external_billing_account_id == account,
        identity == provider_id,
        ExternalSubscription.customer_id != customer_id,
    )
    return bool(db.scalar(select(operation.exists() | subscription.exists())))


def subscription_by_provider(db: Session, account: str, provider_id: str) -> ExternalSubscription | None:
    return db.scalar(
        select(ExternalSubscription).where(
            ExternalSubscription.external_billing_account_id == account,
            ExternalSubscription.external_subscription_id == provider_id,
        )
    )


def financial_work_with_point(
    db: Session, account: str, customer_id: UUID, kind: Kind, provider_id: str
) -> ScalarResult[BillingWorkItem]:
    history = BillingWorkItem.payload_document["point_facts"]
    return db.scalars(
        select(BillingWorkItem)
        .join(
            ExternalCreateOperation,
            BillingWorkItem.scope_reference == cast(ExternalCreateOperation.create_operation_id, Text),
        )
        .where(
            ExternalCreateOperation.external_billing_account_id == account,
            ExternalCreateOperation.customer_id == customer_id,
            ExternalCreateOperation.operation_kind == kind,
            BillingWorkItem.work_kind == BillingWorkKind.EXTERNAL_CREATE_RECOVERY,
            BillingWorkItem.scope_kind == BillingWorkScope.CREATE_OPERATION,
            or_(
                history["latest"]["provider_object_id"].as_string() == provider_id,
                history["conflict"]["provider_object_id"].as_string() == provider_id,
            ),
        )
        .execution_options(yield_per=100)
    )
