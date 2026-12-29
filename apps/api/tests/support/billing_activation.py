"""Shared activation scenarios and observations for PostgreSQL tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.composition.purchases import advance_purchase, confirm_purchase, review_purchase
from app.composition.sources import SourceResources, source_resources
from app.domains.billing import work
from app.domains.billing.work_contracts import WorkLane
from app.domains.purchases.contracts import Purchase
from app.domains.purchases.widget_activation_window import WidgetActivationWindow
from app.jobs.billing import BillingWorker
from app.models import BillingWorkItem, BillingWorkKind
from apps.api.tests.factories.purchase_terms import reviewed_meaning
from apps.api.tests.support.any709_step1 import step1_settings
from apps.api.tests.support.any709_step3 import PurchaseTransport
from apps.api.tests.support.billing_purchase import TOKEN, accept, setup_purchase

PERIOD_TEST_PREPARED_AT = datetime(2030, 11, 15, 12, tzinfo=UTC)


@pytest.fixture
async def scenario(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> AsyncIterator[tuple[PurchaseTransport, SourceResources, Purchase]]:
    from app.integrations.lbx import current_offer

    monkeypatch.setattr(current_offer, "utc_now", lambda: datetime(2026, 10, 27, 12, tzinfo=UTC))
    factory = postgres_session_factory
    transport = setup_purchase(factory)
    with_paid_terms = getattr(request, "param", False)
    configuration = step1_settings(purchase_test_terms_enabled=with_paid_terms)
    async with source_resources(
        configuration,
        kernel_transport=httpx.MockTransport(transport.kernel),
        lbx_transport=httpx.MockTransport(transport.respond),
    ) as sources:
        if with_paid_terms:
            link, offer, documents, terms = await review_purchase(
                sources, configuration, factory=factory, token=TOKEN, product_id="proposal_ai"
            )
            assert terms is not None
            purchase = await confirm_purchase(
                sources,
                configuration,
                factory=factory,
                token=TOKEN,
                key="activation-handoff",
                meaning=reviewed_meaning("proposal_ai", link.mapping_revision_id, offer.fingerprint, documents, terms),
            )
        else:
            purchase = await accept(sources, factory)
        purchase = await advance_purchase(sources, configuration, factory=factory, token=TOKEN, purchase_id=purchase.id)
        yield transport, sources, purchase


async def cabinet_status(client: httpx.AsyncClient) -> tuple[str | None, int]:
    response = await client.get("/api/paid-access")
    assert response.status_code == 200, response.json()
    body = response.json()
    (product,) = body["products"]
    assert product["product_id"] == "proposal_ai"
    return product["activation_check"], body["access_revision"]


async def assert_package_progress(client: httpx.AsyncClient, purchase_id: UUID, status: str) -> None:
    response = await client.get("/api/paid-access")
    assert response.status_code == 200
    (product,) = response.json()["products"]
    assert product["purchase_progress"] == {"purchase_intent_id": str(purchase_id), "status": status}


async def payment(portal: httpx.AsyncClient, purchase_id: UUID) -> httpx.Response:
    return await portal.post("/api/billing/widget-bootstrap", json={"purchase_intent_id": str(purchase_id)})


def activation_job(factory: sessionmaker[Session]) -> BillingWorkItem:
    with factory() as db:
        return db.scalars(
            select(BillingWorkItem).where(BillingWorkItem.work_kind == BillingWorkKind.WIDGET_ACTIVATION_CHECK)
        ).one()


def reconciliation_schedule(factory: sessionmaker[Session]) -> tuple[UUID, datetime, int]:
    with factory() as db:
        row = db.scalars(select(BillingWorkItem).where(BillingWorkItem.work_kind == work.RECONCILIATION)).one()
        return row.work_item_id, row.next_attempt_at, row.enqueue_generation


def prove_month(point: dict[str, Any], prepared_at: datetime) -> None:
    start = prepared_at.date().replace(day=1)
    next_month = (start + timedelta(days=32)).replace(day=1)
    point.update(
        subscription_start_date=start.isoformat(),
        subscription_instance_start_date=start.isoformat(),
        last_tariffication_period_start=start.isoformat(),
        last_tariffication_period_end=(next_month - timedelta(days=1)).isoformat(),
    )


@dataclass
class ActivationPolling:
    factory: sessionmaker[Session]
    transport: PurchaseTransport
    worker: BillingWorker
    window: WidgetActivationWindow
    now: datetime

    async def tick(self, seconds_since_prepared: float, lane: WorkLane = WorkLane.NORMAL) -> bool:
        self.now = self.window.prepared_at + timedelta(seconds=seconds_since_prepared)
        return await self.worker.tick(lane)

    def job(self) -> BillingWorkItem:
        return activation_job(self.factory)
