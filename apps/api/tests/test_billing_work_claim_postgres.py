"""Selection contract on committed data and independent PostgreSQL connections."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.domains.billing import work
from app.domains.billing.first_activation_contracts import (
    ActivationWakeup,
    ActivationWindowKey,
    ReconciliationQueuePayload,
    WidgetInventoryWait,
    WidgetReconciliationWakeup,
)
from app.domains.billing.work_contracts import WorkLane
from app.infrastructure.queries import billing_reconciliation
from app.models import (
    BillingProductAccessScope,
    BillingWorkItem,
    BillingWorkKind as Kind,
    BillingWorkScope as Scope,
    BillingWorkState as State,
    ExternalSubscription,
    PurchaseIntent,
    PurchaseIntentState,
)
from apps.api.tests.factories.billing_claim import allowance, identity, seed_subscriptions
from apps.api.tests.factories.billing_worker import work_factory
from apps.api.tests.support.any709_step1 import step1_settings

NOW = datetime(2030, 1, 1, tzinfo=UTC)
TICK = timedelta(microseconds=1)
NEAR = NOW + timedelta(minutes=30)
OLD = NOW - timedelta(minutes=5)
URGENT = WorkLane.URGENT
NORMAL = WorkLane.NORMAL
LOCAL = WorkLane.LOCAL
DELIVERY = WorkLane.DELIVERY
Factory = sessionmaker[Session]
ACCOUNT = "account_1%/test"


@pytest.fixture
def factory(migrated_database: Engine, postgres_session_factory: Factory, monkeypatch: pytest.MonkeyPatch) -> Factory:
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: NOW)
    with postgres_session_factory.begin() as db:
        seed_subscriptions(db, step1_settings(), NOW, count=3, account=ACCOUNT)
    return postgres_session_factory


def job(
    index: int = 1,
    *,
    kind: Kind = Kind.SUBSCRIPTION_RECONCILIATION,
    scope: Scope = Scope.SUBSCRIPTION,
    ref: str | None = None,
    key: str | None = None,
    priority: int = 0,
    due: datetime = NOW,
) -> BillingWorkItem:
    ref = ref or str(identity("subscription", index))
    row = work_factory(kind=kind, key=key or f"{ACCOUNT}:{ref}", reference=ref, due=due, priority=priority)
    row.work_item_id = identity(kind, index)
    row.scope_kind = scope
    return row


def claim_id(factory: Factory, lane: WorkLane, recipient: str | None = None) -> UUID | None:
    claim = work.claim_work(factory, step1_settings(), lane, recipient_id=recipient)
    if claim:
        assert claim.recipient_id == recipient
        return claim.id
    return None


@pytest.mark.parametrize(
    "attempt,read,due,primary,expected",
    [
        (OLD, OLD + TICK, NOW + TICK, True, URGENT),
        (OLD + TICK, OLD, NOW + TICK, True, None),
        (None, OLD, NOW + TICK, True, URGENT),
        (None, OLD + TICK, NOW + TICK, True, None),
        (OLD + TICK, OLD, NOW, True, URGENT),
        (OLD, OLD, NOW, False, NORMAL),
        (OLD, OLD, NOW + TICK, False, None),
    ],
)
def test_paid_promotion_uses_attempt_then_read_only_for_early_claims(
    factory: Factory,
    attempt: datetime | None,
    read: datetime,
    due: datetime,
    primary: bool,
    expected: WorkLane | None,
) -> None:
    with factory.begin() as db:
        db.get_one(ExternalSubscription, identity("subscription")).last_authoritative_read_at = read
        if not primary:
            db.get_one(BillingProductAccessScope, identity("scope")).primary_subscription_id = None
        row = job(due=due)
        row.last_attempt_started_at = attempt
        db.add_all([row, allowance(1, OLD, NEAR)])
    for lane in (URGENT, NORMAL):
        if lane != expected:
            assert claim_id(factory, lane) is None
    if expected:
        assert claim_id(factory, expected) == identity(work.RECONCILIATION)


@pytest.mark.parametrize(
    "tie,latest,expected",
    [
        (False, None, NORMAL),
        (True, None, NORMAL),
        (True, NEAR, URGENT),
        (False, NEAR + TICK, NORMAL),
    ],
)
def test_last_issued_cycle_wins_even_with_null_end(
    factory: Factory, tie: bool, latest: datetime | None, expected: WorkLane
) -> None:
    with factory.begin() as db:
        previous = allowance(1, OLD, NEAR + TICK if expected == URGENT else NEAR)
        current = allowance(1, OLD if tie else NOW, latest, cycle=2)
        previous.allowance_id, current.allowance_id = (UUID(int=1), UUID(int=2)) if tie else (UUID(int=2), UUID(int=1))
        db.add_all([previous, current, job()])
    assert claim_id(factory, NORMAL if expected == URGENT else URGENT) is None
    assert claim_id(factory, expected) == identity(work.RECONCILIATION)


@pytest.mark.parametrize(
    "kind,lane,scope",
    [
        (Kind.SUBSCRIPTION_RECONCILIATION, URGENT, Scope.SUBSCRIPTION),
        (Kind.SUBSCRIPTION_TRUST_EXPIRY, LOCAL, Scope.SUBSCRIPTION),
        (Kind.WIDGET_ACTIVATION_CHECK, NORMAL, Scope.SUBSCRIPTION),
        (Kind.EXTERNAL_CREATE_RECOVERY, URGENT, Scope.CREATE_OPERATION),
        (Kind.EXTERNAL_CREATE_DEADLINE, LOCAL, Scope.CREATE_OPERATION),
        (Kind.ONE_TIME_PURCHASE, NORMAL, Scope.CREATE_OPERATION),
    ],
)
def test_resolved_purchase_exclusion_by_kind(factory: Factory, kind: Kind, lane: WorkLane, scope: Scope) -> None:
    with factory.begin() as db:
        db.get_one(PurchaseIntent, identity("purchase", 1)).state = PurchaseIntentState.RESOLVED_NO_EXTERNAL_EFFECT
        db.get_one(PurchaseIntent, identity("purchase", 2)).state = PurchaseIntentState.RESOLVED_EXTERNAL_TERMINAL
        for i in (1, 2, 3):
            ref = str(identity("operation" if scope == Scope.CREATE_OPERATION else "subscription", i))
            priority = int(lane == URGENT or kind == Kind.WIDGET_ACTIVATION_CHECK)
            row = job(i, kind=kind, scope=scope, ref=ref, priority=priority, due=NOW + (i - 3) * TICK)
            if kind == Kind.EXTERNAL_CREATE_RECOVERY:
                row.coalescing_key = ref
            db.add(row)
    assert claim_id(factory, lane) == identity(kind, 3)
    assert claim_id(factory, lane) is None
    if kind == Kind.WIDGET_ACTIVATION_CHECK:
        with factory() as db:
            saved = db.get_one(BillingWorkItem, identity(kind, 3))
            assert saved.work_state == State.RUNNING and saved.lease_owner
            assert saved.attempt_count == 0 and saved.last_attempt_started_at is None


def test_escaped_retained_account_and_operation_fallback(factory: Factory) -> None:
    recovery = Kind.EXTERNAL_CREATE_RECOVERY
    with factory.begin() as db:
        for i, prefix in enumerate(
            ("accountX1xx/test", ACCOUNT + "-other", step1_settings().lbx_external_billing_account_id)
        ):
            db.add(job(i, key=f"{prefix}:other", priority=1, due=OLD))
        db.add(job(4, key=ACCOUNT, priority=1, due=NOW - 2 * TICK))
        db.add(job(5, key=f"{ACCOUNT}:valid", priority=1, due=NOW - TICK))
        op = identity("operation")
        for i, ref in enumerate((str(op).upper(), op.hex, "not-a-uuid", str(op))):
            row = job(i, kind=recovery, scope=Scope.CREATE_OPERATION, ref=ref, key=ref, priority=1)
            row.next_attempt_at = NOW + (i - 3) * TICK
            db.add(row)
    assert claim_id(factory, URGENT) == identity(work.RECONCILIATION, 4)
    assert claim_id(factory, URGENT) == identity(work.RECONCILIATION, 5)
    assert claim_id(factory, URGENT) == identity(recovery, 3)
    assert claim_id(factory, URGENT) is None


@pytest.mark.parametrize("paid", [False, True], ids=["trust", "paid"])
def test_mixed_references_keep_exact_text_eligibility(factory: Factory, paid: bool) -> None:
    sub = identity("subscription")
    ref = str(sub)
    nonmatches = (ref.upper(), sub.hex, "not-a-uuid", "{" + ref + "}", "x" + ref[1:], ref + "\n")
    with factory.begin() as db:
        if paid:
            db.add(allowance(1, OLD, NEAR))
        else:
            db.get_one(ExternalSubscription, sub).projection_valid_until = NEAR
        for i, other in enumerate(nonmatches):
            db.add(job(i, ref=other, due=NOW + (i - len(nonmatches)) * TICK))
        db.add(job(len(nonmatches), ref=ref))
        # A missing subscription supplies no read time when the attempt is also absent.
        db.add(job(len(nonmatches) + 1, due=NOW + TICK))
        db.add(job(kind=Kind.WIDGET_ACTIVATION_CHECK, key=ACCOUNT + ":wrong"))
    assert claim_id(factory, URGENT) == identity(work.RECONCILIATION, len(nonmatches))
    assert claim_id(factory, URGENT) is None
    for i in range(len(nonmatches)):
        assert claim_id(factory, NORMAL) == identity(work.RECONCILIATION, i)
    assert claim_id(factory, NORMAL) is None


def test_unscheduled_activation_wait_ends_on_new_inventory_generation(factory: Factory) -> None:
    inventory = job(kind=Kind.CUSTOMER_INVENTORY, scope=Scope.CUSTOMER, ref=str(identity("customer")))
    inventory.work_state = State.RUNNING
    inventory.lease_owner, inventory.lease_expires_at = "owner", NOW + TICK
    signal = ActivationWakeup(
        receipt_id=identity("receipt"),
        received_at=NOW,
        generation=0,
        latest_signal_at=NOW,
        widget_window=None,
        ordinary_priority=0,
        inventory_wait=WidgetInventoryWait(key=inventory.coalescing_key, owner="owner", generation=0),
        ordinary_due_at=None,
    )
    row = job(priority=1)
    row.payload_document = ReconciliationQueuePayload(activation_wakeup=signal).model_dump(mode="json")
    with factory.begin() as db:
        db.add_all([inventory, row])
    assert claim_id(factory, URGENT) is None
    with factory.begin() as db:
        db.get_one(BillingWorkItem, identity(Kind.CUSTOMER_INVENTORY)).enqueue_generation += 1
    assert claim_id(factory, URGENT) == identity(work.RECONCILIATION)


@pytest.mark.parametrize("change", ["fence", "window", "no-wait"])
def test_widget_wait_requires_matching_window_and_source_fence(factory: Factory, change: str) -> None:
    with factory.begin() as db:
        sub = db.get_one(ExternalSubscription, identity("subscription"))
        sub.reconciliation_lease_owner = "owner"
        sub.reconciliation_lease_expires_at = NOW + TICK
        widget = job(kind=Kind.WIDGET_ACTIVATION_CHECK, due=NOW + TICK)
        row = job(priority=1)
        wakeup = WidgetReconciliationWakeup(
            window=ActivationWindowKey.from_job(widget),
            generation=0,
            running_attempt=None,
            original_due_at=NOW + TICK,
            original_priority=0,
            source_wait_fence=None if change == "no-wait" else sub.reconciliation_fencing_token,
        )
        if change == "window":
            widget.enqueue_generation += 1
        if change == "fence":
            sub.reconciliation_fencing_token += 1
        row.payload_document = ReconciliationQueuePayload(widget_wakeup=wakeup).model_dump(mode="json")
        db.add_all([widget, row])
    assert claim_id(factory, URGENT) == identity(work.RECONCILIATION)


@pytest.mark.parametrize("lane", [NORMAL, URGENT])
def test_skip_locked_and_long_ineligible_prefix_preserve_due_order(factory: Factory, lane: WorkLane) -> None:
    priority = int(lane == URGENT)
    with factory.begin() as db:
        for i in range(150):
            row = job(i, priority=priority, due=OLD)
            if i % 2:
                row.lease_owner, row.lease_expires_at = "busy", NOW + TICK
            else:
                row.coalescing_key = f"foreign:{i}"
            db.add(row)
        for i in (3, 2, 1):
            row = job(150 + i, priority=priority * i, due=NOW - TICK if i == 1 else NOW)
            row.work_item_id = UUID(int=i)
            db.add(row)
        # Priority alone cannot bypass the due time.
        db.add(job(154, priority=priority, due=NOW + TICK))
    with factory() as holder:
        holder.get_one(BillingWorkItem, UUID(int=1), with_for_update=True)
        assert claim_id(factory, lane) == UUID(int=2)
        assert claim_id(factory, lane) == UUID(int=3)
        assert claim_id(factory, lane) is None
    assert claim_id(factory, lane) == UUID(int=1)


@pytest.mark.parametrize(
    "kind,scope,ref",
    [
        (Kind.SUBSCRIPTION_TRUST_EXPIRY, Scope.SUBSCRIPTION, "subscription"),
        (Kind.EXTERNAL_CREATE_DEADLINE, Scope.CREATE_OPERATION, "operation"),
        (Kind.ALLOWANCE_EXHAUSTION, Scope.ALLOWANCE, "allowance-1"),
        (Kind.ACCESS_INVALIDATION, Scope.USER, "user"),
    ],
)
def test_local_and_delivery_scope(factory: Factory, kind: Kind, scope: Scope, ref: str) -> None:
    recipient = "platform-kernel" if kind == Kind.ACCESS_INVALIDATION else None
    lane = DELIVERY if recipient else LOCAL
    with factory.begin() as db:
        db.add(allowance(1, OLD, NEAR))
        if lane == LOCAL:
            sweep = Kind.BILLING_ENROLLMENT_SWEEP
            db.add(job(kind=sweep, scope=Scope.BILLING_ACCOUNT, ref="foreign", key="foreign", due=OLD))
        for i, value in enumerate(("not-a-uuid", str(identity(ref)).upper(), str(identity(ref)))):
            row = job(i, kind=kind, scope=scope, ref=value, due=NOW + (i - 2) * TICK, priority=1)
            row.recipient_id = recipient
            db.add(row)
    for field in ("instance_tenant_id", "instance_region"):
        other = step1_settings().model_copy(update={field: "foreign"})
        assert work.claim_work(factory, other, lane, recipient_id=recipient) is None
    if recipient:
        with pytest.raises(ValueError, match="recipient"):
            claim_id(factory, lane)
        assert claim_id(factory, lane, "other") is None
    assert claim_id(factory, lane, recipient) == identity(kind, 2)
    assert claim_id(factory, lane, recipient) is None
