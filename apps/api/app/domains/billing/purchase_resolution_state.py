"""Read and lock the same exact scope used for resolution inspect and its writer."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.settings import AppEnv, Settings
from app.domains.billing.customer_scope import connection_account
from app.domains.billing.customers import lock_customer, lock_user
from app.domains.billing.financial_point import FinancialPoint, FinancialPointFact, financial_point_history
from app.domains.billing.operator_cases import case_digest, digest
from app.domains.billing.purchase_resolution_contracts import (
    ResolutionOperation,
    ResolutionScope,
    ResolutionSnapshot,
    ResolutionSubscription,
    ResolutionWorkVersion,
)
from app.domains.billing.reconciliation_contracts import RECONCILIATION_READ_SCHEMAS
from app.domains.billing.reconciliation_evidence import SUBSCRIPTION_POINT_SCHEMA, retained_subscription_point
from app.domains.identity.services.auth import as_utc
from app.domains.purchases import service
from app.domains.purchases.contracts import PREPARATION_INCIDENT, PurchaseRefused
from app.infrastructure.persistence.billing_maintenance import lock_maintenance_customer
from app.infrastructure.queries import billing_operator, billing_reconciliation, billing_work, purchases
from app.infrastructure.queries.billing_customers import customer_operation
from app.infrastructure.queries.billing_reconciliation import database_now, has_live_customer_lease
from app.models import (
    BillingProductAccessScope,
    BillingPurchaseScopeHold,
    BillingWorkItem,
    BillingWorkKind as Work,
    BillingWorkScope,
    BillingWorkState as WorkState,
    ExternalBillingCustomer,
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalSubscription,
    ManualReviewCase,
    PurchaseIntent,
    User,
)

RETAINED_SUBSCRIPTION_SCHEMAS = (*RECONCILIATION_READ_SCHEMAS, SUBSCRIPTION_POINT_SCHEMA, "prepared-subscription:v1")


def scoped_purchase(
    db: Session, configuration: Settings, user_id: UUID, purchase_id: UUID, *, lock: bool
) -> PurchaseIntent:
    user = db.get(User, user_id)
    if user is None or (user.tenant_id, user.region) != (
        configuration.instance_tenant_id,
        configuration.instance_region,
    ):
        raise PurchaseRefused("purchase_not_found", 404)
    if lock:
        user = lock_user(db, user_id)
        if (user.tenant_id, user.region) != (configuration.instance_tenant_id, configuration.instance_region):
            raise PurchaseRefused("purchase_not_found", 404)
    row = purchases.owned(db, user_id, purchase_id, lock=False)
    if row is None or row.external_billing_account_id != connection_account(db, configuration):
        raise PurchaseRefused("purchase_not_found", 404)
    if lock:
        lock_maintenance_customer(db, row.external_billing_account_id, row.customer_id)
        row = purchases.owned(db, user_id, purchase_id, lock=True)
        if row is None:
            raise PurchaseRefused("purchase_not_found", 404)
    return row


@dataclass(frozen=True)
class ResolutionState:
    row: PurchaseIntent
    customer: ExternalBillingCustomer
    customer_op: ExternalCreateOperation | None
    hold: BillingPurchaseScopeHold | None
    operations: tuple[ExternalCreateOperation, ExternalCreateOperation]
    subscription: ExternalSubscription | None
    access: BillingProductAccessScope | None
    own_work: tuple[BillingWorkItem, ...]
    shared_work: tuple[BillingWorkItem, ...]
    reviews: list[ManualReviewCase]
    snapshot: ResolutionSnapshot


def require_local_maintenance(db: Session, configuration: Settings) -> None:
    if configuration.app_env == AppEnv.PRODUCTION or db.get_bind().dialect.name != "postgresql":
        raise PurchaseRefused("purchase_resolution_local_only", 409)
    if db.connection().get_isolation_level() != "READ COMMITTED":
        raise PurchaseRefused("purchase_resolution_local_only", 409)


def check_maintenance_drain(db: Session, target: ResolutionState) -> datetime:
    other_work = billing_work.lock_other_purchase_work(db, target.row, as_utc(database_now(db)))
    now = as_utc(database_now(db))
    if has_live_customer_lease(db, target.customer, now) or any(
        item.work_state == WorkState.RUNNING
        or item.lease_expires_at is not None
        and as_utc(item.lease_expires_at) > now
        for item in (*target.own_work, *target.shared_work, *other_work)
    ):
        raise PurchaseRefused("purchase_resolution_busy", 409)
    return now


def _work(
    db: Session,
    account: str,
    scope: BillingWorkScope,
    identity: UUID,
    kinds: tuple[Work, ...],
    *,
    lock: bool,
) -> tuple[BillingWorkItem, ...]:
    rows = []
    for kind in kinds:
        key = str(identity) if kind == Work.EXTERNAL_CREATE_RECOVERY else f"{account}:{identity}"
        row = billing_work.by_key(db, kind, key, lock=lock)
        if row is None:
            continue
        if row.scope_kind != scope or row.scope_reference != str(identity):
            raise PurchaseRefused("purchase_resolution_history_unproven", 409)
        rows.append(row)
    return tuple(rows)


def _operation(
    op: ExternalCreateOperation,
    work: BillingWorkItem | None,
) -> ResolutionOperation:
    payload = work.payload_document if work else {}
    if not isinstance(payload, dict):
        raise ValueError("invalid financial recovery payload")
    failure = payload.get("last_failure")
    code = failure.get("code") if isinstance(failure, dict) else None
    return ResolutionOperation(
        operation_id=op.create_operation_id,
        kind=op.operation_kind,
        state=op.operation_state,
        fence=op.send_fence,
        correlation_key=op.request_correlation_key,
        bound_id=op.bound_external_object_id,
        receipt_id=payload.get("candidate_id"),
        unknown_since=as_utc(op.unknown_since) if op.unknown_since else None,
        recovery_deadline_at=as_utc(op.unknown_recovery_deadline_at) if op.unknown_recovery_deadline_at else None,
        request_digest=digest(op.recovery_hint_document) if op.recovery_hint_document is not None else None,
        point_history=service.read_point_history(work, op.operation_kind),
        work_id=work.work_item_id if work else None,
        work_generation=work.enqueue_generation if work else None,
        work_attempt_count=work.attempt_count if work else None,
        work_active_deadline_at=as_utc(work.active_recovery_deadline_at)
        if work and work.active_recovery_deadline_at
        else None,
        last_failure_code=code
        if isinstance(code, str) and code in {"lbx_create_not_sent", PREPARATION_INCIDENT}
        else None,
    )


def latest_financial_work_point_at(
    db: Session, scope: ResolutionScope, kind: Kind, provider_id: str
) -> datetime | None:
    # Retention for these operations also takes the same user lock.
    latest = None
    for work in billing_operator.financial_work_with_point(db, scope.account_id, scope.customer_id, kind, provider_id):
        history = financial_point_history(work, kind)
        if history is None:
            raise ValueError("missing matched financial point history")
        for point in (history.latest, history.conflict):
            if (
                point is not None
                and point.fact != FinancialPointFact.SUBSCRIPTION_ENDED
                and point.provider_object_id == provider_id
                and (latest is None or latest < point.point_read_at)
            ):
                latest = point.point_read_at
    return latest


def latest_subscription_point(db: Session, sub: ExternalSubscription) -> FinancialPoint | None:
    latest: FinancialPoint | None = None
    for observation in billing_operator.resolution_observations(db, sub.subscription_id, RETAINED_SUBSCRIPTION_SCHEMAS):
        if (observation.external_billing_account_id, observation.user_id, observation.product_id) != (
            sub.external_billing_account_id,
            sub.user_id,
            sub.product_id,
        ):
            raise ValueError("wrong retained observation scope")
        point = retained_subscription_point(observation, sub.external_subscription_id)
        if point is not None and (latest is None or point.point_read_at > latest.point_read_at):
            latest = point
    return latest


def _subscription(db: Session, sub: ExternalSubscription) -> ResolutionSubscription:
    return ResolutionSubscription(
        subscription_id=sub.subscription_id,
        agreement_id=sub.external_agreement_id,
        provider_id=sub.external_subscription_id,
        fence=sub.reconciliation_fencing_token,
        observation_id=sub.latest_observation_id,
        lifecycle=sub.lifecycle_status,
        latest_live_point=latest_subscription_point(db, sub),
    )


def resolution_state(db: Session, configuration: Settings, row: PurchaseIntent, *, lock: bool) -> ResolutionState:
    account, identity = row.external_billing_account_id, row.purchase_intent_id
    customer = lock_customer(db, row.customer_id) if lock else db.get(ExternalBillingCustomer, row.customer_id)
    if customer is None or (customer.user_id, customer.external_billing_account_id, customer.provider_origin) != (
        row.user_id,
        account,
        configuration.lbx_provider_origin,
    ):
        raise PurchaseRefused("purchase_not_found", 404)
    customer_op = customer_operation(db, row.customer_id, lock=lock)
    hold = purchases.hold(db, row.user_id, row.product_id, lock=lock)
    operations = purchases.operations(db, identity, lock=lock)
    if [op.operation_kind for op in operations] != [Kind.AGREEMENT, Kind.SUBSCRIPTION] or any(
        (op.customer_id, op.external_billing_account_id) != (row.customer_id, account) for op in operations
    ):
        raise PurchaseRefused("purchase_resolution_history_unproven", 409)
    access = billing_reconciliation.scope(db, row.user_id, row.product_id, lock=lock)
    sub = purchases.linked_subscription(db, identity) if lock else billing_operator.subscription(db, identity)
    if sub and (sub.user_id, sub.customer_id, sub.product_id, sub.external_billing_account_id) != (
        row.user_id,
        row.customer_id,
        row.product_id,
        account,
    ):
        raise PurchaseRefused("purchase_resolution_history_unproven", 409)
    reviews = billing_operator.reviews(
        db, identity, row.customer_id, sub.subscription_id if sub else None, open_only=True, lock=lock
    )
    if len(reviews) > 100:
        raise PurchaseRefused("purchase_resolution_history_unproven", 409)
    operation_kinds = (Work.EXTERNAL_CREATE_RECOVERY, Work.EXTERNAL_CREATE_DEADLINE)
    own = tuple(
        item
        for op in operations
        for item in _work(
            db, account, BillingWorkScope.CREATE_OPERATION, op.create_operation_id, operation_kinds, lock=lock
        )
    )
    # Provisioning is keyed by purchase but scoped to the subscription CREATE.
    provisioning = billing_work.by_key(db, Work.ONE_TIME_PURCHASE, f"{account}:{identity}", lock=lock)
    if provisioning is not None:
        if provisioning.scope_kind != BillingWorkScope.CREATE_OPERATION or provisioning.scope_reference != str(
            operations[1].create_operation_id
        ):
            raise PurchaseRefused("purchase_resolution_history_unproven", 409)
        own += (provisioning,)
    if sub:
        own += _work(
            db,
            account,
            BillingWorkScope.SUBSCRIPTION,
            sub.subscription_id,
            (Work.SUBSCRIPTION_RECONCILIATION, Work.SUBSCRIPTION_TRUST_EXPIRY, Work.WIDGET_ACTIVATION_CHECK),
            lock=lock,
        )
    shared = _work(db, account, BillingWorkScope.CUSTOMER, row.customer_id, (Work.CUSTOMER_INVENTORY,), lock=lock)
    if customer_op:
        shared += _work(
            db, account, BillingWorkScope.CREATE_OPERATION, customer_op.create_operation_id, operation_kinds, lock=lock
        )
    recovery_work = {item.scope_reference: item for item in own if item.work_kind == Work.EXTERNAL_CREATE_RECOVERY}
    try:
        snapshot = ResolutionSnapshot(
            scope=ResolutionScope(
                account_id=account,
                user_id=row.user_id,
                customer_id=row.customer_id,
                purchase_id=identity,
                product_id=row.product_id,
            ),
            state=row.state,
            state_updated_at=as_utc(row.state_updated_at),
            hold_purchase_id=hold.purchase_intent_id if hold else None,
            accepted_digest=digest(
                (row.accepted_snapshot_schema_version, row.accepted_snapshot, str(row.legal_acceptance_event_id))
            ),
            provider_customer_id=customer.provider_customer_id,
            customer_operation_id=customer_op.create_operation_id if customer_op else None,
            customer_fence=customer_op.send_fence if customer_op else None,
            operations=(
                _operation(operations[0], recovery_work.get(str(operations[0].create_operation_id))),
                _operation(operations[1], recovery_work.get(str(operations[1].create_operation_id))),
            ),
            work_versions=tuple(
                ResolutionWorkVersion(
                    work_id=item.work_item_id, kind=item.work_kind, generation=item.enqueue_generation
                )
                for item in own
            ),
            subscription=_subscription(db, sub) if sub else None,
            review_digests=tuple(sorted(case_digest(case) for case in reviews)),
            primary_subscription_id=access.primary_subscription_id if access else None,
            primary_retired_at=as_utc(access.primary_retired_at) if access and access.primary_retired_at else None,
        )
    except (ValidationError, ValueError):
        raise PurchaseRefused("purchase_resolution_history_unproven", 409) from None
    return ResolutionState(
        row, customer, customer_op, hold, (operations[0], operations[1]), sub, access, own, shared, reviews, snapshot
    )
