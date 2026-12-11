"""Subscription CREATE replay through the real worker with simulated LBX."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from time import monotonic
from uuid import UUID

import anyio
import httpx
import pytest
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.composition import purchase_inventory
from app.composition.purchase_recovery import recover_financial
from app.composition.purchases import advance_purchase
from app.composition.sources import source_resources
from app.domains.billing import background_recovery as recovery
from app.domains.billing.contracts import BillingRefused
from app.domains.billing.financial_point import FinancialPointFact
from app.domains.billing.work_contracts import WorkLane
from app.domains.catalog.link_publication import publish_product_link
from app.domains.purchases import financial, service
from app.domains.purchases.contracts import SubscriptionReplayEvidence, SubscriptionSendInterruption
from app.infrastructure.preflight import PreflightBudget, PreflightDeadlineExceeded
from app.integrations.lbx import current_offer
from app.integrations.lbx.financial import NewSubscription
from app.jobs.billing import BillingWorker
from app.models import BillingWorkItem, ExternalCreateOperationKind as Kind, PurchaseIntentState
from apps.api.tests.support.any709_step1 import link_document, link_selection, step1_settings
from apps.api.tests.test_any709_step3_postgres import TOKEN, accept, setup_purchase
from apps.api.tests.test_billing_background_recovery_postgres import (
    anyio_backend as anyio_backend,
    job,
    original,
)
from apps.api.tests.test_purchase_late_objects_postgres import (
    cases_for,
    resolve_terminal_fixture,
    serve_replacement_tariff,
)

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]


def prioritize_recovery(factory: sessionmaker[Session], operation_id: UUID) -> int:
    work_id = job(factory, recovery.RECOVERY, operation_id).work_item_id
    with factory() as db:
        work_row = db.get(BillingWorkItem, work_id)
        work_row.next_attempt_at = datetime.now(UTC) - timedelta(minutes=5)
        attempt_count = work_row.attempt_count
        db.commit()
    return attempt_count


@pytest.mark.parametrize(
    "initial_result",
    [
        "empty",
        "created",
        "connection_lost",
        "failed_search",
        "second_timeout",
        "unsent_replay",
        "ended_changed_hint",
        "payable_changed_hint",
    ],
)
async def test_subscription_worker_replays_only_after_exact_empty_search(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    initial_result: str,
) -> None:
    monkeypatch.setattr(current_offer, "utc_now", lambda: datetime(2026, 10, 27, 12, tzinfo=UTC))
    factory, configuration = postgres_session_factory, step1_settings()
    transport = setup_purchase(factory)
    posts: list[httpx.Request] = []
    searches: list[dict[str, int | str]] = []
    failed_search = False

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal failed_search
        if request.url.path.endswith("/subscriptions"):
            if request.method == "POST":
                posts.append(request)
                if len(posts) == 1:
                    if initial_result in {"created", "ended_changed_hint", "payable_changed_hint"}:
                        transport.respond(request)
                    if initial_result != "created" and transport.subscriptions:
                        transport.subscriptions[0]["outer_id"] = "changed-provider-hint"
                        if initial_result == "ended_changed_hint":
                            transport.subscriptions[0].update(state=3, current_blocking=3)
                        else:
                            transport.change_price()
                    if initial_result == "connection_lost":
                        raise httpx.ReadError("synthetic connection loss", request=request)
                    raise httpx.ReadTimeout("synthetic lost response", request=request)
                if len(posts) == 2 and initial_result == "second_timeout":
                    # A wakeup during I/O leaves the current send and lease in place.
                    with factory() as db:
                        work_row = db.get(BillingWorkItem, initial_work.work_item_id)
                        work_row.enqueue_generation += 1
                        db.commit()
                    raise httpx.ReadTimeout("synthetic lost replay response", request=request)
                if len(posts) == 2 and initial_result == "unsent_replay":
                    raise httpx.ConnectError("synthetic no dispatch", request=request)
            if request.method == "GET" and posts:
                search = json.loads(request.content)
                if "outer_id" in search:
                    searches.append(search)
                if initial_result == "failed_search" and not failed_search:
                    failed_search = True
                    return transport.response(None, status=403)
        return transport.respond(request)

    async with source_resources(
        configuration,
        kernel_transport=httpx.MockTransport(transport.kernel),
        lbx_transport=httpx.MockTransport(respond),
    ) as sources:
        purchase = await accept(sources, factory)
        pending = await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
    assert pending.state == PurchaseIntentState.AWAITING_EXTERNAL_RESULT and pending.held
    operation = next(op for op in pending.operations if op.kind == Kind.SUBSCRIPTION)
    agreement = next(op for op in pending.operations if op.kind == Kind.AGREEMENT)
    history = original(factory, operation.id)
    initial_work = job(factory, recovery.RECOVERY, operation.id)
    active_deadline = initial_work.active_recovery_deadline_at
    evidence = SubscriptionReplayEvidence.from_work_payload(initial_work.payload_document)
    assert evidence is not None and evidence.send_fence == operation.fence
    assert evidence.interruption == (
        SubscriptionSendInterruption.CONNECTION_LOST
        if initial_result == "connection_lost"
        else SubscriptionSendInterruption.TIMEOUT
    )

    needs_second_search = initial_result in {"failed_search", "second_timeout", "unsent_replay"}
    for index in range(2 if needs_second_search else 1):
        # Reopen the client and worker as after restart. Only database state survives.
        attempt_count = prioritize_recovery(factory, operation.id)
        async with source_resources(
            configuration,
            kernel_transport=httpx.MockTransport(transport.kernel),
            lbx_transport=httpx.MockTransport(respond),
        ) as sources:
            worker = BillingWorker(configuration, factory, sources.require_lbx())
            try:
                assert await worker.tick(WorkLane.URGENT)
            finally:
                await worker.aclose()
        saved_work = job(factory, recovery.RECOVERY, operation.id)
        assert saved_work.attempt_count == attempt_count + 1
        if index == 0 and needs_second_search:
            after_failure = service.read_purchase(factory, purchase.user_id, purchase.id)
            current = next(op for op in after_failure.operations if op.kind == Kind.SUBSCRIPTION)
            assert after_failure.state == PurchaseIntentState.AWAITING_EXTERNAL_RESULT and after_failure.held
            assert current.can_replay_subscription and len(searches) == 1
            retained = SubscriptionReplayEvidence.from_work_payload(saved_work.payload_document)
            assert retained is not None and retained.applies_to(current.fence)
            if initial_result == "failed_search":
                assert len(posts) == 1 and retained == evidence
                assert saved_work.payload_document["last_failure"]["code"] == "lbx_scope_forbidden"
            elif initial_result == "second_timeout":
                assert len(posts) == 2 and retained.send_fence == current.fence != operation.fence
            else:
                assert len(posts) == 2 and retained.send_fence == operation.fence != current.fence
                assert retained.unsent_replay_fence == current.fence

    result = service.read_purchase(factory, purchase.user_id, purchase.id)
    expected_posts = 2
    if initial_result in {"created", "ended_changed_hint", "payable_changed_hint"}:
        expected_posts = 1
    if initial_result in {"second_timeout", "unsent_replay"}:
        expected_posts = 3
    assert len(posts) == expected_posts
    assert len(searches) == (2 if needs_second_search else 1)
    assert searches and all(
        lookup == {"user_id": 345, "agreement_id": int(agreement.bound_id), "outer_id": operation.key}
        for lookup in searches
    )
    assert all(request.content == posts[0].content for request in posts)
    assert len(transport.subscriptions) == 1
    assert result.held and next(op for op in result.operations if op.kind == Kind.SUBSCRIPTION).bound_id == "567"
    if initial_result != "ended_changed_hint":
        assert result.state == PurchaseIntentState.LINKED
    assert original(factory, operation.id) == history
    assert job(factory, recovery.RECOVERY, operation.id).active_recovery_deadline_at == active_deadline


async def test_ended_original_blocks_replay_after_tariff_failure_and_list_omission(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(current_offer, "utc_now", lambda: datetime(2026, 10, 27, 12, tzinfo=UTC))
    factory, configuration = postgres_session_factory, step1_settings()
    transport = setup_purchase(factory)
    point_reads = 0
    tariff_failures = 0
    tariff_unavailable = False

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal point_reads, tariff_failures
        path = request.url.path.removeprefix("/api/rest/v1")
        if request.method == "POST" and path == "/subscriptions":
            response = transport.respond(request)
            if transport.creates("/subscriptions") == 1:
                raise httpx.ReadTimeout("synthetic lost original reply", request=request)
            return response
        if path == "/subscriptions/567":
            point_reads += 1
        if tariff_unavailable and path.startswith("/tariffs/") and point_reads:
            tariff_failures += 1
            return transport.response(None, status=403)
        return transport.respond(request)

    async with source_resources(
        configuration,
        kernel_transport=httpx.MockTransport(transport.kernel),
        lbx_transport=httpx.MockTransport(respond),
    ) as sources:
        purchase = await accept(sources, factory)
        pending = await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
    operation = next(op for op in pending.operations if op.kind == Kind.SUBSCRIPTION)
    assert pending.held and operation.can_replay_subscription and operation.candidate_id is None
    transport.subscriptions[0].update(state=3, current_blocking=3)
    tariff_unavailable = True

    async def run_worker() -> None:
        attempt_count = prioritize_recovery(factory, operation.id)
        async with source_resources(configuration, lbx_transport=httpx.MockTransport(respond)) as sources:
            worker = BillingWorker(configuration, factory, sources.require_lbx())
            try:
                assert await worker.tick(WorkLane.URGENT)
            finally:
                await worker.aclose()
        assert job(factory, recovery.RECOVERY, operation.id).attempt_count == attempt_count + 1

    await run_worker()
    assert point_reads == tariff_failures == 1
    assert transport.creates("/subscriptions") == 1

    tariff_unavailable = False
    transport.hide.add("/subscriptions")
    await run_worker()
    assert transport.creates("/subscriptions") == 1
    held = service.read_purchase(factory, purchase.user_id, purchase.id)
    current = next(op for op in held.operations if op.id == operation.id)
    assert held.held and current.bound_id is None and current.candidate_id is None
    assert current.point_history is not None
    assert current.point_history.latest.provider_object_id == "567"
    assert current.point_history.latest.fact == FinancialPointFact.SUBSCRIPTION_ENDED

    transport.hide.remove("/subscriptions")
    await run_worker()
    recovered = service.read_purchase(factory, purchase.user_id, purchase.id)
    assert recovered.held
    assert next(op for op in recovered.operations if op.id == operation.id).bound_id == "567"
    assert transport.creates("/subscriptions") == 1


@pytest.mark.parametrize("failed_get", ["/agreements/1456", "/tariffs/701"], ids=["agreement", "tariff"])
async def test_agreement_conflict_blocks_replay_after_followup_failure_and_empty_lists(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    failed_get: str,
) -> None:
    monkeypatch.setattr(current_offer, "utc_now", lambda: datetime(2026, 10, 27, 12, tzinfo=UTC))
    factory, configuration = postgres_session_factory, step1_settings()
    transport = setup_purchase(factory)
    point_seen = False
    followup_gets: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal point_seen
        path = request.url.path.removeprefix("/api/rest/v1")
        if request.method == "POST" and path == "/subscriptions":
            response = transport.respond(request)
            if transport.creates("/subscriptions") == 1:
                raise httpx.ReadTimeout("synthetic lost original reply", request=request)
            return response
        if path == "/subscriptions/567":
            # Both preceding LISTs still matched the original agreement.
            point_seen = True
            transport.subscriptions[0]["agreement_id"] = 1456
        if point_seen and "/subscriptions" not in transport.hide and path in {"/agreements/1456", "/tariffs/701"}:
            followup_gets.append(path)
            if path == failed_get:
                return transport.response(None, status=403)
        return transport.respond(request)

    async with source_resources(
        configuration,
        kernel_transport=httpx.MockTransport(transport.kernel),
        lbx_transport=httpx.MockTransport(respond),
    ) as sources:
        purchase = await accept(sources, factory)
        pending = await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
    operation = next(op for op in pending.operations if op.kind == Kind.SUBSCRIPTION)
    assert pending.held and operation.can_replay_subscription and operation.candidate_id is None
    transport.agreements.append(
        {**transport.agreements[0], "agreement_id": 1456, "agreement_number": "other-agreement"}
    )

    async def run_worker() -> None:
        attempt_count = prioritize_recovery(factory, operation.id)
        async with source_resources(configuration, lbx_transport=httpx.MockTransport(respond)) as sources:
            worker = BillingWorker(configuration, factory, sources.require_lbx())
            try:
                assert await worker.tick(WorkLane.URGENT)
            finally:
                await worker.aclose()
        assert job(factory, recovery.RECOVERY, operation.id).attempt_count == attempt_count + 1

    await run_worker()
    assert point_seen and transport.creates("/subscriptions") == 1
    after_point = service.read_purchase(factory, purchase.user_id, purchase.id)

    transport.hide.add("/subscriptions")
    await run_worker()
    assert transport.creates("/subscriptions") == 1
    settled = service.read_purchase(factory, purchase.user_id, purchase.id)
    assert after_point.held and settled.held
    assert after_point.state == settled.state == PurchaseIntentState.MANUAL_REVIEW
    assert after_point.reason == settled.reason == "purchase_binding_conflict"
    assert followup_gets == ["/agreements/1456"]


@pytest.mark.parametrize(
    "blocker",
    [
        "http_error",
        "protocol_error",
        "transport_error",
        "incomplete",
        "ambiguous",
        "point_404",
        "receipt",
        "closed",
        "terms",
        "expired",
        "lost_claim_ack",
    ],
)
async def test_subscription_replay_requires_qualifying_send_and_current_clear_proof(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    blocker: str,
) -> None:
    monkeypatch.setattr(current_offer, "utc_now", lambda: datetime(2026, 10, 27, 12, tzinfo=UTC))
    factory, configuration = postgres_session_factory, step1_settings()
    transport = setup_purchase(factory)
    posts = 0
    exact_lookups = 0
    subscription_lists = 0
    point_reads = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal posts, exact_lookups, subscription_lists, point_reads
        path = request.url.path
        if path.endswith("/subscriptions") and request.method == "POST":
            posts += 1
            assert posts == 1
            if blocker == "http_error":
                return transport.response(None, status=500)
            if blocker == "protocol_error":
                raise httpx.RemoteProtocolError("synthetic malformed HTTP response", request=request)
            if blocker == "transport_error":
                raise httpx.TransportError("synthetic unclassified transport failure", request=request)
            if blocker in {"ambiguous", "point_404"}:
                transport.respond(request)
            raise httpx.ReadTimeout("synthetic lost response", request=request)
        if path.endswith("/subscriptions") and posts:
            subscription_lists += 1
            if "outer_id" in json.loads(request.content):
                exact_lookups += 1
                if blocker == "incomplete":
                    return httpx.Response(200, json={"code": 200})
                if blocker == "ambiguous":
                    (row,) = transport.subscriptions
                    return transport.response([row, {**row, "subscription_id": 999}])
        if "/subscriptions/" in path and blocker in {"point_404", "receipt"}:
            point_reads += 1
            return transport.response(None, status=404)
        return transport.respond(request)

    async with source_resources(
        configuration,
        kernel_transport=httpx.MockTransport(transport.kernel),
        lbx_transport=httpx.MockTransport(respond),
    ) as sources:
        purchase = await accept(sources, factory)
        pending = await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
        assert pending.state == PurchaseIntentState.AWAITING_EXTERNAL_RESULT and pending.held
        operation = next(op for op in pending.operations if op.kind == Kind.SUBSCRIPTION)
        if blocker == "receipt":
            assert financial.record_receipt(factory, pending, replace(operation, may_send=True), 567)
        elif blocker == "closed":
            transport.agreements[0]["close_date"] = datetime.now(UTC).date().isoformat()
        elif blocker == "terms":
            transport.change_price()
        elif blocker == "expired":
            with factory() as db:
                work = db.get(BillingWorkItem, job(factory, recovery.RECOVERY, operation.id).work_item_id)
                work.active_recovery_deadline_at = datetime.now(UTC) - timedelta(seconds=1)
                db.commit()
        elif blocker == "lost_claim_ack":
            claim_replay = financial.claim_subscription_replay

            def lose_confirmation(*args: object) -> None:
                assert claim_replay(*args) is not None
                raise BillingRefused("billing_busy", 409)

            monkeypatch.setattr(financial, "claim_subscription_replay", lose_confirmation)

    for _ in range(2 if blocker == "lost_claim_ack" else 1):
        attempt_count = prioritize_recovery(factory, operation.id)
        async with source_resources(
            configuration,
            lbx_transport=httpx.MockTransport(respond),
        ) as sources:
            worker = BillingWorker(configuration, factory, sources.require_lbx())
            try:
                assert await worker.tick(WorkLane.URGENT)
            finally:
                await worker.aclose()
        assert job(factory, recovery.RECOVERY, operation.id).attempt_count == attempt_count + 1

    result = service.read_purchase(factory, purchase.user_id, purchase.id)
    assert posts == 1 and result.held
    assert exact_lookups == (
        0 if blocker in {"http_error", "protocol_error", "transport_error", "receipt", "expired"} else 1
    )
    if blocker in {"point_404", "receipt"}:
        assert point_reads == 1
    if blocker == "lost_claim_ack":
        assert subscription_lists > exact_lookups
        current = next(op for op in result.operations if op.kind == Kind.SUBSCRIPTION)
        assert current.fence != operation.fence and not current.can_replay_subscription
    if blocker == "expired":
        assert job(factory, recovery.RECOVERY, operation.id).work_state == "paused"
    if blocker == "terms":
        assert result.state == PurchaseIntentState.MANUAL_REVIEW


@pytest.mark.parametrize(
    "late_when",
    ["during_inventory", "after_inventory", "old_tariff", "old_tariff_repeat_list", "old_tariff_failed_repeat_list"],
)
async def test_late_case_blocks_subscription_replay_after_empty_search(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    late_when: str,
) -> None:
    monkeypatch.setattr(current_offer, "utc_now", lambda: datetime(2026, 10, 27, 12, tzinfo=UTC))
    factory, configuration = postgres_session_factory, step1_settings()
    transport = setup_purchase(factory)
    replacement_posts = 0
    exact_lookups = 0
    inventory_reads = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal replacement_posts, exact_lookups, inventory_reads
        if request.url.path.endswith("/subscriptions"):
            body = json.loads(request.content)
            if request.method == "POST" and body["agreement_id"] != 456:
                replacement_posts += 1
                assert replacement_posts == 1
                raise httpx.ReadTimeout("synthetic lost response", request=request)
            if request.method == "GET" and "outer_id" in body:
                exact_lookups += 1
            elif request.method == "GET" and exact_lookups and "agreement_id" not in body:
                inventory_reads += 1
                if late_when == "old_tariff_repeat_list" and inventory_reads == 2:
                    add_late_subscription_on_old_tariff()
                if late_when == "old_tariff_failed_repeat_list" and inventory_reads == 2:
                    return transport.response(None, status=403)
        return transport.respond(request)

    def make_old_subscription_live() -> None:
        transport.subscriptions[0]["state"] = 2
        transport.agreements[0]["close_date"] = None

    def add_late_subscription_on_old_tariff() -> None:
        transport.agreements.append({**transport.agreements[0], "agreement_id": 1456, "close_date": None})
        transport.subscriptions.append(
            {**transport.subscriptions[0], "agreement_id": 1456, "subscription_id": 1567, "state": 2}
        )

    async with source_resources(
        configuration,
        kernel_transport=httpx.MockTransport(transport.kernel),
        lbx_transport=httpx.MockTransport(respond),
    ) as sources:
        original_purchase = await accept(sources, factory)
        original_purchase = await advance_purchase(
            sources, configuration, factory=factory, token=TOKEN, purchase_id=original_purchase.id
        )
        resolve_terminal_fixture(factory, configuration, original_purchase, transport)
        if late_when.startswith("old_tariff"):
            serve_replacement_tariff(transport, monkeypatch)
            publish_product_link(
                factory,
                evaluation=link_document(selection=link_selection(tariff_id=702)),
                expected_previous_revision=1,
                deadline=monotonic() + 5,
                lock_timeout_seconds=1,
                provider_origin=configuration.lbx_provider_origin,
            )
        replacement = await accept(sources, factory, key="replacement")
        pending = await advance_purchase(
            sources, configuration, factory=factory, token=TOKEN, purchase_id=replacement.id
        )
        assert pending.state == PurchaseIntentState.AWAITING_EXTERNAL_RESULT and pending.held
        operation = next(op for op in pending.operations if op.kind == Kind.SUBSCRIPTION)
        assert not cases_for(factory, original_purchase)
        if late_when == "during_inventory":
            make_old_subscription_live()
        elif late_when in {"old_tariff", "old_tariff_failed_repeat_list"}:
            add_late_subscription_on_old_tariff()
        elif late_when == "after_inventory":
            collect = purchase_inventory.collect_inventory

            async def open_case_after_snapshot(*args: object, **kwargs: object) -> object:
                snapshot = await collect(*args, **kwargs)
                snapshot.require_clear(pending)
                make_old_subscription_live()
                await recover_financial(
                    sources,
                    configuration,
                    factory=factory,
                    user_id=original_purchase.user_id,
                    purchase_id=original_purchase.id,
                )
                assert cases_for(factory, original_purchase)
                return snapshot

            monkeypatch.setattr(purchase_inventory, "collect_inventory", open_case_after_snapshot)

        attempt_count = prioritize_recovery(factory, operation.id)
        worker = BillingWorker(configuration, factory, sources.require_lbx())
        try:
            assert await worker.tick(WorkLane.URGENT)
        finally:
            await worker.aclose()

    assert job(factory, recovery.RECOVERY, operation.id).attempt_count == attempt_count + 1
    assert exact_lookups == replacement_posts == 1
    result = service.read_purchase(factory, replacement.user_id, replacement.id)
    assert result.held and next(op for op in result.operations if op.kind == Kind.SUBSCRIPTION).fence == operation.fence
    assert cases_for(factory, original_purchase)


async def test_subscription_worker_replays_after_deadline_stops_dispatched_post(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(current_offer, "utc_now", lambda: datetime(2026, 10, 27, 12, tzinfo=UTC))
    factory, configuration = postgres_session_factory, step1_settings()
    transport = setup_purchase(factory)
    posts: list[bytes] = []
    exact_searches = 0
    stopped = anyio.Event()

    async def respond(request: httpx.Request) -> httpx.Response:
        nonlocal exact_searches
        if request.url.path.endswith("/subscriptions"):
            if request.method == "POST":
                posts.append(request.content)
                if len(posts) == 1:
                    try:
                        await anyio.sleep_forever()
                    finally:
                        stopped.set()
            elif "outer_id" in json.loads(request.content):
                exact_searches += 1
        return transport.respond(request)

    async with source_resources(
        configuration,
        kernel_transport=httpx.MockTransport(transport.kernel),
        lbx_transport=httpx.MockTransport(respond),
    ) as sources:
        purchase = await accept(sources, factory)
        client = sources.require_lbx()
        create_subscription = client.create_subscription

        async def limit_first_post(command: NewSubscription, *, budget: PreflightBudget) -> int:
            if not posts:
                budget.limit_deadline(monotonic() + 0.25, max_cleanup_seconds=0.05)
            return await create_subscription(command, budget=budget)

        monkeypatch.setattr(client, "create_subscription", limit_first_post)
        with pytest.raises(PreflightDeadlineExceeded):
            await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
        assert stopped.is_set() and len(posts) == 1
        pending = service.read_purchase(factory, purchase.user_id, purchase.id)
        operation = next(op for op in pending.operations if op.kind == Kind.SUBSCRIPTION)
        saved_work = job(factory, recovery.RECOVERY, operation.id)
        evidence = SubscriptionReplayEvidence.from_work_payload(saved_work.payload_document)
        assert evidence is not None and evidence.send_fence == operation.fence
        assert evidence.interruption == SubscriptionSendInterruption.TIMEOUT
        assert saved_work.active_recovery_deadline_at > datetime.now(UTC)
        attempt_count = prioritize_recovery(factory, operation.id)
        worker = BillingWorker(configuration, factory, client)
        try:
            assert await worker.tick(WorkLane.URGENT)
        finally:
            await worker.aclose()

    assert job(factory, recovery.RECOVERY, operation.id).attempt_count == attempt_count + 1
    assert len(posts) == 2 and posts[0] == posts[1] and exact_searches == 1
    assert service.read_purchase(factory, purchase.user_id, purchase.id).state == PurchaseIntentState.LINKED


async def test_foreground_and_competing_workers_cannot_duplicate_subscription_dispatch(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(current_offer, "utc_now", lambda: datetime(2026, 10, 27, 12, tzinfo=UTC))
    factory, configuration = postgres_session_factory, step1_settings()
    transport = setup_purchase(factory)
    post_started, lose_response = anyio.Event(), anyio.Event()
    exact_search_started, finish_exact_search = anyio.Event(), anyio.Event()
    posts = 0
    unscoped_searches = 0
    exact_searches = 0

    async def respond(request: httpx.Request) -> httpx.Response:
        nonlocal posts, unscoped_searches, exact_searches
        if request.url.path.endswith("/subscriptions"):
            if request.method == "POST":
                posts += 1
                if posts == 1:
                    post_started.set()
                    await lose_response.wait()
                    raise httpx.ReadTimeout("synthetic lost response", request=request)
            elif posts and "outer_id" in json.loads(request.content):
                exact_searches += 1
                exact_search_started.set()
                await finish_exact_search.wait()
            elif posts:
                unscoped_searches += 1
        return transport.respond(request)

    async with source_resources(
        configuration,
        kernel_transport=httpx.MockTransport(transport.kernel),
        lbx_transport=httpx.MockTransport(respond),
    ) as sources:
        purchase = await accept(sources, factory)
        operation = next(op for op in purchase.operations if op.kind == Kind.SUBSCRIPTION)
        owner = BillingWorker(configuration, factory, sources.require_lbx())
        contender = BillingWorker(configuration, factory, sources.require_lbx())

        async def first_send() -> None:
            await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)

        async def recover() -> None:
            assert await owner.tick(WorkLane.URGENT)

        try:
            with anyio.fail_after(15):
                async with anyio.create_task_group() as group:
                    group.start_soon(first_send)
                    await post_started.wait()
                    attempts = prioritize_recovery(factory, operation.id)
                    assert await contender.tick(WorkLane.URGENT)
                    assert job(factory, recovery.RECOVERY, operation.id).attempt_count == attempts + 1
                    assert posts == 1 and unscoped_searches >= 1 and exact_searches == 0
                    lose_response.set()

                async with anyio.create_task_group() as group:
                    attempts = prioritize_recovery(factory, operation.id)
                    group.start_soon(recover)
                    await exact_search_started.wait()
                    await contender.tick(WorkLane.URGENT)
                    assert job(factory, recovery.RECOVERY, operation.id).attempt_count == attempts + 1
                    assert posts == 1 and exact_searches == 1
                    work_id = job(factory, recovery.RECOVERY, operation.id).work_item_id
                    with factory() as db:
                        work_row = db.get(BillingWorkItem, work_id)
                        work_row.enqueue_generation += 1
                        db.commit()
                    finish_exact_search.set()

                assert posts == 1 and exact_searches == 1
                attempts = prioritize_recovery(factory, operation.id)
                assert await contender.tick(WorkLane.URGENT)
                assert job(factory, recovery.RECOVERY, operation.id).attempt_count == attempts + 1
        finally:
            await contender.aclose()
            await owner.aclose()

    assert posts == 2 and exact_searches == 2
    assert len(transport.subscriptions) == 1
    assert service.read_purchase(factory, purchase.user_id, purchase.id).state == PurchaseIntentState.LINKED
