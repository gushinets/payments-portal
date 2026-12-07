"""Checkout, recovery and paid membership with an isolated simulated LBX 043."""

import json
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.composition import purchases
from app.composition.billing import bootstrap_account
from app.composition.mapping_operator import fresh_link_evaluation
from app.composition.paid_usage import paid_usage_resources
from app.composition.reconciliation import reconcile_subscription
from app.composition.sources import source_resources
from app.domains.billing.paid_read import read_access_snapshot, read_committed_state
from app.domains.billing.contracts import BillingRefused
from app.domains.billing.paid_usage import UsageClassification, select_paid_usage
from app.domains.billing.work_contracts import WorkLane
from app.domains.catalog.link_publication import publish_product_link
from app.domains.purchases import service
from app.jobs.billing import BillingWorker
from app.infrastructure.queries.backend_policies import install_policy
from app.models import (
    BillingProductAccessScope,
    BillingWorkItem,
    BillingWorkKind,
    ExternalCreateOperationKind,
    PurchasedAllowance,
)
from apps.api.tests.factories.purchase_terms import reviewed_meaning
from apps.api.tests.support.any709_step1 import link_selection, step1_settings
from apps.api.tests.support.any709_step3 import PurchaseTransport
from apps.api.tests.support.backend_consumers import backend_consumer, second_consumer
from apps.api.tests.test_any709_step2_postgres import TOKEN, seed
from apps.api.tests.test_any766_technical_sources import summary_manifest, summary_offer
from apps.api.tests.test_any766_purchase_terms_postgres import configured_manifest, technical_offer
from apps.api.tests.test_any937_one_time_ledger import AMOUNT, DAY, sample
from apps.api.tests.test_paid_usage_postgres import UsageBackend

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class CheckoutTransport(PurchaseTransport):
    funding = "pending"
    charge_visible = True
    assignment_count = 0

    def __init__(self, offset: int = 0) -> None:
        super().__init__()
        self.tariff_id = 701 + offset
        self.agreement_id = 456 + offset
        self.subscription_id = 567 + offset
        self.instance_id = 251 + offset
        self.payment_id = 106 + offset
        self.charge_id = 326 + offset
        if offset:
            self.offer.tariff_id = self.tariff_id
            self.offer.bodies = {
                name: body.replace(b'"tariff_id":701', f'"tariff_id":{self.tariff_id}'.encode())
                for name, body in self.offer.bodies.items()
            }
        for name in ("services", "prices"):
            self.offer.replace(name, '"price":100', '"price":10')
        self.offer.replace("services", '"periodic_service":1', '"periodic_service":0')
        self.offer.replace("services", '"max_multiplicator":9', '"max_multiplicator":1')
        self.offer.replace("periods", '"period_type":3', '"period_type":1')
        self.offer.replace("prices", '"period_type":3', '"period_type":1')
        self.offer.replace("tariff", '"block_to_close_days":30', '"block_to_close_days":0')

    def respond(self, request: httpx.Request) -> httpx.Response:
        assert self.pool.checkedout() == 0
        route = request.url.path.removeprefix("/api/rest/v1")
        body = json.loads(request.content) if request.content else {}
        if route == "/tariffs/catalogs/1101/services":
            return self.response(
                [{"catalog_id": 1101, "catalog_service_id": 1201, "is_periodic": False, "is_taxed": False}]
            )
        if route == "/agreements" and request.method == "POST":
            self.requests.append(request)
            self.agreements.append(body | {"agreement_id": self.agreement_id, "agreement_link": ""})
            return self.response({"agreement_id": self.agreement_id}, status=201)
        if route == "/subscriptions" and request.method == "POST":
            self.requests.append(request)
            assert self.funding == "credited"
            assert not body["activate_by_balance"] and body["services"] == []
            assert body["subscription_start_date"] == "2026-12-04 00:00:00"
            self.subscriptions.append(
                {
                    "agreement_id": body["agreement_id"],
                    "subscription_id": self.subscription_id,
                    "subscription_instance_id": self.instance_id,
                    "outer_id": body["outer_id"],
                    "tariff_id": self.tariff_id,
                    "period_id": 901,
                    "period_type": 1,
                    "period_length": 1,
                    "state": 2,
                    "current_blocking": 0,
                    "is_demo": False,
                    "is_offer_agrm": False,
                    "total_price": 0,
                    "currency_symbol": "руб",
                    "services": [],
                    "subscription_end_date": "9999-12-31 23:59:59",
                    "subscription_start_date": body["subscription_start_date"],
                }
            )
            # The persisted remote object must be recovered even when the send has no success receipt.
            return self.response({}, status=500)
        if route == f"/subscriptions/{self.subscription_id}/history":
            return self.response([{"subscription_instance_id": self.instance_id, "state": 2}])
        if route == "/one_time_services/":
            return self.response(
                [
                    row
                    | {
                        "agreement_id": self.agreement_id,
                        "subscription_id": self.subscription_id,
                        "subscription_instance_id": self.instance_id,
                        "time_from": "2026-12-04 00:00:00",
                    }
                    for row in (self.subscriptions[0]["services"] if self.subscriptions else [])
                ]
            )
        if route == f"/one_time_services/{self.instance_id}":
            self.assignment_count += 1
            assert body == {
                "tariff_id": self.tariff_id,
                "tariff_service_id": 1001,
                "multiplicator": 1,
                "service_start_date": "2026-12-04",
            }
            self.subscriptions[0]["services"] = [
                {
                    "tariff_service_id": 1001,
                    "service_id": 147,
                    "periodic_service": 0,
                    "price": 10,
                    "connection_price": 0,
                    "multiplicator": 1,
                    "is_taxed": False,
                    "bulk_service": False,
                }
            ]
            self.funding = "settled"
            return self.response({}, status=500)
        if route.startswith("/agreements/") and self.agreements:
            self.agreements[0].update(
                balance={"pending": 0, "credited": 10, "settled": 0, "reversed": -10}[self.funding], credit=0
            )
        if route in ("/payment_methods", "/payments", "/prepayments", "/charges", "/balance_changes"):
            ledger = sample(agreement_id=self.agreement_id, subscription_id=self.subscription_id, component=1001).ledger
            ledger.payments[0] = ledger.payments[0].model_copy(update={"payment_id": self.payment_id})
            ledger.prepayments[0] = ledger.prepayments[0].model_copy(update={"payment_id": self.payment_id})
            ledger.charges[0] = ledger.charges[0].model_copy(
                update={
                    "tariff_id": self.tariff_id,
                    "charge_id": self.charge_id,
                    "subscription_instance_id": self.instance_id,
                }
            )
            ledger.movements[0] = ledger.movements[0].model_copy(update={"record_id": self.payment_id})
            ledger.movements[1] = ledger.movements[1].model_copy(update={"record_id": self.charge_id})
            if self.funding == "pending":
                pending = ledger.prepayments[0].model_copy(update={"status": 0, "payment_id": None})
                ledger = replace(ledger, payments=[], prepayments=[pending], charges=[], movements=[])
            elif self.funding == "credited" or not self.charge_visible:
                ledger = replace(ledger, charges=[], movements=ledger.movements[:1])
            elif self.funding == "reversed":
                payment = ledger.payments[0].model_copy(update={"status": 7, "cancel_date": "2026-12-04 11:00:00"})
                ledger = replace(ledger, payments=[payment], movements=ledger.movements[1:])
            rows = {
                "/payment_methods": ledger.payment_methods,
                "/payments": ledger.payments,
                "/prepayments": ledger.prepayments,
                "/charges": ledger.charges,
                "/balance_changes": ledger.movements,
            }
            return self.response([row.model_dump(mode="json") | {"amount": int(row.amount)} for row in rows[route]])
        return super().respond(request)


class SharedCheckout:
    def __init__(self, first: CheckoutTransport, second: CheckoutTransport) -> None:
        self.first, self.second = first, second
        self.accepting_second_agreement = False

    def respond(self, request: httpx.Request) -> httpx.Response:
        route = request.url.path.removeprefix("/api/rest/v1")
        body = json.loads(request.content) if request.content else {}
        if route == "/subscriptions" and request.method == "GET" and "agreement_id" not in body:
            return self.first.response(self.first.subscriptions + self.second.subscriptions)
        selected = (
            route.startswith(f"/tariffs/{self.second.tariff_id}")
            or route.startswith(f"/subscriptions/{self.second.subscription_id}")
            or route == f"/agreements/{self.second.agreement_id}"
            or route == f"/one_time_services/{self.second.instance_id}"
            or body.get("agreement_id") == self.second.agreement_id
            or any(body.get("agreement_number") == row["agreement_number"] for row in self.second.agreements)
            or (route == "/agreements" and request.method == "POST" and self.accepting_second_agreement)
        )
        return (self.second if selected else self.first).respond(request)


async def test_widget_purchase_recovers_once_and_refund_survives_stale_read(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.integrations.lbx.current_offer.utc_now", lambda: datetime.combine(DAY, time(10), UTC))
    factory = postgres_session_factory
    seed(factory)
    transport = CheckoutTransport()
    transport.pool = migrated_database.pool
    summary = CheckoutTransport(offset=1)
    summary.pool = migrated_database.pool
    checkout = SharedCheckout(transport, summary)
    owner = backend_consumer()
    unrelated = second_consumer()
    config = step1_settings(
        lbx_base_url="https://043.lbxbilling.ru",
        kernel_mock_enabled=False,
        paid_access_clock_skew_seconds=10,
    ).model_copy(update={"backend_consumers": (owner, unrelated)})
    with factory() as db:
        install_policy(db, owner)
        install_policy(db, unrelated)
        db.commit()
    kernel = httpx.MockTransport(
        lambda request: httpx.Response(
            200, json=summary_manifest() if request.url.host == "summary.example.test" else configured_manifest()
        )
    )
    lbx = httpx.MockTransport(checkout.respond)
    evaluation = await fresh_link_evaluation(
        config,
        selection=link_selection(offer_kind="one_time"),
        principal="os-euid:29001",
        technical_offer=technical_offer().model_copy(update={"quantity_mode": "fixed_per_purchase"}),
        kernel_transport=kernel,
        lbx_transport=lbx,
    )
    publish_product_link(
        factory,
        evaluation=evaluation.document,
        expected_previous_revision=0,
        deadline=evaluation.deadline,
        lock_timeout_seconds=1,
        provider_origin=config.lbx_provider_origin,
    )
    async with source_resources(config, kernel_transport=kernel, lbx_transport=lbx) as sources:
        link, offer, documents, terms = await purchases.review_purchase(
            sources, config, factory=factory, token=TOKEN, product_id="proposal_ai"
        )
        assert offer.one_time_amount == AMOUNT
        meaning = reviewed_meaning("proposal_ai", link.mapping_revision_id, offer.fingerprint, documents, terms)
        purchase = await purchases.confirm_purchase(
            sources, config, factory=factory, token=TOKEN, key="one-time", meaning=meaning
        )
        assert (
            await purchases.confirm_purchase(
                sources, config, factory=factory, token=TOKEN, key="one-time", meaning=meaning
            )
            == purchase
        )
        prepared = await purchases.advance_purchase(
            sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id
        )
        assert prepared.one_time_payment_ready and not transport.subscriptions
        opened = await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
        agreement = next(op for op in prepared.operations if op.kind == ExternalCreateOperationKind.AGREEMENT)
        assert (opened.purchase_id, opened.agreement_reference) == (purchase.id, agreement.key)

        async def process(kind: BillingWorkKind) -> None:
            with factory() as db:
                jobs = db.scalars(
                    select(BillingWorkItem).where(
                        BillingWorkItem.work_kind == kind, BillingWorkItem.work_state == "pending"
                    )
                )
                for job in jobs:
                    job.next_attempt_at = datetime.now(UTC) - timedelta(days=1)
                db.commit()
            worker = BillingWorker(config, factory, sources.require_lbx())
            try:
                for lane in (WorkLane.URGENT, WorkLane.NORMAL):
                    for _ in range(12):
                        if not await worker.tick(lane):
                            break
            finally:
                await worker.aclose()

        def committed():
            with factory() as db:
                return read_committed_state(db, purchase.user_id, config.instance_tenant_id, config.instance_region)

        await process(BillingWorkKind.ONE_TIME_PURCHASE)
        assert not transport.subscriptions and not committed().document.grants
        reopened = await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
        assert (reopened.purchase_id, reopened.agreement_reference) == (purchase.id, agreement.key)
        transport.funding = "credited"
        for _ in range(2):
            await process(BillingWorkKind.ONE_TIME_PURCHASE)
        transport.charge_visible = False
        await process(BillingWorkKind.ONE_TIME_PURCHASE)
        assert not committed().document.grants
        transport.charge_visible = True
        await process(BillingWorkKind.ONE_TIME_PURCHASE)
        assert service.read_purchase(factory, purchase.user_id, purchase.id).state == "linked"
        assert (
            transport.creates("/agreements") == transport.creates("/subscriptions") == transport.assignment_count == 1
        )
        result = await reconcile_subscription(
            sources.require_lbx(),
            sources.billing,
            config,
            factory=factory,
            subscription_id=service.linked_subscription_id(factory, purchase),
        )
        assert result.proof.one_time_settlement is not None and result.proof.complete, result.proof.reasons
        await process(BillingWorkKind.CUSTOMER_INVENTORY)
        acquired = committed()
        assert acquired.revision == 1 and acquired.document.grants[0].valid_until is None
        allowance = acquired.document.allowances[0]
        assert allowance.quantity == 7 and allowance.cycle is None
        snapshot = read_access_snapshot(factory, config, purchase.user_id, owner)
        assert snapshot.document.grants == acquired.document.grants
        assert snapshot.document.allowances == (allowance,)
        assert snapshot.refresh_after < snapshot.expires_at
        unrelated_snapshot = read_access_snapshot(factory, config, purchase.user_id, unrelated)
        assert not unrelated_snapshot.document.allowances and not unrelated_snapshot.document.grants

        transport.subscriptions[0]["last_tariffication_period_start"] = "2026-12-05"
        await process(BillingWorkKind.SUBSCRIPTION_RECONCILIATION)
        assert committed().document.allowances == (allowance,)
        transport.subscriptions[0].update(state=3, subscription_end_date="2026-12-04 09:00:00")
        await process(BillingWorkKind.SUBSCRIPTION_RECONCILIATION)
        assert read_access_snapshot(factory, config, purchase.user_id, owner).document.allowances == (allowance,)
        with factory() as db:
            scope = db.scalars(select(BillingProductAccessScope)).one()
            scope.effective_access_until = datetime.now(UTC) - timedelta(seconds=1)
            db.commit()
        with pytest.raises(BillingRefused, match="paid_access_deadline_pending"):
            read_access_snapshot(factory, config, purchase.user_id, owner)
        await process(BillingWorkKind.SUBSCRIPTION_RECONCILIATION)
        revalidated = read_access_snapshot(factory, config, purchase.user_id, owner)
        assert revalidated.document.allowances == (allowance,)

        summary_evaluation = await fresh_link_evaluation(
            config,
            selection=link_selection(product_id="synthetic_summary", tariff_id=702, offer_kind="one_time"),
            principal="os-euid:29001",
            technical_offer=summary_offer().model_copy(update={"quantity_mode": "fixed_per_purchase"}),
            kernel_transport=kernel,
            lbx_transport=lbx,
        )
        publish_product_link(
            factory,
            evaluation=summary_evaluation.document,
            expected_previous_revision=0,
            deadline=summary_evaluation.deadline,
            lock_timeout_seconds=1,
            provider_origin=config.lbx_provider_origin,
        )
        summary_link, summary_terms, docs, technical = await purchases.review_purchase(
            sources,
            config,
            factory=factory,
            token=TOKEN,
            product_id="synthetic_summary",
        )
        second_purchase = await purchases.confirm_purchase(
            sources,
            config,
            factory=factory,
            token=TOKEN,
            key="second-one-time-package",
            meaning=reviewed_meaning(
                "synthetic_summary", summary_link.mapping_revision_id, summary_terms.fingerprint, docs, technical
            ),
        )
        checkout.accepting_second_agreement = True
        prepared_summary = await purchases.advance_purchase(
            sources,
            config,
            factory=factory,
            token=TOKEN,
            purchase_id=second_purchase.id,
        )
        assert prepared_summary.one_time_payment_ready
        await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=second_purchase.id)
        summary.funding = "credited"
        for _ in range(3):
            await process(BillingWorkKind.ONE_TIME_PURCHASE)
        await process(BillingWorkKind.SUBSCRIPTION_RECONCILIATION)
        await process(BillingWorkKind.CUSTOMER_INVENTORY)
        first_snapshot = read_access_snapshot(factory, config, purchase.user_id, owner)
        second_snapshot = read_access_snapshot(factory, config, purchase.user_id, unrelated)
        assert first_snapshot.document.allowances == (allowance,)
        (summary_allowance,) = second_snapshot.document.allowances
        assert (summary_allowance.product_id, summary_allowance.metric_key, summary_allowance.quantity) == (
            "synthetic_summary",
            "synthetic_summary.results",
            13,
        )
        assert summary_allowance.allowance_id != allowance.allowance_id

        backend = UsageBackend(factory)
        foreign_identity = False

        async def read_usage(request: httpx.Request) -> httpx.Response:
            response = await backend.respond(request)
            if foreign_identity and request.url.host == "summary.example.test":
                document = response.json()
                document["items"][0]["allowance_id"] = allowance.allowance_id
                return httpx.Response(200, json=document)
            return response

        async with paid_usage_resources(
            config, factory=factory, transport=httpx.MockTransport(read_usage)
        ) as usage_api:
            backend.bad_product = "synthetic_summary"
            mixed = await usage_api.read(config, TOKEN)
            items = {item.product_id: item for item in mixed.items}
            assert items["proposal_ai"].status == "observed" and items["proposal_ai"].successful_used == 2
            assert items["synthetic_summary"].status == "unavailable"
            assert {request.url.host: request.url.params.get_list("allowance_id") for request in backend.requests} == {
                "kernel.example.test": [allowance.allowance_id],
                "summary.example.test": [summary_allowance.allowance_id],
            }
            foreign_identity = True
            with pytest.raises(BillingRefused, match="paid_usage_unavailable"):
                await usage_api.read(config, TOKEN)

        transport.funding = "reversed"
        await process(BillingWorkKind.SUBSCRIPTION_RECONCILIATION)
        revoked = committed()
        assert revoked.revision == first_snapshot.revision + 1 and revoked.document.allowances == (summary_allowance,)
        transport.funding = "settled"  # Old posted ledger delivered again after a proven full return.
        await process(BillingWorkKind.SUBSCRIPTION_RECONCILIATION)
        assert committed().revision == revoked.revision and committed().document.allowances == (summary_allowance,)
        usage = select_paid_usage(factory, config, TOKEN)
        assert len(usage.items) == 2
        historical = next(item for item in usage.items if item.product_id == "proposal_ai")
        assert str(historical.allowance_id) == allowance.allowance_id
        assert historical.classification == UsageClassification.HISTORICAL
        with factory() as db:
            saved = db.scalars(select(PurchasedAllowance).where(PurchasedAllowance.product_id == "proposal_ai")).one()
            assert saved.source_payment_id == "106" and saved.purchase_intent_id == purchase.id
            original = {
                column.name: getattr(saved, column.name)
                for column in PurchasedAllowance.__table__.columns
                if column.name not in {"allowance_id", "created_at", "calendar_document"}
            }
            for change, unique_index in (
                ({"source_payment_id": "109"}, "uq_purchased_allowances_one_time_item"),
                ({"source_component_id": "2000"}, "uq_purchased_allowances_one_time_payment"),
            ):
                with pytest.raises(IntegrityError) as rejected, db.begin_nested():
                    db.add(PurchasedAllowance(allowance_id=uuid4(), **(original | change)))
                    db.flush()
                assert rejected.value.orig.diag.constraint_name == unique_index
