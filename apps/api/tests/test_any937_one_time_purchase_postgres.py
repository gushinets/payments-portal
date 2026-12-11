"""Checkout, recovery and paid membership with an isolated simulated LBX 043."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from importlib import import_module
from time import monotonic
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import event, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.composition import purchases
from app.composition import one_time_purchase
from app.composition import purchase_inventory
from app.composition import purchase_recovery
from app.composition.billing import bootstrap_account
from app.composition.billing_worker import billing_worker_resources
from app.composition.billing_operator import resolve_review
from app.composition.mapping_operator import fresh_link_evaluation
from app.composition.paid_usage import paid_usage_resources
from app.composition.reconciliation import reconcile_subscription
from app.composition.sources import source_resources
from app.domains.billing import work
from app.domains.billing.background_recovery import hint_inventory, repair_batch
from app.domains.billing.paid_read import (
    ActivationCheckStatus,
    ProductPaidStatus,
    read_access_snapshot,
    read_committed_state,
    read_paid_access,
)
from app.domains.billing.contracts import BillingRefused
from app.domains.billing.reconciliation_contracts import CommercialProof, SubscriptionLifecycleReason, SubscriptionProof
from app.domains.billing.operator_diagnostics import inspect_evidence
from app.domains.billing.operator_contracts import ResolutionRequest
from app.domains.billing.paid_usage import UsageClassification, select_paid_usage
from app.domains.billing.work_contracts import WorkAttemptOutcome, WorkLane
from app.domains.catalog.link_publication import publish_product_link
from app.domains.catalog.technical_offer import TechnicalQuantityMode
from app.domains.purchases import service
from app.domains.purchases import financial
from app.domains.purchases.account import list_account_purchases
from app.domains.purchases.contracts import FinancialOperation, Purchase, PurchaseRefused
from app.domains.purchases.one_time_assignment import claim_assignment, record_assignment_not_sent
from app.jobs.billing import BillingWorker
from app.infrastructure.queries import billing_reconciliation as reconciliation_queries
from app.infrastructure.queries.backend_policies import install_policy
from app.infrastructure.preflight import PreflightBudget, PreflightDeadlineExceeded
from app.integrations.lbx import reconciliation as lbx_reconciliation
from app.integrations.lbx.errors import LbxScopeMismatch
from app.models import (
    BillingProductAccessScope,
    BillingStateObservation,
    BillingWorkItem,
    BillingWorkKind,
    BillingWorkState,
    ExternalBillingCustomer,
    ExternalSubscription,
    ExternalCreateOperation,
    ExternalCreateOperationKind,
    ExternalCreateOperationState,
    ManualReviewCase,
    PurchaseIntentState,
    PurchasedAllowance,
)
from apps.api.tests.factories.billing_operator import resolution_request
from apps.api.tests.factories.purchase_terms import reviewed_meaning
from apps.api.tests.support.any709_step1 import link_selection, step1_settings
from apps.api.tests.support.any709_step3 import PurchaseTransport
from apps.api.tests.support.backend_consumers import backend_consumer, second_consumer
from apps.api.tests.support.kernel import resign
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
    returned_amount = AMOUNT
    payment_currency = "руб"
    decimal_payment_amount = False
    charge_visible = True
    rotate_agreement_link = False
    assignment_count = 0
    assignment_uncertain = False
    assignment_connect_failed = False
    subscription_absent = False
    subscription_receipt = False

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
            if self.subscription_absent:
                return self.response({}, status=500)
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
            if self.subscription_receipt:
                return self.response({"subscription_id": self.subscription_id}, status=201)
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
            if self.assignment_connect_failed:
                raise httpx.ConnectError("synthetic connection failure")
            self.assignment_count += 1
            assert body == {
                "tariff_id": self.tariff_id,
                "tariff_service_id": 1001,
                "multiplicator": 1,
                "service_start_date": "2026-12-04",
            }
            if self.assignment_uncertain:
                return self.response({}, status=500)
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
            if self.rotate_agreement_link:
                self.agreements[0]["agreement_link"] = f"/checkout/{len(self.requests)}"
            self.agreements[0].update(
                balance={
                    "empty": 0,
                    "pending": 0,
                    "short": 9,
                    "returned": 0,
                    "credited": 10,
                    "settled": 0,
                    "reversed": -10,
                }[self.funding],
                credit=0,
            )
        if route in ("/payment_methods", "/payments", "/prepayments", "/charges", "/balance_changes"):
            self.requests.append(request)
            ledger = sample(agreement_id=self.agreement_id, subscription_id=self.subscription_id, component=1001).ledger
            ledger.payments[0] = ledger.payments[0].model_copy(
                update={"payment_id": self.payment_id, "currency_symbol": self.payment_currency}
            )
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
            if self.funding == "empty":
                ledger = replace(ledger, payments=[], prepayments=[], charges=[], movements=[])
            elif self.funding in {"short", "returned"}:
                returned = self.funding == "returned"
                amount = self.returned_amount if returned else Decimal(9)
                payment = ledger.payments[0].model_copy(
                    update={
                        "amount": amount,
                        "status": 7 if returned else 0,
                        "cancel_date": "2026-12-04 11:00:00" if returned else None,
                    }
                )
                ledger = replace(
                    ledger,
                    payments=[payment],
                    charges=[],
                    prepayments=[ledger.prepayments[0].model_copy(update={"amount": amount})],
                    movements=[] if returned else [ledger.movements[0].model_copy(update={"amount": amount})],
                )
            elif self.funding == "pending":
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
            response = self.response([row.model_dump(mode="json") | {"amount": int(row.amount)} for row in rows[route]])
            if route == "/payments" and self.decimal_payment_amount:
                assert b'"amount":10,' in response.content
                return httpx.Response(
                    200,
                    headers={"Content-Type": "application/json"},
                    content=response.content.replace(b'"amount":10,', b'"amount":10.00,'),
                )
            return response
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


async def test_cabinet_loads_payment_readiness_in_a_batch(
    migrated_database: Engine, postgres_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.integrations.lbx.current_offer.utc_now", lambda: datetime.combine(DAY, time(10), UTC))
    factory = postgres_session_factory
    seed(factory)
    first, second = CheckoutTransport(), CheckoutTransport(offset=1)
    first.pool = second.pool = migrated_database.pool
    checkout = SharedCheckout(first, second)
    config = step1_settings(
        lbx_base_url="https://043.lbxbilling.ru",
        kernel_mock_enabled=False,
    ).model_copy(update={"backend_consumers": (backend_consumer(), second_consumer())})
    kernel = httpx.MockTransport(
        lambda request: httpx.Response(
            200, json=summary_manifest() if request.url.host == "summary.example.test" else configured_manifest()
        )
    )

    def close_second_agreement(request: httpx.Request) -> httpx.Response:
        response = checkout.respond(request)
        if (
            checkout.accepting_second_agreement
            and request.method == "POST"
            and request.url.path.endswith("/agreements")
        ):
            second.agreements[-1]["close_date"] = DAY.isoformat()
        return response

    lbx = httpx.MockTransport(close_second_agreement)
    ready_by_purchase = {}
    async with source_resources(config, kernel_transport=kernel, lbx_transport=lbx) as sources:
        for offer, transport in ((technical_offer(), first), (summary_offer(), second)):
            product = offer.product_id
            selection = link_selection(
                product_id=product, tariff_id=transport.tariff_id, offer_kind="one_time", product_name=product
            )
            evaluation = await fresh_link_evaluation(
                config,
                selection=selection,
                principal="os-euid:29001",
                technical_offer=offer.model_copy(update={"quantity_mode": TechnicalQuantityMode.FIXED_PER_PURCHASE}),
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
            link, current_offer, docs, terms = await purchases.review_purchase(
                sources, config, factory=factory, token=TOKEN, product_id=product
            )
            purchase = await purchases.confirm_purchase(
                sources,
                config,
                factory=factory,
                token=TOKEN,
                key=product,
                meaning=reviewed_meaning(product, link.mapping_revision_id, current_offer.fingerprint, docs, terms),
            )
            checkout.accepting_second_agreement = transport is second
            prepared = await purchases.advance_purchase(
                sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id
            )
            ready = transport is first
            assert prepared.state == PurchaseIntentState.PREPARING
            assert prepared.one_time_payment_ready is ready
            ready_by_purchase[prepared.id] = ready

    purchase_tables = (
        "purchase_intents",
        "billing_purchase_scope_holds",
        "external_create_operations",
        "billing_work_items",
        "billing_state_observations",
    )
    statement_count = 0

    def count_purchase_reads(
        _conn: object, _cursor: object, sql: str, _parameters: object, _context: object, _executemany: bool
    ) -> None:
        nonlocal statement_count
        if any(table in sql for table in purchase_tables):
            statement_count += 1

    event.listen(migrated_database, "before_cursor_execute", count_purchase_reads)
    try:
        first_page, cursor = list_account_purchases(factory, config, TOKEN, after=None, limit=1)
        single_count = statement_count
        statement_count = 0
        both, next_cursor = list_account_purchases(factory, config, TOKEN, after=None, limit=2)
        batch_count = statement_count
    finally:
        event.remove(migrated_database, "before_cursor_execute", count_purchase_reads)
    assert len(both) == 2 and {row.id: row.one_time_payment_ready for row in both} == ready_by_purchase
    assert first_page == both[:1] and cursor == both[0].id and next_cursor is None
    assert (single_count, batch_count) == (2, 2)


@pytest.mark.parametrize(
    "scenario",
    [
        "deadline",
        "first_allowance_pending",
        "first_allowance_pending_after_end",
        "completed_deadline",
        "price_before_create",
        "price_before_widget",
        "payment_during_widget_reopen",
        "payment_during_widget_client_user",
        "refund_at_widget_reopen",
        "missing_catalog_link",
        "unsellable_before_widget",
        "disabled_metric",
        "short",
        "foreign_currency_payment",
        "returned",
        "closed_returned",
        "closed_unfunded",
        "closed_unfunded_during_recovery",
        "refund_during_create_admission",
        "replacement_before_assignment",
        "replacement_before_binding",
        "replacement_refund_before_binding",
        "refund_before_assignment",
        "refund_during_assignment_admission",
        "refund_during_final_funding_read",
        "refund_at_create_deadline",
        "refund_during_deadline_escalation",
        "deadline_after_payment_review",
        "lost_bind_lease",
        "late_blank_deadline_during_bind",
        "price_before_assignment",
        "price_before_assignment_without_saved_funding",
        "price_before_assignment_then_deadline",
        "price_at_create_deadline",
        "price_unsupported",
        "scope",
        "scope_at_deadline",
        "scope_without_period",
        "cancel",
        "cancel_before_dispatch",
        "cancel_at_connect",
        "cancel_after_dispatch",
        "uncertain_assignment",
        "cancel_subscription_before_dispatch",
        "refund_after_unsent_create",
        "unsent_funding_scale",
        "unsent_funding_identity_changed",
        "cancel_subscription_during_claim",
        "missing_at_deadline",
        "expired_before_discovery",
        "expired_during_discovery",
        "expired_during_unrecorded_bind",
        "published_product_name",
        "retained_account",
        "worker_customer_conflict",
        "funded_inventory_conflict",
        "cancel_expired_lease",
        "late_blank_point_delay",
        "late_blank_readback_expired",
        "late_blank_legacy_reservation",
        "late_blank_terminal_history",
        "closed_operator_binding",
        "blocked_operator_binding",
        "late_blank_buyer",
        "late_blank_operator",
        "late_blank_empty_reread",
        "late_blank_worker_empty_before_assignment",
        "late_blank_worker_empty_after_assignment",
        "cancel_agreement_before_dispatch",
        "rollback_after_publication",
        "rollback_after_acceptance",
    ],
)
async def test_one_time_provisioning_recovers_or_parks(
    scenario: str,
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.integrations.lbx.current_offer.utc_now", lambda: datetime.combine(DAY, time(10), UTC))
    factory = postgres_session_factory
    seed(factory)
    transport = CheckoutTransport()
    transport.pool = migrated_database.pool
    config = step1_settings(
        lbx_base_url="https://043.lbxbilling.ru", kernel_mock_enabled=False, billing_worker_enabled=True
    )
    manifest = configured_manifest()
    if scenario == "disabled_metric":
        config = config.model_copy(update={"backend_consumers": (backend_consumer(), second_consumer())})

    def read_manifest(request: httpx.Request) -> httpx.Response:
        if config.backend_consumers:
            assert request.url.host == "kernel.example.test"
        return httpx.Response(200, json=manifest)

    kernel = httpx.MockTransport(read_manifest)
    if scenario == "retained_account":
        from app.models import ExternalBillingCustomerBindingState, User

        with factory() as db:
            db.add(
                ExternalBillingCustomer(
                    customer_id=uuid4(),
                    external_billing_account_id=config.lbx_legacy_credential_scope,
                    user_id=db.scalar(select(User.id)),
                    provider_origin=config.lbx_provider_origin,
                    billing_customer_key="retained-customer-key",
                    binding_state=ExternalBillingCustomerBindingState.UNBOUND,
                )
            )
            db.commit()
    lbx = httpx.MockTransport(transport.respond)
    selection = link_selection(offer_kind="one_time", product_name="Proposal Assistant")
    evaluation = await fresh_link_evaluation(
        config,
        selection=selection,
        principal="os-euid:29001",
        technical_offer=technical_offer().model_copy(
            update={"quantity_mode": TechnicalQuantityMode.FIXED_PER_PURCHASE}
        ),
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

    def check_rollback_guard(db: Session) -> None:
        migration = import_module("apps.api.alembic.versions.20261207_0015_one_time_allowances")

        def unexpected_ddl(*args: Any, **kwargs: Any) -> None:
            pytest.fail("Downgrade reached schema changes with retained one-time terms")

        with monkeypatch.context() as guard:
            guard.setattr(migration, "op", SimpleNamespace(get_bind=db.connection, drop_index=unexpected_ddl))
            with pytest.raises(RuntimeError, match="Retain the one-time purchase schema"):
                migration.downgrade()

    if scenario == "rollback_after_publication":
        with factory() as db:
            check_rollback_guard(db)
        return

    async with source_resources(config, kernel_transport=kernel, lbx_transport=lbx) as sources:
        link, offer, documents, terms = await purchases.review_purchase(
            sources, config, factory=factory, token=TOKEN, product_id="proposal_ai"
        )
        purchase = await purchases.confirm_purchase(
            sources,
            config,
            factory=factory,
            token=TOKEN,
            key="one-time",
            meaning=reviewed_meaning("proposal_ai", link.mapping_revision_id, offer.fingerprint, documents, terms),
        )
        if scenario == "published_product_name":
            from app.domains.purchases.router import present_purchase, present_review

            def reviewed_name() -> str | None:
                return present_review(
                    link.document.selection, link.mapping_revision_id, offer, documents, terms
                ).terms.product_name

            assert reviewed_name() == "Proposal Assistant"
            renamed = await fresh_link_evaluation(
                config,
                selection=selection.model_copy(update={"product_name": "Proposal Studio"}),
                principal="os-euid:29001",
                technical_offer=evaluation.document.technical_offer,
                kernel_transport=kernel,
                lbx_transport=lbx,
            )
            publish_product_link(
                factory,
                evaluation=renamed.document,
                expected_previous_revision=1,
                deadline=renamed.deadline,
                lock_timeout_seconds=1,
                provider_origin=config.lbx_provider_origin,
            )
            link, offer, documents, terms = await purchases.review_purchase(
                sources, config, factory=factory, token=TOKEN, product_id="proposal_ai"
            )
            assert reviewed_name() == "Proposal Studio"
            historical = service.read_purchase(factory, purchase.user_id, purchase.id)
            assert present_purchase(historical).accepted.terms.product_name == "Proposal Assistant"
            return
        if scenario == "rollback_after_acceptance":
            assert purchase.state == "created"
            with factory() as db:
                # Hide the publication only on this connection. The saved
                # acceptance must block rollback independently of that row.
                db.execute(
                    text("CREATE TEMP TABLE commercial_mapping_revisions (mapping_document jsonb) ON COMMIT DROP")
                )
                check_rollback_guard(db)
            return
        if scenario == "cancel_agreement_before_dispatch":
            await bootstrap_account(sources, config, factory=factory, token=TOKEN)
            run = PreflightBudget.run

            async def cancel_agreement_send(
                budget: PreflightBudget,
                source: Callable[[], Awaitable[Any]],
                *,
                on_schedule: Callable[[asyncio.Task[Any]], None] | None = None,
            ) -> Any:
                if on_schedule is not None:
                    caller = asyncio.current_task()
                    assert caller is not None

                    def stop() -> None:
                        budget.limit_deadline(monotonic(), max_cleanup_seconds=0)
                        caller.cancel()

                    asyncio.get_running_loop().call_soon(stop)
                return await run(budget, source, on_schedule=on_schedule)

            with monkeypatch.context() as interrupted:
                interrupted.setattr(PreflightBudget, "run", cancel_agreement_send)
                with pytest.raises(asyncio.CancelledError) as cancelled:
                    await purchases.advance_purchase(
                        sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id
                    )
                assert type(cancelled.value) is asyncio.CancelledError
            assert transport.creates("/agreements") == 0
            saved = service.read_purchase(factory, purchase.user_id, purchase.id)
            agreement = next(item for item in saved.operations if item.kind == ExternalCreateOperationKind.AGREEMENT)
            assert agreement.state == ExternalCreateOperationState.PROVEN_NOT_SENT
            retried = await purchases.advance_purchase(
                sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id
            )
            assert retried.one_time_payment_ready and transport.creates("/agreements") == 1
            return
        closed_during_recovery = scenario == "closed_unfunded_during_recovery"
        closed_unfunded = scenario == "closed_unfunded" or closed_during_recovery
        if closed_during_recovery:

            def lose_agreement_receipt(request: httpx.Request) -> httpx.Response:
                response = transport.respond(request)
                if request.method == "POST" and request.url.path.endswith("/agreements"):
                    return transport.response({}, status=500)
                return response

            with monkeypatch.context() as lost:
                lost.setattr(lbx, "handler", lose_agreement_receipt)
                uncertain = await purchases.advance_purchase(
                    sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id
                )
            agreement = next(op for op in uncertain.operations if op.kind == ExternalCreateOperationKind.AGREEMENT)
            assert transport.creates("/agreements") == 1 and agreement.bound_id is None
            closed = DAY + timedelta(days=1)
            monkeypatch.setattr(
                "app.integrations.lbx.current_offer.utc_now", lambda: datetime.combine(closed, time(13), UTC)
            )
            transport.agreements[0]["close_date"] = closed.isoformat()
            transport.funding = "empty"
        purchase = await purchases.advance_purchase(
            sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id
        )
        if closed_during_recovery:
            agreement = next(op for op in purchase.operations if op.kind == ExternalCreateOperationKind.AGREEMENT)
            assert agreement.agreement_closed and not purchase.one_time_payment_ready
        if scenario == "retained_account":
            assert purchase.account_id == config.lbx_legacy_credential_scope != config.lbx_external_billing_account_id

        price_with_deadline = scenario in {"price_before_assignment_then_deadline", "price_at_create_deadline"}

        def closed_checkout_request(reviewed: Purchase) -> ResolutionRequest:
            evidence = inspect_evidence(factory, config, reviewed.user_id, reviewed.id)
            if price_with_deadline or scenario in {
                "refund_during_deadline_escalation",
                "deadline_after_payment_review",
            }:
                review_reason = (
                    "accepted_terms_changed_after_preparation" if price_with_deadline else "one_time_payment_review"
                )
                assert {case["reason"] for case in evidence["reviews"] if case["state"] == "open"} == {
                    review_reason,
                    "external_create_outcome_unknown:subscription",
                }
                evidence["reviews"] = [case for case in evidence["reviews"] if case["reason"] == review_reason]
            return ResolutionRequest.model_validate(
                resolution_request(reviewed, evidence, bind=True).model_dump()
                | {"resolution": "release-closed-agreement"}
            )

        async def assert_mismatched_refund_held(reviewed: Purchase) -> None:
            assert reviewed.reason == "one_time_payment_review"
            transport.agreements[0]["close_date"] = DAY.isoformat()
            with pytest.raises(BillingRefused, match="billing_review_proof_incomplete"):
                await resolve_review(
                    sources,
                    config,
                    factory=factory,
                    request=closed_checkout_request(reviewed),
                    principal="os-euid:29001",
                )
            assert service.read_purchase(factory, reviewed.user_id, reviewed.id).held

        async def release_confirmed(reviewed: Purchase, *, expected_price: Decimal = AMOUNT) -> None:
            request = closed_checkout_request(reviewed)

            async def resolve() -> dict:
                return await resolve_review(
                    sources, config, factory=factory, request=request, principal="os-euid:29001"
                )

            if scenario != "closed_returned" and not closed_unfunded:
                with pytest.raises(BillingRefused, match="billing_review_proof_incomplete"):
                    await resolve()
                transport.agreements[0]["close_date"] = DAY.isoformat()
            if closed_unfunded:
                transport.funding = "pending"
            if transport.funding != "returned":
                with pytest.raises(BillingRefused, match="billing_review_proof_incomplete"):
                    await resolve()
            assert service.read_purchase(factory, reviewed.user_id, reviewed.id).held
            if reviewed.reason == "one_time_payment_review" or transport.subscriptions:
                transport.funding = "empty"  # A missing historical payment does not prove its return.
                with pytest.raises(BillingRefused, match="billing_review_proof_incomplete"):
                    await resolve()
                transport.funding = "returned"
                transport.returned_amount = Decimal(1)
                with pytest.raises(BillingRefused, match="billing_review_proof_incomplete"):
                    await resolve()
                assert service.read_purchase(factory, reviewed.user_id, reviewed.id).held
                transport.returned_amount = Decimal(9) if scenario == "short" else AMOUNT
                with monkeypatch.context() as different_payment:
                    different_payment.setattr(transport, "payment_id", transport.payment_id + 1)
                    with pytest.raises(BillingRefused, match="billing_review_proof_incomplete"):
                        await resolve()
                if transport.subscriptions:
                    with monkeypatch.context() as wrong_terms:
                        wrong_terms.setitem(transport.subscriptions[0], "period_id", 902)
                        with pytest.raises(BillingRefused):
                            await resolve()
                    client = sources.require_lbx()
                    discover = client.discover_subscriptions

                    async def missing_from_customer(**kwargs: Any) -> list:
                        return await discover(**kwargs) if kwargs.get("agreement_id") is not None else []

                    with monkeypatch.context() as incomplete:
                        incomplete.setattr(client, "discover_subscriptions", missing_from_customer)
                        with pytest.raises(BillingRefused, match="billing_review_proof_incomplete"):
                            await resolve()
            else:
                transport.funding = "empty"
            assert (await resolve())["outcome"] == "resolved"
            assert (await resolve())["outcome"] == "already_resolved"
            released = service.read_purchase(factory, reviewed.user_id, reviewed.id)
            assert not released.held and released.state == "resolved_no_external_effect"
            assert released.accepted == reviewed.accepted
            assert transport.creates("/subscriptions") == int(bool(transport.subscriptions))
            assert transport.assignment_count == 0
            if transport.subscriptions:
                original = next(op for op in released.operations if op.kind == ExternalCreateOperationKind.SUBSCRIPTION)
                assert original.state == ExternalCreateOperationState.BOUND
                assert original.bound_id == str(transport.subscription_id)
            with factory() as db:
                case = db.get(ManualReviewCase, request.case_id)
                assert case.resolved_by_principal == "os-euid:29001"
                assert all(row.case_state == "resolved" for row in db.scalars(select(ManualReviewCase)))
                proof = case.resolution_document["proof"]
                assert proof["agreement_id"] == str(transport.agreement_id)
                expected_returns = (
                    [{"payment_id": transport.payment_id, "amount": str(transport.returned_amount), "currency": "RUB"}]
                    if transport.funding == "returned"
                    else []
                )
                assert proof["returned_payments"] == expected_returns
                assert db.scalars(select(ExternalSubscription)).first() is None
                assert db.scalars(select(PurchasedAllowance)).first() is None
            link, offer, documents, terms = await purchases.review_purchase(
                sources, config, factory=factory, token=TOKEN, product_id="proposal_ai"
            )
            fresh = await purchases.confirm_purchase(
                sources,
                config,
                factory=factory,
                token=TOKEN,
                key="new-consent",
                meaning=reviewed_meaning("proposal_ai", link.mapping_revision_id, offer.fingerprint, documents, terms),
            )
            assert fresh.id != reviewed.id and fresh.held
            assert fresh.state == "created" and fresh.accepted.offer.one_time_amount == expected_price
            assert (await resolve())["outcome"] == "already_resolved"
            assert service.read_purchase(factory, reviewed.user_id, fresh.id).held

        if scenario == "disabled_metric":
            metric = next(row for row in manifest["usage_metrics"] if row["metric_key"] == "proposal_ai.generations")
            metric["enabled"] = False
            resign(manifest)
            with pytest.raises(BillingRefused, match="purchase_technical_terms_unavailable"):
                await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
            metric["enabled"] = True
            resign(manifest)
        if scenario in {"price_before_widget", "unsellable_before_widget"}:
            with monkeypatch.context() as incomplete:
                incomplete.setitem(transport.offer.bodies, "prices", b"{}")
                with pytest.raises(BillingRefused, match="purchase_offer_unavailable"):
                    await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
            assert service.read_purchase(factory, purchase.user_id, purchase.id).one_time_payment_ready
            price = 11 if scenario == "price_before_widget" else 0
            for name in ("services", "prices"):
                transport.offer.replace(name, '"price":10', f'"price":{price}')
            with pytest.raises(BillingRefused, match="purchase_terms_changed_after_preparation"):
                await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
            saved = service.read_purchase(factory, purchase.user_id, purchase.id)
            assert saved.state == "manual_review" and saved.held and not saved.one_time_payment_ready
            assert saved.reason == "purchase_terms_changed_after_preparation" and saved.accepted == purchase.accepted
            with factory() as db:
                case = db.scalars(select(ManualReviewCase)).one()
                assert case.reason_code == "accepted_terms_changed_after_preparation" and case.case_state == "open"
            with pytest.raises(BillingRefused, match="purchase_not_prepared"):
                await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
            assert transport.creates("/agreements") == 1 and transport.creates("/subscriptions") == 0
            assert transport.assignment_count == 0
            if scenario == "price_before_widget":
                await release_confirmed(saved, expected_price=Decimal(price))
            return
        if not closed_during_recovery:
            await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
        if scenario in {"payment_during_widget_reopen", "payment_during_widget_client_user"}:
            respond = transport.respond
            payment_post_path = (
                "/client/user" if scenario == "payment_during_widget_client_user" else "/payment_methods"
            )

            def post_payment_during_reopen(request: httpx.Request) -> httpx.Response:
                response = respond(request)
                if request.url.path.endswith(payment_post_path):
                    transport.funding = "credited"
                return response

            with monkeypatch.context() as racing:
                racing.setattr(lbx, "handler", post_payment_during_reopen)
                with pytest.raises(BillingRefused, match="purchase_pending") as refused:
                    await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
            assert refused.value.code == "purchase_pending" and refused.value.status == 409
            assert transport.funding == "credited"
            assert transport.creates("/subscriptions") == transport.assignment_count == 0
            return
        if scenario == "missing_catalog_link":
            with monkeypatch.context() as incomplete:
                incomplete.setitem(
                    transport.offer.bodies,
                    "services",
                    transport.offer.bodies["services"].replace(b'"catalog_service_id":1201,', b""),
                )
                with pytest.raises(BillingRefused, match="purchase_offer_unavailable"):
                    await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
            assert service.read_purchase(factory, purchase.user_id, purchase.id).one_time_payment_ready
            await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
            return
        transport.funding = "credited"
        op = next(op for op in purchase.operations if op.kind == ExternalCreateOperationKind.SUBSCRIPTION)

        async def manual_ticks(self: BillingWorker) -> None:
            # Drive the real worker's individual claims and deadlines from this test.
            pass

        monkeypatch.setattr(BillingWorker, "start", manual_ticks)
        async with billing_worker_resources(config, factory=factory, transport=lbx, kernel_transport=kernel) as worker:
            assert worker is not None

            async def tick() -> None:
                with factory() as db:
                    job = db.get(BillingWorkItem, op.id)
                    job.next_attempt_at = datetime.now(UTC) - timedelta(days=1)
                    db.commit()
                assert await worker.tick(WorkLane.NORMAL)

            def set_create_deadline_past() -> None:
                with factory() as db:
                    deadline = datetime.now(UTC) - timedelta(minutes=1)
                    for job in db.scalars(select(BillingWorkItem).where(BillingWorkItem.scope_reference == str(op.id))):
                        if job.work_kind == BillingWorkKind.EXTERNAL_CREATE_RECOVERY:
                            job.active_recovery_deadline_at = deadline
                        elif job.work_kind == BillingWorkKind.EXTERNAL_CREATE_DEADLINE:
                            job.next_attempt_at = deadline
                    db.commit()

            async def expire_create() -> None:
                set_create_deadline_past()
                assert await worker.tick(WorkLane.LOCAL)
                assert service.read_purchase(factory, purchase.user_id, purchase.id).state == "manual_review"

            if scenario in {"first_allowance_pending", "first_allowance_pending_after_end"}:
                for _ in range(3):
                    await tick()
                assert service.read_purchase(factory, purchase.user_id, purchase.id).state == "linked"
                paid = read_paid_access(factory, config, TOKEN)
                assert not paid.document.grants and not paid.document.allowances
                assert len(paid.products) == 1
                assert paid.products[0].status == ProductPaidStatus.UNAVAILABLE
                assert paid.products[0].activation_check == ActivationCheckStatus.CHECKING
                if scenario == "first_allowance_pending_after_end":
                    transport.subscriptions[0].update(state=3, subscription_end_date="2026-12-04 09:00:00")
                await reconcile_subscription(
                    sources.require_lbx(),
                    sources.billing,
                    config,
                    factory=factory,
                    subscription_id=service.linked_subscription_id(factory, purchase),
                )
                paid = read_paid_access(factory, config, TOKEN)
                assert not paid.document.grants and not paid.document.allowances
                assert paid.products[0].status == ProductPaidStatus.UNAVAILABLE
                assert paid.products[0].activation_check == ActivationCheckStatus.CHECKING
                return

            if scenario == "expired_during_unrecorded_bind":
                await tick()
                # A late point already carries an assignment. Binding uses the same discovery window.
                transport.respond(
                    httpx.Request(
                        "POST",
                        f"https://043.lbxbilling.ru/api/rest/v1/one_time_services/{transport.instance_id}",
                        json={
                            "tariff_id": transport.tariff_id,
                            "tariff_service_id": 1001,
                            "multiplicator": 1,
                            "service_start_date": DAY.isoformat(),
                        },
                    )
                )
                bind = financial.bind_financial
                attempted = False

                def expire_then_bind(*args: Any, **kwargs: Any) -> bool:
                    nonlocal attempted
                    attempted = True
                    set_create_deadline_past()
                    return bind(*args, **kwargs)

                monkeypatch.setattr(financial, "bind_financial", expire_then_bind)
                await tick()
                assert attempted
                with factory() as session:
                    assert session.scalar(select(ExternalSubscription)) is None
                    assert session.get(BillingWorkItem, op.id).work_state == BillingWorkState.PAUSED
                return
            if scenario in {"expired_before_discovery", "expired_during_discovery"}:
                await tick()  # The subscription exists remotely, but CREATE returned no receipt.
                find_original = one_time_purchase.find_original_subscription
                discoveries = 0

                async def find_then_expire(*args: Any, **kwargs: Any) -> Any:
                    nonlocal discoveries
                    discoveries += 1
                    point = await find_original(*args, **kwargs)
                    assert point is not None and point.services == []
                    if scenario == "expired_during_discovery":
                        set_create_deadline_past()
                    return point

                if scenario == "expired_before_discovery":
                    set_create_deadline_past()
                monkeypatch.setattr(one_time_purchase, "find_original_subscription", find_then_expire)
                await tick()  # NORMAL runs before the LOCAL deadline worker.
                assert transport.creates("/subscriptions") == 1 and transport.assignment_count == 0
                assert discoveries == int(scenario == "expired_during_discovery")
                saved = service.read_purchase(factory, purchase.user_id, purchase.id)
                sub = next(item for item in saved.operations if item.id == op.id)
                assert sub.candidate_id is None and sub.bound_id is None and saved.held
                await expire_create()
                return
            if scenario == "disabled_metric":
                metric = next(
                    row for row in manifest["usage_metrics"] if row["metric_key"] == "proposal_ai.generations"
                )
                for already_created in (False, True):
                    metric["enabled"] = False
                    resign(manifest)
                    for _ in range(2):
                        await tick()
                        assert transport.creates("/subscriptions") == int(already_created)
                        assert transport.assignment_count == 0
                    saved = service.read_purchase(factory, purchase.user_id, purchase.id)
                    assert saved.held and saved.accepted == purchase.accepted and saved.state != "manual_review"
                    metric["enabled"] = True
                    resign(manifest)
                    await tick()
                    assert transport.creates("/subscriptions") == 1
                    assert transport.assignment_count == int(already_created)
                # LBX accepted the assignment but lost the acknowledgement. Recover by reads
                # even if the metric disappears again after the charge.
                metric["enabled"] = False
                resign(manifest)
                await tick()
                assert service.read_purchase(factory, purchase.user_id, purchase.id).state == "linked"
                assert transport.creates("/subscriptions") == transport.assignment_count == 1
                return
            if scenario == "refund_at_widget_reopen":
                transport.funding = "returned"
                with pytest.raises(BillingRefused, match="purchase_pending"):
                    await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
                transport.funding = "credited"  # The worker reads the old credit.
                await tick()
                assert transport.creates("/subscriptions") == 0
                reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                assert reviewed.reason == "one_time_payment_review"
                transport.funding = "returned"
                await release_confirmed(reviewed)
                return
            if scenario == "closed_unfunded":
                closed = DAY + timedelta(days=1)
                monkeypatch.setattr(
                    "app.integrations.lbx.current_offer.utc_now", lambda: datetime.combine(closed, time(13), UTC)
                )
                transport.agreements[0]["close_date"] = closed.isoformat()
            if closed_unfunded:
                transport.funding = "empty"
                with factory() as db:
                    assert db.get(BillingWorkItem, op.id) is not None
                await tick()
                reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                assert reviewed.held and reviewed.state == "manual_review"
                assert transport.creates("/subscriptions") == 0
                await release_confirmed(reviewed)
                return
            if scenario == "refund_during_create_admission":
                collect = purchase_inventory.collect_inventory
                respond = transport.respond

                async def return_during_inventory(*args: Any, **kwargs: Any) -> Any:
                    result = await collect(*args, **kwargs)
                    transport.funding = "returned"
                    return result

                def reject_unfunded_create(request: httpx.Request) -> httpx.Response:
                    if request.method == "POST" and request.url.path.endswith("/subscriptions"):
                        transport.requests.append(request)
                        return transport.response({}, status=500)
                    return respond(request)

                with monkeypatch.context() as racing:
                    racing.setattr(purchase_inventory, "collect_inventory", return_during_inventory)
                    racing.setattr(lbx, "handler", reject_unfunded_create)
                    await tick()
                assert transport.creates("/subscriptions") == 0
                reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                assert reviewed.reason == "one_time_payment_review"
                await release_confirmed(reviewed)
                return
            if scenario in {
                "replacement_before_assignment",
                "replacement_before_binding",
                "replacement_refund_before_binding",
            }:
                await tick()
                before_assignment = scenario == "replacement_before_assignment"
                if not before_assignment:
                    await tick()
                transport.payment_id += 1
                if scenario == "replacement_refund_before_binding":
                    transport.funding = "reversed"
                await tick()
                assert transport.creates("/subscriptions") == 1
                assert transport.assignment_count == (0 if before_assignment else 1)
                reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                assert reviewed.held and reviewed.state == "manual_review"
                with factory() as db:
                    assert db.scalar(select(ExternalSubscription)) is None
                    assert db.scalar(select(PurchasedAllowance)) is None
                    assert (
                        db.scalar(
                            select(BillingStateObservation).where(
                                BillingStateObservation.evidence_schema_version == "original-one-time-refund:v1"
                            )
                        )
                        is None
                    )
                return
            if scenario in {"short", "returned", "closed_returned"}:
                transport.funding = "returned" if scenario == "closed_returned" else scenario
                if scenario == "closed_returned":
                    transport.agreements[0]["close_date"] = DAY.isoformat()
                await tick()
                reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                assert reviewed.held and reviewed.state == "manual_review" and not reviewed.one_time_payment_ready
                assert reviewed.reason == "one_time_payment_review"
                await release_confirmed(reviewed)
                return
            if scenario == "foreign_currency_payment":
                transport.payment_currency = "USD"
                await tick()
                reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                transport.funding, transport.payment_currency = "returned", "RUB"
                await assert_mismatched_refund_held(reviewed)
                return
            if scenario in {
                "refund_before_assignment",
                "refund_during_assignment_admission",
                "refund_during_final_funding_read",
                "refund_at_create_deadline",
                "refund_during_deadline_escalation",
                "deadline_after_payment_review",
            }:
                await tick()
                assert transport.creates("/subscriptions") == 1 and transport.assignment_count == 0
                if scenario not in {"refund_during_assignment_admission", "refund_during_final_funding_read"}:
                    transport.funding = "returned"
                if scenario == "refund_at_create_deadline":
                    await expire_create()
                else:
                    if scenario == "refund_during_deadline_escalation":
                        read_ledger = one_time_purchase.read_ledger

                        async def expire_after_read(*args: Any, **kwargs: Any) -> Any:
                            result = await read_ledger(*args, **kwargs)
                            await expire_create()
                            return result

                        with monkeypatch.context() as racing:
                            racing.setattr(one_time_purchase, "read_ledger", expire_after_read)
                            await tick()
                    elif scenario == "refund_during_assignment_admission":
                        verify_offer = one_time_purchase.verify_one_time_offer

                        async def return_payment_after_offer_check(*args: Any, **kwargs: Any) -> None:
                            await verify_offer(*args, **kwargs)
                            transport.funding = "returned"

                        with monkeypatch.context() as racing:
                            racing.setattr(one_time_purchase, "verify_one_time_offer", return_payment_after_offer_check)
                            await tick()
                        assert transport.assignment_count == 0
                    elif scenario == "refund_during_final_funding_read":
                        respond = transport.respond
                        method_reads = 0

                        def refund_after_movements(request: httpx.Request) -> httpx.Response:
                            nonlocal method_reads
                            if request.url.path.endswith("/payment_methods"):
                                method_reads += 1
                                if method_reads == 2:
                                    # The final ledger already returned the posted payment and its movement.
                                    transport.funding = "returned"
                            return respond(request)

                        with monkeypatch.context() as racing:
                            racing.setattr(lbx, "handler", refund_after_movements)
                            await tick()
                        assert method_reads == 2 and transport.assignment_count == 0
                        with factory() as db:
                            assert "assignment" not in db.get(BillingWorkItem, op.id).payload_document
                        await tick()
                    else:
                        await tick()
                    reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                    assert reviewed.reason == "one_time_payment_review" and reviewed.held
                    if scenario == "deadline_after_payment_review":
                        await expire_create()
                    transport.funding = "credited"  # A stale read cannot reauthorize assignment.
                    await purchases.advance_purchase(
                        sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id
                    )
                    await worker.tick(WorkLane.NORMAL)
                    assert transport.assignment_count == 0
                    transport.funding = "returned"
                reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                await release_confirmed(reviewed)
                return
            if scenario == "lost_bind_lease":
                await tick()
                await tick()
                bind = financial.bind_financial

                def transfer_then_bind(*args: Any, **kwargs: Any) -> bool:
                    with factory() as db:
                        db.get(BillingWorkItem, op.id).lease_owner = "replacement"
                        db.commit()
                    return bind(*args, **kwargs)

                with monkeypatch.context() as racing:
                    racing.setattr(financial, "bind_financial", transfer_then_bind)
                    with pytest.raises(BillingRefused, match="billing_work_stale"):
                        await tick()
                with factory() as db:
                    assert db.get(BillingWorkItem, op.id).lease_owner == "replacement"
                    assert db.scalar(select(ExternalSubscription)) is None
                return
            if scenario == "retained_account":
                for _ in range(3):
                    await tick()
                assert service.read_purchase(factory, purchase.user_id, purchase.id).state == "linked"
                return
            if scenario == "worker_customer_conflict":
                transport.customer["outer_id"] = "changed-key"
                await tick()
                with factory() as db:
                    assert db.get(ExternalBillingCustomer, purchase.customer_id).binding_state == "identity_conflict"
                assert transport.creates("/subscriptions") == 0
                return
            if scenario == "funded_inventory_conflict":
                transport.agreements.append(transport.agreements[0] | {"agreement_id": 602})
                transport.subscriptions.append(
                    {
                        "subscription_id": 601,
                        "agreement_id": 602,
                        "tariff_id": transport.tariff_id,
                        "period_id": 901,
                        "outer_id": "another-purchase",
                        "state": 2,
                        "current_blocking": 0,
                    }
                )
                await tick()
                assert transport.creates("/subscriptions") == 0
                assert service.read_purchase(factory, purchase.user_id, purchase.id).state == "manual_review"
                return
            if scenario in {"closed_operator_binding", "blocked_operator_binding"}:
                await tick()
                await tick()
                assert transport.funding == "settled"
                await expire_create()
                if scenario == "closed_operator_binding":
                    closed = DAY + timedelta(days=1)
                    monkeypatch.setattr(
                        "app.integrations.lbx.current_offer.utc_now", lambda: datetime.combine(closed, time(13), UTC)
                    )
                    transport.agreements[0]["close_date"] = closed.isoformat()
                    transport.subscriptions[0].update(state=3, subscription_end_date=closed.isoformat())
                else:
                    transport.subscriptions[0]["current_blocking"] = 3
                reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                request = resolution_request(
                    reviewed, inspect_evidence(factory, config, reviewed.user_id, reviewed.id), bind=True
                )
                result = await resolve_review(
                    sources, config, factory=factory, request=request, principal="os-euid:29001"
                )
                assert result["outcome"] == "resolved"
                replay = await resolve_review(
                    sources, config, factory=factory, request=request, principal="os-euid:29001"
                )
                assert replay["outcome"] == "already_resolved"
                linked = service.read_purchase(factory, purchase.user_id, purchase.id)
                assert linked.state == "linked"
                await reconcile_subscription(
                    sources.require_lbx(),
                    sources.billing,
                    config,
                    factory=factory,
                    subscription_id=service.linked_subscription_id(factory, linked),
                )
                with factory() as db:
                    sub = db.scalars(select(ExternalSubscription)).one()
                    lifecycle = "ended" if scenario == "closed_operator_binding" else "active"
                    assert sub.lifecycle_status == lifecycle and sub.financial_access_status == "blocked"
                    assert db.scalar(select(PurchasedAllowance)) is None
                    state = read_committed_state(
                        db, purchase.user_id, config.instance_tenant_id, config.instance_region
                    )
                    assert not state.document.grants and not state.document.allowances
                assert transport.assignment_count == transport.creates("/subscriptions") == 1
                return
            if scenario.startswith("late_blank_"):
                transport.hide.add("/subscriptions")
                await tick()
                await expire_create()
                transport.hide.remove("/subscriptions")
                assert transport.creates("/subscriptions") == 1 and transport.assignment_count == 0
                paused = service.read_purchase(factory, purchase.user_id, purchase.id)
                customer = service.customer_for_purchase(factory, config, paused)
                if scenario in {"late_blank_operator", "late_blank_terminal_history"}:
                    transport.subscriptions.append(
                        transport.subscriptions[0]
                        | {"subscription_id": transport.subscription_id + 1, "outer_id": "other"}
                    )
                if scenario == "late_blank_terminal_history":
                    for item in transport.subscriptions:
                        item.update(state=3, subscription_end_date=DAY.isoformat())
                async with sources.billing.operation(bound_scope=False) as budget:
                    inventory = await purchase_inventory.collect_inventory(
                        sources.require_lbx(),
                        sources.billing,
                        config,
                        factory=factory,
                        customer=customer,
                        budget=budget,
                    )
                with factory() as db:
                    assert db.get(BillingWorkItem, op.id).work_state == BillingWorkState.PAUSED
                assert transport.assignment_count == 0
                if scenario == "late_blank_terminal_history":
                    assert inventory.complete and not inventory.pending and not inventory.conflicts
                    assert {item.identity: item.conclusion for item in inventory.products[0].candidates} == {
                        str(transport.subscription_id): "ineligible",
                        str(transport.subscription_id + 1): "ineligible",
                    }
                    return
                assert not inventory.complete and not inventory.conflicts
                if scenario == "late_blank_operator":
                    transport.subscriptions.pop()
                assert paused.reason == "purchase_outcome_unknown"
                paused_fence = next(item.fence for item in paused.operations if item.id == op.id)
                for attempt in range(2):
                    if scenario == "late_blank_empty_reread" and attempt == 1:
                        transport.hide.add("/subscriptions")
                    try:
                        if scenario == "late_blank_operator":
                            resumed = await purchase_recovery.recover_financial(
                                sources, config, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
                            )
                        else:
                            resumed = await purchases.advance_purchase(
                                sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id
                            )
                    finally:
                        transport.hide.discard("/subscriptions")
                    assert resumed.state == "manual_review"
                    if attempt == 0:
                        assert resumed.reason == "purchase_pending"
                assert transport.creates("/subscriptions") == 1 and transport.assignment_count == 0
                with factory() as db:
                    assert db.get(BillingWorkItem, op.id).work_state == BillingWorkState.PENDING
                    reasons = set(
                        db.scalars(
                            select(ManualReviewCase.reason_code).where(
                                ManualReviewCase.scope_reference == str(op.id), ManualReviewCase.case_state == "open"
                            )
                        )
                    )
                    assert reasons == {"external_create_outcome_unknown:subscription"}
                assert resumed.reason == "purchase_pending"
                assert next(item.fence for item in resumed.operations if item.id == op.id) == paused_fence
                blank = transport.subscriptions[0].copy()
                after_assignment = scenario in {
                    "late_blank_worker_empty_after_assignment",
                    "late_blank_point_delay",
                    "late_blank_readback_expired",
                    "late_blank_legacy_reservation",
                }
                if after_assignment:
                    await tick()
                    assert transport.assignment_count == 1
                if scenario.startswith("late_blank_worker_empty_"):
                    transport.hide.add("/subscriptions")
                    requests_before = len(transport.requests)
                    await tick()
                    transport.hide.remove("/subscriptions")
                    assert sum(
                        request.url.path.endswith("/payments") for request in transport.requests[requests_before:]
                    ) == int(not after_assignment)
                    with factory() as db:
                        job = db.get(BillingWorkItem, op.id)
                        assert job.work_state == BillingWorkState.PENDING
                        assert ("assignment" in job.payload_document) == after_assignment
                    assert service.read_purchase(factory, purchase.user_id, purchase.id).reason == "purchase_pending"
                    assert transport.assignment_count == int(after_assignment)
                if scenario in {
                    "late_blank_point_delay",
                    "late_blank_readback_expired",
                    "late_blank_legacy_reservation",
                }:
                    settled = transport.subscriptions[0]
                    transport.subscriptions[0] = blank
                    if scenario == "late_blank_legacy_reservation":
                        with factory() as db:
                            job = db.get(BillingWorkItem, op.id)
                            job.payload_document = {"assignment": job.payload_document["assignment"]}
                            job.active_recovery_deadline_at = None
                            db.commit()
                    if scenario == "late_blank_readback_expired":
                        with factory() as db:
                            db.get(BillingWorkItem, op.id).active_recovery_deadline_at = datetime.now(UTC) - timedelta(
                                seconds=1
                            )
                            db.commit()
                        transport.hide.add("/subscriptions")
                        await tick()
                        transport.hide.remove("/subscriptions")
                        with factory() as db:
                            job = db.get(BillingWorkItem, op.id)
                            assert job.work_state == BillingWorkState.PAUSED and "assignment" in job.payload_document
                        resumed = await purchases.advance_purchase(
                            sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id
                        )
                        assert resumed.reason == "purchase_pending"
                    await tick()
                    assert service.read_purchase(factory, purchase.user_id, purchase.id).reason == "purchase_pending"
                    transport.subscriptions[0] = settled
                if not after_assignment:
                    await tick()
                if scenario == "late_blank_deadline_during_bind":
                    bind = financial.bind_financial

                    def expire_then_bind(*args: Any, **kwargs: Any) -> bool:
                        with factory() as db:
                            db.get(BillingWorkItem, op.id).active_recovery_deadline_at = datetime.now(UTC) - timedelta(
                                seconds=1
                            )
                            db.commit()
                        return bind(*args, **kwargs)

                    with monkeypatch.context() as racing:
                        racing.setattr(financial, "bind_financial", expire_then_bind)
                        await tick()
                    with factory() as db:
                        assert db.get(BillingWorkItem, op.id).work_state == BillingWorkState.PAUSED
                        assert db.scalar(select(ExternalSubscription)) is None
                        assert db.scalars(select(ManualReviewCase)).one().case_state == "open"
                    return
                await tick()
                assert transport.creates("/subscriptions") == transport.assignment_count == 1
                assert service.read_purchase(factory, purchase.user_id, purchase.id).state == "linked"
                return
            if scenario in {
                "cancel_subscription_before_dispatch",
                "cancel_subscription_during_claim",
                "refund_after_unsent_create",
                "unsent_funding_scale",
                "unsent_funding_identity_changed",
            }:
                run = PreflightBudget.run
                db = worker.db

                async def cancel_before_send(
                    budget: PreflightBudget,
                    source: Callable[[], Awaitable[Any]],
                    *,
                    on_schedule: Callable[[asyncio.Task[Any]], None] | None = None,
                ) -> Any:
                    if on_schedule is not None:
                        waiter = asyncio.current_task()
                        assert waiter is not None

                        def interrupt() -> None:
                            budget.limit_deadline(monotonic(), max_cleanup_seconds=0)
                            waiter.cancel()

                        asyncio.get_running_loop().call_soon(interrupt)
                    return await run(budget, source, on_schedule=on_schedule)

                waiter = asyncio.current_task()
                assert waiter is not None

                async def cancel_during_claim(
                    lane: WorkLane, function: Callable[..., Any], *args: Any, **kwargs: Any
                ) -> Any:
                    result = await db(lane, function, *args, **kwargs)
                    if function is financial.claim_financial:
                        assert isinstance(result, FinancialOperation) and result.may_send
                        waiter.cancel()
                        await asyncio.sleep(0)
                    return result

                with monkeypatch.context() as interrupted:
                    if scenario != "cancel_subscription_during_claim":
                        interrupted.setattr(PreflightBudget, "run", cancel_before_send)
                        with pytest.raises(asyncio.CancelledError) as cancelled:
                            await tick()
                        assert type(cancelled.value) is asyncio.CancelledError
                    else:
                        interrupted.setattr(worker, "db", cancel_during_claim)
                        with pytest.raises(asyncio.CancelledError):
                            await tick()
                state = service.read_purchase(factory, purchase.user_id, purchase.id)
                assert next(item for item in state.operations if item.id == op.id).state == (
                    ExternalCreateOperationState.PROVEN_NOT_SENT
                )
                assert transport.creates("/subscriptions") == 0
                if scenario == "refund_after_unsent_create":
                    transport.returned_amount, transport.funding = Decimal(1), "returned"
                    await tick()
                    reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                    await assert_mismatched_refund_held(reviewed)
                    return
                transport.decimal_payment_amount = scenario == "unsent_funding_scale"
                if scenario == "unsent_funding_identity_changed":
                    transport.payment_id += 1
                with factory() as session:
                    initial_hint = session.get(ExternalCreateOperation, op.id).recovery_hint_document
                    assert initial_hint["funding"]["amount"] == "10"
                for _ in range(3):
                    await tick()
                with factory() as session:
                    assert session.get(ExternalCreateOperation, op.id).recovery_hint_document == initial_hint
                if scenario == "unsent_funding_identity_changed":
                    assert transport.creates("/subscriptions") == transport.assignment_count == 0
                    return
                assert transport.creates("/subscriptions") == transport.assignment_count == 1
                assert service.read_purchase(factory, purchase.user_id, purchase.id).state == "linked"
                return
            if scenario == "missing_at_deadline":
                transport.subscription_absent = True
                await tick()
                await expire_create()
                requests_at_deadline = len(transport.requests)
                with factory() as db:
                    job = db.get(BillingWorkItem, op.id)
                    assert job.work_state == BillingWorkState.PAUSED and job.lease_owner is None
                    job.work_state = BillingWorkState.COMPLETED  # Older workers used this state.
                    db.commit()
                repair_batch(factory, config)
                with factory() as db:
                    job = db.get(BillingWorkItem, op.id)
                    assert job.work_state == BillingWorkState.COMPLETED
                    job.work_state = BillingWorkState.PENDING  # Simulate a stale enrollment.
                    db.commit()
                await tick()
                with factory() as db:
                    assert db.get(BillingWorkItem, op.id).work_state == BillingWorkState.PAUSED
                assert len(transport.requests) == requests_at_deadline
                assert transport.creates("/subscriptions") == 1 and transport.assignment_count == 0
                reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                request = resolution_request(
                    reviewed, inspect_evidence(factory, config, reviewed.user_id, reviewed.id), bind=True
                )
                with pytest.raises(BillingRefused, match="billing_review_proof_incomplete"):
                    await resolve_review(sources, config, factory=factory, request=request, principal="os-euid:29001")
                assert transport.creates("/subscriptions") == 1
                return
            before_create = scenario in {"price_before_create", "price_unsupported"}
            changed_price = 0 if scenario == "price_unsupported" else 11
            transport.subscription_receipt = scenario in {"deadline", "completed_deadline", "scope_at_deadline"}
            if not before_create:
                with monkeypatch.context() as legacy:
                    if scenario == "price_before_assignment_without_saved_funding":
                        claim_financial = financial.claim_financial

                        def claim_without_funding(*args: Any, **kwargs: Any) -> FinancialOperation:
                            return claim_financial(*args, **(kwargs | {"funding": None}))

                        legacy.setattr(financial, "claim_financial", claim_without_funding)
                    await tick()
                assert transport.creates("/subscriptions") == 1 and transport.assignment_count == 0
            if scenario in {"deadline", "completed_deadline", "uncertain_assignment"}:
                if scenario == "uncertain_assignment":
                    transport.assignment_uncertain = True
                    await tick()
                    assert transport.assignment_count == 1 and transport.subscriptions[0]["services"] == []
                await expire_create()
                if scenario == "completed_deadline":
                    with factory() as db:
                        db.get(BillingWorkItem, op.id).work_state = BillingWorkState.COMPLETED
                        db.commit()
                    repair_batch(factory, config)
            elif scenario.startswith("price_"):
                for name in ("services", "prices"):
                    transport.offer.replace(name, '"price":10', f'"price":{changed_price}')
            elif scenario.startswith("scope"):
                if scenario == "scope_without_period":
                    transport.subscriptions[0].update(tariff_id=999, period_id=None)
                else:
                    transport.subscriptions[0]["period_id"] = 999
            if scenario in {"price_at_create_deadline", "scope_at_deadline"}:
                provision = one_time_purchase._provision

                async def deadline_before_review(*args: Any, **kwargs: Any) -> WorkAttemptOutcome:
                    try:
                        return await provision(*args, **kwargs)
                    except (LbxScopeMismatch, PurchaseRefused):
                        await expire_create()
                        raise

                monkeypatch.setattr(one_time_purchase, "_provision", deadline_before_review)
            if scenario in {"cancel", "cancel_expired_lease"}:
                delegate = worker.db

                old_claim = None
                takeover = None

                async def cancel_after_claim(lane, function, *args, **kwargs):
                    nonlocal old_claim, takeover
                    result = await delegate(lane, function, *args, **kwargs)
                    if function is claim_assignment:
                        assert result
                        if scenario == "cancel_expired_lease":
                            old_claim = args[1]
                            with factory() as session:
                                session.get(BillingWorkItem, op.id).lease_expires_at = datetime.now(UTC) - timedelta(
                                    seconds=1
                                )
                                session.commit()
                            takeover = work.claim_work(factory, config, WorkLane.NORMAL)
                            assert (
                                takeover is not None
                                and takeover.id == old_claim.id
                                and takeover.owner != old_claim.owner
                            )
                        raise asyncio.CancelledError
                    return result

                with monkeypatch.context() as interrupted:
                    interrupted.setattr(worker, "db", cancel_after_claim)
                    with pytest.raises(asyncio.CancelledError):
                        await tick()
                assert transport.assignment_count == 0
                if scenario == "cancel_expired_lease":
                    with factory() as db:
                        job = work.verify_claim(db, takeover)
                        assert "assignment" not in job.payload_document
                    one_time_purchase._finish(factory, takeover, done=False)
            elif scenario in {"cancel_before_dispatch", "cancel_at_connect", "cancel_after_dispatch"}:
                run = PreflightBudget.run
                before_dispatch = scenario == "cancel_before_dispatch"
                no_send = scenario != "cancel_after_dispatch"
                transport.assignment_connect_failed = scenario == "cancel_at_connect"
                transport.assignment_uncertain = not no_send

                async def expire_and_cancel(budget, source, *, on_schedule=None):
                    if on_schedule is None:
                        return await run(budget, source)
                    waiter = asyncio.current_task()
                    loop = asyncio.get_running_loop()

                    def cancel_before_send() -> None:
                        budget.limit_deadline(monotonic(), max_cleanup_seconds=0)
                        waiter.cancel()

                    def cancel_after_source_starts(task) -> None:
                        on_schedule(task)
                        # The source is already queued ahead of this cancellation.
                        loop.call_soon(waiter.cancel)

                    if before_dispatch:
                        # Run before the newly created source task checks its budget.
                        loop.call_soon(cancel_before_send)
                    return await run(
                        budget, source, on_schedule=on_schedule if before_dispatch else cancel_after_source_starts
                    )

                with monkeypatch.context() as interrupted:
                    interrupted.setattr(PreflightBudget, "run", expire_and_cancel)
                    with pytest.raises(asyncio.CancelledError) as cancelled:
                        await tick()
                    assert type(cancelled.value) is asyncio.CancelledError
                assert transport.assignment_count == int(not no_send)
                transport.assignment_connect_failed = False
                with factory() as db:
                    job = db.get(BillingWorkItem, op.id)
                    if no_send:
                        assert job.work_state == BillingWorkState.PENDING and "assignment" not in job.payload_document
                    else:
                        assert job.work_state == BillingWorkState.RUNNING and "assignment" in job.payload_document
                        job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
                        db.commit()
                if not no_send:
                    await tick()
                    assert transport.assignment_count == 1
                    return

            if scenario in {
                "deadline",
                "completed_deadline",
                "cancel",
                "cancel_expired_lease",
                "cancel_before_dispatch",
                "cancel_at_connect",
            }:
                await tick()
                assert transport.creates("/subscriptions") == transport.assignment_count == 1
                if scenario == "cancel_expired_lease":
                    record_assignment_not_sent(factory, old_claim, cancelled_before_dispatch=True)
                    with factory() as db:
                        reservation = db.get(BillingWorkItem, op.id).payload_document
                        assert "assignment" in reservation and reservation["assignment_owner"] != old_claim.owner
                await tick()
                assert service.read_purchase(factory, purchase.user_id, purchase.id).state == "linked"
                if scenario in {"deadline", "completed_deadline"}:
                    with factory() as db:
                        case = db.scalars(
                            select(ManualReviewCase).where(ManualReviewCase.scope_reference == str(op.id))
                        ).one()
                        assert case.case_state == "resolved"
                        assert db.get(BillingWorkItem, op.id).payload_document["assignment"][
                            "deadline_review_case_id"
                        ] == str(case.review_case_id)
                return
            if scenario == "uncertain_assignment":
                await tick()
                await purchase_recovery.recover_financial(
                    sources, config, factory=factory, user_id=purchase.user_id, purchase_id=purchase.id
                )
                with factory() as db:
                    assert db.get(BillingWorkItem, op.id).work_state == BillingWorkState.PAUSED
                assert transport.assignment_count == 1
                assert service.read_purchase(factory, purchase.user_id, purchase.id).state == "manual_review"
                return

            await tick()
            if scenario == "price_before_assignment_then_deadline":
                await expire_create()
            current = service.read_purchase(factory, purchase.user_id, purchase.id)
            assert current.state == "manual_review" and current.held and current.accepted == purchase.accepted
            with factory() as db:
                reasons = set(
                    db.scalars(
                        select(ManualReviewCase.reason_code).where(ManualReviewCase.scope_reference == str(op.id))
                    )
                )
                expected_reason = (
                    "financial_binding_conflict"
                    if scenario.startswith("scope")
                    else "accepted_terms_changed_after_preparation"
                )
                assert expected_reason in reasons
                assert len(reasons) == (2 if price_with_deadline or scenario == "scope_at_deadline" else 1)
                assert db.get(BillingWorkItem, op.id).work_state == "completed"
            if scenario.startswith("scope"):
                transport.subscriptions[0].update(tariff_id=transport.tariff_id, period_id=901)
            else:
                for name in ("services", "prices"):
                    transport.offer.replace(name, f'"price":{changed_price}', '"price":10')
            with factory() as db:
                job = db.get(BillingWorkItem, op.id)
                job.work_state = "pending"  # A stale re-enrollment must not bypass the review.
                db.commit()
            await tick()
            assert transport.assignment_count == 0
            assert transport.creates("/subscriptions") == int(not before_create)
            if scenario == "price_before_assignment_without_saved_funding":
                with factory() as db:
                    operation = db.get(ExternalCreateOperation, op.id)
                    assert "funding" not in operation.recovery_hint_document
                transport.agreements[0]["close_date"] = DAY.isoformat()
                transport.funding = "returned"
                transport.returned_amount = AMOUNT
                request = closed_checkout_request(current)
                with pytest.raises(BillingRefused, match="billing_review_proof_incomplete"):
                    await resolve_review(sources, config, factory=factory, request=request, principal="os-euid:29001")
                assert service.read_purchase(factory, purchase.user_id, purchase.id).held
                with factory() as db:
                    assert db.get(ManualReviewCase, request.case_id).case_state == "open"
                    assert db.scalar(select(PurchasedAllowance)) is None
                return
            if price_with_deadline or scenario == "price_before_assignment":
                for name in ("services", "prices"):
                    transport.offer.replace(name, '"price":10', f'"price":{changed_price}')
                await release_confirmed(current, expected_price=Decimal(changed_price))


@pytest.mark.parametrize(
    "scenario",
    [
        "linked_refund",
        "linked_refund_then_incomplete",
        "linked_refund_then_fresh_block",
        "linked_refund_then_ended_administrative_block",
        "linked_refund_then_ordinary_end",
        "agreement_link_changes_during_readback",
        "invalid_ended_agreement_date",
        "invalid_ended_subscription_date",
        "linked_financial_block",
        "linked_administrative_block",
        "first_binding_refund",
        "first_binding_operator_refund",
        "concurrent_first_binding_refund",
        "inventory_first_binding_refund",
        "inventory_refund_races_binding_review",
        "operator_refund_races_repeated_review",
        "widget_agreement_conflict",
        "ended_without_charge_history",
    ],
)
async def test_widget_purchase_recovers_once_and_refund_survives_stale_read(
    scenario: str,
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agreement_day = DAY - timedelta(days=2) if scenario == "invalid_ended_subscription_date" else DAY
    billing_day = agreement_day
    monkeypatch.setattr(
        "app.integrations.lbx.current_offer.utc_now", lambda: datetime.combine(billing_day, time(10), UTC)
    )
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
        selection=link_selection(offer_kind="one_time", product_name="Proposal Assistant"),
        principal="os-euid:29001",
        technical_offer=technical_offer().model_copy(
            update={"quantity_mode": TechnicalQuantityMode.FIXED_PER_PURCHASE}
        ),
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
        billing_day = DAY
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
            worker = BillingWorker(
                config,
                factory,
                sources.require_lbx(),
                kernel=sources.kernel,
                technical_sources=sources.technical_sources,
            )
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
        transport.rotate_agreement_link = scenario == "agreement_link_changes_during_readback"
        if scenario == "operator_refund_races_repeated_review":
            # A competing subscription on a different agreement triggers the ordinary inventory review.
            transport.agreements.append(transport.agreements[0] | {"agreement_id": 602})
            transport.subscriptions.append(
                transport.subscriptions[0] | {"agreement_id": 602, "subscription_id": 601, "outer_id": "competing"}
            )
            with factory() as db:
                hint_inventory(db, db.get(ExternalBillingCustomer, purchase.customer_id))
                db.commit()
            await process(BillingWorkKind.CUSTOMER_INVENTORY)
            reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
            evidence = inspect_evidence(factory, config, purchase.user_id, purchase.id)
            case = next(case for case in evidence["reviews"] if case["reason"] == "customer_inventory_conflict")
            request = resolution_request(reviewed, evidence, bind=True)
            op = next(item for item in reviewed.operations if item.id == request.operation_id)
            prove = purchase_recovery.prove_one_time_settlement
            transport.funding = "reversed"

            async def repeat_inventory_after_refund(*args: Any, **kwargs: Any) -> SubscriptionProof:
                proof = await prove(*args, **kwargs)
                assert proof.complete and proof.one_time_settlement and proof.one_time_settlement.reversed
                await process(BillingWorkKind.CUSTOMER_INVENTORY)
                latest = service.read_purchase(factory, purchase.user_id, purchase.id)
                assert next(item.fence for item in latest.operations if item.id == op.id) != op.fence
                evidence_after = inspect_evidence(factory, config, purchase.user_id, purchase.id)
                assert next(item for item in evidence_after["reviews"] if item["reason"] == case["reason"]) == case
                transport.subscriptions.pop()
                transport.agreements.pop()
                return proof

            with monkeypatch.context() as instrumented:
                instrumented.setattr(purchase_recovery, "prove_one_time_settlement", repeat_inventory_after_refund)
                with pytest.raises(PurchaseRefused) as stale:
                    await resolve_review(sources, config, factory=factory, request=request, principal="os-euid:29001")
                assert stale.value.code in {"purchase_pending", "billing_review_stale"}
            with factory() as db:
                retained_refund = db.scalar(
                    select(BillingStateObservation).where(
                        BillingStateObservation.purchase_intent_id == purchase.id,
                        BillingStateObservation.evidence_schema_version == "original-one-time-refund:v1",
                    )
                )
            transport.funding = "settled"
            reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
            evidence = inspect_evidence(factory, config, purchase.user_id, purchase.id)
            request = resolution_request(reviewed, evidence, bind=True)
            resolved = await resolve_review(
                sources, config, factory=factory, request=request, principal="os-euid:29001"
            )
            assert resolved["outcome"] == "resolved"
            await reconcile_subscription(
                sources.require_lbx(),
                sources.billing,
                config,
                factory=factory,
                subscription_id=service.linked_subscription_id(factory, purchase),
            )
            await process(BillingWorkKind.CUSTOMER_INVENTORY)
            snapshot = read_access_snapshot(factory, config, purchase.user_id, owner)
            assert not snapshot.document.allowances and not snapshot.document.grants
            assert retained_refund is not None and retained_refund.evidence_document["one_time_settlement"]["reversed"]
            return
        if scenario in {"inventory_first_binding_refund", "inventory_refund_races_binding_review"}:
            transport.funding = "reversed"
            read = purchase_inventory.read_subscription_proof
            observed: list[SubscriptionProof] = []
            current = service.read_purchase(factory, purchase.user_id, purchase.id)
            customer = service.customer_for_purchase(factory, config, current)
            operation = next(
                item for item in current.operations if item.kind == ExternalCreateOperationKind.SUBSCRIPTION
            )

            async def observe_inventory_proof(*args: Any, **kwargs: Any) -> SubscriptionProof:
                proof = await read(*args, **kwargs)
                observed.append(proof)
                if scenario == "inventory_refund_races_binding_review":
                    # Complete the other read after LBX proves the refund and
                    # before inventory attempts to persist it.
                    assert proof.complete and proof.one_time_settlement and proof.one_time_settlement.reversed
                    point = transport.subscriptions[0]
                    period_id = point["period_id"]
                    point["period_id"] = 999
                    try:
                        async with sources.billing.operation(bound_scope=False) as other_budget:
                            assert not await purchase_recovery.recover_one(
                                sources, config, current, operation, customer, factory, budget=other_budget
                            )
                    finally:
                        point["period_id"] = period_id
                    reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                    rotated = next(item for item in reviewed.operations if item.id == operation.id)
                    assert reviewed.state == "manual_review" and rotated.fence != operation.fence
                return proof

            with monkeypatch.context() as instrumented:
                instrumented.setattr(purchase_inventory, "read_subscription_proof", observe_inventory_proof)
                async with sources.billing.operation(bound_scope=False) as budget:
                    await purchase_inventory.collect_inventory(
                        sources.require_lbx(),
                        sources.billing,
                        config,
                        factory=factory,
                        customer=customer,
                        budget=budget,
                    )
            assert any(
                proof.complete and proof.one_time_settlement is not None and proof.one_time_settlement.reversed
                for proof in observed
            )
            assert service.read_purchase(factory, purchase.user_id, purchase.id).state != "linked"
            transport.funding = "settled"
            if scenario == "inventory_refund_races_binding_review":
                reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                evidence = inspect_evidence(factory, config, purchase.user_id, purchase.id)
                assert any(
                    case["reason"] == "financial_binding_conflict" and case["state"] == "open"
                    for case in evidence["reviews"]
                )
                request = resolution_request(reviewed, evidence, bind=True)
                resolved = await resolve_review(
                    sources, config, factory=factory, request=request, principal="os-euid:29001"
                )
                assert resolved["outcome"] == "resolved"
                assert not committed().document.grants
            await process(BillingWorkKind.ONE_TIME_PURCHASE)
            await reconcile_subscription(
                sources.require_lbx(),
                sources.billing,
                config,
                factory=factory,
                subscription_id=service.linked_subscription_id(factory, purchase),
            )
            await process(BillingWorkKind.CUSTOMER_INVENTORY)
            snapshot = read_access_snapshot(factory, config, purchase.user_id, owner)
            assert not snapshot.document.allowances and not snapshot.document.grants
            return
        if scenario in {"first_binding_refund", "first_binding_operator_refund", "concurrent_first_binding_refund"}:
            transport.funding = "reversed"
            prove = purchase_recovery.prove_one_time_settlement
            collect = purchase_inventory.collect_inventory
            op = next(op for op in purchase.operations if op.kind == ExternalCreateOperationKind.SUBSCRIPTION)

            async def expire_after_refund(*args: Any, **kwargs: Any) -> SubscriptionProof:
                proof = await prove(*args, **kwargs)
                if transport.funding == "settled":
                    return proof
                assert proof.one_time_settlement and proof.one_time_settlement.reversed
                assert proof.complete and proof.commercial == CommercialProof.MATCH
                if scenario == "concurrent_first_binding_refund":
                    # A competing, stale read binds and grants before the refund writer takes the user lock.
                    transport.funding = "settled"
                    current = service.read_purchase(factory, purchase.user_id, purchase.id)
                    current_op = next(item for item in current.operations if item.id == op.id)
                    customer = service.customer_for_purchase(factory, config, current)
                    async with sources.billing.operation(bound_scope=False) as budget:
                        assert await purchase_recovery.recover_one(
                            sources, config, current, current_op, customer, factory, budget=budget
                        )
                    await reconcile_subscription(
                        sources.require_lbx(),
                        sources.billing,
                        config,
                        factory=factory,
                        subscription_id=service.linked_subscription_id(factory, purchase),
                    )
                    await process(BillingWorkKind.CUSTOMER_INVENTORY)
                    assert read_access_snapshot(factory, config, purchase.user_id, owner).document.allowances
                args[-1].limit_deadline(monotonic(), max_cleanup_seconds=0)
                return proof

            async def expire_operator_inventory(*args: Any, **kwargs: Any) -> Any:
                proof = kwargs["reuse"].proof
                assert proof.one_time_settlement and proof.one_time_settlement.reversed and proof.complete
                kwargs["budget"].limit_deadline(monotonic(), max_cleanup_seconds=0)
                return await collect(*args, **kwargs)

            if scenario == "first_binding_operator_refund":
                with factory() as db:
                    past = datetime.now(UTC) - timedelta(minutes=1)
                    for job in db.scalars(select(BillingWorkItem).where(BillingWorkItem.scope_reference == str(op.id))):
                        if job.work_kind == BillingWorkKind.EXTERNAL_CREATE_RECOVERY:
                            job.active_recovery_deadline_at = past
                        elif job.work_kind == BillingWorkKind.EXTERNAL_CREATE_DEADLINE:
                            job.next_attempt_at = past
                    db.commit()
                worker = BillingWorker(config, factory, sources.require_lbx())
                try:
                    assert await worker.tick(WorkLane.LOCAL)
                finally:
                    await worker.aclose()
                reviewed = service.read_purchase(factory, purchase.user_id, purchase.id)
                request = resolution_request(
                    reviewed, inspect_evidence(factory, config, reviewed.user_id, reviewed.id), bind=True
                )
                with monkeypatch.context() as expired:
                    expired.setattr(purchase_inventory, "collect_inventory", expire_operator_inventory)
                    with pytest.raises(PreflightDeadlineExceeded):
                        await resolve_review(
                            sources, config, factory=factory, request=request, principal="os-euid:29001"
                        )
                with factory() as db:
                    assert db.get(ManualReviewCase, request.case_id).case_state == "open"
            else:
                with monkeypatch.context() as expired:
                    expired.setattr(purchase_recovery, "prove_one_time_settlement", expire_after_refund)
                    with pytest.raises(PreflightDeadlineExceeded):
                        await process(BillingWorkKind.ONE_TIME_PURCHASE)
                with factory() as db:
                    job = db.get(BillingWorkItem, op.id)
                    job.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
                    job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
                    db.commit()
            assert not committed().document.allowances
            with factory() as db:
                observed = db.scalars(
                    select(BillingStateObservation).where(
                        BillingStateObservation.evidence_schema_version == "original-one-time-refund:v1"
                    )
                ).one()
                assert observed.evidence_document["one_time_settlement"]["reversed"] is True
                if scenario == "concurrent_first_binding_refund":
                    assert observed.subscription_id == service.linked_subscription_id(factory, purchase)
                else:
                    assert observed.purchase_intent_id == purchase.id
                    assert db.scalar(select(ExternalSubscription)) is None
            paid = read_paid_access(factory, config, TOKEN)
            assert paid.products[0].status == ProductPaidStatus.ABSENT
            assert paid.products[0].observed_at == observed.observed_at
            assert paid.products[0].activation_check is None
            assert not paid.document.grants and not paid.document.allowances
            transport.funding = "settled"  # Original posted ledger delivered after the full refund.
            if scenario == "first_binding_operator_refund":
                result = await resolve_review(
                    sources, config, factory=factory, request=request, principal="os-euid:29001"
                )
                assert result["outcome"] == "resolved"
            elif scenario == "first_binding_refund":
                current = service.read_purchase(factory, purchase.user_id, purchase.id)
                current_op = next(item for item in current.operations if item.id == op.id)
                customer = service.customer_for_purchase(factory, config, current)
                async with sources.billing.operation(bound_scope=False) as budget:
                    assert await purchase_recovery.recover_one(
                        sources, config, current, current_op, customer, factory, budget=budget
                    )
                paid = read_paid_access(factory, config, TOKEN)
                assert not paid.document.grants and not paid.document.allowances
                assert paid.products[0].status == ProductPaidStatus.ABSENT
                assert paid.products[0].observed_at == observed.observed_at
                assert paid.products[0].activation_check is None
            await process(BillingWorkKind.ONE_TIME_PURCHASE)
            await reconcile_subscription(
                sources.require_lbx(),
                sources.billing,
                config,
                factory=factory,
                subscription_id=service.linked_subscription_id(factory, purchase),
            )
            await process(BillingWorkKind.CUSTOMER_INVENTORY)
            snapshot = read_access_snapshot(factory, config, purchase.user_id, owner)
            assert not snapshot.document.allowances and not snapshot.document.grants
            paid = read_paid_access(factory, config, TOKEN)
            assert paid.products[0].status == ProductPaidStatus.ABSENT
            assert paid.products[0].activation_check is None
            assert transport.creates("/subscriptions") == transport.assignment_count == 1
            return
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
        paid = read_paid_access(factory, config, TOKEN)
        assert paid.products[0].status == ProductPaidStatus.CONFIRMED
        assert paid.products[0].activation_check is None
        allowance = acquired.document.allowances[0]
        assert allowance.quantity == 7 and allowance.cycle is None
        snapshot = read_access_snapshot(factory, config, purchase.user_id, owner)
        assert snapshot.document.grants == acquired.document.grants
        assert snapshot.document.allowances == (allowance,)
        assert snapshot.refresh_after < snapshot.expires_at
        unrelated_snapshot = read_access_snapshot(factory, config, purchase.user_id, unrelated)
        assert not unrelated_snapshot.document.allowances and not unrelated_snapshot.document.grants

        post_refund_states = {
            "linked_refund_then_fresh_block": (2, 1, SubscriptionLifecycleReason.FINANCIAL_BLOCK),
            "linked_refund_then_ended_administrative_block": (3, 3, SubscriptionLifecycleReason.ADMINISTRATIVE_BLOCK),
            "linked_refund_then_ordinary_end": (3, 0, None),
        }
        if scenario == "linked_refund_then_incomplete" or scenario in post_refund_states:
            subscription_id = service.linked_subscription_id(factory, purchase)
            transport.funding = "reversed"
            await reconcile_subscription(
                sources.require_lbx(), sources.billing, config, factory=factory, subscription_id=subscription_id
            )
            refunded = read_paid_access(factory, config, TOKEN)
            assert refunded.products[0].status == ProductPaidStatus.ABSENT
            assert refunded.products[0].observed_at is not None
            respond = transport.respond
            if scenario in post_refund_states:
                database_now = reconciliation_queries.database_now

                def later(db: Session) -> datetime:
                    return database_now(db) + timedelta(hours=7)

                def unavailable_charges(request: httpx.Request) -> httpx.Response:
                    if request.method == "GET" and request.url.path.endswith("/charges"):
                        return transport.response({}, status=503)
                    return respond(request)

                monkeypatch.setattr(reconciliation_queries, "database_now", later)
                monkeypatch.setattr("app.domains.billing.paid_read.database_now", later)
                monkeypatch.setattr(transport, "respond", unavailable_charges)
                state, blocking, block_reason = post_refund_states[scenario]
                point = transport.subscriptions[0]
                point.update(state=state, current_blocking=blocking)
                if state == 3:
                    point["subscription_end_date"] = "2026-12-04 09:00:00"
                result = await reconcile_subscription(
                    sources.require_lbx(), sources.billing, config, factory=factory, subscription_id=subscription_id
                )
                paid = read_paid_access(factory, config, TOKEN)
                assert not paid.document.grants and not paid.document.allowances
                snapshot = read_access_snapshot(factory, config, purchase.user_id, owner)
                assert not snapshot.document.grants and not snapshot.document.allowances
                if state == 3:
                    assert SubscriptionLifecycleReason.ENDED in result.proof.reasons
                if block_reason is None:
                    assert paid.products[0].status == ProductPaidStatus.UNAVAILABLE
                else:
                    assert paid.products[0].status == ProductPaidStatus.ABSENT
                    assert paid.products[0].observed_at == result.proof.read_finished_at
                    assert block_reason in result.proof.reasons
                return

            def unavailable_customer(request: httpx.Request) -> httpx.Response:
                if request.method == "GET" and "/users/" in request.url.path:
                    return transport.response({}, status=503)
                return respond(request)

            monkeypatch.setattr(transport, "respond", unavailable_customer)
            for _ in range(2):
                await reconcile_subscription(
                    sources.require_lbx(), sources.billing, config, factory=factory, subscription_id=subscription_id
                )
                paid = read_paid_access(factory, config, TOKEN)
                assert paid.products[0] == refunded.products[0]
                assert not paid.document.grants and not paid.document.allowances
            monkeypatch.setattr(transport, "respond", respond)
            transport.funding = "settled"  # A stale posted response still gives a complete identity read.
            await reconcile_subscription(
                sources.require_lbx(), sources.billing, config, factory=factory, subscription_id=subscription_id
            )
            assert read_paid_access(factory, config, TOKEN).products[0] == refunded.products[0]
            monkeypatch.setattr(
                "app.domains.billing.paid_read.database_now",
                lambda _: refunded.products[0].observed_at + timedelta(hours=6, seconds=1),
            )
            paid = read_paid_access(factory, config, TOKEN)
            assert paid.products[0].status == ProductPaidStatus.UNAVAILABLE
            assert not paid.document.grants and not paid.document.allowances
            return

        if scenario == "agreement_link_changes_during_readback":
            return
        if scenario in {"invalid_ended_agreement_date", "invalid_ended_subscription_date"}:
            subscription_id = service.linked_subscription_id(factory, purchase)
            with factory() as db:
                deadline = db.get(ExternalSubscription, subscription_id).projection_valid_until
            if scenario == "invalid_ended_agreement_date":
                transport.agreements[0]["close_date"] = "2026-02-30"
                end_dates = ("2026-12-04 09:00:00",)
            else:
                assert transport.agreements[0]["create_date"] == agreement_day.isoformat()
                end_dates = (
                    "1970-01-01",
                    "1970-01-01 00:00:00",
                    "1970-01-01T00:00:00.000000",
                    (agreement_day - timedelta(days=1)).isoformat(),
                    (DAY - timedelta(days=1)).isoformat(),
                )
            for end_date in end_dates:
                transport.subscriptions[0].update(state=3, subscription_end_date=end_date)
                result = await reconcile_subscription(
                    sources.require_lbx(), sources.billing, config, factory=factory, subscription_id=subscription_id
                )
                if scenario == "invalid_ended_agreement_date":
                    assert "agreement_calendar_incomplete" in result.proof.reasons
                assert not result.proof.complete and result.proof.financial is None, end_date
                with factory() as db:
                    assert db.get(ExternalSubscription, subscription_id).projection_valid_until == deadline
                assert committed().document.allowances == (allowance,)
            return
        if scenario in {"linked_financial_block", "linked_administrative_block"}:
            transport.subscriptions[0]["current_blocking"] = 1 if scenario == "linked_financial_block" else 3
            respond = transport.respond

            def unavailable_inventory(request: httpx.Request) -> httpx.Response:
                if request.url.path.endswith("/subscriptions") and request.method == "GET":
                    return transport.response({}, status=503)
                return respond(request)

            with monkeypatch.context() as unavailable:
                unavailable.setattr(transport, "respond", unavailable_inventory)
                result = await reconcile_subscription(
                    sources.require_lbx(),
                    sources.billing,
                    config,
                    factory=factory,
                    subscription_id=service.linked_subscription_id(factory, purchase),
                    check_agreement_inventory=True,
                )
            assert not result.proof.complete and "agreement_inventory_incomplete" in result.proof.reasons
            assert result.proof.financial == "blocked"
            for _ in range(2):
                snapshot = read_access_snapshot(factory, config, purchase.user_id, owner)
                assert not snapshot.document.grants and not snapshot.document.allowances
                await process(BillingWorkKind.SUBSCRIPTION_RECONCILIATION)
            with factory() as db:
                assert str(db.scalars(select(PurchasedAllowance)).one().allowance_id) == allowance.allowance_id
            transport.subscriptions[0]["current_blocking"] = 0
            await reconcile_subscription(
                sources.require_lbx(),
                sources.billing,
                config,
                factory=factory,
                subscription_id=service.linked_subscription_id(factory, purchase),
            )
            restored = read_access_snapshot(factory, config, purchase.user_id, owner)
            assert restored.document.grants == acquired.document.grants and restored.document.allowances == (allowance,)
            assert transport.creates("/subscriptions") == transport.assignment_count == 1
            return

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
            selection=link_selection(
                product_id="synthetic_summary", tariff_id=702, offer_kind="one_time", product_name="Summary Assistant"
            ),
            principal="os-euid:29001",
            technical_offer=summary_offer().model_copy(
                update={"quantity_mode": TechnicalQuantityMode.FIXED_PER_PURCHASE}
            ),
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
        if scenario == "widget_agreement_conflict":
            assert read_access_snapshot(factory, config, purchase.user_id, owner).document.allowances == (allowance,)
            customer_key = transport.customer.pop("outer_id")
            with pytest.raises(BillingRefused, match="billing_source_invalid_response"):
                await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=second_purchase.id)
            assert read_access_snapshot(factory, config, purchase.user_id, owner).document.allowances == (allowance,)
            assert service.read_purchase(factory, second_purchase.user_id, second_purchase.id).one_time_payment_ready
            transport.customer["outer_id"] = customer_key
            summary.agreements[0]["organization_id"] = 999
            with pytest.raises(BillingRefused, match="purchase_review_required"):
                await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=second_purchase.id)
            assert read_access_snapshot(factory, config, purchase.user_id, owner).document.allowances == (allowance,)
            conflict = service.read_purchase(factory, purchase.user_id, second_purchase.id)
            assert conflict.state == "manual_review" and conflict.held
            return
        await bootstrap_account(sources, config, factory=factory, token=TOKEN, purchase_id=second_purchase.id)
        if scenario == "ended_without_charge_history":
            transport.charge_visible = False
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

        if scenario == "ended_without_charge_history":
            assert summary.creates("/subscriptions") == summary.assignment_count == 1
            return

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

        settlement_proved = False
        prove = lbx_reconciliation.prove_one_time_settlement
        check = PreflightBudget.check

        async def prove_settlement(*args, **kwargs):
            nonlocal settlement_proved
            proof = await prove(*args, **kwargs)
            settlement_proved = proof.one_time_settlement is not None
            return proof

        def expire_after_settlement(budget: PreflightBudget) -> None:
            nonlocal settlement_proved
            if settlement_proved:
                settlement_proved = False
                raise PreflightDeadlineExceeded()
            check(budget)

        with monkeypatch.context() as deadline:
            deadline.setattr(lbx_reconciliation, "prove_one_time_settlement", prove_settlement)
            deadline.setattr(PreflightBudget, "check", expire_after_settlement)
            subscription_id = service.linked_subscription_id(factory, purchase)
            revision_before_expiry = committed().revision
            paid = await reconcile_subscription(
                sources.require_lbx(), sources.billing, config, factory=factory, subscription_id=subscription_id
            )
            assert not paid.proof.complete and paid.proof.one_time_settlement is None
            assert "read_budget_exhausted" in paid.proof.reasons and committed().revision == revision_before_expiry
            transport.funding = "reversed"
            result = await reconcile_subscription(
                sources.require_lbx(),
                sources.billing,
                config,
                factory=factory,
                subscription_id=subscription_id,
            )
        assert not result.proof.complete and "read_budget_exhausted" in result.proof.reasons
        assert result.proof.one_time_settlement and result.proof.one_time_settlement.reversed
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
        # The operator has a real commercial review to resolve on the other package.
        summary_id = service.linked_subscription_id(factory, second_purchase)
        line_item = summary.subscriptions[0]["services"][0]
        line_item["price"] = 11
        await reconcile_subscription(
            sources.require_lbx(), sources.billing, config, factory=factory, subscription_id=summary_id
        )
        reviewed = service.read_purchase(factory, second_purchase.user_id, second_purchase.id)
        assert reviewed.state == "manual_review"
        evidence = inspect_evidence(factory, config, reviewed.user_id, reviewed.id)
        request = resolution_request(reviewed, evidence)
        line_item["price"] = 10
        summary.funding = "reversed"
        collect = purchase_inventory.collect_inventory

        async def expire_before_inventory(*args, **kwargs):
            proof = kwargs["reuse"].proof
            assert proof.one_time_settlement and proof.one_time_settlement.reversed and proof.complete
            kwargs["budget"].limit_deadline(monotonic(), max_cleanup_seconds=0)
            return await collect(*args, **kwargs)

        with monkeypatch.context() as operator_timeout:
            operator_timeout.setattr(purchase_inventory, "collect_inventory", expire_before_inventory)
            with pytest.raises(BillingRefused, match="billing_review_proof_incomplete"):
                await resolve_review(sources, config, factory=factory, request=request, principal="os-euid:29001")
        with factory() as db:
            case = db.get(ManualReviewCase, request.case_id)
            subscription = db.get(ExternalSubscription, summary_id)
            observation = db.get(BillingStateObservation, subscription.latest_observation_id)
            assert case.case_state == "open"
            assert observation.evidence_document["one_time_settlement"]["reversed"] is True

        summary.funding = "settled"
        evidence = inspect_evidence(factory, config, reviewed.user_id, reviewed.id)
        await resolve_review(
            sources, config, factory=factory, request=resolution_request(reviewed, evidence), principal="os-euid:29001"
        )
        assert committed().document.allowances == ()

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
