"""Audited local resolution, transactional fences and ordinary replacement admission."""

import json
import copy
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest
from alembic import command
from fastapi import FastAPI
from sqlalchemy import select, text, update
from sqlalchemy.engine import Engine, URL
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.cli import billing_purchases
from app.composition import billing_background as billing_background_jobs
from app.composition import purchase_resolution, purchases
from app.composition.backend_consumers import initialize_backend_consumers
from app.composition.mapping_operator import resolve_operator_principal
from app.composition.purchase_inventory import collect_inventory
from app.composition.purchase_observation import prepared_subscription_observation
from app.composition.purchase_recovery import recover_financial
from app.composition.purchases import advance_purchase
from app.composition.reconciliation import reconcile_subscription
from app.composition.sources import source_resources
from app.domains.billing import background_recovery, work
from app.domains.billing import router as billing_routes
from app.domains.billing.contracts import BillingRefused
from app.domains.billing.financial_point import FinancialPoint, FinancialPointFact
from app.domains.billing.operator_diagnostics import inspect_evidence
from app.domains.billing.purchase_resolution_contracts import (
    PurchaseResolutionRequest,
    PurchaseResolutionResult,
    TerminalAgreement,
    TerminalSubscription,
)
from app.domains.billing.reconciliation import claim_reconciliation, read_source_time
from app.domains.billing.reconciliation_evidence import retain_canonical_point
from app.domains.billing.work_contracts import WorkLane
from app.domains.purchases import financial, service
from app.domains.purchases import router as purchase_routes
from app.domains.purchases.contracts import PreparationIncident, Purchase, PurchaseInventoryIncomplete, PurchaseRefused
from app.infrastructure.preflight import PreflightBudget, PreflightDeadlineExceeded
from app.infrastructure.queries import billing_background, billing_work
from app.http.dependencies import get_session_factory
from app.integrations.lbx.dto import LbxRead, LbxTariff
from app.integrations.lbx.errors import LbxCreateNotSent, LbxUnavailable
from app.integrations.lbx.financial import Agreement, NewAgreement, NewSubscription, Subscription
from app.jobs.billing import BillingWorker
from app.models import (
    AccessInvalidationOutbox,
    BillingProductAccessScope,
    BillingStateObservation,
    BillingWorkItem,
    BillingWorkKind as Work,
    BillingWorkState,
    ExternalBillingCustomer,
    ExternalCreateOperation,
    ExternalCreateOperationKind as Kind,
    ExternalCreateOperationState as State,
    ExternalSubscription,
    ManualReviewCase,
    PurchaseIntent,
    PurchaseIntentState as Intent,
    PurchasedAllowance,
)
from apps.api.tests.support.any709_step1 import step1_settings
from apps.api.tests.factories.original_operation import financial_claim_clock, original_proof
from apps.api.tests.factories.reconciliation import subscription_factory
from apps.api.tests.support.any709_step3 import PurchaseTransport
from apps.api.tests.support.backend_consumers import backend_consumer
from apps.api.tests.support.postgres import alembic_test_config
from apps.api.tests.support.settings import api_test_environment
from apps.api.tests.test_any709_review_fixes_postgres import add_second_period
from apps.api.tests.test_any709_step3_postgres import TOKEN, accept, setup_purchase
from apps.api.tests.test_billing_background_recovery_postgres import (
    anyio_backend as anyio_backend,
    background_scenario as background_scenario,
    job,
    original,
    synthetic_prepare,
)
from apps.api.tests.test_billing_worker_postgres import historical_link
from apps.api.tests.test_paid_access_rebase_postgres import effective, run_inventory
from apps.api.tests.test_paid_access_reconciliation_postgres import Scenario
from scripts import repo

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]
PRINCIPAL = "os-euid:1000"


def request_for(
    factory: sessionmaker[Session],
    purchase: Purchase,
    transport: PurchaseTransport,
    *,
    agreement: bool,
    sub: bool,
) -> PurchaseResolutionRequest:
    inspect = inspect_evidence(factory, step1_settings(), purchase.user_id, purchase.id)["terminal_resolution"]
    now = datetime.now(UTC)
    timestamps = {
        "point_read_at": (now - timedelta(microseconds=10)).isoformat(),
        "provider_customer_id": "345",
    }
    agreement_op, sub_op = purchase.operations
    evidence = {
        "schema_version": "any821-purchase-evidence:v1",
        "scope": inspect["scope"],
        "drained_at": (now - timedelta(microseconds=100)).isoformat(),
        "agreement": {"operation_id": str(agreement_op.id), "kind": "agreement", "outcome": "not_sent"},
        "subscription": {"operation_id": str(sub_op.id), "kind": "subscription", "outcome": "not_sent"},
    }
    if agreement:
        point = transport.agreements[0]
        identity = str(point["agreement_id"])
        evidence["agreement"].update(
            **timestamps,
            outcome="external_terminal",
            provider_object_id=identity,
            seller_id=21,
            agreement_number=agreement_op.key,
            is_offer=False,
            create_date=point["create_date"],
            close_date=now.date().isoformat(),
            confirmation={
                "confirmed_at": now.isoformat(),
                "meaning": "closed_irreversibly",
                "reference": "synthetic-agreement",
            },
            discovered_ids=[identity],
        )
    if sub:
        point = transport.subscriptions[0]
        identity = str(point["subscription_id"])
        evidence["subscription"].update(
            **timestamps,
            outcome="external_terminal",
            provider_object_id=identity,
            agreement_id=str(point["agreement_id"]),
            lifecycle="ended",
            tariff_id=point["tariff_id"],
            period_id=point["period_id"],
            period_type=point["period_type"],
            period_length=point["period_length"],
            is_demo=False,
            is_offer_agrm=False,
            currency_symbol="RUB",
            total_price="100",
            service={
                "tariff_service_id": 1001,
                "multiplicator": "1",
                "price": "100",
                "periodic_service": 1,
                "bulk_service": False,
            },
            confirmation={
                "confirmed_at": now.isoformat(),
                "meaning": "cannot_reactivate_or_bill",
                "reference": "synthetic-subscription",
            },
            discovered_ids=[identity],
        )
    return PurchaseResolutionRequest(
        user_id=purchase.user_id,
        purchase_id=purchase.id,
        expected_digest=inspect["expected_digest"],
        reason="Test drained financial interruption",
        reference="ANY-821-local-fixture",
        evidence=evidence,
    )


def never_sent_after_attempt(factory: sessionmaker[Session], purchase: Purchase) -> Purchase:
    agreement = purchase.operations[0]
    request = NewAgreement(
        user_id=345, organization_id=21, agreement_number=agreement.key, create_date=date(2026, 10, 27)
    )
    claimed = financial.claim_financial(
        factory,
        purchase,
        agreement,
        request.request_document(),
        configuration=step1_settings(),
        token=TOKEN,
    )
    financial.proven_not_sent(factory, purchase, claimed)
    return service.read_purchase(factory, purchase.user_id, purchase.id)


def add_waiting_subscription(transport: PurchaseTransport, agreement_id: str) -> None:
    point = subscription_factory().model_dump(mode="json")
    point.update(agreement_id=int(agreement_id), state=-2, total_price=100)
    point["services"][0].update(multiplicator=1, price=100)
    transport.subscriptions.append(point)


@pytest.mark.parametrize("terms_changed", [False, True], ids=["same-terms", "changed-terms"])
async def test_resolution_keeps_hold_after_open_agreement_is_found_on_no_send_retry(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session], terms_changed: bool
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    purchase = never_sent_after_attempt(factory, purchase)
    agreement, subscription = purchase.operations
    assert (agreement.state, subscription.state) == (State.PROVEN_NOT_SENT, State.PENDING)
    assert agreement.agreement_create_date is not None
    command = NewAgreement(
        user_id=345, organization_id=21, agreement_number=agreement.key, create_date=agreement.agreement_create_date
    )
    transport.agreements.append({**command.request_document(), "agreement_id": 456})
    transport.requests.clear()

    with pytest.raises(PurchaseInventoryIncomplete):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)

    saved = service.read_purchase(factory, purchase.user_id, purchase.id)
    assert saved.held and saved.operations[0].bound_id is None
    point_history = saved.operations[0].point_history
    assert point_history is not None
    assert (point_history.latest.provider_object_id, point_history.latest.fact) == (
        "456",
        FinancialPointFact.AGREEMENT_OPEN,
    )
    if terms_changed:
        transport.change_price()
        saved = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
        assert saved.held and saved.state == Intent.MANUAL_REVIEW
        assert saved.reason == "purchase_terms_changed_after_preparation"
        assert saved.operations[0].point_history == point_history

    assert transport.creates("/agreements") == transport.creates("/subscriptions") == 0
    request = request_for(factory, saved, transport, agreement=False, sub=False)
    with pytest.raises(PurchaseRefused, match="purchase_resolution_not_sent_unproven"):
        purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
    assert service.read_purchase(factory, purchase.user_id, purchase.id).held
    if terms_changed:
        transport.agreements[0]["close_date"] = read_source_time(factory).date().isoformat()
        terminal = request_for(factory, saved, transport, agreement=True, sub=False)
        result = purchase_resolution.resolve_purchase(factory, config, terminal, PRINCIPAL)
        assert result.state == Intent.RESOLVED_EXTERNAL_TERMINAL
        assert not service.read_purchase(factory, purchase.user_id, purchase.id).held


async def test_conflicting_receipt_after_get_preserves_point_and_blocks_binding_and_resolution(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=True)
    operation = purchase.operations[1]
    assert operation.state == State.POSSIBLE_SEND and operation.candidate_id is None
    (point_a,) = transport.subscriptions
    receipt_id = point_a["subscription_id"] + 1
    point_b = {**point_a, "subscription_id": receipt_id}
    client = sources.require_lbx()
    get_subscription = client.get_subscription

    async def read_then_save_receipt(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        point = await get_subscription(subscription_id=subscription_id, budget=budget)
        assert point.subscription_id == point_a["subscription_id"]
        transport.subscriptions.append(point_b)
        assert financial.record_receipt(factory, purchase, replace(operation, may_send=True), receipt_id)
        return point

    with monkeypatch.context() as patch:
        patch.setattr(client, "get_subscription", read_then_save_receipt)
        with pytest.raises(PurchaseRefused, match="purchase_pending"):
            await recover_financial(sources, config, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id)

    saved = service.read_purchase(factory, purchase.user_id, purchase.id)
    operation = saved.operations[1]
    assert saved.held and operation.bound_id is None and operation.candidate_id == str(receipt_id)
    assert operation.point_history is not None
    assert operation.point_history.latest.provider_object_id == str(point_a["subscription_id"])
    assert operation.point_history.latest.fact == FinancialPointFact.SUBSCRIPTION_NON_ENDED

    # A later lookup sees only B. The retained point for A must still block it.
    transport.subscriptions.remove(point_a)
    with pytest.raises(PurchaseRefused, match="purchase_review_required"):
        financial.bind_financial(
            factory,
            saved,
            operation,
            receipt_id,
            proof=original_proof(factory, saved, operation, transport),
            observation=prepared_subscription_observation(Subscription.model_validate(point_b), saved),
        )

    request = request_for(factory, saved, transport, agreement=True, sub=True).model_dump(mode="json")
    request["evidence"]["subscription"].pop("discovered_ids")
    with pytest.raises(PurchaseRefused, match="purchase_resolution_identity_conflict"):
        purchase_resolution.resolve_purchase(
            factory, config, PurchaseResolutionRequest.model_validate(request), PRINCIPAL
        )
    assert service.read_purchase(factory, purchase.user_id, purchase.id) == saved


async def test_concurrent_binding_preserves_different_live_point_and_blocks_resolution(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=True)
    operation = purchase.operations[1]
    (live_point,) = transport.subscriptions
    live_id = live_point["subscription_id"]
    receipt_id = live_id + 1
    receipt_point = {**live_point, "subscription_id": receipt_id}
    client = sources.require_lbx()
    get_subscription = client.get_subscription

    async def recover_receipt_after_read(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        point = await get_subscription(subscription_id=subscription_id, budget=budget)
        if subscription_id == live_id:
            transport.subscriptions.append(receipt_point)
            transport.hide.add("/subscriptions")
            assert financial.record_receipt(factory, purchase, replace(operation, may_send=True), receipt_id)
            winner = await recover_financial(
                sources, config, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
            )
            assert winner.operations[1].bound_id == str(receipt_id)
        return point

    monkeypatch.setattr(client, "get_subscription", recover_receipt_after_read)
    transport.requests.clear()
    saved = await recover_financial(sources, config, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id)
    assert saved.held and saved.operations[1].bound_id == str(receipt_id)
    assert saved.operations[1].candidate_id == str(receipt_id)
    assert all(request.method == "GET" for request in transport.requests)

    terminal_transport = copy.copy(transport)
    terminal_transport.subscriptions = [receipt_point]
    request = request_for(factory, saved, terminal_transport, agreement=True, sub=True)
    with pytest.raises(PurchaseRefused, match="purchase_resolution_identity_conflict"):
        purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)

    history = saved.operations[1].point_history
    assert history is not None and history.conflict is not None
    assert {history.latest.provider_object_id, history.conflict.provider_object_id} == {str(live_id), str(receipt_id)}
    assert service.read_purchase(factory, purchase.user_id, purchase.id).held


async def test_concurrent_same_id_binding_preserves_live_point_after_tariff_failure(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=True)
    operation = purchase.operations[1]
    assert operation.state == State.POSSIBLE_SEND
    (row,) = transport.subscriptions
    provider_id = str(row["subscription_id"])
    client = sources.require_lbx()
    get_subscription, get_tariff = client.get_subscription, client.get_tariff
    recovering = False
    live_read_at = None
    tariff_failed = False

    async def read_after_concurrent_binding(*, subscription_id: int, budget: PreflightBudget) -> Subscription:
        nonlocal recovering, live_read_at
        if recovering:
            return await get_subscription(subscription_id=subscription_id, budget=budget)
        recovering = True
        row.update(state=3, current_blocking=0)
        winner = await recover_financial(
            sources, config, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
        )
        assert winner.operations[1].bound_id == provider_id
        assert winner.operations[1].fence != operation.fence
        history = winner.operations[1].point_history
        assert history is not None and history.conflict is None
        assert (history.latest.provider_object_id, history.latest.fact) == (
            provider_id,
            FinancialPointFact.SUBSCRIPTION_ENDED,
        )
        row.update(state=2, current_blocking=0)
        point = await get_subscription(subscription_id=subscription_id, budget=budget)
        live_read_at = read_source_time(factory)
        return point

    async def tariff_after_live_point(*, tariff_id: int, budget: PreflightBudget) -> LbxRead[LbxTariff]:
        nonlocal tariff_failed
        if live_read_at is not None:
            tariff_failed = True
            raise LbxUnavailable()
        return await get_tariff(tariff_id=tariff_id, budget=budget)

    monkeypatch.setattr(client, "get_subscription", read_after_concurrent_binding)
    monkeypatch.setattr(client, "get_tariff", tariff_after_live_point)
    transport.requests.clear()
    saved = await recover_financial(sources, config, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id)

    assert tariff_failed and live_read_at is not None
    assert all(request.method == "GET" for request in transport.requests)
    bound = saved.operations[1]
    assert saved.held and bound.bound_id == provider_id
    assert bound.point_history is not None and bound.point_history.conflict is None
    point = bound.point_history.latest
    assert (point.provider_object_id, point.fact) == (provider_id, FinancialPointFact.SUBSCRIPTION_NON_ENDED)
    assert point.point_read_at >= live_read_at


@pytest.mark.parametrize(
    "scenario",
    [
        "agreement",
        "customer",
        "different_agreement_body_id",
        "scheduled_termination",
        "other_ended_subscription",
        "tariff_changes_after_list",
        "none",
    ],
)
async def test_resolution_checks_subscription_point_after_proven_not_sent(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
) -> None:
    factory, config = postgres_session_factory, step1_settings()
    transport = setup_purchase(factory)
    billing_date = datetime.now(ZoneInfo("Europe/Moscow")).date()
    monkeypatch.setattr(purchases, "current_billing_date", lambda: billing_date - timedelta(days=7))
    attempts = 0
    listed_tariff = None
    returned_agreement_ids = []

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal attempts, listed_tariff
        if request.url.path.endswith("/subscriptions"):
            if request.method == "POST":
                attempts += 1
                raise httpx.ConnectError("synthetic pre-send failure", request=request)
            if "agreement_id" not in json.loads(request.content):
                if scenario == "agreement":
                    return transport.response([])
                if scenario == "tariff_changes_after_list" and transport.subscriptions and listed_tariff is None:
                    response = transport.respond(request)
                    listed_tariff = response.json()["response"][0]["tariff_id"]
                    # A scheduled version becomes effective between the list and the point GET.
                    point = transport.subscriptions[0]
                    point.update(tariff_id=701)
                    point["services"][0]["tariff_service_id"] = 1001
                    return response
        response = transport.respond(request)
        if (
            scenario == "different_agreement_body_id"
            and transport.subscriptions
            and request.method == "GET"
            and request.url.path.endswith("/agreements/456")
        ):
            point = response.json()["response"]
            returned_agreement_ids.append(9123)
            return transport.response({**point, "agreement_id": 9123})
        return response

    async with source_resources(
        config, kernel_transport=httpx.MockTransport(transport.kernel), lbx_transport=httpx.MockTransport(respond)
    ) as sources:
        purchase = await accept(sources, factory)
        unsent = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
        agreement, subscription = unsent.operations
        assert agreement.state == State.BOUND and subscription.state == State.PROVEN_NOT_SENT
        assert attempts == 1 and not transport.subscriptions

        if scenario != "none":
            # A manager creates a subscription on the existing agreement outside Portal.
            add_waiting_subscription(transport, agreement.bound_id)
            if scenario == "tariff_changes_after_list":
                point = transport.subscriptions[0]
                point.update(tariff_id=702)
                point["services"][0]["tariff_service_id"] = 1002
            if scenario == "scheduled_termination":
                transport.agreements[0]["close_date"] = (billing_date + timedelta(days=1)).isoformat()
                held = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
                assert held.held
            else:
                if scenario == "other_ended_subscription":
                    transport.subscriptions.append(
                        {**transport.subscriptions[0], "subscription_id": 568, "tariff_id": 702, "state": 3}
                    )
                expected_error = (
                    "purchase_inventory_incomplete"
                    if scenario in {"agreement", "tariff_changes_after_list"}
                    else "purchase_existing_subscription_review"
                )
                with pytest.raises(PurchaseRefused, match=expected_error):
                    await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
            assert attempts == 1
            assert any(req.url.path.endswith("/subscriptions/567") for req in transport.requests)
            if scenario == "tariff_changes_after_list":
                assert listed_tariff == 702 and transport.subscriptions[0]["tariff_id"] == 701
            if scenario == "other_ended_subscription":
                assert any(req.url.path.endswith("/subscriptions/568") for req in transport.requests)
            if scenario == "different_agreement_body_id":
                assert returned_agreement_ids == [9123]

    # Collect fresh terminal evidence for the agreement after the Portal readers have drained.
    transport.agreements[0]["close_date"] = billing_date.isoformat()
    if transport.subscriptions and scenario != "different_agreement_body_id":
        transport.subscriptions[0]["state"] = 3
    request = request_for(factory, purchase, transport, agreement=True, sub=False)
    if scenario == "none":
        result = purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
        assert result.state == Intent.RESOLVED_EXTERNAL_TERMINAL
        assert not service.read_purchase(factory, purchase.user_id, purchase.id).held
    else:
        before = service.read_purchase(factory, purchase.user_id, purchase.id)
        with pytest.raises(PurchaseRefused, match="purchase_resolution_not_sent_unproven"):
            purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
        if scenario == "different_agreement_body_id":
            agreement_history = before.operations[0].point_history
            assert agreement_history is not None and agreement_history.latest.provider_object_id == "456"
        retained = before.operations[1].point_history
        assert retained is not None
        assert retained.latest.provider_object_id == "567"
        assert retained.latest.fact == FinancialPointFact.SUBSCRIPTION_NON_ENDED
        assert retained.latest.point_read_at < request.evidence.drained_at
        assert retained.conflict is None
        assert before.held and service.read_purchase(factory, purchase.user_id, purchase.id) == before


@pytest.mark.parametrize("discovery", ["customer", "agreement", "different_terms"])
async def test_pending_subscription_point_survives_listing_omission(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    discovery: str,
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    client = sources.require_lbx()
    discover = client.discover_subscriptions

    async def scoped_discovery(
        *, user_id: int, budget: PreflightBudget, agreement_id: int | None = None
    ) -> tuple[Subscription, ...]:
        if agreement_id is not None and not transport.subscriptions:
            raise LbxUnavailable()
        if agreement_id is None and discovery == "agreement":
            return ()
        return await discover(user_id=user_id, budget=budget, agreement_id=agreement_id)

    async def advance() -> Purchase:
        return await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)

    with monkeypatch.context() as patch:
        patch.setattr(client, "discover_subscriptions", scoped_discovery)
        with pytest.raises(LbxUnavailable):
            await advance()
        pending = service.read_purchase(factory, purchase.user_id, purchase.id)
        agreement, subscription = pending.operations
        assert agreement.state == State.BOUND and subscription.state == State.PENDING
        assert job(factory, Work.EXTERNAL_CREATE_RECOVERY, subscription.id).payload_document["last_failure"] == {
            "code": PreparationIncident.INVENTORY_INCOMPLETE
        }
        add_waiting_subscription(transport, agreement.bound_id)
        if discovery == "different_terms":
            transport.subscriptions[0]["total_price"] = 101
        refusal = (
            "purchase_inventory_incomplete" if discovery == "agreement" else "purchase_existing_subscription_review"
        )
        with pytest.raises(PurchaseRefused, match=refusal):
            await advance()
    assert any(req.url.path.endswith("/subscriptions/567") for req in transport.requests)
    if discovery == "different_terms":
        saved = service.read_purchase(factory, purchase.user_id, purchase.id)
        assert saved.held and saved.operations[1].point_history is None
        assert transport.creates("/subscriptions") == 0
        return
    transport.hide.add("/subscriptions")
    with pytest.raises(PurchaseRefused, match="purchase_history_unproven"):
        await advance()
    saved = service.read_purchase(factory, purchase.user_id, purchase.id)
    sub = saved.operations[1]
    assert saved.held and sub.state == State.PENDING and sub.bound_id is sub.candidate_id is sub.deadline is None
    assert sub.point_history.latest.provider_object_id == "567"
    assert transport.creates("/subscriptions") == 0
    transport.agreements[0]["close_date"] = datetime.now(UTC).date().isoformat()
    request = request_for(factory, saved, transport, agreement=True, sub=False)
    with pytest.raises(PurchaseRefused, match="purchase_resolution_not_sent_unproven"):
        purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
    assert service.read_purchase(factory, saved.user_id, saved.id).held


@pytest.mark.parametrize("waiting_subscription", [False, True])
async def test_changed_terms_review_resolution_after_agreement_recovery(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    waiting_subscription: bool,
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    transport.fail_create = "/agreements"
    transport.hide.add("/agreements")
    await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
    transport.change_price()
    transport.hide.clear()
    review = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
    assert review.held and review.state == Intent.MANUAL_REVIEW
    assert review.reason == "purchase_terms_changed_after_preparation"
    assert tuple(op.state for op in review.operations) == (State.BOUND, State.MANUAL_REVIEW)
    assert transport.creates("/subscriptions") == 0
    if waiting_subscription:
        add_waiting_subscription(transport, review.operations[0].bound_id)
        async with sources.billing.operation(bound_scope=False) as budget:
            inventory = await collect_inventory(
                sources.require_lbx(),
                sources.billing,
                config,
                factory=factory,
                customer=service.customer_for_purchase(factory, config, review),
                budget=budget,
            )
        assert not inventory.complete and review.id not in inventory.conflicts
        current = service.read_purchase(factory, review.user_id, review.id)
        assert current.operations[1].point_history is not None
        retained = job(factory, Work.EXTERNAL_CREATE_RECOVERY, current.operations[1].id)
        assert retained.work_state == BillingWorkState.DONE and retained.attempt_count == 0
        assert retained.active_recovery_deadline_at is None
    transport.agreements[0]["close_date"] = datetime.now(UTC).date().isoformat()
    request = request_for(factory, review, transport, agreement=True, sub=False)
    if waiting_subscription:
        with pytest.raises(PurchaseRefused, match="purchase_resolution_not_sent_unproven"):
            purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
        assert service.read_purchase(factory, review.user_id, review.id).held
        return
    result = purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
    assert result.state == Intent.RESOLVED_EXTERNAL_TERMINAL
    assert not service.read_purchase(factory, review.user_id, review.id).held
    assert purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL) == result


@pytest.mark.parametrize("mismatch", ["tariff", "period"])
async def test_changed_subscription_terms_preserve_first_access_for_another_product(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    mismatch: str,
) -> None:
    factory, config = postgres_session_factory, step1_settings(paid_access_clock_skew_seconds=10)
    transport = setup_purchase(factory)
    if mismatch == "period":
        add_second_period(transport)
    candidate = subscription_factory().model_dump(mode="json")
    candidate["total_price"] = 100
    candidate["services"][0].update(multiplicator=1, price=100)
    tariff_changed = False
    unexpected_agreement_reads: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal tariff_changed
        path = request.url.path
        if path.endswith("/subscriptions") and request.method == "POST":
            raise httpx.ConnectError("synthetic pre-send failure", request=request)
        if tariff_changed and path.endswith(f"/agreements/{candidate['agreement_id']}"):
            # An unnecessary agreement GET would exhaust the shared inventory budget.
            unexpected_agreement_reads.append(path)
            raise PreflightDeadlineExceeded()
        response = transport.respond(request)
        if transport.subscriptions and not tariff_changed and path.endswith("/subscriptions"):
            assert any(
                row["subscription_id"] == candidate["subscription_id"] and row["tariff_id"] == 702
                for row in response.json()["response"]
            )
            if mismatch == "tariff":
                candidate["tariff_id"] = 703
                candidate["services"][0]["tariff_service_id"] = 1003
            else:
                candidate.update(tariff_id=701, period_id=9902, period_length=12)
                candidate["services"][0]["tariff_service_id"] = 1001
            tariff_changed = True
        return response

    async with source_resources(
        config, kernel_transport=httpx.MockTransport(transport.kernel), lbx_transport=httpx.MockTransport(respond)
    ) as sources:
        purchase = await accept(sources, factory)
        unsent = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
        agreement, subscription = unsent.operations
        assert agreement.state == State.BOUND and subscription.state == State.PROVEN_NOT_SENT
        assert purchase.accepted.selection.tariff_id == 701
        assert purchase.accepted.selection.period_id == 901
        assert not transport.subscriptions

        candidate["agreement_id"] = int(agreement.bound_id)
        transport.subscriptions.append(candidate)
        sibling = historical_link(factory, purchase, transport, "brief_decoder", 1)
        candidate.update(tariff_id=702, current_blocking=1)
        candidate["services"][0]["tariff_service_id"] = 1002
        with factory() as db:
            sibling_subscription_id = db.scalar(
                select(ExternalSubscription.subscription_id).where(
                    ExternalSubscription.purchase_intent_id == sibling.id
                )
            )
        assert sibling_subscription_id is not None
        assert effective(factory)[1]["grants"] == []

        await run_inventory(Scenario(factory, config, transport, sources, sibling_subscription_id))

    assert tariff_changed
    assert any(req.url.path.endswith(f"/subscriptions/{candidate['subscription_id']}") for req in transport.requests)
    assert {grant["product_id"] for grant in effective(factory)[1]["grants"]} == {"brief_decoder"}, (
        unexpected_agreement_reads
    )
    assert not unexpected_agreement_reads


@pytest.mark.parametrize("expired", [False, True], ids=["before_deadline", "after_deadline"])
async def test_resolution_accepts_a_closed_agreement_bound_by_recovery(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    expired: bool,
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    if expired:
        financial_claim_clock(monkeypatch, lambda: financial.utc_now())
        monkeypatch.setattr(financial, "utc_now", lambda: datetime.now(UTC) - timedelta(hours=3))
        monkeypatch.setattr(billing_background_jobs, "report_billing_recovery_exhausted", lambda notice: True)
    transport.fail_create = "/agreements"
    uncertain = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
    if expired:
        worker = BillingWorker(config, factory, sources.require_lbx())
        try:
            for _ in range(3):
                if job(factory, background_recovery.DEADLINE, uncertain.operations[0].id).work_state == "completed":
                    break
                assert await worker.tick(WorkLane.LOCAL)
        finally:
            await worker.aclose()
        assert service.read_purchase(factory, purchase.user_id, purchase.id).state == Intent.MANUAL_REVIEW

    transport.agreements[0]["close_date"] = "2026-10-28"
    recovered = await recover_financial(
        sources, config, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
    )
    agreement, subscription = recovered.operations
    assert recovered.held and recovered.state == (Intent.PREPARING if expired else Intent.AWAITING_EXTERNAL_RESULT)
    assert agreement.state == State.BOUND and agreement.agreement_closed and subscription.state == State.PENDING
    request = request_for(factory, recovered, transport, agreement=True, sub=False)
    result = purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
    assert result.state == Intent.RESOLVED_EXTERNAL_TERMINAL
    assert not service.read_purchase(factory, purchase.user_id, purchase.id).held
    assert purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL) == result
    assert transport.creates("/agreements") == 1 and transport.creates("/subscriptions") == 0


@pytest.mark.parametrize("outcome", ["resolve", "reopen", "stale"])
async def test_closed_bound_agreement_interrupts_first_subscription_without_retiring_it(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    transport.fail_create = "/agreements"
    await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
    recovered = await recover_financial(
        sources, config, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
    )
    agreement, subscription = recovered.operations
    assert recovered.held and recovered.state == Intent.PREPARING
    assert agreement.state == State.BOUND and not agreement.agreement_closed and subscription.state == State.PENDING

    transport.agreements[0]["close_date"] = "2026-10-28"
    if outcome == "stale":
        client = sources.require_lbx()
        get_agreement = client.get_agreement

        async def after_agreement_version_changed(*, agreement_id: int, budget: PreflightBudget) -> Agreement:
            point = await get_agreement(agreement_id=agreement_id, budget=budget)
            with factory() as db:
                db.get(ExternalCreateOperation, agreement.id).send_fence = uuid4()
                db.commit()
            return point

        monkeypatch.setattr(client, "get_agreement", after_agreement_version_changed)
    blocked = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
    assert blocked.held and not blocked.operations[0].agreement_closed
    assert blocked.operations[1].state == State.PENDING
    assert transport.creates("/agreements") == 1 and transport.creates("/subscriptions") == 0
    incident = inspect_evidence(factory, config, purchase.user_id, purchase.id)["terminal_resolution"]["operations"][1]
    if outcome == "stale":
        assert blocked.operations[0].fence != agreement.fence
        assert incident["last_failure_code"] is None
        return
    assert incident["last_failure_code"] == PreparationIncident.AGREEMENT_CLOSED
    if outcome == "reopen":
        transport.agreements[0]["close_date"] = None
        continued = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
        assert continued.held and continued.state == Intent.LINKED
        assert transport.creates("/agreements") == transport.creates("/subscriptions") == 1
    else:
        request = request_for(factory, blocked, transport, agreement=True, sub=False)
        result = purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
        assert result.state == Intent.RESOLVED_EXTERNAL_TERMINAL
        assert not service.read_purchase(factory, purchase.user_id, purchase.id).held
        assert transport.creates("/subscriptions") == 0


async def test_resolution_checks_agreement_close_date_in_one_calendar(
    background_scenario: tuple, postgres_session_factory: sessionmaker[Session]
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    transport.fail_create = "/agreements"
    uncertain = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
    request = request_for(factory, uncertain, transport, agreement=True, sub=False)
    point = request.evidence.agreement.point_read_at
    today = point.astimezone(ZoneInfo("Europe/Moscow")).date()
    offsets = (point.astimezone(timezone(timedelta(hours=-12))), point.astimezone(timezone(timedelta(hours=14))))

    def with_close_date(at: datetime, value: date) -> PurchaseResolutionRequest:
        packet = request.model_dump(mode="json")
        packet["evidence"]["agreement"].update(point_read_at=at.isoformat(), close_date=value.isoformat())
        return PurchaseResolutionRequest.model_validate(packet)

    for at in offsets:
        with pytest.raises(PurchaseRefused, match="purchase_resolution_proof_unproven"):
            purchase_resolution.resolve_purchase(
                factory, config, with_close_date(at, today + timedelta(days=1)), PRINCIPAL
            )
    assert service.read_purchase(factory, purchase.user_id, purchase.id).held
    result = purchase_resolution.resolve_purchase(factory, config, with_close_date(offsets[0], today), PRINCIPAL)
    assert result.state == Intent.RESOLVED_EXTERNAL_TERMINAL


@pytest.mark.parametrize("mode", ["neither", "agreement", "both"])
async def test_resolve_original_operations_via_local_launcher(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    mode: str,
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    if mode == "neither":
        purchase = never_sent_after_attempt(factory, purchase)
    elif mode == "agreement":
        transport.fail_create = "/agreements"
        purchase = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
    else:
        purchase = synthetic_prepare(factory, transport, purchase, uncertain=False)
    request = request_for(factory, purchase, transport, agreement=mode != "neither", sub=mode == "both")
    before = [original(factory, op.id) for op in purchase.operations]
    evidence_file = tmp_path / "resolution.json"
    evidence_file.write_text(request.evidence.model_dump_json())

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("The local launcher initialized a provider client or attempted HTTP")

    from app.core import database

    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.setattr(billing_purchases, "source_resources", forbidden)
    monkeypatch.setattr(httpx.AsyncClient, "send", forbidden)
    monkeypatch.setattr(billing_purchases, "Settings", lambda: config)
    monkeypatch.setattr(billing_purchases, "resolve_operator_principal", lambda: PRINCIPAL)

    def launch(command: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        assert command[1:3] == ["-m", "app.cli.billing_purchases"]
        return subprocess.CompletedProcess(command, billing_purchases.main(command[3:]))

    monkeypatch.setattr(repo, "direct_api_environment", lambda: {})
    monkeypatch.setattr(repo.subprocess, "run", launch)
    argv = [
        "billing-purchase",
        "resolve-purchase",
        "--evidence-file",
        str(evidence_file),
        "--user-id",
        str(purchase.user_id),
        "--purchase-id",
        str(purchase.id),
        "--expected-digest",
        request.expected_digest,
        "--reason",
        request.reason,
        "--reference",
        request.reference,
    ]
    arguments = repo.build_parser().parse_args(argv)
    with pytest.raises(SystemExit) as status:
        await run_in_threadpool(arguments.func, arguments)
    output = capsys.readouterr()
    assert status.value.code == 0, output.err
    result = json.loads(output.out)
    assert result["operator_principal"] == PRINCIPAL
    assert result["state"] == (
        Intent.RESOLVED_NO_EXTERNAL_EFFECT if mode == "neither" else Intent.RESOLVED_EXTERNAL_TERMINAL
    )
    saved = service.read_purchase(factory, purchase.user_id, purchase.id)
    assert not saved.held and saved.state == result["state"]
    assert [original(factory, op.id) for op in saved.operations] == before
    assert all(old.fence != new.fence for old, new in zip(purchase.operations, saved.operations, strict=True))
    assert purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL).model_dump(mode="json") == {
        key: value for key, value in result.items() if key != "operator_principal"
    }
    for changed, principal in (
        (request.model_copy(update={"reference": "another reference"}), PRINCIPAL),
        (request, "os-euid:1001"),
    ):
        with pytest.raises(PurchaseRefused, match="purchase_resolution_replay_mismatch"):
            purchase_resolution.resolve_purchase(factory, config, changed, principal)


@pytest.mark.parametrize("fault_owner", ["audit", "reducer"])
async def test_resolution_rolls_back_after_real_flush(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    fault_owner: str,
) -> None:
    transport, sources, purchase = background_scenario
    factory = postgres_session_factory
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=False)
    if fault_owner == "reducer":
        transport.subscriptions[0].update(
            state=2,
            last_tariffication_period_start="2026-10-01",
            last_tariffication_period_end="2026-10-31",
        )
        with factory() as db:
            sub_id = db.scalar(select(ExternalSubscription.subscription_id))
        await run_inventory(
            Scenario(factory, step1_settings(paid_access_clock_skew_seconds=10), transport, sources, sub_id)
        )
        assert effective(factory)[1]["grants"]
    request = request_for(factory, purchase, transport, agreement=True, sub=True)
    original_save = purchase_resolution._save_audit
    original_reduce = purchase_resolution.paid_access.reduce_paid_access

    def fail_after_audit(*args: object) -> None:
        original_save(*args)
        raise RuntimeError("audit fault after flush")

    def fail_after_reduce(db: Session, user_id: object, **kwargs: object) -> None:
        original_reduce(db, user_id, **kwargs)
        db.flush()
        raise RuntimeError("reducer fault after flush")

    before = inspect_evidence(factory, step1_settings(), purchase.user_id, purchase.id)
    before_access = effective(factory)
    if fault_owner == "audit":
        monkeypatch.setattr(purchase_resolution, "_save_audit", fail_after_audit)
    else:
        monkeypatch.setattr(purchase_resolution.paid_access, "reduce_paid_access", fail_after_reduce)
    with pytest.raises(RuntimeError, match="fault after flush"):
        purchase_resolution.resolve_purchase(factory, step1_settings(), request, PRINCIPAL)
    assert inspect_evidence(factory, step1_settings(), purchase.user_id, purchase.id) == before
    assert effective(factory) == before_access
    with factory() as db:
        assert not db.scalars(
            select(ManualReviewCase).where(ManualReviewCase.evidence_schema_version.like("any821-%"))
        ).all()


@pytest.mark.parametrize("kind", ["original_work", "shared_inventory", "source_lease"])
async def test_resolution_refuses_running_work_and_live_leases(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    kind: str,
) -> None:
    transport, _, purchase = background_scenario
    factory = postgres_session_factory
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=False)
    request = request_for(factory, purchase, transport, agreement=True, sub=True)
    with factory() as db:
        if kind == "source_lease":
            sub = db.scalar(select(ExternalSubscription))
            sub.reconciliation_lease_owner = "test-active"
            sub.reconciliation_lease_expires_at = datetime.now(UTC) + timedelta(minutes=1)
        else:
            if kind == "shared_inventory":
                background_recovery.hint_inventory(db, db.get(ExternalBillingCustomer, purchase.customer_id))
                db.flush()
                selected = db.scalar(
                    select(BillingWorkItem).where(BillingWorkItem.work_kind == Work.CUSTOMER_INVENTORY)
                )
            else:
                selected = db.scalar(
                    select(BillingWorkItem).where(
                        BillingWorkItem.scope_reference == str(purchase.operations[0].id),
                        BillingWorkItem.work_kind == Work.EXTERNAL_CREATE_RECOVERY,
                    )
                )
            selected.work_state = BillingWorkState.RUNNING
        db.commit()
    with pytest.raises(PurchaseRefused, match="purchase_resolution_busy"):
        purchase_resolution.resolve_purchase(factory, step1_settings(), request, PRINCIPAL)
    assert service.read_purchase(factory, purchase.user_id, purchase.id).held


@pytest.mark.parametrize("busy", ["reconciliation_work", "reconciliation_lease", "financial_work"])
async def test_resolution_requires_other_products_for_the_customer_to_be_drained(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    busy: str,
) -> None:
    transport, _, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=False)
    sibling = historical_link(
        factory, purchase, transport, "brief_decoder", 1, uncertain_subscription=busy == "financial_work"
    )
    assert (
        sibling.customer_id == purchase.customer_id
        and sibling.accepted.selection.product_id != purchase.accepted.selection.product_id
    )
    if busy == "financial_work":
        reference = str(next(op.id for op in sibling.operations if op.kind == Kind.SUBSCRIPTION))
        kind = Work.EXTERNAL_CREATE_RECOVERY
    else:
        with factory() as db:
            sub_id = db.scalar(
                select(ExternalSubscription.subscription_id).where(
                    ExternalSubscription.purchase_intent_id == sibling.id
                )
            )
            assert sub_id is not None
        reference = str(sub_id)
        kind = Work.SUBSCRIPTION_RECONCILIATION
    claim = None
    if busy == "reconciliation_lease":
        claim_reconciliation(factory, config, sub_id, io_timeout_seconds=60)
    else:
        now = read_source_time(factory)
        with factory() as db:
            db.execute(update(BillingWorkItem).values(next_attempt_at=now + timedelta(days=1)))
            job = db.scalar(
                select(BillingWorkItem).where(
                    BillingWorkItem.work_kind == kind,
                    BillingWorkItem.scope_reference == reference,
                )
            )
            assert job is not None
            job.next_attempt_at = now - timedelta(seconds=1)
            job.priority = 1
            db.commit()
        claim = work.claim_work(factory, config, WorkLane.URGENT)
        assert claim is not None and (claim.kind, claim.reference) == (kind, reference)

    request = request_for(factory, purchase, transport, agreement=True, sub=True)
    before = inspect_evidence(factory, config, purchase.user_id, purchase.id)
    sibling_before = inspect_evidence(factory, config, sibling.user_id, sibling.id)
    with pytest.raises(PurchaseRefused, match="purchase_resolution_busy"):
        purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
    assert inspect_evidence(factory, config, purchase.user_id, purchase.id) == before
    assert inspect_evidence(factory, config, sibling.user_id, sibling.id) == sibling_before
    if claim:
        with factory() as db:
            assert work.verify_claim(db, claim) is not None


@pytest.mark.parametrize("prior_failure", [False, True], ids=["first_bind", "successful_retry"])
async def test_resolution_ignores_a_preparation_failure_after_successful_binding(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    prior_failure: bool,
) -> None:
    transport, _, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    if prior_failure:
        purchase = never_sent_after_attempt(factory, purchase)
    operation = purchase.operations[0]
    expected = NewAgreement(
        user_id=345,
        organization_id=21,
        agreement_number=operation.key,
        create_date=date(2026, 10, 27),
    )
    claimed = financial.claim_financial(
        factory,
        purchase,
        operation,
        expected.request_document(),
        configuration=config,
        token=TOKEN,
    )
    assert claimed.may_send
    transport.agreements.append({**expected.request_document(), "agreement_id": 456})
    current = service.read_purchase(factory, purchase.user_id, purchase.id)
    assert financial.bind_financial(
        factory,
        current,
        claimed,
        456,
        proof=original_proof(factory, current, claimed, transport),
    )
    current = service.read_purchase(factory, purchase.user_id, purchase.id)
    assert current.state == Intent.PREPARING
    assert tuple(op.state for op in current.operations) == (State.BOUND, State.PENDING)
    before = inspect_evidence(factory, config, current.user_id, current.id)
    assert before["terminal_resolution"]["operations"][0]["last_failure_code"] == (
        "lbx_create_not_sent" if prior_failure else None
    )
    request = request_for(factory, current, transport, agreement=True, sub=False)
    with pytest.raises(PurchaseRefused, match="purchase_resolution_ineligible"):
        purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
    assert inspect_evidence(factory, config, current.user_id, current.id) == before


async def test_resolution_refuses_old_confirmation_after_incomplete_tariff(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=False)
    request = request_for(factory, purchase, transport, agreement=True, sub=True)
    with factory() as db:
        sub_id = db.scalar(select(ExternalSubscription.subscription_id))
    transport.subscriptions[0].update(
        state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31"
    )

    async def unavailable(**kwargs: object) -> None:
        raise LbxUnavailable()

    client = sources.require_lbx()
    monkeypatch.setattr(client, "get_tariff", unavailable)
    await reconcile_subscription(client, sources.billing, config, factory=factory, subscription_id=sub_id)
    inspected = inspect_evidence(factory, config, purchase.user_id, purchase.id)["terminal_resolution"]
    point = inspected["subscription"]["latest_live_point"]
    assert point["provider_object_id"] == "567"
    assert datetime.fromisoformat(point["point_read_at"]) >= request.evidence.subscription.confirmation.confirmed_at
    request = request.model_copy(update={"expected_digest": inspected["expected_digest"]})
    with pytest.raises(PurchaseRefused, match="purchase_resolution_terminal_confirmation_stale"):
        purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
    assert service.read_purchase(factory, purchase.user_id, purchase.id).held


@pytest.mark.parametrize(
    "change",
    [
        "healthy",
        "digest",
        "customer_id",
        "account_id",
        "user_id",
        "purchase_id",
        "product_id",
        "operation_id",
        "provider_customer_id",
        "future",
        "identities",
        "not_sent",
        "live",
        "unrelated",
    ],
)
async def test_resolution_requires_exact_eligible_and_current_evidence(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    change: str,
) -> None:
    transport, _, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    if change != "healthy":
        purchase = synthetic_prepare(factory, transport, purchase, uncertain=True)
    if change == "unrelated":
        with factory() as db:
            db.add(
                ManualReviewCase(
                    reason_code="unrelated",
                    scope_kind="purchase_intent",
                    scope_reference=str(purchase.id),
                    evidence_schema_version="test-review:v1",
                    evidence_document={},
                    case_state="open",
                )
            )
            db.commit()
    request = request_for(
        factory, purchase, transport, agreement=change != "healthy", sub=change not in {"healthy", "not_sent"}
    )
    data = request.model_dump(mode="json")
    evidence = data["evidence"]
    expected = {
        "healthy": "purchase_resolution_ineligible",
        "digest": "purchase_resolution_stale",
        "future": "purchase_resolution_evidence_time_invalid",
        "identities": "purchase_resolution_identity_conflict",
        "not_sent": "purchase_resolution_not_sent_unproven",
        "unrelated": "purchase_resolution_unrelated_review",
    }
    if change == "digest":
        data["expected_digest"] = "sha256:" + "0" * 64
    elif change in {"customer_id", "account_id", "user_id", "purchase_id", "product_id"}:
        evidence["scope"][change] = str(uuid4())
        expected[change] = "purchase_resolution_scope_mismatch"
    elif change in {"operation_id", "provider_customer_id"}:
        evidence["subscription"][change] = str(uuid4()) if change == "operation_id" else "346"
        expected[change] = "purchase_resolution_scope_mismatch"
    elif change == "future":
        evidence["subscription"]["confirmation"]["confirmed_at"] = (
            datetime.now(UTC) + timedelta(minutes=1)
        ).isoformat()
    elif change == "identities":
        evidence["subscription"]["discovered_ids"].append("890")
    elif change == "live":
        from pydantic import ValidationError

        evidence["subscription"]["lifecycle"] = "active"
        with pytest.raises(ValidationError):
            PurchaseResolutionRequest.model_validate(data)
        return
    before = inspect_evidence(factory, config, purchase.user_id, purchase.id)
    with pytest.raises(PurchaseRefused, match=expected[change]):
        purchase_resolution.resolve_purchase(factory, config, PurchaseResolutionRequest.model_validate(data), PRINCIPAL)
    assert inspect_evidence(factory, config, purchase.user_id, purchase.id) == before


async def test_resolved_unbound_id_refuses_first_binding_for_a_new_purchase(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()
    transport.fail_create = "/agreements"
    purchase = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
    assert purchase.operations[0].bound_id is None
    request = request_for(factory, purchase, transport, agreement=True, sub=False)
    purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
    with factory() as db:
        for item in db.scalars(
            select(BillingWorkItem).where(BillingWorkItem.scope_reference == str(purchase.operations[0].id))
        ):
            db.delete(item)
        db.commit()
        assert purchase.operations[0].id not in {
            op.create_operation_id
            for op in billing_background.missing_operations(db, config, account=purchase.account_id)
        }
    assert not background_recovery._repair_operation(factory, config, purchase.operations[0].id)
    new = await accept(sources, factory, key="different-after-unbound-retirement")
    op = new.operations[0]
    frozen = NewAgreement(user_id=345, organization_id=21, agreement_number=op.key, create_date=date(2026, 10, 27))
    claimed = financial.claim_financial(
        factory,
        new,
        op,
        frozen.request_document(),
        configuration=config,
        token=TOKEN,
    )
    snapshot = service.read_purchase(factory, new.user_id, new.id)
    proof = original_proof(factory, snapshot, claimed, transport)
    with pytest.raises(PurchaseRefused, match="purchase_financial_object_retired"):
        financial.bind_financial(factory, snapshot, claimed, 456, proof=proof)
    assert service.read_purchase(factory, new.user_id, new.id).operations[0].bound_id is None
    assert financial.bind_financial(factory, snapshot, claimed, 457, proof=proof)


@pytest.mark.parametrize("stage", ["inventory", "original_discovery"])
async def test_resolution_accepts_two_never_sent_operations_after_real_read_failure(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()

    async def unavailable(**kwargs: object) -> None:
        raise LbxUnavailable()

    method = "discover_subscriptions" if stage == "inventory" else "discover_agreements"
    monkeypatch.setattr(sources.require_lbx(), method, unavailable)
    start = len(transport.requests)
    with pytest.raises(PurchaseInventoryIncomplete if stage == "inventory" else LbxUnavailable):
        await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
    assert all(item.method == "GET" for item in transport.requests[start:])
    saved = service.read_purchase(factory, purchase.user_id, purchase.id)
    assert saved.state == Intent.AWAITING_EXTERNAL_RESULT
    assert all(op.state == State.PENDING and op.bound_id is None for op in saved.operations)
    request = request_for(factory, saved, transport, agreement=False, sub=False)
    result = purchase_resolution.resolve_purchase(factory, config, request, PRINCIPAL)
    assert result.state == Intent.RESOLVED_NO_EXTERNAL_EFFECT
    assert not service.read_purchase(factory, saved.user_id, saved.id).held


async def test_resolution_retires_only_owned_primary_and_replacement_gets_first_access(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    database_test_url: URL,
    tmp_path: Path,
) -> None:
    transport, sources, purchase = background_scenario
    factory = postgres_session_factory
    config = step1_settings(paid_access_clock_skew_seconds=10, backend_consumers=(backend_consumer(),))
    initialize_backend_consumers(config, factory)
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=False)
    unrelated = historical_link(factory, purchase, transport, "brief_decoder", 1)
    for point in transport.subscriptions:
        point.update(state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31")
    with factory() as db:
        sub = db.scalar(select(ExternalSubscription).where(ExternalSubscription.purchase_intent_id == purchase.id))
        sub_id = sub.subscription_id
    await run_inventory(Scenario(factory, config, transport, sources, sub_id))
    revision, access = effective(factory)
    assert {item["product_id"] for item in access["grants"]} == {
        purchase.accepted.selection.product_id,
        "brief_decoder",
    }
    old_claim = claim_reconciliation(factory, config, sub_id, io_timeout_seconds=10)
    old_point_at = read_source_time(factory)
    with factory() as db:
        db.get(ExternalSubscription, sub_id).reconciliation_lease_expires_at = old_point_at - timedelta(seconds=1)
        db.commit()
    # Collect terminal evidence after the last producer stopped. The local
    # projection deliberately retains its last ACTIVE observation.
    drained_at = read_source_time(factory)
    transport.subscriptions[0]["state"] = 3
    transport.agreements[0]["close_date"] = drained_at.date().isoformat()
    provider = sources.require_lbx()
    async with sources.billing.operation() as budget:
        agreement = await provider.get_agreement(agreement_id=int(purchase.operations[0].bound_id), budget=budget)
        agreement_read_at = read_source_time(factory)
        subscription = await provider.get_subscription(
            subscription_id=int(purchase.operations[1].bound_id), budget=budget
        )
        subscription_read_at = read_source_time(factory)
    confirmed_at = read_source_time(factory)
    request = request_for(factory, purchase, transport, agreement=True, sub=True)
    agreement_proof, subscription_proof = request.evidence.agreement, request.evidence.subscription
    assert isinstance(agreement_proof, TerminalAgreement) and isinstance(subscription_proof, TerminalSubscription)
    assert agreement.close_date == agreement_proof.close_date.isoformat()
    assert str(subscription.agreement_id) == agreement_proof.provider_object_id and subscription.state == 3
    request = request.model_copy(
        update={
            "evidence": request.evidence.model_copy(
                update={
                    "drained_at": drained_at,
                    "agreement": agreement_proof.model_copy(
                        update={
                            "point_read_at": agreement_read_at,
                            "confirmation": agreement_proof.confirmation.model_copy(
                                update={"confirmed_at": confirmed_at}
                            ),
                        }
                    ),
                    "subscription": subscription_proof.model_copy(
                        update={
                            "point_read_at": subscription_read_at,
                            "confirmation": subscription_proof.confirmation.model_copy(
                                update={"confirmed_at": confirmed_at}
                            ),
                        }
                    ),
                }
            )
        }
    )
    scope_args = ["--user-id", str(purchase.user_id), "--purchase-id", str(purchase.id)]
    environment = api_test_environment(
        PYTHONPATH=str(repo.API_DIR),
        DATABASE_URL=database_test_url.render_as_string(hide_password=False),
        LBX_BASE_URL=config.lbx_base_url,
        LBX_SERVER_USERNAME=config.lbx_server_username.get_secret_value(),
        LBX_SERVER_PASSWORD=config.lbx_server_password.get_secret_value(),
        LBX_SELLER_ORGANIZATION_ID=str(config.lbx_seller_organization_id),
    )

    def cli(*arguments: str) -> dict[str, object]:
        process = subprocess.run(
            [sys.executable, "-m", "app.cli.billing_purchases", *arguments, *scope_args],
            env=environment,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert process.returncode == 0, process.stderr
        output = json.loads(process.stdout)
        assert output.pop("operator_principal") == resolve_operator_principal()
        return output

    inspection = await run_in_threadpool(cli, "inspect")
    assert inspection["terminal_resolution"]["expected_digest"] == request.expected_digest
    evidence_file = tmp_path / "terminal-evidence.json"
    evidence_file.write_text(request.evidence.model_dump_json(), encoding="utf-8")
    resolve_args = (
        "resolve-purchase",
        "--expected-digest",
        request.expected_digest,
        "--evidence-file",
        str(evidence_file),
        "--reason",
        request.reason,
        "--reference",
        request.reference,
    )

    with factory() as db:
        sub = db.get(ExternalSubscription, sub_id)
        fence = sub.reconciliation_fencing_token
        allowance_ids = set(db.scalars(select(PurchasedAllowance.allowance_id)))
        shared = db.scalar(select(BillingWorkItem).where(BillingWorkItem.work_kind == Work.CUSTOMER_INVENTORY))
        shared_version = (shared.work_item_id, shared.enqueue_generation, shared.work_state)
    result = PurchaseResolutionResult.model_validate(await run_in_threadpool(cli, *resolve_args))
    assert result.retired_primary_subscription_id == sub_id
    updated, access = effective(factory)
    assert updated == result.access_revision and updated > revision
    assert {item["product_id"] for item in access["grants"]} == {"brief_decoder"}
    assert service.read_purchase(factory, unrelated.user_id, unrelated.id).held
    with pytest.raises(BillingRefused, match="purchase_scope_released"):
        retain_canonical_point(
            factory,
            old_claim,
            old_point_at,
            FinancialPoint(
                kind=Kind.SUBSCRIPTION,
                provider_object_id="567",
                fact=FinancialPointFact.SUBSCRIPTION_NON_ENDED,
                point_read_at=old_point_at,
            ),
        )

    with factory() as db:
        sub = db.get(ExternalSubscription, sub_id)
        assert sub.lifecycle_status == "active" and sub.reconciliation_fencing_token == fence + 1
        assert set(db.scalars(select(PurchasedAllowance.allowance_id))) == allowance_ids
        scope = db.scalar(
            select(BillingProductAccessScope).where(
                BillingProductAccessScope.product_id == purchase.accepted.selection.product_id
            )
        )
        assert scope.primary_subscription_id is None and scope.primary_retired_at is not None
        shared = db.get(BillingWorkItem, shared_version[0])
        assert (shared.work_item_id, shared.enqueue_generation, shared.work_state) == shared_version
        assert updated in set(db.scalars(select(AccessInvalidationOutbox.pending_revision)))
        cause = db.scalar(
            select(BillingStateObservation).where(
                BillingStateObservation.subscription_id == sub_id,
                BillingStateObservation.result_classification == "original_purchase_resolved",
            )
        )
        assert cause.resulting_access_revision == updated
        assert cause.evidence_document["review_case_id"] == str(result.review_case_id)
        original_work = list(
            db.scalars(
                select(BillingWorkItem).where(
                    BillingWorkItem.scope_reference.in_([str(sub_id), *(str(op.id) for op in purchase.operations)])
                )
            )
        )
        assert original_work and all(item.work_state == BillingWorkState.COMPLETED for item in original_work)
        for item in original_work:
            db.delete(item)
        db.commit()
    assert not any(background_recovery._repair_operation(factory, config, op.id) for op in purchase.operations)
    work.enroll_batch(factory, config)
    work.repair_paid_deadlines(factory, config)
    with factory() as db:
        assert all(
            sub.subscription_id != sub_id
            for sub in billing_work.missing_subscriptions(
                db,
                purchase.account_id,
                config.instance_tenant_id,
                config.instance_region,
                100,
            )
        )
        assert all(
            op.purchase_intent_id != purchase.id
            for op in billing_background.missing_operations(
                db,
                config,
                account=purchase.account_id,
            )
        )
        assert db.scalar(select(BillingWorkItem).where(BillingWorkItem.scope_reference == str(sub_id))) is None

    current_offer = copy.deepcopy(transport.offer)
    current_offer.tariff_id = 702
    current_offer.bodies = {
        name: body.replace(b'"tariff_id":701', b'"tariff_id":702') for name, body in current_offer.bodies.items()
    }
    respond = transport.offer.respond

    def both_tariffs(request: httpx.Request) -> httpx.Response:
        if "/tariffs/702" in request.url.path:
            return current_offer.respond(request)
        return respond(request)

    monkeypatch.setattr(transport.offer, "respond", both_tariffs)
    replacement = await accept(sources, factory, key="replacement-original")
    assert replacement.id != purchase.id
    assert replacement.accepted.meaning.expected_fingerprint != purchase.accepted.meaning.expected_fingerprint
    replacement = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=replacement.id)
    assert replacement.state == Intent.LINKED
    new_operation_ids = [op.bound_id for op in replacement.operations]
    assert all(identity is not None for identity in new_operation_ids)
    assert set(new_operation_ids).isdisjoint(op.bound_id for op in purchase.operations)
    transport.subscriptions[-1].update(
        state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31"
    )
    with factory() as db:
        old_row = db.get(PurchaseIntent, purchase.id)
        new_row = db.get(PurchaseIntent, replacement.id)
        assert old_row.legal_acceptance_event_id != new_row.legal_acceptance_event_id
        assert old_row.client_idempotency_key != new_row.client_idempotency_key
        replacement_sub_id = db.scalar(
            select(ExternalSubscription.subscription_id).where(
                ExternalSubscription.purchase_intent_id == replacement.id
            )
        )
        # Simulate a historical row with no exact audit: its ACTIVE projection must still compete.
        audit = db.get(ManualReviewCase, result.review_case_id)
        audit_schema = audit.evidence_schema_version
        audit.evidence_schema_version = "historical-fixture:v1"
        db.commit()
    await run_inventory(Scenario(factory, config, transport, sources, replacement_sub_id))
    assert {item["product_id"] for item in effective(factory)[1]["grants"]} == {"brief_decoder"}
    with factory() as db:
        db.get(ManualReviewCase, result.review_case_id).evidence_schema_version = audit_schema
        db.commit()
    await run_inventory(Scenario(factory, config, transport, sources, replacement_sub_id))
    with factory() as db:
        assert db.get(ExternalSubscription, sub_id).lifecycle_status == "active"
        scope = db.scalar(
            select(BillingProductAccessScope).where(
                BillingProductAccessScope.product_id == replacement.accepted.selection.product_id
            )
        )
        assert scope.primary_subscription_id == replacement_sub_id
    assert {item["product_id"] for item in effective(factory)[1]["grants"]} == {
        replacement.accepted.selection.product_id,
        unrelated.accepted.selection.product_id,
    }
    assert PurchaseResolutionResult.model_validate(await run_in_threadpool(cli, *resolve_args)) == result

    monkeypatch.setattr(purchase_routes, "settings", config)
    monkeypatch.setattr(billing_routes, "settings", config)
    app = FastAPI()
    app.include_router(purchase_routes.router)
    app.include_router(billing_routes.router)
    app.dependency_overrides[get_session_factory] = lambda: factory
    app.state.sources = sources
    before_reads = len(transport.requests)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://portal.test",
        headers={"Authorization": f"Bearer {TOKEN}"},
    ) as client:
        exact = await client.get(f"/api/purchase-intents/{purchase.id}")
        assert exact.status_code == 200 and exact.headers["Cache-Control"] == "no-store"
        assert exact.json()["purchase_intent_id"] == str(purchase.id)
        assert exact.json()["state"] == Intent.RESOLVED_EXTERNAL_TERMINAL
        assert exact.json()["scope_held"] is False
        current = await client.get(
            "/api/purchase-intents/current", params={"product_id": purchase.accepted.selection.product_id}
        )
        assert current.json()["purchase"]["purchase_intent_id"] == str(replacement.id)
        held = (await client.get("/api/purchase-intents")).json()["purchases"]
        assert {item["purchase_intent_id"] for item in held} == {str(replacement.id), str(unrelated.id)}
        widget = await client.post("/api/billing/widget-bootstrap", json={"purchase_intent_id": str(purchase.id)})
        assert widget.status_code == 409 and widget.json()["detail"]["code"] == "purchase_not_prepared"
    assert len(transport.requests) == before_reads


async def test_downgrade_refuses_unbound_subscription_with_only_point_evidence(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    database_test_url: URL,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport, sources, purchase = background_scenario
    factory, config = postgres_session_factory, step1_settings()

    async def not_sent(command: NewSubscription, *, budget: PreflightBudget) -> int:
        raise LbxCreateNotSent()

    monkeypatch.setattr(sources.require_lbx(), "create_subscription", not_sent)
    unsent = await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
    assert unsent.operations[1].state == State.PROVEN_NOT_SENT
    assert unsent.operations[0].point_history.latest.provider_object_id == unsent.operations[0].bound_id
    with alembic_test_config(database_test_url) as migration:
        # A bound agreement's ordinary point and a clean no-send are compatible.
        command.downgrade(migration, "20261123_0014")
        command.upgrade(migration, "20261130_0015")
        add_waiting_subscription(transport, unsent.operations[0].bound_id)
        with pytest.raises(PurchaseRefused, match="purchase_existing_subscription_review"):
            await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
        sub = service.read_purchase(factory, purchase.user_id, purchase.id).operations[1]
        assert sub.point_history.latest.provider_object_id == "567" and sub.candidate_id is sub.bound_id is None
        with pytest.raises(RuntimeError, match="point evidence"):
            command.downgrade(migration, "20261123_0014")
        with factory() as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == "20261130_0015"
        assert (
            service.read_purchase(factory, purchase.user_id, purchase.id).operations[1].point_history
            == sub.point_history
        )


async def test_purchase_resolution_migration_preserves_history_and_guards_downgrade(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    database_test_url: URL,
) -> None:
    transport, _, purchase = background_scenario
    factory = postgres_session_factory
    purchase = synthetic_prepare(factory, transport, purchase, uncertain=False)
    with alembic_test_config(database_test_url) as config:
        command.downgrade(config, "20261123_0014")
        with factory() as db:
            db.get(PurchaseIntent, purchase.id).state = Intent.RESOLVED_NO_EXTERNAL_EFFECT
            db.commit()
        command.upgrade(config, "20261130_0015")
        command.downgrade(config, "20261123_0014")
        command.upgrade(config, "20261130_0015")
        with factory() as db:
            row = db.get(PurchaseIntent, purchase.id)
            assert row.state == Intent.RESOLVED_NO_EXTERNAL_EFFECT
            row.state = Intent.LINKED
            db.commit()
        before = [original(factory, op.id) for op in purchase.operations]
        request = request_for(factory, purchase, transport, agreement=True, sub=True)
        result = purchase_resolution.resolve_purchase(factory, step1_settings(), request, PRINCIPAL)
        with pytest.raises(RuntimeError, match="Audited original-object history"):
            command.downgrade(config, "20261123_0014")
        with factory() as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == "20261130_0015"
        assert [original(factory, op.id) for op in purchase.operations] == before
        assert purchase_resolution.resolve_purchase(factory, step1_settings(), request, PRINCIPAL) == result
        # An incompatible audit prevents downgrade even when all purchase state values are old.
        with factory() as db:
            db.get(PurchaseIntent, purchase.id).state = Intent.RESOLVED_NO_EXTERNAL_EFFECT
            db.commit()
        with pytest.raises(RuntimeError, match="Audited original-object history"):
            command.downgrade(config, "20261123_0014")
        with factory() as db:
            assert db.scalar(text("SELECT version_num FROM alembic_version")) == "20261130_0015"
