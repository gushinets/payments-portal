"""DEV-821 worker decisions with disposable PostgreSQL and simulated LBX."""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.composition.purchases import advance_purchase, recover_financial
from app.composition.sources import SourceResources, source_resources
from app.domains.billing import background_recovery as recovery
from app.domains.billing.contracts import BillingRefused
from app.domains.billing.work_contracts import WorkLane
from app.domains.purchases import service
from app.domains.purchases.contracts import Purchase
from app.jobs.billing import BillingWorker
from app.infrastructure.preflight import PreflightBudget
from app.infrastructure.queries import billing_reconciliation
from app.models import BillingWorkItem, ExternalCreateOperationState as State
from apps.api.tests.support.any709_step1 import step1_settings
from apps.api.tests.support.any709_step3 import PurchaseTransport
from apps.api.tests.test_any709_step3_postgres import TOKEN
from apps.api.tests.test_billing_background_recovery_postgres import (
    anyio_backend as anyio_backend,
    background_scenario as background_scenario,
    due,
    job,
    original,
)

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]
PATH = "/subscriptions"


class FailingClose(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b'{"code":201,"response":{"subscription_id":567}}'

    async def aclose(self) -> None:
        raise httpx.ReadError("simulated close failure")


async def tick(factory: sessionmaker[Session], sources: SourceResources) -> None:
    worker = BillingWorker(step1_settings(), factory, sources.require_lbx())
    try:
        assert await worker.tick(WorkLane.URGENT)
    finally:
        await worker.aclose()


def searches(transport: PurchaseTransport, start: int) -> list[dict[str, int | str]]:
    return [
        json.loads(request.content)
        for request in transport.requests[start:]
        if request.method == "GET" and request.url.path.endswith(PATH) and "agreement_id" in json.loads(request.content)
    ]


@pytest.fixture
async def interrupted(
    background_scenario: tuple[PurchaseTransport, SourceResources, Purchase],
    postgres_session_factory: sessionmaker[Session],
    request: pytest.FixtureRequest,
) -> AsyncIterator[tuple[PurchaseTransport, SourceResources, Purchase]]:
    transport, _, purchase = background_scenario
    created = request.param == "lost_reply"

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith(PATH) and not transport.creates(PATH):
            if created:
                transport.respond(request)
                raise httpx.ReadError("simulated lost reply")
            transport.requests.append(request)
            raise httpx.ReadTimeout("simulated timeout before transmission")
        return transport.respond(request)

    config = step1_settings()
    async with source_resources(
        config, kernel_transport=httpx.MockTransport(transport.kernel), lbx_transport=httpx.MockTransport(respond)
    ) as sources:
        saved = await advance_purchase(
            sources, config, factory=postgres_session_factory, token=TOKEN, purchase_id=purchase.id
        )
        assert saved.operations[1].state == State.UNKNOWN and saved.held
        assert transport.creates(PATH) == 1 and len(transport.subscriptions) == int(created)
        yield transport, sources, saved


async def test_receipt_survives_failed_response_cleanup(
    background_scenario: tuple[PurchaseTransport, SourceResources, Purchase],
    postgres_session_factory: sessionmaker[Session],
) -> None:
    transport, _, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()

    def respond(request: httpx.Request) -> httpx.Response:
        response = transport.respond(request)
        if request.method == "POST" and request.url.path.endswith(PATH):
            transport.hide.add(PATH)
            return httpx.Response(201, stream=FailingClose(), headers={"Content-Type": "application/json"})
        return response

    async with source_resources(
        config, kernel_transport=httpx.MockTransport(transport.kernel), lbx_transport=httpx.MockTransport(respond)
    ) as sources:
        saved = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
        assert saved.operations[1].candidate_id == "567"
        if not saved.operations[1].bound_id:
            await tick(factory, sources)
        assert service.read_purchase(factory, purchase.user_id, purchase.id).operations[1].bound_id == "567"
        assert transport.creates(PATH) == 1


@pytest.mark.parametrize("interrupted", ["timeout"], indirect=True)
async def test_repeat_needs_a_new_pair_after_each_interruption(
    interrupted: tuple[PurchaseTransport, SourceResources, Purchase],
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport, sources, purchase = interrupted
    factory, config = postgres_session_factory, step1_settings()
    operation = purchase.operations[1]
    before = original(factory, operation.id)
    await recover_financial(sources, config, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id)
    await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
    assert transport.creates(PATH) == 1

    respond = transport.respond

    def lose_second(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith(PATH) and transport.creates(PATH) == 1:
            transport.requests.append(request)
            raise httpx.ReadError("simulated connection loss")
        return respond(request)

    monkeypatch.setattr(transport, "respond", lose_second)
    for count in (2, 3):
        start = len(transport.requests)
        await tick(factory, sources)
        posts = [r for r in transport.requests if r.method == "POST" and r.url.path.endswith(PATH)]
        assert len(posts) == count and posts[-1].content == posts[0].content
        assert searches(transport, start)[:2] == [
            {"user_id": 345, "agreement_id": 456, "outer_id": operation.key},
            {"user_id": 345, "agreement_id": 456},
        ]
        saved = service.read_purchase(factory, purchase.user_id, purchase.id)
        current = saved.operations[1]
        assert saved.held and saved.accepted == purchase.accepted
        assert current.fence != operation.fence and current.id == operation.id
        assert original(factory, operation.id) == before
        row = job(factory, recovery.RECOVERY, operation.id)
        assert row.active_recovery_deadline_at == operation.deadline == before[2] + timedelta(hours=2)
        assert row.lease_owner is None
        if count == 2:
            assert not transport.subscriptions
            assert current.state == State.UNKNOWN and row.work_state == "pending"
            assert row.payload_document["interrupted_send"] == {
                "fence": str(current.fence),
                "reason": "connection_lost",
            }
            due(factory, recovery.RECOVERY, operation.id)
            operation = current
        else:
            assert len(transport.subscriptions) == 1
            assert current.bound_id == "567" and row.work_state == "completed"
    assert transport.creates("/agreements") == 1


@pytest.mark.parametrize(
    ("outcome", "interrupted"),
    [
        ("wide_only", "lost_reply"),
        ("multiple", "lost_reply"),
        ("incomplete", "timeout"),
        ("closed", "timeout"),
        ("superseded", "timeout"),
        ("price", "timeout"),
    ],
    indirect=["interrupted"],
)
async def test_worker_decisions_before_repeat(
    interrupted: tuple[PurchaseTransport, SourceResources, Purchase],
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
) -> None:
    transport, sources, purchase = interrupted
    factory = postgres_session_factory
    operation = purchase.operations[1]
    respond = transport.respond
    if outcome == "multiple":
        transport.subscriptions.append({**transport.subscriptions[0], "subscription_id": 568})
    if outcome == "price":
        transport.change_price()

    def intercept(request: httpx.Request) -> httpx.Response:
        response = respond(request)
        if outcome == "closed" and request.url.path.endswith("/agreements/456"):
            return transport.response({**transport.agreements[0], "close_date": "2026-11-01"})
        if request.method == "GET" and request.url.path.endswith(PATH):
            body = json.loads(request.content)
            if "outer_id" in body and outcome in {"wide_only", "multiple"}:
                return transport.response(transport.subscriptions[:1] if outcome == "multiple" else [])
            if "agreement_id" in body and "outer_id" not in body:
                if outcome == "incomplete":
                    return httpx.Response(200, json={"code": 200})
                if outcome == "superseded":
                    with factory() as db:
                        row = db.get(BillingWorkItem, job(factory, recovery.RECOVERY, operation.id).work_item_id)
                        row.enqueue_generation += 1
                        db.commit()
        return response

    with monkeypatch.context() as scope:
        scope.setattr(transport, "respond", intercept)
        start = len(transport.requests)
        await tick(factory, sources)
    saved = service.read_purchase(factory, purchase.user_id, purchase.id)
    current = saved.operations[1]
    assert saved.held and transport.creates(PATH) == 1
    if outcome == "wide_only":
        assert len(searches(transport, start)) == 2 and current.bound_id == "567"
    elif outcome in {"multiple", "price"}:
        assert current.state == State.MANUAL_REVIEW
    else:
        assert current.bound_id is None and current.fence == operation.fence
    if outcome in {"superseded", "incomplete"}:
        due(factory, recovery.RECOVERY, operation.id)
        start = len(transport.requests)
        await tick(factory, sources)
        assert len(searches(transport, start)) >= 2 and transport.creates(PATH) == 2


@pytest.mark.parametrize("ended", [False, True])
@pytest.mark.parametrize("interrupted", ["lost_reply"], indirect=True)
async def test_known_original_survives_failed_tariff_then_empty_search_after_restart(
    interrupted: tuple[PurchaseTransport, SourceResources, Purchase],
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    ended: bool,
) -> None:
    transport, sources, purchase = interrupted
    factory = postgres_session_factory
    respond = transport.respond
    if ended:
        transport.subscriptions[0]["state"] = 3

    def fail_tariff(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/tariffs/701"):
            return httpx.Response(403)
        return respond(request)

    with monkeypatch.context() as scope:
        scope.setattr(transport, "respond", fail_tariff)
        await tick(factory, sources)
    op = service.read_purchase(factory, purchase.user_id, purchase.id).operations[1]
    assert op.candidate_id is None
    assert op.point_history.latest.provider_object_id == "567"
    assert op.point_history.latest.fact == ("subscription_ended" if ended else "subscription_non_ended")
    assert op.point_history.latest.point_read_at <= datetime.now(UTC)
    transport.hide.add(PATH)
    due(factory, recovery.RECOVERY, op.id)
    await tick(factory, sources)
    assert service.read_purchase(factory, purchase.user_id, purchase.id).operations[1].bound_id == "567"
    assert transport.creates(PATH) == 1


@pytest.mark.parametrize("expiry", [False, True])
@pytest.mark.parametrize("interrupted", ["timeout"], indirect=True)
async def test_lease_reclaimed_or_deadline_reached_after_empty_pair(
    interrupted: tuple[PurchaseTransport, SourceResources, Purchase],
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    expiry: bool,
) -> None:
    transport, sources, purchase = interrupted
    factory, client = postgres_session_factory, sources.require_lbx()
    operation = purchase.operations[1]
    now = operation.deadline - timedelta(seconds=10) if expiry else datetime.now(UTC)
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: now)
    ready, resume = asyncio.Event(), asyncio.Event()
    prepare = client.prepare_customer_create

    async def wait_after_search(*, budget: PreflightBudget) -> None:
        await prepare(budget=budget)
        if not ready.is_set():
            ready.set()
            await resume.wait()

    monkeypatch.setattr(client, "prepare_customer_create", wait_after_search)
    start = len(transport.requests)
    first = asyncio.create_task(tick(factory, sources))
    try:
        await asyncio.wait_for(ready.wait(), 5)
        assert len(searches(transport, start)) == 2
        row = job(factory, recovery.RECOVERY, operation.id)
        assert row.lease_owner is not None
        if expiry:
            now = operation.deadline
            resume.set()
            await first
            assert job(factory, recovery.RECOVERY, operation.id).work_state == "paused"
            assert transport.creates(PATH) == 1
        else:
            now = row.lease_expires_at + timedelta(seconds=1)
            start = len(transport.requests)
            await tick(factory, sources)
            assert len(searches(transport, start)) >= 2
            resume.set()
            with pytest.raises(BillingRefused, match="billing_work_stale"):
                await first
            assert transport.creates(PATH) == 2
        saved = service.read_purchase(factory, purchase.user_id, purchase.id)
        assert saved.held and saved.operations[1].deadline == operation.deadline
    finally:
        resume.set()
        await asyncio.gather(first, return_exceptions=True)
