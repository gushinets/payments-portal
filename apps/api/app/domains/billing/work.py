"""Billing queue Application transitions. All units own short local transactions."""

from datetime import datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.core.settings import Settings
from app.domains.billing.activation_pickup import retain_widget_schedule
from app.domains.billing.contracts import BillingRefused
from app.domains.billing.first_activation import (
    ActivationWakeup,
    ActivationWindowKey,
    ReconciliationAttempt,
    ReconciliationQueuePayload,
    hint_reconciliation,
    settle_activation_wakeup,
)
from app.domains.billing.paid_policy import MeteringPolicy
from app.domains.billing.customers import lock_user
from app.domains.billing.customer_scope import connection_account
from app.domains.billing.reconciliation_contracts import SUBSCRIPTION_RECONCILIATION_BUSY
from app.domains.billing.work_contracts import WorkClaim, WorkLane
from app.domains.billing.paid_deadlines import effective_deadline, schedule_deadline, trust_expiry_payload
from app.domains.billing.paid_access import commit_paid_state
from app.infrastructure.queries import paid_access
from app.domains.catalog.publication import SessionFactory
from app.domains.identity.services.auth import as_utc
from app.infrastructure.persistence.billing_work import coalesce
from app.infrastructure.queries import billing_reconciliation, billing_work as queries, purchases
from app.infrastructure.queries.billing_work import subscription_key as key
from app.models import (
    BillingStateObservation,
    BillingStateObservationKind,
    BillingWorkItem,
    BillingWorkKind,
    BillingWorkState,
    ExternalSubscription,
    ExternalSubscriptionFinancialAccessStatus as Financial,
)

RECONCILIATION = "subscription_reconciliation"
EXPIRY = "subscription_trust_expiry"
SWEEP = "billing_enrollment_sweep"
SWEEP_SECONDS = 60
URGENT_SECONDS = 300
NORMAL_SECONDS = 900
URGENT_TRUST_WINDOW = timedelta(minutes=30)
SOURCE_WORK_KINDS = (RECONCILIATION, BillingWorkKind.EXTERNAL_CREATE_RECOVERY, BillingWorkKind.CUSTOMER_INVENTORY)


def enroll_subscription(
    db: Session,
    subscription: ExternalSubscription,
    *,
    hint: bool = False,
    payload: ReconciliationQueuePayload | None = None,
) -> None:
    if purchases.purchase_is_resolved(db, subscription.purchase_intent_id, lock=True):
        return
    coalesce(
        db,
        kind=RECONCILIATION,
        key=key(subscription),
        scope_kind="subscription",
        reference=str(subscription.subscription_id),
        due=as_utc(billing_reconciliation.database_now(db)),
        priority=1,
        payload=payload.model_dump(mode="json") if payload is not None else None,
        hint=hint,
    )


def hint_widget_reconciliation(
    db: Session, subscription: ExternalSubscription, window: ActivationWindowKey, *, coalesce_signals: bool = False
) -> None:
    hint_reconciliation(db, subscription, window=window, coalesce_signals=coalesce_signals)


def enroll_batch(factory: SessionFactory, configuration: Settings) -> int:
    """Committed missing set is the progress marker; no offset/cursor or HTTP."""
    if configuration.lbx_configuration_error is not None:
        return 0
    with factory() as db:
        account = connection_account(db, configuration)
        subscriptions = queries.missing_subscriptions(
            db,
            account,
            configuration.instance_tenant_id,
            configuration.instance_region,
            configuration.billing_worker_scan_batch_size,
        )
        for sub in subscriptions:
            enroll_subscription(db, sub)
        deadlines = queries.missing_deadlines(
            db,
            configuration.instance_tenant_id,
            configuration.instance_region,
            configuration.billing_worker_scan_batch_size,
        )
        for sub in deadlines:
            schedule_deadline(db, sub)
        db.commit()
        return max(len(subscriptions), len(deadlines))


def repair_paid_deadlines(factory: SessionFactory, configuration: Settings) -> int:
    """Bounded missing set is its own progress marker; no source config or HTTP."""
    policy = MeteringPolicy.for_environment(configuration.app_env)
    with factory() as db:
        users = paid_access.missing_deadline_users(
            db,
            configuration.instance_tenant_id,
            configuration.instance_region,
            configuration.billing_worker_scan_batch_size,
            permitted_provenances=tuple(provenance.value for provenance in policy.provenances)
            if policy == MeteringPolicy.CONFIGURED_ONLY
            else None,
        )
    repaired = 0
    for identity in users:
        try:
            with factory() as db:
                user = lock_user(db, identity)
                commit_paid_state(
                    db,
                    user,
                    None,
                    as_utc(billing_reconciliation.database_now(db)),
                    metering_policy=policy,
                )
                db.commit()
                repaired += 1
        except BillingRefused as error:
            if error.code != "billing_busy":
                raise
    # Retain Step 8 source-trust evidence repair even for non-paid projections.
    with factory() as db:
        deadlines = queries.missing_deadlines(
            db,
            configuration.instance_tenant_id,
            configuration.instance_region,
            configuration.billing_worker_scan_batch_size,
        )
        for sub in deadlines:
            schedule_deadline(db, sub)
        db.commit()
    return max(repaired, len(deadlines))


def ensure_sweep(factory: SessionFactory, configuration: Settings) -> None:
    with factory() as db:
        # Stable deployment/origin key: the first proven storage scope can
        # appear after startup. Sweeps resolve that scope anew on each batch.
        coalesce(
            db,
            kind=SWEEP,
            key=configuration.lbx_external_billing_account_id,
            scope_kind="billing_account",
            reference=configuration.lbx_external_billing_account_id,
            due=as_utc(billing_reconciliation.database_now(db)),
            priority=1,
            payload={},
            hint=True,
        )
        db.commit()


def claim_work(
    factory: SessionFactory, configuration: Settings, lane: WorkLane, *, recipient_id: str | None = None
) -> WorkClaim | None:
    if lane == WorkLane.DELIVERY and recipient_id is None:
        raise ValueError("Delivery claims require a recipient")
    with factory() as db:
        now = as_utc(billing_reconciliation.database_now(db))
        row = queries.claimable(
            db,
            (SWEEP, EXPIRY, "external_create_deadline", BillingWorkKind.ALLOWANCE_EXHAUSTION)
            if lane == WorkLane.LOCAL
            else (BillingWorkKind.ACCESS_INVALIDATION,)
            if lane == WorkLane.DELIVERY
            else (*SOURCE_WORK_KINDS, BillingWorkKind.WIDGET_ACTIVATION_CHECK, BillingWorkKind.ONE_TIME_PURCHASE)
            if lane == WorkLane.NORMAL
            else SOURCE_WORK_KINDS,
            now,
            urgent=None if lane in (WorkLane.LOCAL, WorkLane.DELIVERY) else lane == WorkLane.URGENT,
            account=configuration.lbx_external_billing_account_id
            if lane in (WorkLane.LOCAL, WorkLane.DELIVERY)
            else connection_account(db, configuration),
            sweep_key=configuration.lbx_external_billing_account_id,
            local_scope=(configuration.instance_tenant_id, configuration.instance_region)
            if lane in (WorkLane.LOCAL, WorkLane.DELIVERY)
            else None,
            recipient_id=recipient_id,
            urgent_before=now + URGENT_TRUST_WINDOW,
            urgent_attempt_before=now - timedelta(seconds=URGENT_SECONDS),
        )
        if row is None:
            return None
        if row.work_kind == BillingWorkKind.SUBSCRIPTION_RECONCILIATION and row.work_state == BillingWorkState.RUNNING:
            payload = ReconciliationQueuePayload.from_job(row)
            if not payload.wakeup_supersedes_attempt(row):
                row.payload_document = payload.model_copy(update={"last_reclaimed_at": now}).model_dump(mode="json")
        row.lease_owner = str(uuid4())
        row.lease_expires_at = now + timedelta(seconds=configuration.billing_worker_io_timeout_seconds + 30)
        if row.work_kind != BillingWorkKind.WIDGET_ACTIVATION_CHECK:
            row.last_attempt_started_at = now
            row.attempt_count += 1
        row.work_state = "running"
        claim = WorkClaim(
            row.work_item_id,
            row.work_kind,
            row.scope_reference,
            row.lease_owner,
            row.enqueue_generation,
            now,
            row.lease_expires_at,
            row.recipient_id,
        )
        db.commit()
        # A failed/uncertain commit cannot return ownership or start HTTP.
        return claim


def verify_claim(db: Session, claim: WorkClaim) -> BillingWorkItem:
    row = queries.item(db, claim.id)
    now = as_utc(billing_reconciliation.database_now(db))
    if (
        row is None
        or row.work_state != "running"
        or row.work_kind != claim.kind
        or row.scope_reference != claim.reference
        or row.recipient_id != claim.recipient_id
        or row.lease_owner != claim.owner
        or row.lease_expires_at is None
        or as_utc(row.lease_expires_at) <= now
    ):
        raise BillingRefused("billing_work_stale", 409)
    return row


def verify_operation_claim(db: Session, claim: WorkClaim, operation_id: UUID) -> BillingWorkItem:
    if claim.kind != "external_create_recovery" or claim.reference != str(operation_id):
        raise BillingRefused("billing_work_stale", 409)
    return verify_claim(db, claim)


def finish(
    db: Session, row: BillingWorkItem, claim: WorkClaim, *, due: datetime | None, error: str | None = None
) -> None:
    if row.enqueue_generation != claim.generation:
        # A hint committed after claim survives even a successful result.
        row.work_state = "pending"
    else:
        row.work_state = "completed" if due is None else "pending"
        if due is not None:
            row.next_attempt_at = due
    row.last_error_classification = error
    row.lease_owner = None
    row.lease_expires_at = None


def spread_seconds(identity: UUID, interval: int) -> float:
    # Deterministic earlier-only 0..20% jitter; never exceeds max cadence.
    fraction = int.from_bytes(sha256(identity.bytes).digest()[:2], "big") / 65535
    return interval * (0.8 + 0.2 * fraction)


def schedule_reconciliation(
    db: Session,
    sub: ExternalSubscription,
    claim: WorkClaim | None,
    *,
    complete: bool,
    attempt_started_at: datetime | None = None,
    inventory_claim: WorkClaim | None = None,
    first_primary_proof: bool = False,
    can_retry_activation: bool = False,
) -> ActivationWakeup | None:
    """Return the covered signal whose schedule the linked inventory may refresh."""
    now = as_utc(billing_reconciliation.database_now(db))
    scope = billing_reconciliation.scope(db, sub.user_id, sub.product_id)
    allowance_end = (
        db.scalar(paid_access.latest_paid_allowance_end(sub.subscription_id))
        if scope and scope.primary_subscription_id == sub.subscription_id
        else None
    )
    boundary = min([as_utc(sub.projection_valid_until)] + ([as_utc(allowance_end)] if allowance_end else []))
    urgent = not complete or sub.financial_access_status != Financial.ALLOWED or boundary <= now + URGENT_TRUST_WINDOW

    def next_due(identity: UUID, started_at: datetime, interval: int) -> datetime:
        due = started_at + timedelta(seconds=spread_seconds(identity, interval))
        if not urgent:
            # Wake at entry into the urgent window rather than one normal
            # interval later. Date-only allowances supply no inferred deadline.
            due = min(due, boundary - URGENT_TRUST_WINDOW)
        return max(now + timedelta(seconds=1), due)

    if claim is not None:
        if claim.kind != RECONCILIATION or claim.reference != str(sub.subscription_id):
            raise BillingRefused("billing_work_stale", 409)
        row = verify_claim(db, claim)
        interval = URGENT_SECONDS if urgent else NORMAL_SECONDS
        if not complete:
            interval = min(URGENT_SECONDS, 30 * 2 ** min(row.attempt_count - 1, 4))
        due = next_due(claim.id, claim.started_at, interval)
        finish(db, row, claim, due=due, error=None if complete else "source_incomplete")
        row.priority = int(urgent or row.enqueue_generation != claim.generation)
        payload = ReconciliationQueuePayload.from_job(row)
        wakeup = payload.widget_wakeup
        if payload.activation_wakeup is None and wakeup is not None:
            if wakeup.generation <= claim.generation:
                wakeup = None
            elif (
                wakeup.generation == row.enqueue_generation
                and wakeup.running_attempt == ReconciliationAttempt.from_claim(row, claim)
            ):
                # The old claim has now established the ordinary schedule behind the Widget signal.
                regular_due, regular_priority = wakeup.ordinary_schedule(due, int(urgent))
                wakeup = wakeup.model_copy(
                    update={"original_due_at": regular_due, "original_priority": regular_priority}
                )
            if wakeup is not payload.widget_wakeup:
                row.payload_document = payload.model_copy(update={"widget_wakeup": wakeup}).model_dump(mode="json")
    else:
        due = next_due(sub.subscription_id, attempt_started_at or now, URGENT_SECONDS if urgent else NORMAL_SECONDS)
        # The locked read refreshes the row and would discard pending schedule changes.
        db.flush()
        row = queries.by_key(db, RECONCILIATION, key(sub), lock=True)
        payload = ReconciliationQueuePayload.from_job(row)
        if first_primary_proof and row is not None and inventory_claim is not None:
            payload = payload.with_inventory_activation(row, inventory_claim)
        if payload.activation_wakeup is None:
            hint = urgent and not retain_widget_schedule(db, sub, row, payload, inventory_claim, due)
            coalesce(
                db,
                kind=RECONCILIATION,
                key=key(sub),
                scope_kind="subscription",
                reference=str(sub.subscription_id),
                due=due,
                priority=int(urgent),
                payload=None,
                hint=hint,
            )
    signal = payload.activation_wakeup
    if row is not None and signal is not None:
        if first_primary_proof:
            due = next_due(row.work_item_id, attempt_started_at or now, URGENT_SECONDS)
        settle_activation_wakeup(
            row,
            payload,
            claim,
            now=now,
            due=due,
            priority=int(urgent or first_primary_proof),
            first_primary_proof=first_primary_proof,
            covered=not can_retry_activation or signal.covered(attempt_started_at, first_primary_proof),
        )
    # Source trust and the earliest conservative paid boundary share one row.
    schedule_deadline(db, sub, scope)
    return signal if first_primary_proof and inventory_claim is None else None


def retry_work(
    factory: SessionFactory,
    claim: WorkClaim,
    *,
    invalid: bool = False,
    error: str = "worker_attempt_failed",
    before_source_claim: bool = False,
) -> bool:
    """Acknowledge only a committed owned retry/quarantine; DB errors propagate."""
    with factory() as db:
        try:
            row = verify_claim(db, claim)
        except BillingRefused:
            return False
        now = as_utc(billing_reconciliation.database_now(db))
        due = max(now + timedelta(seconds=30), claim.expires_at + timedelta(seconds=1))
        if before_source_claim and claim.kind == RECONCILIATION and row.enqueue_generation == claim.generation:
            payload = ReconciliationQueuePayload.from_job(row)
            _, ordinary_due = payload.activation_schedule(claim.generation)
            signal = payload.signal_for_generation(claim.generation)
            if error == SUBSCRIPTION_RECONCILIATION_BUSY and signal is not None:
                if signal.covered_through is not None and signal.covered_through >= signal.latest_signal_at:
                    # A concurrent read committed its schedule while this worker still owned the job.
                    if ordinary_due is not None and ordinary_due > now:
                        due, row.priority = ordinary_due, signal.ordinary_priority
                        row.payload_document = payload.model_copy(update={"activation_wakeup": None}).model_dump(
                            mode="json"
                        )
                elif sub := billing_reconciliation.subscription(db, UUID(claim.reference)):
                    # Read without locking the subscription under the queue lock.
                    expiry = as_utc(sub.reconciliation_lease_expires_at or now)
                    fallback = expiry if ordinary_due is not None else due
                    due = fallback if expiry > now else min(now, as_utc(row.next_attempt_at))
            if ordinary_due is not None and ordinary_due > claim.started_at:
                due = min(due, ordinary_due)
        finish(db, row, claim, due=due, error=error)
        if claim.kind == "customer_inventory":
            row.priority = 1
        if invalid:
            row.work_state = "invalid"
            row.last_error_classification = "subscription_provenance_unproven"
        db.commit()
        return True


def finish_sweep(factory: SessionFactory, claim: WorkClaim, *, more: bool = False) -> None:
    with factory() as db:
        row = verify_claim(db, claim)
        finish(
            db,
            row,
            claim,
            due=as_utc(billing_reconciliation.database_now(db)) + timedelta(seconds=0 if more else SWEEP_SECONDS),
        )
        db.commit()


def expire_trust(factory: SessionFactory, claim: WorkClaim) -> None:
    with factory() as db:
        initial = billing_reconciliation.subscription(db, UUID(claim.reference))
        if initial is None:
            raise BillingRefused("subscription_not_found", 404)
        user = lock_user(db, initial.user_id)
        # Follow the same business lock order as authoritative apply.
        purchase = purchases.owned(db, initial.user_id, initial.purchase_intent_id, lock=True)
        if purchase is None or purchases.purchase_is_resolved(db, purchase.purchase_intent_id):
            raise BillingRefused("subscription_provenance_unproven", 409)
        purchases.operations(db, purchase.purchase_intent_id, lock=True)
        scope = billing_reconciliation.scope(db, initial.user_id, initial.product_id)
        sub = billing_reconciliation.subscription(db, initial.subscription_id, lock=True)
        now = as_utc(billing_reconciliation.database_now(db))
        cause = None
        if scope is not None and sub.latest_observation_id is not None:
            due = effective_deadline(scope) if scope.primary_subscription_id == sub.subscription_id else None
            deadline = min(as_utc(sub.projection_valid_until), due) if due else as_utc(sub.projection_valid_until)
            if deadline <= now:
                payload = {
                    **trust_expiry_payload(db, sub),
                    "access_basis_observation_id": str(scope.access_basis_observation_id) if due else None,
                    "deadline": deadline.isoformat(),
                }
                cause = BillingStateObservation(
                    observation_kind=BillingStateObservationKind.DETERMINISTIC_ACCESS_BOUNDARY,
                    external_billing_account_id=sub.external_billing_account_id,
                    user_id=sub.user_id,
                    product_id=sub.product_id,
                    access_scope_id=scope.access_scope_id,
                    subscription_id=sub.subscription_id,
                    basis_observation_id=UUID(payload["supporting_observation_id"]),
                    observed_at=now,
                    effective_at=deadline,
                    evidence_schema_version="subscription-trust-expiry:v1",
                    evidence_document=payload,
                    completeness_classification="local_deadline",
                    result_classification="source_trust_expired"
                    if as_utc(sub.projection_valid_until) <= now
                    else "effective_access_deadline",
                )
                db.add(cause)
        # Reduction only: this path never applies source proof or issues allowances.
        commit_paid_state(db, user, cause, now)
        row = verify_claim(db, claim)  # Queue ownership last; stale owner rolls back all writes.
        due = effective_deadline(scope) if scope and scope.primary_subscription_id == sub.subscription_id else None
        future = [value for value in (due, as_utc(sub.projection_valid_until)) if value and value > now]
        if cause is not None and row.enqueue_generation == claim.generation:
            # Repair pre-fix provenance without overwriting a newly scheduled boundary.
            row.payload_document = (
                {
                    **trust_expiry_payload(db, sub),
                    "access_basis_observation_id": str(scope.access_basis_observation_id) if due else None,
                    "deadline": min(future).isoformat(),
                }
                if future
                else dict(cause.evidence_document)
            )
        finish(db, row, claim, due=min(future) if future else None)

        db.commit()


def inspect_backlog(factory: SessionFactory, configuration: Settings) -> tuple[int, datetime | None, int]:
    with factory() as db:
        try:
            account = connection_account(db, configuration)
        except BillingRefused as error:
            if error.code != "billing_connection_conflict":
                raise
            account = None  # Local queue visibility does not require source admission.
        return queries.backlog(
            db,
            account,
            configuration.instance_tenant_id,
            configuration.instance_region,
            sweep_key=configuration.lbx_external_billing_account_id,
        )
