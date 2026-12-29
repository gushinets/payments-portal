"""Queue selection and locks, separate from business decisions and transactions."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, ColumnElement, DateTime, Text, Uuid, case, exists, false, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.infrastructure.queries import paid_access
from app.models.enums import RESOLVED_PURCHASE_STATES
from app.models import (
    BillingProductAccessScope,
    BillingStateObservation,
    BillingWorkItem,
    BillingWorkKind,
    BillingWorkScope,
    BillingWorkState,
    ExternalSubscription,
    ExternalBillingCustomer,
    ExternalCreateOperation,
    User,
    AccessInvalidationOutbox,
    PurchasedAllowance,
    BackendConsumerPolicy,
    PurchaseIntent,
)


def observation(db: Session, observation_id: UUID) -> BillingStateObservation | None:
    return db.get(BillingStateObservation, observation_id)


def trust_observation(db: Session, subscription_id: UUID, read_started_at: datetime) -> BillingStateObservation | None:
    """Find the complete read which established the stored trust interval.

    Later complete negative reads need not renew that interval in paid access.
    """
    return db.scalar(
        select(BillingStateObservation)
        .where(
            BillingStateObservation.subscription_id == subscription_id,
            BillingStateObservation.evidence_schema_version.in_(
                ("subscription-reconciliation:v1", "subscription-reconciliation:v2")
            ),
            BillingStateObservation.completeness_classification == "complete",
            BillingStateObservation.result_classification == "COMPLETE_MATCH",
            BillingStateObservation.evidence_document["read_started_at"].as_string().cast(DateTime(timezone=True))
            == read_started_at,
        )
        .order_by(BillingStateObservation.evidence_document["provenance"]["fence"].as_string().cast(BigInteger).desc())
        .limit(1)
    )


def item(db: Session, identity: UUID) -> BillingWorkItem | None:
    return db.scalar(
        select(BillingWorkItem)
        .where(BillingWorkItem.work_item_id == identity)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _activation_wait_is_live(db: Session, now: datetime) -> ColumnElement[bool]:
    wakeup = BillingWorkItem.payload_document["widget_wakeup"]
    signal = BillingWorkItem.payload_document["activation_wakeup"]
    generation = func.coalesce(signal["generation"].as_string(), wakeup["generation"].as_string())
    original_due = func.coalesce(signal["ordinary_due_at"].as_string(), wakeup["original_due_at"].as_string())

    def wait_field(name: str) -> ColumnElement[str]:
        return func.coalesce(signal["inventory_wait"][name].as_string(), wakeup["inventory_wait"][name].as_string())

    subscription_id = BillingWorkItem.scope_reference
    window_id = wakeup["window"]["work_item_id"].as_string()
    if db.get_bind().dialect.name == "sqlite":
        original_due_is_future = func.julianday(original_due) > func.julianday(now)
        subscription_id = func.replace(subscription_id, "-", "")
        window_id = func.replace(window_id, "-", "")
    else:
        original_due_is_future = original_due.cast(DateTime(timezone=True)) > now

    widget = aliased(BillingWorkItem)
    inventory = aliased(BillingWorkItem)
    live_inventory = exists().where(
        inventory.work_kind == BillingWorkKind.CUSTOMER_INVENTORY,
        inventory.coalescing_key == wait_field("key"),
        inventory.lease_owner == wait_field("owner"),
        inventory.enqueue_generation.cast(Text) == wait_field("generation").cast(Text),
        inventory.work_state == BillingWorkState.RUNNING,
        inventory.lease_expires_at > now,
    )
    live_subscription = exists().where(
        ExternalSubscription.subscription_id.cast(Text) == subscription_id,
        ExternalSubscription.reconciliation_fencing_token.cast(Text)
        == wakeup["source_wait_fence"].as_string().cast(Text),
        ExternalSubscription.reconciliation_lease_expires_at > now,
    )
    same_window = exists().where(
        widget.work_kind == BillingWorkKind.WIDGET_ACTIVATION_CHECK,
        widget.coalescing_key == BillingWorkItem.coalescing_key,
        widget.work_item_id.cast(Text) == window_id,
        widget.enqueue_generation.cast(Text) == wakeup["window"]["generation"].as_string().cast(Text),
    )
    still_owned = (
        (BillingWorkItem.work_kind == BillingWorkKind.SUBSCRIPTION_RECONCILIATION)
        & (BillingWorkItem.enqueue_generation.cast(Text) == generation.cast(Text))
        & (live_inventory | live_subscription)
        & (signal["generation"].as_string().is_not(None) | same_window)
    )
    # With no separate ordinary schedule, only a new hint or a released lease can wake this signal.
    return case((still_owned, or_(original_due.is_(None), original_due_is_future)), else_=false())


def _paid_subscription_matches(db: Session) -> ColumnElement[bool]:
    reference = BillingWorkItem.scope_reference
    if db.get_bind().dialect.name != "postgresql":
        return ExternalSubscription.subscription_id.cast(Text) == reference

    # Keep the indexed UUID bare. Mixed work keys must match only the exact text
    # PostgreSQL would emit, and non-UUID references must never reach the cast.
    canonical = (func.length(reference) == 36) & reference.collate("C").regexp_match(
        "^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$"
    )
    return ExternalSubscription.subscription_id == case((canonical, reference.cast(Uuid)))


def claimable(
    db: Session,
    kinds: tuple[str, ...],
    now: datetime,
    *,
    urgent: bool | None,
    account: str,
    sweep_key: str,
    urgent_before: datetime,
    urgent_attempt_before: datetime,
    local_scope: tuple[str, str] | None = None,
    recipient_id: str | None = None,
) -> BillingWorkItem | None:
    account_scope = or_(
        (BillingWorkItem.work_kind == "billing_enrollment_sweep") & (BillingWorkItem.coalescing_key == sweep_key),
        BillingWorkItem.coalescing_key == account,
        BillingWorkItem.coalescing_key.startswith(account + ":", autoescape=True),
        (BillingWorkItem.work_kind == "external_create_recovery")
        & exists().where(
            func.cast(ExternalCreateOperation.create_operation_id, Text) == BillingWorkItem.scope_reference,
            ExternalCreateOperation.customer_id == ExternalBillingCustomer.customer_id,
            ExternalBillingCustomer.external_billing_account_id == account,
        ),
    )
    if local_scope is not None:
        tenant, region = local_scope
        account_scope = or_(
            (BillingWorkItem.work_kind == "billing_enrollment_sweep") & (BillingWorkItem.coalescing_key == sweep_key),
            (BillingWorkItem.work_kind == "subscription_trust_expiry")
            & exists().where(
                func.cast(ExternalSubscription.subscription_id, Text) == BillingWorkItem.scope_reference,
                ExternalSubscription.user_id == User.id,
                User.tenant_id == tenant,
                User.region == region,
            ),
            (BillingWorkItem.work_kind == "external_create_deadline")
            & exists().where(
                func.cast(ExternalCreateOperation.create_operation_id, Text) == BillingWorkItem.scope_reference,
                ExternalCreateOperation.customer_id == ExternalBillingCustomer.customer_id,
                ExternalBillingCustomer.user_id == User.id,
                User.tenant_id == tenant,
                User.region == region,
            ),
            (BillingWorkItem.work_kind == BillingWorkKind.ACCESS_INVALIDATION)
            & exists().where(
                func.cast(User.id, Text) == BillingWorkItem.scope_reference,
                User.tenant_id == tenant,
                User.region == region,
            ),
            (BillingWorkItem.work_kind == BillingWorkKind.ALLOWANCE_EXHAUSTION)
            & exists().where(
                func.cast(PurchasedAllowance.allowance_id, Text) == BillingWorkItem.scope_reference,
                PurchasedAllowance.subscription_id == ExternalSubscription.subscription_id,
                ExternalSubscription.user_id == User.id,
                User.tenant_id == tenant,
                User.region == region,
            ),
        )
    due = BillingWorkItem.next_attempt_at <= now
    resolved_operation = exists().where(
        func.cast(ExternalCreateOperation.create_operation_id, Text) == BillingWorkItem.scope_reference,
        PurchaseIntent.purchase_intent_id == ExternalCreateOperation.purchase_intent_id,
        PurchaseIntent.state.in_(RESOLVED_PURCHASE_STATES),
    )
    resolved_subscription = exists().where(
        func.cast(ExternalSubscription.subscription_id, Text) == BillingWorkItem.scope_reference,
        PurchaseIntent.purchase_intent_id == ExternalSubscription.purchase_intent_id,
        PurchaseIntent.state.in_(RESOLVED_PURCHASE_STATES),
    )
    query = select(BillingWorkItem).where(
        BillingWorkItem.work_kind.in_(kinds),
        BillingWorkItem.work_state.in_((BillingWorkState.PENDING, BillingWorkState.RUNNING)),
        account_scope,
        ~(
            BillingWorkItem.work_kind.in_(
                (
                    BillingWorkKind.EXTERNAL_CREATE_RECOVERY,
                    BillingWorkKind.EXTERNAL_CREATE_DEADLINE,
                    BillingWorkKind.ONE_TIME_PURCHASE,
                )
            )
            & resolved_operation
        ),
        ~(
            BillingWorkItem.work_kind.in_(
                (
                    BillingWorkKind.SUBSCRIPTION_RECONCILIATION,
                    BillingWorkKind.SUBSCRIPTION_TRUST_EXPIRY,
                    BillingWorkKind.WIDGET_ACTIVATION_CHECK,
                )
            )
            & resolved_subscription
        ),
        or_(BillingWorkItem.lease_expires_at.is_(None), BillingWorkItem.lease_expires_at <= now),
    )
    if recipient_id is not None:
        query = query.where(BillingWorkItem.recipient_id == recipient_id)
    activation_check = BillingWorkItem.work_kind == BillingWorkKind.WIDGET_ACTIVATION_CHECK
    if urgent is None:
        query = query.where(due)
    else:
        # A normal job can become urgent while waiting, independently of another
        # source attempt or an enrollment sweep. Only the queue row is locked.
        trust_due = exists().where(
            ExternalSubscription.external_billing_account_id == account,
            func.cast(ExternalSubscription.subscription_id, Text) == BillingWorkItem.scope_reference,
            ExternalSubscription.projection_valid_until <= urgent_before,
        )
        allowance_end = (
            paid_access.latest_paid_allowance_end(ExternalSubscription.subscription_id)
            .correlate(ExternalSubscription)
            .scalar_subquery()
        )
        paid_due = exists().where(
            ExternalSubscription.external_billing_account_id == account,
            _paid_subscription_matches(db),
            BillingProductAccessScope.primary_subscription_id == ExternalSubscription.subscription_id,
            allowance_end <= urgent_before,
        )
        reconciliation = BillingWorkItem.work_kind == BillingWorkKind.SUBSCRIPTION_RECONCILIATION
        priority_or_trust = (BillingWorkItem.priority > 0) | trust_due
        if urgent:
            # Only paid reconciliation can run early. Check spacing on the same subscription.
            last_attempt = func.coalesce(
                BillingWorkItem.last_attempt_started_at, ExternalSubscription.last_authoritative_read_at
            )
            paid_due = paid_due.where(due | (last_attempt <= urgent_attempt_before))
            query = query.where(~activation_check, (due & priority_or_trust) | (reconciliation & paid_due))
        else:
            query = query.where(
                due,
                activation_check | ~(priority_or_trust | (reconciliation & paid_due)),
                ~activation_check | (BillingWorkItem.coalescing_key == account + ":" + BillingWorkItem.scope_reference),
            )
        query = query.where(~_activation_wait_is_live(db, now))
    return db.scalar(
        query.order_by(activation_check, BillingWorkItem.next_attempt_at, BillingWorkItem.work_item_id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )


def missing_subscriptions(
    db: Session, account: str, tenant: str, region: str, limit: int
) -> list[ExternalSubscription]:
    enrolled = exists().where(
        BillingWorkItem.work_kind == "subscription_reconciliation",
        BillingWorkItem.coalescing_key == account + ":" + func.cast(ExternalSubscription.subscription_id, Text),
        BillingWorkItem.work_state.in_(("pending", "running", "invalid")),
    )
    return list(
        db.scalars(
            select(ExternalSubscription)
            .join(User, User.id == ExternalSubscription.user_id)
            .where(
                ExternalSubscription.external_billing_account_id == account,
                User.tenant_id == tenant,
                User.region == region,
                ExternalSubscription.purchase_intent_id.is_not(None),
                ExternalSubscription.external_subscription_id.is_not(None),
                ExternalSubscription.external_agreement_id.is_not(None),
                ~exists().where(
                    PurchaseIntent.purchase_intent_id == ExternalSubscription.purchase_intent_id,
                    PurchaseIntent.state.in_(RESOLVED_PURCHASE_STATES),
                ),
                ~enrolled,
            )
            .order_by(ExternalSubscription.subscription_id)
            .limit(limit)
        )
    )


def subscription_key(subscription: ExternalSubscription) -> str:
    return f"{subscription.external_billing_account_id}:{subscription.subscription_id}"


def by_key(db: Session, kind: str, key: str, *, lock: bool = False) -> BillingWorkItem | None:
    query = select(BillingWorkItem).where(BillingWorkItem.work_kind == kind, BillingWorkItem.coalescing_key == key)
    return db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)


def lock_other_purchase_work(db: Session, purchase: PurchaseIntent, now: datetime) -> list[BillingWorkItem]:
    operation_refs = select(func.cast(ExternalCreateOperation.create_operation_id, Text)).where(
        ExternalCreateOperation.customer_id == purchase.customer_id,
        ExternalCreateOperation.external_billing_account_id == purchase.external_billing_account_id,
        ExternalCreateOperation.purchase_intent_id != purchase.purchase_intent_id,
    )
    subscription_refs = select(func.cast(ExternalSubscription.subscription_id, Text)).where(
        ExternalSubscription.customer_id == purchase.customer_id,
        ExternalSubscription.external_billing_account_id == purchase.external_billing_account_id,
        ExternalSubscription.user_id == purchase.user_id,
        ExternalSubscription.purchase_intent_id.is_distinct_from(purchase.purchase_intent_id),
    )
    statement = (
        select(BillingWorkItem)
        .where(
            or_(
                (BillingWorkItem.scope_kind == BillingWorkScope.CREATE_OPERATION)
                & BillingWorkItem.work_kind.in_(
                    (
                        BillingWorkKind.EXTERNAL_CREATE_RECOVERY,
                        BillingWorkKind.EXTERNAL_CREATE_DEADLINE,
                        BillingWorkKind.ONE_TIME_PURCHASE,
                    ),
                )
                & BillingWorkItem.scope_reference.in_(operation_refs),
                (BillingWorkItem.scope_kind == BillingWorkScope.SUBSCRIPTION)
                & BillingWorkItem.work_kind.in_(
                    (
                        BillingWorkKind.SUBSCRIPTION_RECONCILIATION,
                        BillingWorkKind.SUBSCRIPTION_TRUST_EXPIRY,
                        BillingWorkKind.WIDGET_ACTIVATION_CHECK,
                    ),
                )
                & BillingWorkItem.scope_reference.in_(subscription_refs),
            ),
            or_(
                BillingWorkItem.work_state.in_((BillingWorkState.PENDING, BillingWorkState.RUNNING)),
                BillingWorkItem.lease_expires_at > now,
            ),
        )
        .order_by(BillingWorkItem.work_item_id)
        # The queue claims before taking the user lock. Prevent a new claim through commit.
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    return list(db.scalars(statement))


def missing_invalidations(db: Session, tenant: str, region: str, limit: int) -> list[tuple[str, UUID]]:
    enrolled = exists().where(
        BillingWorkItem.work_kind == BillingWorkKind.ACCESS_INVALIDATION,
        BillingWorkItem.recipient_id == AccessInvalidationOutbox.recipient_id,
        BillingWorkItem.scope_reference == func.cast(AccessInvalidationOutbox.user_id, Text),
        BillingWorkItem.work_state.in_((BillingWorkState.PENDING, BillingWorkState.RUNNING, BillingWorkState.INVALID)),
    )
    return [
        (recipient_id, user_id)
        for recipient_id, user_id in db.execute(
            select(AccessInvalidationOutbox.recipient_id, AccessInvalidationOutbox.user_id)
            .join(
                BackendConsumerPolicy,
                (BackendConsumerPolicy.consumer_id == AccessInvalidationOutbox.recipient_id)
                & (BackendConsumerPolicy.tenant_id == AccessInvalidationOutbox.tenant_id)
                & (BackendConsumerPolicy.region == AccessInvalidationOutbox.region),
            )
            .where(
                BackendConsumerPolicy.snapshot_delivery_enabled.is_(True),
                AccessInvalidationOutbox.tenant_id == tenant,
                AccessInvalidationOutbox.region == region,
                AccessInvalidationOutbox.pending_revision > AccessInvalidationOutbox.delivered_revision,
                ~enrolled,
            )
            .order_by(AccessInvalidationOutbox.recipient_id, AccessInvalidationOutbox.user_id)
            .limit(limit)
        )
    ]


def backlog(
    db: Session, account: str | None, tenant: str, region: str, *, sweep_key: str
) -> tuple[int, datetime | None, int]:
    source_scope = (
        or_(
            BillingWorkItem.coalescing_key == account,
            BillingWorkItem.coalescing_key.startswith(account + ":", autoescape=True),
            (BillingWorkItem.work_kind == "external_create_recovery")
            & exists().where(
                func.cast(ExternalCreateOperation.create_operation_id, Text) == BillingWorkItem.scope_reference,
                ExternalCreateOperation.customer_id == ExternalBillingCustomer.customer_id,
                ExternalBillingCustomer.external_billing_account_id == account,
            ),
        )
        if account is not None
        else False
    )
    rows = db.execute(
        select(BillingWorkItem.work_state, func.count(), func.min(BillingWorkItem.next_attempt_at))
        .where(
            BillingWorkItem.work_kind.in_(
                (
                    "subscription_reconciliation",
                    "subscription_trust_expiry",
                    "billing_enrollment_sweep",
                    "external_create_recovery",
                    "external_create_deadline",
                    "customer_inventory",
                    BillingWorkKind.ACCESS_INVALIDATION,
                    BillingWorkKind.ALLOWANCE_EXHAUSTION,
                    BillingWorkKind.WIDGET_ACTIVATION_CHECK,
                    BillingWorkKind.ONE_TIME_PURCHASE,
                )
            ),
            or_(
                (BillingWorkItem.work_kind == "billing_enrollment_sweep")
                & (BillingWorkItem.coalescing_key == sweep_key),
                (BillingWorkItem.work_kind == "subscription_trust_expiry")
                & exists().where(
                    func.cast(ExternalSubscription.subscription_id, Text) == BillingWorkItem.scope_reference,
                    ExternalSubscription.user_id == User.id,
                    User.tenant_id == tenant,
                    User.region == region,
                ),
                (BillingWorkItem.work_kind == "external_create_deadline")
                & exists().where(
                    func.cast(ExternalCreateOperation.create_operation_id, Text) == BillingWorkItem.scope_reference,
                    ExternalCreateOperation.customer_id == ExternalBillingCustomer.customer_id,
                    ExternalBillingCustomer.user_id == User.id,
                    User.tenant_id == tenant,
                    User.region == region,
                ),
                source_scope,
                (BillingWorkItem.work_kind == BillingWorkKind.ALLOWANCE_EXHAUSTION)
                & exists().where(
                    func.cast(PurchasedAllowance.allowance_id, Text) == BillingWorkItem.scope_reference,
                    PurchasedAllowance.subscription_id == ExternalSubscription.subscription_id,
                    ExternalSubscription.user_id == User.id,
                    User.tenant_id == tenant,
                    User.region == region,
                ),
                (BillingWorkItem.work_kind == BillingWorkKind.ACCESS_INVALIDATION)
                & exists().where(
                    func.cast(User.id, Text) == BillingWorkItem.scope_reference,
                    User.tenant_id == tenant,
                    User.region == region,
                    BackendConsumerPolicy.consumer_id == BillingWorkItem.recipient_id,
                    BackendConsumerPolicy.tenant_id == User.tenant_id,
                    BackendConsumerPolicy.region == User.region,
                    BackendConsumerPolicy.snapshot_delivery_enabled.is_(True),
                ),
            ),
        )
        .group_by(BillingWorkItem.work_state)
    ).all()
    pending = sum(count for state, count, _ in rows if state in {"pending", "running"})
    dates = [due for state, _, due in rows if state in {"pending", "running"}]
    return pending, min(dates) if dates else None, sum(count for state, count, _ in rows if state == "invalid")


def missing_deadlines(db: Session, tenant: str, region: str, limit: int) -> list[ExternalSubscription]:
    recorded = exists().where(
        BillingWorkItem.work_kind == "subscription_trust_expiry",
        BillingWorkItem.scope_reference == func.cast(ExternalSubscription.subscription_id, Text),
    )
    return list(
        db.scalars(
            select(ExternalSubscription)
            .join(User, User.id == ExternalSubscription.user_id)
            .join(
                BillingStateObservation,
                BillingStateObservation.observation_id == ExternalSubscription.latest_observation_id,
            )
            .where(
                User.tenant_id == tenant,
                User.region == region,
                BillingStateObservation.evidence_schema_version.in_(
                    ("subscription-reconciliation:v1", "subscription-reconciliation:v2", "bound-source-negative:v1")
                ),
                BillingStateObservation.access_scope_id.is_not(None),
                ExternalSubscription.projection_valid_until > ExternalSubscription.last_authoritative_read_at,
                ~exists().where(
                    PurchaseIntent.purchase_intent_id == ExternalSubscription.purchase_intent_id,
                    PurchaseIntent.state.in_(RESOLVED_PURCHASE_STATES),
                ),
                ~recorded,
            )
            .order_by(ExternalSubscription.subscription_id)
            .limit(limit)
        )
    )
