"""Audited primary recovery uses relevant proof without weakening financial admission."""

from datetime import UTC, datetime
from typing import Literal

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.composition.billing_operator import resolve_review
from app.composition.backend_consumers import initialize_backend_consumers
from app.composition.purchase_inventory import collect_inventory
from app.composition.sources import SourceResources
from app.core.errors import AppError
from app.domains.billing.operator_diagnostics import inspect_evidence
from app.domains.billing.paid_policy import CandidateConclusion
from app.domains.purchases import service
from app.domains.purchases.contracts import Purchase, PurchaseInventoryIncomplete
from app.infrastructure.preflight import PreflightBudget
from app.integrations.lbx.client import API_PATH
from app.integrations.lbx.errors import LbxUnavailable
from app.integrations.lbx.financial import Subscription
from app.models import AccessInvalidationOutbox, BillingProductAccessScope, ExternalSubscription, ManualReviewCase
from apps.api.tests.factories.billing_operator import resolution_request
from apps.api.tests.support.any709_step1 import step1_settings
from apps.api.tests.support.any709_step3 import PurchaseTransport
from apps.api.tests.support.backend_consumers import backend_consumer
from apps.api.tests.test_any709_subscription_inventory_postgres import add_external_subscription
from apps.api.tests.test_billing_background_recovery_postgres import (
    background_scenario as background_scenario,
    synthetic_prepare,
)
from apps.api.tests.test_billing_worker_postgres import historical_link
from apps.api.tests.test_paid_access_rebase_postgres import claim_inventory, effective, run_inventory
from apps.api.tests.test_paid_access_reconciliation_postgres import Scenario

pytestmark = [pytest.mark.anyio, pytest.mark.postgres]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    "case", ["control", "stable", "tariff_only", "ambiguous", "changed", "plan1"], ids=lambda case: f"any947-{case}"
)
async def test_any947_first_grants_with_unknown_candidate(
    background_scenario: tuple[PurchaseTransport, SourceResources, Purchase],
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    case: Literal["control", "stable", "tariff_only", "ambiguous", "changed", "plan1"],
) -> None:
    transport, sources, purchase = background_scenario
    factory = postgres_session_factory
    proposal = synthetic_prepare(factory, transport, purchase, uncertain=False)
    brief = historical_link(factory, proposal, transport, "brief_decoder", 1, tariff_id=702)
    proposal_tariff, brief_tariff = proposal.accepted.selection.tariff_id, brief.accepted.selection.tariff_id
    assert proposal_tariff != brief_tariff
    for point in transport.subscriptions:
        point.update(state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31")
    brief_point = transport.subscriptions[1]
    if case == "tariff_only":
        add_external_subscription(transport, state=2)
        transport.subscriptions[-1]["tariff_id"] = brief_tariff
    elif case != "control":
        transport.subscriptions.append(
            dict(brief_point, subscription_id=569, tariff_id=proposal_tariff if case == "ambiguous" else brief_tariff)
        )
    if case == "plan1":
        transport.subscriptions.append(dict(brief_point, subscription_id=570))
    unknown_id = transport.subscriptions[2]["subscription_id"] if case != "control" else None

    # Give the second bound source its own tariff point with the same supported policy.
    offer_respond = transport.offer.respond

    def tariff_response(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"{API_PATH}/tariffs/{brief_tariff}":
            body = transport.offer.bodies["tariff"].replace(
                f'"tariff_id":{proposal_tariff}'.encode(), f'"tariff_id":{brief_tariff}'.encode()
            )
            return httpx.Response(200, content=body, headers={"content-type": "application/json"})
        return offer_respond(request)

    listings: list[list[tuple[int, int, int]]] = []
    response = transport.response

    def inventory_response(value: object, *, status: int = 200) -> httpx.Response:
        path = transport.requests[-1].url.path
        if path == f"{API_PATH}/subscriptions":
            rows = transport.subscriptions
            if case == "changed" and listings:
                rows = [dict(row, tariff_id=proposal_tariff) if row["subscription_id"] == 569 else row for row in rows]
            listings.append(sorted((row["subscription_id"], row["agreement_id"], row["tariff_id"]) for row in rows))
            value = rows
        elif unknown_id is not None and path == f"{API_PATH}/subscriptions/{unknown_id}":
            value = dict(transport.subscriptions[2], current_blocking=99)
        elif path == f"{API_PATH}/subscriptions/570":
            value = dict(transport.subscriptions[3], tariff_id=proposal_tariff)
        return response(value, status=status)

    monkeypatch.setattr(transport.offer, "respond", tariff_response)
    monkeypatch.setattr(transport, "response", inventory_response)
    config = step1_settings(paid_access_clock_skew_seconds=10)
    initialize_backend_consumers(config.model_copy(update={"backend_consumers": (backend_consumer(),)}), factory)
    identity = service.linked_subscription_id(factory, proposal)
    assert effective(factory) == (0, {"grants": [], "allowances": []})
    scenario = Scenario(factory, config, transport, sources, identity)
    await run_inventory(scenario, claim_inventory(scenario))
    _, document = effective(factory)
    proposal_granted = case in {"stable", "tariff_only"}
    expected = {"proposal_ai", "brief_decoder"} if case == "control" else {"proposal_ai"} if proposal_granted else set()
    assert {grant["product_id"] for grant in document["grants"]} == expected

    if case != "ambiguous":
        assert len(listings) == 2
        if case == "changed":
            assert listings[0][-1] == (569, brief_point["agreement_id"], brief_tariff)
            assert listings[1][-1] == (569, brief_point["agreement_id"], proposal_tariff)
        else:
            assert listings[0] == listings[1]
    if case == "plan1":
        assert listings[0][-1] == (570, brief_point["agreement_id"], brief_tariff)
        assert any(request.url.path == f"{API_PATH}/subscriptions/570" for request in transport.requests)

    if proposal_granted or case == "changed":
        listings.clear()
        customer = service.customer_for_purchase(factory, config, proposal)
        async with sources.billing.operation(bound_scope=False) as budget:
            inventory = await collect_inventory(
                sources.require_lbx(), sources.billing, config, factory=factory, customer=customer, budget=budget
            )
        assert not inventory.complete
        assert {product.product_id: product.complete for product in inventory.products} == {
            "proposal_ai": proposal_granted,
            "brief_decoder": False,
        }
        with pytest.raises(PurchaseInventoryIncomplete):
            inventory.require_clear(proposal)
        if case == "tariff_only":
            brief_discovery = next(product for product in inventory.products if product.product_id == "brief_decoder")
            candidate = next(item for item in brief_discovery.candidates if item.identity == str(unknown_id))
            assert candidate.purchase_id is None
            assert candidate.conclusion == CandidateConclusion.INCOMPLETE


@pytest.mark.parametrize(
    "unrelated_incomplete,retired,refusal",
    [
        (False, False, None),
        (True, False, None),
        (False, True, None),
        (True, True, None),
        (True, True, "related_incomplete"),
        (True, True, "inventory_unavailable"),
    ],
)
async def test_primary_resolution_requires_complete_relevant_product(
    background_scenario: tuple,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    unrelated_incomplete: bool,
    retired: bool,
    refusal: str | None,
) -> None:
    transport, sources, purchase = background_scenario
    factory = postgres_session_factory
    first = synthetic_prepare(factory, transport, purchase, uncertain=False)
    second = historical_link(factory, first, transport, "brief_decoder", 1)
    for point in transport.subscriptions:
        point.update(state=2, last_tariffication_period_start="2026-10-01", last_tariffication_period_end="2026-10-31")
    if unrelated_incomplete:
        transport.subscriptions[0]["total_price"] = None
    config = step1_settings(paid_access_clock_skew_seconds=10)
    initialize_backend_consumers(config.model_copy(update={"backend_consumers": (backend_consumer(),)}), factory)
    with factory() as db:
        identity = db.scalar(
            select(ExternalSubscription.subscription_id).where(ExternalSubscription.product_id == "brief_decoder")
        )
        if retired:
            db.add(
                BillingProductAccessScope(
                    user_id=second.user_id, product_id="brief_decoder", primary_retired_at=datetime.now(UTC)
                )
            )
        db.commit()
    await run_inventory(Scenario(factory, config, transport, sources, identity))
    if unrelated_incomplete:
        customer = service.customer_for_purchase(factory, config, second)
        async with sources.billing.operation(bound_scope=False) as budget:
            inventory = await collect_inventory(
                sources.require_lbx(), sources.billing, config, factory=factory, customer=customer, budget=budget
            )
        assert not inventory.complete
        inventory.require_clear(second, original=True, primary=True)
        # A product-complete primary proof cannot authorize financial CREATE,
        # restore-original or bind-original against incomplete customer proof.
        for original in (False, True):
            with pytest.raises(PurchaseInventoryIncomplete):
                inventory.require_clear(second, original=original)
    if not retired:
        assert any(grant["product_id"] == "brief_decoder" for grant in effective(factory)[1]["grants"])
        return
    saved = service.read_purchase(factory, second.user_id, second.id)
    evidence = inspect_evidence(factory, config, second.user_id, second.id)
    request = resolution_request(saved, evidence).model_copy(update={"resolution": "select-primary"})
    assert any(case["reason"] == "primary_selection_required" for case in evidence["reviews"])
    if refusal == "related_incomplete":
        transport.subscriptions[1]["total_price"] = None
    elif refusal == "inventory_unavailable":

        async def unavailable(*, user_id: int, budget: PreflightBudget) -> tuple[Subscription, ...]:
            raise LbxUnavailable()

        monkeypatch.setattr(sources.require_lbx(), "discover_subscriptions", unavailable)
    before = len(transport.requests)
    if refusal:
        with pytest.raises(AppError):
            await resolve_review(sources, config, factory=factory, request=request, principal="os-euid:1000")
    else:
        result = await resolve_review(sources, config, factory=factory, request=request, principal="os-euid:1000")
        assert result["outcome"] == "resolved"
    granted = {grant["product_id"] for grant in effective(factory)[1]["grants"]}
    assert ("brief_decoder" in granted) is (refusal is None)
    with factory() as db:
        case = db.get(ManualReviewCase, request.case_id)
        scope = db.scalar(
            select(BillingProductAccessScope).where(BillingProductAccessScope.product_id == "brief_decoder")
        )
        assert case.case_state == ("open" if refusal else "resolved")
        assert scope.primary_subscription_id == (None if refusal else identity)
        if not refusal:
            assert case.resolved_by_principal == "os-euid:1000"
            assert case.resolution_document["inventory"]["complete"] is (not unrelated_incomplete)
            assert case.resolution_document["inventory"]["primary_product"]["complete"]
            assert db.scalar(select(AccessInvalidationOutbox)).pending_revision == effective(factory)[0]
    assert all(request.method == "GET" for request in transport.requests[before:])
