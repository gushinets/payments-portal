"""Worker budgets, resource ownership, health and configuration. Synthetic only."""

from __future__ import annotations

import asyncio
from pathlib import Path
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from app.domains.billing import work
from app.infrastructure.queries import billing_reconciliation, billing_work
from app.models import (
    BillingWorkItem,
    BillingWorkKind,
    BillingWorkState,
    CommercialProductHead,
    ExternalBillingCustomer,
    ExternalCreateOperation,
    ExternalSubscription,
    BillingProductAccessScope,
    PurchasedAllowance,
    PurchaseIntent,
)

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.composition.billing_worker import billing_worker_resources
from app.core.time import utc_now
from app.infrastructure.preflight import (
    PreflightAdmission,
    PreflightCleanupPending,
    PreflightDeadlineExceeded,
    PreflightPolicy,
)
from app.jobs.billing import BillingWorker
from app.http import health
from app.domains.billing.work import spread_seconds
from app.domains.billing.work_contracts import WorkLane
from app.domains.purchases.widget_activation import WidgetActivationOpening
from app.domains.purchases.widget_activation_window import save_widget_activation_window
from app.main import create_app
from apps.api.tests.support.any709_step1 import step1_settings
from apps.api.tests.factories.billing_worker import work_factory
from apps.api.tests.factories.reconciliation import subject_factory

pytestmark = pytest.mark.anyio
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.parametrize(
    "field,value",
    [
        ("billing_worker_scan_batch_size", 101),
        ("billing_worker_scan_batch_size", 0),
        ("billing_worker_urgent_concurrency", 0),
        ("billing_worker_normal_concurrency", 17),
        ("billing_worker_io_timeout_seconds", float("inf")),
        ("billing_worker_io_timeout_seconds", 0.1),
        ("billing_worker_io_timeout_seconds", 241),
        ("billing_worker_io_timeout_seconds", 300),
        ("billing_worker_io_timeout_seconds", 600),
        ("billing_widget_activation_window_seconds", 0),
    ],
)
def test_billing_worker_settings_refuse_unbounded_or_invalid(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        step1_settings(**{field: value})


@pytest.mark.parametrize("lane,recipient", [(WorkLane.LOCAL, None), (WorkLane.DELIVERY, "platform-kernel")])
def test_local_and_delivery_skip_source_urgency_sql(
    monkeypatch: pytest.MonkeyPatch, lane: WorkLane, recipient: str | None
) -> None:
    monkeypatch.setattr(billing_reconciliation, "database_now", lambda db: utc_now())
    with patch.object(Session, "scalar", return_value=None) as fetch:
        assert work.claim_work(Session, step1_settings(), lane, recipient_id=recipient) is None
    fetch.assert_called_once()
    selector = str(fetch.call_args.args[0].compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE SKIP LOCKED" in selector
    assert "projection_valid_until" not in selector
    assert "cycle_schema_version" not in selector
    assert "reconciliation_fencing_token" not in selector


def test_any897_sqlite_enforces_account_subscription_key_for_completed_windows() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    try:
        BillingWorkItem.__table__.create(engine)
        opening = WidgetActivationOpening(uuid4(), uuid4(), uuid4(), "account-a", uuid4(), utc_now())
        kind = BillingWorkKind.WIDGET_ACTIVATION_CHECK
        with Session(engine) as db, db.begin():
            save_widget_activation_window(db, opening, duration_seconds=300)
            key = f"{opening.account_id}:{opening.subscription_id}"
            row = billing_work.by_key(db, kind, key)
            assert row is not None
            row.work_state = BillingWorkState.COMPLETED

            with pytest.raises(IntegrityError, match="UNIQUE constraint failed"), db.begin_nested():
                db.add(work_factory(kind=kind, key=key, reference=str(opening.subscription_id), due=utc_now()))
                db.flush()

            db.add(
                work_factory(
                    kind=kind,
                    key=f"account-b:{opening.subscription_id}",
                    reference=str(opening.subscription_id),
                    due=utc_now(),
                )
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize("elapsed_seconds", [0, 269], ids=["immediate-refusal", "near-lease-expiry"])
def test_billing_worker_maximum_io_budget_keeps_refusal_retry_urgent(
    monkeypatch: pytest.MonkeyPatch, elapsed_seconds: int
) -> None:
    configuration = step1_settings(billing_worker_io_timeout_seconds=240)
    started = now = datetime(2026, 11, 4, tzinfo=UTC)

    def database_now(_db: Session) -> datetime:
        return now

    monkeypatch.setattr(billing_reconciliation, "database_now", database_now)
    # Exercise persisted scheduling only; PostgreSQL tests own locking/concurrency.
    engine = create_engine("sqlite+pysqlite:///:memory:")
    try:
        for model in (
            CommercialProductHead,
            ExternalBillingCustomer,
            ExternalCreateOperation,
            ExternalSubscription,
            BillingProductAccessScope,
            PurchasedAllowance,
            PurchaseIntent,
            BillingWorkItem,
        ):
            model.__table__.create(engine)
        factory = sessionmaker(bind=engine, autoflush=False)
        identity, subscription_id = uuid4(), uuid4()
        with factory() as db:
            db.add(
                BillingWorkItem(
                    work_item_id=identity,
                    work_kind=work.RECONCILIATION,
                    scope_kind="subscription",
                    scope_reference=str(subscription_id),
                    coalescing_key=f"{configuration.lbx_external_billing_account_id}:{subscription_id}",
                    payload_schema_version="billing-work:v1",
                    payload_document={},
                    priority=1,
                    next_attempt_at=started - timedelta(seconds=1),
                    work_state="pending",
                )
            )
            db.commit()
        claim = work.claim_work(factory, configuration, WorkLane.URGENT)
        assert claim is not None
        now = started + timedelta(seconds=elapsed_seconds)
        assert work.retry_work(factory, claim, error="billing_busy")
        with factory() as db:
            row = db.get(BillingWorkItem, identity)
            due = row.next_attempt_at.replace(tzinfo=UTC)
            assert now < due <= started + timedelta(seconds=work.URGENT_SECONDS)
            assert row.work_state == "pending" and row.last_error_classification == "billing_busy"
            assert row.lease_owner is None and row.lease_expires_at is None
    finally:
        engine.dispose()


def test_billing_worker_settings_propagate_and_match_documentation() -> None:
    defaults = {
        "BILLING_WORKER_ENABLED": "true",
        "BILLING_WORKER_URGENT_CONCURRENCY": "2",
        "BILLING_WORKER_NORMAL_CONCURRENCY": "1",
        "BILLING_WORKER_DELIVERY_CONCURRENCY": "1",
        "BILLING_WORKER_IO_TIMEOUT_SECONDS": "60",
        "BILLING_WORKER_SCAN_BATCH_SIZE": "100",
    }
    window_setting = "BILLING_WIDGET_ACTIVATION_WINDOW_SECONDS"
    for path, window_seconds in (
        ("docker-compose.yml", "300"),
        ("docker-compose.prod.yml", "780"),
        ("docker-compose.agent.yml", "300"),
    ):
        config = yaml.safe_load((ROOT / path).read_text())["services"]
        assert config["api"]["environment"]["PAID_ACCESS_CLOCK_SKEW_SECONDS"] == "${PAID_ACCESS_CLOCK_SKEW_SECONDS:-}"
        assert (
            config["api"]["environment"]["PREFLIGHT_TOTAL_TIMEOUT_SECONDS"] == "${PREFLIGHT_TOTAL_TIMEOUT_SECONDS:-10}"
        )
        for key, value in (defaults | {window_setting: window_seconds}).items():
            assert config["api"]["environment"][key] == f"${{{key}:-{value}}}"
    for path, window_seconds in ((".env.example", "300"), (".env.production.example", "780")):
        lines = (ROOT / path).read_text().splitlines()
        for key, value in (defaults | {window_setting: window_seconds}).items():
            assert f"{key}={value}" in lines
    text = (ROOT / "docs/engineering/billing-background-operations.md").read_text()
    for key in (*defaults, window_setting):
        assert key in text
    assert "per-process" in text and "standalone" in text and "100" in text


async def test_billing_worker_disabled_creates_no_resources() -> None:
    async with billing_worker_resources(step1_settings(billing_worker_enabled=False)) as worker:
        assert worker is None


async def test_billing_worker_health_named_schema_and_readiness(
    monkeypatch: pytest.MonkeyPatch, lifespan_database: None
) -> None:
    monkeypatch.setattr(health, "database_is_ready", lambda: True)
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/api/health/billing").json()["status"] == "disabled"
        worker = BillingWorker(step1_settings(), lambda: None, object())
        app.state.billing_worker = worker
        worker.last_scan_at = utc_now()
        assert client.get("/api/health/billing").json()["status"] == "running"
        worker.failures = 7  # A source outage alone leaves the identity API ready.
        assert client.get("/api/health/ready").status_code == 200
        worker.failed = True
        assert client.get("/api/health/ready").status_code == 503
        assert client.get("/api/health/live").status_code == 200
        assert client.get("/api/health/billing").json()["status"] == "degraded"
    schema = app.openapi()["paths"]["/api/health/billing"]["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ]
    assert schema["$ref"].endswith("BillingHealthResponse")


async def test_billing_worker_cleanup_stays_counted_and_prevents_new_claims(monkeypatch: pytest.MonkeyPatch) -> None:
    admission = PreflightAdmission(PreflightPolicy(0.06, 0.01, 1, 0))
    release = asyncio.Event()
    entered = asyncio.Event()
    calls = 0

    async def source(budget: object) -> None:
        entered.set()
        try:
            await asyncio.sleep(10)
        finally:
            with budget.protect_source_cleanup():
                await release.wait()

    async def attempt() -> None:
        async with admission.operation() as budget:
            await budget.run(lambda: source(budget))

    task = asyncio.create_task(attempt())
    await entered.wait()
    with pytest.raises(PreflightDeadlineExceeded):
        await task
    assert admission.active_count == admission.cleanup_pending_count == 1
    worker = BillingWorker(step1_settings(billing_worker_urgent_concurrency=1), lambda: None, object())
    worker.admissions[WorkLane.URGENT] = admission
    worker.last_scan_at = utc_now()
    assert worker.ready and not worker.healthy

    async def forbidden(*args: object, **kwargs: object) -> None:
        nonlocal calls
        calls += 1
        raise AssertionError("claimed while HTTP slot occupied")

    monkeypatch.setattr(worker, "db", forbidden)
    assert await worker.tick(WorkLane.URGENT) is False and calls == 0
    with pytest.raises(PreflightCleanupPending):
        await worker.aclose()
    assert worker.failed and admission.active_count == 1
    release.set()
    for _ in range(10):
        await asyncio.sleep(0)
    assert admission.active_count == 0
    await admission.aclose()


def test_billing_worker_spreading_is_earlier_only_and_lease_covers_io() -> None:
    identity = subject_factory().subscription_id
    for interval in (300, 900):
        value = spread_seconds(identity, interval)
        assert interval * 0.8 <= value <= interval
        assert spread_seconds(identity, interval) == value


async def test_billing_worker_cancelled_db_waiter_retains_capacity_context_and_shutdown_ownership() -> None:
    from contextvars import ContextVar
    from threading import Event

    release, entered = Event(), Event()
    context = ContextVar("billing_test_context", default="missing")
    observed: list[str] = []
    worker = BillingWorker(
        step1_settings(billing_worker_io_timeout_seconds=0.06, preflight_cleanup_timeout_seconds=0.01),
        lambda: None,
        object(),
    )
    worker.last_scan_at = utc_now()

    def unit() -> None:
        entered.set()
        assert release.wait(5)
        observed.append(context.get())

    context.set("request-context")
    task = asyncio.create_task(worker.db(WorkLane.LOCAL, unit))
    try:
        async with asyncio.timeout(2):
            while not entered.is_set():
                await asyncio.sleep(0.005)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert worker.db_limiters[WorkLane.LOCAL].borrowed_tokens == 1
        assert worker.cleanup_pending == 1 and not worker.healthy
        assert not await worker.tick(WorkLane.LOCAL)
        with pytest.raises(RuntimeError, match="resource owners"):
            await worker.start()
        with pytest.raises(PreflightCleanupPending):
            await worker.aclose()
        assert worker.failed and worker.db_limiters[WorkLane.LOCAL].borrowed_tokens == 1
    finally:
        release.set()
        owners = set(worker.db_tasks[WorkLane.LOCAL])
        if owners:
            await asyncio.wait_for(asyncio.gather(*owners), 2)
    assert observed == ["request-context"]
    assert worker.cleanup_pending == worker.db_limiters[WorkLane.LOCAL].borrowed_tokens == 0
    await worker.aclose()
