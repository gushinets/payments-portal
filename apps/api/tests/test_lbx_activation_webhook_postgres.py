"""LBX ingress and the existing first-activation workers."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.composition import reconciliation as orchestration
from app.core.settings import Settings
from app.domains.billing import paid_read, router as billing_routes, work
from app.domains.billing.activation_webhook import RECEIPT_SCHEMA
from app.domains.billing.financial_point import FinancialPoint
from app.domains.billing.first_activation_contracts import ReconciliationQueuePayload
from app.domains.billing.reconciliation_contracts import (
    ReconciliationSubject,
    SubscriptionCandidateSubject,
    SubscriptionProof,
)
from app.domains.billing.work_contracts import WorkLane
from app.domains.catalog.publication import SessionFactory
from app.http.dependencies import get_session_factory
from app.infrastructure.preflight import PreflightBudget
from app.integrations.lbx.client import LbxServerClient
from app.integrations.lbx.reconciliation import SubscriptionPointRead
from app.main import create_app
from app.models import (
    BillingWorkItem,
    ExternalBillingCustomer,
    ExternalBillingCustomerBindingState as Binding,
    ExternalBillingWebhookDelivery,
    ExternalSubscription,
    PaidAccessState,
    PurchasedAllowance,
    User,
    WebhookDeliveryState,
)
from apps.api.tests.support.any709_step1 import step1_settings
from apps.api.tests.support.billing_activation import (
    PERIOD_TEST_PREPARED_AT,
    ActivationPolling,
    assert_package_progress,
    cabinet_status,
    prove_month,
    reconciliation_schedule,
    scenario as scenario,
)
from apps.api.tests.support.billing_purchase import historical_link

pytestmark = [pytest.mark.anyio, pytest.mark.postgres]
PATH = "/api/billing/lbx/webhook"
SECRET = "isolated-webhook-test-credential"
EVENT = {"event": "create_subscription", "parameters": {"agreement_id": 456, "subscription_id": 567}}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def receiver(activation_polling: ActivationPolling, monkeypatch: pytest.MonkeyPatch) -> ActivationPolling:
    configuration = activation_polling.worker.configuration.model_copy(
        update={
            "lbx_webhook_enabled": True,
            "lbx_webhook_secret": SecretStr(SECRET),
        }
    )
    monkeypatch.setattr(billing_routes, "settings", configuration)
    monkeypatch.setattr(activation_polling.worker, "configuration", configuration)
    return activation_polling


async def send(client: httpx.AsyncClient, event: dict = EVENT) -> httpx.Response:
    return await client.post(PATH, params={"api_key": SECRET}, json=event)


def activate(polling: ActivationPolling) -> None:
    point = polling.transport.subscriptions[0]
    point["state"] = 2
    prove_month(point, polling.window.prepared_at)


@pytest.mark.parametrize("scenario", [True], indirect=True)
@pytest.mark.parametrize("activation_polling", [{"prepared_at": PERIOD_TEST_PREPARED_AT}], indirect=True)
async def test_coalesced_widget_status_follows_pickup_and_live_claim(
    receiver: ActivationPolling, cabinet: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    polling = receiver
    monkeypatch.setattr(paid_read, "database_now", lambda db: polling.now)
    activate(polling)
    assert await polling.tick(20)
    assert await cabinet_status(cabinet) == ("checking", 0)

    claim = work.claim_work(polling.factory, polling.worker.configuration, WorkLane.URGENT)
    assert claim is not None and claim.kind == work.RECONCILIATION
    assert await cabinet_status(cabinet) == ("checking", 0)
    polling.now = claim.expires_at
    assert await cabinet_status(cabinet) == ("unconfirmed", 0)
    assert work.claim_work(polling.factory, polling.worker.configuration, WorkLane.URGENT) is not None
    assert await cabinet_status(cabinet) == ("unconfirmed", 0)


@pytest.mark.parametrize("scenario", [True], indirect=True)
@pytest.mark.parametrize("activation_polling", [{"prepared_at": PERIOD_TEST_PREPARED_AT}], indirect=True)
@pytest.mark.parametrize("contention", ["source-lease", "user-lock"])
async def test_coalesced_widget_retry_preserves_ordinary_due(
    receiver: ActivationPolling, cabinet: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, contention: str
) -> None:
    polling = receiver
    monkeypatch.setattr(paid_read, "database_now", lambda db: polling.now)
    work_id, _, _ = reconciliation_schedule(polling.factory)
    ordinary_due = polling.window.prepared_at + timedelta(seconds=60)
    with polling.factory() as db, db.begin():
        row = db.get(BillingWorkItem, work_id)
        row.next_attempt_at = ordinary_due
        row.priority = 1
        subscription_id = UUID(row.scope_reference)
        user_id = db.get(ExternalSubscription, subscription_id).user_id

    activate(polling)
    assert await polling.tick(20)
    reads = len(polling.transport.requests)
    if contention == "source-lease":
        # Leave a real source claim in place until it expires before the regular slot.
        subject = orchestration.claim_reconciliation(
            polling.factory, polling.worker.configuration, subscription_id, io_timeout_seconds=1
        )
        assert await polling.tick(21, WorkLane.URGENT)
        assert await cabinet_status(cabinet) == ("checking", 0)
        polling.now = subject.lease_expires_at
        assert await cabinet_status(cabinet) == ("unconfirmed", 0)
        error = "subscription_reconciliation_busy"
    else:
        with polling.factory() as locker, locker.begin():
            assert locker.get(User, user_id, with_for_update=True) is not None
            assert await polling.tick(21, WorkLane.URGENT)
        error = "billing_busy"
    assert len(polling.transport.requests) == reads
    with polling.factory() as db:
        row = db.get(BillingWorkItem, work_id)
        assert row.last_error_classification == error
        assert row.next_attempt_at == ordinary_due
        signal = ReconciliationQueuePayload.from_job(row).activation_wakeup
        assert signal is not None and signal.ordinary_due_at == ordinary_due
    assert await polling.tick(60, WorkLane.URGENT)
    assert len(polling.transport.requests) > reads
    assert await cabinet_status(cabinet) == ("unconfirmed", 0)
    assert await polling.tick(61, WorkLane.URGENT)
    assert await cabinet_status(cabinet) == (None, 1)


@pytest.mark.parametrize("scenario", [True], indirect=True)
@pytest.mark.parametrize("activation_polling", [{"prepared_at": PERIOD_TEST_PREPARED_AT}], indirect=True)
@pytest.mark.parametrize("first", ["widget", "webhook"])
async def test_signals_advance_one_reconciliation_and_the_exact_package(
    receiver: ActivationPolling,
    cabinet: httpx.AsyncClient,
    first: str,
) -> None:
    polling = receiver
    original = reconciliation_schedule(polling.factory)
    activate(polling)

    async def webhook() -> None:
        count = len(polling.transport.requests)
        response = await send(cabinet)
        assert response.status_code == 204
        assert len(polling.transport.requests) == count

    if first == "webhook":
        polling.now = polling.window.prepared_at + timedelta(seconds=39)
        await webhook()
        assert await polling.tick(40)
    else:
        assert await polling.tick(40)
        await webhook()
    advanced = reconciliation_schedule(polling.factory)
    assert advanced[0] == original[0]
    assert advanced[1] < original[1] and advanced[2] == original[2] + 1
    with polling.factory() as db:
        signal = ReconciliationQueuePayload.from_job(db.get(BillingWorkItem, advanced[0])).activation_wakeup
        assert signal is not None and signal.ordinary_due_at == original[1] and signal.widget_window is not None
    await webhook()
    assert reconciliation_schedule(polling.factory) == advanced

    assert await polling.tick(41, WorkLane.URGENT)
    assert await polling.tick(42, WorkLane.URGENT)
    await assert_package_progress(cabinet, polling.window.purchase_id, "confirmed_package")


@pytest.mark.parametrize("scenario", [True], indirect=True)
@pytest.mark.parametrize("activation_polling", [{"prepared_at": PERIOD_TEST_PREPARED_AT}], indirect=True)
@pytest.mark.parametrize("first", ["widget", "webhook"])
@pytest.mark.parametrize(
    "stage",
    [
        "due",
        "linked_inventory",
        "running_positive",
        "running_waiting",
        "running_incomplete",
        "running_independent_hint",
    ],
)
async def test_both_orders_join_existing_work(
    receiver: ActivationPolling, cabinet: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, first: str, stage: str
) -> None:
    polling = receiver
    work_id, _, generation = reconciliation_schedule(polling.factory)
    running = stage.startswith("running")
    with polling.factory() as db, db.begin():
        db.get(BillingWorkItem, work_id).next_attempt_at = polling.now + timedelta(seconds=10)
    if stage not in ("running_waiting", "running_incomplete"):
        activate(polling)
    if stage == "running_incomplete":
        activate(polling)
        total_price = polling.transport.subscriptions[0].pop("total_price")
    if stage == "linked_inventory":
        assert await polling.tick(19, WorkLane.URGENT)

    entered, release = asyncio.Event(), asyncio.Event()
    read = orchestration.read_subscription_proof

    async def pause_apply(
        client: LbxServerClient,
        subject: ReconciliationSubject | SubscriptionCandidateSubject,
        configuration: Settings,
        *,
        factory: SessionFactory,
        budget: PreflightBudget,
        delegate: Callable[..., Awaitable[Any]] = run_in_threadpool,
        check_agreement_inventory: bool = False,
        retain_point: Callable[[datetime, FinancialPoint], Awaitable[None]] | None = None,
        read_point: SubscriptionPointRead | None = None,
    ) -> SubscriptionProof:
        proof = await read(
            client,
            subject,
            configuration,
            factory=factory,
            budget=budget,
            delegate=delegate,
            check_agreement_inventory=check_agreement_inventory,
            retain_point=retain_point,
            read_point=read_point,
        )
        entered.set()
        await release.wait()
        return proof

    async def signals() -> None:
        if first == "widget":
            assert await polling.tick(20)
            polling.now += timedelta(milliseconds=500)
            assert (await send(cabinet)).status_code == 204
        else:
            polling.now = polling.window.prepared_at + timedelta(seconds=19, milliseconds=500)
            assert (await send(cabinet)).status_code == 204
            assert await polling.tick(20)

    if running:
        with monkeypatch.context() as patch:
            patch.setattr(orchestration, "read_subscription_proof", pause_apply)
            attempt = asyncio.create_task(polling.tick(19, WorkLane.URGENT))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                activate(polling)
                if stage == "running_incomplete":
                    polling.transport.subscriptions[0]["total_price"] = total_price
                with polling.factory() as db:
                    row = db.get(BillingWorkItem, work_id)
                    leases = row.lease_owner, row.lease_expires_at
                    sub = db.scalars(select(ExternalSubscription)).one()
                    source_lease = sub.reconciliation_lease_owner, sub.reconciliation_lease_expires_at
                await signals()
                with polling.factory() as db:
                    row = db.get(BillingWorkItem, work_id)
                    sub = db.scalars(select(ExternalSubscription)).one()
                    assert (row.lease_owner, row.lease_expires_at) == leases
                    assert (sub.reconciliation_lease_owner, sub.reconciliation_lease_expires_at) == source_lease
                    assert row.enqueue_generation == generation
                if stage == "running_independent_hint":
                    with polling.factory() as db, db.begin():
                        work.enroll_subscription(db, db.scalars(select(ExternalSubscription)).one(), hint=True)
                    generation += 1
            finally:
                release.set()
                assert await attempt
    else:
        before = reconciliation_schedule(polling.factory)
        await signals()
        assert reconciliation_schedule(polling.factory) == before
    with polling.factory() as db:
        row = db.get(BillingWorkItem, work_id)
        assert row.enqueue_generation == generation
        signal = ReconciliationQueuePayload.from_job(row).activation_wakeup
        if stage in ("running_waiting", "running_incomplete"):
            assert signal is not None and row.next_attempt_at <= polling.now
        elif stage == "running_independent_hint":
            assert signal is None and row.next_attempt_at <= polling.now
        elif stage != "due":
            assert signal is None and row.next_attempt_at > polling.now

    if stage in ("running_waiting", "running_incomplete"):
        monkeypatch.setattr(paid_read, "database_now", lambda db: polling.now)
        assert await cabinet_status(cabinet) == ("checking", 0)
    if stage in ("due", "running_waiting", "running_incomplete", "running_independent_hint"):
        assert await polling.tick(21, WorkLane.URGENT)
    assert await polling.tick(22, WorkLane.URGENT)
    assert not await polling.tick(23, WorkLane.URGENT)
    with polling.factory() as db:
        assert db.scalars(select(PaidAccessState)).one().access_revision == 1
        assert db.scalars(select(PurchasedAllowance)).one().quantity == 100
        row = db.get(BillingWorkItem, work_id)
        assert ReconciliationQueuePayload.from_job(row).activation_wakeup is None
        assert row.enqueue_generation == generation and row.next_attempt_at > polling.now


@pytest.mark.parametrize("scenario", [True], indirect=True)
@pytest.mark.parametrize("activation_polling", [{"prepared_at": PERIOD_TEST_PREPARED_AT}], indirect=True)
async def test_fresh_waiting_read_covers_hint_and_distinct_delivery_can_advance(
    receiver: ActivationPolling, cabinet: httpx.AsyncClient
) -> None:
    polling = receiver
    polling.now += timedelta(seconds=1)
    assert (await send(cabinet)).status_code == 204
    assert await polling.tick(2, WorkLane.URGENT)
    scheduled = reconciliation_schedule(polling.factory)
    assert scheduled[1] > polling.now
    assert (await send(cabinet)).status_code == 204
    assert reconciliation_schedule(polling.factory) == scheduled
    assert not await polling.tick(3, WorkLane.URGENT)
    # A new delivery can justify another read after the preceding waiting proof.
    assert (await send(cabinet, {**EVENT, "marker": "another-delivery"})).status_code == 204
    assert reconciliation_schedule(polling.factory)[2] == scheduled[2] + 1


@pytest.mark.parametrize("scenario", [True], indirect=True)
@pytest.mark.parametrize("activation_polling", [{"prepared_at": PERIOD_TEST_PREPARED_AT}], indirect=True)
async def test_receipt_is_atomic_and_exact_replay_is_durable(
    receiver: ActivationPolling,
    cabinet: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    polling = receiver
    scheduled = reconciliation_schedule(polling.factory)
    body = httpx.Request("POST", "http://test", json=EVENT).content
    historical = uuid4()
    with polling.factory() as db, db.begin():
        sub = db.scalars(select(ExternalSubscription)).one()
        user_id = sub.user_id
        subscription_id = sub.subscription_id
        db.add(
            ExternalBillingWebhookDelivery(
                delivery_id=historical,
                external_billing_account_id=sub.external_billing_account_id,
                payload_hash=sha256(body).hexdigest(),
                correlation_schema_version="historical",
                correlation_document={},
                evidence_schema_version="historical",
                evidence_document={},
                processing_state=WebhookDeliveryState.PENDING,
                received_at=polling.now,
            )
        )

    with polling.factory() as locker, locker.begin():
        assert locker.get(User, user_id, with_for_update=True) is not None
        refused = await send(cabinet)
    assert refused.status_code == 503
    assert refused.json() == {"detail": {"code": "webhook_temporarily_unavailable"}}
    assert refused.headers["cache-control"] == "no-store"

    def fail_commit(db: Session) -> None:
        db.flush()
        raise RuntimeError("simulated receipt commit failure")

    with monkeypatch.context() as patch:
        patch.setattr(Session, "commit", fail_commit)
        assert (await send(cabinet)).status_code == 500
    assert reconciliation_schedule(polling.factory) == scheduled
    with polling.factory() as db:
        assert db.scalars(select(ExternalBillingWebhookDelivery)).one().delivery_id == historical

    mismatched = {"event": "create_subscription", "parameters": {"agreement_id": 999, "subscription_id": 567}}
    assert (await send(cabinet, mismatched)).status_code == 204
    unknown = await send(cabinet, {"event": "update_subscription"})
    assert unknown.status_code == 204 and unknown.content == b""
    assert unknown.headers["cache-control"] == "no-store"
    assert reconciliation_schedule(polling.factory) == scheduled
    event = {**EVENT, "payment": {"number": "unretained-test-field"}}
    responses = await asyncio.gather(*(send(cabinet, event) for _ in range(3)))
    assert [response.status_code for response in responses] == [204, 204, 204]
    assert all(response.content == b"" and response.headers["cache-control"] == "no-store" for response in responses)
    advanced = reconciliation_schedule(polling.factory)
    assert advanced[2] == scheduled[2] + 1
    restarted = create_app()
    restarted.dependency_overrides[get_session_factory] = lambda: polling.factory
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=restarted), base_url="http://portal.test") as replay:
        assert (await send(replay, event)).status_code == 204
    assert reconciliation_schedule(polling.factory) == advanced
    with polling.factory() as db, db.begin():
        assert db.get(ExternalBillingWebhookDelivery, historical).processing_state == WebhookDeliveryState.PENDING
        receipts = db.scalars(
            select(ExternalBillingWebhookDelivery).where(
                ExternalBillingWebhookDelivery.evidence_schema_version == RECEIPT_SCHEMA
            )
        ).all()
        assert {receipt.processing_state for receipt in receipts} == {
            WebhookDeliveryState.IGNORED,
            WebhookDeliveryState.PROCESSED,
        }
        assert len(receipts) == 2
        processed = next(receipt for receipt in receipts if receipt.processing_state == WebhookDeliveryState.PROCESSED)
        assert processed.evidence_document == {"event": "create_subscription", "decision": "advanced"}
        assert processed.correlation_document == {
            "agreement_id": 456,
            "subscription_id": 567,
            "local_subscription_id": str(subscription_id),
        }
        assert all(
            "payment" not in str(row.evidence_document) and "payment" not in str(row.correlation_document)
            for row in receipts
        )
        processed.correlation_document = {
            **processed.correlation_document,
            "local_subscription_id": {"invalid": "retained value"},
        }
    with caplog.at_level("INFO", logger="payment_portal.billing"):
        assert (await send(cabinet, event)).status_code == 204
    logged = [record.structured for record in caplog.records if record.msg == "lbx_activation_webhook"]
    assert logged[-1]["decision"] == "duplicate" and logged[-1]["subscription_id"] is None
    assert reconciliation_schedule(polling.factory) == advanced
    assert not polling.transport.requests


@pytest.mark.parametrize("scenario", [True], indirect=True)
@pytest.mark.parametrize("activation_polling", [{"prepared_at": PERIOD_TEST_PREPARED_AT}], indirect=True)
async def test_early_unbound_signal_leaves_ordinary_recovery(
    receiver: ActivationPolling, cabinet: httpx.AsyncClient
) -> None:
    polling = receiver
    original = reconciliation_schedule(polling.factory)
    with polling.factory() as db, db.begin():
        db.scalars(select(ExternalBillingCustomer)).one().binding_state = Binding.UNBOUND
    assert (await send(cabinet)).status_code == 204
    with polling.factory() as db, db.begin():
        assert db.scalars(select(ExternalBillingWebhookDelivery)).one().processing_state == WebhookDeliveryState.IGNORED
        db.scalars(select(ExternalBillingCustomer)).one().binding_state = Binding.BOUND
    assert (await send(cabinet)).status_code == 204
    assert reconciliation_schedule(polling.factory) == original
    assert not polling.transport.requests
    activate(polling)
    elapsed = (original[1] - polling.window.prepared_at).total_seconds()
    assert await polling.tick(elapsed, WorkLane.URGENT)
    assert await polling.tick(elapsed + 1, WorkLane.URGENT)
    with polling.factory() as db:
        assert db.scalars(select(PaidAccessState)).one().access_revision == 1
        assert db.scalars(select(PurchasedAllowance)).one().quantity == 100


@pytest.mark.parametrize("scenario", [True], indirect=True)
@pytest.mark.parametrize("activation_polling", [{"prepared_at": PERIOD_TEST_PREPARED_AT}], indirect=True)
async def test_receipt_keeps_the_sibling_agreement_and_schedule_unchanged(
    receiver: ActivationPolling, cabinet: httpx.AsyncClient, scenario: tuple
) -> None:
    polling = receiver
    original = reconciliation_schedule(polling.factory)
    template = scenario[2]
    meaning = template.accepted.meaning.model_copy(update={"expected_technical_terms_digest": None})
    sibling = historical_link(
        polling.factory,
        replace(template, accepted=template.accepted.model_copy(update={"meaning": meaning})),
        polling.transport,
        "brief_decoder",
        1,
    )
    polling.transport.requests.clear()

    def sibling_state() -> tuple:
        with polling.factory() as db:
            sub = db.scalars(
                select(ExternalSubscription).where(ExternalSubscription.purchase_intent_id == sibling.id)
            ).one()
            row = db.scalars(select(BillingWorkItem).where(BillingWorkItem.coalescing_key == work.key(sub))).one()
            return sub.external_agreement_id, sub.latest_observation_id, row.enqueue_generation, row.next_attempt_at

    before = sibling_state()
    mismatched = {
        "event": "create_subscription",
        "parameters": {"agreement_id": int(before[0]), "subscription_id": 567},
    }
    assert (await send(cabinet, mismatched)).status_code == 204
    assert (await send(cabinet)).status_code == 204
    with polling.factory() as db:
        assert db.get(BillingWorkItem, original[0]).enqueue_generation == original[2] + 1
    assert sibling_state() == before
    assert not polling.transport.requests


async def test_opt_in_authentication_rejects_before_body_parsing(
    portal: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def assert_refused(response: httpx.Response, status: int, code: str) -> None:
        assert response.status_code == status
        assert response.json() == {"detail": {"code": code}}
        assert response.headers["cache-control"] == "no-store"

    assert_refused(await portal.post(PATH, params={"api_key": SECRET}, json=EVENT), 404, "webhook_unavailable")
    monkeypatch.setattr(billing_routes, "settings", step1_settings(lbx_webhook_enabled=True, lbx_webhook_secret=SECRET))
    for values in ({}, {"api_key": "wrong"}, {"api_key": [SECRET, SECRET]}):
        response = await portal.post(PATH, params=values, content=b"not json")
        assert_refused(response, 401, "webhook_authentication_failed")
    assert_refused(
        await portal.post(PATH, params={"api_key": SECRET}, content=b"not json"), 400, "webhook_event_invalid"
    )
    assert_refused(
        await portal.post(PATH, params={"api_key": SECRET}, content=b" " * 65537), 413, "webhook_event_too_large"
    )
    trailing_slash = await portal.post(PATH + "/", params={"api_key": SECRET}, json=EVENT, follow_redirects=False)
    assert_refused(trailing_slash, 404, "webhook_unavailable")
    assert "location" not in trailing_slash.headers
    assert_refused(
        await send(
            portal, {"event": "create_subscription", "parameters": {"agreement_id": "456", "subscription_id": 567}}
        ),
        400,
        "webhook_event_invalid",
    )
