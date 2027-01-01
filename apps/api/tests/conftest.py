from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from itertools import count
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine, URL, make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from .support.postgres import (
    PostgresTestDatabase,
    postgres_test_database,
    session_test_database_url,
)
from .support.settings import configure_api_test_environment

if TYPE_CHECKING:
    import httpx
    from fastapi import FastAPI

    from app.composition.sources import SourceResources
    from app.domains.purchases.contracts import Purchase
    from .factories.paid_access import AcceptedSubscription
    from .support.any709_step3 import PurchaseTransport
    from .support.billing_activation import ActivationPolling


configure_api_test_environment()


_POSTGRES_FIXTURES = frozenset(
    {
        "database_test_url",
        "database_admin_url",
        "postgres_database",
        "postgres_engine",
        "postgres_session_factory",
        "migrated_database",
        "db_session",
    }
)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Keep database-backed tests out of the PostgreSQL-independent partition."""
    postgres_marker = pytest.mark.postgres
    for item in items:
        if _POSTGRES_FIXTURES.intersection(item.fixturenames):
            item.add_marker(postgres_marker)


@pytest.fixture
def lifespan_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give application startup its own initialized, thread-shared SQLite DB."""
    from app import main
    from app.core.database import Base
    from app.composition.delegation_cleanup import delegation_cleanup_resources
    from functools import partial

    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    try:
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
        monkeypatch.setattr(main, "SessionLocal", factory)
        monkeypatch.setattr(
            main, "delegation_cleanup_resources", partial(delegation_cleanup_resources, factory=factory)
        )
        yield
    finally:
        engine.dispose()


@pytest.fixture(scope="session")
def database_test_url() -> URL:
    """Resolve the PostgreSQL URL for tests that explicitly require a real DB.

    Use this fixture in PostgreSQL compatibility or integration fixtures. Tests
    without PostgreSQL requirements should not depend on it and remain portable.
    """
    import os

    from scripts.repo import api_test_environment

    environment = api_test_environment("api-postgres", dict(os.environ))
    if configured_url := environment.get("TEST_POSTGRES_DATABASE_URL"):
        return session_test_database_url(make_url(configured_url))
    return session_test_database_url(
        URL.create(
            "postgresql+psycopg",
            username=environment["POSTGRES_USER_TEST"],
            password=environment["POSTGRES_PASSWORD_TEST"],
            host=environment.get("POSTGRES_HOST_TEST") or "localhost",
            port=int(environment["POSTGRES_PORT_TEST"]),
            database=environment["POSTGRES_DB_TEST"],
        )
    )


@pytest.fixture(scope="session")
def database_admin_url(database_test_url: URL) -> URL:
    """Provide the admin URL used only to create and drop the physical test DB.

    Database lifecycle fixtures should use this URL. Application-level tests
    must use ``database_test_url`` instead.
    """
    return database_test_url.set(database="postgres")


@pytest.fixture(scope="session")
def postgres_database(
    database_test_url: URL,
    database_admin_url: URL,
) -> Iterator[PostgresTestDatabase]:
    """Own unique scenario/template databases and the session's shared engine."""
    with postgres_test_database(database_test_url, database_admin_url) as database:
        yield database


@pytest.fixture(scope="session")
def postgres_engine(postgres_database: PostgresTestDatabase) -> Engine:
    """Provide the owned engine; schema tests retain explicit migration control."""
    return postgres_database.engine


@pytest.fixture(scope="session")
def postgres_session_factory(postgres_engine: Engine) -> sessionmaker[Session]:
    """Create sessions against the test database owned by ``postgres_engine``."""
    return sessionmaker(
        bind=postgres_engine,
        autoflush=False,
        autocommit=False,
    )


@pytest.fixture
def migrated_database(
    postgres_database: PostgresTestDatabase,
) -> Iterator[Engine]:
    """Clone the real migrated template, retaining per-test mutable state."""
    postgres_database.restore()
    yield postgres_database.engine


@pytest.fixture
def db_session(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
) -> Iterator[Session]:
    """Provide a rollback-safe ORM session backed by the migrated test database.

    Use it for tests that need direct ORM setup or assertions. API tests should
    instead depend on a future client fixture that overrides ``get_db``.
    """
    with postgres_session_factory() as session:
        try:
            yield session
        finally:
            session.rollback()


@pytest.fixture
def mapping_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep recorded-offer publications independent of the machine's date."""
    from apps.api.tests.support import v1_mapping_operator as mapping_operator
    from app.domains.catalog import publication

    ticks = count()

    def now() -> datetime:
        return datetime(2026, 10, 16, 12, tzinfo=UTC) + timedelta(microseconds=next(ticks))

    monkeypatch.setattr(mapping_operator, "utc_now", now)
    monkeypatch.setattr(publication, "utc_now", now)


@pytest.fixture
def purchase_offer_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Select the synthetic October price without freezing deadlines or database time."""
    monkeypatch.setattr("app.integrations.lbx.current_offer.utc_now", lambda: datetime(2026, 10, 27, 12, tzinfo=UTC))


@pytest.fixture
async def paid_terms_scenario(
    migrated_database: Engine,
    postgres_session_factory: sessionmaker[Session],
    purchase_offer_clock: None,
    request: pytest.FixtureRequest,
) -> AcceptedSubscription:
    import time

    import httpx
    from sqlalchemy import event, select

    from app.composition.purchases import advance_purchase, confirm_purchase, review_purchase
    from app.composition.sources import source_resources
    from app.domains.catalog.link_publication import publish_product_link
    from app.models import ExternalSubscription, PurchaseIntent
    from apps.api.tests.factories.paid_access import AcceptedSubscription
    from apps.api.tests.factories.purchase_terms import reviewed_meaning
    from apps.api.tests.support.any709_step1 import link_document, link_selection, step1_settings
    from apps.api.tests.test_any709_step3_postgres import TOKEN, setup_purchase

    factory = postgres_session_factory
    transport = setup_purchase(factory)
    mode = getattr(request, "param", "legacy")
    product = "brief_decoder" if mode == "brief_decoder" else "proposal_ai"
    config = step1_settings(purchase_test_terms_enabled=mode != "legacy")
    if product == "brief_decoder":
        for selection, previous in ((link_selection(tariff_id=702), 1), (link_selection(product_id=product), 0)):
            publish_product_link(
                factory,
                evaluation=link_document(selection=selection),
                expected_previous_revision=previous,
                deadline=time.monotonic() + 5,
                lock_timeout_seconds=1,
                provider_origin=config.lbx_provider_origin,
            )

    def historical_insert(db: Session, flush_context: object, instances: object) -> None:
        for row in db.new:
            if isinstance(row, PurchaseIntent):
                row.accepted_snapshot["schema_version"] = "accepted-purchase:v1"
                row.accepted_snapshot.pop("technical_terms")
                row.accepted_snapshot["meaning"].pop("expected_technical_terms_digest")
                row.accepted_snapshot_schema_version = "accepted-purchase:v1"

    if mode == "legacy":
        event.listen(Session, "before_flush", historical_insert)
    try:
        async with source_resources(
            config,
            kernel_transport=httpx.MockTransport(transport.kernel),
            lbx_transport=httpx.MockTransport(transport.respond),
        ) as sources:
            link, offer, documents, terms = await review_purchase(
                sources, config, factory=factory, token=TOKEN, product_id=product
            )
            purchase = await confirm_purchase(
                sources,
                config,
                factory=factory,
                token=TOKEN,
                key="allowance-test",
                meaning=reviewed_meaning(product, link.mapping_revision_id, offer.fingerprint, documents, terms),
            )
            await advance_purchase(sources, config, factory=factory, token=TOKEN, purchase_id=purchase.id)
    finally:
        if mode == "legacy":
            event.remove(Session, "before_flush", historical_insert)
    with factory() as db:
        subscription_id = db.scalar(select(ExternalSubscription.subscription_id))
        assert subscription_id is not None
    return AcceptedSubscription(subscription_id, purchase.user_id, purchase.accepted)


@pytest.fixture
def widget_app(
    scenario: tuple[PurchaseTransport, SourceResources, Purchase],
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> FastAPI:
    from app.domains.billing import router as billing_routes
    from app.domains.purchases import router as purchase_routes
    from app.http.dependencies import get_session_factory
    from app.main import create_app
    from apps.api.tests.support.any709_step1 import step1_settings

    configuration = step1_settings()
    monkeypatch.setattr(billing_routes, "settings", configuration)
    monkeypatch.setattr(purchase_routes, "settings", configuration)
    app = create_app()
    app.dependency_overrides[get_session_factory] = lambda: postgres_session_factory
    app.state.sources = scenario[1]
    return app


@pytest.fixture
async def portal(widget_app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    import httpx

    from apps.api.tests.support.billing_purchase import TOKEN

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=widget_app, raise_app_exceptions=False),
        base_url="http://portal.test",
        headers={"Authorization": "Bearer " + TOKEN},
    ) as client:
        yield client


@pytest.fixture
async def cabinet(
    portal: httpx.AsyncClient,
    widget_app: FastAPI,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[httpx.AsyncClient]:
    from app.composition.paid_reads import paid_read_resources
    from app.domains.billing import paid_router
    from apps.api.tests.support.any709_step1 import step1_settings

    configuration = step1_settings()
    monkeypatch.setattr(paid_router, "settings", configuration)
    async with paid_read_resources(configuration, factory=postgres_session_factory) as reads:
        widget_app.state.paid_reads = reads
        yield portal


@pytest.fixture
async def activation_polling(
    scenario: tuple[PurchaseTransport, SourceResources, Purchase],
    portal: httpx.AsyncClient,
    postgres_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> AsyncIterator[ActivationPolling]:
    from app.domains.billing import router as billing_routes, work
    from app.domains.billing.work_contracts import WorkLane
    from app.domains.purchases import widget_activation_window as activation_windows, widget_admission
    from app.domains.purchases.widget_activation_window import WidgetActivationWindow
    from app.infrastructure.queries import billing_reconciliation
    from app.jobs.billing import BillingWorker
    from app.models import BillingWorkItem, BillingWorkKind
    from apps.api.tests.support.any709_step1 import step1_settings
    from apps.api.tests.support.billing_activation import ActivationPolling, activation_job, payment

    transport, sources, purchase = scenario
    factory = postgres_session_factory
    has_terms = purchase.accepted.technical_terms is not None
    overrides = dict(getattr(request, "param", {}))
    fixed_prepared_at = overrides.pop("prepared_at", None)
    config = step1_settings(
        purchase_test_terms_enabled=has_terms,
        paid_access_clock_skew_seconds=5 if has_terms else None,
        **{"billing_widget_activation_window_seconds": 110, **overrides},
    )
    monkeypatch.setattr(billing_routes, "settings", config)
    worker = BillingWorker(config, factory, sources.require_lbx())
    try:
        if fixed_prepared_at is not None:
            monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: fixed_prepared_at)
            monkeypatch.setattr(widget_admission, "database_now", lambda db: fixed_prepared_at)
            monkeypatch.setattr(activation_windows, "database_now", lambda db: fixed_prepared_at)
        if has_terms:
            with factory() as db:
                for row in db.scalars(select(BillingWorkItem).where(BillingWorkItem.work_kind != work.RECONCILIATION)):
                    row.next_attempt_at = billing_reconciliation.database_now(db) + timedelta(days=1)
                db.commit()
            assert await worker.tick(WorkLane.URGENT)  # Establish the ordinary cadence while still unpaid.
        assert (await payment(portal, purchase.id)).status_code == 200
        window = WidgetActivationWindow.from_work(activation_job(factory))
        if not has_terms:
            with factory() as db:
                for row in db.scalars(
                    select(BillingWorkItem).where(BillingWorkItem.work_kind != BillingWorkKind.WIDGET_ACTIVATION_CHECK)
                ):
                    row.next_attempt_at = window.deadline_at + timedelta(days=1)
                db.commit()

        transport.requests.clear()
        polling = ActivationPolling(factory, transport, worker, window, window.prepared_at)
        monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: polling.now)
        yield polling
    finally:
        await worker.aclose()
