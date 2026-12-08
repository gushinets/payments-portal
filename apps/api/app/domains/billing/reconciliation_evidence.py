"""Fenced storage for canonical subscription observations and exact point facts."""

from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.domains.billing.contracts import BillingRefused
from app.domains.billing.customers import lock_customer, lock_user
from app.domains.billing.financial_point import FinancialPoint, FinancialPointFact, ProviderObjectId
from app.domains.billing.reconciliation_contracts import (
    RECONCILIATION_READ_SCHEMAS,
    IdentityProof,
    ReconciliationResult,
    ReconciliationSubject,
)
from app.domains.billing.work import RECONCILIATION, verify_claim
from app.domains.billing.work_contracts import WorkClaim
from app.domains.catalog.publication import SessionFactory
from app.domains.identity.services.auth import as_utc
from app.domains.purchases import service
from app.domains.purchases.financial_points import retain_locked_point
from app.infrastructure.queries import billing_reconciliation as queries, purchases
from app.infrastructure.queries.billing_customers import customer_operation
from app.models import (
    BillingProductAccessScope,
    BillingStateObservation,
    BillingStateObservationKind,
    BillingWorkItem,
    BillingWorkKind,
    ExternalBillingCustomer,
    ExternalBillingCustomerBindingState as Binding,
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    ExternalSubscription,
    ExternalSubscriptionLifecycleStatus as Lifecycle,
    PurchaseIntent,
    User,
)

SUBSCRIPTION_POINT_SCHEMA = "subscription-point:v1"


class LegacySubscriptionLifecycle(BaseModel):
    identity: IdentityProof | None = None
    lifecycle: Lifecycle | None = None

    def proves_non_ended(self) -> bool:
        return self.identity == IdentityProof.MATCH and self.lifecycle in {Lifecycle.ACTIVE, Lifecycle.INACTIVE}


class LegacySubscriptionProvenance(BaseModel):
    provider_subscription_id: ProviderObjectId | None = None


class LegacyReconciliationPoint(LegacySubscriptionLifecycle):
    provenance: LegacySubscriptionProvenance | None = None


class LegacyOriginalProof(BaseModel):
    subscription: LegacySubscriptionLifecycle | None = None


class LegacyPreparedPoint(BaseModel):
    subscription_id: ProviderObjectId | None = None
    original_proof: LegacyOriginalProof | None = None


def retained_subscription_point(
    observation: BillingStateObservation, provider_subscription_id: str
) -> FinancialPoint | None:
    """Decode owned canonical evidence, including a complete legacy point."""
    schema, document = observation.evidence_schema_version, observation.evidence_document
    if schema not in (*RECONCILIATION_READ_SCHEMAS, SUBSCRIPTION_POINT_SCHEMA, "prepared-subscription:v1"):
        return None
    if not isinstance(document, dict):
        raise ValueError("invalid retained subscription point")
    try:
        if schema == SUBSCRIPTION_POINT_SCHEMA or document.get("point_fact") is not None:
            point = FinancialPoint.model_validate(document.get("point_fact"))
        elif "point_fact" in document:
            return None  # An explicit new-format absence has no legacy fallback.
        else:
            if schema == "prepared-subscription:v1":
                legacy = LegacyPreparedPoint.model_validate(document)
                provider_id = legacy.subscription_id
                lifecycle = legacy.original_proof.subscription if legacy.original_proof else None
            else:
                legacy_read = LegacyReconciliationPoint.model_validate(document)
                provider_id = legacy_read.provenance.provider_subscription_id if legacy_read.provenance else None
                lifecycle = legacy_read
            if provider_id is None or lifecycle is None or not lifecycle.proves_non_ended():
                return None
            point = FinancialPoint(
                kind=Kind.SUBSCRIPTION,
                provider_object_id=provider_id,
                fact=FinancialPointFact.SUBSCRIPTION_NON_ENDED,
                point_read_at=observation.observed_at,
            )
    except ValidationError:
        raise ValueError("invalid retained subscription point") from None
    if point.kind != Kind.SUBSCRIPTION or point.provider_object_id != provider_subscription_id:
        raise ValueError("retained subscription point belongs to another object")
    if point.point_read_at > as_utc(observation.observed_at):
        raise ValueError("retained subscription point follows its observation")
    return point


@dataclass(frozen=True)
class LockedReconciliation:
    user: User
    customer: ExternalBillingCustomer
    customer_op: ExternalCreateOperation
    row: PurchaseIntent
    operations: list[ExternalCreateOperation]
    scope: BillingProductAccessScope
    subscription: ExternalSubscription
    now: datetime
    queue_row: BillingWorkItem | None
    latest_observation: BillingStateObservation | None


def lock_reconciliation(
    db: Session,
    subject: ReconciliationSubject,
    read_started_at: datetime,
    read_finished_at: datetime,
    work_claim: WorkClaim | None,
    *,
    after: ReconciliationResult | None = None,
) -> LockedReconciliation:
    """Recheck shared provenance, ownership and leases for both writers."""
    purchase = subject.purchase
    user = lock_user(db, purchase.user_id)
    customer = lock_customer(db, purchase.customer_id)
    customer_op = customer_operation(db, customer.customer_id)
    row = service._locked(db, purchase)
    operations = purchases.operations(db, purchase.id, lock=True)
    scope = queries.scope(db, purchase.user_id, purchase.accepted.selection.product_id)
    current = queries.subscription(db, subject.subscription_id, lock=True)
    now = as_utc(queries.database_now(db))
    if current is None or scope is None:
        raise BillingRefused("subscription_reconciliation_stale", 409)
    if after is None:
        current_read = subject.accepts_read(current, read_started_at, read_finished_at, now)
    else:
        # Inventory already applied the canonical read before its deferred point.
        # A subsequent claim, even one that released its lease, owns the next decision.
        current_read = (
            current.reconciliation_fencing_token == subject.fence
            and current.reconciliation_lease_owner is None
            and current.reconciliation_lease_expires_at is None
            and after.proof.read_finished_at <= read_started_at <= read_finished_at <= now < subject.lease_expires_at
        )
    if not current_read:
        raise BillingRefused("subscription_reconciliation_stale", 409)
    if (
        current.purchase_intent_id != purchase.id
        or current.user_id != purchase.user_id
        or current.product_id != purchase.accepted.selection.product_id
        or current.customer_id != purchase.customer_id
        or current.mapping_revision_id != purchase.accepted.meaning.revision_id
        or current.external_billing_account_id != purchase.account_id
        or current.external_subscription_id != subject.provider_subscription_id
        or current.external_agreement_id != subject.agreement_id
        or service.accepted(row) != purchase.accepted
        or customer.binding_state != Binding.BOUND
        or customer.provider_customer_id != subject.customer.provider_id
        or customer.billing_customer_key != subject.customer.outer_key
        or customer.provider_origin != purchase.accepted.provider_origin
        or customer_op is None
        or customer_op.create_operation_id != subject.customer.operation_id
        or customer_op.request_correlation_key != subject.customer.outer_key
        or customer_op.send_fence != subject.customer.fence
        or customer_op.operation_state != State.BOUND
        or customer_op.bound_external_object_id != subject.customer.provider_id
        or {
            (
                op.create_operation_id,
                op.operation_kind,
                op.request_correlation_key,
                op.bound_external_object_id,
                op.send_fence,
                op.operation_state,
            )
            for op in operations
        }
        != {(op.id, op.kind, op.key, op.bound_id, op.fence, op.state) for op in purchase.operations}
    ):
        raise BillingRefused("subscription_provenance_changed", 409)
    queue_row = None
    if work_claim is not None:
        queue_row = verify_claim(db, work_claim)
        if not (
            work_claim.kind == RECONCILIATION
            and work_claim.reference == str(current.subscription_id)
            or work_claim.kind == BillingWorkKind.CUSTOMER_INVENTORY
            and work_claim.reference == str(purchase.customer_id)
            and queue_row.coalescing_key == f"{purchase.account_id}:{purchase.customer_id}"
        ):
            raise BillingRefused("billing_work_stale", 409)
    latest = db.get(BillingStateObservation, current.latest_observation_id) if current.latest_observation_id else None
    if latest is not None and as_utc(latest.observed_at) > read_started_at:
        raise BillingRefused("subscription_reconciliation_stale", 409)
    service._verify_original_consent(db, row, purchase.accepted)
    return LockedReconciliation(user, customer, customer_op, row, operations, scope, current, now, queue_row, latest)


def retain_canonical_point(
    factory: SessionFactory,
    subject: ReconciliationSubject,
    read_started_at: datetime,
    point: FinancialPoint,
    *,
    work_claim: WorkClaim | None = None,
) -> None:
    with factory() as db:
        target = lock_reconciliation(db, subject, read_started_at, point.point_read_at, work_claim)
        if point.kind == Kind.AGREEMENT:
            operation = next(op for op in target.operations if op.operation_kind == Kind.AGREEMENT)
            if point.provider_object_id != subject.agreement_id:
                raise BillingRefused("subscription_provenance_changed", 409)
            retain_locked_point(db, operation, point, target.now)
        else:
            if point.provider_object_id != subject.provider_subscription_id:
                raise BillingRefused("subscription_provenance_changed", 409)
            db.add(
                BillingStateObservation(
                    observation_kind=BillingStateObservationKind.AUTHORITATIVE_SUBSCRIPTION_READ,
                    external_billing_account_id=subject.purchase.account_id,
                    user_id=subject.purchase.user_id,
                    product_id=target.subscription.product_id,
                    access_scope_id=target.scope.access_scope_id,
                    subscription_id=subject.subscription_id,
                    observed_at=point.point_read_at,
                    evidence_schema_version=SUBSCRIPTION_POINT_SCHEMA,
                    evidence_document={"point_fact": point.model_dump(mode="json")},
                    completeness_classification="incomplete",
                    result_classification=point.fact,
                )
            )
        db.commit()
