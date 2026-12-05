"""Stage 3 original-operation recovery with PostgreSQL and SIMULATED LBX."""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.composition.billing import bootstrap_account
from app.composition.purchase_late_objects import LateAgreementRead
from app.composition.purchases import advance_purchase, recover_financial
from app.composition import purchase_recovery
from app.composition.sources import SourceResources, source_resources
from app.domains.billing.contracts import BillingRefused, CustomerOpen
from app.domains.billing.purchase_resolution_state import latest_subscription_point
from app.domains.purchases import financial, service
from app.domains.purchases.contracts import Purchase
from app.infrastructure.preflight import PreflightBudget
from app.infrastructure.queries.billing_customers import recovery_work
from app.integrations.lbx.errors import LbxUnavailable
from app.integrations.lbx.financial import Agreement, Subscription
from app.models import (
    BillingStateObservation,
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalSubscription,
    ManualReviewCase,
)
from apps.api.tests.support.any709_step1 import step1_settings
from apps.api.tests.support.any709_step3 import PurchaseTransport
from apps.api.tests.test_billing_background_recovery_postgres import background_scenario as background_scenario
from apps.api.tests.test_any709_step3_postgres import TOKEN, accept, setup_purchase

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize("negative", ["ended", "closed_subscription", "closed_agreement"])
async def test_original_terminal_recovery_binds_history_without_another_financial_post(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    negative: str,
) -> None:
    factory, configuration = postgres_session_factory, step1_settings()
    transport = setup_purchase(factory)
    path = "/agreements" if negative == "closed_agreement" else "/subscriptions"
    transport.fail_create = path
    transport.hide.add(path)
    async with source_resources(
        configuration,
        kernel_transport=httpx.MockTransport(transport.kernel),
        lbx_transport=httpx.MockTransport(transport.respond),
    ) as sources:
        purchase = await accept(sources, factory)
        uncertain = await advance_purchase(
            sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id
        )
        operation = next(
            op
            for op in uncertain.operations
            if op.kind == ("agreement" if negative == "closed_agreement" else "subscription")
        )
        assert operation.state == "unknown"
        with factory() as db:
            row = db.get(ExternalCreateOperation, operation.id)
            history = (row.unknown_since, row.unknown_recovery_deadline_at, copy.deepcopy(row.recovery_hint_document))
        transport.hide.clear()
        if negative == "ended":
            transport.subscriptions[0].update(state=3, current_blocking=3)
        else:
            transport.agreements[0]["close_date"] = "2026-11-05"
        creates = (transport.creates("/agreements"), transport.creates("/subscriptions"))
        recovered = await recover_financial(
            sources, configuration, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
        )
        bound = next(op for op in recovered.operations if op.id == operation.id)
        assert bound.state == "bound" and bound.bound_id is not None
        assert (bound.id, bound.key) == (operation.id, operation.key) and bound.fence != operation.fence
        assert recovered.held and recovered.accepted == purchase.accepted
        if negative == "closed_agreement":
            assert bound.agreement_closed
            assert recovered.state == uncertain.state
            transport.agreements[0]["close_date"] = None
            await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
            assert not transport.subscriptions
        else:
            with factory() as db:
                sub = db.scalar(select(ExternalSubscription))
                assert (sub.lifecycle_status, sub.financial_access_status) == ("ended", "blocked")
                assert sub.projection_valid_until - sub.last_authoritative_read_at == timedelta(0)
                evidence = db.get(BillingStateObservation, sub.latest_observation_id)
                assert evidence.result_classification == "source_negative"
            with pytest.raises(BillingRefused, match="purchase_not_prepared"):
                await bootstrap_account(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
        assert (transport.creates("/agreements"), transport.creates("/subscriptions")) == creates
        with factory() as db:
            row = db.get(ExternalCreateOperation, operation.id)
            assert (row.unknown_since, row.unknown_recovery_deadline_at, row.recovery_hint_document) == history
            assert db.scalar(select(func.count()).select_from(ManualReviewCase)) == 0


async def test_original_agreement_history_uses_the_point_get_timestamp(
    background_scenario: tuple[PurchaseTransport, SourceResources, Purchase],
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport, sources, purchase = background_scenario
    factory, configuration = postgres_session_factory, step1_settings()
    transport.fail_create = "/agreements"
    await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
    observed_at: list[datetime | None] = []
    retain_late = purchase_recovery.retain_open_late_agreement

    async def observe_read(
        factory: sessionmaker[Session], customer: CustomerOpen, read: LateAgreementRead, **kwargs: Any
    ) -> None:
        observed_at.append(read.point_at)
        await retain_late(factory, customer, read, **kwargs)

    monkeypatch.setattr(purchase_recovery, "retain_open_late_agreement", observe_read)
    recovered = await recover_financial(
        sources, configuration, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
    )
    agreement = next(op for op in recovered.operations if op.kind == Kind.AGREEMENT)
    assert agreement.bound_id == "456" and agreement.point_history is not None
    assert observed_at == [agreement.point_history.latest.point_read_at]


async def test_first_subscription_binding_keeps_the_point_get_timestamp(
    background_scenario: tuple[PurchaseTransport, SourceResources, Purchase],
    postgres_session_factory: sessionmaker[Session],
) -> None:
    transport, sources, purchase = background_scenario
    factory, configuration = postgres_session_factory, step1_settings()
    transport.fail_create = "/subscriptions"
    uncertain = await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
    assert uncertain.operations[1].bound_id is None

    recovered = await recover_financial(
        sources, configuration, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
    )
    operation = recovered.operations[1]
    assert operation.bound_id is not None and operation.point_history is not None
    point = operation.point_history.latest
    with factory() as db:
        subscription = db.scalar(
            select(ExternalSubscription).where(ExternalSubscription.purchase_intent_id == purchase.id)
        )
        assert subscription is not None
        observation = db.get(BillingStateObservation, subscription.latest_observation_id)
        assert observation is not None and point.point_read_at < observation.observed_at
        assert latest_subscription_point(db, subscription) == point


@pytest.mark.parametrize("failure", ["tariff", "binding"])
async def test_original_point_survives_failure_after_get(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    transport, sources, purchase = background_scenario
    factory, configuration = postgres_session_factory, step1_settings()
    transport.fail_create = "/subscriptions"
    uncertain = await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
    operation = next(op for op in uncertain.operations if op.kind == "subscription")
    assert operation.state == "unknown"
    assert financial.record_receipt(factory, uncertain, replace(operation, may_send=True), 567)
    now = None
    sampling_point = False
    clock = purchase_recovery.read_source_time
    client = sources.require_lbx()
    read_subscription = client.get_subscription

    async def timed_subscription(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        nonlocal now, sampling_point
        point = await read_subscription(subscription_id=subscription_id, budget=budget)
        now = clock(factory)
        sampling_point = True
        return point

    def source_time(db_factory: sessionmaker[Session]) -> datetime:
        nonlocal sampling_point
        if sampling_point:
            sampling_point = False
            assert now is not None
            return now
        return clock(db_factory)

    async def unavailable_tariff(*args: object, **kwargs: object) -> None:
        raise LbxUnavailable()

    def unavailable_binding(*args: object, **kwargs: object) -> None:
        raise RuntimeError("simulated first-bind enrollment failure")

    monkeypatch.setattr(purchase_recovery, "read_source_time", source_time)
    monkeypatch.setattr(client, "get_subscription", timed_subscription)
    before = len(transport.requests)
    if failure == "tariff":
        monkeypatch.setattr(client, "get_tariff", unavailable_tariff)
        await recover_financial(
            sources, configuration, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
        )
    else:
        monkeypatch.setattr("app.domains.purchases.preparation.enroll_subscription", unavailable_binding)
        with pytest.raises(RuntimeError, match="enrollment failure"):
            await recover_financial(
                sources, configuration, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
            )

    recovered = service.read_purchase(factory, purchase.user_id, purchase.id)
    saved = next(op for op in recovered.operations if op.id == operation.id)
    assert saved.bound_id is None and saved.fence == operation.fence
    assert now is not None and saved.point_history.latest.point_read_at == now
    assert [request.url.path.rsplit("/", 1)[-1] for request in transport.requests[before:]].count("567") == 1
    assert all(request.method == "GET" for request in transport.requests[before:])
    with factory() as db:
        payload = recovery_work(db, operation.id).payload_document
        assert payload["candidate_id"] == "567"
        assert payload["last_failure"]["code"] == (
            "lbx_unavailable" if failure == "tariff" else operation.last_failure_code
        )
        assert payload["point_facts"]["latest"] == {
            "kind": "subscription",
            "provider_object_id": "567",
            "fact": "subscription_non_ended",
            "point_read_at": now.isoformat().replace("+00:00", "Z"),
        }


async def test_recovery_retains_conflicting_exact_ids_without_rebinding(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, sources, purchase = background_scenario
    factory, configuration = postgres_session_factory, step1_settings()
    client = sources.require_lbx()
    transport.fail_create = "/subscriptions"
    await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)

    async def unavailable_tariff(*args: object, **kwargs: object) -> None:
        raise LbxUnavailable()

    with monkeypatch.context() as scoped:
        scoped.setattr(client, "get_tariff", unavailable_tariff)
        await recover_financial(
            sources, configuration, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
        )
    transport.subscriptions[0]["subscription_id"] = 568
    recovered = await recover_financial(
        sources, configuration, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
    )
    operation = next(op for op in recovered.operations if op.kind == "subscription")
    assert operation.bound_id is None and operation.state == "manual_review" and recovered.held
    history = operation.point_history
    assert history.latest.provider_object_id == "567"
    assert history.conflict.provider_object_id == "568"
    assert history.latest.point_read_at < history.conflict.point_read_at
    assert transport.creates("/agreements") == transport.creates("/subscriptions") == 1


@pytest.mark.parametrize("kind", [Kind.AGREEMENT, Kind.SUBSCRIPTION])
async def test_first_bind_refuses_conflicting_receipt_committed_after_get(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session], kind: Kind
) -> None:
    transport, sources, purchase = background_scenario
    factory, configuration = postgres_session_factory, step1_settings()
    transport.fail_create = "/agreements" if kind == Kind.AGREEMENT else "/subscriptions"
    uncertain = await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
    expected = next(op for op in uncertain.operations if op.kind == kind)
    point_id = 456 if kind == Kind.AGREEMENT else 567
    assert expected.state == "unknown" and expected.candidate_id is None

    async def interleave(function: Any, *args: Any, **kwargs: Any) -> Any:
        if function is financial.bind_financial:
            current = service.read_purchase(factory, purchase.user_id, purchase.id)
            point = next(op for op in current.operations if op.id == expected.id).point_history.latest
            assert point.provider_object_id == str(point_id)
            assert financial.record_receipt(factory, uncertain, replace(expected, may_send=True), point_id + 1)
        return await run_in_threadpool(function, *args, **kwargs)

    before = len(transport.requests)
    with pytest.raises(BillingRefused, match="purchase_review_required"):
        await recover_financial(
            sources,
            configuration,
            factory=factory,
            user_id=purchase.user_id,
            purchase_id=purchase.id,
            delegate=interleave,
        )
    saved = service.read_purchase(factory, purchase.user_id, purchase.id)
    original = next(op for op in saved.operations if op.id == expected.id)
    assert saved.held and saved.state == "manual_review" and original.bound_id is None
    assert original.candidate_id == str(point_id + 1) and original.fence != expected.fence
    assert original.point_history.latest.provider_object_id == str(point_id)
    with factory() as db:
        case = db.scalar(select(ManualReviewCase).where(ManualReviewCase.scope_reference == str(expected.id)))
        assert case.reason_code == "financial_binding_conflict" and case.case_state == "open"

    continued = await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
    assert continued.held and continued.state == "manual_review"
    assert all(request.method == "GET" for request in transport.requests[before:])
    assert transport.creates("/subscriptions") == int(kind == Kind.SUBSCRIPTION)


async def test_first_subscription_preflight_retains_open_agreement_before_list_failure(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, sources, purchase = background_scenario
    factory, configuration = postgres_session_factory, step1_settings()
    transport.fail_create = "/agreements"
    await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
    recovered = await recover_financial(
        sources, configuration, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
    )
    agreement = next(op for op in recovered.operations if op.kind == Kind.AGREEMENT)
    first = agreement.point_history.latest
    assert agreement.bound_id == "456"
    assert next(op for op in recovered.operations if op.kind == Kind.SUBSCRIPTION).state == "pending"
    client = sources.require_lbx()
    get_agreement, discover = client.get_agreement, client.discover_subscriptions
    point_read_at = None

    async def match_agreement(*, agreement_id: int, budget: PreflightBudget) -> Agreement:
        nonlocal point_read_at
        point = await get_agreement(agreement_id=agreement_id, budget=budget)
        assert point.agreement_id == 456 and point.close_date is None
        point_read_at = purchase_recovery.read_source_time(factory)
        return point

    async def fail_after_agreement(**kwargs: Any) -> tuple[Subscription, ...]:
        if point_read_at is not None:
            raise LbxUnavailable()
        return await discover(**kwargs)

    monkeypatch.setattr(client, "get_agreement", match_agreement)
    monkeypatch.setattr(client, "discover_subscriptions", fail_after_agreement)
    before = len(transport.requests)
    with pytest.raises(LbxUnavailable):
        await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)

    saved = service.read_purchase(factory, purchase.user_id, purchase.id)
    retained = next(op for op in saved.operations if op.id == agreement.id).point_history.latest
    assert retained.provider_object_id == "456"
    assert point_read_at is not None and first.point_read_at < point_read_at <= retained.point_read_at
    assert next(op for op in saved.operations if op.kind == Kind.SUBSCRIPTION).state == "pending"
    requests = transport.requests[before:]
    assert sum(request.url.path.endswith("/agreements/456") for request in requests) == 1
    assert all(request.method == "GET" for request in requests)


@pytest.mark.parametrize("failure", ["not_found", "timeout"])
async def test_unknown_point_failure_leaves_the_original_held_without_a_second_post(
    migrated_database: Engine, postgres_session_factory: sessionmaker[Session], failure: str
) -> None:
    factory, configuration = postgres_session_factory, step1_settings()
    transport = setup_purchase(factory)
    transport.fail_create = "/subscriptions"

    def respond(request: httpx.Request) -> httpx.Response:
        response = transport.respond(request)
        if request.method == "GET" and request.url.path.endswith("/subscriptions/567"):
            if failure == "timeout":
                raise httpx.ReadTimeout("simulated point read timeout")
            return transport.response(None, status=404)
        return response

    async with source_resources(
        configuration,
        kernel_transport=httpx.MockTransport(transport.kernel),
        lbx_transport=httpx.MockTransport(respond),
    ) as sources:
        purchase = await accept(sources, factory)
        uncertain = await advance_purchase(
            sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id
        )
        original = next(op for op in uncertain.operations if op.kind == "subscription")
        start = len(transport.requests)
        recovered = await recover_financial(
            sources, configuration, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
        )
        continued = await advance_purchase(
            sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id
        )

    for result in (recovered, continued):
        assert result.held and result.accepted == purchase.accepted
        current = next(op for op in result.operations if op.kind == "subscription")
        assert (current.id, current.fence) == (original.id, original.fence)
        assert current.state == "unknown" and current.bound_id is None and current.point_history is None
    subsequent = transport.requests[start:]
    assert any(request.url.path.endswith("/subscriptions/567") for request in subsequent)
    assert all(request.method == "GET" for request in subsequent)
    assert transport.creates("/agreements") == transport.creates("/subscriptions") == 1


@pytest.mark.parametrize("terminal", [False, True])
async def test_operator_collects_original_point_evidence_once_and_keeps_zero_positive_trust(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session], terminal: bool
) -> None:
    from collections import Counter
    from app.composition.billing_operator import resolve_review
    from app.domains.billing.operator_diagnostics import inspect_evidence
    from app.domains.purchases import financial
    from apps.api.tests.factories.billing_operator import resolution_request
    from apps.api.tests.test_billing_background_recovery_postgres import synthetic_prepare

    transport, sources, purchase = background_scenario
    factory = postgres_session_factory
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=True)
    operation = next(op for op in purchase.operations if op.kind == "subscription")
    financial.financial_pending(factory, purchase, operation, conflict=True)
    if terminal:
        transport.subscriptions[0].update(state=3, current_blocking=1)
    else:
        transport.subscriptions[0].update(
            state=-2, current_blocking=0, last_tariffication_period_start=None, last_tariffication_period_end=None
        )
    request = resolution_request(
        purchase, inspect_evidence(factory, step1_settings(), purchase.user_id, purchase.id), bind=True
    )
    before = len(transport.requests)
    await resolve_review(sources, step1_settings(), factory=factory, request=request, principal="os-euid:1000")
    counts = Counter(req.url.path for req in transport.requests[before:])
    for path in ("/users/345", "/agreements/456", "/subscriptions/567", "/tariffs/701"):
        assert counts["/api/rest/v1" + path] == 1
    assert all(req.method == "GET" for req in transport.requests[before:])
    with factory() as db:
        sub = db.scalar(select(ExternalSubscription))
        assert (sub.lifecycle_status, sub.financial_access_status) == ("ended" if terminal else "inactive", "blocked")
        assert sub.projection_valid_until == sub.last_authoritative_read_at
        case = db.get(ManualReviewCase, request.case_id)
        assert case.case_state == "resolved" and case.resolved_by_principal == "os-euid:1000"
        assert case.resolution_document["proof"]["subscription"]["lifecycle"] == sub.lifecycle_status
        assert case.resolution_document["observation_id"] == str(sub.latest_observation_id)


async def test_concurrent_first_bind_discards_candidate_and_uses_claimed_known_subscription_path(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session]
) -> None:
    from app.composition.reconciliation import reconcile_subscription
    from app.domains.purchases import financial
    from apps.api.tests.test_billing_background_recovery_postgres import synthetic_prepare

    transport, sources, purchase = background_scenario
    factory = postgres_session_factory
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=True)
    raced = False

    async def interleaved(function: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal raced
        if function is financial.bind_financial and not raced:
            raced = True
            assert await run_in_threadpool(function, *args, **kwargs)
            transport.subscriptions[0].update(state=3, current_blocking=3)
            with factory() as db:
                identity = db.scalar(select(ExternalSubscription.subscription_id))
            await reconcile_subscription(
                sources.require_lbx(), sources.billing, step1_settings(), factory=factory, subscription_id=identity
            )
        return await run_in_threadpool(function, *args, **kwargs)

    before = len(transport.requests)
    result = await recover_financial(
        sources,
        step1_settings(),
        factory=factory,
        user_id=purchase.user_id,
        purchase_id=purchase.id,
        delegate=interleaved,
    )
    assert raced and result.state == "linked" and result.held and result.accepted == purchase.accepted
    assert all(req.method == "GET" for req in transport.requests[before:])
    with factory() as db:
        sub = db.scalar(select(ExternalSubscription))
        assert (sub.lifecycle_status, sub.financial_access_status) == ("ended", "blocked")
        assert sub.reconciliation_fencing_token == 2
        assert (
            db.get(BillingStateObservation, sub.latest_observation_id).evidence_schema_version
            == "subscription-reconciliation:v2"
        )
        assert (
            db.scalar(
                select(func.count())
                .select_from(BillingStateObservation)
                .where(BillingStateObservation.evidence_schema_version == "prepared-subscription:v1")
            )
            == 1
        )
        assert db.scalar(select(func.count()).select_from(ManualReviewCase)) == 0


async def test_automatic_recovery_requires_the_saved_original_command(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.purchases import financial
    from apps.api.tests.test_billing_background_recovery_postgres import synthetic_prepare

    transport, sources, purchase = background_scenario
    factory = postgres_session_factory
    claim = financial.claim_financial

    def legacy_command(*args: Any, **kwargs: Any) -> Any:
        values = list(args)
        if values[2].kind == "subscription":
            values[3] = {"agreement_id": 456}
        return claim(*values, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(financial, "claim_financial", legacy_command)
        purchase = synthetic_prepare(factory, transport, purchase, uncertain=True)
    operation = next(op for op in purchase.operations if op.kind == "subscription")
    before = len(transport.requests)
    with pytest.raises(BillingRefused, match="purchase_history_unproven"):
        await recover_financial(
            sources, step1_settings(), factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
        )
    assert len(transport.requests) == before
    with factory() as db:
        assert db.get(ExternalCreateOperation, operation.id).bound_external_object_id is None
        assert db.scalar(select(func.count()).select_from(ExternalSubscription)) == 0


async def test_negative_first_bind_and_observation_roll_back_together(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.tests.test_billing_background_recovery_postgres import synthetic_prepare

    transport, sources, purchase = background_scenario
    factory = postgres_session_factory
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=True)
    operation = next(op for op in purchase.operations if op.kind == "subscription")
    transport.subscriptions[0].update(state=3, current_blocking=0)

    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("simulated first-bind enrollment failure")

    with monkeypatch.context() as scoped:
        scoped.setattr("app.domains.purchases.preparation.enroll_subscription", fail)
        with pytest.raises(RuntimeError, match="enrollment failure"):
            await recover_financial(
                sources, step1_settings(), factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
            )
    with factory() as db:
        saved = db.get(ExternalCreateOperation, operation.id)
        assert saved.bound_external_object_id is None and saved.send_fence == operation.fence
        assert db.scalar(select(func.count()).select_from(ExternalSubscription)) == 0
        assert db.scalar(select(func.count()).select_from(BillingStateObservation)) == 0
    recovered = await recover_financial(
        sources, step1_settings(), factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
    )
    assert next(op for op in recovered.operations if op.id == operation.id).state == "bound"
    assert not any(req.method == "POST" for req in transport.requests)


async def test_reviewed_bound_financial_operation_is_completed_recovery_without_source_reads(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session]
) -> None:
    from app.domains.purchases import financial, service
    from app.domains.billing import background_recovery, work
    from app.domains.billing.work_contracts import WorkLane
    from apps.api.tests.test_billing_background_recovery_postgres import synthetic_prepare

    transport, sources, purchase = background_scenario
    factory = postgres_session_factory
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=False)
    operation = next(op for op in purchase.operations if op.kind == "subscription")
    financial.financial_pending(factory, purchase, operation, conflict=True)
    current = service.read_purchase(factory, purchase.user_id, purchase.id)
    before = len(transport.requests)
    result = await recover_financial(
        sources, step1_settings(), factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
    )
    assert result == current and len(transport.requests) == before
    from app.models import BillingWorkItem

    with factory() as db:
        leftover = db.scalar(select(BillingWorkItem).where(BillingWorkItem.coalescing_key == str(operation.id)))
        leftover.work_state = "pending"
        leftover.priority = 1
        leftover.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        reconciliation = db.scalar(select(BillingWorkItem).where(BillingWorkItem.work_kind == work.RECONCILIATION))
        reconciliation.next_attempt_at = datetime.now(UTC) + timedelta(hours=1)
        db.commit()
    claim = work.claim_work(factory, step1_settings(), WorkLane.URGENT)
    assert claim is not None and claim.reference == str(operation.id)
    background_recovery.finish_recovery(factory, claim)
    background_recovery.repair_batch(factory, step1_settings())
    with factory() as db:
        assert db.get(BillingWorkItem, claim.id).work_state == "completed"
        assert db.scalar(select(func.count()).select_from(BillingStateObservation)) == 1
        assert db.scalar(select(func.count()).select_from(ManualReviewCase)) == 1
