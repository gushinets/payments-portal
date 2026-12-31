"""Populated immutable history and synthetic non-Kernel purchases on real PostgreSQL."""

from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
import hashlib
import json
from pathlib import Path
import time
from uuid import UUID, uuid4

from fastapi import FastAPI
import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.composition import purchases
from app.composition.backend_consumers import initialize_backend_consumers
from app.composition.catalog import catalog_preview

from app.composition.mapping_operator import fresh_link_evaluation
from app.composition.sources import TechnicalSourceRefused, source_resources
from app.core.backend_consumers import BackendConsumer
from app.domains.billing.paid_allowances import materialize_allowance
from app.domains.billing.paid_contracts import EFFECTIVE_SCHEMA, EffectiveAllowance, EffectiveState, PaidGrant
from app.domains.billing.paid_cycles import CalendarEvidence
from app.domains.billing.paid_policy import MeteringPolicy
from app.domains.billing.paid_read import BillingRefused, read_access_snapshot
from app.domains.catalog import router as catalog_http
from app.domains.catalog.technical_offer import TechnicalOffer
from app.domains.catalog.commercial_offer import CommercialScope, canonical_document, commercial_digest
from app.domains.catalog.link_publication import publish_product_link, validate_product_link
from app.domains.catalog.mapping_evidence import MappingRefused
from app.domains.catalog.product_link import ProductLinkDocument
from app.domains.catalog.technical_source import TechnicalOwnership
from app.domains.purchases.contracts import AcceptedPurchase
from app.domains.purchases import router as purchase_http
from app.domains.purchases.router import present_purchase
from app.http.dependencies import get_session_factory
from app.infrastructure.queries.backend_policies import BackendPolicyConflict

from app.models import (
    BackendConsumerPolicy,
    BillingProductAccessScope,
    CommercialMappingRevision,
    ExternalBillingCustomer,
    ExternalSubscription,
    LegalAcceptanceEvent,
    PurchasedAllowance,
    PaidAccessState,
    PurchaseIntent,
    PurchaseIntentState,
    ExternalSubscriptionLifecycleStatus,
    ExternalSubscriptionFinancialAccessStatus,
    ExternalSubscriptionCommercialAccessStatus,
)
from apps.api.tests.factories.paid_access import reader_identity
from apps.api.tests.factories.purchase_terms import reviewed_meaning
from apps.api.tests.support.any709_step1 import link_selection
from apps.api.tests.support.any709_step3 import PurchaseTransport
from apps.api.tests.support.backend_consumers import backend_consumer, scg_consumer, second_consumer
from apps.api.tests.support.kernel import manifest_fixture, resign
from apps.api.tests.test_any709_step2_postgres import TOKEN, seed
from apps.api.tests.test_any766_technical_sources import source_settings, summary_manifest, summary_offer
from apps.api.tests.test_paid_access_read_postgres import billing_snapshot

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]
HISTORY = json.loads(
    (
        Path(__file__).resolve().parents[3] / "docs/contracts/portal-kernel-paid/fixtures/backend-history.json"
    ).read_text()
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def fixed_billing_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.integrations.lbx.current_offer.utc_now", lambda: datetime(2026, 10, 27, tzinfo=UTC))


def cycle() -> CalendarEvidence:
    return CalendarEvidence(precision="date", start="2026-10-31", end="2026-11-29", anchor="2026-01-31")


@pytest.mark.parametrize("scenario", ["B05", "B06", "B07"])
@pytest.mark.usefixtures("migrated_database")
async def test_scg_catalog_registration_and_restoration(
    postgres_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    factory = postgres_session_factory
    kernel, summary, scg = backend_consumer(), second_consumer(), scg_consumer()
    existing = (kernel,) if scenario == "B05" else (kernel, summary)
    original_products = {"brief_decoder", "proposal_ai"}
    if scenario != "B05":
        original_products.add("synthetic_summary")
    scg_product = "scope_creep_guard"
    scg_manifest = manifest_fixture()
    scg_manifest["products"] = [{"product_id": scg_product, "enabled": True}]
    scg_manifest["usage_metrics"] = [
        {"product_id": scg_product, "metric_key": "scope_creep_guard.checks", "unit": "check", "enabled": True}
    ]
    manifests = {
        "kernel.example.test": manifest_fixture(),
        "summary.example.test": summary_manifest(),
        "scg.example.test": resign(scg_manifest),
    }
    keys = {
        url: consumer.portal_to_backend_current_secret.get_secret_value()
        for url, consumer in zip(manifests, (kernel, summary, scg), strict=True)
    }
    seen: list[str] = []
    scg_offline = False

    def respond(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        seen.append(host)
        assert request.url.path == "/internal/v1/capability-manifest"
        assert request.headers["authorization"] == "Bearer " + keys[host]
        if scg_offline and host == "scg.example.test":
            return httpx.Response(503)
        return httpx.Response(200, json=manifests[host])

    app = FastAPI()
    app.include_router(catalog_http.router)
    app.dependency_overrides[get_session_factory] = lambda: factory
    baseline: dict[str, tuple[str, TechnicalOwnership]] = {}

    async def verify_stage(
        consumers: tuple[BackendConsumer, ...], *, active: bool = False, partial: bool = False
    ) -> None:
        config = source_settings(
            backend_consumers=consumers,
            kernel_base_url=kernel.backend_base_url,
            kernel_service_token=kernel.portal_to_backend_current_secret,
        )
        initialize_backend_consumers(config, factory)
        monkeypatch.setattr(catalog_http, "settings", config)
        seen.clear()
        async with (
            source_resources(config, kernel_transport=httpx.MockTransport(respond)) as sources,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://portal.test") as http,
        ):
            app.state.sources = sources
            listing = await http.get("/api/catalog/products")
            assert listing.status_code == 200
            assert listing.json()["completeness"] == ("partial" if partial else "complete")
            products = original_products | ({scg_product} if active and not partial else set())
            assert sorted(item["product_id"] for item in listing.json()["products"]) == sorted(products)

            for product in products:
                detail = await http.get(f"/api/catalog/products/{product}")
                assert detail.status_code == 200
                assert detail.json()["product_id"] == product
                owner = scg if product == scg_product else summary if product == "synthetic_summary" else kernel
                ownership = sources.technical_source(product).ownership
                assert ownership == TechnicalOwnership(owner.technical_source_id, owner.consumer_id)
                observation = (detail.json()["availability"], ownership)
                assert baseline.setdefault(product, observation) == observation

            if not active:
                missing = await http.get(f"/api/catalog/products/{scg_product}")
                assert missing.status_code == 404
                assert missing.json()["detail"]["code"] == "catalog_product_not_found"
                assert "scg.example.test" not in seen
            elif not partial:
                async with sources.preflight.operation() as budget:
                    manifest = await sources.technical_source(scg_product).client.fetch_manifest(budget=budget)
                assert manifest.provenance == "CONFIGURED_SOURCE"
                assert [(m.product_id, m.metric_key, m.unit, m.enabled) for m in manifest.usage_metrics] == [
                    (scg_product, "scope_creep_guard.checks", "check", True)
                ]

    await verify_stage(() if scenario == "B05" else existing)
    await verify_stage((*existing, scg))
    if scenario == "B05":
        return
    enabled = scg_consumer(allowed_products=[scg_product], consumer_policy_revision=2)
    await verify_stage((*existing, enabled), active=True)
    if scenario == "B06":
        return
    scg_offline = True
    await verify_stage((*existing, enabled), active=True, partial=True)
    await verify_stage((*existing, scg_consumer(consumer_policy_revision=3)))
    with pytest.raises(BackendPolicyConflict):
        await verify_stage((*existing, enabled), active=True)
    with factory() as db:
        stored = db.get(BackendConsumerPolicy, (scg.consumer_id, scg.tenant_id, scg.region))
        assert stored is not None and stored.consumer_policy_revision == 3


def assert_snapshot_keeps_retained_owner(
    factory: sessionmaker[Session],
    user_id: UUID,
    allowance: EffectiveAllowance | None,
    owner: BackendConsumer,
    *,
    subscription_id: UUID | None = None,
) -> None:
    # Seed the committed reader input from the actual materialized allowance.
    with factory() as db:
        if subscription_id is None:
            subscription_id = db.get(PurchasedAllowance, allowance.allowance_id).subscription_id
        sub = db.get(ExternalSubscription, subscription_id)
        product_id = sub.product_id
        db.add(
            BillingProductAccessScope(user_id=user_id, product_id=product_id, primary_subscription_id=subscription_id)
        )
        document = EffectiveState(
            grants=(PaidGrant(product_id=product_id),), allowances=(allowance,) if allowance else ()
        )
        db.add(
            PaidAccessState(
                tenant_id=owner.tenant_id,
                region=owner.region,
                user_id=user_id,
                access_revision=1,
                effective_state_schema_version=EFFECTIVE_SCHEMA,
                effective_state_document=document.model_dump(mode="json"),
                committed_at=datetime.now(UTC),
            )
        )
        db.commit()
    config = source_settings(backend_consumers=(owner,), paid_access_clock_skew_seconds=5)
    initialize_backend_consumers(config, factory)
    before = billing_snapshot(factory)
    snapshot = read_access_snapshot(factory, config, user_id, owner)
    assert snapshot.revision == 1 and snapshot.document == document
    foreign_factory = second_consumer if owner.consumer_id == "platform-kernel" else backend_consumer
    foreign = foreign_factory(allowed_products=[product_id])
    changed = config.model_copy(update={"backend_consumers": (foreign,)})
    initialize_backend_consumers(changed, factory)
    with pytest.raises(BillingRefused, match="paid_access_owner_conflict") as refused:
        read_access_snapshot(factory, changed, user_id, foreign)
    assert refused.value.status == 503
    assert billing_snapshot(factory) == before


@pytest.mark.parametrize("case", [row for row in HISTORY if row["kind"] == "purchase"], ids=lambda row: row["name"])
async def test_populated_old_links_consent_terms_and_allowances_are_never_converted(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    case: dict[str, object],
) -> None:
    factory = postgres_session_factory
    raw = json.loads(case["serialized"])
    accepted = AcceptedPurchase.model_validate(raw)
    assert canonical_document(accepted.model_dump(mode="json")) == case["serialized"]
    account = accepted.technical_terms.account_id if accepted.technical_terms else "synthetic-account"
    legacy_link = json.loads(
        next(
            row["serialized"]
            for row in HISTORY
            if row["name"]
            == (
                "configured-product-link-v3"
                if accepted.schema_version == "accepted-purchase:v3"
                else "legacy-product-link-v2"
            )
        )
    )
    # Set publication bookkeeping before seeding; it is outside identity_json.
    legacy_link["scope"]["external_billing_account_id"] = account
    legacy_link["product_revision_number"] = 1
    unchecked = ProductLinkDocument.model_validate_json(
        next(
            row["serialized"]
            for row in HISTORY
            if row["name"]
            == (
                "configured-product-link-v3"
                if accepted.schema_version == "accepted-purchase:v3"
                else "legacy-product-link-v2"
            )
        )
    )
    # A separate legacy simulated account needs its original identity hash.
    unchecked = unchecked.model_copy(update={"scope": CommercialScope("anytoolai", "ru", account)})
    legacy_link["identity_digest"] = commercial_digest(unchecked.identity_json())
    link = ProductLinkDocument.model_validate_json(json.dumps(legacy_link))
    user, auth = reader_identity(TOKEN)
    user_id = user.id
    customer_id, purchase_id, event_id, subscription_id = (uuid4() for _ in range(4))
    seeded_allowance_id = uuid4()
    revision_id = accepted.meaning.revision_id
    now = datetime.now(UTC)
    with factory() as db:
        db.add(user)
        db.flush()
        db.add_all(
            [
                auth,
                ExternalBillingCustomer(
                    customer_id=customer_id,
                    user_id=user.id,
                    external_billing_account_id=account,
                    billing_customer_key="synthetic-history-customer",
                ),
                CommercialMappingRevision(
                    mapping_revision_id=revision_id,
                    external_billing_account_id=account,
                    billing_offer_id=accepted.selection.billing_offer_id,
                    revision_number=1,
                    manifest_version=link.manifest_version,
                    catalog_digest=link.identity_digest,
                    mapping_schema_version=link.schema_version,
                    mapping_document=legacy_link,
                    published_at=link.published_at,
                    published_by_principal=link.publisher_principal,
                ),
                LegalAcceptanceEvent(
                    id=event_id,
                    tenant_id="anytoolai",
                    region="ru",
                    user_id=user.id,
                    external_billing_account_id=account,
                    billing_offer_id=accepted.selection.billing_offer_id,
                    accepted_commercial_fingerprint=accepted.offer.fingerprint,
                ),
            ]
        )
        db.flush()
        db.add(
            PurchaseIntent(
                purchase_intent_id=purchase_id,
                user_id=user.id,
                customer_id=customer_id,
                external_billing_account_id=account,
                product_id="proposal_ai",
                billing_offer_id=accepted.selection.billing_offer_id,
                mapping_revision_id=revision_id,
                accepted_commercial_fingerprint=accepted.offer.fingerprint,
                client_idempotency_key="frozen-history",
                state=PurchaseIntentState.LINKED,
                accepted_snapshot_schema_version=accepted.schema_version,
                accepted_snapshot=raw,
                legal_acceptance_event_id=event_id,
            )
        )
        db.flush()
        sub = ExternalSubscription(
            subscription_id=subscription_id,
            user_id=user.id,
            customer_id=customer_id,
            external_billing_account_id=account,
            product_id="proposal_ai",
            purchase_intent_id=purchase_id,
            mapping_revision_id=revision_id,
            lifecycle_status=ExternalSubscriptionLifecycleStatus.ACTIVE,
            financial_access_status=ExternalSubscriptionFinancialAccessStatus.ALLOWED,
            commercial_access_status=ExternalSubscriptionCommercialAccessStatus.ELIGIBLE,
            last_authoritative_read_at=now,
            projection_valid_until=now + timedelta(hours=1),
        )
        db.add(sub)
        db.flush()
        if accepted.technical_terms is not None:
            technical = accepted.technical_terms
            db.add(
                PurchasedAllowance(
                    allowance_id=seeded_allowance_id,
                    subscription_id=subscription_id,
                    source_component_id=str(accepted.selection.tariff_service_id),
                    product_id="proposal_ai",
                    metric_key=technical.offer.metric_key,
                    unit=technical.offer.unit,
                    quantity=technical.offer.quantity,
                    provider_cycle_key="date:2026-10-31:2026-11-29",
                    cycle_schema_version="calendar:v1",
                    cycle_date_start=date(2026, 10, 31),
                    cycle_date_end=date(2026, 11, 29),
                    calendar_document=cycle().model_dump(mode="json"),
                    terms_document={"technical_terms": raw["technical_terms"], "period": raw["offer"]["period"]},
                )
            )
            db.flush()
        assert validate_product_link(db.get(CommercialMappingRevision, revision_id), scope=link.scope).document == link
        first = materialize_allowance(db, sub, accepted, cycle(), skew_seconds=10)
        if first is not None:
            assert first.allowance_id == str(seeded_allowance_id)
        db.commit()
    with factory() as db:
        baseline_terms = deepcopy(db.get(PurchasedAllowance, first.allowance_id).terms_document) if first else None
    # Reconfigured source ownership cannot change original replay or local allowance derivation.
    config = source_settings(backend_consumers=(second_consumer(allowed_products=["proposal_ai"]),))
    replay = await purchases.confirm_purchase(
        object(), config, factory=factory, token=TOKEN, key="frozen-history", meaning=accepted.meaning
    )
    assert replay.accepted.model_dump(mode="json") == raw
    assert (
        present_purchase(replay).accepted.expected_technical_terms_digest
        == accepted.meaning.expected_technical_terms_digest
    )
    with factory() as db:
        sub = db.get(ExternalSubscription, subscription_id)
        restored = materialize_allowance(db, sub, replay.accepted, cycle(), skew_seconds=20)
        later = materialize_allowance(
            db,
            sub,
            replay.accepted,
            cycle().model_copy(update={"start": "2026-11-30", "end": "2026-12-30"}),
            skew_seconds=10,
        )
        assert restored == first
        if first:
            assert restored.allowance_id == first.allowance_id and later.quantity == first.quantity == 100
            assert later.allowance_id != first.allowance_id
            assert db.get(PurchasedAllowance, first.allowance_id).terms_document == baseline_terms
            assert replay.accepted.technical_terms.ownership.backend_consumer_id == "platform-kernel"
            if accepted.technical_terms.provenance == "SIMULATED":
                assert not MeteringPolicy.for_environment("production").permits(accepted.technical_terms.provenance)
        else:
            assert later is None  # No inferred V1 quantity.
        db.commit()
    with factory() as db:
        saved = db.get(PurchaseIntent, purchase_id)
        assert canonical_document(saved.accepted_snapshot) == case["serialized"]
        assert hashlib.sha256(canonical_document(saved.accepted_snapshot).encode()).hexdigest() == case["sha256"]
        assert db.get(CommercialMappingRevision, revision_id).mapping_document == legacy_link
    assert_snapshot_keeps_retained_owner(factory, user_id, first, backend_consumer(), subscription_id=subscription_id)


async def test_non_kernel_publication_purchase_send_replay_and_renewal_keep_owner_and_quantity(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
) -> None:
    factory = postgres_session_factory
    seed(factory)
    config = source_settings()
    transport = PurchaseTransport()
    transport.pool = migrated_database.pool
    seen = []

    def manifest(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        assert request.url.host == "summary.example.test"
        return httpx.Response(200, json=summary_manifest())

    fresh = await fresh_link_evaluation(
        config,
        selection=link_selection(product_id="synthetic_summary"),
        technical_offer=summary_offer(),
        principal="os-euid:29001",
        kernel_transport=httpx.MockTransport(manifest),
        lbx_transport=httpx.MockTransport(transport.respond),
    )
    link = publish_product_link(
        factory,
        evaluation=fresh.document,
        expected_previous_revision=0,
        deadline=fresh.deadline,
        lock_timeout_seconds=1,
        provider_origin=config.lbx_provider_origin,
    ).stored
    async with source_resources(
        config, kernel_transport=httpx.MockTransport(manifest), lbx_transport=httpx.MockTransport(transport.respond)
    ) as sources:
        selected, offer, documents, terms = await purchases.review_purchase(
            sources, config, factory=factory, token=TOKEN, product_id="synthetic_summary"
        )
        purchase = await purchases.confirm_purchase(
            sources,
            config,
            factory=factory,
            token=TOKEN,
            key="summary",
            meaning=reviewed_meaning(
                "synthetic_summary", selected.mapping_revision_id, offer.fingerprint, documents, terms
            ),
        )
        assert purchase.accepted.schema_version == "accepted-purchase:v4"
        assert terms.ownership == link.document.ownership
        assert terms.ownership.backend_consumer_id == "synthetic-summary"
        linked = await purchases.advance_purchase(
            sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id
        )
        assert linked.state == PurchaseIntentState.LINKED
    with factory() as db:
        sub = db.scalars(select(ExternalSubscription)).one()
        original = materialize_allowance(db, sub, linked.accepted, cycle(), skew_seconds=10)
        assert original.product_id == "synthetic_summary" and original.quantity == 13
        assert (
            db.get(PurchasedAllowance, original.allowance_id).terms_document["technical_terms"]["backend_consumer_id"]
            == "synthetic-summary"
        )
        db.commit()
    changed = await fresh_link_evaluation(
        config,
        selection=link_selection(product_id="synthetic_summary"),
        technical_offer=summary_offer(99),
        principal="os-euid:29001",
        kernel_transport=httpx.MockTransport(manifest),
        lbx_transport=httpx.MockTransport(transport.respond),
    )
    publish_product_link(
        factory,
        evaluation=changed.document,
        expected_previous_revision=1,
        deadline=changed.deadline,
        lock_timeout_seconds=1,
        provider_origin=config.lbx_provider_origin,
    )
    replay = await purchases.confirm_purchase(
        object(), config, factory=factory, token=TOKEN, key="summary", meaning=purchase.accepted.meaning
    )
    with factory() as db:
        sub = db.scalars(select(ExternalSubscription)).one()
        assert materialize_allowance(db, sub, replay.accepted, cycle(), skew_seconds=10) == original
        later = materialize_allowance(
            db,
            sub,
            replay.accepted,
            cycle().model_copy(update={"start": "2026-11-30", "end": "2026-12-30"}),
            skew_seconds=10,
        )
        assert later.quantity == 13 and later.allowance_id != original.allowance_id
        db.commit()
    assert seen and set(seen) == {"summary.example.test"}
    assert transport.creates("/agreements") == transport.creates("/subscriptions") == 1
    # A different source/backend cannot take over the retained product head.
    foreign = changed.document.model_copy(update={"backend_consumer_id": "platform-kernel"})
    foreign = foreign.model_copy(update={"identity_digest": commercial_digest(foreign.identity_json())})
    with pytest.raises(MappingRefused, match="mapping_technical_owner_transfer_forbidden"):
        publish_product_link(
            factory,
            evaluation=foreign,
            expected_previous_revision=2,
            deadline=time.monotonic() + 5,
            lock_timeout_seconds=1,
            provider_origin=config.lbx_provider_origin,
        )
    wrong = source_settings(backend_consumers=(backend_consumer(allowed_products=["synthetic_summary"]),))
    async with source_resources(
        wrong, kernel_transport=httpx.MockTransport(lambda request: httpx.Response(200, json=summary_manifest()))
    ) as sources:
        # Select and refuse the persisted owner before any LBX read/new acceptance.
        with pytest.raises(TechnicalSourceRefused):
            await catalog_preview(sources, wrong, session_factory=factory, product_id="synthetic_summary")
    assert_snapshot_keeps_retained_owner(factory, purchase.user_id, original, second_consumer())


@pytest.mark.parametrize("product_id", ["proposal_ai", "synthetic_summary"])
async def test_catalog_to_purchase_survives_unrelated_backend_outage(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    product_id: str,
) -> None:
    factory = postgres_session_factory
    seed(factory)
    config = source_settings(kernel_max_retries=0, paid_access_clock_skew_seconds=5)
    new_buyer_token = "any963-new-buyer"
    with factory() as db:
        new_buyer, new_session = reader_identity(new_buyer_token)
        db.add(new_buyer)
        db.flush()
        db.add(new_session)
        db.commit()
    initialize_backend_consumers(config, factory)
    monkeypatch.setattr(catalog_http, "settings", config)
    monkeypatch.setattr(purchase_http, "settings", config)

    kernel_product = product_id == "proposal_ai"
    owner = config.backend_consumers[0 if kernel_product else 1]
    selected_host = "kernel.example.test" if kernel_product else "summary.example.test"
    sibling_host = "summary.example.test" if kernel_product else "kernel.example.test"
    technical = (
        TechnicalOffer(
            product_id=product_id,
            metric_key="proposal_ai.test_generations",
            unit="generation",
            quantity=13,
            quantity_mode="fixed_per_cycle",
        )
        if kernel_product
        else summary_offer()
    )
    transport = PurchaseTransport()
    transport.pool = migrated_database.pool
    seen: list[str] = []
    offline: set[str] = set()

    def manifest(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        seen.append(host)
        if host in offline:
            return httpx.Response(503)
        return httpx.Response(200, json=manifest_fixture() if host == "kernel.example.test" else summary_manifest())

    evaluation = await fresh_link_evaluation(
        config,
        selection=link_selection(product_id=product_id),
        technical_offer=technical,
        principal="os-euid:29001",
        kernel_transport=httpx.MockTransport(manifest),
        lbx_transport=httpx.MockTransport(transport.respond),
    )
    stored = publish_product_link(
        factory,
        evaluation=evaluation.document,
        expected_previous_revision=0,
        deadline=evaluation.deadline,
        lock_timeout_seconds=1,
        provider_origin=config.lbx_provider_origin,
    ).stored
    offline.add(sibling_host)
    async with source_resources(
        config, kernel_transport=httpx.MockTransport(manifest), lbx_transport=httpx.MockTransport(transport.respond)
    ) as sources:
        app = FastAPI()
        app.state.sources = sources
        app.include_router(catalog_http.router)
        app.include_router(purchase_http.router)
        app.dependency_overrides[get_session_factory] = lambda: factory
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://portal.test",
            headers={"Authorization": f"Bearer {TOKEN}"},
        ) as client:
            listing = await client.get("/api/catalog/products")
            assert listing.status_code == 200 and listing.json()["completeness"] == "partial"
            assert product_id in [item["product_id"] for item in listing.json()["products"]]
            seen.clear()
            detail_url = f"/api/catalog/products/{product_id}"
            detail = await client.get(detail_url)
            assert detail.status_code == 200 and detail.json()["availability"] == "CURRENT_OFFER"
            reviewed = await client.post("/api/purchases/review", json={"product_id": product_id})
            assert reviewed.status_code == 200
            current = reviewed.json()
            assert detail.json()["offer"]["periodic"] == {"quantity": technical.quantity, "unit": technical.unit}
            assert current["technical_terms"]["offer"] == technical.model_dump(mode="json")
            meaning = {
                "product_id": product_id,
                "revision_id": current["revision_id"],
                "expected_fingerprint": current["expected_fingerprint"],
                "expected_technical_terms_digest": current["expected_technical_terms_digest"],
                "documents": [
                    {field: doc[field] for field in ("document_version_id", "acceptance_text_hash")}
                    for doc in current["documents"]
                ],
            }
            accepted = await client.post("/api/purchase-intents", json=meaning, headers={"Idempotency-Key": "prior"})
            assert accepted.status_code == 200
            purchase_id = UUID(accepted.json()["purchase_intent_id"])
            linked = await purchases.advance_purchase(
                sources, config, factory=factory, token=TOKEN, purchase_id=purchase_id
            )
            assert linked.state == PurchaseIntentState.LINKED
            assert linked.accepted.ownership == stored.document.ownership
            assert seen and set(seen) == {selected_host}
            assert transport.creates("/agreements") == transport.creates("/subscriptions") == 1

            with factory() as db:
                subscription = db.scalars(select(ExternalSubscription)).one()
                allowance = materialize_allowance(db, subscription, linked.accepted, cycle(), skew_seconds=10)
                assert allowance is not None and allowance.quantity == 13
                effective = EffectiveState(grants=(PaidGrant(product_id=product_id),), allowances=(allowance,))
                db.add(
                    BillingProductAccessScope(
                        user_id=linked.user_id,
                        product_id=product_id,
                        primary_subscription_id=subscription.subscription_id,
                    )
                )
                db.add(
                    PaidAccessState(
                        tenant_id=owner.tenant_id,
                        region=owner.region,
                        user_id=linked.user_id,
                        access_revision=1,
                        effective_state_schema_version=EFFECTIVE_SCHEMA,
                        effective_state_document=effective.model_dump(mode="json"),
                        committed_at=datetime.now(UTC),
                    )
                )
                db.commit()

            new_review = await client.post(
                "/api/purchases/review",
                json={"product_id": product_id},
                headers={"Authorization": f"Bearer {new_buyer_token}"},
            )
            assert new_review.status_code == 200 and new_review.json() == current
            snapshot_before = read_access_snapshot(factory, config, linked.user_id, owner)
            assert snapshot_before.revision == 1 and snapshot_before.document == effective
            baseline = billing_snapshot(factory)
            offline.clear()
            offline.add(selected_host)

            remaining = await client.get("/api/catalog/products")
            assert remaining.status_code == 200 and remaining.json()["completeness"] == "partial"
            assert product_id not in [item["product_id"] for item in remaining.json()["products"]]

            seen.clear()
            refused = await client.post(
                "/api/purchase-intents",
                json=meaning,
                headers={"Idempotency-Key": "new", "Authorization": f"Bearer {new_buyer_token}"},
            )
            assert seen == [selected_host]
            assert refused.status_code == 503 and refused.headers["cache-control"] == "no-store"
            assert refused.json()["detail"]["code"] == "kernel_unavailable"
            replay = await client.post("/api/purchase-intents", json=meaning, headers={"Idempotency-Key": "prior"})
            assert replay.status_code == 200
            assert replay.json()["purchase_intent_id"] == str(purchase_id)
            assert replay.json()["accepted"] == accepted.json()["accepted"]
            snapshot_after = read_access_snapshot(factory, config, linked.user_id, owner)
            assert snapshot_after.revision == snapshot_before.revision
            assert snapshot_after.document == snapshot_before.document
            assert billing_snapshot(factory) == baseline
            assert transport.creates("/agreements") == transport.creates("/subscriptions") == 1

            offline.clear()
            remaining = await client.get("/api/catalog/products")
            assert remaining.json()["completeness"] == "complete"
            assert product_id in [item["product_id"] for item in remaining.json()["products"]]
            assert (await client.get(detail_url)).json()["availability"] == "CURRENT_OFFER"
