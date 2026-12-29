"""Selection contract on committed data and independent PostgreSQL connections."""

import asyncio
from datetime import UTC, datetime, timedelta
from threading import Barrier
from uuid import UUID

import httpx
import pytest
from sqlalchemy import Engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from app.composition.backend_consumers import initialize_backend_consumers
from app.composition.sources import SourceResources
from app.core.settings import Settings
from app.domains.billing import access_invalidation, work
from app.domains.billing.contracts import BillingRefused
from app.domains.billing.first_activation_contracts import (
    ActivationWakeup,
    ActivationWindowKey,
    ReconciliationAttempt,
    ReconciliationQueuePayload,
    WidgetInventoryWait,
    WidgetReconciliationWakeup,
)
from app.domains.billing.work_contracts import DeliveryLane, WorkLane, WorkClaim
from app.domains.catalog.contracts import SourceProvenance
from app.domains.purchases.contracts import Purchase
from app.infrastructure.queries import billing_reconciliation
from app.integrations.kernel.client import PlatformKernelClient
from app.integrations.lbx.client import LbxServerClient
from app.jobs.billing import BillingWorker
from app.models import (
    AccessInvalidationOutbox,
    BillingProductAccessScope,
    BillingWorkItem,
    BillingWorkKind as Kind,
    BillingWorkScope as Scope,
    BillingWorkState as State,
    ExternalSubscription,
    PurchaseIntent,
    PurchaseIntentState,
)
from app.models.enums import RESOLVED_PURCHASE_STATES
from apps.api.tests.factories.billing_claim import allowance, identity, seed_subscriptions
from apps.api.tests.factories.billing_worker import work_factory
from apps.api.tests.support.any709_step1 import step1_settings
from apps.api.tests.support.any709_step3 import PurchaseTransport
from apps.api.tests.support.backend_consumers import backend_consumer
from apps.api.tests.support.billing_activation import scenario as scenario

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
def anyio_backend() -> str:
    return "asyncio"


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
    "priority,trust,paid,attempt,read,due,primary,expected",
    [
        (1, False, False, None, OLD, NOW + TICK, True, None),
        (0, True, False, OLD, OLD, NOW + TICK, True, None),
        (0, True, False, None, OLD, NOW, True, URGENT),
        (0, False, False, None, OLD, NOW, True, NORMAL),
        (0, False, True, OLD, OLD + TICK, NOW + TICK, True, URGENT),
        (0, False, True, OLD + TICK, OLD, NOW + TICK, True, None),
        (1, True, True, OLD + TICK, OLD, NOW + TICK, True, None),
        (0, False, True, None, OLD, NOW + TICK, True, URGENT),
        (0, False, True, None, OLD + TICK, NOW + TICK, True, None),
        (0, False, True, OLD + TICK, OLD, NOW, True, URGENT),
        (0, False, True, OLD, OLD, NOW, False, NORMAL),
        (0, False, True, OLD, OLD, NOW + TICK, False, None),
    ],
)
def test_due_and_early_paid_promotion(
    postgres_session_factory: Factory,
    config: Settings,
    priority: int,
    trust: bool,
    paid: bool,
    attempt: datetime | None,
    read: datetime,
    due: datetime,
    primary: bool,
    expected: WorkLane | None,
) -> None:
    factory = postgres_session_factory
    with factory.begin() as db:
        seed_subscriptions(db, config, NOW)
        sub = db.get(ExternalSubscription, identity("subscription"))
        sub.projection_valid_until = NEAR if trust else NEAR + TICK
        sub.last_authoritative_read_at = read
        if not primary:
            db.get(BillingProductAccessScope, identity("scope")).primary_subscription_id = None
        db.add(allowance(1, OLD, NEAR if paid else NEAR + TICK))
        row = job(config, priority=priority, due=due)
        row.last_attempt_started_at = attempt
        db.add(row)
        key = row.work_item_id
    for lane in (URGENT, NORMAL):
        if lane != expected:
            assert work.claim_work(factory, config, lane) is None
    if expected:
        claim = work.claim_work(factory, config, expected)
        assert claim is not None and claim.id == key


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


@pytest.mark.parametrize("state", RESOLVED_PURCHASE_STATES)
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
    state: PurchaseIntentState,
    kind: Kind,
    lane: WorkLane,
) -> None:
    factory = postgres_session_factory
    operation = kind in (Kind.EXTERNAL_CREATE_RECOVERY, Kind.EXTERNAL_CREATE_DEADLINE, Kind.ONE_TIME_PURCHASE)
    with factory.begin() as db:
        seed_subscriptions(db, config, NOW, count=2)
        db.get(PurchaseIntent, identity("purchase")).state = state
        for i in (1, 2):
            ref = str(identity("operation" if operation else "subscription", i))
            row = job(
                config,
                i,
                kind=kind,
                priority=int(lane == URGENT),
                due=NOW - TICK if i == 1 else NOW,
                reference=ref,
                scope=Scope.CREATE_OPERATION if operation else Scope.SUBSCRIPTION,
                key=ref if kind == Kind.EXTERNAL_CREATE_RECOVERY else None,
            )
            db.add(row)
    claim = work.claim_work(factory, config, lane)
    assert claim and claim.id == identity(kind, 2)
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


@pytest.mark.parametrize("change", ["live", "no-deadline", "owner", "generation", "signal", "released", "due"])
def test_activation_signal_wait_is_specific_to_inventory_attempt(
    postgres_session_factory: Factory, config: Settings, change: str
) -> None:
    factory = postgres_session_factory
    with factory.begin() as db:
        inventory = job(config, kind=Kind.CUSTOMER_INVENTORY, scope=Scope.CUSTOMER, reference=str(identity("customer")))
        inventory.work_state = State.RUNNING
        inventory.lease_owner = "owner"
        inventory.lease_expires_at = NOW + TICK
        wait = WidgetInventoryWait(key=inventory.coalescing_key, owner="owner", generation=0)
        signal = ActivationWakeup(
            receipt_id=identity("receipt"),
            received_at=NOW,
            generation=0,
            latest_signal_at=NOW,
            widget_window=None,
            ordinary_priority=0,
            inventory_wait=wait,
            ordinary_due_at=None if change == "no-deadline" else NOW if change == "due" else NOW + TICK,
        )
        row = job(config, priority=1)
        row.payload_document = ReconciliationQueuePayload(activation_wakeup=signal).model_dump(mode="json")
        if change == "owner":
            inventory.lease_owner = "successor"
        elif change == "generation":
            inventory.enqueue_generation += 1
        elif change == "signal":
            row.enqueue_generation += 1
        elif change == "released":
            inventory.lease_owner = inventory.lease_expires_at = None
            inventory.work_state = State.COMPLETED
        db.add_all([inventory, row])
    claim = work.claim_work(factory, config, URGENT)
    if change in ("live", "no-deadline"):
        assert claim is None
    else:
        assert claim and claim.id == identity(work.RECONCILIATION)


@pytest.mark.parametrize("change", ["live", "fence", "window", "expired", "due", "no-wait"])
def test_widget_wait_requires_matching_window_and_source_fence(
    postgres_session_factory: Factory, config: Settings, change: str
) -> None:
    factory = postgres_session_factory
    with factory.begin() as db:
        seed_subscriptions(db, config, NOW)
        sub = db.get(ExternalSubscription, identity("subscription"))
        sub.reconciliation_lease_owner = "owner"
        sub.reconciliation_lease_expires_at = NOW if change == "expired" else NOW + TICK
        widget = job(config, kind=Kind.WIDGET_ACTIVATION_CHECK, due=NOW + TICK)
        row = job(config, priority=1)
        wakeup = WidgetReconciliationWakeup(
            window=ActivationWindowKey.from_job(widget),
            generation=0,
            running_attempt=None,
            original_due_at=NOW if change == "due" else NOW + TICK,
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
    if change == "live":
        assert claim is None
    else:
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


@pytest.mark.anyio
@pytest.mark.parametrize("count", [1, 3])
async def test_independent_workers_racing_for_same_queue(
    config: Settings, postgres_session_factory: Factory, count: int
) -> None:
    factory = postgres_session_factory
    with factory.begin() as db:
        for i in range(1, count + 1):
            row = job(config, i, priority=1)
            row.work_item_id = UUID(int=i)
            db.add(row)

    workers = [BillingWorker(config, factory, None) for _ in range(2)]
    barrier = Barrier(2)

    def compete(worker: BillingWorker) -> WorkClaim | None:
        barrier.wait(timeout=10)
        return work.claim_work(worker.factory, worker.configuration, URGENT)

    try:
        results = await asyncio.gather(*(worker.db(URGENT, compete, worker) for worker in workers))
        claims = [c for c in results if c]
        assert len(claims) == len({c.owner for c in claims}) == min(2, count)
        assert {c.id.int for c in claims} == set(range(1, min(2, count) + 1))
        with factory() as db:
            for claim in claims:
                saved = db.get(BillingWorkItem, claim.id)
                assert saved.work_state == State.RUNNING and saved.lease_owner == claim.owner
                assert (
                    saved.lease_expires_at
                    == claim.expires_at
                    == NOW + timedelta(seconds=config.billing_worker_io_timeout_seconds + 30)
                )
                assert saved.enqueue_generation == claim.generation == 0 and saved.attempt_count == 1
                assert saved.last_attempt_started_at == saved.next_attempt_at == NOW
    finally:
        for worker in workers:
            await worker.aclose()


@pytest.mark.parametrize("superseded", [False, True])
def test_exact_expiry_reclaim_and_newer_signal(
    config: Settings, postgres_session_factory: Factory, superseded: bool
) -> None:
    factory = postgres_session_factory
    with factory.begin() as db:
        seed_subscriptions(db, config, NOW)
        row = job(config, priority=1, due=NOW - TICK)
        db.add(row)
    first = work.claim_work(factory, config, URGENT)
    assert first is not None
    with factory.begin() as db:
        row = db.get(BillingWorkItem, first.id)
        row.lease_expires_at = NOW
        if superseded:
            row.enqueue_generation += 1
            wakeup = WidgetReconciliationWakeup(
                generation=1,
                window=ActivationWindowKey(work_item_id=identity("window"), generation=0),
                running_attempt=ReconciliationAttempt(generation=0, number=1),
                original_priority=1,
                original_due_at=None,
            )
            row.payload_document = ReconciliationQueuePayload(widget_wakeup=wakeup).model_dump(mode="json")
    second = work.claim_work(factory, config, URGENT)
    assert second and second.id == first.id and second.owner != first.owner
    assert second.generation == int(superseded)
    with factory.begin() as db:
        with pytest.raises(BillingRefused, match="billing_work_stale"):
            work.verify_claim(db, first)
        row = work.verify_claim(db, second)
        assert row.attempt_count == 2 and row.next_attempt_at == NOW - TICK
        payload = ReconciliationQueuePayload.from_job(row)
        assert payload.last_reclaimed_at == (None if superseded else NOW)
        assert (payload.widget_wakeup is not None) == superseded
        work.enroll_subscription(db, db.get(ExternalSubscription, identity("subscription")), hint=True)
    with factory.begin() as db:
        row = work.verify_claim(db, second)
        work.finish(db, row, second, due=NEAR)
    with factory() as db:
        row = db.get(BillingWorkItem, first.id)
        assert row.enqueue_generation == second.generation + 1 and row.next_attempt_at == NOW - TICK
        assert row.work_state == State.PENDING and row.lease_owner is row.lease_expires_at is None
        assert row.attempt_count == 2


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


def test_local_sweep_only_uses_due_deployment_key(config: Settings, postgres_session_factory: Factory) -> None:
    factory = postgres_session_factory
    with factory.begin() as db:
        for i, key in enumerate(("foreign", config.lbx_external_billing_account_id)):
            db.add(
                job(
                    config,
                    i,
                    kind=Kind.BILLING_ENROLLMENT_SWEEP,
                    scope=Scope.BILLING_ACCOUNT,
                    reference=key,
                    key=key,
                    due=NOW + (i - 1) * TICK,
                )
            )
    claim = work.claim_work(factory, config, LOCAL)
    assert claim and claim.id == identity(work.SWEEP, 1)
    assert work.claim_work(factory, config, LOCAL) is None


@pytest.mark.parametrize("lane", [LOCAL, DELIVERY])
def test_local_and_delivery_skip_source_urgency_sql(
    migrated_database: Engine, config: Settings, postgres_session_factory: Factory, lane: WorkLane
) -> None:
    statements: list[str] = []

    def capture(
        conn: object, cursor: object, statement: str, parameters: object, context: object, executemany: bool
    ) -> None:
        if "FOR UPDATE SKIP LOCKED" in statement:
            statements.append(statement)

    event.listen(migrated_database, "before_cursor_execute", capture)
    try:
        recipient = "platform-kernel" if lane == DELIVERY else None
        assert work.claim_work(postgres_session_factory, config, lane, recipient_id=recipient) is None
    finally:
        event.remove(migrated_database, "before_cursor_execute", capture)
    (selector,) = statements
    assert "projection_valid_until" not in selector
    assert "cycle_schema_version" not in selector
    assert "reconciliation_fencing_token" not in selector


def assert_owned_at_transport(factory: Factory, kind: Kind, recipient: str | None = None) -> None:
    with factory() as db:
        row = db.scalars(
            select(BillingWorkItem).where(BillingWorkItem.work_kind == kind).with_for_update(nowait=True)
        ).one()
        assert row.work_state == State.RUNNING and row.lease_owner and row.recipient_id == recipient
        assert row.lease_expires_at > row.last_attempt_started_at and row.attempt_count == 1


@pytest.mark.anyio
@pytest.mark.parametrize("commit", ["success", "rollback", "lost-ack"])
async def test_first_source_request_requires_acknowledged_claim(
    scenario: tuple[PurchaseTransport, SourceResources, Purchase],
    postgres_session_factory: Factory,
    monkeypatch: pytest.MonkeyPatch,
    commit: str,
) -> None:
    transport, _, _ = scenario
    factory = postgres_session_factory
    configuration = step1_settings()
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        if not calls:
            assert_owned_at_transport(factory, Kind.SUBSCRIPTION_RECONCILIATION)
        calls.append(request.method)
        return transport.respond(request)

    original_commit = Session.commit

    def fail(db: Session) -> None:
        if commit == "lost-ack":
            original_commit(db)
        raise RuntimeError("claim commit failed")

    client = LbxServerClient(configuration, transport=httpx.MockTransport(respond))
    worker = BillingWorker(configuration, factory, client)
    try:
        assert not await worker.tick(NORMAL)
        assert not calls
        if commit == "success":
            assert await worker.tick(URGENT)
            assert calls
        else:
            with monkeypatch.context() as patch:
                patch.setattr(Session, "commit", fail)
                with pytest.raises(RuntimeError, match="claim commit failed"):
                    await worker.tick(URGENT)
            assert not calls
            with factory() as db:
                row = db.scalars(select(BillingWorkItem).where(BillingWorkItem.work_kind == work.RECONCILIATION)).one()
                assert (row.lease_owner is not None) == (commit == "lost-ack")
                assert row.attempt_count == int(commit == "lost-ack")
                assert row.work_state == (State.RUNNING if commit == "lost-ack" else State.PENDING)
    finally:
        await worker.aclose()
        await client.aclose()


@pytest.mark.anyio
async def test_delivery_transport_sees_committed_recipient_claim(
    config: Settings,
    postgres_session_factory: Factory,
) -> None:
    factory = postgres_session_factory
    consumer = backend_consumer()
    recipient = consumer.consumer_id
    configuration = config.model_copy(update={"backend_consumers": (consumer,)})
    initialize_backend_consumers(configuration, factory)
    with factory.begin() as db:
        seed_subscriptions(db, configuration, NOW)
        db.add(
            AccessInvalidationOutbox(
                recipient_id=recipient,
                tenant_id=configuration.instance_tenant_id,
                region=configuration.instance_region,
                user_id=identity("user"),
                pending_revision=1,
                delivered_revision=0,
                next_attempt_at=NOW,
            )
        )
        access_invalidation.schedule_delivery(db, identity("user"), NOW, recipient_id=recipient)
    requests = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert_owned_at_transport(factory, Kind.ACCESS_INVALIDATION, recipient)
        requests.append(request.url.path)
        return httpx.Response(204)

    client = PlatformKernelClient(
        configuration, provenance=SourceProvenance.CONFIGURED_SOURCE, transport=httpx.MockTransport(respond)
    )
    worker = BillingWorker(configuration, factory, None, delivery_clients={recipient: client})
    try:
        assert await worker.tick(DeliveryLane(recipient))
        assert not await worker.tick(DeliveryLane(recipient))
        assert requests == ["/internal/v1/access-invalidations"]
    finally:
        await worker.aclose()
        await client.aclose()
