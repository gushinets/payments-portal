"""Disposable PostgreSQL, two competing handlers and synthetic LBX only."""

from __future__ import annotations

import asyncio
import copy
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from threading import Event
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.composition.purchase_observation import prepared_subscription_observation as _observation
from app.composition.reconciliation import reconcile_subscription
from app.domains.billing import reconciliation, work
from app.domains.billing.contracts import BillingRefused
from app.domains.billing.reconciliation_contracts import ReconciliationResult, ReconciliationSubject, SubscriptionProof
from app.domains.billing.reconciliation_evidence import LockedReconciliation
from app.domains.billing.work_contracts import WorkClaim, WorkLane
from app.domains.catalog.link_publication import publish_product_link
from app.domains.catalog.product_link import current_offer_fingerprint
from app.domains.purchases import financial, service
from app.domains.purchases.contracts import Purchase
from app.integrations.lbx.financial import NewAgreement, NewSubscription, Subscription
from app.jobs.billing import BillingWorker
from app.models import (
    BillingWorkItem,
    ExternalSubscription,
    ExternalSubscriptionLifecycleStatus as Lifecycle,
    ExternalSubscriptionFinancialAccessStatus as Financial,
    BillingStateObservation,
    BillingStateObservationKind,
    BillingProductAccessScope,
    CommercialMappingRevision,
    CommercialProductHead,
    PaidAccessState,
    PurchasedAllowance,
    AccessInvalidationOutbox,
    ExternalCreateOperationKind as Kind,
)
from apps.api.tests.factories.original_operation import original_proof
from apps.api.tests.support.any709_step1 import link_document, link_selection, step1_settings
from apps.api.tests.test_any709_step3_postgres import TOKEN
from apps.api.tests.test_billing_subscription_reconciliation_postgres import scenario as scenario, activate
from apps.api.tests.factories.billing_worker import work_factory

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def jobs(factory: sessionmaker[Session], kind: str = work.RECONCILIATION) -> list[BillingWorkItem]:
    with factory() as db:
        return list(
            db.scalars(
                select(BillingWorkItem)
                .where(BillingWorkItem.work_kind == kind)
                .order_by(BillingWorkItem.scope_reference)
            )
        )


def subs(factory: sessionmaker[Session]) -> list[ExternalSubscription]:
    with factory() as db:
        return list(db.scalars(select(ExternalSubscription).order_by(ExternalSubscription.product_id)))


def historical_link(
    factory: sessionmaker[Session],
    template: Purchase,
    transport: object,
    product: str,
    number: int,
    *,
    uncertain_agreement: bool = False,
    uncertain_subscription: bool = False,
    tariff_id: int = 701,
) -> Purchase:
    """Construct accepted historical fixtures via real local acceptance/bind paths.

    Historical eligibility does not consult today's Kernel enablement. Retarget
    the current offer owner when reusing its tariff, preserving historical pins
    for enabled and disabled products. No external CREATE runs.
    """
    config = step1_settings()
    if tariff_id == template.accepted.selection.tariff_id:
        with factory() as db:
            owner, revision = db.execute(
                select(CommercialProductHead.product_id, CommercialProductHead.revision_number)
                .join(
                    CommercialMappingRevision,
                    CommercialMappingRevision.mapping_revision_id == CommercialProductHead.mapping_revision_id,
                )
                .where(
                    CommercialProductHead.external_billing_account_id == template.account_id,
                    CommercialMappingRevision.billing_offer_id == template.accepted.selection.billing_offer_id,
                )
            ).one()
        publish_product_link(
            factory,
            evaluation=link_document(selection=link_selection(product_id=owner, tariff_id=701 + number)),
            expected_previous_revision=revision,
            deadline=time.monotonic() + 5,
            lock_timeout_seconds=1,
            provider_origin=config.lbx_provider_origin,
        )
    selection = link_selection(product_id=product, tariff_id=tariff_id)
    linked = publish_product_link(
        factory,
        evaluation=link_document(selection=selection),
        expected_previous_revision=0,
        deadline=time.monotonic() + 5,
        lock_timeout_seconds=1,
        provider_origin=config.lbx_provider_origin,
    )
    linked = linked.stored
    offer = template.accepted.offer
    if tariff_id != offer.tariff_id:
        offer = replace(offer, tariff_id=tariff_id)
        offer = replace(offer, fingerprint=current_offer_fingerprint(template.account_id, selection, offer))
    meaning = template.accepted.meaning.model_copy(
        update={
            "product_id": product,
            "revision_id": linked.mapping_revision_id,
            "expected_fingerprint": offer.fingerprint,
        }
    )
    purchase = service.pin_purchase(
        factory, config, TOKEN, product, meaning, linked, offer, template.accepted.documents
    )
    agreement_id, subscription_id = 456 + number, 567 + number
    for kind, provider_id in ((Kind.AGREEMENT, agreement_id), (Kind.SUBSCRIPTION, subscription_id)):
        op = next(op for op in purchase.operations if op.kind == kind)
        request = (
            NewAgreement(
                user_id=345, organization_id=21, agreement_number=op.key, create_date=date(2026, 10, 28)
            ).request_document()
            if kind == Kind.AGREEMENT
            else NewSubscription(
                agreement_id=agreement_id,
                tariff_id=tariff_id,
                period_id=901,
                tariff_service_id=1001,
                quantity=1,
                outer_id=op.key,
            ).request_document()
        )
        claimed = financial.claim_financial(factory, purchase, op, request, configuration=config, token=TOKEN)
        if kind == Kind.AGREEMENT:
            if uncertain_agreement:
                return service.read_purchase(factory, purchase.user_id, purchase.id)
            agreement = copy.deepcopy(transport.agreements[0])
            agreement.update(agreement_id=agreement_id, agreement_number=op.key, create_date=request["create_date"])
            transport.agreements.append(agreement)
            financial.bind_financial(
                factory, purchase, claimed, provider_id, proof=original_proof(factory, purchase, claimed, transport)
            )
        else:
            sub = copy.deepcopy(transport.subscriptions[0])
            sub.update(subscription_id=subscription_id, agreement_id=agreement_id, tariff_id=tariff_id, outer_id=op.key)
            transport.subscriptions.append(sub)
            observation = _observation(Subscription.model_validate(sub), purchase)
            if not uncertain_subscription:
                financial.bind_financial(
                    factory,
                    purchase,
                    claimed,
                    provider_id,
                    proof=original_proof(
                        factory, service.read_purchase(factory, purchase.user_id, purchase.id), claimed, transport
                    ),
                    observation=observation,
                )
        purchase = service.read_purchase(factory, purchase.user_id, purchase.id)
    return purchase


async def test_billing_worker_enrolls_three_missing_batches_and_restart_preserves_schedules(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
) -> None:
    transport, _, purchase = scenario
    factory = postgres_session_factory
    for number, product in enumerate(
        ("brief_decoder", "acceptance_builder", "client_update_writer", "sales_script"), 1
    ):
        historical_link(factory, purchase, transport, product, number)
    assert len(jobs(factory)) == 5
    # A pre-Step-2 database has canonical subscriptions but no monitoring work.
    with factory() as db:
        db.execute(delete(BillingWorkItem).where(BillingWorkItem.work_kind == work.RECONCILIATION))
        db.commit()
    config = step1_settings(billing_worker_scan_batch_size=2)
    assert work.enroll_batch(factory, config) == 2
    # Restart: no in-memory cursor is involved.
    assert work.enroll_batch(factory, config) == 2
    assert work.enroll_batch(factory, config) == 1
    assert work.enroll_batch(factory, config) == 0
    assert len(jobs(factory)) == 5
    future = datetime.now(UTC) + timedelta(minutes=12)
    with factory() as db:
        row = db.get(BillingWorkItem, jobs(factory)[0].work_item_id)
        row.next_attempt_at = future
        row.lease_owner = "expired-owner"
        row.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        row.work_state = "running"
        row.enqueue_generation = 11
        db.commit()
    assert work.enroll_batch(factory, config) == 0
    saved = jobs(factory)[0]
    assert (saved.next_attempt_at, saved.lease_owner, saved.enqueue_generation) == (future, "expired-owner", 11)
    with factory() as db:
        row = db.get(BillingWorkItem, saved.work_item_id)
        row.work_state = "completed"
        row.lease_owner = row.lease_expires_at = None
        db.commit()
    assert work.enroll_batch(factory, config) == 1
    assert jobs(factory)[0].work_state == "pending"


@pytest.mark.parametrize("repair_name", ["enroll_batch", "repair_paid_deadlines"])
async def test_repair_and_foreground_reconciliation_share_business_lock_order(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    repair_name: str,
) -> None:
    from apps.api.tests.test_paid_access_rebase_postgres import effective, run_inventory
    from apps.api.tests.test_paid_access_reconciliation_postgres import Scenario

    transport, sources, purchase = scenario
    factory = postgres_session_factory
    config = step1_settings(paid_access_clock_skew_seconds=10)
    historical_link(factory, purchase, transport, "brief_decoder", 1)
    for point in transport.subscriptions:
        point.update(state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31")
    with factory() as db:
        first, second = db.scalars(select(ExternalSubscription).order_by(ExternalSubscription.subscription_id)).all()
    await run_inventory(Scenario(factory, config, transport, sources, second.subscription_id))
    paid_products = {first.product_id, second.product_id}
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == paid_products

    with factory.begin() as db:
        db.execute(delete(BillingWorkItem).where(BillingWorkItem.work_kind.in_((work.RECONCILIATION, work.EXPIRY))))

    reconciliation_locked = Event()
    repair_finished = Event()
    lock_reconciliation = reconciliation.lock_reconciliation
    repair_batch = getattr(work, repair_name)

    def pause_reconciliation(
        db: Session, subject: ReconciliationSubject, started: datetime, finished: datetime, claim: WorkClaim | None
    ) -> LockedReconciliation:
        locked = lock_reconciliation(db, subject, started, finished, claim)
        assert locked.row.purchase_intent_id == second.purchase_intent_id
        reconciliation_locked.set()
        assert repair_finished.wait(5)
        return locked

    def repair() -> int:
        try:
            assert reconciliation_locked.wait(5)
            return repair_batch(factory, config)
        finally:
            repair_finished.set()

    monkeypatch.setattr(reconciliation, "lock_reconciliation", pause_reconciliation)
    with ThreadPoolExecutor(max_workers=1) as executor:
        repaired = executor.submit(repair)
        await reconcile_subscription(
            sources.require_lbx(), sources.billing, config, factory=factory, subscription_id=second.subscription_id
        )
        assert repaired.result(timeout=5) == 0

    repair_batch(factory, config)
    work.enroll_batch(factory, config)
    assert {row.scope_reference for row in jobs(factory)} == {str(first.subscription_id), str(second.subscription_id)}
    deadlines = jobs(factory, work.EXPIRY)
    assert {row.scope_reference for row in deadlines} == {str(first.subscription_id), str(second.subscription_id)}
    assert all(row.payload_document["access_basis_observation_id"] for row in deadlines)
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == paid_products


async def test_billing_worker_two_products_link_hint_reconcile_and_restart(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
) -> None:
    transport, sources, purchase = scenario
    factory = postgres_session_factory
    historical_link(factory, purchase, transport, "brief_decoder", 1)
    before = jobs(factory)
    assert len(before) == 2 and before[0].work_item_id != before[1].work_item_id
    assert all(row.next_attempt_at <= datetime.now(UTC) for row in before)
    for sub in subs(factory):
        with factory() as db:
            for _ in range(3):
                work.enroll_subscription(db, db.get(ExternalSubscription, sub.subscription_id), hint=True)
            db.commit()
    assert len(jobs(factory)) == 2 and all(row.enqueue_generation == 3 for row in jobs(factory))
    activate(transport)
    worker = BillingWorker(step1_settings(), factory, sources.require_lbx())
    await worker.tick(WorkLane.URGENT)
    await worker.tick(WorkLane.URGENT)
    facts = subs(factory)
    assert {row.financial_access_status.value for row in facts} == {"allowed", "blocked"}
    assert facts[0].latest_observation_id != facts[1].latest_observation_id
    assert {row.product_id for row in facts} == {"proposal_ai", "brief_decoder"}
    with factory() as db:
        scopes = list(db.scalars(select(BillingProductAccessScope)))
        assert len(scopes) == 2 and all(scope.primary_subscription_id is None for scope in scopes)
        for model in (PaidAccessState, PurchasedAllowance, AccessInvalidationOutbox):
            assert db.scalar(select(func.count()).select_from(model)) == 0
        assert all(obs.resulting_access_revision is None for obs in db.scalars(select(BillingStateObservation)))
    schedules = [(row.work_item_id, row.next_attempt_at, row.enqueue_generation) for row in jobs(factory)]
    assert work.enroll_batch(factory, step1_settings()) == 0
    restarted = BillingWorker(step1_settings(), factory, sources.require_lbx())
    await restarted.start()
    await restarted.aclose()
    assert [(row.work_item_id, row.next_attempt_at, row.enqueue_generation) for row in jobs(factory)] == schedules
    assert [(row.subscription_id, row.latest_observation_id, row.projection_valid_until) for row in subs(factory)] == [
        (row.subscription_id, row.latest_observation_id, row.projection_valid_until) for row in facts
    ]
    assert not [
        request for request in transport.requests if request.method == "POST" and not request.url.path.endswith("/auth")
    ][3:]


async def test_billing_worker_hint_during_execution_survives_completion_and_competing_claims(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
) -> None:
    _, sources, _ = scenario
    factory = postgres_session_factory
    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda _: work.claim_work(factory, step1_settings(), WorkLane.URGENT), range(2)))
    assert sum(claim is not None for claim in claims) == 1
    claim = next(claim for claim in claims if claim)
    with factory() as db:
        work.enroll_subscription(db, db.get(ExternalSubscription, UUID(claim.reference)), hint=True)
        db.commit()
    await reconcile_subscription(
        sources.require_lbx(),
        sources.billing,
        step1_settings(),
        factory=factory,
        subscription_id=UUID(claim.reference),
        work_claim=claim,
    )
    row = jobs(factory)[0]
    assert row.work_state == "pending" and row.lease_owner is None
    assert row.enqueue_generation == 1 and row.next_attempt_at <= datetime.now(UTC)
    assert work.claim_work(factory, step1_settings(), WorkLane.URGENT) is not None


async def test_billing_worker_expired_live_handler_cannot_apply_or_complete_new_owner(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport, sources, _ = scenario
    factory = postgres_session_factory
    activate(transport)
    worker_a = BillingWorker(step1_settings(billing_worker_urgent_concurrency=1), factory, sources.require_lbx())
    worker_b = BillingWorker(step1_settings(), factory, sources.require_lbx())
    original_get = sources.require_lbx().get_subscription
    entered, release = asyncio.Event(), asyncio.Event()
    count = 0

    async def paused(**kwargs: object) -> object:
        nonlocal count
        count += 1
        if count == 1:
            entered.set()
            await release.wait()
        return await original_get(**kwargs)

    monkeypatch.setattr(sources.require_lbx(), "get_subscription", paused)
    task_a = asyncio.create_task(worker_a.tick(WorkLane.URGENT))
    await asyncio.wait_for(entered.wait(), 5)
    assert worker_a.admissions[WorkLane.URGENT].active_count == 1
    with factory() as db:
        row = db.get(BillingWorkItem, jobs(factory)[0].work_item_id)
        row.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        sub = db.get(ExternalSubscription, UUID(row.scope_reference))
        sub.reconciliation_lease_expires_at = row.lease_expires_at
        db.commit()
    assert await worker_a.tick(WorkLane.URGENT) is False  # Live GET retains its slot.
    assert await worker_b.tick(WorkLane.URGENT)
    fresh = subs(factory)[0]
    queue = jobs(factory)[0]
    release.set()
    with pytest.raises(BillingRefused, match="subscription_reconciliation_stale|billing_work_stale"):
        await task_a
    after = subs(factory)[0]
    assert (after.latest_observation_id, after.projection_valid_until) == (
        fresh.latest_observation_id,
        fresh.projection_valid_until,
    )
    assert jobs(factory)[0].next_attempt_at == queue.next_attempt_at
    assert worker_a.admissions[WorkLane.URGENT].active_count == 0


async def test_retained_negative_observation_backfills_expiry_and_cannot_revive_terminal(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
) -> None:
    transport, sources, _ = scenario
    factory = postgres_session_factory
    activate(transport)
    worker = BillingWorker(step1_settings(), factory, sources.require_lbx())
    assert await worker.tick(WorkLane.URGENT)
    trusted = subs(factory)[0]
    # SIMULATED later-head persisted shape; no legacy runtime is imported.
    with factory() as db:
        sub = db.get(ExternalSubscription, trusted.subscription_id)
        previous = db.get(BillingStateObservation, sub.latest_observation_id)
        observation = BillingStateObservation(
            observation_kind=BillingStateObservationKind.AUTHORITATIVE_SUBSCRIPTION_READ,
            external_billing_account_id=sub.external_billing_account_id,
            user_id=sub.user_id,
            product_id=sub.product_id,
            access_scope_id=previous.access_scope_id,
            subscription_id=sub.subscription_id,
            observed_at=datetime.now(UTC),
            evidence_schema_version="bound-source-negative:v1",
            completeness_classification="negative_only",
            result_classification="source_negative",
            evidence_document={"lifecycle": "ended", "financial": "blocked"},
        )
        db.add(observation)
        db.flush()
        sub.latest_observation_id = observation.observation_id
        sub.lifecycle_status = Lifecycle.ENDED
        sub.financial_access_status = Financial.BLOCKED
        # Shorten this synthetic lease without changing its complete-read provenance.
        sub.projection_valid_until = sub.last_authoritative_read_at + timedelta(microseconds=1)
        db.execute(delete(BillingWorkItem).where(BillingWorkItem.work_kind == work.EXPIRY))
        db.commit()
    before = subs(factory)[0]
    requests = len(transport.requests)
    assert work.enroll_batch(factory, step1_settings()) == 1
    assert work.enroll_batch(factory, step1_settings()) == 0
    assert await worker.tick(WorkLane.LOCAL)
    assert len(transport.requests) == requests
    assert subs(factory)[0].latest_observation_id == before.latest_observation_id
    with factory() as db:
        expiry = db.scalar(
            select(BillingStateObservation).where(
                BillingStateObservation.evidence_schema_version == "subscription-trust-expiry:v1"
            )
        )
        assert expiry.basis_observation_id == trusted.latest_observation_id
    # Fresh ACTIVE source proof must not erase the retained terminal fact.
    await reconcile_subscription(
        sources.require_lbx(),
        sources.billing,
        step1_settings(),
        factory=factory,
        subscription_id=before.subscription_id,
    )
    current = subs(factory)[0]
    assert (current.lifecycle_status, current.financial_access_status) == ("ended", "blocked")
    assert current.projection_valid_until == before.projection_valid_until
    with factory() as db:
        observation = db.get(BillingStateObservation, before.latest_observation_id)
        assert observation.evidence_schema_version == "bound-source-negative:v1"
        assert observation.result_classification == "source_negative"
        latest = db.get(BillingStateObservation, current.latest_observation_id)
        assert latest.result_classification == "subscription_terminal_revival_conflict"
    await worker.aclose()


async def test_billing_worker_local_expiry_is_provider_free_idempotent_and_refresh_wins(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
) -> None:
    transport, sources, _ = scenario
    factory = postgres_session_factory
    activate(transport)
    worker = BillingWorker(step1_settings(), factory, sources.require_lbx())
    await worker.tick(WorkLane.URGENT)
    trusted = subs(factory)[0]
    with factory() as db:
        sub = db.get(ExternalSubscription, trusted.subscription_id)
        # Shorten this synthetic lease without changing its complete-read provenance.
        sub.projection_valid_until = sub.last_authoritative_read_at + timedelta(microseconds=1)
        work.schedule_reconciliation(db, sub, None, complete=False)
        db.commit()
    before_requests = len(transport.requests)
    assert await worker.tick(WorkLane.LOCAL)
    assert not await worker.tick(WorkLane.LOCAL)
    assert len(transport.requests) == before_requests
    current = subs(factory)[0]
    assert (
        current.lifecycle_status == trusted.lifecycle_status
        and current.financial_access_status == trusted.financial_access_status
    )
    assert current.latest_observation_id == trusted.latest_observation_id
    with factory() as db:
        evidence = list(
            db.scalars(
                select(BillingStateObservation).where(
                    BillingStateObservation.observation_kind
                    == BillingStateObservationKind.DETERMINISTIC_ACCESS_BOUNDARY
                )
            )
        )
        assert len(evidence) == 1 and evidence[0].basis_observation_id == trusted.latest_observation_id
        assert evidence[0].resulting_access_revision is None
        # Repeat incomplete source attempts do not resurrect the same expiry.
        work.schedule_reconciliation(db, db.get(ExternalSubscription, trusted.subscription_id), None, complete=False)
        db.commit()
    assert jobs(factory, work.EXPIRY)[0].work_state == "completed"
    with factory() as db:
        row = db.get(BillingWorkItem, jobs(factory, work.EXPIRY)[0].work_item_id)
        row.work_state = "pending"
        db.commit()
    old_expiry = work.claim_work(factory, step1_settings(), WorkLane.LOCAL)
    await reconcile_subscription(
        sources.require_lbx(),
        sources.billing,
        step1_settings(),
        factory=factory,
        subscription_id=trusted.subscription_id,
    )
    work.expire_trust(factory, old_expiry)
    assert jobs(factory, work.EXPIRY)[0].next_attempt_at == subs(factory)[0].projection_valid_until
    with factory() as db:
        assert (
            db.scalar(
                select(func.count())
                .select_from(BillingStateObservation)
                .where(
                    BillingStateObservation.observation_kind
                    == BillingStateObservationKind.DETERMINISTIC_ACCESS_BOUNDARY
                )
            )
            == 1
        )


async def test_billing_worker_atomic_link_enrollment_and_concurrent_sweeps(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport, sources, purchase = scenario
    factory = postgres_session_factory
    with factory() as db:
        db.execute(delete(BillingWorkItem).where(BillingWorkItem.work_kind == work.RECONCILIATION))
        db.commit()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: work.enroll_batch(factory, step1_settings()), range(2)))
    assert len(jobs(factory)) == 1
    row = jobs(factory)[0]
    with factory() as db:
        row = db.get(BillingWorkItem, row.work_item_id)
        future = row.next_attempt_at = datetime.now(UTC) + timedelta(minutes=10)
        db.commit()
    op = next(op for op in purchase.operations if op.kind == Kind.SUBSCRIPTION)
    financial.bind_financial(
        factory,
        purchase,
        op,
        567,
        proof=original_proof(factory, purchase, op, transport),
        observation=_observation(Subscription.model_validate(transport.effective_subscription()), purchase),
    )
    assert jobs(factory)[0].next_attempt_at == future

    # Creation and enrollment share one commit: inject enqueue failure.
    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected enqueue failure")

    monkeypatch.setattr("app.domains.purchases.preparation.enroll_subscription", fail)
    with pytest.raises(RuntimeError, match="enqueue failure"):
        historical_link(factory, purchase, transport, "brief_decoder", 1)
    assert len(subs(factory)) == 1 and len(jobs(factory)) == 1


async def test_billing_worker_lost_claim_ack_starts_no_http_and_customer_send_is_excluded(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport, sources, _ = scenario
    factory = postgres_session_factory
    with factory() as db:
        db.add(
            work_factory(
                kind="external_create_recovery",
                key=str(uuid4()),
                reference=str(uuid4()),
                due=datetime.now(UTC),
                owner="customer-send:test",
                expires=datetime.now(UTC) + timedelta(minutes=2),
            )
        )
        db.commit()
    original = work.claim_work

    def lose(*args: object, **kwargs: object) -> None:
        assert original(*args, **kwargs) is not None
        raise RuntimeError("lost claim acknowledgement")

    monkeypatch.setattr(work, "claim_work", lose)
    worker = BillingWorker(step1_settings(), factory, sources.require_lbx())
    before = len(transport.requests)
    with pytest.raises(RuntimeError, match="lost claim"):
        await worker.tick(WorkLane.URGENT)
    assert len(transport.requests) == before
    assert jobs(factory)[0].lease_owner is not None
    assert any(row.lease_owner == "customer-send:test" for row in jobs(factory, "external_create_recovery"))


async def test_billing_worker_embedded_lifespan_smoke_and_reserved_local_progress(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import asynccontextmanager
    from collections.abc import AsyncIterator
    from app.core.settings import Settings
    import httpx
    from app import main
    from app.core import database
    from app.composition.billing_worker import billing_worker_resources

    transport, _, _ = scenario
    factory = postgres_session_factory
    activate(transport)  # A complete positive, unlike waiting, establishes finite source trust.
    transport.pool = None  # Independent local scans may hold their own DB units.
    config = step1_settings(billing_worker_enabled=True)

    @asynccontextmanager
    async def resources(configuration: Settings) -> AsyncIterator[BillingWorker | None]:
        async with billing_worker_resources(
            config,
            factory=factory,
            transport=httpx.MockTransport(transport.respond),
            invalidation_transport=httpx.MockTransport(lambda request: httpx.Response(204)),
        ) as worker:
            yield worker

    monkeypatch.setattr(main, "billing_worker_resources", resources)
    from functools import partial
    from app.composition.delegation_cleanup import delegation_cleanup_resources

    monkeypatch.setattr(main, "delegation_cleanup_resources", partial(delegation_cleanup_resources, factory=factory))
    monkeypatch.setattr(main, "settings", config)
    monkeypatch.setattr(main, "SessionLocal", factory)
    monkeypatch.setattr(database, "SessionLocal", factory)
    app = main.create_app()
    before = len(transport.requests)
    async with main.lifespan(app):
        worker = app.state.billing_worker
        async with asyncio.timeout(8):
            while not worker.healthy or not jobs(factory, work.EXPIRY):
                await asyncio.sleep(0.02)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://portal.test") as client:
            assert (await client.get("/api/health/ready")).status_code == 200
            result = (await client.get("/api/health/billing")).json()
            assert result["status"] == "running" and result["last_scan_at"]
        assert worker.client is not app.state.sources.require_lbx()
    assert all(request.method == "GET" for request in transport.requests[before:])
    assert all(task.done() for task in worker.tasks)
    assert worker.cleanup_pending == 0


@pytest.mark.parametrize(
    "remaining,expected_lane",
    [
        (timedelta(minutes=30, seconds=1), WorkLane.NORMAL),
        (timedelta(minutes=30), WorkLane.URGENT),
        (timedelta(minutes=20), WorkLane.URGENT),
        (timedelta(seconds=-1), WorkLane.URGENT),
    ],
)
async def test_billing_worker_claims_by_current_trust_deadline_without_reenrollment(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    remaining: timedelta,
    expected_lane: WorkLane,
) -> None:
    transport, sources, _ = scenario
    factory = postgres_session_factory
    config = step1_settings()
    activate(transport)
    worker = BillingWorker(config, factory, sources.require_lbx())
    assert await worker.tick(WorkLane.URGENT)
    job = jobs(factory)[0]
    assert job.priority == 0

    now = datetime.now(UTC)
    monkeypatch.setattr(work.billing_reconciliation, "database_now", lambda db: now)
    with factory() as db:
        sub = db.get(ExternalSubscription, UUID(job.scope_reference))
        sub.projection_valid_until = now + remaining
        sub.last_authoritative_read_at = sub.projection_valid_until - timedelta(hours=6)
        row = db.get(BillingWorkItem, job.work_item_id)
        row.next_attempt_at = now + timedelta(seconds=1)
        db.commit()

    # Urgency does not bypass the due time or an existing execution lease.
    assert work.claim_work(factory, config, WorkLane.URGENT) is None
    assert work.claim_work(factory, config, WorkLane.NORMAL) is None
    with factory() as db:
        row = db.get(BillingWorkItem, job.work_item_id)
        row.next_attempt_at = now - timedelta(seconds=1)
        db.commit()
    assert work.enroll_batch(factory, config) == 0
    pending = jobs(factory)[0]
    assert pending.priority == 0 and pending.enqueue_generation == job.enqueue_generation

    other_lane = WorkLane.NORMAL if expected_lane == WorkLane.URGENT else WorkLane.URGENT
    assert work.claim_work(factory, config, other_lane) is None
    claim = work.claim_work(factory, config, expected_lane)
    assert claim is not None and claim.id == job.work_item_id
    assert work.claim_work(factory, config, WorkLane.URGENT) is None
    assert work.claim_work(factory, config, WorkLane.NORMAL) is None


async def test_billing_worker_normal_and_urgent_have_reserved_capacity_for_local_expiry(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
) -> None:
    transport, sources, purchase = scenario
    factory = postgres_session_factory
    historical_link(factory, purchase, transport, "brief_decoder", 1)
    worker = BillingWorker(step1_settings(billing_worker_urgent_concurrency=1), factory, sources.require_lbx())
    activate(transport)
    await worker.tick(WorkLane.URGENT)
    await worker.tick(WorkLane.URGENT)
    items = jobs(factory)
    normal = next(row for row in items if row.priority == 0)
    urgent = next(row for row in items if row.priority > 0)
    with factory() as db:
        now = datetime.now(UTC)
        for item in items:
            db.get(BillingWorkItem, item.work_item_id).next_attempt_at = now - timedelta(seconds=1)
        db.get(BillingWorkItem, normal.work_item_id).next_attempt_at = now - timedelta(seconds=2)
        sub = db.get(ExternalSubscription, UUID(normal.scope_reference))
        # Shorten this synthetic lease without changing its complete-read provenance.
        sub.projection_valid_until = sub.last_authoritative_read_at + timedelta(microseconds=1)
        work.schedule_reconciliation(db, sub, None, complete=False)
        db.commit()
    # Occupy source lanes independently. Local expiry still completes without HTTP.
    before = len(transport.requests)
    async with worker.admissions[WorkLane.NORMAL].operation():
        async with worker.admissions[WorkLane.URGENT].operation():
            assert not await worker.tick(WorkLane.URGENT)
            assert not await worker.tick(WorkLane.NORMAL)
            assert await worker.tick(WorkLane.LOCAL)
            assert worker.admissions[WorkLane.URGENT].active_count == 1
        assert len(transport.requests) == before
        # Expired trust makes the previously normal job eligible for the free
        # urgent slot even while normal source capacity remains occupied.
        assert await worker.tick(WorkLane.URGENT)
        assert worker.admissions[WorkLane.NORMAL].active_count == 1
    assert jobs(factory)[0].work_item_id != jobs(factory)[1].work_item_id
    assert work.claim_work(factory, step1_settings(), WorkLane.URGENT).id == urgent.work_item_id


@pytest.mark.parametrize(
    "cancel,delay_claim",
    [(False, False), (False, True), (True, False)],
    ids=["timeout", "timeout_before_source", "cancel"],
)
async def test_billing_worker_timeout_or_cancel_restart_preserves_facts_and_reclaims(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    cancel: bool,
    delay_claim: bool,
) -> None:
    from collections.abc import Callable
    from typing import Any

    from app.domains.billing.reconciliation import claim_reconciliation

    transport, sources, _ = scenario
    factory = postgres_session_factory
    activate(transport)
    worker = BillingWorker(step1_settings(), factory, sources.require_lbx())
    await worker.tick(WorkLane.URGENT)
    original = subs(factory)[0]
    with factory() as db:
        work.enroll_subscription(db, db.get(ExternalSubscription, original.subscription_id), hint=True)
        db.commit()
    original_get = sources.require_lbx().get_user
    entered = asyncio.Event()

    async def slow(*, budget: object, **kwargs: object) -> None:
        async def wait() -> None:
            entered.set()
            await asyncio.sleep(10)

        return await budget.run(wait)

    monkeypatch.setattr(sources.require_lbx(), "get_user", slow)
    # Both DB claims consume this budget. A timeout may precede HTTP, whereas
    # explicit cancellation must reach the source before the deadline.
    configuration = step1_settings(
        billing_worker_io_timeout_seconds=1 if cancel else 0.1, preflight_cleanup_timeout_seconds=0.01
    )
    interrupted = BillingWorker(configuration, factory, sources.require_lbx())
    if delay_claim:
        delegate = interrupted.db

        async def delayed_db(lane: WorkLane, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
            result = await delegate(lane, function, *args, **kwargs)
            if function is claim_reconciliation:
                # Deterministically exhaust the read budget after the real
                # source claim commits, without starting simulated HTTP.
                await asyncio.sleep(configuration.billing_worker_io_timeout_seconds * 2)
            return result

        monkeypatch.setattr(interrupted, "db", delayed_db)
    task = asyncio.create_task(interrupted.tick(WorkLane.URGENT))
    if cancel:
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
    if cancel:
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        assert await task  # Expired reads persist incomplete evidence, never positive facts.
        if delay_claim:
            assert not entered.is_set()
    assert interrupted.admissions[WorkLane.URGENT].active_count == 0
    current = subs(factory)[0]
    assert current.projection_valid_until == original.projection_valid_until
    assert current.latest_observation_id == original.latest_observation_id
    with factory() as db:
        row = db.get(BillingWorkItem, jobs(factory)[0].work_item_id)
        assert row.work_state == ("running" if cancel else "pending")
        assert bool(row.lease_owner) is cancel
        row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        if cancel:
            row.lease_expires_at = row.next_attempt_at
            db.get(
                ExternalSubscription, original.subscription_id
            ).reconciliation_lease_expires_at = row.lease_expires_at
        db.commit()
    monkeypatch.setattr(sources.require_lbx(), "get_user", original_get)
    restarted = BillingWorker(step1_settings(), factory, sources.require_lbx())
    assert await restarted.tick(WorkLane.URGENT)
    assert subs(factory)[0].latest_observation_id != original.latest_observation_id
    assert jobs(factory)[0].work_state == "pending" and jobs(factory)[0].lease_owner is None


async def test_billing_worker_link_and_sweep_interleave_without_partial_enrollment(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from threading import Event
    from starlette.concurrency import run_in_threadpool

    transport, _, purchase = scenario
    factory = postgres_session_factory
    entered, release = Event(), Event()
    from app.domains.purchases import preparation

    original = preparation.enroll_subscription

    def pause(db: Session, subscription: ExternalSubscription) -> None:
        entered.set()
        assert release.wait(5)
        original(db, subscription)

    monkeypatch.setattr(preparation, "enroll_subscription", pause)
    task = asyncio.create_task(run_in_threadpool(historical_link, factory, purchase, transport, "brief_decoder", 1))
    try:
        assert await run_in_threadpool(entered.wait, 5)
        assert len(subs(factory)) == len(jobs(factory)) == 1
        assert work.enroll_batch(factory, step1_settings()) == 0
    finally:
        release.set()
    await task
    assert len(subs(factory)) == len(jobs(factory)) == 2
    assert work.enroll_batch(factory, step1_settings()) == 0


@pytest.mark.parametrize("corruption", ["origin", "hold", "operation"])
async def test_billing_worker_quarantines_malformed_history_without_hot_loop(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    corruption: str,
) -> None:
    from app.models import BillingPurchaseScopeHold, ExternalBillingCustomer, ExternalCreateOperation

    transport, sources, purchase = scenario
    factory = postgres_session_factory
    with factory() as db:
        if corruption == "origin":
            db.get(ExternalBillingCustomer, purchase.customer_id).provider_origin = None
        elif corruption == "hold":
            db.execute(delete(BillingPurchaseScopeHold))
        else:
            customer_op = db.scalar(
                select(ExternalCreateOperation).where(ExternalCreateOperation.operation_kind == Kind.CUSTOMER)
            )
            customer_op.bound_external_object_id = "999"
        db.execute(delete(BillingWorkItem).where(BillingWorkItem.work_kind == work.RECONCILIATION))
        db.commit()
    assert work.enroll_batch(factory, step1_settings()) == 1
    assert work.enroll_batch(factory, step1_settings()) == 0
    assert jobs(factory)[0].work_state == "pending"
    count = len(transport.requests)
    worker = BillingWorker(step1_settings(), factory, sources.require_lbx())
    try:
        assert await worker.tick(WorkLane.URGENT)
        assert worker.last_progress_at is not None and worker.last_verified_subscription_at is None
        assert worker.failures == 0
    finally:
        await worker.aclose()
    assert len(transport.requests) == count
    assert jobs(factory)[0].work_state == "invalid"
    assert work.inspect_backlog(factory, step1_settings())[2] == 1
    assert work.enroll_batch(factory, step1_settings()) == 0
    assert work.claim_work(factory, step1_settings(), WorkLane.URGENT) is None


async def test_billing_worker_retries_backfilled_subscription_after_original_customer_recovery(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
) -> None:
    from app.domains.billing import customers

    transport, sources, purchase = scenario
    factory, config = postgres_session_factory, step1_settings()
    current = customers.reserve_customer(factory, config, TOKEN)
    with pytest.raises(BillingRefused, match="billing_identity_conflict"):
        customers.apply_customer_read(factory, current, provider_id=current.provider_id, outer_key="wrong-key")
    with factory() as db:
        db.execute(delete(BillingWorkItem).where(BillingWorkItem.work_kind == work.RECONCILIATION))
        db.commit()
    assert work.enroll_batch(factory, config) == 1
    before, count = subs(factory)[0], len(transport.requests)
    worker = BillingWorker(config, factory, sources.require_lbx())
    try:
        assert await worker.tick(WorkLane.URGENT)
        pending = jobs(factory)[0]
        assert pending.work_state == "pending" and pending.last_error_classification == "billing_identity_unproven"
        assert len(transport.requests) == count
        assert subs(factory)[0].latest_observation_id == before.latest_observation_id
        recovering = customers.reserve_customer(factory, config, TOKEN)
        customers.apply_customer_read(factory, recovering, provider_id=current.provider_id, outer_key=current.outer_key)
        with factory() as db:
            db.get(BillingWorkItem, pending.work_item_id).next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
            db.commit()
        assert await worker.tick(WorkLane.URGENT)
        assert jobs(factory)[0].last_error_classification is None
        assert subs(factory)[0].latest_observation_id != before.latest_observation_id
        assert worker.last_verified_subscription_at is not None and worker.failures == 0
        assert all(request.method == "GET" for request in transport.requests[count:])
        assert service.read_purchase(factory, purchase.user_id, purchase.id).held
    finally:
        await worker.aclose()


async def test_billing_worker_current_subscription_fence_still_requires_queue_owner(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
) -> None:
    from app.domains.billing.reconciliation import apply_reconciliation, claim_reconciliation
    from app.integrations.lbx.reconciliation import read_subscription_proof

    _, sources, _ = scenario
    factory = postgres_session_factory
    config = step1_settings()
    claim = work.claim_work(factory, config, WorkLane.URGENT)
    subject = claim_reconciliation(factory, config, UUID(claim.reference), io_timeout_seconds=60)
    async with sources.billing.operation() as budget:
        proof = await read_subscription_proof(sources.require_lbx(), subject, config, budget=budget)
    with factory() as db:
        # Only the queue lease expires: the old subscription fence is current.
        db.get(BillingWorkItem, claim.id).lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    successor = work.claim_work(factory, config, WorkLane.URGENT)
    assert successor.owner != claim.owner
    before = subs(factory)[0].latest_observation_id
    with pytest.raises(BillingRefused, match="billing_work_stale"):
        apply_reconciliation(factory, subject, proof, work_claim=claim)
    assert subs(factory)[0].latest_observation_id == before
    assert jobs(factory)[0].lease_owner == successor.owner


async def test_billing_worker_incomplete_first_read_cannot_expire_preparation_evidence(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.integrations.lbx.errors import LbxUnavailable

    transport, sources, _ = scenario
    activate(transport)
    factory = postgres_session_factory
    original = subs(factory)[0]
    original_get = sources.require_lbx().get_user

    async def unavailable(**kwargs: object) -> None:
        raise LbxUnavailable()

    monkeypatch.setattr(sources.require_lbx(), "get_user", unavailable)
    worker = BillingWorker(step1_settings(), factory, sources.require_lbx())
    assert await worker.tick(WorkLane.URGENT)
    assert jobs(factory, work.EXPIRY) == []
    assert work.enroll_batch(factory, step1_settings()) == 0
    assert not await worker.tick(WorkLane.LOCAL)
    current = subs(factory)[0]
    assert current.latest_observation_id == original.latest_observation_id
    assert current.projection_valid_until == original.projection_valid_until
    with factory() as db:
        evidence = db.get(BillingStateObservation, current.latest_observation_id)
        assert evidence.access_scope_id is None and evidence.evidence_schema_version == "prepared-subscription:v1"
        work.enroll_subscription(db, db.get(ExternalSubscription, current.subscription_id), hint=True)
        db.commit()
    monkeypatch.setattr(sources.require_lbx(), "get_user", original_get)
    assert await worker.tick(WorkLane.URGENT)
    assert len(jobs(factory, work.EXPIRY)) == 1
    with factory() as db:
        current = db.get(ExternalSubscription, current.subscription_id)
        evidence = db.get(BillingStateObservation, current.latest_observation_id)
        assert evidence.access_scope_id is not None


@pytest.mark.parametrize("cancel", [False, True])
async def test_billing_worker_on_time_proof_keeps_delayed_apply_owned(
    scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    cancel: bool,
) -> None:
    from typing import Any

    from app.composition import reconciliation
    from app.infrastructure import preflight

    transport, sources, _ = scenario
    factory = postgres_session_factory
    activate(transport)
    before = subs(factory)[0].latest_observation_id
    entered, release = asyncio.Event(), Event()
    loop = asyncio.get_running_loop()
    apply = reconciliation.apply_reconciliation

    def delayed(
        factory: sessionmaker[Session], subject: ReconciliationSubject, proof: SubscriptionProof, **kwargs: Any
    ) -> ReconciliationResult:
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        assert proof.complete, proof.reasons
        return apply(factory, subject, proof, **kwargs)

    monkeypatch.setattr(reconciliation, "apply_reconciliation", delayed)
    worker = BillingWorker(
        step1_settings(
            preflight_cleanup_timeout_seconds=0.01,
            billing_worker_urgent_concurrency=1,
        ),
        factory,
        sources.require_lbx(),
    )
    task = asyncio.create_task(worker.tick(WorkLane.URGENT))
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        # Advance the source clock while the database apply still owns its lease.
        io_timeout = worker.configuration.billing_worker_io_timeout_seconds
        monkeypatch.setattr(preflight, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + io_timeout))
        assert not task.done() and worker.db_limiters[WorkLane.URGENT].borrowed_tokens == 1
        assert subs(factory)[0].latest_observation_id == before
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert worker.cleanup_pending == 1
            with pytest.raises(preflight.PreflightCleanupPending):
                await worker.aclose()
        else:
            assert worker.admissions[WorkLane.URGENT].active_count == 1
        assert not await worker.tick(WorkLane.URGENT)
    finally:
        release.set()
        owners = set(worker.db_tasks[WorkLane.URGENT])
        if owners:
            await asyncio.wait_for(asyncio.gather(*owners), 2)
        if not cancel:
            assert await task
    assert subs(factory)[0].latest_observation_id != before
    assert subs(factory)[0].financial_access_status == "allowed"
    assert worker.db_limiters[WorkLane.URGENT].borrowed_tokens == worker.cleanup_pending == 0
    await worker.aclose()
