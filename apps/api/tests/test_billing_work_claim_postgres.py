"""Selection contract on committed data and independent PostgreSQL connections."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.settings import Settings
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


@pytest.fixture
def config(migrated_database: Engine, monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: NOW)
    return step1_settings()


def job(
    config: Settings,
    index: int = 1,
    *,
    priority: int = 0,
    due: datetime = NOW,
    kind: Kind = Kind.SUBSCRIPTION_RECONCILIATION,
    scope: Scope = Scope.SUBSCRIPTION,
    reference: str | None = None,
    key: str | None = None,
) -> BillingWorkItem:
    ref = reference or str(identity("subscription", index))
    row = work_factory(
        kind=kind,
        key=key or f"{config.lbx_external_billing_account_id}:{ref}",
        reference=ref,
        due=due,
        priority=priority,
    )
    row.work_item_id = identity(kind, index)
    row.scope_kind = scope
    return row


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
    postgres_session_factory: Factory,
    config: Settings,
    attempt: datetime | None,
    read: datetime,
    due: datetime,
    primary: bool,
    expected: WorkLane | None,
) -> None:
    factory = postgres_session_factory
    with factory.begin() as db:
        seed_subscriptions(db, config, NOW)
        db.get(ExternalSubscription, identity("subscription")).last_authoritative_read_at = read
        if not primary:
            db.get(BillingProductAccessScope, identity("scope")).primary_subscription_id = None
        row = job(config, due=due)
        row.last_attempt_started_at = attempt
        db.add_all([row, allowance(1, OLD, NEAR)])
    for lane in (URGENT, NORMAL):
        if lane != expected:
            assert work.claim_work(factory, config, lane) is None
    if expected:
        claim = work.claim_work(factory, config, expected)
        assert claim and claim.id == identity(work.RECONCILIATION)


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
    postgres_session_factory: Factory, config: Settings, tie: bool, latest: datetime | None, expected: WorkLane
) -> None:
    factory = postgres_session_factory
    with factory.begin() as db:
        seed_subscriptions(db, config, NOW)
        previous = allowance(1, OLD, NEAR + TICK if expected == URGENT else NEAR)
        current = allowance(1, OLD if tie else NOW, latest, cycle=2)
        previous.allowance_id, current.allowance_id = (UUID(int=1), UUID(int=2)) if tie else (UUID(int=2), UUID(int=1))
        db.add_all([previous, current, job(config)])
    assert work.claim_work(factory, config, NORMAL if expected == URGENT else URGENT) is None
    assert work.claim_work(factory, config, expected) is not None


@pytest.mark.parametrize(
    "kind,lane",
    [
        (Kind.SUBSCRIPTION_RECONCILIATION, URGENT),
        (Kind.SUBSCRIPTION_TRUST_EXPIRY, LOCAL),
        (Kind.WIDGET_ACTIVATION_CHECK, NORMAL),
        (Kind.EXTERNAL_CREATE_RECOVERY, URGENT),
        (Kind.EXTERNAL_CREATE_DEADLINE, LOCAL),
        (Kind.ONE_TIME_PURCHASE, NORMAL),
    ],
)
def test_resolved_purchase_exclusion_by_kind(
    config: Settings,
    postgres_session_factory: Factory,
    kind: Kind,
    lane: WorkLane,
) -> None:
    factory = postgres_session_factory
    operation = kind in (Kind.EXTERNAL_CREATE_RECOVERY, Kind.EXTERNAL_CREATE_DEADLINE, Kind.ONE_TIME_PURCHASE)
    with factory.begin() as db:
        seed_subscriptions(db, config, NOW, count=3)
        db.get(PurchaseIntent, identity("purchase", 1)).state = PurchaseIntentState.RESOLVED_NO_EXTERNAL_EFFECT
        db.get(PurchaseIntent, identity("purchase", 2)).state = PurchaseIntentState.RESOLVED_EXTERNAL_TERMINAL
        for i in (1, 2, 3):
            ref = str(identity("operation" if operation else "subscription", i))
            row = job(
                config,
                i,
                kind=kind,
                priority=int(lane == URGENT),
                due=NOW - TICK if i < 3 else NOW,
                reference=ref,
                scope=Scope.CREATE_OPERATION if operation else Scope.SUBSCRIPTION,
                key=ref if kind == Kind.EXTERNAL_CREATE_RECOVERY else None,
            )
            db.add(row)
    claim = work.claim_work(factory, config, lane)
    assert claim and claim.id == identity(kind, 3)
    assert work.claim_work(factory, config, lane) is None


def test_escaped_retained_account_and_operation_fallback(config: Settings, postgres_session_factory: Factory) -> None:
    factory = postgres_session_factory
    account = "account_1%/test"
    with factory.begin() as db:
        seed_subscriptions(db, config, NOW, account=account)
        for i, prefix in enumerate(("accountX1xx/test", account + "-other", config.lbx_external_billing_account_id)):
            db.add(job(config, i, key=f"{prefix}:other", priority=1, due=NOW - timedelta(minutes=1)))
        db.add(job(config, 4, key=account, priority=1, due=NOW - 2 * TICK))
        db.add(job(config, 5, key=f"{account}:valid", priority=1, due=NOW - TICK))
        op = identity("operation")
        for i, ref in enumerate((str(op).upper(), op.hex, "not-a-uuid", str(op))):
            db.add(
                job(
                    config,
                    i,
                    kind=Kind.EXTERNAL_CREATE_RECOVERY,
                    scope=Scope.CREATE_OPERATION,
                    reference=ref,
                    key=ref,
                    priority=1,
                    due=NOW + (i - 3) * TICK,
                )
            )
    for expected in (
        identity(work.RECONCILIATION, 4),
        identity(work.RECONCILIATION, 5),
        identity(Kind.EXTERNAL_CREATE_RECOVERY, 3),
    ):
        claim = work.claim_work(factory, config, URGENT)
        assert claim and claim.id == expected
    assert work.claim_work(factory, config, URGENT) is None


@pytest.mark.parametrize("paid", [False, True], ids=["trust", "paid"])
def test_mixed_references_keep_exact_text_eligibility(
    config: Settings, postgres_session_factory: Factory, paid: bool
) -> None:
    factory = postgres_session_factory
    sub = identity("subscription")
    ref = str(sub)
    nonmatches = (ref.upper(), sub.hex, "not-a-uuid", "{" + ref + "}", "x" + ref[1:], ref + "\n")
    with factory.begin() as db:
        seed_subscriptions(db, config, NOW)
        if paid:
            db.add(allowance(1, OLD, NEAR))
        else:
            db.get(ExternalSubscription, sub).projection_valid_until = NEAR
        for i, other in enumerate(nonmatches):
            db.add(job(config, i, reference=other, due=NOW + (i - len(nonmatches)) * TICK))
        db.add(job(config, len(nonmatches), reference=ref))
        # A missing subscription supplies no read time when the attempt is also absent.
        db.add(job(config, len(nonmatches) + 1, due=NOW + TICK))
        db.add(job(config, kind=Kind.WIDGET_ACTIVATION_CHECK, key=config.lbx_external_billing_account_id + ":wrong"))
    claim = work.claim_work(factory, config, URGENT)
    assert claim and claim.id == identity(work.RECONCILIATION, len(nonmatches))
    assert work.claim_work(factory, config, URGENT) is None
    for i in range(len(nonmatches)):
        claim = work.claim_work(factory, config, NORMAL)
        assert claim and claim.id == identity(work.RECONCILIATION, i)
    assert work.claim_work(factory, config, NORMAL) is None


@pytest.mark.parametrize(
    "owner,inventory_generation,signal_generation,ordinary_due,blocked",
    [
        ("owner", 0, 0, None, True),
        ("owner", 0, 0, NOW + TICK, True),
        ("owner", 0, 0, NOW, False),
        ("successor", 0, 0, NOW + TICK, False),
        ("owner", 1, 0, NOW + TICK, False),
        ("owner", 0, 1, NOW + TICK, False),
    ],
)
def test_activation_wait_requires_the_same_inventory_attempt(
    postgres_session_factory: Factory,
    config: Settings,
    owner: str,
    inventory_generation: int,
    signal_generation: int,
    ordinary_due: datetime | None,
    blocked: bool,
) -> None:
    inventory = job(config, kind=Kind.CUSTOMER_INVENTORY, scope=Scope.CUSTOMER, reference=str(identity("customer")))
    inventory.work_state = State.RUNNING
    inventory.lease_owner, inventory.lease_expires_at = owner, NOW + TICK
    inventory.enqueue_generation = inventory_generation
    signal = ActivationWakeup(
        receipt_id=identity("receipt"),
        received_at=NOW,
        generation=0,
        latest_signal_at=NOW,
        widget_window=None,
        ordinary_priority=0,
        inventory_wait=WidgetInventoryWait(key=inventory.coalescing_key, owner="owner", generation=0),
        ordinary_due_at=ordinary_due,
    )
    row = job(config, priority=1)
    row.enqueue_generation = signal_generation
    row.payload_document = ReconciliationQueuePayload(activation_wakeup=signal).model_dump(mode="json")
    with postgres_session_factory.begin() as db:
        db.add_all([inventory, row])
    claim = work.claim_work(postgres_session_factory, config, URGENT)
    assert (claim.id if claim else None) == (None if blocked else identity(work.RECONCILIATION))


@pytest.mark.parametrize("change", ["fence", "window", "no-wait"])
def test_widget_wait_requires_matching_window_and_source_fence(
    postgres_session_factory: Factory, config: Settings, change: str
) -> None:
    factory = postgres_session_factory
    with factory.begin() as db:
        seed_subscriptions(db, config, NOW)
        sub = db.get(ExternalSubscription, identity("subscription"))
        sub.reconciliation_lease_owner = "owner"
        sub.reconciliation_lease_expires_at = NOW + TICK
        widget = job(config, kind=Kind.WIDGET_ACTIVATION_CHECK, due=NOW + TICK)
        row = job(config, priority=1)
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
    claim = work.claim_work(factory, config, URGENT)
    assert claim and claim.id == identity(work.RECONCILIATION)


@pytest.mark.parametrize("lane", [NORMAL, URGENT])
def test_skip_locked_and_long_ineligible_prefix_preserve_due_order(
    config: Settings, postgres_session_factory: Factory, lane: WorkLane
) -> None:
    factory = postgres_session_factory
    priority = int(lane == URGENT)
    with factory.begin() as db:
        for i in range(150):
            row = job(config, i, priority=priority, due=NOW - timedelta(seconds=10))
            if i % 2:
                row.lease_owner, row.lease_expires_at = "busy", NOW + TICK
            else:
                row.coalescing_key = f"foreign:{i}"
            db.add(row)
        for i in (3, 2, 1):
            row = job(config, 150 + i, priority=priority * i, due=NOW - TICK if i == 1 else NOW)
            row.work_item_id = UUID(int=i)
            db.add(row)
        # Priority alone cannot bypass the due time.
        db.add(job(config, 154, priority=priority, due=NOW + TICK))
        if lane == NORMAL:
            db.add(job(config, kind=Kind.WIDGET_ACTIVATION_CHECK, due=NOW - timedelta(days=1), priority=1))
    with factory() as holder:
        assert holder.get(BillingWorkItem, UUID(int=1), with_for_update=True) is not None
        for i in (2, 3):
            claim = work.claim_work(factory, config, lane)
            assert claim and claim.id == UUID(int=i)
        if lane == NORMAL:
            widget = work.claim_work(factory, config, lane)
            assert widget and widget.kind == Kind.WIDGET_ACTIVATION_CHECK
            with factory() as db:
                saved = db.get(BillingWorkItem, widget.id)
                assert saved.lease_owner == widget.owner and saved.work_state == State.RUNNING
                assert saved.attempt_count == 0 and saved.last_attempt_started_at is None
        assert work.claim_work(factory, config, lane) is None
    claim = work.claim_work(factory, config, lane)
    assert claim and claim.id == UUID(int=1)


@pytest.mark.parametrize(
    "kind,scope,ref",
    [
        (Kind.SUBSCRIPTION_TRUST_EXPIRY, Scope.SUBSCRIPTION, "subscription"),
        (Kind.EXTERNAL_CREATE_DEADLINE, Scope.CREATE_OPERATION, "operation"),
        (Kind.ALLOWANCE_EXHAUSTION, Scope.ALLOWANCE, "allowance-1"),
        (Kind.ACCESS_INVALIDATION, Scope.USER, "user"),
    ],
)
def test_local_and_delivery_scope(
    config: Settings, postgres_session_factory: Factory, kind: Kind, scope: Scope, ref: str
) -> None:
    factory = postgres_session_factory
    recipient = "platform-kernel" if kind == Kind.ACCESS_INVALIDATION else None
    lane = DELIVERY if recipient else LOCAL
    with factory.begin() as db:
        seed_subscriptions(db, config, NOW)
        db.add(allowance(1, OLD, NEAR))
        if lane == LOCAL:
            sweep = Kind.BILLING_ENROLLMENT_SWEEP
            db.add(job(config, kind=sweep, scope=Scope.BILLING_ACCOUNT, reference="foreign", key="foreign", due=OLD))
        for i, value in enumerate(("not-a-uuid", str(identity(ref)).upper(), str(identity(ref)))):
            row = job(config, i, kind=kind, scope=scope, reference=value, due=NOW + (i - 2) * TICK, priority=1)
            row.recipient_id = recipient
            db.add(row)
    for field in ("instance_tenant_id", "instance_region"):
        other = config.model_copy(update={field: "foreign"})
        assert work.claim_work(factory, other, lane, recipient_id=recipient) is None
    if recipient:
        with pytest.raises(ValueError, match="recipient"):
            work.claim_work(factory, config, lane)
        assert work.claim_work(factory, config, lane, recipient_id="other") is None
    claim = work.claim_work(factory, config, lane, recipient_id=recipient)
    assert claim and claim.id == identity(kind, 2) and claim.recipient_id == recipient
    assert work.claim_work(factory, config, lane, recipient_id=recipient) is None
